#!/usr/bin/env python3
"""Structural inventory of NVIDIA VBIOS images (offline, read-only, standard library only).

    vbios-lab inventory OUT.json FILE_OR_DIR [...] [--files-from LIST] [--update]

--files-from LIST adds the paths listed in LIST (one per line; missing paths are skipped). --update (or
--cache) reuses the records of an existing OUT.json made by the same tool version: a file whose path, size and
mtime are unchanged keeps its record, a file whose full SHA-256 equals a cached record's gets a copy of it. The
output is the same as a fresh run (records in path order; each record has the file's size and mtime_ns).

Layer 1 (observed): bytes found in the file: container prefix (IFR), PCI ROM image chain, BIT header and
tokens, table first bytes and declared dimensions, hashes. "decoded": fields of structures whose layout
nvdriver has established, each section with its evidence keys (evidence.py). "inferred": GPU family from the
PCI device id. Nothing here is a claim about what a driver does with a value.
"""
import copy, hashlib, json, os, re, stat, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I drops the script directory
import container, bit, decode, catalogue, identity
from _version import __version__
from container import u8, u16, u32, resolve

SCHEMA = "vbios-lab/inventory/2"
TOOL = "vbios-lab " + __version__
MAX_FILE = 64 << 20

def sha(b): return hashlib.sha256(b).hexdigest()

SIZE_RULES = {  # 'P' offset: (rule, version predicate) -> known extent (see README)
    0x00: ("pstate40", lambda v: v == 0x40), 0x0c: ("h1_e2_n3", lambda v: True), 0x10: ("h1_e2_n3", lambda v: v >= 0x20),
    0x20: ("h1_e2_n3", lambda v: v == 0x20), 0x38: ("vpstate10", lambda v: v == 0x10)}

EXPECTED_PSTATE = {"Kepler": 0x40, "Maxwell1": 0x40, "Maxwell2": 0x40, "Pascal": 0x50, "Volta": 0x50}   # corpus observation, 2026-12-14

def family(dev):
    """Chip of a PCI device id by the catalogue (catalogue.py); "unknown" when the id is not listed."""
    return catalogue.lookup(dev)["chip"]

def _ids(v, d):
    return None if v is None or d is None else "%04x:%04x" % (v, d)

def subsystem(b, base, img0, ifr_rec):
    """The board's subsystem vendor:device, by the structure version of the image (README, "Subsystem").
    NPDE of 0x14 bytes or more with a non-zero dword at +0x10: that dword (inference from the corpus). Else
    image+0x54 unless it reads 0000:0000 or "PMID" (envytools layout). Else unknown, with the reason. The IFR
    header's +0x0c dword is reported beside it as a cross-check."""
    np_, out = img0.get("npde"), {}
    if ifr_rec.get("present"):
        out["ifr_header"] = _ids(u16(b, 0x0c), u16(b, 0x0e))
    raw54 = b[base + 0x54:base + 0x58]
    if np_ and not np_.get("truncated") and (np_.get("len") or 0) >= 0x14:
        v = _ids(u16(b, np_["offset"] + 0x10), u16(b, np_["offset"] + 0x12))
        if v not in (None, "0000:0000"):
            out.update(value=v, location="npde+0x10", evidence=["subsystem-npde"])
    if "value" not in out:
        v = _ids(u16(b, base + 0x54), u16(b, base + 0x56))
        if v is not None and v != "0000:0000" and raw54 != b"PMID":
            out.update(value=v, location="image+0x54", evidence=["subsystem-0x54"])
        else:
            why = "image+0x54 reads %s" % ("PMID" if raw54 == b"PMID" else v or "past the end of the file")
            out.update(value=None, location=None, evidence=["subsystem-0x54", "subsystem-npde"],
                       reason=why + ("" if np_ and (np_.get("len") or 0) >= 0x14 else "; no NPDE of 0x14 bytes or more"))
    if "ifr_header" in out and out["value"] is not None:
        out["agrees_with_ifr_header"] = out["ifr_header"] == out["value"]
    return out

def sized(b, a, kind):
    """Bytes of a table when its header gives the size by the rule; else None (never past the file)."""
    if a + 6 > len(b):
        return None
    if kind == "h1_e2_n3":
        n = b[a + 1] + b[a + 2] * b[a + 3]
    else:                      # pstate40 / vpstate10: header, (base + sub * subcount) * count
        n = b[a + 1] + (b[a + 2] + b[a + 3] * b[a + 4]) * b[a + 5]
    return b[a:a + n] if 0 < n and a + n <= len(b) else None

