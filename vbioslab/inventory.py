#!/usr/bin/env python3
"""Structural inventory of NVIDIA VBIOS images (offline, read-only, standard library only).

    vbios-lab inventory OUT.json FILE_OR_DIR [...]

Layer 1 (observed): bytes found in the file: container prefix (IFR), PCI ROM image chain, BIT header and
tokens, table first bytes and declared dimensions, hashes. "decoded": fields of structures whose layout
nvdriver has established, each section with its evidence keys (evidence.py). "inferred": GPU family from the
PCI device id. Nothing here is a claim about what a driver does with a value.
"""
import hashlib, json, os, re, stat, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I drops the script directory
import container, bit, decode
from container import u8, u16, u32, resolve

SCHEMA = "vbios-lab/inventory/2"
TOOL = "vbios-lab 0.2.0"
MAX_FILE = 64 << 20

def sha(b): return hashlib.sha256(b).hexdigest()

FAMILIES = [  # (low, high, family) by PCI device id; public id lists; INFERRED
    (0x0090, 0x009f, "G70"), (0x0290, 0x029f, "G71"), (0x0400, 0x042f, "G84/G86"),
    (0x0600, 0x062f, "G92"), (0x0640, 0x065f, "G96"), (0x05e0, 0x05ff, "GT200"),
    (0x06c0, 0x06df, "GF100"), (0x0dc0, 0x0dff, "GF106/GF108"), (0x0e20, 0x0e3f, "GF104"),
    (0x1080, 0x109f, "GF110"), (0x1200, 0x121f, "GF114"), (0x1240, 0x125f, "GF116"),
    (0x0fc0, 0x0fff, "GK107"), (0x11c0, 0x11ff, "GK106"), (0x1180, 0x11bf, "GK104"),
    (0x1000, 0x103f, "GK110"), (0x1280, 0x12bf, "GK208"),
    (0x1340, 0x134f, "GM108"), (0x1380, 0x13bf, "GM107"), (0x13c0, 0x13ff, "GM204"),
    (0x1400, 0x143f, "GM206"), (0x1740, 0x179f, "GM108"), (0x17c0, 0x17ff, "GM200"),
    (0x1b00, 0x1bff, "GP102/GP104"), (0x1c00, 0x1cff, "GP106/GP107"), (0x1d00, 0x1dff, "GP108"),
    (0x15f0, 0x15ff, "GP100"), (0x1db0, 0x1dbf, "GV100"), (0x1e00, 0x1fff, "TU10x/TU11x"),
    (0x2180, 0x21ff, "TU116/TU117"), (0x2200, 0x25ff, "GA10x"), (0x2680, 0x28ff, "AD10x"),
]
SIZE_RULES = {  # 'P' offset: (rule, version predicate) -> known extent (see README)
    0x00: ("pstate40", lambda v: v == 0x40), 0x0c: ("h1_e2_n3", lambda v: True), 0x10: ("h1_e2_n3", lambda v: v >= 0x20),
    0x20: ("h1_e2_n3", lambda v: v == 0x20), 0x38: ("vpstate10", lambda v: v == 0x10)}

def family(dev):
    return next((f for lo, hi, f in FAMILIES if lo <= dev <= hi), "unknown")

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
    fam = family(first["device"])
    rec["inferred"] = {"family": fam, "evidence": ["family"]}
    rec["decoded"] = decode.with_inforom(decode.decode(b, base, exp, B, fam), b, base, imgs)
    return rec

def describe(path):
    with open(path, "rb") as stream:
        return describe_bytes(stream.read(MAX_FILE + 1), path)

def safe_describe(path):
    """describe(), but a file that cannot be read or parsed becomes a record with an "error" field."""
    try:
        return describe(path)
    except Exception as error:   # malformed input is an observation, not a crash
        return {"path": path, "nvidia": False, "images": [], "error": f"{type(error).__name__}: {error}"}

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

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2:
        print(__doc__); return 2
    recs = [safe_describe(p) for p in files(argv[1:])]
    with open(argv[0], "w") as stream:
        json.dump({"schema": SCHEMA, "tool": TOOL, "layers": {
            "observed": "bytes read from the file", "decoded": "fields by established layouts; see each section's evidence",
            "inferred": "names from the PCI id list"}, "records": recs}, stream, indent=1)
    print(len(recs), "files;", sum(r["nvidia"] for r in recs), "with an NVIDIA PCI ROM image;",
          len({r["sha256"] for r in recs if r.get("nvidia")}), "distinct;", sum("error" in r for r in recs), "unreadable")
    return 0

if __name__ == "__main__":
    sys.exit(main())
