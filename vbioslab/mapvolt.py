"""What rail voltage a Kepler or Maxwell VBIOS asks for at a core clock (voltage map 0x20 + clock steps + P-states).

The counterpart of vfcurve.py for boards without VFE tables; `vfcurve.vf_curve` calls it. A clock step names a voltage
map entry, the P-state names a minimum entry, the rail is the highest request rounded up to a regulator level. Offline
arithmetic: a result is what the tables ask stock to do, never a proof that a part is stable there.
"""
import math

import tables
from evidence import cite

CORE = "GPC2CLK"
STEP_TOLERANCE_MHZ = 0.5
PWM_CLOCK_HZ = 108000000
TEMP_RANGE = (0, 105)
SPEEDO_RANGE = (1, 4095)                # search range of a fit, not a hardware statement
EVIDENCE = ("mapvolt-step", "mapvolt-rail", "vmap20-eval", "vdt50")
RULES = {
    "step": "[D] the first clock step of the P-state at or above the target minus 0.5 MHz, else the last one "
            "(_nv051013rm 0x6a00160); its byte 4 names the voltage map entry (_nv000249rm)",
    "pstate": "[D] the P-state's word at +2 names its minimum entry when bit 11 is set (_nv000258rm)",
    "rail": "[D] the highest held request, rounded up to a regulator level (_nv060789rm 0x6b38d40, _nv060793rm)",
    "levels": "[D] PWM: base + n x scale / period, period = 108 MHz / PWM frequency; GPIO: the levels of the VBIOS table",
}
KEPLER_NOTE = ("Kepler: the table readers are checked against the 470 driver; how it selects and combines requests is "
               "taken from the 580 driver's Maxwell code and was not read in the 470 driver")
CHECKED = {"GM107": "GM107: four voltages of one GTX 750 Ti under stock (P-state id 7, which tools show as P8, and three clocks "
                    "in P0); image 5e55a984f66f has the voltage tables of that card. The map arithmetic equals "
                    "stock's own code on 40 distinct Maxwell tables. No other board was checked on hardware",
           "Maxwell": "The map arithmetic equals stock's own code on 40 distinct Maxwell tables (GM107, GM108, GM200, GM204, "
                      "GM206). No voltage of this chip was checked on hardware",
           "Kepler": "No Kepler voltage was checked on hardware"}


class Refused(ValueError):
    """The tables are outside the rules that are established."""


def board_patches(rows, header, family, project):
    """Stock's own corrections of voltage map entries for three board numbers; returns (rows, notes)."""
    rows, notes = [dict(r, coefficients=list(r["coefficients"])) for r in rows], []
    if family == "GM107" and project in ("2010-0050", "2010-0051"):              # _nv060909rm
        first, last = header["byte7"], header.get("byte12", 0xff)
        for i in {first, last} if 0xff not in (first, last) else ():
            c = rows[i]["coefficients"] if i < len(rows) else []
            new = {(0x152de00, -0x61): 0x14f7500, (0x177aa33, -0x9c): 0x1722e33}.get((c[0], c[2])) if len(c) == 6 else None
            if new:
                c[0] = new
                notes.append(i)
    elif family == "GM200" and project == "G600-0000" and len(rows) > 2:          # _nv060910rm
        for i, lo, hi, c0 in ((1, 0x113113, 0x11ebc6, 0x1461525), (2, 0x1229cd, 0x12eb1e, 0x157d4b8)):
            if (rows[i]["min"], rows[i]["max"], rows[i]["coefficients"][0]) != (lo, hi, c0):
                rows[i].update(min=lo, max=hi)
                rows[i]["coefficients"][0] = c0
                notes.append(i)
    return rows, sorted(notes)


