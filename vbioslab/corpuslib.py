"""Shared helpers: public table names, the extent rule, inventory loading."""
import hashlib, json, os
NAMES = {  # names envytools nvbios prints for BIT 'P' version 2 pointers (public layout, not stock-derived)
    "0x00": "PERFORMANCE", "0x04": "MEMORY TIMINGS MAPPING", "0x08": "MEMORY TIMINGS", "0x0c": "VOLTAGE", "0x10": "THERMAL",
    "0x14": "THERMAL DEVICES", "0x20": "VOLT MAPPING", "0x24": "VENTURA", "0x28": "POWER SENSE", "0x2c": "POWER BUDGET",
    "0x30": "BOOST", "0x34": "CSTEP", "0x38": "POWER BASE CLOCK (virtual P-state)", "0x3c": "POWER TOPOLOGY", "0x40": "POWER LEAKAGE",
    "0x44": "PERF TEST SPEC", "0x48": "THERMAL CHANNEL", "0x4c": "THERMAL ADJUSTMENT", "0x50": "THERMAL POLICY",
    "0x54": "PSTATE MEMORY CLK FREQ", "0x58": "FAN COOLERS", "0x5c": "POWER FAN_MGMT", "0x60": "DI/DT", "0x64": "FAN TEST"}
CACHE_BYTES = 64 << 20  # file contents kept; a whole corpus is gigabytes and a server lives for days
_cache = {}             # sha256 -> bytes, least recently used first

def file_bytes(r):
    """The bytes of record `r`'s file, checked against the record's SHA-256: a file that changed since the
    inventory (or another file at the same path) is refused, never compared under the old identity."""
    b = _cache.pop(r["sha256"], None)
    if b is None:
        with open(r["path"], "rb") as stream:
            b = stream.read()
        if hashlib.sha256(b).hexdigest() != r["sha256"]:
            raise ValueError(f"{r['path']}: content differs from the inventory (sha256 {r['sha256']})")
    if len(b) <= CACHE_BYTES:
        _cache[r["sha256"]] = b    # (again) the most recently used
        held = sum(map(len, _cache.values()))
        while held > CACHE_BYTES:
            held -= len(_cache.pop(next(iter(_cache))))
    return b

def window(r, off):
    """Bytes from the table to the next referenced structure (any BIT token data or 'P' table above it). An
    upper bound of the table: it can include padding, never a named neighbour. Image-relative offsets."""
    t = r["observed"].get("P", {}).get("tables", {}).get(off)
    if not t: return None
    b = file_bytes(r)
    starts = [v["rel"] for v in r["observed"]["P"]["tables"].values()] + [k["rel"] for k in r["bit"]["tokens"]]
    nxt = min((p for p in starts if p > t["rel"]), default=t["rel"] + 256)
    return b[r["prefix_bytes"] + t["rel"]:r["prefix_bytes"] + nxt]

def _records(path):
    """Records of an inventory file of schema vbios-lab/inventory/2. Older inventories must be re-made."""
    try:
        return load_index(path)[1]
    except ValueError as error:  # the command line reports a wrong schema and exits
        raise SystemExit(str(error))


_index_cache = {}  # (path, mtime_ns, size) -> (header, records, provenance); one inventory at a time


