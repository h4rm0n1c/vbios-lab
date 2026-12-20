"""Bounded, progressive MCP views over the Falcon program census."""
import json

import program_census

S = {"type": "string"}
I = {"type": ["integer", "string"]}
DETAIL_BUDGET = 24 * 1024  # full JSON-RPC envelope, including pretty text escaped by MCP
_WIRE_ID_RESERVE = 512  # room for client IDs and envelope variation beyond the sizing fixture
MAX_LIMIT = 1000
DEFAULT_LIMIT = 25
SECTIONS = ("provenance", "segmentation_fields", "opcode_histogram", "unnamed_sites", "io_accesses",
            "high_address_accesses", "unresolved_data_accesses", "read_derived_data_accesses")
SECTION_FIELDS = {
    "provenance": ("source", "chip", "generation", "engine", "application", "application_id", "target", "target_id",
                   "falcon_version", "version_method", "firmware_version", "segmentation_confidence", "dmem_size", "base", "entry_points", "segmentation_fields", "provenance"),
    "unnamed_sites": ("pc", "form", "listing", "bytes", "context"),
    "io_accesses": ("pc", "operation", "register", "register_hex", "register_name", "listing", "resolution", "value_register", "value", "value_hex", "value_resolution"),
    "high_address_accesses": ("pc", "operation", "width", "address", "address_hex", "address_register", "address_offset", "address_source", "high_part", "low_part", "dmem_threshold", "threshold_rule", "listing", "context"),
    "unresolved_data_accesses": ("pc", "operation", "width", "address", "address_hex", "address_register", "address_offset", "address_source", "listing", "context"),
    "read_derived_data_accesses": ("pc", "operation", "width", "address_register", "read_origins", "known_high_parts", "source_contexts", "listing", "context"),
}
VIEWS = ("programs", "families", "family", "program", "sites", "decode_failures", "source_errors")
PROGRAM_FIELDS = ("program_id", "family_id", "engine", "application", "target", "falcon_version", "generations",
                  "chips", "device_ids", "corpus_image_count", "segmentation_confidence", "reachable_code")
SITE_FILTERS = ("family", "engine", "chip", "opcode_form", "io_register", "high_part")
_CENSUS_CACHE = {}


def _summary(p):
    identity = p.get("identity") or {}
    reach = p.get("reachable_code") or {}
    return {**{k: p[k] for k in PROGRAM_FIELDS if k in p},
            "code_size": identity.get("code_size"),
            "reachable_code": {k: reach[k] for k in ("bytes", "instructions", "coverage") if k in reach},
            "section_counts": {k: len(p.get(k) or []) if isinstance(p.get(k), list) else
                                len(p.get(k) or {}) if isinstance(p.get(k), dict) else 0 for k in SECTIONS}}


def _page(items, limit, offset):
    total = len(items)
    return items[offset:offset + limit], {"offset": offset, "limit": limit,
        "returned": max(0, min(limit, total-offset)), "total": total,
        "next_offset": offset + limit if limit > 0 and offset + limit < total else None}


def _clip(value, fields=None):
    raw = json.dumps(value, separators=(",", ":"), default=str)
    identity = {k: value[k] for k in ("pc", "form", "operation", "category", "program_id") if isinstance(value, dict) and k in value}
    return {"_clipped": True, "original_bytes": len(raw.encode()), "identity": identity,
            "omitted_fields": fields or list(value) if isinstance(value, dict) else [],
            "preview": raw[:700], "full_detail": "Use python3 -m vbioslab program-census or the program_census library."}


def _bounded(result):
    """Trim item pages to budget; clip a single oversized item explicitly."""
    result["budget_bytes"] = DETAIL_BUDGET
    result["budget_shortened"] = False
    def wire_size(value):
        inner = json.dumps(value, indent=1, default=str)
        envelope = {"jsonrpc": "2.0", "id": 9999,
                    "result": {"content": [{"type": "text", "text": inner}]}}
        return len(json.dumps(envelope, default=str).encode())
    items_key = next((k for k in ("programs", "families", "members", "items", "sites") if isinstance(result.get(k), list)), None)
    if not items_key:
        return result
    original = result[items_key]
    kept = []
    for item in original:
        candidate = dict(result, **{items_key: kept + [item]})
        if wire_size(candidate) <= DETAIL_BUDGET - _WIRE_ID_RESERVE:
            kept.append(item)
        elif not kept:
            kept.append(_clip(item))
            result["budget_shortened"] = True
            break
        else:
            result["budget_shortened"] = True
            break
    if len(kept) < len(original):
        result["budget_shortened"] = True
    result[items_key] = kept
    page = result.get("page")
    if page and result["budget_shortened"]:
        page["returned"] = len(kept)
        nxt = page["offset"] + len(kept)
        page["next_offset"] = nxt if nxt < page["total"] else None
    return result


