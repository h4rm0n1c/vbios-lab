"""MCP binding for the reusable Falcon code-section census."""
import program_census

S = {"type": "string"}
I = {"type": ["integer", "string"]}


def fw_program_census(program_id=None, family=None, opcode_form=None,
                      io_register=None, high_part=None, limit=100,
                      sources=None, index_path=None, chips=None, firmware_root=None):
    census = program_census.build_census(
        sources=tuple(sources or ("vbios", "stock", "firmware")),
        index_path=index_path, chips=tuple(chips or program_census.DEFAULT_STOCK_CHIPS),
        firmware_root=firmware_root)
    if any(x is not None for x in (program_id, family, opcode_form, io_register, high_part)):
        return program_census.query_census(census, program_id=program_id, family=family,
            opcode_form=opcode_form, io_register=io_register, high_part=high_part, limit=limit)
    return census


TOOLS = {
    "fw_program_census": (fw_program_census,
        "Deduplicate Falcon code sections across VBIOS, configured stock records and Linux firmware; return static provenance, segmentation evidence, reachable-code analysis, instruction sites, ancestry families and query results. Reachability and inferred semantics do not claim observed execution. Falcon inferred semantics, aperture modeling, and GV100 trace inputs are opt-in and off by default; unknown operations stop by default. Output includes short code-hash IDs, never firmware bytes or whole-image hashes.",
        {"program_id": S, "family": S, "opcode_form": S, "io_register": I, "high_part": I,
         "limit": {"type": "integer"}, "sources": {"type": "array", "items": S},
         "index_path": S, "chips": {"type": "array", "items": S}, "firmware_root": S}, [])
}
