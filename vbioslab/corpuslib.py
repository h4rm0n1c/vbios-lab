"""Shared helpers: public table names, the extent rule, inventory loading."""
import hashlib, json, os
NAMES = {  # names envytools nvbios prints for BIT 'P' version 2 pointers (public layout, not stock-derived)
    "0x00": "PERFORMANCE", "0x04": "MEMORY TIMINGS MAPPING", "0x08": "MEMORY TIMINGS", "0x0c": "VOLTAGE", "0x10": "THERMAL",
    "0x14": "THERMAL DEVICES", "0x20": "VOLT MAPPING", "0x24": "VENTURA", "0x28": "POWER SENSE", "0x2c": "POWER BUDGET",
    "0x30": "BOOST", "0x34": "CSTEP", "0x38": "POWER BASE CLOCK (virtual P-state)", "0x3c": "POWER TOPOLOGY", "0x40": "POWER LEAKAGE",
    "0x44": "PERF TEST SPEC", "0x48": "THERMAL CHANNEL", "0x4c": "THERMAL ADJUSTMENT", "0x50": "THERMAL POLICY",
    "0x54": "PSTATE MEMORY CLK FREQ", "0x58": "FAN COOLERS", "0x5c": "POWER FAN_MGMT", "0x60": "DI/DT", "0x64": "FAN TEST"}
_cache = {}

def file_bytes(r):
    """The bytes of record `r`'s file, checked against the record's SHA-256: a file that changed since the
    inventory (or another file at the same path) is refused, never compared under the old identity."""
    b = _cache.get(r["sha256"])
    if b is None:
        with open(r["path"], "rb") as stream:
            b = stream.read()
        if hashlib.sha256(b).hexdigest() != r["sha256"]:
            raise ValueError(f"{r['path']}: content differs from the inventory (sha256 {r['sha256']})")
        _cache[r["sha256"]] = b
    return b

def window(r, off):
    """Bytes from the table to the next referenced structure (any BIT token data or 'P' table above it). An
    upper bound of the table: it can include padding, never a named neighbour. Image-relative offsets."""
    t = r["observed"]["P"]["tables"].get(off)
    if not t: return None
    b = file_bytes(r)
    starts = [v["rel"] for v in r["observed"]["P"]["tables"].values()] + [k["rel"] for k in r["bit"]["tokens"]]
    nxt = min((p for p in starts if p > t["rel"]), default=t["rel"] + 256)
    return b[r["prefix_bytes"] + t["rel"]:r["prefix_bytes"] + nxt]

def _records(path):
    """Records of an inventory file of schema vbios-lab/inventory/2. Older inventories must be re-made."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"inventory not found: {path}; set VBIOSLAB_INDEX or run 'python3 -m vbioslab inventory OUT.json DIR...'")
    with open(path) as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("schema") != "vbios-lab/inventory/2":
        raise SystemExit(f"{path}: not a vbios-lab/inventory/2 file; re-run 'vbios-lab inventory' (see README, schema 2)")
    return data["records"]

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
