"""`clock_ranges`: which clocks a board may run in each P-state, and its named clocks, as stock works them out.

One answer for Kepler to Volta. It joins the P-state, BOOST, clock step, virtual P-state, clock program and factory delta
tables. MHz are those of the tables: a name with a 2 (GPC2CLK, SYS2CLK) is twice the clock that nvidia-smi shows.
The voltage curve and the fuses of a card can lower a maximum further. That is not in the image and not done here."""
from evidence import section

SYS_DOMAIN, MCLK_NAME, RATED_SLOT = 4, "MCLK", 16
RULE40 = ("GPC2CLK: from the minimum of the BOOST row to the highest clock step of the P-state at or below its maximum; SYS2CLK: that clock x percent "
          "of BOOST part 4, inside the limits of the part; MCLK: the P-state table, or the value of the memory strap in pstate_memory_clock; "
          "a named clock: that of its virtual P-state; the row of rated_tdp goes up to the next clock step")
RULE50 = "minimum and maximum of each clock in the P-state 5.0 table"
RULE50_P0 = ("; GP10x P0: SYS2CLK not above the end of its clock program; a factory delta moves GPC2CLK and, by the ratio in the GPC2CLK program, "
             "SYS2CLK, each cut to a step of 405/16 MHz")
# (board_project, chip_sku): stock lowers the SYS2CLK program to 3240 MHz and its ratio to 85 % below this build number.
LOW_SYS_BOARDS = {("G611-0000", "400"): 0x15d87df, ("G611-0030", "450"): 0x15d87df, ("G611-0050", "350"): 0x15d87df,
                  ("G611-0031", "450"): 0x15dadb3, ("G611-0032", "450"): 0x15dadb3}
# GPC2CLK offsets of P0 (`_nv050693rm`): +-2000 MHz for these boards below this build number, and +-270 MHz for a notebook board
# whose table allows none, if a fuse of the card also says notebook.
WIDE_OFFSET_BOARDS, NOTEBOOK_OFFSET = {"2010-0050": 0x111ab34, "2010-0051": 0x111ab34}, 270


class Refused(ValueError):
    pass


def _table(d, name, version):
    s = d.get(name) or {}
    if s.get("status") != "decoded":
        raise Refused("%s: %s" % (name, s.get("reason") or s.get("status") or "no table"))
    if s.get("version") != version:
        raise Refused("%s: %s" % (name, s.get("reason") or "version 0x%02x" % (s.get("version") or 0)))
    return s


def _optional(d, name):
    """A table that a board can do without. A pointer to a table that does not read is not the same as no table."""
    s = d.get(name) or {}
    missing = s.get("status") in (None, "absent") and str(s.get("reason") or "no ").startswith("no ")
    if s.get("status") != "decoded" and not missing:
        raise Refused("%s: %s" % (name, s.get("reason") or s.get("status")))
    return s


def _only(rows, what):
    rows = list(rows)
    if len(rows) != 1:
        raise Refused("%d rows for %s" % (len(rows), what))
    return rows[0]


def _boost_row(d, level):
    return _only((r for r in _table(d, "boost", 0x11)["rows"] if r["level"] == level and r["domain_index"] == 0),
                 "GPC2CLK of level %d in BOOST" % level)


def _sys(row, gpc):
    parts = [s for s in row["sub_entries"] if s["domain"] == SYS_DOMAIN]
    if not parts:
        return None
    s = _only(parts, "SYS2CLK in BOOST")
    return round(min(max(gpc * s["percent"] / 100, s["min_mhz"]), s["max_mhz"]), 3)


def _steps(d, level):
    """The GPC2CLK steps of a level, in MHz."""
    t = _table(d, "cstep", 0x10)
    idx = _only((x for x in t["index"] if x["level"] == level and x["domain_index"] == 0), "clock steps of level %d" % level)
    return [s["mhz"] for s in t["entries"] if idx["first_entry"] <= s["index"] <= idx["last_entry"]]


def _mclk_by_strap(d, level, mhz):
    """The memory clock of a level for each memory strap (`_nv013033rm`); 0 in the table of the straps: `mhz` of the P-state table."""
    rows = [e for e in _optional(d, "pstate_memory_clock").get("entries", []) if e["selector"] == level and e["used_by_stock"]]
    return [v or mhz for v in rows[0]["mhz_by_strap"]] if rows and rows[0]["mhz_by_strap"] else [mhz]


def _levels40(d):
    out, straps = {}, {}
    for e in _table(d, "pstate", 0x40)["entries"]:
        level = e["pstate_id"]
        if level == 0xff:
            continue
        row = _boost_row(d, level)
        mhz = [m for m in _steps(d, level) if m <= row["max_mhz"]]
        if not mhz:
            raise Refused("no clock step at or below the BOOST maximum of level %d" % level)
        gpc = [row["min_mhz"], max(mhz)]
        out[level] = {"GPC2CLK": gpc}
        sys2 = [_sys(row, g) for g in gpc]
        if None not in sys2:
            out[level]["SYS2CLK"] = sys2
        if e.get("memory_clock_mhz"):
            by_strap = _mclk_by_strap(d, level, e["memory_clock_mhz"])
            out[level][MCLK_NAME] = [min(by_strap), max(by_strap)]
            if min(by_strap) != max(by_strap):
                straps["P%d" % (15 - level)] = by_strap
    return out, straps


