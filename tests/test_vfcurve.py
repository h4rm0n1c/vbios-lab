"""The voltage/frequency evaluator (vbioslab/vfcurve.py).

`Synthetic` needs no image. `StockPoints` runs against indexed corpus images and skips without them; the measured
values are quoted from nvdriver #534 (stock PMU curve captures of two V100-PCIE-32GB cards), #689 and nvdriver's
GTX 1080 Ti field report. `mini_*` is a second, deliberately plain evaluator written for this file.
"""
import copy
import json
import os
import sys
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import boardrules  # noqa: E402
import inventory  # noqa: E402
import mcp_server  # noqa: E402
import vfcurve  # noqa: E402

FLT = 3.4028234663852886e38


def mini_value(d, i, uv, fuse, temp):
    v = d["voltage_map"]["variables"][i]
    lo, hi = v["out_range_f32"]
    if lo == hi:
        return lo
    if v["name"] == "voltage":
        r = uv
    elif v["name"] == "temperature":
        r = temp
    elif v["name"] == "fuse":
        r = fuse
    else:
        a, b = (mini_value(d, k, uv, fuse, temp) for k in v["variables"])
        r = a * b if v["name"] == "product" else a + b
    return sorted((lo, r, hi))[1]


def mini_eq(d, i, uv, fuse, temp):
    e = d["voltage_map"]["equation_entries"][i]
    if e["name"] == "quadratic":
        a, b, c = e["coefficients_f32"]
        t = mini_value(d, e["variable"], uv, fuse, temp) if b or c else 0
        r = a + b * t + c * t ** 2
    elif e["name"] == "min/max":
        r = (max if e["max"] else min)([mini_eq(d, k, uv, fuse, temp) for k in e["equations"]])
    else:
        t, c = mini_value(d, e["variable"], uv, fuse, temp), e["criteria_f32"]
        hit = [t == c, t >= c, t > c][e["function"]]
        r = mini_eq(d, e["equations"][0 if hit else 1], uv, fuse, temp)
    lo, hi = e["out_range_f32"]
    r = sorted((lo, r, hi))[1]
    return r if e["next"] is None else r + mini_eq(d, e["next"], uv, fuse, temp)


