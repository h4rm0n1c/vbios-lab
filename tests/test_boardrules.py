"""Board rules (vbioslab/boardrules.py): values stock sets over the VBIOS for listed boards. All input is synthetic.

Expected values are the constants of the 580.178.04 functions (f32 bit patterns of the object fields), or hand
arithmetic on them; none is taken from the code under test.
"""
import copy
import os
import struct
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "vbioslab"), HERE]
import bit  # noqa: E402
import boardrules  # noqa: E402
import clocks  # noqa: E402
import vfcurve  # noqa: E402
from test_vfcurve import quad, synthetic  # noqa: E402


def f(bits):
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def board(project="G210", sku="0000", chip_sku="400", build=0x1455000, version=0x86000000, oem=1):
    """Decoded BIT 'i' and 'B' sections made from synthetic token bytes."""
    i = bytearray(0x3c)
    struct.pack_into("<I", i, 7, build)
    i[0x30:0x33], i[0x34:0x38], i[0x38:0x3c] = chip_sku.encode(), project.encode(), sku.encode()
    b = struct.pack("<IB", version, oem) + bytes(17)
    return {"i": bit.tok_i(2, bytes(i)), "B": bit.tok_B(2, b)}


def gp107_equations(count=0x48, **board_args):
    """Equations 0..count-1, all quadratic with recognisable old values."""
    equs = [quad((100.0, 0.0, 0.0), lo=1.0, hi=2.0, out=2) for _ in range(count)]
    return {"bit": board(**board_args), "voltage_map": {"status": "decoded", "equation_entries": equs}}


def functions(decoded, chip):
    return sorted({r["function"] for r, _ in boardrules.hits(decoded, chip)})


class Matching(unittest.TestCase):
    def test_board_id(self):
        self.assertEqual(boardrules.board_id({"bit": board()}),
                         {"project": "G210", "sku": "0000", "chip_sku": "400", "build_number": 0x1455000,
                          "bios_version": 0x86000000, "oem_version": 1})
        self.assertIsNone(boardrules.board_id({})["project"])

    def test_both_build_bounds_are_exclusive(self):
        # _nv051030rm list 1: G210-0000, build below 0x1455edf
        self.assertIn("_nv051030rm", functions({"bit": board(build=0x1455ede)}, "GP107"))
        self.assertNotIn("_nv051030rm", functions({"bit": board(build=0x1455edf)}, "GP107"))
        # _nv051689rm: G410-0015, 0x144fab3 < build < 0x144fab5, and one of four BIOS versions
        args = {"project": "G410", "sku": "0015", "version": 0x86045400, "oem": 0x2f}
        for build, hit in ((0x144fab3, False), (0x144fab4, True), (0x144fab5, False)):
            self.assertEqual("_nv051689rm" in functions({"bit": board(build=build, **args)}, "GP104"), hit)
        args["oem"] = 0x30
        self.assertNotIn("_nv051689rm", functions({"bit": board(build=0x144fab4, **args)}, "GP104"))

    def test_chip_and_board_strings_bind(self):
        self.assertNotIn("_nv051030rm", functions({"bit": board()}, "GP106"))
        self.assertNotIn("_nv051030rm", functions({"bit": board(sku="0002")}, "GP107"))
        s = boardrules.driver_changes({"bit": board(project="ZZZZ")}, "GP107")
        self.assertEqual((s["rules"], s["status"]), ([], "no rule hits (%d checked)" % s["rules_checked"]))
        self.assertTrue(boardrules.driver_changes({}, "TU102")["status"].startswith("no rules for this chip"))

    def test_the_data_file(self):
        for rule in boardrules.RULES:
            self.assertIn(rule["state"], ("established", "meaning not established"))
            self.assertEqual("not_established" in rule, rule["state"] != "established")
            self.assertTrue(set(rule["chips"]) <= {"GM107", "GM108", "GM200", "GM204", "GM206", "GP100", "GP102",
                                                   "GP104", "GP106", "GP107", "GP108", "GV100"})
            for lst in rule["lists"]:
                self.assertTrue(lst["boards"] and lst["changes"])
                for c in lst["changes"]:
                    self.assertNotEqual("read" in c, "no_vbios_value" in c)
                    if "read" in c:
                        self.assertIn(c["read"][0], boardrules.READERS)


