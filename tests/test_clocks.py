"""Clock Programming, Clocks table detail, VFE 3.x, vP-state selectors, P-state 5.0 identities (vbioslab/clocks.py).
All fixtures are synthetic bytes built here or by synth.py."""
import os, struct, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vbioslab"))
import clocks, perf, tables, synth, inventory
from evidence import CITES

def f(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]

def clkprog(hs=8, bs=13, ss=3, sn=2, vs=2, vn=1, entries=(), ver=0x10, extra_hdr=b""):
    h = bytearray([ver, hs, bs, len(entries), ss, sn, vs, vn]) + extra_hdr
    h += bytes(max(0, hs - len(h)))
    for e in entries:
        h += e
    return bytes(h)

def prog_entry(flags, mhz, b3=0, b4=0, dw=(0, 0), slaves=(), vf=(), bs=13, ss=3, vs=2, sn=2, vn=1):
    slaves = tuple(slaves) + ((0xff,),) * (sn - len(slaves)); vf = tuple(vf) + ((0xff,),) * (vn - len(vf))
    e = bytearray([flags]) + struct.pack("<HBB", mhz, b3, b4)
    if bs >= 13:
        e += struct.pack("<II", *dw)
    e += bytes(bs - len(e))
    for s in slaves:
        e += bytes(s) + bytes(ss - len(s))
    for v in vf:
        e += bytes(v) + bytes(vs - len(v))
    return bytes(e)

def standard():
    return clkprog(entries=(
        prog_entry(0x01, 2000, 1, 5, slaves=((1, 0xdc, 0x05), (0xff, 0, 0)), vf=((7, 0xff),)),
        prog_entry(0xa0, 1911, dw=(500000, 48), slaves=((2, 90), (0xff, 0)), vf=((8, 9),)),
        prog_entry(0x02, 900, slaves=((0, 0), (0, 0)), vf=((0, 0),))))

class DomainOrder(unittest.TestCase):
    def test_fixed_clock_and_the_order_of_the_domains(self):
        rows = [bytes([0x00, 0xff, 0xff, 0x1c, 0x02, 0, 0, 0, 0]),                       # fixed, 0x21c = 540 MHz
                bytes([0x01, 0, 1, 0, 0, 0, 0, 0x52, 0x01]), bytes([0x02, 2, 3, 0x01, 0, 0, 0, 0x34, 0x00])]
        s = perf.clock_domains(bytes([0x10, 6, 9, 3, 0, 1]) + b"".join(rows) + bytes(16), 0)
        e = s["entries"]
        self.assertEqual((e[0]["fixed_mhz"], "order_noise_aware" in e[0]), (540, False))
        self.assertEqual([(r["order_noise_unaware"], r["order_noise_aware"], r["force_noise_unaware_order"]) for r in e[1:]], [(2, 5, True), (4, 3, False)])

