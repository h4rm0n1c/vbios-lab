"""The board power as NVIDIA's driver makes it from the sensor values, and whether nvidia-smi shows it.

    vbios-lab board-power FILE [--reading SENSOR.INPUT=MW[,MA,MV] ...] [--pstate P0] [--json OUT]

The Power Topology table says how: a channel is one input of a sensor, a sum of channels, or an estimate from the VBIOS, each
with a slope and an offset. The arithmetic is that of the PMU firmware of stock 580.178.04. Without readings the reply says
which values it needs. docs/board-power.md has the rules, the comparison and the limits.
"""
import json, os, sys
if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pwrtables import ONE
from power_counter import Refused

U32 = 0xffffffff
# stock sets "no board power" for these GP107 boards itself when the VBIOS is older than the build (`_nv051722rm`, list at .data+0xfe7700)
NOT_SHOWN = {"G210-0000": 0x01582e61, "G210-0001": 0x01582e61, "G212-0500": 0x015d3b1b, "G212-0501": 0x015d3b1b, "G212-0502": 0x015d3b1b}
GENERATIONS = ("Maxwell1", "Maxwell2", "Pascal", "Volta")
ESTIMATES = ("GM107", "GM108", "GP102", "GP104", "GP106", "GP107", "GP108")     # the firmware of these chips was read for types 3 and 4

def _by_index(rows):
    return {r["index"]: r for r in rows or () if not r.get("skipped_by_stock")}

def shown(decoded, generation, family=None):
    """(True, False or None for not known, reason): the checks of NVML (nvmlDeviceGetPowerUsage) in its order."""
    if generation not in GENERATIONS:
        return None, "the rule was read for Maxwell, Pascal and Volta (driver 580)"
    policy, topology = decoded.get("power_policy") or {}, decoded.get("power_topology") or {}
    for name, t in (("Power Policy", policy), ("Power Topology", topology)):
        if t.get("status") != "decoded":
            return None, "%s table: %s" % (name, t.get("reason") or t.get("status") or "absent")
    i = ((decoded.get("bit") or {}).get("i") or {}).get("fields") or {}
    if policy["version"] >= 0x30:
        if policy["header"].get("hide_board_power"):
            return False, "the Power Policy table says not to show the board power (header byte 0x25, bit 0)"
        if family == "GP107" and 0 < (i.get("build_number") or 0) < NOT_SHOWN.get(i.get("board_project"), 0):
            return False, "NVIDIA's driver hides the board power of board %s with a VBIOS of this age" % i["board_project"]
    index = topology["header"].get("total_board_channel_index")
    if index is None:
        return False, "the Power Topology table has no channel for the board power"
    if index not in _by_index(topology["channels"]):
        return None, "the board channel %d is not in use" % index
    return True, "channel %d is the board power" % index

def _sources(topology, index, seen=()):
    """Sensor inputs, as (sensor, input), that a channel is made of."""
    c = _by_index(topology["channels"]).get(index)
    if c is None or index in seen: return []
    if c["type"] in (1, 5): return [(c["sensor_index"], c["provider_index"])]
    if c["type"] != 2: return []
    rels, (first, last) = _by_index(topology["relationships"]), c["relationship_range"]
    return [s for k in range(first, last + 1) if k in rels for s in _sources(topology, rels[k]["channel_index"], seen + (index,))]

def summary(decoded, generation, family=None):
    """What `power_sensing` says about the board power."""
    yes, why = shown(decoded, generation, family)
    out = {"nvidia_smi_power": {True: "shown", False: "not shown", None: "not known"}[yes], "nvidia_smi_reason": why}
    t = decoded.get("power_topology") or {}
    index = (t.get("header") or {}).get("total_board_channel_index") if t.get("status") == "decoded" else None
    if index is not None:
        sensors = sorted({s for s, _ in _sources(t, index)})
        out.update(board_channel_index=index, board_power_sensors=sensors)
        if len(sensors) > 1:
            out["flag"] = "the board power needs %d sensors (%s): one of them alone gives only a part" % (len(sensors), ", ".join(map(str, sensors)))
    return out

# ---------------------------------------------------------------- the arithmetic: power in mW, current in mA, voltage in mV

def times(value, factor):
    """20.12 fixed point, rounded to nearest."""
    return value * factor + 0x800 >> 12

def _fit(x):
    if not 0 <= x <= U32: raise Refused("a value does not fit in 32 bits")
    return x

