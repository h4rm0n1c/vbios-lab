"""Kepler and Maxwell voltage requests (vbioslab/mapvolt.py)."""
import copy, os, sys, unittest
sys.path[:0] = [os.path.join(os.path.dirname(__file__), "..", "vbioslab"), os.path.join(os.path.dirname(__file__), "..")]
import inventory
import mapvolt
import mcp_server
import vfcurve

GTX_750_TI = "5e55a984f66f"      # public image with the voltage tables of the measured card
GT_710 = "b43c10f43880"          # the same for a GT 710 (GK208)


def board():
    """Three clock steps on map entries 3..5 = 700, 806 and 1010 mV + speedo/10 uV per unit; P-state minimum entry 6."""
    flat = lambda uv, slope=0, lo=600000, hi=1300000, link=0xff: {"mode": 0, "link": link, "min": lo, "max": hi, "coefficients": [uv * 10, slope, 0]}
    rows = [flat(1250000), flat(1200000), flat(1300000), flat(700000), flat(806000, 100), flat(1010000), flat(750000)]
    step = lambda i, mhz, e: {"index": i, "mhz": mhz, "voltage_map_entry": e}
    ok = {"status": "decoded"}
    return {
        "bit": {"i": {"fields": {"board_project": None}}},
        "voltage_map": dict(ok, version=0x20, entries=rows, header={"entry_count": len(rows), "byte4": 1, "byte7": 0, "byte8": 1, "byte12": 2, "word10": 0}),
        "cstep": dict(ok, version=0x10, index=[{"level": 15, "domain_index": 0, "first_entry": 0, "last_entry": 2},
                                               {"level": 16, "domain_index": 16, "first_entry": 0, "last_entry": 0}],
                      entries=[step(0, 1000, 3), step(1, 1500, 4), step(2, 2000, 5)]),
        "pstate": dict(ok, version=0x40, entries=[{"pstate_id": 15, "base_raw": [[1, 1, 0], [2, 1, 6], [3, 1, 8]]}, {"pstate_id": 0xff, "base_raw": []}]),
        "voltage": dict(ok, version=0x50, fields={"mode": 2}, vid_levels=[[n, 1212500 - 12500 * n] for n in range(64)]),
    }


