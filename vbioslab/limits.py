"""Board limits in one answer: power and temperature, each as min / default / max, for every generation.

The numbers come from the power policy and thermal policy tables; the section adds what stock does with them: which
power entry is the board limit, and in which order the three values of a row answer the driver's own controls."""
from evidence import section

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
    return None, "the table names no board limit entry (0xff): stock answers not supported" if i == NO_POWER else \
        "board limit entry %s is not in the table" % i

def _temperature(t):
    if (t or {}).get("status") != "decoded":
        return []
    return [{"policy": e["index"], "min": e["limit_min_c"], "default": e["limit_rated_c"], "max": e["limit_max_c"]}
            for e in t.get("entries", []) if e.get("limit_rated_c") is not None and not e.get("skipped_by_stock")]

def limits(decoded):
    power, why = _power(decoded.get("power_policy"))
    temp = _temperature(decoded.get("thermal_policy"))
    ev = (["limits-power"] if power or "decoded" not in why else []) + (["limits-temperature"] if temp else [])
    if not ev:
        return section("absent", [], reason="no power limit and no temperature limit decoded")
    out = section("decoded", ev, power_mw=power, temperature_c=temp)
    if why:
        out["power_note"] = why
    return out