def _corrected(c, v2, s):
    """Slope and offset of the row: table 1.0 on the power; table 2.0 on the current, and the power follows from it."""
    if "power_slope" in c and v2:
        raise Refused("slope and offset on the power in a table 2.0: not read in the firmware")
    what, unit = ("current", "ma") if v2 else ("power", "mw")
    slope, offset = round(c.get(what + "_slope", 1) * ONE), c.get("%s_offset_%s" % (what, unit), 0)
    if (slope, offset) == (ONE, 0): return s
    if not v2: return {"mw": _fit(max(times(s["mw"], slope) + offset, 0)), "ma": None, "mv": None}
    if s["ma"] is None or s["mv"] is None: raise Refused("its slope or offset needs the current and the voltage too")
    ma = _fit(max(times(s["ma"], slope) + offset, 0))
    return {"mw": _fit((ma * s["mv"] + 500) // 1000), "ma": ma, "mv": s["mv"]}

def _estimate(c, pstate):
    """Type 4: a power for the first P-state and the slower ones, one for the P-states up to the second, none for a faster one."""
    uv, rows = c["fixed_voltage_uv"], c["pstates"]
    states = [15 - r["pstate_id"] for r in rows]
    if any("power_mw" not in r or not 0 <= s <= 15 for r, s in zip(rows, states)): raise Refused("estimate without two P-states and powers")
    if states[0] < states[1]: raise Refused("the faster P-state is first (stock refuses the row)")
    if not uv: raise Refused("estimate at 0 V")
    if pstate is None: raise Refused("needs the P-state")
    mw = rows[0]["power_mw"] if pstate >= states[0] else rows[1]["power_mw"] if pstate >= states[1] else 0
    return {"mw": mw, "ma": (uv // 2 + mw * 1000) // uv * 1000, "mv": (uv + 500) // 1000}      # whole amperes, as stock

class Board:
    def __init__(self, decoded, family, readings, pstate):
        t = decoded["power_topology"]
        self.v2, self.family, self.readings, self.pstate = t["version"] >= 0x20, family, readings, pstate
        self.channels, self.relationships = _by_index(t["channels"]), _by_index(t["relationships"])

    def source(self, index):
        c = self.channels.get(index)
        if c is None: raise Refused("channel %d is not in use" % index)
        t = c["type"]
        if t in (3, 4) and self.family not in ESTIMATES: raise Refused("estimate: the firmware of %s was not read for it" % self.family)
        if t == 1:
            key = (c["sensor_index"], c["provider_index"])
            if key not in self.readings: raise Refused("needs a reading of sensor %d, input %d" % key)
            s = self.readings[key]
        elif t == 3: s = {"mw": 0, "ma": 0, "mv": (c["fixed_voltage_uv"] + 500) // 1000}        # only the offset of the row counts
        elif t == 4: return _estimate(c, self.pstate)
        elif t == 2: raise Refused("a sum of a sum: not read in the firmware")
        else: raise Refused("channel type %d: not read in the firmware" % t)
        return _corrected(c, self.v2, s)

    def parts(self, c):
        first, last = c["relationship_range"]
        if first > last: raise Refused("empty range of relationships")
        for k in range(first, last + 1):
            r = self.relationships.get(k)
            if r is None: raise Refused("relationship %d is not in use" % k)
            if r["type"] != 1: raise Refused("relationship type %d: not read in the firmware" % r["type"])
            yield r

    def channel(self, index):
        c = self.channels.get(index)
        if c is None or c["type"] != 2: return self.source(index)
        mw, ma = 0, 0
        for r in self.parts(c):
            s, f = self.source(r["channel_index"]), round(r["weight"] * ONE)
            mw += times(s["mw"], f)
            ma = None if ma is None or s["ma"] is None else ma + times(s["ma"], f)
        if not self.v2:
            s = _corrected(c, False, {"mw": mw, "ma": None, "mv": None})
            return {**s, "mw": _fit(max(s["mw"], 0))}
        if ma is None: raise Refused("a sum of table 2.0 needs the current of each part")
        ma, mw = max(ma, 0), max(mw, 0)
        s = {"mw": _fit(mw), "ma": _fit(ma), "mv": _fit((mw * 1000 + ma // 2) // ma)} if ma else {"mw": 0, "ma": 0, "mv": 0}
        return _corrected(c, True, s)

    def text(self, c):
        """How a channel is made, in words."""
        t = c["type"]
        if t == 2:
            try: made = " + ".join(("" if r["weight"] == 1 else "%.4g x " % r["weight"]) + "channel %d" % r["channel_index"] for r in self.parts(c))
            except Refused as x: made = str(x)
        elif t in (1, 5): made = "sensor %d, input %d" % (c["sensor_index"], c["provider_index"])
        elif t == 3: made = "estimate at %g V" % (c["fixed_voltage_uv"] / 1e6)
        elif t == 4 and all("power_mw" in r for r in c["pstates"]):
            made = "estimate: %d mW in %s and slower, %d mW up to %s" % tuple(x for r in c["pstates"] for x in (r["power_mw"], r["pstate"]))
        else: made = "type %d" % t
        for what, unit in (("power", "mw"), ("current", "ma")):
            slope, offset = c.get(what + "_slope", 1), c.get("%s_offset_%s" % (what, unit), 0)
            if slope != 1: made += ", %s x %.4g" % (what, slope)
            if offset: made += ", %+d %s" % (offset, {"mw": "mW", "ma": "mA"}[unit])
        return made

def pstate_number(x):
    if x is None: return None
    s = str(x).upper().lstrip("P")
    if isinstance(x, bool) or not s.isdigit() or int(s) > 15: raise Refused("P-state: P0 to P15")
    return int(s)

def _readings(readings):
    """{"0.1": 9000} or {"0.1": {"mw": 9000, "ma": 750, "mv": 12000}} -> {(0, 1): {...}}"""
    out = {}
    if not isinstance(readings or {}, dict): raise Refused("readings: an object {\"SENSOR.INPUT\": mW}")
    for key, v in (readings or {}).items():
        v = v if isinstance(v, dict) else {"mw": v}
        try:
            sensor, channel = (int(p) for p in str(key).split("."))
        except ValueError: raise Refused("reading %r: the name is SENSOR.INPUT, for example 0.1" % key)
        if "mw" not in v or set(v) - {"mw", "ma", "mv"} or any(type(x) is not int or not 0 <= x <= U32 for x in v.values()):
            raise Refused("reading %s: whole numbers mw, and if known ma and mv" % key)
        out[sensor, channel] = {"mw": v["mw"], "ma": v.get("ma"), "mv": v.get("mv")}
    return out

def board_power(decoded, family, generation, readings=None, pstate=None):
    t = decoded.get("power_topology") or {}
    readings, pstate = _readings(readings), pstate_number(pstate)
    if t.get("status") != "decoded": raise Refused("Power Topology table: %s" % (t.get("reason") or t.get("status") or "absent"))
    if generation not in GENERATIONS:
        raise Refused("%s: the firmware that makes the values was not read; the table is in vbios_profile, power_topology" % generation)
    board, sensing = Board(decoded, family, readings, pstate), summary(decoded, generation, family)
    total, sensors = sensing.get("board_channel_index"), (decoded.get("power_sensors") or {}).get("entries") or []
    needs = {}
    for i, c in sorted(board.channels.items()):
        if c["type"] == 1: needs.setdefault((c["sensor_index"], c["provider_index"]), []).append(i)
    unknown = sorted(set(readings) - set(needs))
    if unknown: raise Refused("no channel uses sensor %d, input %d; in use: %s" % (*unknown[0], ", ".join("%d.%d" % k for k in sorted(needs)) or "none"))
    rows = []
    for i, c in sorted(board.channels.items()):
        row = {"channel": i, "rail": c.get("rail_name") or c["rail"], "made_of": board.text(c)}
        try: row.update({k: v for k, v in board.channel(i).items() if v is not None})
        except Refused as x: row["no_value"] = str(x)
        rows.append(row)
    out = {"family": family, **sensing, "channels": rows, "evidence_class": "derived offline", "evidence": ["board-power", "board-power-shown"]}
    out["inputs"] = []
    for (s, k), used in sorted(needs.items()):
        e = sensors[s] if s < len(sensors) else {}
        d = e.get("device") if isinstance(e.get("device"), dict) else {}
        out["inputs"].append({"reading": "%d.%d" % (s, k), "sensor": d.get("type_name") or e.get("device_name"), "channels": used,
                              "needed_for_board_power": total is not None and (s, k) in _sources(t, total)})
    for row in rows:
        if row["channel"] == total: out["board_power"] = {k: row[k] for k in ("mw", "ma", "mv", "no_value") if k in row}
    return out

def from_file(path, readings=None, pstate=None):
    import catalogue, inventory
    with open(path, "rb") as f:
        r = inventory.describe_bytes(f.read(inventory.MAX_FILE + 1), path)
    if not r.get("nvidia"): raise Refused("not an NVIDIA VBIOS image")
    family = r["inferred"]["family"]
    return board_power(r["decoded"], family, catalogue.generation_of(family), readings, pstate)

def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="python3 -m vbioslab board-power", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("file")
    p.add_argument("--reading", action="append", default=[], metavar="SENSOR.INPUT=MW[,MA,MV]")
    p.add_argument("--pstate")
    p.add_argument("--json")
    a = p.parse_args(argv)
    try:
        readings = {k: dict(zip(("mw", "ma", "mv"), map(int, v.split(",")), strict=False)) for k, v in (x.split("=", 1) for x in a.reading)}
    except ValueError:
        p.error("--reading wants SENSOR.INPUT=MW[,MA,MV]")
    try:
        r = from_file(a.file, readings, a.pstate)
    except Refused as x:
        print("refused: %s" % x); return 1
    print("%s: nvidia-smi power %s: %s" % (r["family"], r["nvidia_smi_power"], r["nvidia_smi_reason"]))
    if "flag" in r: print("note: " + r["flag"])
    for c in r["channels"]:
        value = c.get("no_value") or "%d mW" % c["mw"] + (", %d mA, %d mV" % (c["ma"], c["mv"]) if "mv" in c else "")
        print("%s channel %2d %-20s %s = %s" % ("*" if c["channel"] == r.get("board_channel_index") else " ", c["channel"], c["rail"], c["made_of"], value))
    if a.json:
        with open(a.json, "w") as f: json.dump(r, f, indent=1, sort_keys=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