def regulator_levels(voltage):
    f, mode = voltage.get("fields") or {}, (voltage.get("fields") or {}).get("mode")
    if mode == 3:
        if not f["pwm_frequency_hz"] or f["offset_scale_uv"] <= 0:
            raise Refused("the PWM regulator has no frequency or no positive scale")
        period = PWM_CLOCK_HZ // f["pwm_frequency_hz"]
        if not period:
            raise Refused("the PWM frequency %d Hz is above the clock of the PWM" % f["pwm_frequency_hz"])
        out = [f["base_uv"] + n * f["offset_scale_uv"] // period for n in range(period + 1)]
        out = [uv for uv in out if f["min_uv"] <= uv <= f["max_uv"]]
    elif mode == 2:
        out = [uv for _vid, uv in voltage.get("vid_levels", [])]
    elif mode == 1:
        lo, hi = f["vid_range"]
        out = [f["base_uv"] + n * f["step_uv"] for n in range(lo, hi + 1)]
    elif mode == 0:
        out = [e["uv"] for e in voltage.get("entries", []) if e["uv"] and all(v for at, _n, v in e.get("unknown", []) if at == 31)]
    else:
        raise Refused("voltage device mode %r is not established" % mode)
    if not out:
        raise Refused("the voltage device gives no level")
    return sorted(set(out))


class Board:
    def __init__(self, decoded, family=None, generation=None):
        d = decoded
        need = [d.get(k) or {} for k in ("voltage_map", "cstep", "pstate", "voltage")]
        for name, s, version in zip(("voltage_map", "cstep", "pstate", "voltage"), need, (0x20, 0x10, 0x40, 0x50)):
            if s.get("status") != "decoded" or s.get("version") != version:
                raise Refused("table %s is not decoded as version 0x%02x (%s)"
                              % (name, version, s.get("reason") or s.get("status") or "absent"))
        vm, cs, ps, dev = need
        self.family, self.generation = family, generation
        project = ((d.get("bit") or {}).get("i") or {}).get("fields", {}).get("board_project")
        rows, self.patched = board_patches(vm["entries"], vm["header"], family, project)
        self.project, self.map = project, dict(vm, entries=rows)
        self.levels = regulator_levels(dev)
        self.mode = dev["fields"]["mode"]
        self.override = vm["header"].get("word10") or None
        self.pstates = {}
        for e in ps["entries"]:
            if e["pstate_id"] == 0xff:
                continue
            idx = [x for x in cs["index"] if x["level"] == e["pstate_id"] and x["domain_index"] == 0]
            if len(idx) != 1:
                continue
            steps = [s for s in cs["entries"] if idx[0]["first_entry"] <= s["index"] <= idx[0]["last_entry"]]
            raw = {k: v for k, _w, v in e["base_raw"]}
            word = raw.get(2, 0) | raw.get(3, 0) << 8
            if word & 0x3ff and not word & 0x800:
                raise Refused("P-state 0x%02x gives its minimum voltage as a number: that form is not established" % e["pstate_id"])
            floor = word & 0xff if word & 0x800 else None
            for i in [s["voltage_map_entry"] for s in steps] + ([floor] if floor is not None else []):
                if i >= len(rows):
                    raise Refused("voltage map entry %d is outside the table" % i)
            if steps:
                self.pstates[e["pstate_id"]] = {"steps": steps, "floor": floor}
        boost = d.get("boost") or {}
        self.boost_max = {r["level"]: r["max_mhz"] for r in boost.get("rows", [])
                          if boost.get("status") == "decoded" and r["domain_index"] == 0 and r["max_mhz"]}
        if not self.pstates:
            raise Refused("no P-state has core clock steps")
        self.top = max(self.pstates)

    def limit_entries(self):
        h, n = self.map["header"], len(self.map["entries"])
        return {name: h[k] for name, k in (("max0", "byte7"), ("max1", "byte8"), ("max2", "byte12"))
                if h.get(k, 0xff) < n}

    def _uses(self, i, hit, seen=None):
        """True when the chain of entry `i`, or an entry it refers to, satisfies `hit`."""
        seen, rows = seen if seen is not None else set(), self.map["entries"]
        while i != 0xff and i < len(rows) and i not in seen:
            seen.add(i)
            r = rows[i]
            if hit(r):
                return True
            if r["mode"] == 3 and any(self._uses(k, hit, seen) for k in (r["coefficients"][0] & 0xff, r["coefficients"][0] >> 8)):
                return True
            i = r["link"]
        return False

    def bounds(self, i):
        """Lowest and highest uV of a chain for any fuse and temperature: the sums of its entries' clamps."""
        lo = hi = 0
        for _ in range(6):
            if i == 0xff:
                return max(lo, 0), max(hi, 0)
            r = self.map["entries"][i]
            lo, hi, i = lo + r["min"], hi + r["max"], r["link"]
        raise Refused("a voltage map chain is longer than stock accepts")

    def samples(self, speedo, version, temperature, only=None):
        """[entry -> uV] functions that cover the unread inputs."""
        gated = lambda r: r["mode"] == 2
        n = len(self.map["entries"])
        wide = {i: self.bounds(i) for i in range(n)}
        if speedo is None and not self.override:
            return [{i: wide[i][k] for i in range(n)} for k in (0, 1)]
        soft = {i for i in range(n) if self._uses(i, gated)}
        out = []
        for t in [temperature] if temperature is not None else range(TEMP_RANGE[0], TEMP_RANGE[1] + 1, 5):
            r = tables.vmap20_evaluate(self.map, int(speedo or 0), version, ("reading", int(round(t * 256))), only=only)
            if "refused" in r:
                raise Refused("stock refuses this voltage map: " + r["refused"])
            for k in (0, 1) if soft else (0,):
                out.append({i: wide[i][k] if i in soft else r["chains"][i] for i in range(n)})
        return out

    def level(self, uv):
        """Lowest regulator level that is not below `uv`; the highest one when there is none."""
        return next((v for v in self.levels if v >= uv), self.levels[-1])

    def step(self, pstate, mhz):
        steps = self.pstates[pstate]["steps"]
        return next((s for s in steps if s["mhz"] >= mhz - STEP_TOLERANCE_MHZ), steps[-1])

    def rail(self, pstate, step, sample):
        p = self.pstates[pstate]
        asks = [sample[step["voltage_map_entry"]]] + ([sample[p["floor"]]] if p["floor"] is not None else [])
        if any(a is None for a in asks):
            raise Refused("a voltage map entry of this request cannot be evaluated")
        return max(asks)


def _span(values, div=1):
    lo, hi = min(values) / div, max(values) / div
    lo, hi = (int(x) if x == int(x) else round(x, 3) for x in (lo, hi))
    return lo if lo == hi else [lo, hi]


def _fuses(fuses):
    out = {}
    for k, v in (fuses or {}).items():
        if k not in ("speedo", "speedo_version"):
            raise ValueError("fuses keys of a Kepler or Maxwell image are speedo and speedo_version, not %r" % k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or v < 0:
            raise ValueError("%s must be a whole number that is not negative, not %r" % (k, v))
        out[k] = int(v)
    if not SPEEDO_RANGE[0] <= out.get("speedo", SPEEDO_RANGE[0]) <= SPEEDO_RANGE[1]:
        raise ValueError("speedo must be %d..%d, not %d" % (*SPEEDO_RANGE, out["speedo"]))
    return out


def _positive(x, what):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0:
        raise ValueError("%s must be a positive number, not %r" % (what, x))
    return x


def fit(board, pairs, version, temperature, pstate):
    """Every speed fuse value for which stock's rail equals each measured [mV, MHz]."""
    if temperature is None:
        raise ValueError("fitting the speed fuse needs temperature_c")
    want, rows, top = [], [], board.pstates[pstate]["steps"][-1]["mhz"]
    for p in pairs:
        if not isinstance(p, (list, tuple)) or len(p) not in (2, 3) or len(p) == 3 and str(p[2]).upper() != CORE:
            raise ValueError("each pair is [mV, MHz] or [mV, MHz, %r], not %r" % (CORE, p))
        uv, mhz = _positive(p[0], "pair mV") * 1000, _positive(p[1], "pair MHz")
        st = board.step(pstate, mhz)
        rows.append({"mv": uv / 1000, "mhz": mhz, "clock_step_mhz": st["mhz"] if mhz - STEP_TOLERANCE_MHZ <= top else None})
        want.append((uv, st))
    used = {s["voltage_map_entry"] for _uv, s in want} | {board.pstates[pstate]["floor"]} - {None}
    if any(board._uses(i, lambda r: r["mode"] == 2) for i in used):
        raise Refused("these clocks use a voltage map entry of mode 2, which stock switches on at run time")
    good, hits = [], [0] * len(want)
    searched = range(SPEEDO_RANGE[0], SPEEDO_RANGE[1] + 1)
    for s in searched:
        sample = board.samples(s, version, temperature, used)[0]
        asks = [board.rail(pstate, st, sample) for _uv, st in want]
        ok = [row["clock_step_mhz"] is not None and ask <= board.levels[-1] and abs(board.level(ask) - uv) <= 1
              for row, ask, (uv, _st) in zip(rows, asks, want)]
        hits = [h + o for h, o in zip(hits, ok)]
        if all(ok):
            good.append(s)
    runs = []
    for s in good:
        if runs and s == runs[-1][1] + 1:
            runs[-1][1] = s
        else:
            runs.append([s, s])
    for row, h in zip(rows, hits):
        row["compatible_fuse_values"] = h
    out = {"fuse_id": "speedo", "searched": list(SPEEDO_RANGE), "pairs": len(want), "reproduces_all": bool(good),
           "compatible": runs, "per_pair": rows}
    if good:
        distinct = {(uv, st["mhz"]) for (uv, st), h in zip(want, hits) if h < len(searched)}
        out["free_tests"] = max(0, len(distinct) - 1)
        if not out["free_tests"]:
            out["note"] = "no free test: the pairs only determine the fuse"
    else:
        out["note"] = ("no value reproduces every pair. A pair fails for every value when its clock is above the highest clock step "
                       "(clock_step_mhz null), or when the regulator cannot give what the step asks for")
    return out, good


def curve(decoded, family=None, generation=None, mhz=None, mv=None, clocks=None, fuses=None, temperature_c=None,
          pairs=None, pstate=None):
    """One request against one Kepler or Maxwell image. At most one of mhz (GPC2CLK), mv and clocks."""
    if sum(x is not None for x in (mhz, mv, clocks)) > 1:
        raise ValueError("give at most one of mhz, mv and clocks")
    if clocks is not None:
        if not isinstance(clocks, dict) or [str(k).upper() for k in clocks] != [CORE]:
            raise ValueError("clocks of a Kepler or Maxwell image is {%r: MHz}: only the core has clock steps, the other "
                             "domains follow the P-state's minimum" % CORE)
        mhz = next(iter(clocks.values()))
    given = _fuses(fuses)
    if temperature_c is not None and (isinstance(temperature_c, bool) or not isinstance(temperature_c, (int, float))
                                      or not TEMP_RANGE[0] <= temperature_c <= TEMP_RANGE[1]):
        raise ValueError("temperature_c must be %d..%d" % TEMP_RANGE)
    board = Board(decoded, family, generation)
    p = board.top if pstate is None else pstate
    if p not in board.pstates:
        raise ValueError("pstate %r has no core clock steps; this image's: %s (15 is P0)" % (p, sorted(board.pstates)))
    table_version = board.map["header"]["byte4"] & 7
    version = given.get("speedo_version", table_version)
    out = {"evidence_status": "found", "chip_rules": "voltage map 0x20 with clock steps (%s)" % (generation or "Kepler/Maxwell"),
           "units": "MHz of %s, twice the GPC clock tools show; mV on the core rail" % CORE, "pstate_id": p,
           "pstates_with_steps": sorted(board.pstates),
           "regulator": {"mode": {0: "GPIO levels listed in the VBIOS", 1: "VID range", 2: "GPIO levels from a base and step",
                                  3: "PWM"}[board.mode], "levels": len(board.levels),
                         "range_mv": [board.levels[0] / 1000, board.levels[-1] / 1000]}}
    speedo = given.get("speedo")
    if pairs and speedo is not None:
        raise ValueError("give either pairs, which fit the speed fuse, or fuses.speedo, not both")
    if pairs:
        out["fit"], good = fit(board, pairs, version, temperature_c, p)
        if not good:
            out.update(evidence_status="not_found", scope="every speed fuse value %d..%d" % SPEEDO_RANGE)
            return out
        samples = [s for v in {good[0], good[-1], *good[::max(1, len(good) // 16)]} for s in board.samples(v, version, temperature_c)]
    else:
        samples = board.samples(speedo, version, temperature_c)
    unknown = {}
    if board.override:
        out["speedo_from_vbios"] = board.override
    elif pairs:
        unknown["speedo"] = {"fitted": out["fit"]["compatible"]}
    elif speedo is None:
        unknown["speedo"] = "not given: results are the limits that the map entries themselves state, for any fuse value and temperature"
    if temperature_c is None and (speedo is not None or board.override):
        unknown["temperature"] = {"range_c": list(TEMP_RANGE), "step_c": 5}
    if not board.override and "speedo_version" not in given and (speedo is not None or pairs):
        unknown["speedo_version"] = "assumed to be the map's %d; with another version stock uses the middle of each entry's range" % table_version
    out["inputs"] = {"given_fuses": given, "given_temperature_c": temperature_c, "unknown": unknown}
    out["limits_mv"] = {name: _span([s[i] for s in samples if s[i] is not None] or board.bounds(i), 1000)
                        for name, i in board.limit_entries().items()}
    if board.patched:
        out["stock_board_correction"] = {"board": board.project, "map_entries": board.patched, "note":
            "stock replaces the values of these voltage limits on this board; the limits above are the corrected ones"}
    steps, floor = board.pstates[p]["steps"], board.pstates[p]["floor"]

    top_mhz = board.boost_max.get(p)
    out["boost_table_max_mhz"] = top_mhz

    def fits(step, sample, uv):
        """The unrounded request must fit too: above the highest level the regulator gives less than was asked."""
        ask = board.rail(p, step, sample)
        return ask <= board.levels[-1] and board.level(ask) <= uv + 1

    def marks(chosen):
        """What stands against (clock step, sample) pairs: a limit or the boost table; `_for_some` when not for all of them."""
        over = {n: sum(s[i] is not None and board.rail(p, st, s) > s[i] for st, s in chosen) for n, i in board.limit_entries().items()}
        boost = sum(st["mhz"] > top_mhz for st, _s in chosen) if top_mhz else 0
        row = {}
        for key, names in (("above_limit", sorted(n for n, k in over.items() if k == len(chosen))),
                           ("above_limit_for_some_values", sorted(n for n, k in over.items() if 0 < k < len(chosen)))):
            if names:
                row[key] = names
        if boost:
            row["above_boost_table_max" + ("" if boost == len(chosen) else "_for_some_values")] = True
        return row

    def point(step):
        raw = [board.rail(p, step, s) for s in samples]
        row = {"mhz": step["mhz"], "voltage_map_entry": step["voltage_map_entry"], "rail_mv": _span([board.level(v) for v in raw], 1000)}
        if floor is not None:
            by = {s[floor] >= s[step["voltage_map_entry"]] for s in samples}
            if by == {True}:
                row["set_by"] = "P-state minimum"
            elif len(by) == 2:
                row["set_by"] = "clock step or P-state minimum"
        row.update(marks([(step, s) for s in samples]))
        if max(raw) > board.levels[-1]:
            row["above_regulator"] = "%sthe request is above the highest level; the highest level is given" \
                                     % ("" if min(raw) > board.levels[-1] else "for some fuse or temperature values ")
        return row

    if mhz is not None:
        want = _positive(mhz, "mhz")
        step = board.step(p, want)
        row = dict(point(step), request_mhz=want)
        if want - STEP_TOLERANCE_MHZ > step["mhz"]:
            row["extrapolation"] = "above the top clock step (%d MHz): stock gives the top step's voltage" % step["mhz"]
        out.update(mode="clocks", domains={CORE: row}, rail={"rail_mv": row["rail_mv"]})
    elif mv is not None:
        uv = _positive(mv, "mv") * 1000
        best = [(max((st for st in steps if fits(st, s, uv)), key=lambda st: st["mhz"], default=None), s) for s in samples]
        found = [(st, s) for st, s in best if st]
        out.update(mode="mv", points=[dict({"mv": uv / 1000, CORE: _span([st["mhz"] if st else 0 for st, _s in best])},
                                           **(marks(found) if found else {}))],
                   points_note="highest clock step whose request fits under this voltage and that the regulator can give (0: none)")
    else:
        out.update(mode="curve", points=[point(s) for s in steps])
    if floor is not None:
        out["pstate_minimum"] = {"voltage_map_entry": floor, "mv": _span([board.level(s[floor]) for s in samples], 1000)}
    out["rules"] = list(RULES.values())
    out["checked_against_hardware"] = CHECKED.get(family) or CHECKED["Kepler" if generation == "Kepler" else "Maxwell"]
    out["notes"] = ["A voltage here is what stock asks for, not a proof of stability.",
                    "Not applied: power and thermal limits, a display clock request, and offsets set through the driver.",
                    "boost_table_max_mhz is the highest core clock of this P-state in the VBIOS; the table can have steps "
                    "above it, which lie outside the P-state's own range (null: the image states none).",
                    "max0, max1 and max2 are voltages at which stock stops to raise clocks; they do not lower the rail. above_limit compares "
                    "the request before it is rounded up to a regulator level."]
    if generation == "Kepler":
        out["notes"].append(KEPLER_NOTE)
    out["evidence"] = cite(*EVIDENCE)
    return out
