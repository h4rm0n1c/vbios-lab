"""MCP binding for the reusable Falcon code-section census."""
import program_census

S = {"type": "string"}
I = {"type": ["integer", "string"]}

# Per-program fields kept in the unfiltered overview. Site lists, provenance contexts and
# segmentation details are only returned by a filtered query, so an overview stays small
# enough for an MCP client (the full census is tens of megabytes).
_SUMMARY_FIELDS = ("program_id", "family_id", "engine", "application", "target", "falcon_version",
                   "generations", "chips", "device_ids", "corpus_image_count", "source_context_counts",
                   "segmentation_confidence", "reachable_code")
_COUNTED_FIELDS = ("unnamed_sites", "io_accesses", "high_address_accesses",
                   "unresolved_data_accesses", "read_derived_data_accesses")
_LIST_PREVIEW = 5
OVERVIEW_DEFAULT_LIMIT = 25


def _summarise_value(value):
    """Replace long lists with a count and a short preview, recursively."""
    if isinstance(value, list):
        if len(value) <= _LIST_PREVIEW:
            return [_summarise_value(v) for v in value]
        return {"count": len(value), "first": [_summarise_value(v) for v in value[:_LIST_PREVIEW]]}
    if isinstance(value, dict):
        return {k: _summarise_value(v) for k, v in value.items()}
    return value


def _program_summary(program):
    out = {k: program[k] for k in _SUMMARY_FIELDS if k in program}
    code_size = (program.get("identity") or {}).get("code_size")
    if code_size is not None:
        out["code_size"] = code_size
    out["counts"] = {k: len(program.get(k) or []) for k in _COUNTED_FIELDS}
    return out


def census_overview(census, limit=100, offset=0):
    """Bounded overview of a census: totals, families and one page of program summaries."""
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    programs = census.get("programs", [])
    page = programs[offset:offset + limit]
    out = {k: v for k, v in census.items() if k not in ("programs", "families", "source_stats")}
    out["source_stats"] = _summarise_value(census.get("source_stats", {}))
    out["families"] = [{"family_id": f.get("family_id"), "member_count": len(f.get("members", [])),
                        **{k: v for k, v in f.items() if k not in ("family_id", "members")}}
                       for f in census.get("families", [])]
    out["programs"] = [_program_summary(p) for p in page]
    out["page"] = {"offset": offset, "limit": limit, "returned": len(page), "total": len(programs),
                   "next_offset": offset + limit if offset + limit < len(programs) else None}
    out["detail"] = ("Overview only. Query with program_id, family, opcode_form, io_register or high_part "
                     "for sites, provenance and accesses.")
    return out


def fw_program_census(program_id=None, family=None, opcode_form=None,
                      io_register=None, high_part=None, limit=None, offset=0,
                      sources=None, index_path=None, chips=None, firmware_root=None):
    census = program_census.build_census(
        sources=tuple(sources or ("vbios", "stock", "firmware")),
        index_path=index_path, chips=tuple(chips or program_census.DEFAULT_STOCK_CHIPS),
        firmware_root=firmware_root)
    if any(x is not None for x in (program_id, family, opcode_form, io_register, high_part)):
        return program_census.query_census(census, program_id=program_id, family=family,
            opcode_form=opcode_form, io_register=io_register, high_part=high_part,
            limit=100 if limit is None else limit)
    return census_overview(census, limit=OVERVIEW_DEFAULT_LIMIT if limit is None else limit, offset=offset)


TOOLS = {
    "fw_program_census": (fw_program_census,
        "Deduplicate Falcon code sections across VBIOS, configured stock records and Linux firmware; return static provenance, segmentation evidence, reachable-code analysis, instruction sites, ancestry families and query results. Without a filter it returns a bounded overview (totals, families and one page of program summaries; limit (default 25) and offset page through programs); filter by program_id, family, opcode_form, io_register or high_part for sites, provenance and accesses. Reachability and inferred semantics do not claim observed execution. Falcon inferred semantics, aperture modeling, and GV100 trace inputs are opt-in and off by default; unknown operations stop by default. Output includes short code-hash IDs, never firmware bytes or whole-image hashes.",
        {"program_id": S, "family": S, "opcode_form": S, "io_register": I, "high_part": I,
         "limit": {"type": "integer"}, "offset": {"type": "integer"}, "sources": {"type": "array", "items": S},
         "index_path": S, "chips": {"type": "array", "items": S}, "firmware_root": S}, [])
}
