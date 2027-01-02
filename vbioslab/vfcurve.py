"""What rail voltage a VBIOS asks for at a clock, and what clock it asks for at a voltage (VFE evaluator).

`Board(decoded)` takes the `decoded` sections of one image (`inventory.describe_bytes`) and `vf_curve` answers one
request. The arithmetic is offline: a result is what the tables ask stock to do, never a proof that a part is stable
there. Rules and their proof are in docs/vf-curve.md and in RULES below. Everything that is not established is
refused (`Refused`), never guessed.
"""
import math
import struct

import boardrules
import clockrange
import inventory
import mapvolt
from evidence import cite

VOLT_STEP_UV = 6250                                   # what the regulator can set
# distance between two points of the GPC curve: stock's ClockManager slot +0x660, per chip. GP100..GP108 _nv019795rm returns
# 10000; GV100 _nv019796rm returns 6250 unless bit 3 of register 0x136e90 is set (10000); the result of a
# virtual call, which was not traced, can override that bit
POINT_STEP_UV = {1: 10000, 2: 10000, 3: 6250}
SUPPORTED_HAL = {1: "GP100 (clocks HAL 1)", 2: "GP102/GP104/GP106/GP107/GP108 (clocks HAL 2)", 3: "GV100 (clocks HAL 3)"}
SLAVE_RULES = ("ratio_before_rounding", "ratio_after_rounding")
CHIP_SLAVE_RULE = {1: "ratio_after_rounding", 2: "ratio_after_rounding", 3: "ratio_before_rounding"}
PAIR_KINDS = ("curve_point", "lowest_voltage_for")
FUSE_SAMPLES, TEMP_STEP = 32, 5
TWO_RAILS = ("[I] each program has one equation per rail, in rail order; a clock needs both rails: ask again with the other "
             "rail. rail_1_minus_rail_0_mv is the difference that the voltage policy permits; it is not applied to the values here. Checked on GP100 only: "
             "above the minimum voltage stock asked both rails of two Tesla P100 for the same voltage")
CURVE_MV = (625, 675, 725, 775, 825, 875, 925, 975, 1025, 1075)
CHECKED = {1: "GP100: the operating points the stock driver sent to two Tesla P100 PCIe cards (public nvdriver branch of dcr000): "
              "all voltages of both rails, the minimum voltage included, one fitted fuse value per card, and the three fabric "
              "clocks of 46 of 47 points. The temperature of a point is not recorded. Two more P100 PCIe cards with a later VBIOS "
              "build, read in their registers under stock: the idle voltages of both rails, loaded voltages 0 to 3 steps above "
              "the table, and the fabric clocks",
           3: "GV100: 14 GPC curve points and 8 memory/video points of two V100-PCIE-32GB cards under stock (nvdriver #534 "
              "captures), one fitted fuse value per card. No slave-domain point was checked",
           2: "GP10x: 11 PMU-evaluated points (GPC, memory, video) of one GTX 1080 Ti (GP102, VBIOS 86.02.39.00.9E) running "
              "under nvdriver with stock PMU firmware (nvdriver FIELD-REPORT-gtx-1080ti-gp102.md). NOT checked: any "
              "slave-domain point, GP104/106/107/108, P40, and the 10 mV curve points (only one of the 11 points lies "
              "on the GPC curve above its start)"}
EVIDENCE = ("vfe-eval", "vfe-grid", "vfe-ratio", "vfe-limits")
RULES = {
    "voltage_for_clock": "[D] stock takes the first V/F point that reaches the clock (_nv012733rm 0x6319090); the points are 10 mV "
                         "apart on Pascal and 6.25 mV on GV100 (ClockManager slot +0x660), and the answer is rounded up to the "
                         "regulator's 6.25 mV step; [O] whole-MHz points floored to the clock step",
    "clock_step": "[D] stock quantises through NDIV = clock x divider / reference and back with integer division "
                  "(_nv012721rm 0x633c0a0, _nv014137rm 0x633c1a0); [I] the step value here comes from the FLL table",
    "ratio": "[D] slave = master MHz x ratio // 100 (_nv012735rm 0x631a770), then the domain's quantise method; [I] that "
             "method rounds down",
    "ratio_before_rounding": "[I] the master is the curve value before the clock step: rests on one stock capture (#689). "
                             "The stock RM code passes a V/F point's clock; whether that is already rounded was not traced",
    "ratio_after_rounding": "[I] the master is the curve value after the clock step: stock's points of two Tesla P100 need it. Taken "
                            "over for the other Pascal chips without a check. It does not reproduce the GV100 capture #689",
    "minimum": "[O] the rail does not go below the value of its minimum-voltage equation, rounded up to the 6.25 mV step; "
               "domains[].rail_mv is what the domain itself asks for",
    "slope_limit": "[D] from `from_mv` up, the clock of a curve point is at most `mhz_per_point` above the one of the point before it "
                   "(PMU 0x276af, numbers of the clock program); applied before the clock step",
    "factory_offset": "[D] the factory offset is added to the clock of a curve point after the clock step, in whole MHz, and the sum is rounded "
                      "down to a clock step again (PMU 0x2482f); ratio domains follow the GPC clock with its offset",
    "table": "[O] a memory or video clock needs its program entry's voltage equation, rounded up to the 6.25 mV step",
}


PCIE = "PCIEGENCLK"
# what of a reply depends on the equations' values
RESULT_KEYS = ("evidence_status", "reason", "mode", "fit", "limits_mv", "minimum_mv", "domains", "rail", "points",
               "at_that_point", "table_domains_max_mhz", "pcie_generation_max")
COVERED = ("Kepler", "Maxwell1", "Maxwell2", "Pascal", "Volta")


class Refused(ValueError):
    """The tables or the chip are outside the rules that are established."""


_PACK, _UNPACK = struct.Struct("<f").pack, struct.Struct("<f").unpack


def f32(x):
    """`x` rounded to the 32-bit float that NVIDIA's PMU program calculates with."""
    try:
        return _UNPACK(_PACK(x))[0]
    except OverflowError:
        raise Refused("a value of an equation is too large for a 32-bit float")


def _finite(x):
    return x is not None and math.isfinite(x)


