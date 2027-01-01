"""MCP binding of the memory switch register words (vbioslab/memprog.py)."""
import memprog


def t_memprog(image, strap, mhz):
    import mcp_server
    try:
        return dict(memprog.build(mcp_server.image_path(image), strap, mhz), evidence_status="found")
    except memprog.Refused as x:
        return {"evidence_status": "not_available", "reason": str(x)}


TOOLS = {"vbios_memprog": (t_memprog,
    "Register words that stock's memory switch script writes for one strap value and memory clock, computed from the VBIOS: "
    "timing registers, mode register fields, control register bits, memory voltage lines, memory PLL and spread coefficients (Maxwell and "
    "GP102..GP108 with GDDR5 or GDDR5X; other boards are refused with a reason). Each row has a mask: other bits are not derived. "
    "`extra_training` says if the first switch trains the link once more. `not_derived` names what is left out (order, waits, some registers). An offline derivation, not a "
    "capture and not proof that a clock is safe. The strap is a hardware value: `strap_register` says where stock reads it.",
    {"image": {"type": "string"}, "strap": {"type": "integer", "minimum": 0, "maximum": 31},
     "mhz": {"type": "integer", "description": "Memory clock in MHz as in the Memory Clock Table, e.g. 2700."}},
    ["image", "strap", "mhz"])}