def _family_id(p):
    return str(p.get("family_id") or "")


def census_overview(census):
    stats = census.get("source_stats") or {}
    source_counts = {}
    for source, fields in (("vbios", ("images", "conflicts_excluded", "tables", "errors")),
                           ("stock", ("record_counts", "unsegmented", "errors")),
                           ("firmware", ("files", "unsegmented", "errors"))):
        row = stats.get(source) or {}
        clean = {}
        for field in fields:
            value = row.get(field)
            if isinstance(value, list): clean[field] = len(value)
            elif isinstance(value, dict): clean[field] = {str(k): v for k, v in value.items() if isinstance(v, (int, float, str, bool))}
            elif isinstance(value, (int, float, str, bool)): clean[field] = value
        source_counts[source] = clean
    return {"schema": census.get("schema"), "algorithm": census.get("algorithm"),
        "totals": {"programs": len(census.get("programs", [])), "families": len(census.get("families", [])),
                   "decode_successes": census.get("decode_successes", 0), "decode_failures": len(census.get("decode_failures", [])),
                   "family_edges": census.get("family_edges", sum(len(x.get("members", [])) for x in census.get("families", [])))},
        "source_counts": source_counts,
        "views": {"programs": "limit, offset; filters family/engine/chip/opcode_form/io_register/high_part",
                  "families": "limit, offset", "family": "family, limit, offset", "program": "program_id; optional section, limit, offset",
                  "sites": "filters, limit, offset", "decode_failures": "limit, offset", "source_errors": "limit, offset"},
        "detail_budget_bytes": DETAIL_BUDGET,
        "full_detail": "Use python3 -m vbioslab program-census or program_census library for full records."}


def _program(census, key):
    key = str(key).strip().lower()
    exact = [p for p in census.get("programs", []) if p.get("program_id", "").lower() == key]
    matches = exact or [p for p in census.get("programs", []) if p.get("program_id", "").lower().startswith(key)]
    if not matches:
        raise ValueError("program_id did not match any program")
    if len(matches) > 1:
        raise ValueError("ambiguous program_id prefix; provide a longer prefix")
    return matches[0]


def _match_filters(p, args):
    if args.get("family") and _family_id(p).lower() != args["family"].lower(): return False
    if args.get("engine") and args["engine"].lower() not in [str(x).lower() for x in (p.get("engine") or [])]: return False
    if args.get("chip") and args["chip"].lower() not in [str(x).lower() for x in (p.get("chips") or [])]: return False
    if args.get("opcode_form") and args["opcode_form"] not in (p.get("opcode_histogram") or {}): return False
    for arg, section, field in (("io_register", "io_accesses", "register"), ("high_part", "high_address_accesses", "high_part")):
        if args.get(arg) is not None:
            val = int(args[arg], 0) if isinstance(args[arg], str) else int(args[arg])
            expected = val if arg == "io_register" else f"0x{val:x}"
            if not any(x.get(field) == expected for x in p.get(section, [])): return False
    return True


def _site_summary(site, category):
    fields = {"unnamed_sites": ("pc", "form", "listing", "bytes"),
              "io_accesses": ("pc", "operation", "register", "register_hex", "register_name", "resolution", "value", "value_hex"),
              "high_address_accesses": ("pc", "operation", "high_part", "address", "address_hex", "width"),
              "unresolved_data_accesses": ("pc", "operation", "width", "address_source", "address_register", "address_offset"),
              "read_derived_data_accesses": ("pc", "operation", "width", "address", "address_hex", "read_origins", "known_high_parts")}[category]
    return {k: site[k] for k in fields if k in site}