class Rules(unittest.TestCase):
    def core(self, d, **request):
        return mapvolt.curve(d, "GK104", "Kepler", temperature_c=40, **request)["domains"]["GPC2CLK"]

    def test_step_choice_and_rounding(self):
        d, fuse = board(), {"speedo": 1000}
        for mhz, step, mv in ((900, 1000, 750), (1000.5, 1000, 750), (1000.6, 1500, 825), (1500, 1500, 825), (2000, 2000, 1012.5)):
            row = self.core(d, mhz=mhz, fuses=fuse)
            self.assertEqual((row["mhz"], row["rail_mv"]), (step, mv), mhz)       # 806 + 10 mV -> 825 on the 12.5 mV grid
        self.assertEqual(self.core(d, mhz=1000, fuses=fuse)["set_by"], "P-state minimum")
        self.assertIn("extrapolation", self.core(d, mhz=2100, fuses=fuse))

    def test_voltage_to_clock(self):
        got = mapvolt.curve(board(), fuses={"speedo": 1000}, temperature_c=40, mv=825)
        self.assertEqual(got["points"][0]["GPC2CLK"], 1500)
        self.assertEqual(mapvolt.curve(board(), fuses={"speedo": 1000}, temperature_c=40, mv=700)["points"][0]["GPC2CLK"], 0)

    def test_a_request_above_the_regulator_does_not_fit(self):
        d = board()
        d["voltage_map"]["entries"][5]["coefficients"] = [12500000, 0, 0]            # 2000 MHz asks 1250 mV; the regulator ends at 1212.5
        for mv in (1212.5, 1300):
            self.assertEqual(mapvolt.curve(d, fuses={"speedo": 1000}, temperature_c=40, mv=mv)["points"][0]["GPC2CLK"], 1500, mv)

    def test_limit_state_follows_the_rail(self):
        d = board()                                                                  # P-state minimum 1200 mV, limit max0 1000 mV
        d["voltage_map"]["entries"][6]["coefficients"][0] = 12000000
        d["voltage_map"]["entries"][0]["coefficients"][0] = 10000000
        row = self.core(d, mhz=1500, fuses={"speedo": 1000})
        self.assertEqual((row["rail_mv"], row["set_by"], row["above_limit"]), (1200, "P-state minimum", ["max0"]))

    def test_mv_reply_has_the_marks_of_its_step(self):
        d = board()
        d["voltage_map"]["entries"][0]["coefficients"][0] = 8000000                   # max0 800 mV; 1500 MHz asks 816 mV
        d["boost"] = {"status": "decoded", "rows": [{"level": 15, "domain_index": 0, "max_mhz": 1400}]}
        p, = mapvolt.curve(d, mv=825, fuses={"speedo": 1000}, temperature_c=40)["points"]
        self.assertEqual((p["GPC2CLK"], p["above_limit"], p["above_boost_table_max"]), (1500, ["max0"], True))

    def test_a_limit_that_only_some_values_exceed_is_said(self):
        d = board()
        d["voltage_map"]["entries"][0]["coefficients"][0] = 8000000
        row = mapvolt.curve(d, mhz=1500)["domains"]["GPC2CLK"]                       # no fuse: asks 806.01..846.95 mV
        self.assertEqual(row["above_limit"], ["max0"])                               # 800 mV: always above
        for limit, key in ((8300000, "above_limit_for_some_values"), (8470000, None)):
            d["voltage_map"]["entries"][0]["coefficients"][0] = limit
            row = mapvolt.curve(d, mhz=1500)["domains"]["GPC2CLK"]
            self.assertEqual([k for k in row if k.startswith("above")], [key] if key else [], limit)

    def test_mv_marks_count_the_values_that_give_no_step(self):
        d = board()                                                                  # 825 mV: 1500 MHz fits for speedo <= 1900 only
        d["voltage_map"]["entries"][0]["coefficients"][0] = 8000000
        d["voltage_map"]["entries"][3]["coefficients"][0] = 9000000                  # 1000 MHz asks 900 mV: does not fit
        p, = mapvolt.curve(d, mv=825, temperature_c=40)["points"]
        self.assertEqual((p["GPC2CLK"], p["above_limit_for_some_values"], p["lower_steps_that_need_more_mhz_for_some_values"]),
                         ([0, 1500], ["max0"], [[1000, 1000]]))
        self.assertNotIn("above_limit", p)

    def test_a_combined_entry_gives_what_its_parts_give(self):
        d = board()                                                                  # entry 4 = the higher of entry 3 (700) and a new one
        rows = d["voltage_map"]["entries"]
        rows.append(dict(rows[4]))                                                   # 806.01..846.95 mV
        rows[4].update(mode=3, coefficients=[3 | 7 << 8], min=600000, max=1500000)
        d["voltage_map"]["header"]["entry_count"] = len(rows)
        row = mapvolt.curve(d, mhz=1500)["domains"]["GPC2CLK"]
        self.assertEqual((row["rail_mv"], [k for k in row if k.startswith("above")]), ([812.5, 850], []))

    def test_no_fuse_value_is_left_out(self):
        d = board()
        d["voltage_map"]["entries"][0]["coefficients"] = [8060100, 0, 0]             # 806.01 mV: only speedo 1 does not ask more
        row = self.core(d, mhz=1500)
        self.assertEqual((row.get("above_limit"), row["above_limit_for_some_values"]), (None, ["max0"]))
        d["voltage_map"]["entries"][0]["coefficients"] = [8469490, 0, 0]             # 846.949 mV: only speedo 4095 asks more
        self.assertEqual(self.core(d, mhz=1500)["above_limit_for_some_values"], ["max0"])

    def test_columns_equal_the_single_evaluation(self):
        import random, tables
        rnd = random.Random(1)
        for case in range(60):
            n, rows = 12, []
            for i in range(n):
                mode = rnd.choice((0, 1, 1, 2, 3)) if i < 9 else rnd.choice((0, 1, 2))
                lo, hi = rnd.randrange(500000, 900000), rnd.randrange(800000, 1300000)
                c = {3: [rnd.randrange(9, 14) | rnd.randrange(9, 12) << 8]}.get(mode) or \
                    [rnd.randrange(-1 << 24, 1 << 25) >> rnd.randrange(3), *(rnd.randrange(-6000, 6000) for _ in range(5 if mode == 1 else 2))]
                if mode == 1 and case % 2:
                    c[3] = c[4] = 0
                rows.append({"mode": mode, "link": rnd.choice((0xff, 0xff, i + 1 if 0 < i % 4 < 3 else 0xff)), "min": lo, "max": hi, "coefficients": c})
            d = board()
            d["voltage_map"].update(entries=rows, header=dict(d["voltage_map"]["header"], entry_count=n))
            b, only, speeds = mapvolt.Board(d), set(range(n)), [1, 2, 977, 4095]
            for version, t in ((1, 30), (1, 104.6), (2, 30)):
                blocks = list(b.blocks(speeds, version, t, only))
                self.assertEqual(len(blocks), 1 + any(r["mode"] == 2 for r in rows))
                for on, block in zip((False, True), blocks):
                    for k, s in enumerate(speeds):
                        ref = tables.vmap20_evaluate(b.map, s, version, ("reading", int(round(t * 256))), mode2_enabled=on)["chains"]
                        self.assertEqual([block[i][k] for i in range(n)], ref, (case, version, t, on, s))

    def test_a_fuse_without_effect_is_said(self):
        d = board()
        r = mapvolt.curve(d, mhz=1500, fuses={"speedo_version": 2})
        self.assertEqual((r["domains"]["GPC2CLK"]["rail_mv"], "speedo" in r["inputs"]["unknown"]), (950, False))   # middle of 600..1300
        self.assertIn("middle", r["speedo_has_no_effect"])
        with self.assertRaisesRegex(ValueError, "no effect"):
            mapvolt.curve(d, pairs=[[950, 1500]], temperature_c=40, fuses={"speedo_version": 2})

    def test_a_failed_fit_says_why(self):
        for pair, text in (([826, 1500], "no level of 826 mV; next to it: 825 and 837.5 mV"), ([600, 1500], "they give 812.5 to 850 mV"),
                           ([825, 2100], "above the top clock step, 2000 MHz")):
            row, = mapvolt.curve(board(), pairs=[pair], temperature_c=40)["fit"]["per_pair"]
            self.assertIn(text, row["why_none"])

    def test_two_pairs_of_one_p_state_minimum_are_one_measurement(self):
        d = board()
        d["voltage_map"]["entries"][6]["coefficients"] = [9000000, 100, 0]            # minimum 900 mV + speedo/100: sets both clocks
        r = mapvolt.curve(d, pairs=[[912.5, 1000], [912.5, 1500]], temperature_c=40)["fit"]
        self.assertEqual((r["compatible"], r["free_tests"]), ([[1, 1250]], 0))

    def test_fit_refuses_pairs_that_the_board_cannot_have(self):
        d = board()
        for pair in ([1212.5, 9999], [1012.5, 2001]):                                # above the last clock step
            r = mapvolt.curve(d, pairs=[pair], temperature_c=40)
            self.assertEqual((r["evidence_status"], r["fit"]["compatible"], r["fit"]["per_pair"][0]["clock_step_mhz"]), ("not_found", [], None), pair)
        d["voltage_map"]["entries"][5]["coefficients"] = [12500000, 0, 0]            # asks 1250 mV; the regulator ends at 1212.5
        self.assertEqual(mapvolt.curve(d, pairs=[[1212.5, 2000]], temperature_c=40)["evidence_status"], "not_found")
        with self.assertRaisesRegex(ValueError, "not both"):
            mapvolt.curve(d, pairs=[[825, 1500]], temperature_c=40, fuses={"speedo": 1000})

    def test_fit_counts_free_tests_and_names_the_step(self):
        # 806 mV + speedo/100 mV on 12.5 mV levels: 825 mV for 650 < speedo <= 1900
        r = mapvolt.curve(board(), pairs=[[825, 1400]], temperature_c=40)["fit"]
        self.assertEqual((r["compatible"], r["per_pair"][0]["clock_step_mhz"], r["free_tests"]), ([[651, 1900]], 1500, 0))

    def test_boost_table_maximum(self):
        d = board()
        self.assertIsNone(mapvolt.curve(d)["boost_table_max_mhz"])
        d["boost"] = {"status": "decoded", "rows": [{"level": 15, "domain_index": 0, "max_mhz": 1600}, {"level": 7, "domain_index": 0, "max_mhz": 900},
                                                    {"level": 15, "domain_index": 1, "max_mhz": 700}]}
        r = mapvolt.curve(d)
        self.assertEqual((r["boost_table_max_mhz"], [p.get("above_boost_table_max", False) for p in r["points"]]), (1600, [False, False, True]))

    def test_unread_fuse_gives_the_range_of_the_entries(self):
        row = mapvolt.curve(board(), mhz=1500)["domains"]["GPC2CLK"]
        self.assertEqual(row["rail_mv"], [812.5, 850])                           # 806.01..846.95 mV, not the clamps 600..1300
        self.assertNotIn("above_regulator", row)

    def test_speedo_in_the_vbios_is_used(self):
        d = board()
        d["voltage_map"]["header"]["word10"] = 1000
        r = mapvolt.curve(d, mhz=1500, temperature_c=40)
        self.assertEqual((r["speedo_from_vbios"], r["domains"]["GPC2CLK"]["rail_mv"]), (1000, 825))

    def test_mode_2_entry_gives_both_states(self):
        d = board()
        d["voltage_map"]["entries"][4]["mode"] = 2
        d["voltage_map"]["entries"][4].update(min=800000, max=950000)                # off: the lower clamp, on: 816 mV
        self.assertEqual(self.core(d, mhz=1500, fuses={"speedo": 1000})["rail_mv"], [800, 825])
        self.assertEqual(self.core(d, mhz=2000, fuses={"speedo": 1000})["rail_mv"], 1012.5)

    def test_regulator_levels(self):
        pwm = {"mode": 3, "base_uv": 600000, "offset_scale_uv": 600000, "pwm_frequency_hz": 1125000, "min_uv": 600000, "max_uv": 1200000}
        levels = mapvolt.regulator_levels({"fields": pwm})
        self.assertEqual((len(levels), levels[58], levels[-1]), (97, 962500, 1200000))
        self.assertEqual(mapvolt.regulator_levels({"fields": {"mode": 1, "base_uv": 306250, "step_uv": 6250, "vid_range": [65, 135]}})[::70], [712500, 1150000])
        self.assertEqual(mapvolt.regulator_levels({"fields": {"mode": 0}, "entries": [{"uv": 900000, "unknown": [[31, 1, 1]]}, {"uv": 800000, "unknown": [[31, 1, 1]]},
                                                                                    {"uv": 700000, "unknown": [[31, 1, 0]]}]}), [800000, 900000])

    def test_board_corrections(self):
        row = lambda c0, c2: {"mode": 1, "link": 255, "min": 1, "max": 2, "coefficients": [c0, 0, c2, 0, 0, 0]}
        rows, head = [row(1, 1), row(22208000, -97), row(24619571, -156)], {"byte7": 1, "byte8": 0, "byte12": 2}
        new, notes = mapvolt.board_patches(rows, head, "GM107", "2010-0051")
        self.assertEqual(([r["coefficients"][0] for r in new], notes), ([1, 0x14f7500, 0x1722e33], [1, 2]))
        self.assertEqual(rows[1]["coefficients"][0], 22208000)                   # the decoded table is not changed
        for family, project in (("GM107", "2010-0052"), ("GM204", "2010-0050"), ("GM107", None)):
            self.assertEqual(mapvolt.board_patches(rows, head, family, project)[1], [])
        new, notes = mapvolt.board_patches(rows, head, "GM200", "G600-0000")
        self.assertEqual(([(r["min"], r["max"]) for r in new[1:]], notes), ([(1126675, 1174470), (1190349, 1239838)], [1, 2]))

    def test_refusals_and_bad_requests(self):
        for change, text in ((lambda d: d["cstep"].update(status="absent"), "cstep"), (lambda d: d["cstep"].update(index=[]), "no P-state"),
                             (lambda d: d["pstate"]["entries"][0].update(base_raw=[[2, 1, 50], [3, 1, 0]]), "as a number"),
                             (lambda d: d["cstep"]["entries"][0].update(voltage_map_entry=9), "entry 9"),
                             (lambda d: d["voltage"]["fields"].update(mode=5), "mode 5"),
                             (lambda d: d["voltage"].update(fields={"mode": 3, "pwm_frequency_hz": 0xffffff * 8, "offset_scale_uv": 1}), "above the clock")):
            d = copy.deepcopy(board())
            change(d)
            with self.assertRaisesRegex(vfcurve.Refused, text):
                vfcurve.vf_curve(d, mhz=1500)
        for request in ({"mhz": 1, "mv": 1}, {"clocks": {"MCLK": 1}}, {"fuses": {"7": 1}}, {"fuses": {"speedo": 1.5}}, {"fuses": {"speedo": 0}},
                        {"fuses": {"speedo": 4096}}, {"temperature_c": 200},
                        {"mhz": -5}, {"pstate": 7}, {"pstate": "15"}, {"temperature_c": "30"}, {"pairs": []}, {"rail": 1}, {"pairs": [[825, 1500]]}):
            with self.assertRaises(ValueError, msg=request):
                vfcurve.vf_curve(board(), **request)


