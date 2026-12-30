"""`clock_ranges` (vbioslab/clockrange.py). Expected clocks are replies of stock 580.178.04, run offline with these table values: GM107
controls 0x2080a06b and 0x2080a026, GP104 and GP102 control 0x2080a0a8."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vbioslab"))
import clockrange

OK = {"status": "decoded"}
P50 = ["GPC2CLK", "XBAR2CLK", "MCLK", "SYS2CLK", "PCIEGENCLK"]

def maxwell(boost=(270, 2692), steps=(810, 270, 2117, 2274, 2640, 2666, 2693), named=((2274, 16), (2117, 17), (2117, 15)), percent=90, mem=2505):
    part = lambda lo, hi, pc: [{"domain": 2, "min_mhz": 1, "max_mhz": 9, "percent": 1}, {"domain": 4, "min_mhz": lo, "max_mhz": hi, "percent": pc}]
    sel = {15: ("boost", 17, 512), 16: ("turbo_boost", 18, 1024), 17: ("rated_tdp", 16, 2048)}
    return {
        "pstate": dict(OK, version=0x40, entries=[{"pstate_id": 7, "memory_clock_mhz": 405}, {"pstate_id": 255, "memory_clock_mhz": 0},
                                                  {"pstate_id": 15, "memory_clock_mhz": mem}]),
        "boost": dict(OK, version=0x11, rows=[
            {"level": 7, "domain_index": 0, "min_mhz": 270, "max_mhz": 810, "sub_entries": part(810, 810, 90)},
            {"level": 15, "domain_index": 0, "min_mhz": boost[0], "max_mhz": boost[1], "sub_entries": part(1080, 2700, percent)},
            {"level": 16, "domain_index": 16, "min_mhz": 0, "max_mhz": 0, "sub_entries": []}]),
        "cstep": dict(OK, version=0x10, entries=[{"index": i, "mhz": m} for i, m in enumerate(steps)],
                      index=[{"level": 7, "domain_index": 0, "first_entry": 0, "last_entry": 0},
                             {"level": 15, "domain_index": 0, "first_entry": 1, "last_entry": len(steps) - 1}]),
        "virtual_pstate": dict(OK, version=0x10, entries=[{"pstate_id": 15, "clock_raw": m} for m, _ in named] + [None],
                               stock={"selectors": [{"envytools_name": sel[b][0], "slot": sel[b][1], "value": n, "vpstate_key": sel[b][2]}
                                                    for n, (_, b) in enumerate(named)]
                                                   + [{"envytools_name": "vrhot", "slot": 5, "value": 255, "vpstate_key": 32}]})}

def pascal(p0, delta_khz=0, board=("G411-0010", "200", 0x1495fdb), hal=2, mclk_khz=0):
    clock = lambda lo, hi: {"min_mhz": lo, "nominal_mhz": lo, "max_mhz": hi}
    return {
        "pstate": dict(OK, version=0x50, stock={"clock_domains": P50}, entries=[
            {"level": 7, "clocks": [clock(278, 1215), clock(1088, 1215), clock(405, 405), clock(1088, 1215), clock(1, 1)]},
            {"level": 255, "unused": True, "clocks": []},
            {"level": 15, "clocks": [clock(278, p0[0]), clock(1417, 3695), clock(4004, 4004), clock(1316, p0[1]), clock(3, 3)]}]),
        "clock_domains": dict(OK, version=0x10, header={"clocks_hal": hal}, entries=[
            {"programming_first": 12, "programming_last": 12}, {"programming_first": 25, "programming_last": 25},
            {"programming_first": 7, "programming_last": 11}, {"programming_first": 26, "programming_last": 26}, {}]),
        "clock_programming": dict(OK, version=0x10, entries=[
            {"index": 12, "type": "MASTER_RATIO", "max_mhz": 3822, "slaves": [{"domain_index": 1, "ratio": 97}, {"domain_index": 3, "ratio": 90},
                                                                              {"domain_index": None, "ratio": 0}]},
            {"index": 26, "type": "SLAVE", "max_mhz": 3417}]),
        "factory_oc": dict(OK, semantic={"gpc_delta_khz": delta_khz or None, "mclk_delta_khz": mclk_khz or None}),
        "bit": {"i": {"fields": dict(zip(("board_project", "chip_sku", "build_number"), board))}}}

class ClockRanges(unittest.TestCase):
    def test_gm107_is_that_of_stock(self):
        r = clockrange.ranges(maxwell())
        self.assertEqual(r["pstates"], {"P0": {"GPC2CLK": [270, 2666], "SYS2CLK": [1080, 2399.4], "MCLK": [2505, 2505]},
                                        "P8": {"GPC2CLK": [270, 810], "SYS2CLK": [810, 810], "MCLK": [405, 405]}})
        self.assertEqual({k: (v["key"], v["pstate"], v["clocks"]) for k, v in r["named"].items()}, {
            "boost": (0x200, "P0", {"GPC2CLK": 2117, "SYS2CLK": 1905.3, "MCLK": 2505}),
            "turbo_boost": (0x400, "P0", {"GPC2CLK": 2274, "SYS2CLK": 2046.6, "MCLK": 2505}),
            "rated_tdp": (0x800, "P0", {"GPC2CLK": 2117, "SYS2CLK": 1905.3, "MCLK": 2505})})

    def test_the_gm107_maximum_is_a_clock_step(self):
        # GTX 750 Ti: the BOOST row says 2613, the last step at or below it is 2587, and stock reports 2587.
        r = clockrange.ranges(maxwell(boost=(270, 2613), steps=(810, 270, 2117, 2274, 2561, 2587, 2614), mem=2700))
        self.assertEqual(r["pstates"]["P0"], {"GPC2CLK": [270, 2587], "SYS2CLK": [1080, 2328.3], "MCLK": [2700, 2700]})

    def test_the_row_of_rated_tdp_goes_up_to_a_step(self):
        # Stock's replies: GTX 960M 2194 -> 2195, Quadro M2000M 2196 -> 2221, Quadro M1200 1982 -> 1986.
        for raw, steps, mhz, sys2 in ((2194, (810, 270, 2169, 2195, 2221), 2195, 1975.5), (2196, (810, 270, 2195, 2221, 2248), 2221, 1998.9),
                                      (1982, (810, 270, 1960, 1986, 2300), 1986, 1787.4)):
            with self.subTest(raw=raw):
                d = maxwell(boost=(270, 2300), steps=steps, named=((2296, 16), (raw, 15)))
                d["virtual_pstate"]["stock"]["selectors"].append({"envytools_name": "rated_tdp", "slot": 16, "value": 1, "vpstate_key": 2048})
                n = clockrange.ranges(d)["named"]
                for name in ("boost", "rated_tdp"):                       # both name the row
                    self.assertEqual(n[name]["clocks"], {"GPC2CLK": mhz, "SYS2CLK": sys2, "MCLK": 2505})
                self.assertEqual(n["turbo_boost"]["clocks"], {"GPC2CLK": 2296, "SYS2CLK": 2066.4, "MCLK": 2505})   # no step, and stays

    def test_the_memory_strap_gives_the_memory_clock(self):
        # GTX 950M with DDR3: the P-state table says 1001, the table of the straps 900, and stock reports 900.
        def of(straps, used=True):
            d = maxwell(mem=1001)
            d["pstate_memory_clock"] = dict(OK, entries=[{"selector": 15, "used_by_stock": used, "mhz_by_strap": straps}])
            return clockrange.ranges(d)
        self.assertEqual(of([900] * 16)["pstates"]["P0"]["MCLK"], [900, 900])
        self.assertEqual(of([0] * 16)["pstates"]["P0"]["MCLK"], [1001, 1001])
        self.assertEqual(of([900] * 16, False)["pstates"]["P0"]["MCLK"], [1001, 1001])
        r = of([900, 0, 900])
        self.assertEqual((r["pstates"]["P0"]["MCLK"], r["mclk_by_memory_strap"]), ([900, 1001], {"P0": [900, 1001, 900]}))
        self.assertNotIn("mclk_by_memory_strap", of([900] * 16))

    def test_the_offsets_are_those_of_stock(self):
        # Replies of stock (control 0x2080a06b, delta ranges): GTX 750, GTX 960M, Quadro K2200, GTX 950M and GTX 750 Ti images.
        def of(own=None, board=(None, None, 0), notebook=False, mem=2505, memory=None):
            d = maxwell(mem=mem)
            d["bit"] = {"i": {"fields": dict(zip(("board_project", "chip_sku", "build_number"), board), notebook=notebook)}}
            for x in d["cstep"]["index"]:
                x.update({"offset_mhz": own[x["level"]]} if own else {})
            for e in d["pstate"]["entries"]:
                e.update({"memory_offset_mhz": memory} if memory else {})
            return clockrange.ranges(d)["offsets"]
        zero = {7: [0, 0], 15: [0, 0]}
        low = {"GPC2CLK": [-270, 270], "MCLK": [-303.75, 405]}
        self.assertEqual(of(), {"P0": {"GPC2CLK": [-270, 270], "MCLK": [-2100, 2505]}, "P8": low})
        for board, wide in ((("2010-0051", "300", 0x10bb07e), True), (("2010-0051", "300", 0x111ab34), False), (("2010-0052", "300", 0x10bb07e), False)):
            self.assertEqual(of(board=board), {"P0": {"GPC2CLK": [-2000, 2000] if wide else [-270, 270], "MCLK": [-2100, 2505]}, "P8": low})
        self.assertEqual(of({7: [0, 0], 15: [-2000, 2000]}, mem=2700),
                         {"P0": {"GPC2CLK": [-2000, 2000], "MCLK": [-2295, 2700]}, "P8": {"GPC2CLK": [0, 0], "MCLK": [-303.75, 405]}})
        self.assertEqual(of(zero, memory=[0, 0]), {p: {"GPC2CLK": [0, 0], "MCLK": [0, 0]} for p in ("P0", "P8")})
        self.assertEqual(of(zero, notebook=True)["P0"]["GPC2CLK"], [-270, 270]); self.assertEqual(of(zero, notebook=True)["P8"]["GPC2CLK"], [0, 0])

    def test_gp10x_p0_is_that_of_stock(self):
        gp104, ti = ("G411-0010", "200", 0x1495fdb), ("G611-0050", "350", 0x1495fdb)
        for board, p0, mhz, expected in (
                (gp104, (3822, 3417), 0, (3822, 3417)), (gp104, (3822, 3417), 26, (3847, 3442)), (gp104, (3823, 3417), 127, (3948, 3543)),
                (gp104, (3822, 3417), 152, (3974, 3569)), (gp104, (3822, 3417), 203, (4024, 3619)), (gp104, (3315, 2986), 152, (3467, 3138)),
                (gp104, (3467, 3138), 355, (3822, 3442)), (gp104, (3037, 2733), 51, (3088, 2759)),
                (gp104, (3822, 3417), -0.5, (3822, 3417)), (gp104, (3822, 3417), 152.999, (3974, 3569)),
                (ti, (3822, 3417), 0, (3822, 3240)), (ti, (3822, 3417), 26, (3847, 3265)), (ti, (3823, 3417), 127, (3948, 3341)),
                (ti, (3822, 3417), 152, (3974, 3366)), (ti, (3822, 3417), 203, (4024, 3417)), (ti, (3315, 2986), 152, (3467, 3113)),
                (ti, (3037, 2733), 51, (3088, 2784)),
                (("G611-0050", "350", 0x15d87df), (3822, 3417), 152, (3974, 3569))):               # a newer VBIOS build: not in stock's list
            with self.subTest(board=board, p0=p0, mhz=mhz):
                got = clockrange.ranges(pascal(p0, int(mhz * 1000), board))["pstates"]["P0"]
                self.assertEqual((got["GPC2CLK"], got["SYS2CLK"]), ([278, expected[0]], [1316, expected[1]]))

    def test_pascal_other_states_and_memory(self):
        r = clockrange.ranges(pascal((3822, 3417), 152000, mclk_khz=100000))["pstates"]
        self.assertEqual(r["P8"], {"GPC2CLK": [278, 1215], "XBAR2CLK": [1088, 1215], "MCLK": [405, 405], "SYS2CLK": [1088, 1215]})
        self.assertEqual(r["P0"]["MCLK"], [4104, 4104])
        self.assertEqual(clockrange.ranges(pascal((1912, 1777), 152000, hal=3))["pstates"]["P0"]["GPC2CLK"], [278, 1912])   # GV100: the table alone

    def test_a_cut_table_is_not_a_missing_table(self):
        for d, name in ((pascal((3822, 3417), 152000), "factory_oc"), (maxwell(), "pstate_memory_clock")):
            for status, reason, want in (("absent", "pointer outside the file", "refused"), ("truncated", None, "refused"), ("absent", "no %s_table_ptr in 'P' version 2" % name, "decoded")):
                d[name] = {"status": status, **({"reason": reason} if reason else {})}
                r = clockrange.ranges(d)
                self.assertEqual(r["status"], want)
                if want == "refused":
                    self.assertIn(name, r["reason"])

    def test_the_reply_says_what_is_missing_or_assumed(self):
        notes = lambda d: " | ".join(clockrange.ranges(d).get("notes", []))
        self.assertEqual(notes(maxwell()), "")
        d = maxwell()
        for e in d["pstate"]["entries"]:
            e.pop("memory_clock_mhz", None)
        self.assertIn("no MCLK", notes(d))
        d = maxwell(); d["bit"] = {"i": {"fields": {"notebook": 1}}}
        for x in d["cstep"]["index"]:
            x["offset_mhz"] = [0, 0]
        self.assertIn("fuse", notes(d))
        d = maxwell(); d["pstate_memory_clock"] = {"status": "decoded", "entries": [{"selector": 15, "used_by_stock": True, "mhz_by_strap": [2505, 2700]}]}
        self.assertNotIn("MCLK", clockrange.ranges(d)["offsets"]["P0"]); self.assertIn("memory strap", notes(d))
        self.assertIn("named: ", notes(pascal((3822, 3417))))
        d = pascal((3822, 3417), 152000)
        d["virtual_pstate"] = {"status": "decoded", "stock": {"selectors": [{"slot": 7, "envytools_name": "boost", "value": 0, "vpstate_key": 0x200}]},
                               "entries": [{"level": 15, "clock_mhz": [3822, 0, 4004, 0, 0]}]}
        self.assertIn("factory delta", notes(d))

    def test_a_named_clock_outside_its_range_is_said(self):
        self.assertNotIn("outside the range", str(clockrange.ranges(maxwell())))
        d = maxwell()
        d["virtual_pstate"]["entries"][next(s["value"] for s in d["virtual_pstate"]["stock"]["selectors"] if s["envytools_name"] == "boost")]["clock_raw"] = 200
        self.assertIn("boost GPC2CLK", " ".join(clockrange.ranges(d)["notes"]))

    def test_a_cut_pstate_table_is_refused(self):
        self.assertEqual(clockrange.ranges({"pstate": {"status": "absent", "reason": "pointer outside the file"}})["status"], "refused")
        d = maxwell(); d["cstep"]["status"] = "truncated"
        self.assertEqual(clockrange.ranges(d)["reason"], "cstep: truncated")

    def test_other_generations_are_named(self):
        r = clockrange.ranges(maxwell(), "Fermi")
        self.assertEqual(r["status"], "absent"); self.assertIn("Fermi is not supported", r["reason"])
        self.assertEqual(clockrange.ranges(maxwell(), "Maxwell1"), clockrange.ranges(maxwell()))

    def test_refusals_name_the_table(self):
        for change, text in ((lambda d: d["boost"].update(status="absent", reason="no table"), "boost"), (lambda d: d["boost"]["rows"].pop(1), "level 15 in BOOST"),
                             (lambda d: d["cstep"].update(version=0x20), "version 0x20"), (lambda d: d["cstep"]["index"].pop(), "steps of level 15")):
            d = maxwell(); change(d); r = clockrange.ranges(d)
            self.assertEqual(r["status"], "refused"); self.assertIn(text, r["reason"]); self.assertNotIn("pstates", r)
        d = pascal((3822, 3417)); d["clock_programming"]["entries"][0]["slaves"][1]["ratio"] = 0
        self.assertIn("ratio", clockrange.ranges(d)["reason"])
        self.assertEqual(clockrange.ranges({"pstate": {"status": "absent"}})["status"], "absent")

if __name__ == "__main__":
    unittest.main()