def mini_clock(step_halves, mhz):
    """Highest whole-MHz value of the grid k * step_halves / 2 that is not above int(mhz)."""
    return max(k * step_halves // 2 for k in range(int(mhz) * 2 // step_halves + 2) if k * step_halves // 2 <= int(mhz))


def mini_voltage(d, root, mhz, fuse, temp, ratio=100):
    for n in range(0, 117):
        uv = 450000 + 6250 * n
        if mini_clock(15, int(mini_eq(d, root, uv, fuse, temp)) * ratio // 100) >= mhz:
            return uv / 1000
    return None


def quad(coefficients, variable=0, lo=-FLT, hi=FLT, nxt=None, out=1):
    return {"type": 1, "name": "quadratic", "variable": variable, "next": nxt, "out_range_f32": [lo, hi],
            "output_type": out, "coefficients_f32": list(coefficients)}


def variable(name, lo=-FLT, hi=FLT, **more):
    types = {"voltage": 2, "temperature": 3, "fuse": 4, "product": 5, "sum": 6}
    return dict(type=types[name], name=name, out_range_f32=[lo, hi], **more)


def synthetic():
    """A GV100-shaped board: GPC MHz = 0.002 V(uV) - 500 + 0.2 (fuse - 1900), temperature has no weight below 50 C."""
    ok = {"status": "decoded"}
    variables = [variable("voltage", 450000.0, 1175000.0),
                 variable("fuse", 1800.0, 2000.0, fuse_id=7, scale_raw=4096, offset_raw=0),
                 variable("temperature", 0.0, 105.0, channel=0)]
    equations = [
        quad((-880.0, 0.002, 0.0), 0, nxt=1),                                  # 0: GPC MHz
        quad((0.0, 0.2, 0.0), 1),                                              # 1: fuse term
        quad((1100000.0, -1000.0, 0.0), 2, 1025000.0, 1068750.0, out=2),       # 2: reliability limit
        quad((1125000.0, 0.0, 0.0), 0, out=2),                                 # 3: overvoltage limit
        quad((701000.0, 0.0, 0.0), 0, out=2),                                  # 4: memory entry
    ]
    program = lambda i, t, src, mhz, eq, slaves: {"index": i, "type": t, "source": src, "max_mhz": mhz,
                                                  "vf": [{"vfe_equation": eq}], "slaves": slaves}
    programs = [program(0, "MASTER_RATIO", "FLL", 1912, 0, [{"domain_index": 1, "ratio": 95}]),
                program(1, "MASTER_TABLE", "PLL", 877, 4, [])]
    name = lambda n: {"identity": {"name": n}}
    return {
        "voltage_map": dict(ok, version=0x30, variables=variables, equation_entries=equations),
        "clock_programming": dict(ok, version=0x10, entries=programs),
        "clock_domains": dict(ok, header={"clocks_hal": 3}, stock={"entries": [name("GPCCLK"), name("XBARCLK"), name("MCLK")]},
                              entries=[{"usage": "MASTER", "programming_first": 0, "programming_last": 0},
                                       {"usage": "SLAVE", "master_index": 0},
                                       {"usage": "MASTER", "programming_first": 1, "programming_last": 1}]),
        "fll_table": dict(ok, entries=[{"used": True, "ref_freq_mhz": 405, "mdiv": 27}]),
        "voltage_device": dict(ok, entries=[{"type": 2, "pwm": True, "base_uv": 300000, "offset_scale_uv": 1000000, "max_uv": 1300000}]),
        "voltage_rail": dict(ok, entries=[{"rel_limit_vfe": 2, "alt_rel_limit_vfe": None, "ov_limit_vfe": 3}]),
        "pstate": dict(ok, entries=[{"level": 15, "clocks": [{"max_mhz": 1380}, {"max_mhz": 1305}, {"max_mhz": 877}]}]),
    }


def made_up():
    """A table with every variable and equation type; the numbers are not from a card."""
    f = lambda k: vfcurve.f32(k)
    compare = lambda v, at, then, other, function: {"type": 3, "name": "compare", "variable": v, "next": None, "function": function,
                                                    "out_range_f32": [-FLT, FLT], "criteria_f32": at, "equations": [then, other]}
    ends = lambda a, b, top, nxt=None, lo=-FLT, hi=FLT: {"type": 2, "name": "min/max", "next": nxt, "max": top, "equations": [a, b],
                                                         "out_range_f32": [lo, hi]}
    board = object.__new__(vfcurve.Board)
    board._known, board._moving = {}, {}
    board.vars = [variable("fuse", 1700.5, 2200.25, fuse_id=7, scale_raw=4096, offset_raw=0),
                  variable("temperature", 10.0, 105.0, channel=0), variable("voltage", 450000.0, 1175000.0),
                  variable("product", variables=[0, 1]), variable("sum", variables=[3, 2]), variable("voltage", 7.5, 7.5),
                  variable("fuse", fuse_id=9, scale_raw=6000, offset_raw=-40), variable("product", 0.0, 2e7, variables=[2, 1])]
    q = lambda v, c, nxt=None, lo=-FLT, hi=FLT: quad([f(k) for k in c], v, lo, hi, nxt)
    board.equs = [q(0, (-9250.3, 5.17, -0.00091), 1), q(1, (0, 6.1, -0.0051), 2), q(2, (0, 0.0105, -4e-9), 3), q(4, (0, -1e-5, 0)),
                  ends(0, 5, 0, 6, 0.0, 1900.0), q(6, (1500, 1.3, 0)), q(7, (0, -3.3e-6, 0), None, -40.0, 0.0), compare(2, 700000.0, 4, 5, 1),
                  compare(1, 30.0, 5, 4, 0), compare(1, 30.0, 5, 4, 2), q(5, (1, 2.5, 0.1)), ends(0, 5, 1)]
    return board


class AgainstNvidia(unittest.TestCase):
    def test_answers_are_those_of_the_pmu_program(self):
        """Expected: NVIDIA's own evaluator (PMU program of GV100, 580.178.04), run offline on this table."""
        board = made_up()
        for root, uv, temp, raw, want in (
                (0, 506250, -10, (1981, 14), 1765), (0, 850000, 83, (1868, 146), 3727),       # the order of the sum decides
                (1, 1025000, 81, (1715, -88), 7008), (1, 1206250, 49, (1847, -107), 7089),
                (0, 600000, 63, (1944, 33), 2578), (1, 1087500, 30, (2256, -258), 6855),      # 64-bit floats give another number
                (2, 887500, 66, (1894, -48), 6158), (4, 468750, 100, (2063, 144), 1681), (5, 468750, 100, (2063, 144), 1721),
                (6, 1000000, -10, (1682, 81), -33), (11, 443750, 47, (1794, 96), 1630), (3, 975000, 12, (2053, -35), -9),
                (7, 468750, 100, (2063, 144), 1721), (7, 975000, 12, (2053, -35), 1341), (8, 468750, 100, (2063, 144), 1681),
                (9, 975000, 12, (2053, -35), 1341), (10, 975000, 12, (2053, -35), 25), (11, 975000, 12, (2053, -35), 4025)):
            fuse = {7: raw[0], 9: (raw[1] * 6000 >> 12) - 40}
            self.assertEqual(board.whole(root, {"uv": uv, "temp": {0: temp}, "fuse": fuse}), want, (root, uv, temp, raw))

    def test_values_that_are_no_answer_are_refused(self):
        ctx = {"uv": 800000, "temp": {0: 40}, "fuse": {7: 1900, 9: 0}}
        for change in ({"coefficients_f32": [3e9, 0.0, 0.0]}, {"coefficients_f32": [float("nan"), 0.0, 0.0]},
                       {"coefficients_f32": [0.0, 3e38, 0.0]}, {"out_range_f32": [5.0, 1.0]}, {"next": 10}):
            board = made_up()
            board.equs[10].update(change)
            with self.assertRaises(vfcurve.Refused, msg=str(change)):
                board.whole(10, ctx)

    def test_boot_voltage_is_the_one_of_the_start_program(self):
        """Expected: NVIDIA's start program of a GP100 VBIOS (BIT 'p' application 4), run offline on these rows."""
        board, usual = made_up(), [10000000, 12000000, 19000000, -4300, 0]
        board.rail = {"boot_voltage_vfe": 0}
        for x, raw, want in ((1700, usual, 730625), (2000, usual, 650000), (2199, usual, 625000), (1999, usual[:4] + [57], 705877),
                             (1999, usual[:4] + [-57], 625000), (1900, [10400000] * 2 + usual[2:], 650000)):
            board.equs[0] = {"type": 4, "variable": 0, "next": None, "type4_raw": raw}
            self.assertEqual(board.boot({7: x}), ([want], 7, None), (x, raw))
        board.equs[0]["type4_raw"] = usual
        values, fuse, over = board.boot({})
        self.assertEqual((min(values), max(values), len(values), fuse, over), (625000, 730625, 501, 7, [1700, 2200]))
        board.rail = {"boot_voltage_vfe": 1}
        self.assertRaises(vfcurve.Refused, board.boot, {})


class Synthetic(unittest.TestCase):
    def test_unknown_fuse_is_a_range_over_the_whole_clamp(self):
        d = synthetic()
        r = vfcurve.vf_curve(d, mhz=1380)
        every = [mini_voltage(d, 0, 1380, f, 35) for f in range(1800, 2001)]
        self.assertEqual(r["rail"]["rail_mv"], [min(every), max(every)])
        self.assertIn("fuse 7", r["inputs"]["unknown"])
        self.assertEqual(vfcurve.vf_curve(d, mhz=1380, fuses={"7": 1900})["rail"]["rail_mv"], mini_voltage(d, 0, 1380, 1900, 35))

    def test_clock_at_a_voltage_and_the_step(self):
        d = synthetic()
        r = vfcurve.vf_curve(d, mv=940, fuses={"7": 1900})        # 940 is off the grid: 937.5
        self.assertEqual(r["rounded_down_to_mv"], 937.5)
        self.assertEqual(r["points"][0]["GPCCLK"], 1372)          # raw 995+0: the grid below 995 in halves of 15
        self.assertEqual(r["points"][0]["GPCCLK"], mini_clock(15, mini_eq(d, 0, 937500, 1900, 0)))

    def test_slope_limit_uses_the_rounded_clock_of_the_point_before(self):
        d = synthetic()
        d["voltage_map"]["equation_entries"][0] = quad((-5400.0, 0.012, 0.0), 0)      # 75 MHz for each point
        d["clock_programming"]["entries"][0]["fll_data"] = [500000, 23]                # 23 * 6250 >> 12 = 35 MHz for each point
        at = lambda mv: vfcurve.vf_curve(d, mv=mv, fuses={"7": 1900})["points"][0]["GPCCLK"]
        # 525 is below the limit's start; 525 + 35 = 560 -> 555, 590 -> 585, 620 -> 615
        self.assertEqual([at(mv) for mv in (493.75, 500, 506.25, 512.5)], [525, 555, 585, 615])
        self.assertEqual([vfcurve.vf_curve(d, mhz=mhz, fuses={"7": 1900})["rail"]["rail_mv"] for mhz in (525, 540, 585)], [493.75, 500, 506.25])

    def test_ratio_domains_and_which_domain_sets_the_rail(self):
        d = synthetic()
        r = vfcurve.vf_curve(d, clocks={"gpcclk": 1380, "XBARCLK": 1400, "MCLK": 877}, fuses={"7": 1900})
        self.assertEqual(r["domains"]["XBARCLK"]["rail_mv"], mini_voltage(d, 0, 1400, 1900, 35, ratio=95))
        self.assertEqual(r["domains"]["MCLK"]["rail_mv"], 706.25)      # 701 mV rounded up to the step
        self.assertEqual(r["rail"]["set_by"], ["XBARCLK"])
        self.assertTrue(r["domains"]["XBARCLK"]["above_stock_p0"])
        self.assertFalse(r["domains"]["GPCCLK"]["above_stock_p0"])

    def test_above_the_limits_and_beyond_the_curve_is_reported_not_clamped(self):
        d = synthetic()
        r = vfcurve.vf_curve(d, clocks={"GPCCLK": 1710}, fuses={"7": 1900}, temperature_c=40)
        self.assertEqual(r["rail"]["rail_mv"], mini_voltage(d, 0, 1710, 1900, 40))
        self.assertIn("above reliability limit", r["rail"]["limits"])
        self.assertNotIn("extrapolation", r["domains"]["GPCCLK"])
        far = vfcurve.vf_curve(d, clocks={"GPCCLK": 1900}, fuses={"7": 1900})["domains"]["GPCCLK"]
        self.assertGreater(far["rail_mv"], 1175)                 # past the voltage variable's clamp
        self.assertIn("extrapolation", far)
        self.assertIn("above overvoltage limit", far["limits"])
        none = vfcurve.vf_curve(d, clocks={"GPCCLK": 2400}, fuses={"7": 1900})["domains"]["GPCCLK"]
        self.assertIsNone(none["rail_mv"])
        self.assertIn("limit unknown", none["limits"])
        mclk = vfcurve.vf_curve(d, clocks={"MCLK": 1000})["domains"]["MCLK"]
        self.assertIn("states no voltage", mclk["extrapolation"][0])

    def test_missing_limit_is_said(self):
        d = synthetic()
        d["voltage_rail"]["entries"][0]["ov_limit_vfe"] = None
        self.assertIn("limit unknown: no overvoltage limit", vfcurve.vf_curve(d, mhz=1380)["rail"]["limits"])

    def test_fit_reports_every_value_and_the_free_tests(self):
        d = synthetic()
        pairs = [[mv, mini_clock(15, mini_eq(d, 0, mv * 1000, 1931, 0))] for mv in (800, 900, 1000)]
        r = vfcurve.vf_curve(d, mv=900, pairs=pairs)
        lo, hi = r["fit"]["compatible"][0]
        for f in (lo, hi):
            self.assertTrue(all(mini_clock(15, mini_eq(d, 0, mv * 1000, f, 0)) == mhz for mv, mhz in pairs))
        for f in (lo - 1, hi + 1):
            self.assertFalse(all(mini_clock(15, mini_eq(d, 0, mv * 1000, f, 0)) == mhz for mv, mhz in pairs))
        self.assertLessEqual(lo, 1931)
        self.assertLessEqual(1931, hi)
        self.assertEqual(r["fit"]["free_tests"], 3 - r["fit"]["unknowns"])
        bad = vfcurve.vf_curve(d, pairs=[[800, 600]])
        self.assertEqual(bad["evidence_status"], "not_found")
        self.assertNotIn("points", bad)

    def refused(self, change, text):
        d = synthetic()
        change(d)
        with self.assertRaisesRegex(vfcurve.Refused, text):
            vfcurve.vf_curve(d, mhz=1380)

    def test_refusals(self):
        def var_type(d):
            d["voltage_map"]["variables"][1].update(type=7, name=None)

        def eq_type(d):
            d["voltage_map"]["equation_entries"][1].update(type=7, name=None)

        self.refused(var_type, "type 7")
        self.refused(eq_type, "type 7")
        self.refused(lambda d: d["clock_domains"]["header"].update(clocks_hal=0), "clocks HAL 0")
        self.refused(lambda d: d["clock_programming"].update(version=0x35), "0x35")
        self.refused(lambda d: d.update(fll_table={"status": "absent"}), "fll_table")
        self.refused(lambda d: d["voltage_device"]["entries"][0].update(offset_scale_uv=900000), "voltage step")

    def test_gpio_regulator_and_other_operations(self):
        d = synthetic()
        want = vfcurve.vf_curve(d, mhz=1380)["rail"]
        d["voltage_device"]["entries"] = [
            {"type": 1, "rail_index": 0, "operation": "DEFAULT", "base_uv": 1212500, "offset_scale_uv": -6250, "max_uv": 1300000},
            {"type": 2, "rail_index": 0, "operation": "LPWR_SLEEP", "base_uv": 300000, "offset_scale_uv": 300000, "max_uv": 1300000},
            {"type": 0, "rail_index": 0, "operation": "DEFAULT", "base_uv": 0, "offset_scale_uv": 0, "max_uv": 0}]
        self.assertEqual(vfcurve.vf_curve(d, mhz=1380)["rail"], want)
        d["voltage_device"]["entries"][0]["offset_scale_uv"] = -12500
        with self.assertRaisesRegex(vfcurve.Refused, "voltage step"):
            vfcurve.vf_curve(d, mhz=1380)

    def test_regulator_steps_need_not_start_at_a_multiple_of_the_step(self):
        d = synthetic()
        d["voltage_map"]["variables"][0]["out_range_f32"][0] = 450001.0
        d["voltage_device"]["entries"][0].update(type=1, base_uv=1212501, offset_scale_uv=-6250)
        for mhz in (600, 900):
            r = vfcurve.vf_curve(d, mhz=mhz, fuses={"7": 1900})
            back = vfcurve.vf_curve(d, mv=r["rail"]["rail_mv"], fuses={"7": 1900})
            self.assertNotIn("rounded_down_to_mv", back)
            self.assertGreaterEqual(back["points"][0]["GPCCLK"], mhz)
        self.assertEqual(vfcurve.vf_curve(d, mv=450.001, fuses={"7": 1900})["points"][0]["mv"], 450.001)

    def test_two_rails_use_their_own_equation_device_and_limits(self):
        d = synthetic()
        one = vfcurve.vf_curve(d, mhz=1380)
        self.assertNotIn("rails", one)
        eq = d["voltage_map"]["equation_entries"]
        eq += [quad((-980.0, 0.002, 0.0), 0, nxt=1), quad((901000.0, 0.0, 0.0), 0, out=2), quad((1000000.0, 0.0, 0.0), 0, out=2)]
        for program, second in zip(d["clock_programming"]["entries"], (5, 6)):
            program["vf"].append({"vfe_equation": second})
        d["voltage_device"]["entries"].append(dict(d["voltage_device"]["entries"][0], rail_index=1, max_uv=1250000))
        d["voltage_rail"]["entries"].append({"rel_limit_vfe": 7, "alt_rel_limit_vfe": None, "ov_limit_vfe": 3})
        first, second = (vfcurve.vf_curve(d, mhz=1380, rail=k) for k in (0, 1))
        self.assertEqual(first["rail"], one["rail"])
        self.assertEqual([b - a for a, b in zip(first["rail"]["rail_mv"], second["rail"]["rail_mv"])], [50, 50])   # 100 MHz / 2 MHz per mV
        self.assertEqual(second["limits_mv"]["reliability limit"], 1000)
        self.assertEqual(second["limits_mv"]["rail maximum (voltage device)"], 1250)
        self.assertEqual(vfcurve.vf_curve(d, clocks={"MCLK": 877}, rail=1)["rail"]["rail_mv"], 906.25)
        self.assertEqual(second["rails"]["count"], 2)
        for master, slave, reported in ((0, 1, {"least": 0.0, "most": 181.25, "applied": False}), (1, 0, None)):
            d["voltage_policy"] = {"entries": [{"master_domain": master, "slave_domain": slave, "slave_minus_master_mv": [0.0, 181.25]}]}
            self.assertEqual(vfcurve.vf_curve(d, mhz=1380).get("rail_1_minus_rail_0_mv"), reported)
        with self.assertRaisesRegex(vfcurve.Refused, "no rail 1"):
            vfcurve.vf_curve(synthetic(), mhz=1380, rail=1)

    def test_bad_requests(self):
        d = synthetic()
        for request in ({"mhz": 1, "mv": 1}, {"clocks": {"NOPE": 1}}, {"fuses": {"9": 1}}, {"temperature_c": 200},
                        {"mhz": -5}, {"slave_rule": "x"}, {"rail": 2}, {"rail": True}, {"pstate": 15}, {"pairs": [[801, 600]]}):
            with self.assertRaises(ValueError, msg=request):
                vfcurve.vf_curve(d, **request)


V100_32 = "df2063e981f4"
V100_16_PREFIX = "9fd6f2f2d851"
GP102 = "3b8fff6bd09a"
# nvdriver #534 (stock 580.178.04, two cards): curve points (mV, MHz) and the capture's four fixed-clock points
CARD = {0: {"curve": [(750, 1327), (768.75, 1372), (775, 1387), (781.25, 1402), (787.5, 1417), (793.75, 1432), (843.75, 1537)],
            "fixed": [(700, 877, "MCLK"), (643.75, 810, "0x40"), (687.5, 1080, "0x40"), (768.75, 1325, "0x40")],
            "fuse": [1971, 1977]},
        1: {"curve": [(750, 1305), (768.75, 1350), (775, 1372), (781.25, 1387), (787.5, 1402), (793.75, 1410), (850, 1530)],
            "fixed": [(700, 877, "MCLK"), (650, 810, "0x40"), (700, 1080, "0x40"), (775, 1325, "0x40")],
            "fuse": [1949, 1949]}}
# GTX 1080 Ti field report: the voltage the PMU evaluates for a clock (GPC2CLK, memory, video)
TI = [(562.5, 405, "0x40"), (568.75, 540, "0x40"), (575, 648, "0x40"), (637.5, 810, "0x40"), (662.5, 945, "0x40"),
      (693.75, 1080, "0x40"), (787.5, 1325, "0x40"), (450, 278, "GPC2CLK"), (593.75, 1215, "GPC2CLK"),
      (568.75, 405, "MCLK"), (568.75, 810, "MCLK")]


# Tesla P100 PCIe, two cards under the stock driver: (rail 0 mV, rail 1 mV, GPC2CLK, domain 0x4000, 0x2000, 0x8000 in MHz) of every
# operating point above 1900 MHz that its PMU was sent; from the public nvdriver branch gp100-pmu of dcr000 (gp100_ladder.rs,
# `stock_uv`: the highest voltage over four starts). The lowest pairs are the card's minimum voltage.
P100 = "b689edac7f83"
P100_STOCK = {
    "A": [
        (681.25, 681.25, 1923, 1898, 1847, 1721), (681.25, 687.5, 1949, 1949, 1898, 1771),
        (681.25, 687.5, 1974, 1949, 1898, 1771), (681.25, 687.5, 1999, 2050, 1999, 1847),
        (681.25, 687.5, 2050, 2050, 1999, 1847), (681.25, 681.25, 2075, 2050, 1999, 1847),
        (681.25, 687.5, 2100, 2126, 2075, 1923), (681.25, 681.25, 2126, 2126, 2075, 1923),
        (681.25, 687.5, 2151, 2126, 2075, 1923), (681.25, 687.5, 2176, 2176, 2126, 1974),
        (681.25, 687.5, 2202, 2176, 2126, 1974), (693.75, 693.75, 2227, 2227, 2176, 2025),
        (693.75, 693.75, 2252, 2227, 2176, 2025), (700, 700, 2278, 2278, 2227, 2050),
        (712.5, 712.5, 2328, 2328, 2278, 2100), (712.5, 712.5, 2354, 2328, 2278, 2100),
        (725, 725, 2379, 2379, 2328, 2151), (731.25, 731.25, 2430, 2404, 2354, 2176),
        (743.75, 743.75, 2455, 2455, 2404, 2227), (750, 750, 2505, 2505, 2455, 2252), (750, 750, 2531, 2505, 2455, 2252),
        (762.5, 762.5, 2556, 2505, 2455, 2278), (775, 775, 2581, 2556, 2505, 2328),
        (793.75, 793.75, 2657, 2607, 2556, 2379)],
    "B": [
        (712.5, 718.75, 1949, 1923, 1873, 1746), (712.5, 718.75, 1974, 1974, 1923, 1797),
        (712.5, 718.75, 1999, 1974, 1923, 1797), (712.5, 718.75, 2025, 2025, 1974, 1822),
        (712.5, 718.75, 2050, 2025, 1974, 1822), (712.5, 718.75, 2075, 2075, 2025, 1873),
        (712.5, 718.75, 2100, 2075, 2025, 1873), (712.5, 718.75, 2126, 2126, 2075, 1923),
        (712.5, 718.75, 2151, 2126, 2075, 1923), (725, 725, 2176, 2176, 2126, 1974),
        (731.25, 731.25, 2252, 2227, 2176, 2025), (743.75, 743.75, 2278, 2278, 2227, 2050),
        (743.75, 743.75, 2303, 2278, 2227, 2050), (750, 750, 2328, 2328, 2278, 2100), (750, 750, 2354, 2328, 2278, 2100),
        (762.5, 762.5, 2379, 2379, 2328, 2151), (781.25, 781.25, 2455, 2455, 2404, 2227),
        (781.25, 781.25, 2480, 2455, 2404, 2227), (793.75, 793.75, 2505, 2505, 2455, 2252),
        (793.75, 793.75, 2531, 2505, 2455, 2252), (800, 800, 2556, 2505, 2455, 2278),
        (812.5, 812.5, 2581, 2556, 2505, 2328), (831.25, 831.25, 2657, 2607, 2556, 2379)]}

# Two more Tesla P100 PCIe (VBIOS 86.00.4D.00.01, a later build of the same tables) under stock 580.178.04, read by apollo-mg
# (github.com/apollo-mg/Project-Apollo, data/receipts/nvdriver-p100/RESULT_P100_POINTS.md): (application clock in MHz or 0 = idle,
# GPU temperature, register 0x0202e8, register 0x02034c). 0x0202e8 gives rail 0 through the power counter's factor; 0x02034c is the
# PWM of rail 1, 160 steps. The points at the power limit are only in P100_LIMITED: their clock moved.
P100_LIVE = {
    "C": [
        (0, 29, 0x852, 66), (0, 30, 0x852, 66), (544, 37, 0x851, 65), (810, 39, 0x851, 65), (810, 39, 0x852, 66),
        (1063, 38, 0x852, 67), (1063, 38, 0x853, 68), (1063, 44, 0x853, 67), (1189, 43, 0x858, 74), (1189, 44, 0x858, 74)],
    "D": [
        (0, 32, 0x851, 64), (544, 40, 0x851, 64), (810, 42, 0x850, 64), (810, 42, 0x851, 65), (810, 42, 0x852, 66),
        (1063, 40, 0x852, 66), (1063, 41, 0x852, 66), (1063, 47, 0x852, 66), (1189, 46, 0x857, 73)]}
P100_LIMITED = [(0x85a, 76), (0x85a, 77), (0x85c, 79)]

# The same readings above 1000 MHz: steps of 12.65625 MHz (bits 15:4) in registers 0x132a58 (graphics), 0x136458, 0x136258, 0x136e58.
P100_CLOCKS = [(84, 83, 81, 75), (85, 84, 82, 76), (85, 85, 83, 77), (95, 94, 92, 85), (95, 95, 93, 86), (99, 97, 95, 89),
               (100, 99, 97, 89), (100, 99, 97, 90), (101, 99, 97, 90), (101, 100, 98, 91), (102, 100, 98, 91)]


def _ctx(fuse, temp, mv):
    return {"fuse": {7: fuse}, "temp": {0: temp, 1: temp}, "uv": int(mv * 1000)}


class StockPoints(unittest.TestCase):
    def decoded(self, prefix):
        try:
            path = mcp_server.image_path(prefix)
        except (ValueError, OSError, SystemExit) as exc:
            raise unittest.SkipTest("image %s not available: %s" % (prefix, str(exc)[:80]))
        with open(path, "rb") as f:
            return inventory.describe_bytes(f.read(), path)["decoded"]

    def test_the_14_curve_points_with_one_fuse_value_per_card(self):
        d = self.decoded(V100_32)
        for card, want in CARD.items():
            fuse = want["fuse"][0]
            for mv, mhz in want["curve"]:
                self.assertEqual(vfcurve.vf_curve(d, mv=mv, fuses={"7": fuse}, temperature_c=35)["points"][0]["GPCCLK"], mhz)
                self.assertEqual(mini_clock(15, mini_eq(d, 9, mv * 1000, fuse, 35)), mhz)
            r = vfcurve.vf_curve(d, mhz=1380, pairs=[list(p) for p in want["curve"]], temperature_c=35)
            self.assertEqual(r["fit"]["compatible"], [want["fuse"]])
            self.assertEqual((r["fit"]["pairs"], r["fit"]["free_tests"]), (7, 6))
        # the capture: 1380 is reached at 775 mV on card 0 and 781.25 mV on card 1
        for card, mv in ((0, 775), (1, 781.25)):
            r = vfcurve.vf_curve(d, mhz=1380, fuses={"7": CARD[card]["fuse"][0]}, temperature_c=35)
            self.assertEqual(r["rail"]["rail_mv"], mv)

    def test_memory_and_video_points_fit_the_same_fuse(self):
        d = self.decoded(V100_32)
        for want in CARD.values():
            pairs = [list(p) for p in want["curve"]] + [list(p) for p in want["fixed"]]
            fit = vfcurve.vf_curve(d, mv=800, pairs=pairs)["fit"]
            self.assertTrue(fit["reproduces_all"])
            self.assertEqual((fit["pairs"], fit["unknowns"], fit["free_tests"]), (11, 2, 9))
            self.assertTrue(want["fuse"][0] <= fit["compatible"][0][0] + 1 and fit["compatible"][-1][1] <= want["fuse"][1])

    def rail_0(self, d):
        """{register 0x0202e8: voltages in uV that give it} on the regulator's 6.25 mV steps."""
        import power_counter
        out = {}
        for uv in range(600000, 900001, 6250):
            c = next(c for c in power_counter.words(d, "GP100", uv / 1000, 40)["counters"] if c["instance"] == 0)
            w = next(int(r["value"], 16) for r in c["registers"] if r["address"] == "0x0202e8")
            out.setdefault(w, []).append(uv)
        return out

    def test_p100_rails_in_the_registers(self):
        """The factor of the power counter and the PWM of rail 1 name the same voltage, or rail 1 is one step higher."""
        rail = self.rail_0(self.decoded(P100))
        seen = {(f, pwm) for points in P100_LIVE.values() for _, _, f, pwm in points} | set(P100_LIMITED)
        for f, pwm in seen:
            self.assertTrue(any(300000 + pwm * 6250 - uv in (0, 6250) for uv in rail[f]), (hex(f), pwm))

    def test_p100_live_voltages(self):
        """One fuse value per card: idle = the minimum voltage of each rail, under load 0 to 3 steps above the table."""
        d = self.decoded(P100)
        rail, boards = self.rail_0(d), [vfcurve.Board(d, r) for r in (0, 1)]
        def fits(point, fuse, most):
            mhz, temp, f, pwm = point
            for t in (temp, temp + 0.5, temp + 1):        # nvidia-smi shows whole degrees
                ctx, asked = {"fuse": {7: fuse}, "temp": {0: t}, "uv": boards[0].v_lo}, []
                for b in boards:
                    need = b.voltage_for(b.gpc, 2 * mhz, ctx, "ratio_after_rounding")[0] if mhz else 0
                    asked.append(max(need, b.minimum(ctx)))
                top = most * 6250 if mhz else 0
                if 0 <= 300000 + pwm * 6250 - asked[1] <= top and any(0 <= uv - asked[0] <= top for uv in rail[f]): return True
            return False
        for card, points in P100_LIVE.items():
            good = [fuse for fuse in range(1717, 2200) if all(fits(p, fuse, 3) for p in points)]
            self.assertTrue(0 < len(good) < 12, (card, len(good)))
            self.assertFalse(any(all(fits(p, fuse, 2) for p in points) for fuse in good), card)

    def test_p100_fabric_registers(self):
        """The three fabric clocks are the image's ratios of one curve step: that of the graphics clock or the next one."""
        b = vfcurve.Board(self.decoded(P100))
        ratio = [b.domains[k]["ratio"] for k in ("XBAR2CLK", "0x2000", "SYS2CLK")]
        fabric = lambda step: tuple(round(b.quantise(int(step * b.step) * r // 100) / b.step) for r in ratio)
        self.assertEqual([p for p in P100_CLOCKS if p[1:] not in (fabric(p[0]), fabric(p[0] + 1))], [])

    def test_unknown_fuse_range_is_exact(self):
        d = self.decoded(V100_32)
        r = vfcurve.vf_curve(d, mhz=1290, temperature_c=35)["domains"]["GPCCLK"]["rail_mv"]
        every = [mini_voltage(d, 9, 1290, f, 35) for f in [1716.7799072265625, 2199.405029296875, *range(1717, 2200)]]
        self.assertEqual(r, [min(every), max(every)])

    def test_issue_689_needs_the_ratio_before_rounding(self):
        # stock, PCIe 16 GB: XBAR 1192.5, SYS 1162.5, NVD 1132.5 at GPC 1252.5 and 787.5 mV (fuse not read)
        d = self.decoded(V100_16_PREFIX)
        pairs = [[787.5, 1252], [787.5, 1192, "XBARCLK"], [787.5, 1162, "SYSCLK"], [787.5, 1132, "NVDCLK"]]
        raw = vfcurve.vf_curve(d, mv=787.5, pairs=pairs)
        self.assertTrue(raw["fit"]["reproduces_all"])
        self.assertEqual(vfcurve.vf_curve(d, pairs=pairs, slave_rule="ratio_after_rounding")["evidence_status"], "not_found")

    def test_gtx_1080_ti_points(self):
        # nvdriver ran this card and does not send the factory offset
        d = dict(self.decoded(GP102), factory_oc=None)
        r = vfcurve.vf_curve(d, mv=600, pairs=[list(p) for p in TI], pair_kind="lowest_voltage_for", temperature_c=25)
        self.assertTrue(r["fit"]["reproduces_all"])
        fuse = r["fit"]["compatible"][0][0]
        for mv, mhz, name in TI[:7] + TI[9:]:
            got = vfcurve.vf_curve(d, clocks={name: mhz}, fuses={"7": fuse}, temperature_c=25)["domains"][name]["rail_mv"]
            self.assertEqual(got, mv, (name, mhz))

    def test_points_with_a_factory_offset(self):
        """Public points of two cards under drivers that send the offset (nvdriver #545 and #530): GPC MHz, half of GPC2CLK."""
        for prefix, family, offset, temps, points, without in (
                ("1965538aaf44", "GP104", 254, (41,), ((1987, 1000),), False),
                ("061564677b2f", "GP102", 26, (40, 50, 60), ((1771, 962.5), (1873, 1050), (1885, 1062.5)), True)):
            d = self.decoded(prefix)
            fits = []
            for oc in (d["factory_oc"], None):
                b = vfcurve.Board(boardrules.apply_programs(dict(d, factory_oc=oc), family)[0])
                self.assertEqual((b.factory_mhz, b.slope), (offset if oc else 0, (500000, 117)))
                at = lambda fuse, t, mv: b.clock_at(b.gpc, _ctx(fuse, t, mv), "ratio_after_rounding") // 2
                fits.append(any(all(any(at(fuse, t, mv) == mhz for t in temps) for mhz, mv in points) for fuse in range(1660, 2090, 6)))
            self.assertEqual(fits, [True, without], prefix)

    def p100_points(self, card, fuse, temps):
        """Points of a card whose two voltages (above the minimum) and three fabric clocks all come out at one of `temps`."""
        d, rows = self.decoded(P100), P100_STOCK[card]
        lowest, good = min(r[0] for r in rows), []
        for v0, v1, gpc, *fabric in rows:
            for t in temps:
                r = [vfcurve.vf_curve(d, mhz=gpc, fuses={"7": fuse}, temperature_c=t, rail=k) for k in (0, 1)]
                mv = [x["domains"]["GPC2CLK"]["rail_mv"] for x in r]
                at = r[0]["at_that_point"]
                if (mv == [v0, v1] or v0 == lowest and mv[0] <= v0) and [at["XBAR2CLK"], at["0x2000"], at["SYS2CLK"]] == fabric:
                    good.append(gpc)
                    break
        return [r[2] for r in rows], good

    def test_p100_stock_points_with_one_fuse_value_per_card(self):
        points, good = self.p100_points("B", 1931, (40,))
        self.assertEqual((len(points), good), (23, points))
        # card A's points were recorded at several temperatures, which the source does not state
        points, good = self.p100_points("A", 2054, (22, 26, 42, 50, 62))
        self.assertEqual((len(points), [p for p in points if p not in good]), (24, [2379]))

    def test_p100_minimum_voltage_of_both_rails(self):
        """One fuse value and one temperature give every recorded point of card B, the minimum voltage of each rail included."""
        d = self.decoded(P100)
        ask = lambda fuse, t, mhz: [vfcurve.vf_curve(d, mhz=mhz, fuses={"7": fuse}, temperature_c=t, rail=k) for k in (0, 1)]
        for v0, v1, gpc, *fabric in P100_STOCK["B"]:
            r = ask(1931, 38, gpc)
            at = r[0]["at_that_point"]
            self.assertEqual(([x["rail"]["rail_mv"] for x in r], [at["XBAR2CLK"], at["0x2000"], at["SYS2CLK"]]), ([v0, v1], fabric))
        self.assertEqual(ask(1931, 38, 1949)[1]["rail"]["set_by"], ["minimum voltage"])
        self.assertEqual(ask(1931, 38, 2379)[1]["rail"]["set_by"], ["GPC2CLK"])
        # card A: both forms of its minimum (the second rail one step higher, or equal) are a matter of temperature
        for t, want in ((38, [681.25, 687.5]), (40, [681.25, 681.25])):
            self.assertEqual([x["rail"]["rail_mv"] for x in ask(2054, t, 1949)], want)
        for v0, v1, gpc, *_ in P100_STOCK["A"]:
            self.assertTrue(any([x["rail"]["rail_mv"] for x in ask(2054, t, gpc)] == [v0, v1] for t in (25, 36, 40, 50, 60)), gpc)

    def test_v100_minimum_voltage_is_what_stock_reported(self):
        """Stock reported vminLimit 625 mV on a card with this table (nvdriver HANDOFF.md): only a set fuse 14 gives it."""
        d = self.decoded(V100_16_PREFIX)
        low = lambda fuse, t: vfcurve.vf_curve(d, mv=700, fuses={"7": 1900, "14": fuse}, temperature_c=t)["minimum_mv"]
        self.assertEqual([low(50, t) for t in (26, 30, 35, 70, 90)], [631.25, 625, 618.75, 593.75, 593.75])
        self.assertEqual([low(0, t) for t in (26, 30, 70, 90)], [706.25, 700, 668.75, 668.75])
        r = vfcurve.vf_curve(d, mhz=300, fuses={"7": 1900}, temperature_c=30)
        self.assertEqual((r["minimum_mv"], r["rail"]["rail_mv"], r["rail"]["set_by"]), ([625, 700], [625, 700], ["minimum voltage"]))
        self.assertEqual(r["inputs"]["unknown"]["fuse 14"]["only_for"], "minimum voltage")

    def test_p100_voltages_need_the_10_mv_points(self):
        d = self.decoded(P100)
        for card, fuse, temp, n in (("A", 2054, 46, 13), ("B", 1931, 40, 14)):
            rows = [r for r in P100_STOCK[card] if r[0] == r[1] and r[2] > 2160]
            self.assertEqual(len(rows), n)
            for r in rows:
                self.assertEqual(vfcurve.vf_curve(d, mhz=r[2], fuses={"7": fuse}, temperature_c=temp)["rail"]["rail_mv"], r[0], (card, r[2]))
        with unittest.mock.patch.dict(vfcurve.POINT_STEP_UV, {1: 6250}):
            for card in P100_STOCK:
                pairs = [[r[0], r[2]] for r in P100_STOCK[card] if r[0] == r[1] and r[2] > 2160]
                fit = vfcurve.vf_curve(d, mhz=2379, pairs=pairs, pair_kind="lowest_voltage_for")["fit"]
                self.assertFalse(fit["reproduces_all"])

    def test_fuse_outside_the_clamp_is_said(self):
        d = self.decoded(V100_32)
        ends = vfcurve.vf_curve(d, mv=1000)["inputs"]["unknown"]["fuse 7"]["range_over_clamp"]
        far, end = (vfcurve.vf_curve(d, mv=1000, fuses={"7": v}, temperature_c=25) for v in (99999, ends[1]))
        self.assertEqual(far["inputs"]["outside_clamp"]["fuse 7"]["clamp"], ends)
        self.assertNotIn("outside_clamp", end["inputs"])
        self.assertEqual(far["points"], end["points"])

    def test_pcie_generation_is_not_a_clock(self):
        try:
            path = mcp_server.image_path("1a41083e1487")
        except (ValueError, OSError, SystemExit) as exc:
            raise unittest.SkipTest("image not available: %s" % str(exc)[:80])
        r = vfcurve.from_file(path, mv=900, rail=1)
        self.assertEqual(r["pcie_generation_max"], 3)
        self.assertNotIn("PCIEGENCLK", r["table_domains_max_mhz"])
        row = vfcurve.from_file(path, clocks={"PCIEGENCLK": 3}, rail=1)["domains"]["PCIEGENCLK"]
        self.assertEqual(row["request_generation"], 3)
        self.assertFalse([k for k in row if k.endswith("_mhz")])

    def test_reason_names_the_chip_or_the_short_file(self):
        whole = {"chain": [{"complete": True}]}
        text = vfcurve._why(whole, {"family": "GF100", "generation": "Fermi"}, "x")
        self.assertRegex(text, "no voltage rules for GF100 .*does not say that the image has no such tables")
        self.assertEqual(vfcurve._why(whole, {"family": "GP100", "generation": "Pascal"}, "x"), "GP100 image: x")
        self.assertIn("shorter than", vfcurve._why({"chain": [{"complete": False}]}, {"family": "GM107", "generation": "Maxwell1"}, "x"))
        self.assertEqual(vfcurve._why(whole, {"family": "GP104", "generation": "Pascal"}, "x"), "GP104 image: x")
        self.assertIn("identity_conflict", vfcurve._why(dict(whole, identity_conflict={"a": 1}), {"family": "GP104", "generation": "Pascal"}, "x"))

    def test_mcp_reply_is_small_and_other_chips_are_refused(self):
        self.decoded(V100_32)
        for args in ({"image": V100_32}, {"image": V100_32, "mhz": 1380}, {"image": V100_32, "clocks": {"XBARCLK": 1400}}):
            reply = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": "vbios_vf_curve", "arguments": args}})
            self.assertFalse(reply.get("isError"), str(reply)[:300])
            self.assertLess(len(json.dumps(reply)), 16384)


if __name__ == "__main__":
    unittest.main()