class Gtx750Ti(unittest.TestCase):
    """Voltages that stock set on one card: PWM duty n is 600 + 6.25 n mV; its speed fuse reads 1609."""
    STOCK = ((7, 810, 58), (15, 2039, 72), (15, 2248, 88), (15, 2300, 96))

    def setUp(self):
        try:
            path = mcp_server.image_path(GTX_750_TI)
        except (ValueError, OSError, SystemExit) as exc:
            raise unittest.SkipTest("image not available: %s" % str(exc)[:80])
        with open(path, "rb") as f:
            self.decoded = inventory.describe_bytes(f.read(), path)["decoded"]

    def test_stock_duties(self):
        for t in range(28, 33):
            for pstate, mhz, duty in self.STOCK:
                r = vfcurve.vf_curve(self.decoded, mhz=mhz, pstate=pstate, fuses={"speedo": 1609}, temperature_c=t)
                self.assertEqual(r["rail"]["rail_mv"], 600 + 6.25 * duty, (t, mhz))

    def test_the_fit_finds_the_fuse_that_the_card_reads(self):
        pairs = [[600 + 6.25 * duty, mhz] for pstate, mhz, duty in self.STOCK if pstate == 15]
        (lo, hi), = vfcurve.vf_curve(self.decoded, pairs=pairs, temperature_c=30)["fit"]["compatible"]
        self.assertTrue(lo <= 1609 <= hi and hi - lo < 10, (lo, hi))

    def test_clock_at_the_regulators_top(self):
        """Clocks that an independent reading of the raw tables gave (hands-on test, 30 Dec 2026)."""
        for ref, mv, speedo, t, mhz in (("38420b10c195", 1200, 1609, 30, 2640), ("00db9d7c6f5e", 1212.5, 1800, 40, 2509),
                                        ("032a24277433", 1275, 1800, 40, 2760), ("5e55a984f66f", 1200, 1609, 30, 2300)):
            try:
                path = mcp_server.image_path(ref)
            except (ValueError, OSError, SystemExit) as exc:
                raise unittest.SkipTest("image not available: %s" % str(exc)[:80])
            r = vfcurve.from_file(path, mv=mv, fuses={"speedo": speedo}, temperature_c=t)
            self.assertEqual(r["points"][0]["GPC2CLK"], mhz, ref)

    def test_the_range_without_the_fuse_holds_the_stock_value(self):
        for pstate, mhz, duty in self.STOCK:
            lo, hi = vfcurve.vf_curve(self.decoded, mhz=mhz, pstate=pstate)["rail"]["rail_mv"]
            self.assertTrue(lo <= 600 + 6.25 * duty <= hi)


