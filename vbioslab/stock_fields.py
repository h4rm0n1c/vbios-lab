"""Stock-derived object-relative field facts for static analysis consumers.

The registry deliberately excludes BIT-owned OBJVBIOS fields: objvbios.py's
parser map remains the source of truth for those. This module overlays those
rows in queries so callers can use one class/offset lookup API.
"""
import json
import os

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "stock_fields.json"), encoding="utf-8") as _f:
    REGISTRY = json.load(_f)

STATUSES = {"merged", "pending", "n/a", "read", "reader", "comparison", "contested"}
for _row in REGISTRY:
    if _row.get("evidence_tag") not in {"D", "E", "I"}:
        raise ValueError(f"invalid evidence tag in stock field registry: {_row}")
    if _row.get("status") not in STATUSES:
        raise ValueError(f"invalid evidence status in stock field registry: {_row}")


def _offset(value):
    if value is None:
        return None
    return int(str(value), 0)


def lookup(object=None, offset=None, chip=None):
    """Return registry facts plus authoritative BIT-map facts for OBJVBIOS."""
    obj = str(object).strip() if object is not None else None
    off = _offset(offset)
    tag = str(chip).upper() if chip else None
    rows = [dict(r) for r in REGISTRY
            if (obj is None or r["object"].casefold() == obj.casefold())
            and (off is None or int(r["offset"], 0) == off)
            and (tag is None or tag in r["chips"])]
    if obj is None or obj.casefold() == "objvbios":
        from objvbios import MAP
        for source in MAP:
            if source.get("objvbios_offset") is None:
                continue
            source_offset = int(source["objvbios_offset"], 0)
            if off is not None and source_offset != off:
                continue
            rows.append({"object": "OBJVBIOS", "offset": hex(source_offset), "width": source["width"],
                         "name": source.get("vbioslab_name") or f"bit_{source['token']}_v{source['version']}_field_{source['field_index']}",
                         "meaning": "BIT parser field; objvbios_map.json is authoritative.",
                         "evidence_tag": source.get("evidence", "D"),
                         "citation": f"_nv037435rm BIT token {source['token']} v{source['version']}, field {source['field_index']}; objvbios_map.json",
                         "chips": ["all"], "status": "read", "source": "objvbios_map"})
    rows.sort(key=lambda r: (r["object"], int(r["offset"], 0), r.get("source", "registry")))
    return rows


def field_for(object, offset, chip=None):
    """Return a unique named fact, or None if the query is missing/ambiguous."""
    rows = lookup(object=object, offset=offset, chip=chip)
    names = {(r["name"], r["evidence_tag"]) for r in rows}
    if len(names) != 1:
        return None
    return rows[0]