def fw_program_census(view=None, program_id=None, family=None, section=None, opcode_form=None, io_register=None,
                      high_part=None, engine=None, chip=None, limit=DEFAULT_LIMIT, offset=0,
                      sources=None, index_path=None, chips=None, firmware_root=None):
    source_key = tuple(sources or ("vbios", "stock", "firmware"))
    chip_key = tuple(chips or program_census.DEFAULT_STOCK_CHIPS)
    key = (source_key, index_path, chip_key, firmware_root)
    if key not in _CENSUS_CACHE:
        _CENSUS_CACHE.clear()  # keep at most one corpus resident in addition to active result
        _CENSUS_CACHE[key] = program_census.build_census(sources=source_key,
            index_path=index_path, chips=chip_key, firmware_root=firmware_root)
    census = _CENSUS_CACHE[key]
    args = locals()
    # Empty strings are absent; numbers remain valid zero filters.
    for k, v in list(args.items()):
        if isinstance(v, str) and not v.strip(): args[k] = None
    if args["view"] is None: return census_overview(census)
    if args["view"] not in VIEWS: raise ValueError("unknown view; valid views: " + ", ".join(VIEWS))
    limit = max(0, min(int(args["limit"]), MAX_LIMIT)); offset = max(0, int(args["offset"]))
    ps = census.get("programs", []); fams = census.get("families", [])
    view = args["view"]
    if view == "programs":
        items = [_summary(p) for p in ps if _match_filters(p, args)]
        items, page = _page(items, limit, offset); return _bounded({"view": view, "programs": items, "page": page})
    if view == "families":
        items = [{"family_id": f.get("family_id"), "member_count": len(f.get("members", [])),
                  **{k: f[k] for k in ("method", "relationship", "threshold") if k in f}} for f in fams]
        items, page = _page(items, limit, offset); return _bounded({"view": view, "families": items, "page": page})
    if view == "family":
        key = str(args["family"] or "").lower()
        if not key: raise ValueError("family is required for view=family")
        members = next((f.get("members", []) for f in fams if str(f.get("family_id") or "").lower() == key), None)
        if members is None: raise ValueError("unknown family")
        items, page = _page(members, limit, offset); return _bounded({"view": view, "family": key, "members": items, "page": page})
    if view == "program":
        if not args["program_id"]: raise ValueError("program_id is required for view=program")
        p = _program(census, args["program_id"])
        if args["section"]:
            if args["section"] not in SECTIONS: raise ValueError("unknown section; valid sections: " + ", ".join(SECTIONS))
            data = p.get(args["section"]) or []
            items = list(data.items()) if isinstance(data, dict) else data
            if args["section"] in SECTION_FIELDS:
                allowed = SECTION_FIELDS[args["section"]]
                items = [{k: ({n: v for n, v in item[k].items() if n in ("image", "device", "subsystem") and isinstance(v, (str, int, float, bool, type(None)))}
                               if args["section"] == "provenance" and k == "provenance" and isinstance(item.get(k), dict)
                               else {n: item[k][n] for n in ("code_start", "descriptor_version", "dmem_load_size", "dmem_offset", "imem_load_size", "stored_size", "uncompressed_size") if n in item[k]}
                               if args["section"] == "provenance" and k == "segmentation_fields" and isinstance(item.get(k), dict)
                               else item[k]) for k in allowed if k in item} if isinstance(item, dict) else item for item in items]
            items, page = _page(items, limit, offset)
            return _bounded({"view": view, "program_id": p["program_id"], "section": args["section"], "items": items, "page": page})
        return _bounded({"view": view, **_summary(p)})
    if view == "sites":
        sites = []
        for p in ps:
            if not _match_filters(p, args): continue
            for category in ("unnamed_sites", "io_accesses", "high_address_accesses", "unresolved_data_accesses", "read_derived_data_accesses"):
                for site in p.get(category, []):
                    if args.get("opcode_form") and site.get("form") != args["opcode_form"]: continue
                    if args.get("io_register") is not None:
                        iv = int(args["io_register"], 0) if isinstance(args["io_register"], str) else int(args["io_register"])
                        if site.get("register") != iv: continue
                    if args.get("high_part") is not None:
                        hv = int(args["high_part"], 0) if isinstance(args["high_part"], str) else int(args["high_part"])
                        if site.get("high_part") != f"0x{hv:x}": continue
                    sites.append({"program_id": p["program_id"], "family_id": p.get("family_id"), "category": category,
                                  **_site_summary(site, category)})
        items, page = _page(sites, limit, offset); return _bounded({"view": view, "sites": items, "page": page})
    if view == "decode_failures":
        items = [{k: row[k] for k in ("program_id", "reason") if k in row}
                 for row in census.get("decode_failures", []) if isinstance(row, dict)]
    else:
        items = [{"source": source, **{k: error[k] for k in ("path", "file", "image", "kind", "error", "message", "reason", "record", "chip") if k in error}}
                 for source, row in (census.get("source_stats") or {}).items()
                 for error in (row.get("errors") or []) if isinstance(error, dict)]
    items, page = _page(items, limit, offset)
    return _bounded({"view": view, "items": items, "page": page})


TOOLS = {"fw_program_census": (fw_program_census,
    "Progressive Falcon census. No arguments returns compact aggregate totals and view guidance. Explicit views: " + ", ".join(VIEWS) +
    ". Detail pages use limit/offset; escaped MCP response budget is 24 KiB and may shorten a page. Use the CLI/library for full details.",
    {"view": S, "program_id": S, "family": S, "section": S, "opcode_form": S, "io_register": I, "high_part": I,
     "engine": S, "chip": S, "limit": {"type": "integer"}, "offset": {"type": "integer"},
     "sources": {"type": "array", "items": S}, "index_path": S, "chips": {"type": "array", "items": S}, "firmware_root": S}, [])}