class ClockProgramming(unittest.TestCase):
    def test_entries(self):
        cp = clocks.clock_programming(standard(), 0)
        self.assertEqual(cp["status"], "decoded")
        e0, e1, e2 = cp["entries"]
        self.assertEqual((e0["type"], e0["source"], e0["max_mhz"], e0["pll_step_mhz"]), ("MASTER_TABLE", "PLL", 2000, 5))
        self.assertEqual(e0["slaves"][0], {"domain_index": 1, "mhz": 0x05dc, "unknown": []})
        self.assertIsNone(e0["slaves"][1]["domain_index"])
        self.assertEqual(e0["vf"][0]["vfe_equation"], 7)
        self.assertEqual((e0["pll_index"], e0["vf"][0]["fll_gain_vfe_equation"]), (1, None))
        self.assertEqual((e1["type"], e1["source"], e1["fll_data"], e1["ov_oc_enabled"]), ("MASTER_RATIO", "FLL", [500000, 48], True))
        self.assertEqual((e1["slaves"][0]["ratio"], e1["vf"][0]["fll_gain_vfe_equation"]), (90, 9))
        self.assertEqual((e2["type"], "slaves" in e2), ("SLAVE", False))
        self.assertTrue(cp["layout"]["530_zero_check_fails"])
        self.assertEqual(cp["layout"]["fll_entries_with_data"], [1])
        self.assertIn("clkprog-1483", cp["evidence"])

    def test_variants(self):
        short = clkprog(bs=5, entries=(prog_entry(0x00, 1500, bs=5, slaves=((1, 97),), vf=((3,),)),))
        cp = clocks.clock_programming(short, 0)
        self.assertEqual((cp["status"], cp["layout"]["fll_data_present"], cp["entries"][0]["slaves"][0]["ratio"]), ("decoded", False, 97))
        two = clkprog(vn=2, entries=(prog_entry(0x00, 1500, vf=((3, 0xff), (4, 0xff)), vn=2),))
        cp = clocks.clock_programming(two, 0)
        self.assertEqual([v["vfe_equation"] for v in cp["entries"][0]["vf"]], [3, 4])
        self.assertIn("stock_notes", cp)
        odd = clkprog(bs=15, entries=(prog_entry(0x00, 1500, bs=15, dw=(1, 2)) ,))     # non-FLL with bytes 5..12, entry of 15
        cp = clocks.clock_programming(odd, 0)
        self.assertEqual(cp["layout"]["non_fll_entries_with_bytes_5_12"], [0])
        self.assertIn([13, 1, 0], cp["entries"][0]["unknown"])
        sec = clkprog(hs=10, extra_hdr=bytes([2, 1]), entries=(prog_entry(0x20, 1500, vf=((3, 4, 0xaa, 0xbb),), vs=4),), vs=2)
        cp = clocks.clock_programming(sec, 0)                                             # secondary V/F entries (header >= 10)
        self.assertEqual((cp["header"]["secondary_vf_entry_count"], cp["entries"][0]["vf"][0]["secondary_raw"]), (1, [[0, 2, "aabb"]]))
        dis = clkprog(entries=(prog_entry(0x0f, 0),))
        self.assertEqual(clocks.clock_programming(dis, 0)["entries"][0]["type"], "DISABLED")
        bad = clkprog(entries=(prog_entry(0x03, 0),))
        cp = clocks.clock_programming(bad, 0)
        self.assertIn("flag", cp["entries"][0]); self.assertEqual(cp["status"], "refused")       # both readers: 0x40
        for src in range(3, 8):                                                             # source 3..7: 0x40
            cp = clocks.clock_programming(clkprog(entries=(prog_entry(src << 4, 1000),)), 0)
            self.assertEqual((cp["status"], cp["entries"][0]["source"]), ("refused", src), src)
            self.assertIn("source_flag", cp["entries"][0])
        late = clkprog(vn=2, entries=(prog_entry(0x00, 1500, vn=2), prog_entry(0x52, 0, vn=2)))
        cp = clocks.clock_programming(late, 0)                    # 019 returns at the first master: 018 alone reads entry 1
        self.assertEqual((cp["status"], "source_flag" in cp["entries"][1]), ("decoded", True))

    def test_malformed(self):
        self.assertEqual(clocks.clock_programming(b"", 0)["status"], "absent")
        self.assertEqual(clocks.clock_programming(bytes([0x20]) + bytes(20), 0)["status"], "unsupported")
        self.assertEqual(clocks.clock_programming(bytes([0x10, 8, 13]), 0)["status"], "truncated")
        for k, v in ((1, 7), (2, 4), (4, 2), (6, 0), (7, 4)):
            b = bytearray(standard()); b[k] = v
            self.assertEqual(clocks.clock_programming(bytes(b), 0)["status"], "refused", (k, v))
        self.assertEqual(clocks.clock_programming(standard()[:-5], 0)["status"], "truncated")
        self.assertEqual(clocks.clock_programming(bytes([0x35]) + standard()[1:], 0)["version"], 0x35)

def clocks_table(hal, usage, count=None):
    t = bytearray([0x10, 7, 9, count if count is not None else len(usage), hal]) + struct.pack("<H", 100)
    for i, u in enumerate(usage):
        e = bytearray(9); e[0] = u
        if u: e[1], e[2] = i, i
        if u == 0: struct.pack_into("<H", e, 3, 540)
        if u == 2: e[3] = 0
        e[7], e[8] = 0x21 + i, 1
        t += e
    return bytes(t)