def _offsets40(d, levels, notes):
    """How far an overclocking tool may move a clock of each P-state: {P-state: {clock: [lowest, highest]}} (`_nv051011rm`, `_nv015365rm`)."""
    i = ((d.get("bit") or {}).get("i") or {}).get("fields") or {}
    states = {e["pstate_id"]: e for e in d["pstate"]["entries"]}
    out, lower = {}, []                                                    # the memory clocks of the lower P-states, for each strap
    for level in sorted(levels):
        idx = _only((x for x in d["cstep"]["index"] if x["level"] == level and x["domain_index"] == 0), "clock steps of level %d" % level)
        low = levels[level]["GPC2CLK"][0]
        gpc = list(idx.get("offset_mhz") or (-low, low))
        if level == 15 and i.get("build_number", 1 << 32) < WIDE_OFFSET_BOARDS.get(i.get("board_project"), 0):
            gpc = [-2000, 2000]
        elif level == 15 and i.get("notebook") and gpc == [0, 0]:
            gpc = [-NOTEBOOK_OFFSET, NOTEBOOK_OFFSET]
            notes.append("offsets: GPC2CLK of P0 is +-270 only if a fuse of the card also says notebook, else 0; the image does not have the fuse")
        out[level] = {"GPC2CLK": gpc}
        e = states[level]
        if not e.get("memory_clock_mhz"):
            continue
        now = _mclk_by_strap(d, level, e["memory_clock_mhz"])
        pairs = []
        for k in range(max(map(len, lower + [now]))):
            mhz = now[k % len(now)]
            other = next((c for c in (p[k % len(p)] for p in reversed(lower)) if c != mhz), mhz / 4)
            pairs.append(e.get("memory_offset_mhz") or [other - mhz, mhz])
        if all(p == pairs[0] for p in pairs):                              # else it depends on the memory strap: not given
            out[level][MCLK_NAME] = pairs[0]
        else:
            notes.append("offsets: MCLK of P%d is not given, it depends on the memory strap" % (15 - level))
        lower.append(now)
    return out


def _named(d, levels, names):
    """The virtual P-states that the header names, by stock's slot: {name: key, row, P-state, clocks}."""
    vp, out = d.get("virtual_pstate") or {}, {}
    if vp.get("status") != "decoded":
        return out
    selectors = (vp.get("stock") or {}).get("selectors", [])
    rated = next((s["value"] for s in selectors if s["slot"] == RATED_SLOT), None)
    for s in selectors:
        name, n = s["envytools_name"] or ("cuda_max" if s["slot"] == 19 else None), s["value"]
        e = vp["entries"][n] if name and n < len(vp["entries"]) else None
        level = (e or {}).get("pstate_id", (e or {}).get("level"))
        if level not in levels:
            continue
        clocks = {}
        if names:
            clocks = {c: mhz for c, mhz in zip(names, e["clock_mhz"]) if mhz and c != "PCIEGENCLK"}
        elif e["clock_raw"]:
            row, gpc = _boost_row(d, level), e["clock_raw"]
            if n == rated:                                                 # `_nv051079rm`; above the last step the clock stays
                gpc = min((m for m in _steps(d, level) if gpc <= m <= row["max_mhz"]), default=gpc)
            sys2 = _sys(row, gpc)
            clocks = {"GPC2CLK": gpc, **({"SYS2CLK": sys2} if sys2 is not None else {}),
                      **({MCLK_NAME: levels[level][MCLK_NAME][1]} if MCLK_NAME in levels[level] else {})}
        if clocks:
            out[name] = {"key": s["vpstate_key"], "row": n, "pstate": "P%d" % (15 - level), "clocks": clocks}
    return out


def step(mhz, up=False):
    """The GP10x clock step (405/16 MHz, cut to whole MHz) at or below `mhz`, or at or above it with `up`."""
    n = ((mhz + 1) * 16 - 1) // 405
    v = n * 405 // 16
    return (n + 1) * 405 // 16 if up and v < mhz else v


