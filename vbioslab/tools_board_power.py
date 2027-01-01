"""MCP binding of the board power calculator (vbioslab/board_power.py)."""
import board_power


def t_board_power(image, readings=None, pstate=None):
    import mcp_server
    try:
        return dict(board_power.from_file(mcp_server.image_path(image), readings, pstate), evidence_status="found")
    except board_power.Refused as x:
        return {"evidence_status": "not_available", "reason": str(x)}


TOOLS = {"vbios_board_power": (t_board_power,
    "How NVIDIA's driver makes the board power of a card, and whether nvidia-smi shows it or [N/A], and why (Maxwell, Pascal, Volta). "
    "With sensor readings: the power of each channel in the PMU firmware's own arithmetic. Without: how each channel is made "
    "and which readings it needs. To find boards: power_sensing.nvidia_smi_power and "
    "power_sensing.board_power_sensors in vbios_census and vbios_select.",
    {"image": {"type": "string"}, "readings": {"type": "object"}, "pstate": {"type": ["string", "integer"]}},
    ["image"])}
