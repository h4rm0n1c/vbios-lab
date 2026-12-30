"""Memory clocks in one answer: per P-state the clock, the row of the Memory Clock Table that stock uses for it and the
timing entry of each strap index; and how far a memory clock offset can go before the table ends."""
from evidence import section

CHOSEN = ("Maxwell1", "Maxwell2", "Pascal")         # generations for which stock's driver code makes the choice

def rows(table, strap=None):
    """The used rows by rising maximum, as stock keeps them (_nv045883rm): [(maximum in MHz, row)]."""
    out = []
    for e in (table or {}).get("entries") or []:
        s = e["straps"][strap or 0] if len(e.get("straps") or []) > (strap or 0) else {}
        if not e["unused"]:
            out.append((e["max_mhz"] + s.get("max_mhz_delta", 0), e))
    return sorted(out, key=lambda r: r[0])

def choose(table, mhz, strap=None):
    """The row for a memory clock (_nv045096rm): the first one with maximum > clock - 1 MHz, else the last one. The minimum
    of a row does not count. (row, whether the clock is above the table), or None without a used row."""
    r = rows(table, strap)
    if not r:
        return None
    return next(((e, False) for top, e in r if top > mhz - 1), (r[-1][1], True))

def _choice(table, mhz, indices):
    """The answer for one clock. A strap can move the maximum of a row, so each strap index makes its own choice."""
    picks = {g: choose(table, mhz, g) for g in indices or [0]}
    row, above = next(iter(picks.values()))
    t = {str(g): r["straps"][g]["timing_index"] for g, (r, _) in picks.items() if indices and g < len(r.get("straps") or [])}
    out = {"mhz": mhz, "row": row["index"], "row_mhz": [row["min_mhz"], row["max_mhz"]], "timing_by_strap_index": {g: None if i == 0xff else i for g, i in t.items()}}
    if len({(r["index"], a) for r, a in picks.values()}) > 1:
        out["row_by_strap_index"] = {str(g): r["index"] for g, (r, _) in picks.items()}
        out["above_table_by_strap_index"] = {str(g): a for g, (_, a) in picks.items()}
        above = any(a for _, a in picks.values())
    return {**out, **({"above_table": True} if above else {})}

def _missing(table):
    if table and table.get("status") != "decoded":
        return "Memory Clock Table: %s" % (table.get("reason") or table.get("status"))
    return "no used row in a Memory Clock Table"

def memory_clocks(decoded, generation):
    mem, ranges = decoded.get("memory") or {}, decoded.get("clock_ranges") or {}
    table, used = mem.get("clock") or {}, rows(mem.get("clock"))
    clocks = {p: c["MCLK"] for p, c in (ranges.get("pstates") or {}).items() if "MCLK" in c}
    if not used or not clocks:
        return section("absent", [], reason=_missing(table) if not used else "no memory clock of a P-state: " + (
            ranges.get("reason") or next((n[9:] for n in ranges.get("notes") or [] if n.startswith("no MCLK: ")), "none in clock_ranges")))
    indices = [c["ramcfg_index"] for c in (mem.get("configurations") or {}).get("configurations") or []]
    out = {}
    for p, pair in clocks.items():
        out[p] = [_choice(table, mhz, indices) for mhz in sorted(set(pair))]
    top, offset = min(rows(table, g)[-1][0] for g in indices or [0]), (ranges.get("offsets") or {}).get("P0", {}).get("MCLK")
    out = section("decoded", ["mem-row-choice", "mem-clock"] + ["clock-offsets40"] * bool(offset), pstates=out, table_top_mhz=top,
                  rule="the first row, by rising maximum, with maximum > clock - 1 MHz; above the table the last row; the minimum of a row does not count")
    if offset and "P0" in clocks:
        reach = clocks["P0"][-1] + offset[1]
        out["highest_with_offset_mhz"] = reach
        out["offset_goes_above_table"] = reach - 1 >= top
    elif ranges.get("offsets"):
        out["offset_note"] = "no answer about an offset: the MCLK offset of P0 depends on the memory strap or is not known"
    if generation not in CHOSEN:
        out["note"] = "the rule is that of Maxwell and Pascal in the driver; for this generation it is an assumption"
    return out