def _delta(foc, clock):
    """The factory delta in whole MHz, cut towards zero."""
    khz = ((foc or {}).get("semantic") or {}).get(clock + "_delta_khz") or 0
    return -(-khz // 1000) if khz < 0 else khz // 1000


def _p0_gp10x(d, names, p0):
    """Stock's P0 maxima of a GP10x board (`_nv050866rm`), in place."""
    prog = {e["index"]: e for e in _table(d, "clock_programming", 0x10)["entries"]}
    dom = dict(zip(names, d["clock_domains"]["entries"]))
    def one(name, kind):
        e = dom.get(name) or {}
        p = prog.get(e.get("programming_first"))
        if p is None or e["programming_first"] != e["programming_last"] or p["type"] != kind:
            raise Refused("the clock program of %s" % name)
        return p
    gpc, end = one("GPC2CLK", "MASTER_RATIO"), one("SYS2CLK", "SLAVE")["max_mhz"]
    percent = next((s["ratio"] for s in gpc["slaves"] if s["domain_index"] == names.index("SYS2CLK")), 0)
    if not 0 < percent <= 100:
        raise Refused("no ratio for SYS2CLK")
    i = ((d.get("bit") or {}).get("i") or {}).get("fields") or {}
    if (percent, end) == (90, 3417) and i.get("build_number", 1 << 32) < LOW_SYS_BOARDS.get((i.get("board_project"), i.get("chip_sku")), 0):
        percent, end = 85, 3240
    sys2 = min(p0["SYS2CLK"][1], end)
    foc = _optional(d, "factory_oc")
    delta, mclk = _delta(foc, "gpc"), _delta(foc, "mclk")
    if delta:
        g = min(step(-(-sys2 * 100 // percent), True), step(gpc["max_mhz"]))
        sys2 = step(step(g + delta) * percent // 100)
        p0["GPC2CLK"][1] = step(p0["GPC2CLK"][1] + delta)
    p0["SYS2CLK"][1] = sys2
    if mclk and MCLK_NAME in p0:
        p0[MCLK_NAME] = [v + mclk for v in p0[MCLK_NAME]]


def _levels50(d):
    names, out = (_table(d, "pstate", 0x50).get("stock") or {}).get("clock_domains"), {}
    if not names:
        raise Refused("the clock names of the P-state table")
    for e in d["pstate"]["entries"]:
        if e.get("unused") or e["level"] == 0xff:
            continue
        out[e["level"]] = {n: [c["min_mhz"], c["max_mhz"]] for n, c in zip(names, e["clocks"]) if n != "PCIEGENCLK" and c["max_mhz"]}
    gp10x = _table(d, "clock_domains", 0x10)["header"]["clocks_hal"] == 2
    if gp10x and 15 in out:
        _p0_gp10x(d, names, out[15])
    return out, gp10x


GENERATIONS = ("Kepler", "Maxwell1", "Maxwell2", "Pascal", "Volta")


def ranges(d, generation=None):
    """The section `clock_ranges` of the decoded tables `d`. Without a generation the tables alone decide."""
    version = (d.get("pstate") or {}).get("version")
    straps, more, notes = {}, {}, []
    if generation and generation not in GENERATIONS:
        return section("absent", ["clock-ranges40"], reason="%s is not supported: this answer is for Kepler to Volta" % generation)
    try:
        if version == 0x40:
            levels, straps = _levels40(d)
            names, rule, ev = None, RULE40, ["clock-ranges40", "clock-offsets40"]
            more = {"offsets": {"P%d" % (15 - n): v for n, v in sorted(_offsets40(d, levels, notes).items(), reverse=True)}}
        elif version == 0x50:
            levels, gp10x = _levels50(d)
            names, rule, ev = d["pstate"]["stock"]["clock_domains"], RULE50 + (RULE50_P0 if gp10x else ""), ["clock-ranges50"]
        else:
            _optional(d, "pstate")
            return section("absent", ["clock-ranges40"], reason="no P-state table 4.0 or 5.0")
        named = _named(d, levels, names)
        if version == 0x40 and not any(MCLK_NAME in v for v in levels.values()):
            notes.append("no MCLK: which clock word of the P-state table is the memory clock is not established for this chip")
        if version == 0x50 and named:
            foc = (d.get("factory_oc") or {}).get("semantic") or {}
            notes.append("named: the values of the virtual P-state table; not compared with stock for P-state 5.0" + (
                         ", and the factory delta of this board is not in them"
                         if any(foc.get(c + "_delta_khz") for c in ("gpc", "mclk")) else ""))
        outside = sorted({"%s %s" % (n, c) for n, v in named.items() for c, mhz in v["clocks"].items()
                          for r in [levels[15 - int(v["pstate"][1:])].get(c)] if r and not r[0] <= mhz <= r[1]})
        if outside:
            notes.append("named: outside the range of their P-state in this image: " + ", ".join(outside))
        if not named:
            notes.append("named: %s" % ((d.get("virtual_pstate") or {}).get("reason") or "the virtual P-state table names no clock of a used P-state"))
    except Refused as e:
        return section("refused", ["clock-ranges40" if version == 0x40 else "clock-ranges50"], reason=str(e))
    return section("decoded", ev, pstates={"P%d" % (15 - n): levels[n] for n in sorted(levels, reverse=True)}, named=named, rule=rule, **more,
                   unit="MHz of the tables: [minimum, maximum]", **({"mclk_by_memory_strap": straps} if straps else {}), **({"notes": notes} if notes else {}))
