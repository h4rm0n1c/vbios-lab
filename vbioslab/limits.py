"""Board limits in one answer: power and temperature, each as min / default / max, for every generation.

The numbers come from the power policy and thermal policy tables; the section adds what stock does with them: which
power entry is the board limit, and in which order the three values of a row answer the driver's own controls. The
slowdown and shutdown temperatures are not in a table: the init scripts write them to registers that stock reads back."""
from evidence import section
import initscript

EVENT, ENABLED = 0x20700, 0x20798                                   # one word per thermal event; one enable bit per event
SHUTDOWN, HOTSPOT_OFFSET = 0x20054, 0x204a0                         # Pascal and Volta
TEMPERATURE, SENSOR = 0x1fff8, 0xf00000                             # signed 1/256 degC in bits 3..16; sensor in bits 20..23
VOLTA_15C = {"G500-0200", "G500-0201", "G503-0200", "G503-0201", "G503-0202"}    # _nv059219rm, table 0xff1680: 15 degC
VOLTA_15C_BEFORE = 0x01573ccf                                       # ... if the build number is lower than this

NO_POWER = 0xff                                                     # power policy header byte +9: no board limit entry

def _power(p):
    if (p or {}).get("status") != "decoded":
        return None, "no decoded power policy table"
    t = p.get("tgp_mw")
    if t and not t["max"]:
        return None, "the board limit entry holds zeros"
    if t:
        return {"min": t["min"], "default": t["rated"], "max": t["max"]}, None
    i = p.get("header", {}).get("tgp_index")
    if i is None:
        return None, "the power policy header has no field for the board limit entry"
    if i == NO_POWER:
        return None, "the table names no board limit entry (0xff): stock answers not supported"
    rows = p.get("entries", [])
    if i < len(rows) and rows[i].get("skipped_by_stock"):
        return None, "board limit entry %d has class %d, which stock skips" % (i, rows[i]["class"])
    return None, "board limit entry %s is not in the table" % i

def _temperature(t):
    if (t or {}).get("status") != "decoded":
        return []
    return [{"policy": e["index"], "min": e["limit_min_c"], "default": e["limit_rated_c"], "max": e["limit_max_c"]}
            for e in t.get("entries", []) if e.get("limit_rated_c") is not None and not e.get("skipped_by_stock")]

PROTECTED = ("Maxwell1", "Maxwell2", "Pascal", "Volta")

def _maxwell(records):
    """Event 3 = shutdown, the lowest of events 4 to 8 = slowdown (whole degC in bits 0..7, _nv059340rm)."""
    on = initscript.settled(records, ENABLED)
    if on is None:
        return {}
    event = lambda n, **kw: initscript.settled(records, EVENT + 4 * n, 0xff, **kw)
    out, slow = {}, [event(n) for n in range(4, 9) if on >> n & 1]
    if slow and None not in slow and any(slow):
        out["slowdown_c"] = min(c for c in slow if c)
    if on >> 3 & 1:
        if event(3):
            out["shutdown_c"] = event(3)
        elif event(3, conditional=True):
            out.update(shutdown_c=None, shutdown_unless_card_c=event(3, conditional=True))
    return out

def protection(records, generation, decoded):
    """Slowdown and shutdown temperature on the scale of the GPU temperature: what stock's nvidia-smi shows for GM107 to GV100.

    From Pascal on, an event register holds a temperature of one sensor. Stock takes an offset off for a hotspot sensor."""
    if generation in ("Maxwell1", "Maxwell2"):
        return _maxwell(records)
    if generation not in PROTECTED:
        return {}
    def celsius(register):
        v = initscript.settled(records, register, TEMPERATURE)
        return None if v is None else (v - 0x20000 if v & 0x10000 else v) / 256
    def offset(register):
        sensor = initscript.settled(records, register, SENSOR)
        if sensor == 0 or register == SHUTDOWN and generation == "Pascal":                       # _nv059358rm: no offset
            return 0
        if sensor == 1 << 20:
            return celsius(HOTSPOT_OFFSET)                                                      # _nv059298rm
        if sensor in (4 << 20, 6 << 20) and generation == "Volta":                              # _nv058647rm
            i = ((decoded.get("bit") or {}).get("i") or {}).get("fields") or {}
            if i.get("board_project") in VOLTA_15C and (i.get("build_number") or VOLTA_15C_BEFORE) < VOLTA_15C_BEFORE:
                return 15
            w = ((decoded.get("thermal_policy") or {}).get("header") or {}).get("hotspot_offset_c")
            return w
        return None
    def degrees(register):
        c, o = celsius(register), offset(register)
        return None if c is None or o is None else c - o
    out, slow, shutdown = {}, [degrees(EVENT + 4 * n) for n in (3, 5, 6)], degrees(SHUTDOWN)
    if None not in slow:
        out["slowdown_c"] = min(slow)
    if shutdown is not None:
        out["shutdown_c"] = shutdown
    return out

def _rails(policy, topology):
    """The limits by supply: each policy in use below 1 kW or 1 kA (stock's tables use 1,001 W and 5,001 W for "no limit") and what its channel measures."""
    channels = {c.get("index"): c for c in (topology or {}).get("channels") or [] if c.get("rail_name")}
    return [{"rail": channels[e["channel_index"]]["rail_name"], "policy": i, "class": e["class"], **{k + e["limit_unit"].replace("m", "_m").lower(): e[k] for k in ("min", "rated", "max")}}
            for i, e in enumerate(policy.get("entries") or []) if e.get("channel_index") in channels and 0 < e["rated"] < 1000000] if policy.get("status") == "decoded" else []

def _no_temperature(t):
    t = t or {}
    if t.get("status") != "decoded":
        return "thermal policy table: %s" % (t.get("reason") or t.get("status") or "absent")
    return "no used entry of the thermal policy table has a target temperature"

def _no_guard(generation, guard, scripts):
    missing = [k for k in ("slowdown_c", "shutdown_c") if k not in guard]
    if generation not in PROTECTED:
        return "slowdown and shutdown temperature: read for Maxwell to Volta only" if generation else None
    why = "no value or not enabled in the init scripts" if scripts in (None, "decoded") else "the init scripts did not read completely (%s)" % scripts
    return "%s: %s" % (" and ".join(missing), why) if missing else None

def limits(decoded, records=(), generation=None):
    if generation and generation not in ("Kepler",) + PROTECTED:
        return section("absent", [], reason="%s is not supported: this answer is for Kepler to Volta" % generation)
    policy = decoded.get("power_policy") or {}
    power, why = _power(policy)
    temp = _temperature(decoded.get("thermal_policy"))
    named = (policy.get("header") or {}).get("tgp_index") is not None and policy.get("status") == "decoded"
    ev = (["limits-power"] if power or named else []) + (["limits-temperature"] if temp else [])
    guard = protection(records, generation, decoded)
    ev += ["limits-protection"] if guard else []
    if not ev:
        return section("absent", [], reason="no limit found: %s; %s" % (why, _no_temperature(decoded.get("thermal_policy"))))
    out = section("decoded", ev, power_mw=power, temperature_c=temp, **guard)
    rails = _rails(policy, decoded.get("power_topology"))
    if rails:
        out["supply_limits"] = rails
    if why:
        out["power_note"] = why
    if not temp:
        out["temperature_note"] = _no_temperature(decoded.get("thermal_policy"))
    note = _no_guard(generation, guard, (decoded.get("init_scripts") or {}).get("status"))
    if note:
        out["protection_note"] = note
    return out
