"""MCP binding of the power counter calculator (vbioslab/power_counter.py)."""
import power_counter


def t_power_counter(image, mv, temperature_c, leakage_ma=None, fuses=None):
    import mcp_server
    try:
        values = {k if type(k) is int else int(k, 0): v for k, v in (fuses or {}).items()}
        if any(type(v) is not int or v < 0 for v in values.values()):
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        return {"evidence_status": "not_available", "reason": "fuses: field ids and values must be whole numbers, 0 or more"}
    try:
        return dict(power_counter.from_file(mcp_server.image_path(image), mv, temperature_c, leakage_ma, values), evidence_status="found")
    except power_counter.Refused as x:
        return {"evidence_status": "not_available", "reason": str(x)}


TOOLS = {"vbios_power_counter": (t_power_counter,
    "Register words that stock gives the power counter in the GPU for one core voltage and temperature, computed from the "
    "VBIOS and the leakage current of the chip: configuration, factor and shift, leakage, limits, and the register to read "
    "with its unit (Maxwell and Pascal; other chips are refused with a reason). Without a leakage current the reply gives the "
    "other words and names the fuse fields. An offline derivation in the PMU firmware's own arithmetic, not a capture. "
    "Which boards have a sensor chip, a counter or both: field power_sensing.kind in vbios_census and vbios_select.",
    {"image": {"type": "string"}, "mv": {"type": "number"}, "temperature_c": {"type": "number"},
     "leakage_ma": {"type": "number"}, "fuses": {"type": "object"}},
    ["image", "mv", "temperature_c"])}
