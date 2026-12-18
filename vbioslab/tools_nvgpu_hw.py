"""MCP tools for NVIDIA's public nvgpu hardware-header oracle."""
import nvgpu_hw

def t_nvgpu_hw(name=None, address=None, value=None, chip=None, unit=None, limit=100):
    return nvgpu_hw.lookup(name=name, address=address, value=value, chip=chip, unit=unit, limit=limit)

def t_nv_names_check(paths, chips=None):
    return nvgpu_hw.check(paths, chips=chips)

TOOLS = {
    "nvgpu_hw": (t_nvgpu_hw, "Search configured NVIDIA nvgpu hardware headers by macro name, register address, or enum-like value; every result cites chip/header/line.",
                 {"name":{"type":"string"},"address":{"type":"string"},"value":{"type":"string"},"chip":{"type":"string"},"unit":{"type":"string"},"limit":{"type":"integer"}}, []),
    "nv_names_check": (t_nv_names_check, "Compare Rust/C numeric constants in source paths with the configured nvgpu headers. Reports verified name/value or register-name conflicts, ambiguous candidates separately, and unknowns separately.",
                       {"paths":{"type":"array","items":{"type":"string"}},"chips":{"type":"array","items":{"type":"string"}}}, ["paths"]),
}