class Board:
    def __init__(self, decoded, rail=0):
        d, self.rail_index = decoded, rail
        need = {k: d.get(k) for k in ("voltage_map", "clock_programming", "clock_domains", "fll_table",
                                      "voltage_device", "voltage_rail")}
        for k, s in need.items():
            if not isinstance(s, dict) or s.get("status") != "decoded":
                why = (s or {}).get("reason") or (s or {}).get("status") or "absent"
                raise Refused("table %s is not decoded (%s)" % (k, why))
        vm, cp, cd, fll, dev, rail = need.values()
        if vm["version"] >> 4 != 3 or "variables" not in vm:
            raise Refused("voltage map version 0x%02x is not VFE 3.x" % vm["version"])
        if cp["version"] != 0x10:
            raise Refused("Clock Programming version 0x%02x: only 0x10 is covered" % cp["version"])
        self.hal = cd.get("header", {}).get("clocks_hal")
        if self.hal not in SUPPORTED_HAL:
            raise Refused("clocks HAL %r: voltage/clock rules are established only for %s"
                          % (self.hal, "; ".join(SUPPORTED_HAL.values())))
        self.vars, self.equs, self.programs = vm["variables"], vm["equation_entries"], cp["entries"]
        self._known, self._moving = {}, {}            # equations that passed the checks; whether one uses the voltage

        volt = [v for v in self.vars if v["name"] == "voltage"]
        if len(volt) != 1:
            raise Refused("%d voltage variables" % len(volt))
        self.v_lo, self.v_hi = (int(x) for x in volt[0]["out_range_f32"])
        self.rails = len(rail["entries"])
        if self.rail_index >= self.rails:
            raise Refused("this board has %d voltage rail(s): no rail %d" % (self.rails, self.rail_index))
        # the regulator of the normal operation; entries of other operations (sleep, IPC minimum) do not set the rail
        used = [e for e in dev["entries"] if e.get("type") and e.get("rail_index", 0) == self.rail_index
                and e.get("operation", "DEFAULT") == "DEFAULT"]
        if len(used) != 1:
            raise Refused("%d regulators for the normal operation of rail %d" % (len(used), self.rail_index))
        self.device, self.rail = used[0], rail["entries"][self.rail_index]
        base, scale = self.device["base_uv"], self.device["offset_scale_uv"]
        if self.device["type"] == 1:                  # GPIO lines: the scale is the step from one level to the next
            step = abs(scale)
        elif (base, scale) == (300000, 1000000):      # PWM, period 160
            step = VOLT_STEP_UV
        else:
            step = None
        if step != VOLT_STEP_UV or (self.v_lo - base) % VOLT_STEP_UV:
            raise Refused("the voltage step is established only for 6250 uV: a PWM regulator with base 300000 uV and scale "
                          "1000000 uV (period 160), or GPIO levels 6250 uV apart; this one is type %d, base %d uV, scale %d uV"
                          % (self.device["type"], base, scale))

        nafll = {(f["ref_freq_mhz"], f["mdiv"]) for f in fll["entries"] if f["used"]}
        if len(nafll) != 1 or 0 in next(iter(nafll), (0, 0)):
            raise Refused("the NAFLL entries do not give one reference clock and divider")
        ref, mdiv = next(iter(nafll))
        self.point_uv = POINT_STEP_UV[self.hal]
        # Pascal domains are 2x clocks (GPC2CLK); GV100's are 1x and use half the step.
        self.step = ref / mdiv / (2 if self.hal == 3 else 1)
        self.step_basis = "FLL table ref %d MHz / mdiv %d%s" % (ref, mdiv, " / 2 (1x domains)" if self.hal == 3 else "")

        names = [e["identity"]["name"] for e in cd["stock"]["entries"]]
        self.domains, ratio_masters = {}, []
        foc = d.get("factory_oc") if self.hal == 2 else None
        self.factory_mhz, memory_mhz = clockrange.delta(foc, "gpc"), clockrange.delta(foc, "mclk")
        for i, e in enumerate(cd["entries"]):
            if e.get("usage") != "MASTER":
                continue
            progs = [self.programs[k] for k in range(e["programming_first"], e["programming_last"] + 1)
                     if k < len(self.programs)]
            types = {p["type"] for p in progs}
            if types == {"MASTER_RATIO"} and len(progs) == 1 and progs[0]["source"] == "FLL" and i == 0:
                ratio_masters.append(names[i])
                self.gpc, self.gpc_prog = names[i], progs[0]
                self.domains[names[i]] = {"kind": "curve", "index": i, "ratio": 100}
                for s in progs[0]["slaves"]:
                    if s["domain_index"] is not None and s.get("ratio"):
                        self.domains[names[s["domain_index"]]] = {"kind": "ratio", "index": s["domain_index"],
                                                                  "ratio": s["ratio"]}
            elif types == {"MASTER_TABLE"}:
                more = memory_mhz if names[i] == clockrange.MCLK_NAME else 0
                rows = [(p["max_mhz"] + more, self._vf(p)) for p in progs]
                self.domains[names[i]] = {"kind": "table", "index": i, "rows": rows}
                slaves = sorted({s["domain_index"] for p in progs for s in p["slaves"] if s["domain_index"] is not None})
                for j in slaves:
                    pairs = [(next((s["mhz"] for s in p["slaves"] if s["domain_index"] == j), 0), self._vf(p))
                             for p in progs]
                    self.domains[names[j]] = {"kind": "table", "index": j, "master": names[i], "rows": pairs}
        if not ratio_masters:
            raise Refused("no single FLL MASTER_RATIO program for the GPC domain")
        self._check_root(self._vf(self.gpc_prog), 1)
        base, ramp = self.gpc_prog.get("fll_data") or (0, 0)
        self.slope = (base, ramp * self.point_uv >> 12) if ramp else None      # the ramp is MHz for each uV, 20.12 fixed point
        self._curves = {}

        pstate = d.get("pstate") or {}
        p0 = [e for e in pstate.get("entries", []) if e.get("level") == 15]
        self.p0_max = {}
        if len(p0) == 1:
            for name, dom in self.domains.items():
                c = p0[0].get("clocks", [])
                if dom["index"] < len(c) and c[dom["index"]].get("max_mhz"):
                    self.p0_max[name] = c[dom["index"]]["max_mhz"]
            if self.hal == 2:                         # with the factory offset and the SYS rule, as stock makes them
                made = (clockrange.ranges(d).get("pstates") or {}).get("P0") or {}
                self.p0_max.update({n: made[n][1] for n in self.p0_max if n in made})

    # ---- tables ------------------------------------------------------------------------------

    def _vf(self, program):
        eq = [v["vfe_equation"] for v in program.get("vf", []) if v["vfe_equation"] is not None]
        if len(eq) != self.rails:
            raise Refused("program %d has %d V/F equations for %d rails" % (program["index"], len(eq), self.rails))
        return eq[self.rail_index]

    def _equation(self, i):
        e = self._known.get(i)
        if e is None:
            e = self._known[i] = self._checked_equation(i)
        return e

    def _checked_equation(self, i):
        if i is None or not 0 <= i < len(self.equs):
            raise Refused("equation index %r is outside the table" % i)
        e = self.equs[i]
        if e["type"] not in (1, 2, 3):
            raise Refused("equation %d has type %d: only quadratic, min/max and compare are established" % (i, e["type"]))
        if not all(map(_finite, e.get("coefficients_f32", []) + [e.get("criteria_f32", 0.0)])) \
                or not e["out_range_f32"][0] <= e["out_range_f32"][1]:
            raise Refused("equation %d holds a value that is not a number, or a range that is upside down" % i)
        if e["type"] == 3 and e["function"] > 2 or e["type"] == 3 and "criteria_f32" not in e:
            raise Refused("equation %d: compare function %d or 16-bit criteria is not established" % (i, e["function"]))
        return e

    def _variable(self, i):
        if not 0 <= i < len(self.vars):
            raise Refused("variable index %d is outside the table" % i)
        v = self.vars[i]
        if v["type"] not in (2, 3, 4, 5, 6):
            raise Refused("variable %d has type %d (%s): not established" % (i, v["type"], v["name"] or "unnamed"))
        return v

    def _var_inputs(self, i, out, depth=0):
        if depth > 16:
            raise Refused("variable %d: references do not end" % i)
        v = self._variable(i)
        lo, hi = v["out_range_f32"]
        if lo == hi:
            return
        if v["type"] == 3:
            out.add(("temperature", v["channel"]))
        elif v["type"] == 4:
            if v.get("offset_raw") is None or "scale_raw" not in v:
                raise Refused("fuse variable %d carries no scale and offset" % i)
            out.add(("fuse", v["fuse_id"], i))
        elif v["type"] in (5, 6):
            parts = [self._variable(k)["out_range_f32"] for k in v["variables"]]
            if v["type"] == 5 and [0.0, 0.0] in parts:
                return
            for k in v["variables"]:
                self._var_inputs(k, out, depth + 1)

    def inputs(self, root):
        """The unread values the equation chain at `root` can depend on: ("fuse", id, variable) and
        ("temperature", channel). A variable whose clamp is one value, or whose coefficients are zero, is not one."""
        out, todo, seen = set(), [root], set()
        while todo:
            i = todo.pop()
            if i in seen:
                continue
            seen.add(i)
            e = self._equation(i)
            if e["next"] is not None:
                todo.append(e["next"])
            if e["type"] == 1:
                if e["coefficients_f32"][1] or e["coefficients_f32"][2]:
                    self._var_inputs(e["variable"], out)
                else:
                    self._variable(e["variable"])
            else:
                todo += e["equations"]
                if e["type"] == 3:
                    self._var_inputs(e["variable"], out)
        return out

    def _check_root(self, i, output_type):
        if self._equation(i)["output_type"] != output_type:
            raise Refused("equation %d has output type %d, expected %d (%s)"
                          % (i, self._equation(i)["output_type"], output_type, {1: "MHz", 2: "uV"}[output_type]))
        return self.inputs(i)

    # ---- evaluation --------------------------------------------------------------------------

    def _value(self, i, ctx):
        v = self._variable(i)
        lo, hi = v["out_range_f32"]
        if lo == hi:
            return lo
        t = v["type"]
        if t == 2:
            r = ctx["uv"]
            if ctx.get("free"):
                return max(r, lo)
        elif t == 3:
            r = ctx["temp"][v["channel"]]
        elif t == 4:
            r = ctx["fuse"][v["fuse_id"]]
        else:
            a, b = v["variables"]
            x = self._value(a, ctx)
            if t == 5:
                r = 0.0 if x == 0 else f32(x * self._value(b, ctx))
            else:
                r = f32(x + self._value(b, ctx))
        return min(max(r, lo), hi)

    def evaluate(self, i, ctx):
        """Equation `i` and its `next` chain in 32-bit floats: each result limited to its own out range, then added one
        after the other, from the first. Checked against NVIDIA's PMU program, run offline."""
        total, left = self._term(i, ctx), 64
        while self.equs[i]["next"] is not None:
            i, left = self.equs[i]["next"], left - 1
            if not left:
                raise Refused("equation %d: the chain does not end" % i)
            total = f32(total + self._term(i, ctx))
        return total

    def _term(self, i, ctx):
        """Equation `i` without its chain. With `still` in the context, one that does not use the voltage is calculated once."""
        still = ctx.get("still")
        if still is None or self._uses_voltage(i):
            return self._one(self._equation(i), ctx)
        if i not in still:
            still[i] = self._one(self._equation(i), ctx)
        return still[i]

    def _uses_voltage(self, i):
        """Whether equation `i`, without its chain, can change with the voltage."""
        if i not in self._moving:
            e = self._equation(i)
            self._moving[i] = True                    # also the answer for references that do not end
            var = lambda k: self.vars[k]["type"] == 2 or any(map(var, self.vars[k].get("variables") or ()))
            self._moving[i] = (e["type"] in (1, 3) and var(e["variable"])) or e["type"] != 1 and any(map(self._chain_moves, e["equations"]))
        return self._moving[i]

    def _chain_moves(self, i):
        seen = set()
        while i is not None and i not in seen:
            if self._uses_voltage(i):
                return True
            seen.add(i)
            i = self._equation(i)["next"]
        return False

    def whole(self, i, ctx):
        """The answer of equation `i`: MHz or uV, the whole part, as the PMU program returns it."""
        r = self.evaluate(i, ctx)
        if not abs(r) < 2 ** 31:
            raise Refused("equation %d: the answer does not fit 32 bits" % i)
        return int(r)

    def _one(self, e, ctx):
        if e["type"] == 1:
            a, b, c = e["coefficients_f32"]
            r = a
            if b or c:
                t = self._value(e["variable"], ctx)
                r = f32(f32(f32(f32(c * t) + b) * t) + a)
        elif e["type"] == 2:
            sides = e["equations"]
            if ctx.get("free") and not e["max"]:          # extrapolation: drop constant upper caps
                keep = [k for k in sides if not self._is_constant(k)]
                sides = keep or sides
            r = (max if e["max"] else min)(self.evaluate(k, ctx) for k in sides)
        else:
            t, c = self._value(e["variable"], ctx), e["criteria_f32"]
            r = self.evaluate(e["equations"][0 if (t == c, t >= c, t > c)[e["function"]] else 1], ctx)
        lo, hi = e["out_range_f32"]
        return min(max(r, lo), hi)

    def _is_constant(self, i):
        e = self._equation(i)
        return e["type"] == 1 and not any(e["coefficients_f32"][1:]) and e["next"] is None

    # ---- clock and voltage steps -------------------------------------------------------------

    def quantise(self, mhz):
        """Highest clock step, in whole MHz, that is not above the whole MHz of `mhz`."""
        m = int(mhz)
        n = int((m + 1) / self.step)
        while n and int(n * self.step) > m:
            n -= 1
        return int(n * self.step)

    def grid(self, top=None):
        """Voltages of the curve's points."""
        return range(self.v_lo, (top or self.v_hi) + 1, self.point_uv)

    def point_at(self, uv):
        """Voltage of the curve point that a rail at `uv` runs on: the highest one that is not above it."""
        return uv - (uv - self.v_lo) % self.point_uv if uv > self.v_lo else uv

    def rail_step(self, uv):
        """`uv` rounded up to a voltage the regulator can set."""
        return self.v_lo + -(-(uv - self.v_lo) // VOLT_STEP_UV) * VOLT_STEP_UV

    def _gpc(self, ctx, uv, limit=True):
        """(MHz before the clock step, MHz after it) of the GPC curve point at `uv`, with the factory offset and the slope limit."""
        key = (tuple(sorted(ctx["fuse"].items())), tuple(sorted(ctx["temp"].items())), bool(ctx.get("free")))
        if key not in self._curves:
            if len(self._curves) > 4096:
                self._curves.clear()
            self._curves[key] = {}, {}, {}
        plain, curve, still = self._curves[key]

        def whole(at):
            if at not in plain:
                plain[at] = int(self.evaluate(self._vf(self.gpc_prog), dict(ctx, uv=at, still=still)))
            return plain[at]

        if not (limit and self.slope) or uv < self.slope[0]:
            raw = whole(uv)
        else:
            # each point needs the one before it: go up from the last known one, or from the first that is limited
            first = self.v_lo + -(-max(self.slope[0] - self.v_lo, 0) // self.point_uv) * self.point_uv
            at = max(curve, default=first - self.point_uv)
            last = self.quantise(curve[at] if curve else whole(at)) if at >= self.v_lo else 0
            while at < uv:
                at += self.point_uv
                curve[at] = min(whole(at), last + self.slope[1])
                last = self.quantise(curve[at])
            raw = curve[uv]
        if not self.factory_mhz:
            return raw, self.quantise(raw)
        return raw + self.factory_mhz, self.quantise(self.quantise(raw) + self.factory_mhz)

    def _clock(self, dom, point, rule):
        if dom["kind"] == "curve":
            return point[1]
        return self.quantise(point[rule == "ratio_after_rounding"] * dom["ratio"] // 100)

    def clock_at(self, domain, ctx, rule):
        """Clock of a curve or ratio domain at ctx["uv"]."""
        return self._clock(self.domains[domain], self._gpc(ctx, self.point_at(ctx["uv"])), rule)

    def reaches(self, domain, ctx, rule, mhz):
        """Whether the clock at ctx["uv"] is `mhz` or more. The slope limit only lowers a clock: try without it first."""
        at = self._gpc(ctx, self.point_at(ctx["uv"]), limit=False)
        return self._clock(self.domains[domain], at, rule) >= mhz and self.clock_at(domain, ctx, rule) >= mhz

    def table_voltage(self, eq, ctx):
        """A table entry's voltage, rounded up to the step and not below the lowest step."""
        return max(self.v_lo, -(-self.whole(eq, ctx) // VOLT_STEP_UV) * VOLT_STEP_UV)

    def program_max(self, domain):
        dom = self.domains[domain]
        if dom["kind"] == "table":
            return max(m for m, _ in dom["rows"])
        top = self.gpc_prog["max_mhz"]
        if self.factory_mhz:
            top = self.quantise(top + self.factory_mhz)
        return top * dom["ratio"] // 100

    def voltage_for(self, domain, mhz, ctx, rule):
        """(uV or None, extrapolation reason or None) for `domain` to run at `mhz`."""
        dom, top = self.domains[domain], self.program_max(domain)
        if dom["kind"] == "table":
            rows = [(m, eq) for m, eq in dom["rows"] if m >= mhz]
            over = None
            if not rows:
                rows = [max(dom["rows"])]
                over = "above the top table entry (%d MHz): the VBIOS states no voltage for it; this is the top entry's" % top
            return self.table_voltage(min(rows)[1], dict(ctx, uv=self.v_lo)), over
        reasons = "above the program maximum (%d MHz)" % top if mhz > top else None
        for uv in self.grid():
            if self._clock(dom, self._gpc(ctx, uv), rule) >= int(mhz):
                return self.rail_step(uv), reasons
        free = dict(ctx, free=True)
        for uv in self.grid(self.device["max_uv"]):
            if self.clock_at(domain, dict(free, uv=uv), rule) >= int(mhz):
                return self.rail_step(uv), "not reached by the VBIOS curve (voltage up to %g mV, clock cap %d MHz): the polynomial " \
                           "without those clamps" % (self.v_hi / 1000, top)
        return None, "no voltage up to the rail maximum gives this clock, even without the curve's clamps"

    def limits(self, ctx):
        """{limit name: uV} of the rail's limit equations and the PWM device's maximum."""
        out = {"rail maximum (voltage device)": self.device["max_uv"]}
        for key, name in (("rel_limit_vfe", "reliability limit"), ("alt_rel_limit_vfe", "alternate reliability limit"),
                          ("ov_limit_vfe", "overvoltage limit")):
            i = self.rail.get(key)
            if i is not None:
                out[name] = self.whole(i, dict(ctx, uv=self.v_lo))
        return out

    def limit_inputs(self):
        out = set()
        for key in ("rel_limit_vfe", "alt_rel_limit_vfe", "ov_limit_vfe"):
            i = self.rail.get(key)
            if i is not None:
                out |= self._check_root(i, 2)
        return out

    def minimum(self, ctx):
        """The rail's minimum voltage (uV), rounded up to what the regulator can set."""
        return self.rail_step(max(self.v_lo, self.whole(self.rail["vmin_limit_vfe"], dict(ctx, uv=self.v_lo))))

    def boot(self, given):
        """(uV values, fuse id, range or None when given) of the rail's boot voltage, equation type 4. NVIDIA's start program in the VBIOS
        calculates it in whole numbers, not the PMU program: limit(c0 + c1 * x + (c2 * x * x >> 8)) >> 4."""
        i = self.rail.get("boot_voltage_vfe")
        e = self.equs[i] if i is not None and i < len(self.equs) else None
        if e is None or e["type"] != 4 or "type4_raw" not in e or e["next"] is not None:
            raise Refused("the rail table names no boot voltage equation of type 4")
        v = self._variable(e["variable"])
        lo, hi = v["out_range_f32"]
        if v["type"] != 4 or not (_finite(lo) and _finite(hi) and 0 <= lo <= hi < 1 << 16):
            raise Refused("the boot voltage does not use a fuse with a range")
        lo, hi = int(lo), int(hi)
        known = given.get(v["fuse_id"])
        xs = range(lo, hi + 1) if known is None else [min(max(int(known), lo), hi)]
        low, high, c0, c1, c2 = e["type4_raw"]
        return ([min(max(c0 + c1 * x + (c2 * x * x >> 8), low), high) >> 4 for x in xs], v["fuse_id"],
                [lo, hi] if known is None and lo != hi else None)

    def fuse_range(self, var):
        lo, hi = self.vars[var]["out_range_f32"]
        bounded = lambda a, b: _finite(a) and _finite(b) and abs(a) < 1e30 and abs(b) < 1e30
        if bounded(lo, hi):
            return (lo, hi)
        # An unclamped variable: if every use is a linear equation with a clamped result, the values at which the
        # results saturate cover everything the fuse can change.
        users = [e for e in self.equs if e["type"] in (1, 3) and e.get("variable") == var]
        ends = []
        for e in users:
            if e["type"] != 1 or e["coefficients_f32"][2] or not bounded(*e["out_range_f32"]):
                return None
            a, b, _ = e["coefficients_f32"]
            ends += [(x - a) / b for x in e["out_range_f32"]] if b else []
        if not ends or any(var in v.get("variables", []) for v in self.vars):
            return None
        return (min(ends), max(ends))


# ---- request -----------------------------------------------------------------------------------

def _number(x, what):
    if isinstance(x, bool):
        raise ValueError("%s must be a number, not %r" % (what, x))
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise ValueError("%s must be a number, not %r" % (what, x))
    if not math.isfinite(v) or v <= 0 and what != "temperature_c":
        raise ValueError("%s must be a positive number, not %r" % (what, x))
    return v


def _domain(board, name):
    hit = [k for k in board.domains if k.lower() == str(name).lower()]
    if not hit:
        raise ValueError("unknown clock domain %r; this image's: %s" % (name, ", ".join(board.domains)))
    return hit[0]


def _given_fuses(board, fuses):
    ids = {v["fuse_id"] for v in board.vars if v["type"] == 4}
    out = {}
    if fuses is not None and not isinstance(fuses, dict):
        raise ValueError("fuses is an object {fuse id: value}, not %r; this image's ids: %s" % (fuses, sorted(ids)))
    for k, v in (fuses or {}).items():
        try:
            i = int(str(k), 0)
        except ValueError:
            raise ValueError("fuses keys are VFE fuse ids, not %r; this image's: %s" % (k, sorted(ids)))
        if i not in ids:
            raise ValueError("fuse id %d is not in this image's VFE variables %s" % (i, sorted(ids)))
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("fuse %d must be a number, not %r" % (i, v))
        out[i] = float(v)
    return out


def _spread(lo, hi, n):
    """lo, hi and up to n evenly spaced whole values between."""
    vals = {lo, hi}
    for k in range(1, n):
        vals.add(float(round(lo + (hi - lo) * k / n)))
    return sorted(v for v in vals if lo <= v <= hi)


def _whole(lo, hi):
    return sorted({lo, hi, *(float(i) for i in range(math.ceil(lo), math.floor(hi) + 1))})


def _runs(values):
    """[[first, last]] runs of values that are at most 1 apart."""
    out = []
    for v in sorted(values):
        if out and v - out[-1][1] <= 1.0001:
            out[-1][1] = v
        else:
            out.append([v, v])
    return [[round(a, 3), round(b, 3)] for a, b in out]


def _fuse_vars(board, deps):
    """{fuse id: (lo, hi) clamp} of the fuse inputs in `deps`; an unbounded clamp is None."""
    out = {}
    for d in deps:
        if d[0] == "fuse":
            r = board.fuse_range(d[2])
            prev = out.get(d[1], r)
            out[d[1]] = None if r is None or prev is None else (min(r[0], prev[0]), max(r[1], prev[1]))
    return out


def _temps(temperature, channels, fine=False):
    if temperature is not None:
        return [temperature]
    if not channels:
        return [None]
    return [float(t) for t in range(0, 106, 1 if fine else TEMP_STEP)]


def _ctx(fuse, temp):
    return {"fuse": fuse, "temp": {0: temp, 1: temp}, "uv": 0}


def _pair(board, p):
    if not isinstance(p, (list, tuple)) or len(p) not in (2, 3):
        raise ValueError("each pair is [mV, MHz] or [mV, MHz, domain], not %r" % (p,))
    mv, mhz = _number(p[0], "pair mV"), _number(p[1], "pair MHz")
    name = _domain(board, p[2]) if len(p) == 3 else board.gpc
    uv = int(round(mv * 1000))
    if (uv - board.v_lo) % VOLT_STEP_UV or not board.v_lo <= uv <= board.v_hi:
        raise ValueError("pair voltage %g mV is not a 6.25 mV step in %g..%g mV" % (mv, board.v_lo / 1000, board.v_hi / 1000))
    return uv, int(mhz), name


def _reproduces(board, pair, ctx, rule, kind):
    uv, mhz, name = pair
    dom = board.domains[name]
    if dom["kind"] == "table":
        rows = [(m, eq) for m, eq in dom["rows"] if m >= mhz]
        return bool(rows) and board.table_voltage(min(rows)[1], dict(ctx, uv=board.v_lo)) == uv
    if kind == "curve_point":
        return board.reaches(name, dict(ctx, uv=uv), rule, mhz) and board.clock_at(name, dict(ctx, uv=uv), rule) == mhz
    return board.reaches(name, dict(ctx, uv=uv), rule, mhz) and \
        (uv <= board.v_lo or not board.reaches(name, dict(ctx, uv=uv - VOLT_STEP_UV), rule, mhz))


def _pair_deps(board, pair):
    dom = board.domains[pair[2]]
    if dom["kind"] == "table":
        rows = [(m, eq) for m, eq in dom["rows"] if m >= pair[1]]
        return board._check_root(min(rows)[1], 2) if rows else set()
    return board.inputs(board._vf(board.gpc_prog))


def fit(board, pairs, given, temperature, rule, kind="curve_point"):
    """All values of the one unread fuse (and, when not given, the temperatures) that reproduce every pair."""
    deps = set().union(*(_pair_deps(board, p) for p in pairs))
    ranges = {i: r for i, r in _fuse_vars(board, deps).items() if i not in given}
    if len(ranges) != 1:
        raise ValueError("fitting needs exactly one unread fuse; " + ("these pairs depend on fuse ids %s: give all but one in fuses"
                         % sorted(ranges) if ranges else "no unread fuse has an effect on these pairs"))
    fid, r = next(iter(ranges.items()))
    if r is None:
        raise Refused("fuse %d has no bounded clamp to search" % fid)
    channels = {d[1] for d in deps if d[0] == "temperature"}
    cands = [(f, t) for f in _whole(*r) for t in _temps(temperature, channels, fine=True)]
    best, order = 0, list(dict.fromkeys(pairs))
    for n, p in enumerate(order):
        left = [(f, t) for f, t in cands if _reproduces(board, p, _ctx(given | {fid: f}, t), rule, kind)]
        if not left:
            break
        cands, best = left, n + 1
    result = {"pair_kind": kind, "fuse_id": fid, "clamp": [round(x, 3) for x in r], "pairs": len(pairs), "distinct_pairs": len(order)}
    if best < len(order):
        f, t = cands[0]
        result.update(reproduces_all=False, compatible=[], note="no fuse value in the clamp%s reproduces every pair; "
                      "%d of %d (in the order given) can be met together, e.g. fuse %g; the first that cannot is "
                      "[%g mV, %d MHz, %s]" % (" at any temperature" if temperature is None else "", best, len(order), f,
                                              order[best][0] / 1000, order[best][1], order[best][2]))
        return result, None
    # a pair every fuse value meets at every searched temperature says nothing about the fuse
    silent = sum(all(_reproduces(board, p, _ctx(given | {fid: f}, t), rule, kind)
                     for f in _spread(*r, 8) for t in _temps(temperature, channels)) for p in order)
    unknowns = 1 + (temperature is None and bool(channels))
    fuses = sorted({f for f, _ in cands})
    result.update(reproduces_all=True, compatible=_runs(fuses), unknowns=unknowns,
                  pairs_that_constrain_nothing=silent, free_tests=max(0, len(order) - silent - unknowns))
    if temperature is None and channels:
        ts = [t for _, t in cands]
        result["compatible_temperature_c"] = [min(ts), max(ts)]
    if not result["free_tests"]:
        result["note"] = "no free test: the pairs only determine the unknowns"
    return result, (fid, fuses)


def _samples(board, deps, given, temperature, fitted):
    """[(fuse values, temperature)] covering every unread input, and what was unknown."""
    ranges = {i: r for i, r in _fuse_vars(board, deps).items() if i not in given}
    combos, unknown = [dict(given)], {}
    widest = max(ranges, key=lambda i: ranges[i][1] - ranges[i][0] if ranges[i] else 0, default=None)
    for i, r in sorted(ranges.items()):
        if fitted and fitted[0] == i:
            vals = fitted[1] if len(fitted[1]) <= FUSE_SAMPLES else sorted({*fitted[1][::len(fitted[1]) // FUSE_SAMPLES],
                                                                              fitted[1][-1]})
            unknown["fuse %d" % i] = {"fitted": _runs(fitted[1])}
        else:
            if r is None:
                raise ValueError("fuse %d has no bounded clamp: give it in fuses" % i)
            vals = _spread(*r, FUSE_SAMPLES if i == widest else 4)
            unknown["fuse %d" % i] = {"range_over_clamp": [round(x, 3) for x in r], "sampled": len(vals)}
        combos = [c | {i: v} for c in combos for v in vals]
    channels = {d[1] for d in deps if d[0] == "temperature"}
    temps = _temps(temperature, channels)
    if temperature is None and channels:
        unknown["temperature"] = {"range_c": [0, 105], "channels": sorted(channels), "step_c": TEMP_STEP}
    return [(c, t) for c in combos for t in temps], unknown


def _span(values, div=1):
    """One number when all samples agree, else [min, max]; None stays visible."""
    got = [v for v in values if v is not None]
    if not got:
        return None
    lo, hi = min(got) / div, max(got) / div
    lo, hi = (int(x) if x == int(x) else round(x, 3) for x in (lo, hi))
    return lo if lo == hi else [lo, hi]


def _minimums(board, deps, given, temperature, ctxs):
    """([set of minimum voltages that go with sample i], what else was unknown), or (None, reason)."""
    if board.rail.get("vmin_limit_vfe") is None:
        return None, "the rail table names no minimum-voltage equation"
    try:
        need = board._check_root(board.rail["vmin_limit_vfe"], 2)
        ranges = _fuse_vars(board, need)
    except Refused as exc:
        return None, str(exc)
    extra, unknown = {i: x for i, x in ranges.items() if i not in given and i not in _fuse_vars(board, deps)}, {}
    if None in extra.values():
        return None, "fuse %s has no bounded clamp: give it in fuses" % ", ".join(str(i) for i, x in sorted(extra.items()) if x is None)
    combos = [{}]
    for i, x in sorted(extra.items()):
        combos = [c | {i: v} for c in combos for v in _spread(*x, 4)]
        unknown["fuse %d" % i] = {"range_over_clamp": [round(v, 3) for v in x], "only_for": "minimum voltage"}
    new = {d[1] for d in need if d[0] == "temperature"} - {d[1] for d in deps if d[0] == "temperature"}
    temps = _temps(temperature, new) if new else [None]
    if new and temperature is None:
        unknown["temperature of the minimum voltage"] = {"range_c": [0, 105], "channels": sorted(new), "step_c": TEMP_STEP}
    out = []
    for ctx in ctxs:
        out.append({board.minimum(dict(ctx, fuse=ctx["fuse"] | c, temp=ctx["temp"] if t is None else _ctx({}, t)["temp"]))
                    for c in combos for t in temps})
    return out, unknown


def _below(uvs, mins):
    """True when each `uvs` is below the minimum voltage, text when only some are, False when none is."""
    got = [u < m for u, ms in zip(uvs, mins) if u is not None for m in ms]
    return "for some fuse/temperature values" if any(got) and not all(got) else bool(got) and all(got)


def _limit_state(uvs, limits):
    """Text verdict over the samples: uvs[i] is the rail of sample i (None: no voltage), limits[i] its limits."""
    over, unknown, total = {}, 0, len(uvs)
    for uv, lim in zip(uvs, limits):
        if uv is None:
            unknown += 1
            continue
        for name, v in lim.items():
            if uv > v + 0.5:
                over[name] = over.get(name, 0) + 1
    names = set().union(*(set(x) for x in limits))
    if unknown == total:
        return "limit unknown: no voltage"
    out = "; ".join("above %s%s" % (n, "" if c == total else " for some fuse/temperature values") for n, c in sorted(over.items()))
    out = out or "inside limits"
    if unknown:
        out += "; limit unknown for samples with no voltage"
    missing = {"reliability limit", "overvoltage limit"} - names
    return out + ("; limit unknown: no %s" % ", ".join(sorted(missing)) if missing else "")


def vf_curve(decoded, mhz=None, mv=None, clocks=None, fuses=None, temperature_c=None, pairs=None,
             slave_rule=None, pair_kind="curve_point", rail=0, pstate=None, family=None, generation=None):
    """One request against one image's decoded sections. At most one of mhz (GPC domain), mv and clocks; none gives a
    short curve. Unread fuses and temperature give [min, max] over their clamps, never one assumed value. Images with
    voltage map 0x20 (Kepler, Maxwell) go to mapvolt.curve. Without `slave_rule` the chip's own rule applies."""
    if pairs is not None and not pairs:
        raise ValueError("pairs is empty: give at least one [mV, MHz], or leave it out")
    if (decoded.get("voltage_map") or {}).get("version") == 0x20:
        if rail or slave_rule not in (None, "ratio_before_rounding") or pair_kind != "curve_point":
            raise ValueError("rail, slave_rule and pair_kind do not apply to Kepler and Maxwell images")
        try:
            return mapvolt.curve(decoded, family, generation, mhz=mhz, mv=mv, clocks=clocks, fuses=fuses,
                                 temperature_c=temperature_c, pairs=pairs, pstate=pstate)
        except mapvolt.Refused as exc:
            raise Refused(str(exc))
    if pstate is not None:
        raise ValueError("pstate applies to Kepler and Maxwell images only")
    if isinstance(rail, bool) or rail not in (0, 1):
        raise ValueError("rail must be 0 or 1, not %r" % (rail,))
    if sum(x is not None for x in (mhz, mv, clocks)) > 1:
        raise ValueError("give at most one of mhz, mv and clocks")
    if slave_rule is not None and slave_rule not in SLAVE_RULES:
        raise ValueError("slave_rule must be one of %s, not %r" % (", ".join(SLAVE_RULES), slave_rule))
    if pair_kind not in PAIR_KINDS:
        raise ValueError("pair_kind must be one of %s, not %r" % (", ".join(PAIR_KINDS), pair_kind))
    board = Board(decoded, rail)
    slave_rule = slave_rule or CHIP_SLAVE_RULE[board.hal]
    other = next(r for r in SLAVE_RULES if r != slave_rule)
    given = _given_fuses(board, fuses)
    temperature = None
    if temperature_c is not None:
        temperature = _number(temperature_c, "temperature_c")
        if not 0 <= temperature <= 105:
            raise ValueError("temperature_c must be 0..105 (the VFE temperature clamp)")
    curve_deps = board._check_root(board._vf(board.gpc_prog), 1)
    out = {"evidence_status": "found", "chip_rules": SUPPORTED_HAL[board.hal],
           "units": "MHz of the image's clock domains (%s%s); mV on %s"
                    % (board.gpc, ", twice the GPC clock tools show" if board.gpc == "GPC2CLK" else "",
                       "the shared rail" if board.rails == 1 else "rail %d of %d" % (rail, board.rails)),
           "steps": {"clock_mhz": board.step, "clock_basis": board.step_basis, "voltage_mv": VOLT_STEP_UV / 1000,
                     "curve_point_mv": board.point_uv / 1000,
                     "voltage_grid_mv": [board.v_lo / 1000, board.v_hi / 1000]},
           "slave_rule": slave_rule}
    if board.slope:
        out["slope_limit"] = {"from_mv": board.slope[0] / 1000, "mhz_per_point": board.slope[1]}
    if board.factory_mhz:
        out["factory_offset_mhz"] = board.factory_mhz
    if board.rails > 1:
        out["rails"] = {"this": rail, "count": board.rails, "note": TWO_RAILS}
    fitted = None
    if pairs:
        out["fit"], fitted = fit(board, [_pair(board, p) for p in pairs], given, temperature, slave_rule,
                                 pair_kind)
        if fitted is None:
            out["evidence_status"] = "not_found"
            out["scope"] = "every whole value of fuse %d in its clamp" % out["fit"]["fuse_id"]
            return out

    limit_deps = board.limit_inputs()
    ratio_names = [n for n, d in board.domains.items() if d["kind"] != "table"]
    if clocks is not None:
        if not isinstance(clocks, dict) or not clocks:
            raise ValueError("clocks is an object {domain: MHz}")
        request = {_domain(board, k): _number(v, "clock of %s" % k) for k, v in clocks.items()}
    elif mhz is not None:
        request = {board.gpc: _number(mhz, "mhz")}
    else:
        request = {}
    deps = set(limit_deps)
    deps |= curve_deps if not request or any(board.domains[n]["kind"] != "table" for n in request) or mv is not None else set()
    tables = [n for n, d in board.domains.items() if d["kind"] == "table"]
    unavailable = {}
    for n in (tables if mv is not None else [n for n in request if board.domains[n]["kind"] == "table"]):
        try:
            need = set().union(*(board._check_root(eq, 2) for _m, eq in board.domains[n]["rows"]))
        except Refused as exc:
            unavailable[n] = str(exc)
            continue
        missing = [i for i, r in _fuse_vars(board, need).items() if r is None and i not in given]
        if missing:
            unavailable[n] = "fuse %s has no bounded clamp: give it in fuses" % ", ".join(map(str, missing))
        else:
            deps |= need
    samples, unknown = _samples(board, deps, given, temperature, fitted)
    ctxs = [_ctx(f, t) for f, t in samples]
    limits = [board.limits(c) for c in ctxs]
    outside = {}
    for i, r in _fuse_vars(board, deps).items():
        if r and i in given and not r[0] <= given[i] <= r[1]:
            outside["fuse %d" % i] = {"given": given[i], "clamp": [round(x, 3) for x in r],
                                      "note": "outside the clamp of the VBIOS: the result is that of the nearest end, as in stock"}
    out["inputs"] = {"given_fuses": {str(k): v for k, v in given.items()},
                     "given_temperature_c": temperature, "unknown": unknown}
    if outside:
        out["inputs"]["outside_clamp"] = outside
    out["limits_mv"] = {name: _span([x.get(name) for x in limits], 1000) for name in limits[0]}
    try:
        uvs, fuse, over = board.boot(given)
    except Refused as exc:
        out["boot"] = {"mv": None, "reason": str(exc)}
    else:
        out["boot"] = {"mv": _span(uvs, 1000), "note": "calculated by the start program of the VBIOS, before the step of the regulator"}
        if over:
            out["boot"]["over_fuse"] = {"fuse": fuse, "range": over}
    mins, more = _minimums(board, deps, given, temperature, ctxs)
    if mins is None:
        out["minimum_mv"], out["minimum_not_available"] = None, more
    else:
        out["minimum_mv"] = _span([m for ms in mins for m in ms], 1000)
        unknown.update(more)

    if request:
        out["mode"] = "clocks"
        need, rows = {}, {}
        for name, want in request.items():
            if name in unavailable:
                rows[name] = {"request_mhz": want, "rail_mv": None, "limits": "limit unknown",
                              "not_available": unavailable[name]}
                continue
            res = [board.voltage_for(name, want, c, slave_rule) for c in ctxs]
            need[name] = [uv for uv, _ in res]
            row = {"request_mhz": want, "rail_mv": _span(need[name], 1000),
                   "limits": _limit_state(need[name], limits)}
            why = sorted({w for _, w in res if w})
            if why:
                row["extrapolation"] = why
                if any(w is None for _, w in res):
                    row["extrapolation_for"] = "some fuse/temperature values"
            if None in need[name]:
                row["no_voltage_for"] = "%d of %d samples" % (need[name].count(None), len(ctxs))
            top = board.p0_max.get(name)
            row["stock_p0_max_mhz"] = top
            if top is not None:
                row["above_stock_p0"] = want > top
            if board.domains[name]["kind"] == "ratio":
                alt = [board.voltage_for(name, want, c, other)[0] for c in ctxs]
                if alt != need[name]:
                    row["rail_mv_" + other] = _span(alt, 1000)
            rows[name] = row
        if PCIE in rows:          # the "clock" of this domain is a PCIe generation
            rows[PCIE] = {k.replace("_mhz", "_generation"): v for k, v in rows[PCIE].items()}
        if not need:
            out.update(evidence_status="not_available", reason="; ".join(unavailable.values()), domains=rows)
            return out
        rail = [None if any(need[n][i] is None for n in need) else max(need[n][i] for n in need) for i in range(len(ctxs))]
        setters = sorted({n for i, r in enumerate(rail) if r is not None for n in need if need[n][i] == r})
        setters = setters or sorted(n for n in need if None in need[n])
        out["domains"] = rows
        below = _below(rail, mins) if mins else False
        if below:                                     # the rail never goes below its minimum
            setters = ([] if below is True else setters) + ["minimum voltage"]
            asked = _span(rail, 1000)
            pairs_ = [(None if u is None else max(u, m), lim) for u, ms, lim in zip(rail, mins, limits) for m in ms]
            rail, limits = [u for u, _ in pairs_], [lim for _, lim in pairs_]
        out["rail"] = {"rail_mv": _span(rail, 1000), "set_by": setters, "limits": _limit_state(rail, limits),
                       "covers": "only the requested domains; every other running domain also needs its own voltage"}
        if below:
            out["rail"]["domains_ask_mv"] = asked
        if set(rows) - set(need):
            out["rail"]["excludes"] = sorted(set(rows) - set(need))
            out["evidence_status"] = "partial"
            out["coverage"] = "rail of %s only" % ", ".join(sorted(need))
        if None in rail:
            out["rail"]["no_voltage_for"] = "%d of %d samples" % (rail.count(None), len(rail))
        if mhz is not None:
            out["at_that_point"] = _at_points(board, ratio_names, ctxs, need[board.gpc], slave_rule, other)
    else:
        if mv is not None:
            uv = _number(mv, "mv") * 1000
            step = board.v_lo + int((uv - board.v_lo + 1e-6) // VOLT_STEP_UV) * VOLT_STEP_UV
            if step < board.v_lo:
                raise ValueError("%g mV is below the lowest voltage step of the curve, %g mV" % (uv / 1000, board.v_lo / 1000))
            steps = [step]
            out["mode"] = "mv"
            if step > board.v_hi:
                out["extrapolation"] = ("above the curve's voltage range (%g mV): the VBIOS clamps the voltage there, so "
                                        "stock asks no higher clock; this says nothing about the silicon" % (board.v_hi / 1000))
            if step != uv:
                out["rounded_down_to_mv"] = step / 1000
        else:
            steps = [int(x * 1000) for x in CURVE_MV if board.v_lo <= x * 1000 <= board.v_hi]
            out["mode"] = "curve"
        table = []
        for uv in steps:
            row = {"mv": uv / 1000}
            for n in ratio_names:
                at = [board.clock_at(n, dict(c, uv=uv), slave_rule) for c in ctxs]
                row[n] = _span(at)
                if board.domains[n]["kind"] == "ratio":
                    alt = [board.clock_at(n, dict(c, uv=uv), other) for c in ctxs]
                    if alt != at:
                        row.setdefault(other, {})[n] = _span(alt)
            row["limits"] = _limit_state([uv] * len(ctxs), limits)
            if mins and _below([uv] * len(ctxs), mins):
                row["below_minimum_voltage"] = _below([uv] * len(ctxs), mins)
            table.append(row)
        out["points"] = table
        if mv is not None:
            out["table_domains_max_mhz"] = {
                n: _span([max([m for m, eq in board.domains[n]["rows"]
                               if board.table_voltage(eq, dict(c, uv=board.v_lo)) <= steps[0]], default=0) for c in ctxs])
                for n in tables if n not in unavailable}
            if PCIE in out["table_domains_max_mhz"]:
                out["pcie_generation_max"] = out["table_domains_max_mhz"].pop(PCIE)
            if unavailable:
                out["table_domains_not_available"] = unavailable
            out["table_domains_note"] = ("highest table entry whose voltage fits under this rail (0: none). A domain shown as a "
                                         "hexadecimal number is the driver's mask of a domain without a public name")
        out["stock_p0_max_mhz"] = {n: board.p0_max[n] for n in ratio_names if n in board.p0_max}
    window = next((e["slave_minus_master_mv"] for e in (decoded.get("voltage_policy") or {}).get("entries") or [] if "slave_minus_master_mv" in e and (e["master_domain"], e["slave_domain"]) == (0, 1)), None)
    if window:
        out["rail_1_minus_rail_0_mv"] = {"least": window[0], "most": window[1], "applied": False}
    out["domain_ratios_percent"] = {n: d["ratio"] for n, d in board.domains.items() if d["kind"] == "ratio"}
    out["table_domains"] = tables
    out["rules"] = [RULES[k] for k in ("voltage_for_clock", "clock_step", "ratio", slave_rule)] \
        + ([RULES["slope_limit"]] if board.slope else []) + ([RULES["factory_offset"]] if board.factory_mhz else []) \
        + ([RULES["table"]] if tables else []) + ([RULES["minimum"]] if mins else [])
    out["checked_against_hardware"] = CHECKED[board.hal]
    out["notes"] = ["A curve voltage is what stock asks for, not a proof of stability.",
                    "Not applied: power, thermal and reliability arbitration, fuse-version "
                    "fallback to the default value, fabric ratios other than the VBIOS ones."]
    out["evidence"] = cite(*EVIDENCE)
    return out


def _at_points(board, names, ctxs, gpc_uv, rule, other):
    """Clocks of the curve and ratio domains at the V/F point chosen for the GPC request."""
    out = {}
    for n in names:
        at = [None if u is None else board.clock_at(n, dict(c, uv=u, free=u > board.v_hi), rule) for c, u in zip(ctxs, gpc_uv)]
        out[n] = _span(at)
        if board.domains[n]["kind"] == "ratio":
            alt = [None if u is None else board.clock_at(n, dict(c, uv=u, free=u > board.v_hi), other)
                   for c, u in zip(ctxs, gpc_uv)]
            if alt != at:
                out.setdefault(other, {})[n] = _span(alt)
    return out


def from_file(path, **request):
    """vf_curve for an image file."""
    with open(path, "rb") as stream:
        b = stream.read(inventory.MAX_FILE + 1)
    r = inventory.describe_bytes(b, path)
    if not r.get("nvidia"):
        raise ValueError("%s holds no NVIDIA PCI ROM image" % path)
    out = {"image": {"sha256": r["sha256"], "device": r["device"]}}
    try:
        ids = r.get("inferred") or {}
        out.update(driver_curve(r["decoded"], family=ids.get("family"), generation=ids.get("generation"), **request))
    except Refused as exc:
        out.update(evidence_status="not_available", reason=_why(r, ids, str(exc)))
        return out
    if _short(r):
        out["incomplete_file"] = "the file is shorter than the lengths in its image headers; the tables used here are in the part that is there"
    return out


def driver_curve(decoded, family=None, generation=None, **request):
    """vf_curve on the values stock uses. Where stock replaces VFE equations or clock programs for this board (boardrules), the reply
    holds the answer with the driver's values and, in `answer_with_raw_vbios_values`, the one with the VBIOS's own."""
    patched, used = boardrules.apply_vfe(decoded, family)
    patched, programs = boardrules.apply_programs(patched, family)
    used += programs
    if not used:
        return vf_curve(decoded, family=family, generation=generation, **request)
    out = vf_curve(patched, family=family, generation=generation, **request)
    out["answer_uses"] = "driver values: stock %s replaces table values on this board (%s)" % (boardrules.DATA["driver"],
                                                                                           ", ".join(used))
    try:
        raw = vf_curve(decoded, family=family, generation=generation, **request)
    except (Refused, ValueError) as exc:
        raw = {"evidence_status": "not_available", "reason": str(exc)}
    out["answer_with_raw_vbios_values"] = {k: raw[k] for k in RESULT_KEYS if k in raw}
    return out


def _short(record):
    return any(not x.get("complete", True) for x in record.get("chain") or [])


def _why(record, ids, detail):
    """The reason of a refusal: a chip without rules, a file that is too short, or the table at fault."""
    chip = ids.get("family") or ids.get("generation") or "this chip"
    if ids.get("generation") not in COVERED:
        return ("there are no voltage rules for %s in this tool (Kepler, Maxwell, Pascal and GV100 only); this does not "
                "say that the image has no such tables. Detail: %s" % (chip, detail))
    if _short(record):
        return "the file is shorter than the lengths in its image headers: a part of the %s image is missing. Detail: %s" % (chip, detail)
    conflict = "; the ids in this image do not agree with each other (identity_conflict)" if record.get("identity_conflict") else ""
    return "%s image: %s%s" % (chip, detail, conflict)