class ClockDomains(unittest.TestCase):
    def test_hal2(self):
        b = clocks_table(2, (1, 2, 1, 2, 2, 0, 0, 1, 2))
        cd = clocks.clock_domain_detail(b, 0, perf.clock_domains(b, 0))
        st = cd["stock"]["entries"]
        self.assertEqual([d["identity"]["name"] for d in st],
                         ["GPC2CLK", "XBAR2CLK", "MCLK", "SYS2CLK", "HUB2CLK", "NVDCLK", "PWRCLK", "0x40", "PCIEGENCLK"])
        self.assertEqual((st[0]["byte7_low"], st[0]["byte7_high"], st[0]["byte8_bit0"]), (1, 2, 1))   # noise-aware slot
        self.assertEqual((st[2]["byte7_low"], st[2]["byte7_high"], st[2]["byte8_bit0"]), (3, None, None))
        self.assertEqual(st[6]["fixed_u16"], 540)
        self.assertIn("clkdom-stock", cd["evidence"])

    def test_hal3_and_odd(self):
        b = clocks_table(3, (1, 2, 1, 2, 2, 2, 0, 1, 0, 0))
        st = clocks.clock_domain_detail(b, 0, perf.clock_domains(b, 0))["stock"]["entries"]
        self.assertEqual([d["identity"]["name"] for d in st][:3] + [st[9]["identity"]["name"]], ["GPCCLK", "XBARCLK", "MCLK", "HOSTCLK"])
        b = clocks_table(2, (1, 3, 1))
        cd = clocks.clock_domain_detail(b, 0, perf.clock_domains(b, 0))
        self.assertEqual(cd["stock"]["stops_at"], 1)
        b = clocks_table(12, (1,))
        cd = clocks.clock_domain_detail(b, 0, perf.clock_domains(b, 0))
        self.assertEqual((cd["stock"]["hal_known"], cd["stock"]["entries"][0]["identity"]), (False, None))
        b = bytearray(clocks_table(2, (1, 2))); b[7 + 9 + 3] = 0x0f                           # slave with master 0xf
        self.assertIn("flag", clocks.clock_domain_detail(bytes(b), 0, perf.clock_domains(bytes(b), 0))["stock"]["entries"][1])
        self.assertEqual(clocks.API_MASK[26], 0x200000)
        self.assertEqual(clocks.API_MASK[12], 0x800)
        self.assertEqual(clocks.API_MASK[21], 0x2000)

    def test_relationships(self):
        b = clocks_table(2, (1, 2, 1, 2, 2, 0, 0, 1, 2))
        cd = clocks.clock_domain_detail(b, 0, perf.clock_domains(b, 0))
        progs = [prog_entry(0x00, 2000, slaves=((1, 97), (3, 90))), prog_entry(0x02, 0), prog_entry(0x01, 3000)] + \
                [prog_entry(0x02, 0)] * 6
        cp = clocks.clock_programming(clkprog(entries=progs), 0)
        rel = clocks.relationships(cd, cp)
        m0 = rel["masters"][0]
        self.assertEqual(([s["name"] for s in m0["slaves"]], m0["flags"]), (["XBAR2CLK", "SYS2CLK", "HUB2CLK", "PCIEGENCLK"], []))
        self.assertEqual([(s["name"], s["ratio"]) for s in m0["programs"][0]["slave_entries"]], [("XBAR2CLK", 97), ("SYS2CLK", 90)])
        self.assertEqual([x["name"] for x in rel["fixed"]], ["NVDCLK", "PWRCLK"])
        progs[0] = prog_entry(0x00, 2000, slaves=((2, 50),))
        rel = clocks.relationships(cd, clocks.clock_programming(clkprog(entries=progs), 0))
        self.assertTrue(rel["masters"][0]["flags"])                                         # MCLK is not a slave of GPC2CLK
        self.assertIsNone(clocks.relationships(cd, {"status": "absent"}))

    def test_relationships_header_truncated(self):
        """H1: Clock Programming cut inside its header is 'truncated' without entries; the record must not fail."""
        b = clocks_table(2, (1, 2, 1, 2, 2, 0, 0, 1, 2))
        cd = clocks.clock_domain_detail(b, 0, perf.clock_domains(b, 0))
        cp = clocks.clock_programming(clkprog(hs=10)[:9], 0)
        self.assertEqual((cp["status"], "entries" in cp), ("truncated", False))
        rel = clocks.relationships(cd, cp)
        self.assertEqual([m["master"] for m in rel["masters"]], [0, 2, 7])
        self.assertTrue(all("past the table" in f for m in rel["masters"] for f in m["flags"]))