class Equations(unittest.TestCase):
    def test_gp107_list_1_and_list_2(self):
        d = gp107_equations()
        patched, used = boardrules.apply_vfe(d, "GP107")
        self.assertEqual(used, ["_nv051030rm"])
        equs = patched["voltage_map"]["equation_entries"]
        self.assertEqual(equs[0]["out_range_f32"], [f(0x497a3e80), f(0x4980efd0)])
        self.assertEqual(equs[0]["coefficients_f32"], [f(0x49864700), 0.0, 0.0])
        self.assertEqual(equs[0x2f]["coefficients_f32"], [f(0x4999769c), 0.0, f(0xacfab4bf)])
        self.assertEqual(equs[1], d["voltage_map"]["equation_entries"][1])
        self.assertEqual(d["voltage_map"]["equation_entries"][0]["out_range_f32"], [1.0, 2.0])     # input untouched
        d = gp107_equations(count=0x86, project="2904", sku="0001", chip_sku="725", build=0x1440000)
        equs = boardrules.apply_vfe(d, "GP107")[0]["voltage_map"]["equation_entries"]
        self.assertEqual(equs[2]["out_range_f32"], [f(0x4980efd0), f(0x498339c0)])
        self.assertEqual(equs[0x85]["coefficients_f32"][0], f(0x496212aa))
        self.assertEqual(equs[0], d["voltage_map"]["equation_entries"][0])

    def test_gp104_adds_equation_0x94(self):
        d = gp107_equations(count=0x93, project="2914", sku="0010", chip_sku="725", build=0x14be000)
        patched, used = boardrules.apply_vfe(d, "GP104")
        self.assertEqual(used, ["_nv051029rm"])
        equs = patched["voltage_map"]["equation_entries"]
        self.assertEqual((equs[0x7a]["next"], equs[0x92]["next"]), (0x94, 0x94))
        new = equs[0x94]
        self.assertEqual((new["variable"], new["next"], new["output_type"]), (0, None, 2))
        row, = [r for r in boardrules.driver_changes(d, "GP104")["rules"] if r["function"] == "_nv051029rm"]
        self.assertEqual([(c["vbios"], bool(c["vbios_reason"])) for c in row["changes"]], [(None, True)] * 3)
        self.assertTrue(boardrules.text(boardrules.driver_changes(d, "GP104")))
        self.assertEqual((new["coefficients_f32"], new["out_range_f32"]), ([377500.0, -181.25, 0.0], [12500.0, 68750.0]))
        # stock cannot add over an equation the image has
        d = gp107_equations(count=0x95, project="2914", sku="0010", chip_sku="725", build=0x14be000)
        self.assertEqual(boardrules.apply_vfe(d, "GP104"), (d, []))

    def test_gv100_equation_4_only_with_the_exact_old_values(self):
        args = {"project": "G500", "sku": "0200", "chip_sku": "893", "build": 0x157a000}
        d = gp107_equations(count=5, **args)
        d["voltage_map"]["equation_entries"][4] = quad((5.0, -25000.0, 0.0), lo=-75000.0, hi=0.0, out=2)
        e = boardrules.apply_vfe(d, "GV100")[0]["voltage_map"]["equation_entries"][4]
        self.assertEqual((e["out_range_f32"], e["coefficients_f32"]), ([0.0, 0.0], [5.0, 0.0, 0.0]))
        d["voltage_map"]["equation_entries"][4]["coefficients_f32"][1] = -20000.0
        self.assertEqual(boardrules.apply_vfe(d, "GV100")[1], [])
        row, = [r for r in boardrules.driver_changes(d, "GV100")["rules"] if r["function"] == "_nv051031rm"]
        self.assertFalse(row["applies"])

    def test_a_condition_that_can_not_be_read_is_not_met(self):
        d = {"bit": board("G413", "0000", "400", 0x13cc655)}
        rule = next(r for r in boardrules.driver_changes(d, "GP104")["rules"] if r["function"] == "_nv020000rm")
        self.assertIs(rule["applies"], False)
        self.assertIn("could not be read", rule["why_not"])

    def test_the_section_gives_both_values(self):
        s = boardrules.driver_changes(gp107_equations(), "GP107")
        rows = {r["function"]: r for r in s["rules"]}
        c = {x["field"]: x for x in rows["_nv051030rm"]["changes"]}["equation 0x00 c0"]
        self.assertEqual((c["vbios"], c["driver"]), (100.0, 1100000))
        c = rows["_nv051722rm"]["changes"][0]
        self.assertIsNone(c["vbios"])
        self.assertTrue(c["vbios_reason"])
        self.assertEqual(rows["_nv020001rm"]["state"], "meaning not established")
        self.assertTrue(boardrules.text(s))


