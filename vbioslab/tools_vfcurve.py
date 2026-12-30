"""MCP binding of the voltage/frequency evaluator (vbioslab/vfcurve.py)."""
import vfcurve


def t_vf_curve(image, mhz=None, mv=None, clocks=None, fuses=None, temperature_c=None, pairs=None,
               pair_kind="curve_point", slave_rule="ratio_before_rounding", rail=0, pstate=None):
    import mcp_server
    return vfcurve.from_file(mcp_server.image_path(image), mhz=mhz, mv=mv, clocks=clocks, fuses=fuses,
                             temperature_c=temperature_c, pairs=pairs, pair_kind=pair_kind, slave_rule=slave_rule,
                             rail=rail, pstate=pstate)


TOOLS = {"vbios_vf_curve": (t_vf_curve,
    "What rail voltage one VBIOS image asks for at a clock, or what clock it asks for at a voltage (offline; Kepler, "
    "Maxwell, GP102..GP108 and GV100, others are refused with a reason). Give at most one of mhz (GPC domain; "
    "slaves follow by VBIOS ratio), mv, or clocks ({domain: MHz}, independent domains, also above stock: rail needed per "
    "domain, which domain sets it, state against the VBIOS voltage limits, extrapolation flagged); none gives a short "
    "curve. Domain units are the image's (GPC2CLK, up to GP10x, is twice the GPC clock). Kepler and Maxwell: core clock "
    "only, pstate (15 is P0, the default), fuses {speedo: 1..4095, speedo_version}; without the speed fuse the reply is the range that the "
    "VBIOS allows; pairs need temperature_c. Boards with two rails: rail 0 or 1. Unread fuse values and temperature give "
    "[min, max] over their clamps, never one value; pairs measured on the card fit one unread fuse and report all values "
    "that reproduce them and how many pairs are free tests. evidence_status not_available: chip or tables refused; "
    "not_found: no fuse value reproduces the pairs. A curve voltage is what stock asks for, not a proof of stability.",
    {"image": {"type": "string"}, "mhz": {"type": "number"}, "mv": {"type": "number"}, "clocks": {"type": "object"},
     "fuses": {"type": "object"}, "temperature_c": {"type": "number"}, "pairs": {"type": "array"},
     "pair_kind": {"type": "string", "enum": list(vfcurve.PAIR_KINDS)},
     "slave_rule": {"type": "string", "enum": list(vfcurve.SLAVE_RULES)},
     "rail": {"type": "integer", "enum": [0, 1]}, "pstate": {"type": "integer"}}, ["image"])}
