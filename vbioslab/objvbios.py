#!/usr/bin/env python3
"""Stock OBJVBIOS fields: which BIT token field the 580.178.04 parser stores at an OBJVBIOS offset, which stock
getters read it, whether they apply the expansion adjustment, and the value stock would hold for a given image.

    python3 -m vbioslab objvbios OFFSET|NAME|FUNCTION [IMAGE]

The map (objvbios_map.json) comes from a read-only Ghidra reading of the BIT parser _nv037435rm and a sweep of the
_nv0600* getters (2026-12-17; evidence D = read from the store/getter, I = no destination found). Rows with
objvbios_offset null are payload fields the parser unpacks but does not store. Not every token is mapped: B, C, M,
P (v1, v2), V are; I, S, D, d, p, u and others are not (see the notes in the research report).

With an image: the token's payload is read from the BIT directory, a field exists when the payload holds it (P v2:
when the stock size ladder's format at this payload size has that many dwords), and for getters that adjust,
the returned value is `stored + (+0x124c)` when `stored > (+0x1250)` (_nv060038rm), with +0x1250/+0x124c derived
from the image chain as stock does (container.stock_expansion_fields).
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bit, container, profile as vprofile
from container import u8, u16

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "objvbios_map.json")) as _f:
    MAP = json.load(_f)
LADDER = next((r["size_ladder"] for r in MAP if r.get("size_ladder")), [])

def _off(v):
    return None if v in (None, "null") else (int(v, 0) if isinstance(v, str) else int(v))

def lookup(query):
    """Rows matching an OBJVBIOS offset (hex: 0x3f4, +0x3f4 or 3f4), a stock function (_nv060038rm) or a
    vbios-lab field name (memory_clock_table_ptr)."""
    q = str(query).strip()
    if q.startswith("_nv"):
        return [r for r in MAP if q in (r.get("consumers") or [])]
    if re.fullmatch(r"\+?(0x)?[0-9a-fA-F]+", q):
        want = int(q.lstrip("+"), 16)
        return [r for r in MAP if _off(r.get("objvbios_offset")) == want]
    return [r for r in MAP if r.get("vbioslab_name") == q]

def p2_field_count(size):
    """Dwords the stock P v2 ladder unpacks for a payload of this size (largest min_size <= size)."""
    best = None
    for step in LADDER:
        if step["min_size"] <= size and (best is None or step["min_size"] > best["min_size"]):
            best = step
    return int(re.match(r"(\d+)", best["format"]).group(1)) if best else 0

def _image(path):
    with open(path, "rb") as f:
        b = f.read()
    p = vprofile.build(path)
    c = p["containers"]
    base = c.get("prefix_bytes") or 0
    e = c.get("expansion") or {}
    exp = (e.get("image0_end", 0), e.get("delta", 0))
    imgs, _notes = container.chain(b, base)
    first = imgs[0] if imgs else {}
    # The same window inventory.py uses, so this reads the BIT header the profile decodes.
    end = base + max(first.get("length") or 0, (first.get("pcir_blocks") or 0) * 512) if first.get("length") else len(b)
    return b, base, exp, bit.directory(b, base, exp, min(end, len(b))), container.stock_expansion_fields(c.get("images"))

def values(path, rows=None):
    """For each mapped row: the stored value in this image and, for adjusting getters, the getter's result,
    with image and file offsets. A token absent from the image, or a field past its payload, gives present=false."""
    b, base, exp, bd, fields = _image(path)
    toks, dups = {}, set()
    for t in (bd or {}).get("tokens", []):
        # First occurrence, as bit.decode_tokens does. Whether stock's parser keeps the first or the last of
        # duplicate tokens is not established; such fields carry duplicate_token = true.
        if (t["id"], t["version"]) in toks:
            dups.add((t["id"], t["version"]))
        else:
            toks[(t["id"], t["version"])] = t
    out = []
    for r in rows if rows is not None else MAP:
        if _off(r.get("objvbios_offset")) is None:
            continue
        t = toks.get((r["token"], r["version"]))
        row = {"objvbios_offset": r["objvbios_offset"], "token": r["token"], "version": r["version"],
               "field_index": r["field_index"], "vbioslab_name": r.get("vbioslab_name"), "consumers": r.get("consumers"),
               "expansion_adjusted": r.get("expansion_adjusted")}
        size = (t or {}).get("size") or 0
        present, reason = True, None
        if t is None:
            present, reason = False, "token %s v%d not in this image" % (r["token"], r["version"])
        elif r["payload_offset"] + r["width"] > size:
            present, reason = False, "payload is %d bytes; the field needs %d" % (size, r["payload_offset"] + r["width"])
        elif r["token"] == "P" and r["version"] == 2 and r["field_index"] >= p2_field_count(size):
            present, reason = False, "stock ladder unpacks %d dwords at payload size %d" % (p2_field_count(size), size)
        row["present"] = present
        if reason:
            row["absent_reason"] = reason
        if (r["token"], r["version"]) in dups:
            row["duplicate_token"] = True
        if present:
            at = base + t["rel"] + r["payload_offset"]
            raw = b[at:at + r["width"]]
            v = int.from_bytes(raw, "little") if len(raw) == r["width"] else None
            row["stored"] = None if v is None else "0x%x" % v
            row["stored_zero"] = v == 0
            if v is not None and r.get("expansion_adjusted") is not None:
                got = container.stock_getter(v, fields) if r["expansion_adjusted"] else v
                row["getter_returns"] = "0x%x" % got
                row["image_offset"] = "0x%x" % got if got else None
                row["file_offset"] = "0x%x" % (got + base) if got else None
        out.append(row)
    return {"image": path, "stock_0x1250": "0x%x" % fields[0], "stock_0x124c": "0x%x" % fields[1], "fields": out}

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 2):
        print(__doc__)
        return 2
    rows = lookup(argv[0])
    print(json.dumps(values(argv[1], rows) if len(argv) == 2 else rows, indent=1))
    return 0

if __name__ == "__main__":
    sys.exit(main())