def vfe_table(variables, equations, hs=7, vs=25, qs=24, extra=b"", values=b""):
    h = bytearray([0x30, hs, vs, len(variables), qs, len(equations) & 0xff, 200]) + extra
    h += bytes(max(0, hs - len(h)))
    for v in variables:
        h += bytes(v) + bytes(vs - len(v))
    for q in equations:
        h += bytes(q)[:qs] + bytes(max(0, qs - len(q)))
    return bytes(h + values)

def var(t, rng=(0.0, 105.0), params=b""):
    return bytes([t]) + struct.pack("<II", f(rng[0]), f(rng[1])) + params

def equ(t, v=0, nxt=0xff, d=(0, 0, 0), out=1, rng=(-1.0, 1.0)):
    return bytes([t, v, nxt]) + struct.pack("<II", f(rng[0]), f(rng[1])) + struct.pack("<III", *d) + bytes([out])

class Vfe(unittest.TestCase):
    def table(self):
        return vfe_table(
            [var(3, params=bytes([1, 40, 40, 0])), var(4, params=bytes([7, 8, 1, 0]) + struct.pack("<III", 1634, 0x1000, 0)),
             var(5, params=bytes([0, 1])), var(1, params=bytes([1, 3])), var(0)],
            [equ(1, 0, 1, (f(1000.0), f(-2.5), f(0.0)), out=2), equ(2, 0, 0xff, (0x1_0302, 0, 0)),
             equ(3, 1, 0xff, (f(500000.0), 0x2_0504, 0), out=2), equ(4), equ(6, d=(3, 0, 0)), equ(0)])

    def test_decode(self):
        v = clocks.vfe(self.table(), 0)
        self.assertEqual(v["status"], "decoded")
        t, fu, pr, fr = v["variables"][:4]
        self.assertEqual((t["name"], t["channel"], t["hysteresis_raw"], t["out_range_f32"]), ("temperature", 1, [40, 40], [0.0, 105.0]))
        self.assertEqual((fu["fuse_id"], fu["version_fuse_id"], fu["expected_version"], fu["default_raw"], fu["scale_raw"]),
                         (7, 8, 1, 1634, 0x1000))
        self.assertEqual((pr["variables"], fr["byte10_if_byte9_bit0"]), ([0, 1], 3))
        q = v["equation_entries"]
        self.assertEqual((q[0]["name"], q[0]["next"], q[0]["coefficients_f32"], q[0]["output_type"]), ("quadratic", 1, [1000.0, -2.5, 0.0], 2))
        self.assertEqual((q[1]["equations"], q[1]["max"]), ([2, 3], 1))
        self.assertEqual((q[2]["function"], q[2]["equations"], q[2]["criteria_f32"]), (2, [4, 5], 500000.0))
        self.assertIn("stock", q[3])
        self.assertEqual(q[4]["equation"], 3)
        self.assertEqual(v["equation_type_counts"], {"skipped": 1, "quadratic": 1, "min/max": 1, "compare": 1, "quadratic, fixed point": 1, "type 6": 1})
        self.assertEqual(v["equations"][0], {"type": 1, "variable": 0, "next": 1, "output_type": 2})
        self.assertEqual(CITES["vfe-f32"][0], "inference")

    def test_wide_and_values(self):
        extra = bytes([0, 0, 1, 1, 5]) + struct.pack("<H", 3)                                # header 14: wide, values 3 x 5
        eqs = [equ(7, d=(0x2_0000, 0, 0))] + [equ(0)] * 256
        vals = bytes([1]) + struct.pack("<I", 0xdeadbeef) + bytes([2]) + struct.pack("<I", 0x1ff) + bytes([3]) + struct.pack("<I", 0x12345)
        b = bytearray(vfe_table([var(2)], eqs, hs=14, qs=25, extra=extra, values=vals))
        b[5] = 1                                                                             # 257 = 1 | 1 << 8
        v = clocks.vfe(bytes(b), 0)
        self.assertEqual((v["header"]["wide_indices"], v["header"]["equation_count"]), (True, 257))
        self.assertEqual((v["equation_entries"][0]["value_count"], v["equation_entries"][0]["coefficient_count"]), (2, 6))
        self.assertEqual([x["value"] for x in v["values"]], [0xdeadbeef, 0xff, 0x2345])

    def test_output_type_every_type_and_type7_count(self):
        """Stock checks the output type of every equation before the type dispatch (also types 0, 4, 5); a type-7
        value count outside 1..3 is a note, not a refusal."""
        for t in (0, 4, 5):
            v = clocks.vfe(vfe_table([var(2)], [equ(t, out=15)]), 0)
            self.assertEqual(v["status"], "refused", t); self.assertIn("output type 15", v["reason"])
        v = clocks.vfe(vfe_table([var(2)], [equ(7, d=(0x5_0000, 0, 0))]), 0)
        self.assertEqual((v["status"], v["equation_entries"][0]["coefficient_count"]), ("decoded", None))
        self.assertIn("does not reject", v["stock_notes"][0])
        self.assertEqual(CITES["vfe-names"][0], "inference"); self.assertIn("vfe-names", clocks.vfe(self.table(), 0)["evidence"])

    def test_refusals(self):
        self.assertEqual(clocks.vfe(vfe_table([var(2)], [equ(1)], vs=0x15), 0)["status"], "refused")
        self.assertEqual(clocks.vfe(vfe_table([var(2)], [equ(8)]), 0)["status"], "refused")
        self.assertEqual(clocks.vfe(vfe_table([var(2)], [equ(1, out=5)]), 0)["status"], "refused")
        self.assertEqual(clocks.vfe(vfe_table([var(13)], [equ(1)]), 0)["status"], "refused")
        self.assertEqual(clocks.vfe(vfe_table([var(2)], [equ(3, d=(0, 0x3_0000, 0))]), 0)["status"], "refused")
        self.assertEqual(clocks.vfe(self.table()[:60], 0)["status"], "truncated")
        self.assertEqual(clocks.vfe(bytes([0x40, 7, 25, 0, 24, 0, 0]), 0)["status"], "unsupported")
        self.assertEqual(clocks.vfe(b"", 0)["status"], "absent")
        small = clocks.vfe(vfe_table([var(4, params=bytes([9, 10, 1, 4]) + struct.pack("<I", 5))], [equ(1)], vs=0x11, qs=0x17), 0)
        self.assertEqual(small["status"], "decoded")                                         # 17-byte variables, 23-byte equations
        x = small["variables"][0]
        self.assertEqual((x["stock_default_scale_offset"], x["expected_version"]), ([0x32000, 0], 0xfe))
        self.assertEqual(small["equation_entries"][0]["output_type"], 0)

