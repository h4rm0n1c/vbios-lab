"""What rail voltage a Kepler or Maxwell VBIOS asks for at a core clock (voltage map 0x20 + clock steps + P-states).

The counterpart of vfcurve.py for boards without VFE tables; `vfcurve.vf_curve` calls it. A clock step names a voltage
map entry, the P-state names a minimum entry, the rail is the highest request rounded up to a regulator level. Offline
arithmetic: a result is what the tables ask stock to do, never a proof that a part is stable there.
"""
import bisect
import math
import operator

import tables
from evidence import cite

CORE = "GPC2CLK"
STEP_TOLERANCE_MHZ = 0.5
PWM_CLOCK_HZ = 108000000
TEMP_RANGE = (0, 105)
SPEEDO_RANGE = (1, 4095)                # search range of a fit, not a hardware statement
TEMP_STEP = 5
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
           "GK208": "GK208: two voltages of one GT 710 under stock 470.256.02, read at the voltage select pins (idle, and 1908 MHz under "
                    "load); image b43c10f43880 has the voltage tables of that card. No other board was checked on hardware",
           "Kepler": "No voltage of this chip was checked on hardware; two voltages of one GK208 were"}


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


class _Columns:
    """Voltage map entries over a list of speed values at one temperature (8.8 degrees C). `fixed` keeps what the temperature does not change."""

    def __init__(self, rows, speeds, evaluates, t, mode2, fixed):
        self.rows, self.speeds, self.evaluates, self.t, self.mode2, self.fixed = rows, speeds, evaluates, t, mode2, fixed
        self.t2 = tables._i32(tables._rsq(t & 0xffffffff, 16))
        self.entries, self.chains = {}, {}

    def entry(self, i):
        if i not in self.entries:
            self.entries[i] = self._entry(self.rows[i])
        return self.entries[i]

    def _entry(self, row):
        lo, hi, mode, c = row["min"], row["max"], row["mode"], row["coefficients"]
        middle = tables._div0(lo + hi, 2)
        if not self.evaluates:
            return [middle] * len(self.speeds)                    # stock does not limit it; some entries have min above max
        if mode == 3 and max(c[0] & 0xff, c[0] >> 8) >= len(self.rows):
            return [min(max(middle, lo), hi)] * len(self.speeds)
        if mode == 3:
            return [min(max(v, lo), hi) for v in map(max, self.chain(c[0] & 0xff), self.chain(c[0] >> 8))]
        warm = mode == 1 and any((c[2], c[3], c[5]))
        key = (mode if mode != 2 else 2 + self.mode2, lo, hi, *c, self.t if warm else None)
        if key not in self.fixed:
            if mode == 2 and not self.mode2:
                values = [0] * len(self.speeds)
            elif mode == 1:
                values = self._mode1(c)
            else:
                values = [tables.vmap20_mode0(c, s) for s in self.speeds]
            self.fixed[key] = [min(max(v, lo), hi) for v in values]
        return self.fixed[key]

    def _mode1(self, c):
        plain = c[0] + self.t2 * c[5] + self.t * c[2]
        if c[3] or c[4] or max(abs(x) for x in (c[0], self.t2 * c[5], self.t * c[2])) + abs(c[1]) * max(self.speeds) >= 1 << 29:
            return [tables.vmap20_mode1(c, s, self.t, self.t2) for s in self.speeds]
        # nothing overflows 32 bits here: whole volts, and the 24-bit fraction in uV rounded as stock rounds it
        return [(x >> 24) * 1000000 + (((x & 0xffffff) << 8) + 2147) // 4295 for x in (plain + c[1] * s for s in self.speeds)]

    def chain(self, i):
        """The sum of an entry and its links, as stock limits it."""
        if i not in self.chains:
            total, k = self.entry(i), self.rows[i]["link"]
            while k != 0xff:
                total, k = list(map(operator.add, total, self.entry(k))), self.rows[k]["link"]
            self.chains[i] = [max(v, 0) for v in total] if min(total) < 0 else total
        return self.chains[i]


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

    def reads_speedo(self, version):
        """False when stock takes the speed fuse from the VBIOS, or uses the middle of each entry's range instead."""
        return not self.override and version == self.map["header"]["byte4"] & 7

    def fixed_text(self):
        return ("stock takes the value %d from the VBIOS" % self.override if self.override else
                "with a speedo_version other than the map's %d stock uses the middle of each entry's range" % (self.map["header"]["byte4"] & 7))

    def used(self, pstate):
        """The map entries that a request in this P-state, or a limit, reads."""
        p = self.pstates[pstate]
        return {s["voltage_map_entry"] for s in p["steps"]} | set(self.limit_entries().values()) | {p["floor"]} - {None}

    def reads_temperature(self, only, version):
        return (bool(self.override) or self.reads_speedo(version)) and any(self._uses(i, lambda r: r["mode"] == 1) for i in only)

    def blocks(self, speedos, version, temperature, only):
        """{entry: [uV for each value of `speedos`]} of the entries `only`, once for each temperature (all of TEMP_RANGE when it is not
        given) and for each state of the mode 2 entries, which stock switches at run time. The same arithmetic as tables.vmap20_evaluate, a
        column at a time. Every value is a result of the tables: a clamp that no input reaches does not widen a range."""
        r = tables.vmap20_evaluate(self.map, speedos[0], version, ("reading", 0), only=only)
        if "refused" in r:
            raise Refused("stock refuses this voltage map: " + r["refused"])
        if any(r["chains"][i] is None for i in only):
            raise Refused("a voltage map entry of this request cannot be evaluated")
        temps = [TEMP_RANGE[0] if temperature is None else temperature]
        if temperature is None and self.reads_temperature(only, version):
            temps = range(TEMP_RANGE[0], TEMP_RANGE[1] + 1, TEMP_STEP)
        fixed = {}
        for on in (False, True) if any(self._uses(i, lambda e: e["mode"] == 2) for i in only) else (False,):
            for t in temps:
                columns = _Columns(self.map["entries"], [self.override] * len(speedos) if self.override else speedos,
                                   bool(self.override) or self.reads_speedo(version), int(round(t * 256)), on, fixed)
                yield {i: columns.chain(i) for i in only}

    def level(self, uv):
        """Lowest regulator level that is not below `uv`; the highest one when there is none."""
        k = bisect.bisect_left(self.levels, uv)
        return self.levels[k] if k < len(self.levels) else self.levels[-1]

    def step(self, pstate, mhz):
        steps = self.pstates[pstate]["steps"]
        return next((s for s in steps if s["mhz"] >= mhz - STEP_TOLERANCE_MHZ), steps[-1])

    def asks(self, pstate, step, block):
        """The request of a clock step for each fuse value of a block: the higher of its own entry and the P-state minimum."""
        own, floor = block[step["voltage_map_entry"]], self.pstates[pstate]["floor"]
        return own if floor is None else list(map(max, own, block[floor]))


def _span(values, div=1):
    lo, hi = min(values) / div, max(values) / div
    lo, hi = (int(x) if x == int(x) else round(x, 3) for x in (lo, hi))
    return lo if lo == hi else [lo, hi]


def _step_runs(some, every):
    """[[first, last]] runs of the clock steps `some` in the list `every`."""
    out, last = [], None
    for k, mhz in enumerate(every):
        if mhz in some:
            if last == k - 1 and out:
                out[-1][1] = mhz
            else:
                out.append([mhz, mhz])
            last = k
    return out


def _fuses(fuses):
    out = {}
    if fuses is not None and not isinstance(fuses, dict):
        raise ValueError("fuses is an object, for example {\"speedo\": 1609}, not %r" % (fuses,))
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


def _why_none(board, row, uv, asks, top):
    if row["clock_step_mhz"] is None:
        return "the clock is above the top clock step, %d MHz" % top
    if all(abs(v - uv) > 1 for v in board.levels):
        near = [v for v in (max((v for v in board.levels if v < uv), default=None), min((v for v in board.levels if v > uv), default=None)) if v]
        return "the regulator has no level of %g mV; next to it: %s mV" % (uv / 1000, " and ".join("%g" % (v / 1000) for v in near))
    given = [board.level(a) for a in asks if a <= board.levels[-1]]
    if not given:
        return "every fuse value asks for more than the regulator can give, %g mV" % (board.levels[-1] / 1000)
    return "no fuse value gives this voltage at this clock step; they give %s mV" % " to ".join("%g" % (v / 1000) for v in sorted({min(given), max(given)}))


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
    if not board.reads_speedo(version):
        raise ValueError("the speed fuse has no effect on these pairs: " + board.fixed_text())
    searched = range(SPEEDO_RANGE[0], SPEEDO_RANGE[1] + 1)
    block, = board.blocks(searched, version, temperature, used)
    seen = [board.asks(pstate, st, block) for _uv, st in want]
    ok = [[row["clock_step_mhz"] is not None and ask <= board.levels[-1] and abs(board.level(ask) - uv) <= 1 for ask in asks]
          for row, (uv, _st), asks in zip(rows, want, seen)]
    hits, good = [sum(x) for x in ok], [s for s, x in zip(searched, zip(*ok)) if all(x)]
    runs = []
    for s in good:
        if runs and s == runs[-1][1] + 1:
            runs[-1][1] = s
        else:
            runs.append([s, s])
    for row, h, asks, (uv, _st) in zip(rows, hits, seen, want):
        row["compatible_fuse_values"] = h
        if not h:
            row["why_none"] = _why_none(board, row, uv, asks, top)
    out = {"fuse_id": "speedo", "searched": list(SPEEDO_RANGE), "pairs": len(want), "reproduces_all": bool(good),
           "compatible": runs, "per_pair": rows}
    if good:
        # two pairs that ask the same for every fuse value (one P-state minimum, one clock step) are one measurement
        distinct = {(uv, tuple(asks)) for (uv, _st), asks, h in zip(want, seen, hits) if h < len(searched)}
        out["free_tests"] = max(0, len(distinct) - 1)
        if not distinct:
            out["note"] = "every fuse value gives these pairs: they say nothing about the fuse"
        elif not out["free_tests"]:
            out["note"] = "no free test: the pairs only determine the fuse"
    elif all(hits):
        out["note"] = "each pair has fuse values of its own, but no value gives all of them"
    else:
        out["note"] = "no value gives every pair: see why_none in per_pair"
    return out, good


class _Search:
    """What holds for some or for all of the unread values, over the blocks of Board.blocks. `show`: the clock steps to describe;
    `uv`: the voltage of an mv request."""

    def __init__(self, board, pstate, show, uv, top_mhz):
        self.board, self.pstate, self.show, self.uv, self.top_mhz = board, pstate, show, uv, top_mhz
        self.limits, self.total, self.entry = board.limit_entries(), 0, {}
        self.floor = board.pstates[pstate]["floor"]
        self.rows = [{"asks": None, "over": dict.fromkeys(self.limits, 0), "floor": 0} for _ in show]
        # highest clock first; steps of one clock keep the table's order
        self.steps = [] if uv is None else sorted(board.pstates[pstate]["steps"], key=lambda st: -st["mhz"])
        self.fits_to = max((v for v in board.levels if uv is not None and v <= uv + 1), default=None)
        self.best = [0] * len(self.steps)                         # values for which this step is the answer
        self.skipped = dict.fromkeys((st["mhz"] for st in self.steps), 0)
        self.over = dict.fromkeys(self.limits, 0)

    @staticmethod
    def _widen(old, column):
        lo, hi = min(column), max(column)
        return (lo, hi) if old is None else (min(old[0], lo), max(old[1], hi))

    def add(self, block):
        n = len(next(iter(block.values())))
        self.total += n
        for i in {*self.limits.values(), self.floor} - {None}:
            self.entry[i] = self._widen(self.entry.get(i), block[i])
        for row, step in zip(self.rows, self.show):
            asks = self.board.asks(self.pstate, step, block)
            row["asks"] = self._widen(row["asks"], asks)
            for name, i in self.limits.items():
                row["over"][name] += sum(map(operator.gt, asks, block[i]))
            if self.floor is not None:
                row["floor"] += sum(map(operator.ge, block[self.floor], block[step["voltage_map_entry"]]))
        if self.steps:
            self._clocks(block, n)

    def _clocks(self, block, n):
        """The highest step that fits, for each value, and the lower steps that do not fit."""
        answer = [None] * n                                       # its clock
        misses = {}                                               # clock -> values for which a step of that clock does not fit
        for k, step in enumerate(self.steps):
            asks, mhz = self.board.asks(self.pstate, step, block), step["mhz"]
            fits = [False] * n if self.fits_to is None else [a <= self.fits_to for a in asks]
            new = [j for j, (f, a) in enumerate(zip(fits, answer)) if f and a is None]
            self.best[k] += len(new)
            for name, i in self.limits.items():
                limit = block[i]
                self.over[name] += sum(asks[j] > limit[j] for j in new)
            for j in new:
                answer[j] = mhz
            if not all(fits):
                misses.setdefault(mhz, set()).update(j for j, (f, a) in enumerate(zip(fits, answer)) if not f and a is not None and a > mhz)
        for mhz, some in misses.items():
            self.skipped[mhz] += len(some)

    def _marks(self, over, boost):
        """A limit or the boost table that is exceeded; `_for_some_values` when not for every value."""
        row = {}
        for key, names in (("above_limit", sorted(n for n, k in over.items() if k == self.total)),
                           ("above_limit_for_some_values", sorted(n for n, k in over.items() if 0 < k < self.total))):
            if names:
                row[key] = names
        if boost:
            row["above_boost_table_max" + ("" if boost == self.total else "_for_some_values")] = True
        return row

    def point(self, k):
        row, step, top = self.rows[k], self.show[k], self.board.levels[-1]
        out = {"mhz": step["mhz"], "voltage_map_entry": step["voltage_map_entry"],
               "rail_mv": _span([self.board.level(v) for v in row["asks"]], 1000)}
        if row["floor"]:
            out["set_by"] = "P-state minimum" if row["floor"] == self.total else "clock step or P-state minimum"
        out.update(self._marks(row["over"], self.total if self.top_mhz and step["mhz"] > self.top_mhz else 0))
        if row["asks"][1] > top:
            out["above_regulator"] = "%sthe request is above the highest level; the highest level is given" \
                                     % ("" if row["asks"][0] > top else "for some fuse or temperature values ")
        return out

    def clock_row(self):
        clocks = [st["mhz"] for st, n in zip(self.steps, self.best) if n]
        if sum(self.best) < self.total:
            clocks.append(0)
        boost = sum(n for st, n in zip(self.steps, self.best) if self.top_mhz and st["mhz"] > self.top_mhz)
        out = dict({"mv": self.uv / 1000, CORE: _span(clocks)}, **self._marks(self.over, boost))
        lower = {mhz: n for mhz, n in self.skipped.items() if n}
        if lower:
            always = all(n == self.total for n in lower.values())
            out["lower_steps_that_need_more_mhz" + ("" if always else "_for_some_values")] = \
                _step_runs(lower, [st["mhz"] for st in self.board.pstates[self.pstate]["steps"]])
        return out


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
    for name, value, kinds in (("temperature_c", temperature_c, (int, float)), ("pstate", pstate, int)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, kinds)):
            raise ValueError("%s must be a %snumber, not %r" % (name, "whole " if kinds is int else "", value))
    if temperature_c is not None and not TEMP_RANGE[0] <= temperature_c <= TEMP_RANGE[1]:
        raise ValueError("temperature_c must be %d..%d, not %r" % (*TEMP_RANGE, temperature_c))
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
    used = board.used(p)
    if pairs:
        out["fit"], good = fit(board, pairs, version, temperature_c, p)
        if not good:
            out.update(evidence_status="not_found", scope="every speed fuse value %d..%d" % SPEEDO_RANGE)
            return out
        speedos = good
    elif speedo is None and board.reads_speedo(version):
        speedos = range(SPEEDO_RANGE[0], SPEEDO_RANGE[1] + 1)
    else:
        speedos = [speedo or 0]
    unknown = {}
    if board.override:
        out["speedo_from_vbios"] = board.override
    elif pairs:
        unknown["speedo"] = {"fitted": out["fit"]["compatible"]}
    elif not board.reads_speedo(version):
        out["speedo_has_no_effect"] = board.fixed_text()
    elif speedo is None:
        unknown["speedo"] = {"range": list(SPEEDO_RANGE), "searched": "every value"}
    if temperature_c is None and board.reads_temperature(used, version):
        unknown["temperature"] = {"range_c": list(TEMP_RANGE), "step_c": TEMP_STEP}
    if not board.override and "speedo_version" not in given:
        unknown["speedo_version"] = "assumed to be the map's %d; with another version stock uses the middle of each entry's range" % table_version
    if any(board._uses(i, lambda r: r["mode"] == 2) for i in used):
        unknown["mode_2_entries"] = "stock switches these map entries at run time: the results hold both states"
    out["inputs"] = {"given_fuses": given, "given_temperature_c": temperature_c, "unknown": unknown}
    steps, floor = board.pstates[p]["steps"], board.pstates[p]["floor"]
    top_mhz = board.boost_max.get(p)
    if mhz is not None:
        show = [board.step(p, _positive(mhz, "mhz"))]
    else:
        show = steps if mv is None else []
    found = _Search(board, p, show, None if mv is None else _positive(mv, "mv") * 1000, top_mhz)
    for block in board.blocks(speedos, version, temperature_c, used):
        found.add(block)
    out["limits_mv"] = {name: _span(found.entry[i], 1000) for name, i in board.limit_entries().items()}
    if board.patched:
        out["stock_board_correction"] = {"board": board.project, "map_entries": board.patched, "note":
            "stock replaces the values of these voltage limits on this board; the limits above are the corrected ones"}
    out["boost_table_max_mhz"] = top_mhz
    point = found.point
    if mhz is not None:
        want = _positive(mhz, "mhz")
        step, = show
        row = dict(point(0), request_mhz=want)
        if want - STEP_TOLERANCE_MHZ > step["mhz"]:
            row["extrapolation"] = "above the top clock step (%d MHz): stock gives the top step's voltage" % step["mhz"]
        out.update(mode="clocks", domains={CORE: row}, rail={"rail_mv": row["rail_mv"]})
    elif mv is not None:
        row = found.clock_row()
        out.update(mode="mv", points=[row],
                   points_note="highest clock step whose request fits under this voltage and that the regulator can give (0: none)")
    else:
        out.update(mode="curve", points=[point(k) for k in range(len(show))])
    if floor is not None:
        out["pstate_minimum"] = {"voltage_map_entry": floor, "mv": _span([board.level(v) for v in found.entry[floor]], 1000)}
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