def load_index(path):
    """(header, records, provenance) of an inventory of schema vbios-lab/inventory/2, cached while the file is
    unchanged. `header` is the inventory without its records. A wrong schema is a ValueError (not an exit), so a
    server that reads the inventory keeps running."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"inventory not found: {path}; set VBIOSLAB_INDEX or run 'python3 -m vbioslab inventory OUT.json DIR...'")
    st = os.stat(path)
    key = (os.path.abspath(path), st.st_mtime_ns, st.st_size)
    if key not in _index_cache:
        with open(path) as stream:
            data = json.load(stream)
        if not isinstance(data, dict) or data.get("schema") != "vbios-lab/inventory/2":
            raise ValueError(f"{path}: not a vbios-lab/inventory/2 file; re-run 'vbios-lab inventory' (see README, schema 2)")
        recs = data.pop("records")
        _index_cache.clear()
        _index_cache[key] = (data, recs, _provenance(path, st, data, recs))
    return _index_cache[key]


def _roots(recs):
    """Corpus roots derived from record paths: the directories one level below the common path of all records,
    with the number of records under each (the inventory file does not record the directories it was made from)."""
    import collections
    paths = [os.path.abspath(r["path"]) for r in recs if r.get("path")]
    if not paths:
        return []
    common = os.path.commonpath(paths)
    if len(set(paths)) == 1:
        common = os.path.dirname(common)
    counts = collections.Counter()
    for p in paths:
        rel = os.path.relpath(p, common).split(os.sep)
        counts[os.path.join(common, rel[0]) if len(rel) > 1 else common] += 1
    return [{"root": k, "records": n} for k, n in sorted(counts.items())]


def _provenance(path, st, header, recs):
    """What a corpus answer was computed from: the inventory file, the tool that wrote it and when, and what it
    holds. `version_match` compares the inventory's tool stamp with this vbios-lab's (release version only: two
    commits of one release carry one stamp)."""
    import datetime
    from _version import __version__
    tool, here = header.get("tool"), "vbios-lab " + __version__
    built = header.get("built")
    return {"path": os.path.abspath(path), "schema": header.get("schema"), "tool": tool, "server_tool": here,
            "version_match": tool == here,
            "built": built or datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).isoformat(timespec="seconds"),
            "built_basis": "inventory header" if built else "file modification time (the inventory header has no build time)",
            "records": len(recs), "distinct_nvidia_images": len({r["sha256"] for r in recs if r.get("nvidia")}),
            "roots": header.get("roots") or _roots(recs),
            "roots_basis": "inventory header" if header.get("roots") else "derived from record paths (the inventory header has no roots)"}


ALLOW_MISMATCH_ENV = "VBIOSLAB_ALLOW_INDEX_MISMATCH"


def check_stamp(prov):
    """Refuse an inventory written by another vbios-lab version: its decoded fields are those of that version (a
    field added or corrected later reads as absent or old), so a corpus answer from it can contradict a live
    decode. VBIOSLAB_ALLOW_INDEX_MISMATCH=1 lets a caller use it knowingly; the answer then carries a warning.
    Returns a warning text or None."""
    if prov.get("version_match"):
        return None
    roots = [r["root"] if isinstance(r, dict) else str(r) for r in (prov.get("roots") or [])]
    basis = prov.get("roots_basis") or ""
    text = (f"corpus index {prov.get('path')} was written by {prov.get('tool')!r}, this server is {prov.get('server_tool')!r}: "
            "fields decoded differently or added since that version read as absent or old values. Rebuild it over the "
            f"same roots ({len(roots)}, {basis or 'from the index'}; it held {prov.get('records')} files, "
            f"{prov.get('distinct_nvidia_images')} distinct NVIDIA images) with: "
            f"python3 -m vbioslab inventory {prov.get('path')} {' '.join(roots) or 'DIR...'} "
            "(keep a copy of the old file first if you want it; see README 'Upgrade an existing installation')")
    if os.environ.get(ALLOW_MISMATCH_ENV) == "1":
        return text + f"; used because {ALLOW_MISMATCH_ENV}=1"
    raise ValueError(text + f", or set {ALLOW_MISMATCH_ENV}=1 to use it knowingly")

def unique(records):
    """NVIDIA records, one per SHA-256 (copies of one file count once), in SHA-256 order."""
    seen = {}
    for r in records:
        if r.get("nvidia") and r["sha256"] not in seen:
            seen[r["sha256"]] = r
    return [seen[k] for k in sorted(seen)]

def select(records, key):
    """The record whose SHA-256 is `key` (64 hex digits), or whose SHA-256 starts with `key` when exactly one
    does. An ambiguous or unknown key is an error, never the first match."""
    key = key.lower()
    hits = {r["sha256"]: r for r in records if r["sha256"].startswith(key)}
    if len(hits) != 1:
        raise SystemExit(f"{key}: {'no image' if not hits else '%d images' % len(hits)} with this SHA-256"
                         f"{'' if not hits else ' prefix; give more digits'}")
    return next(iter(hits.values()))

# ---------------------------------------------------------------- acquisition manifests (collection.tsv)

def _source(row, manifest):
    """Source label of a manifest row: the host of its URL, else its `source` text, else the manifest's directory."""
    import os, urllib.parse
    for k in ("source_url", "url"):
        v = (row.get(k) or "").strip()
        if "://" in v:
            return urllib.parse.urlsplit(v.split()[0]).netloc or v
    v = (row.get("source") or "").strip()
    if v and v != "-":
        m = __import__("re").search(r"https?://([^/)\s]+)", v)
        return m.group(1) if m else v[:40]
    return os.path.basename(os.path.dirname(os.path.abspath(manifest)))

def load_manifests(paths):
    """(rows, refused) of acquisition manifests: TSV files with a header that has `path` and `sha256` columns.
    Each row gets `abs_path` (absolute, or relative to the manifest's directory; None for "-"), `source`
    and `manifest`. A file without such a header is refused with the reason."""
    import csv, os
    rows, refused = [], []
    for m in paths:
        try:
            with open(m, newline="") as stream:
                data = list(csv.DictReader(stream, delimiter="\t"))
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            refused.append((m, f"{type(error).__name__}")); continue
        if not data or "path" not in data[0] or "sha256" not in data[0]:
            refused.append((m, "no header with path and sha256 columns")); continue
        base = os.path.dirname(os.path.abspath(m))
        for row in data:
            p = (row.get("path") or "").strip()
            row["abs_path"] = None if p in ("", "-") else os.path.normpath(p if os.path.isabs(p) else os.path.join(base, p))
            row["sha256"] = (row.get("sha256") or "").strip().lower()
            row["source"], row["manifest"] = _source(row, m), m
            rows.append(row)
    return rows, refused

def records(path):
    """All records of an inventory (schema checked)."""
    return _records(path)