class Vpstate(unittest.TestCase):
    def test_v20(self):
        b = synth.build(pascal=True); r = inventory.describe_bytes(b); vp = r["decoded"]["virtual_pstate"]
        sel = {x["byte"]: x for x in vp["stock"]["selectors"]}
        self.assertEqual((sel[6]["envytools_name"], sel[7]["vpstate_key"], sel[8]["slot"]), ("boost", 0x400, 0x10))
        self.assertEqual((sel[7]["row"], sel[9]["row"]), (2, None))
        self.assertEqual(sel[11]["vpstate_key"], 0x10000)
        self.assertNotIn(16, sel)                                                           # header 16: bytes 6..15 only
        self.assertEqual(vp["stock"]["valid_rows"], [0, 1, 2, 3])
        self.assertEqual(vp["stock"]["byte6_vs_byte8"]["byte8_domain0_mhz"], 2900)
        self.assertIn("vpstate20-slots", vp["evidence"])

    def test_v10(self):
        h = bytearray(23); h[0:6] = bytes([0x10, 23, 5, 2, 1, 2]); h[16], h[17], h[6], h[15] = 1, 0, 9, 7
        rows = bytes([0x0f]) + struct.pack("<HH", 3, 4) + struct.pack("<H", 1000) + bytes([0x08]) + bytes(4) + struct.pack("<H", 800)
        vp = clocks.vpstate10_detail(bytes(h) + rows, 0, tables.vpstate10(bytes(h) + rows, 0))
        sel = {x["slot"]: x for x in vp["stock"]["selectors"]}
        self.assertEqual((sel[0x12]["byte"], sel[0x12]["vpstate_key"], sel[0x10]["envytools_name"], vp["stock"]["rated_tdp_selector"]),
                         (16, 0x400, "rated_tdp", 0))
        self.assertEqual(vp["stock"]["entries"][0], {"words_raw": [3, 4], "domain_mhz": [1000]})
        self.assertEqual((sel[0x0b]["value"], "stock_default" in sel[0x0b], sel[0x13]["stock_default"], sel[0x13]["value"]),
                         (0, False, True, 0xff))                                             # header 23: byte 20 read, 23 not
        h[1] = 0x10                                                                          # header 0x10: slots 0x10 / 0x12 from bytes 6 / 15
        b = bytes(h[:16]) + rows
        vp = clocks.vpstate10_detail(b, 0, {"version": 0x10, "status": "decoded", "evidence": []})
        sel = {x["slot"]: x for x in vp["stock"]["selectors"]}
        self.assertEqual((sel[0x10]["byte"], sel[0x10]["value"], sel[0x12]["byte"], sel[0x12]["value"]), (6, 9, 15, 7))
        self.assertEqual(vp["stock"]["rated_tdp_selector"], 9)                              # slot 0x10 from byte 6
        self.assertEqual((len(sel), sel[0x0b]["value"], sel[0x0b]["vpstate_key"], sel[9]["value"]), (18, 0, None, 0xff))

    def test_v10_short_headers(self):
        """Header 0x13: stock reads 18 bytes and forces byte 18 to 0xff; header 0x14: byte 20 (slot 0x0b) is 0."""
        h = bytearray(range(0x40, 0x40 + 0x18)); h[0:6] = bytes([0x10, 0x13, 5, 2, 1, 0])
        vp = clocks.vpstate10_detail(bytes(h), 0, {"version": 0x10, "status": "decoded", "evidence": []})
        sel = {x["byte"]: x for x in vp["stock"]["selectors"]}
        self.assertEqual((sel[18]["value"], sel[18]["stock_default"], sel[17]["value"], vp["stock"]["header_bytes_read"]),
                         (0xff, True, h[17], 18))
        h[1] = 0x14
        vp = clocks.vpstate10_detail(bytes(h), 0, {"version": 0x10, "status": "decoded", "evidence": []})
        sel = {x["slot"]: x for x in vp["stock"]["selectors"]}
        self.assertEqual((sel[0x0b]["value"], sel[9]["value"], sel[0x0c]["value"]), (0, h[18], 0xff))

class Integration(unittest.TestCase):
    def test_pascal(self):
        r = inventory.describe_bytes(synth.build(pascal=True)); d = r["decoded"]
        self.assertEqual(d["clock_programming"]["status"], "absent")                          # synth 'C' has no dword 3
        ps = d["pstate"]["stock"]
        self.assertEqual((ps["clock_domains"][0], ps["pcie_gen_clock_index"]), ("GPC2CLK", 8))
        self.assertIn("pstate50-pcie", d["pstate"]["evidence"])
        self.assertIn("vfe3x", d["voltage_map"]["evidence"])
        for k in ("clkprog10", "clkprog-530", "clkprog-1483", "clkdom-stock", "clkdom-names", "vfe3x", "vfe-530", "vfe-f32",
                  "vpstate10-slots", "vpstate10-public", "vpstate20-slots", "vpstate-ratedtdp", "vpstate-slot-names", "pstate50-pcie"):
            self.assertIn(k, CITES)

if __name__ == "__main__":
    unittest.main()