class Controllers(unittest.TestCase):
    def decoded(self, **args):
        """A frequency controller table with one PI controller: gains 0xf0000 / 0, limits -75000 / 75000 uV."""
        entry = struct.pack("<BBHHiiiiihhhh", 1, 0, 0, 0, 0xf0000, 0, 0, -75000, 75000, 7, 0, 0, 0)
        t = struct.pack("<BBBBH", 0x10, 6, len(entry), 1, 100) + entry
        section = clocks.frequency_controllers(t + bytes(64), 0)
        return {"bit": board(**args), "frequency_controllers": section}

    def test_gv100_values_side_by_side(self):
        d = self.decoded(project="G503", sku="0201", build=0x1500000)
        row, = [r for r in boardrules.driver_changes(d, "GV100")["rules"] if r["function"] == "_nv020377rm"]
        got = {c["field"].split()[-1]: (c["vbios"]["0"], c["driver"]) for c in row["changes"]}
        self.assertEqual(got, {"gain_proportional": (0xf0000, 0x10d000), "voltage_delta_min_uv": (-75000, -31250),
                               "voltage_delta_max_uv": (75000, 31250)})

    def test_gp100_lists_have_their_own_bounds(self):
        fields = lambda d: {c["field"].split()[-1]: c["driver"] for r in boardrules.driver_changes(d, "GP100")["rules"]
                            if r["function"] == "_nv020376rm" for c in r["changes"]}
        # below 0x13fbc66 both lists, above it only the second (below 0x15a2a4a)
        both = fields(self.decoded(project="H403", sku="0201", build=0x13fbc65))
        self.assertEqual((both["gain_proportional"], both["frequency_cap_mhz"], both["voltage_delta_min_uv"]),
                         (0xf7000, 26, -18750))
        self.assertEqual(set(fields(self.decoded(project="H403", sku="0201", build=0x13fbc66))),
                         {"voltage_delta_min_uv", "voltage_delta_max_uv"})


class Curve(unittest.TestCase):
    def test_an_image_without_rules_answers_as_before(self):
        d = synthetic()
        d["bit"] = board(project="ZZZZ")
        self.assertEqual(vfcurve.driver_curve(d, family="GV100", mhz=1300), vfcurve.vf_curve(d, mhz=1300))

    def test_both_answers_where_a_rule_replaces_an_equation(self):
        d = synthetic()
        d["bit"] = board(project="G500", sku="0200", chip_sku="893", build=0x157a000)
        # equation 4 with the old values the rule asks for, chained to the reliability limit
        equs = d["voltage_map"]["equation_entries"]
        equs += [quad((0.0, 0.0, 0.0), out=2)] * (4 - len(equs))
        equs[4:] = [quad((0.0, -25000.0, 0.0), 2, -75000.0, 0.0, out=2)]
        equs[2] = dict(equs[2], next=4)
        plain = copy.deepcopy(d)
        got = vfcurve.driver_curve(d, family="GV100", temperature_c=40)
        self.assertIn("_nv051031rm", got["answer_uses"])
        raw = got["answer_with_raw_vbios_values"]
        # reliability limit at 40 C: 1100000 - 40 x 1000 = 1060000 uV; the VBIOS adds -75000, the driver 0
        self.assertEqual(got["limits_mv"]["reliability limit"], 1060)
        self.assertEqual(raw["limits_mv"]["reliability limit"], 985)
        self.assertEqual(d, plain)


if __name__ == "__main__":
    unittest.main()