def describe_bytes(b, path=None):
    rec = {"path": path, "size": len(b), "sha256": sha(b)}
    base, kind, f = container.locate_base(b)
    rec.update(file_kind=kind, ifr=f, nvidia=False, images=[])
    if base is None:
        return rec
    imgs, notes = container.chain(b, base)
    rec.update(prefix_bytes=base, images=imgs, chain_notes=notes)
    if not imgs or imgs[0]["vendor"] != 0x10de:
        return rec
    rec["nvidia"] = True
    last = imgs[-1]
    rec["chain"] = [{"type": i["code_type"], "len": i["length"], "complete": i["complete"], "last": i["last"]} for i in imgs]
    rec["chain_complete"] = all(i["complete"] for i in imgs) and last["last"]
    rec["chain_end_rel"] = last["rel"] + last["length"] if last["complete"] else None
    rec["trailing_bytes"] = len(b) - (base + rec["chain_end_rel"]) if rec["chain_end_rel"] is not None else None
    rec["chain_evidence"] = ["chain", "chain-end", "ifr"]
    first = imgs[0]
    rec["device"] = "%04x:%04x" % (first["vendor"], first["device"])
    ssv, ssd = u16(b, base + 0x54), u16(b, base + 0x56)
    rec["subsystem_at_0x54"] = "%04x:%04x" % (ssv, ssd) if ssd is not None else None
    rec["subsystem"] = subsystem(b, base, first, f)
    exp = container.expansion(b, base)
    rec["expansion"] = {"image0_end": exp[0], "delta": exp[1], "evidence": ["expansion"]}
    end = base + max(first["length"], (first["pcir_blocks"] or 0) * 512) if first["length"] else len(b)
    B = bit.directory(b, base, exp, min(end, len(b)))
    rec["bit"] = B
    obs = {}
    if B:
        tok = {t["id"]: t for t in B["tokens"]}
        if "i" in tok and (tok["i"]["size"] or 0) >= 5:
            d = base + tok["i"]["rel"]; v = b[d:d + 5]
            if len(v) == 5: obs["bit_i_version"] = "%02X.%02X.%02X.%02X" % (v[3], v[2], v[1], v[0])
        if "P" in tok:
            p = tok["P"]; d = base + p["rel"]
            obs["P"] = {"version": p["version"], "size": p["size"], "tables": {}}
            for off in range(0, (p["size"] or 0) - 3, 4):
                ptr = u32(b, d + off)
                if not ptr:
                    continue
                rel = resolve(ptr, exp); a = base + rel
                if a + 4 > len(b):
                    continue
                t = {"ptr": ptr, "rel": rel, "head": b[a:a + 4].hex(), "version": b[a]}
                rule = SIZE_RULES.get(off) if p["version"] == 2 else None
                if rule and rule[1](b[a]):
                    s = sized(b, a, rule[0])
                    if s is not None: t.update(bytes=len(s), sha256=sha(s))
                obs["P"]["tables"]["0x%02x" % off] = t
        m = re.search(rb"[0-9A-F]{2}\.[0-9A-F]{2}\.[0-9A-F]{2}\.[0-9A-F]{2}\.[0-9A-F]{2}", b[base:base + 0x400])
        if m: obs["version_string"] = m.group().decode()
        obs["tokens"] = " ".join("%s%d" % (t["id"] if len(t["id"]) == 1 else "?", t["version"]) for t in B["tokens"])
    rec["observed"] = obs
    cat = catalogue.lookup(first["device"])
    fam = cat["chip"]
    rec["inferred"] = {"family": fam, "generation": cat["generation"], "pci_ids_label": cat["label"], "pci_ids_name": cat["name"],
                       "catalogue_source": cat["source"], "evidence": ["family"]}
    if "boot42" in cat:
        rec["inferred"]["nvdriver_boot42"] = cat["boot42"]
    rec["decoded"] = decode.with_inforom(decode.decode(b, base, exp, B, fam), b, base, imgs)
    want = EXPECTED_PSTATE.get(cat["generation"])
    got = rec["decoded"]["pstate"].get("version")
    if want and isinstance(got, int) and got != want:
        rec["inferred"]["structure_note"] = ("P-state table version 0x%02x where %s images have 0x%02x: the device id may "
                                             "not belong to this image (inference)" % (got, cat["generation"], want))
    rec["identity_conflict"] = identity.conflict(rec)
    return rec

def describe(path):
    with open(path, "rb") as stream:
        return describe_bytes(stream.read(MAX_FILE + 1), path)

def safe_describe(path):
    """describe(), but a file that cannot be read or parsed becomes a record with an "error" field."""
    try:
        return describe(path)
    except Exception as error:   # malformed input is an observation, not a crash
        return {"path": path, "nvidia": False, "images": [], "error": f"{type(error).__name__}: {error}",
                "sha256": None, "size": None}