class GT710(unittest.TestCase):
    """The voltage select pins of a GT 710 under stock 470.256.02: level 8 at idle (270 MHz, 32 C), level 24 under load (1908 MHz, 38 C)."""

    def setUp(self):
        try:
            path = mcp_server.image_path(GT_710)
        except (ValueError, OSError, SystemExit) as exc:
            raise unittest.SkipTest("image not available: %s" % str(exc)[:80])
        with open(path, "rb") as f:
            self.decoded = inventory.describe_bytes(f.read(), path)["decoded"]

    def test_idle_needs_no_fuse(self):
        for t in (31, 32, 34):
            r = vfcurve.vf_curve(self.decoded, mhz=270, pstate=7, temperature_c=t)
            self.assertEqual(r["rail"]["rail_mv"], 800 + 12.5 * 8, t)

    def test_load(self):
        # The speed fuse is not in the capture. A trace of stock on the same card has it, and it is in this range.
        r = vfcurve.vf_curve(self.decoded, mhz=1908, pstate=15, temperature_c=38, fuses={"speedo": 1489})
        self.assertEqual(r["rail"]["rail_mv"], 800 + 12.5 * 24)
        fit = vfcurve.vf_curve(self.decoded, pairs=[[800 + 12.5 * 24, 1908]], temperature_c=38)["fit"]["compatible"]
        self.assertTrue(any(lo <= 1489 <= hi for lo, hi in fit), fit)


if __name__ == "__main__":
    unittest.main()