def files(args):
    """Regular files under `args`. A file named as an argument may be a symbolic link; a link found while
    walking a directory is not followed."""
    out = []
    for a in args:
        if os.path.isdir(a):
            for root, dirs, names in os.walk(a):
                dirs.sort()
                out += [os.path.join(root, n) for n in sorted(names) if not os.path.islink(os.path.join(root, n))]
        else:
            out.append(a)
    return [p for p in sorted(out) if stat.S_ISREG(os.stat(p).st_mode) and os.path.getsize(p) <= MAX_FILE]

def read_list(path):
    """Paths of a list file, one per line (blank lines skipped)."""
    with open(path) as stream:
        return [line.rstrip("\n") for line in stream if line.strip()]

def load_cache(path):
    """{path: record} of an earlier inventory made by this tool version, or ({}, reason)."""
    try:
        with open(path) as stream:
            data = json.load(stream)
    except (OSError, ValueError) as error:
        return {}, f"no usable earlier inventory ({type(error).__name__})"
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("tool") != TOOL:
        return {}, f"earlier inventory is {data.get('schema') if isinstance(data, dict) else '?'} / " \
                   f"{data.get('tool') if isinstance(data, dict) else '?'}; all files are read again"
    return {r["path"]: r for r in data.get("records", []) if "error" not in r and "mtime_ns" in r}, None

def build(paths, cache=None):
    """Records of `paths`. With a cache ({path: record} of the same tool version): a file whose (path, size,
    mtime) is unchanged keeps its record; a file whose full SHA-256 equals a cached record's gets a copy of that
    record under its own path. Returns (records, counts)."""
    cache = cache or {}
    by_sha = {}
    for r in cache.values():
        by_sha.setdefault(r["sha256"], r)
    out, n = [], {"reused_stat": 0, "reused_sha256": 0, "read": 0}
    for p in paths:
        st = os.stat(p)
        c = cache.get(p)
        if c and c.get("size") == st.st_size and c.get("mtime_ns") == st.st_mtime_ns:
            out.append(c); n["reused_stat"] += 1; continue
        if by_sha:
            with open(p, "rb") as stream:
                h = sha(stream.read(MAX_FILE + 1))
            if h in by_sha:
                r = copy.deepcopy(by_sha[h]); r.update(path=p, mtime_ns=st.st_mtime_ns)
                out.append(r); n["reused_sha256"] += 1; continue
        r = safe_describe(p); r["mtime_ns"] = st.st_mtime_ns
        out.append(r); n["read"] += 1
    # Derived fields are refreshed even on stat/SHA cache hits, so --update
    # output stays schema-equivalent to a fresh inventory after inference rules change.
    for record in out:
        if record.get("nvidia"):
            mtime = record.pop("mtime_ns", None)
            record["identity_conflict"] = identity.conflict(record)
            if mtime is not None:
                record["mtime_ns"] = mtime
    return out, n

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    opts, pos, it = {}, [], iter(argv)
    for a in it:
        if a == "--files-from":
            opts.setdefault(a, []).append(next(it, None))
        elif a in ("--update", "--cache"):
            opts["--update"] = True
        else:
            pos.append(a)
    if len(pos) < 1 or None in opts.get("--files-from", []) or (len(pos) < 2 and "--files-from" not in opts):
        print(__doc__); return 2
    out, args = pos[0], pos[1:]
    for lst in opts.get("--files-from", []):
        args += [p for p in read_list(lst) if os.path.isfile(p)]
    cache, note = load_cache(out) if "--update" in opts else ({}, None)
    if note:
        print(note)
    recs, n = build(files(args), cache)
    with open(out, "w") as stream:
        roots = [{"root": os.path.abspath(a), "records": sum(1 for r in recs if os.path.abspath(r["path"]).startswith(
                    os.path.abspath(a).rstrip(os.sep) + os.sep))} for a in pos[1:] if os.path.isdir(a)]
        # No build time in the file: the same inputs must give a byte-identical inventory (provenance reports the file's
        # modification time instead).
        json.dump({"schema": SCHEMA, "tool": TOOL,
                   # The directories this inventory was made from, so an upgrade can rebuild it over the same roots.
                   "roots": roots, **({"files_from": opts["--files-from"]} if opts.get("--files-from") else {}),
                   "layers": {
            "observed": "bytes read from the file", "decoded": "fields by established layouts; see each section's evidence",
            "inferred": "chip and generation from the device catalogue (catalogue.py)"}, "records": recs}, stream, indent=1)
    print(len(recs), "files;", sum(r["nvidia"] for r in recs), "with an NVIDIA PCI ROM image;",
          len({r["sha256"] for r in recs if r.get("nvidia")}), "distinct;", sum("error" in r for r in recs), "unreadable"
          + ("; reused %(reused_stat)d by path/size/mtime, %(reused_sha256)d by SHA-256, read %(read)d" % n if "--update" in opts else ""))
    return 0

if __name__ == "__main__":
    sys.exit(main())
