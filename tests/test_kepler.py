"""0.5.0 Kepler stream: decoders that follow the R470 readers (vbioslab/kepler.py). Synthetic input only."""
import os, random, struct, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import json                                          # noqa: E402
import synth, inventory, kepler, display, evidence, clocks, power   # noqa: E402

def dcb_with_devices(types, size=0x400):
    """A buffer with base 0: image+0x36 -> DCB 4.0 header (signature at +6), DCB+0x12 -> I2C devices table."""
    b = bytearray(size)
    struct.pack_into("<H", b, 0x36, 0x100)
    b[0x100] = 0x40; struct.pack_into("<I", b, 0x106, display.DCB_SIG); struct.pack_into("<H", b, 0x112, 0x180)
    b[0x180:0x184] = bytes([0x40, 4, len(types), 4])
    for i, t in enumerate(types):
        b[0x184 + 4 * i:0x188 + 4 * i] = bytes([t, 0x80 + 2 * i, 0, 0])
    return b

def put(b, at, data):
    b[at:at + len(data)] = data
    return at

def prefixes(test, fn, t):
    """Every prefix of a table decodes to a section without raising."""
    for n in range(len(t) + 1):
        s = fn(bytes(t[:n]), 0)
        test.assertIn(s["status"], ("decoded", "absent", "unsupported", "refused", "truncated"), n)

class PowerSensors10(unittest.TestCase):
    def table(self, es=19, rows=((0, 1, 0, b"\x05\x00\xff\x07\x9c\x82"),)):
        t = bytearray([0x10, 5 if es >= 19 else 4, es, len(rows)]) + (b"\xff" if es >= 19 else b"")
        for b0, b1, dev, rest in rows:
            e = bytearray(es); e[0:3] = bytes([b0, b1, dev]); e[3:3 + len(rest)] = rest
            if es >= 19: struct.pack_into("<I", e, 15, 0x1000)
            t += e
        return t

    def test_header_bounds(self):
        t = self.table()
        s = kepler.psens10(bytes(t), 0)
        self.assertEqual((s["status"], s["header"]["header_size"], s["header"]["unknown"]), ("decoded", 5, [[4, 1, 0xff]]))
        self.assertEqual(s["entries"][0]["dword15"], 0x1000)
        for k, v in ((1, 3), (2, 10), (3, 33)):
            u = bytearray(t); u[k] = v
            self.assertEqual(kepler.psens10(bytes(u), 0)["status"], "refused", (k, v))
        u = bytearray(t[:5]); u[3] = 0
        self.assertEqual((kepler.psens10(bytes(u), 0)["status"], kepler.psens10(bytes(u), 0)["entries"]), ("decoded", []))
        self.assertEqual(kepler.psens10(bytes([0x20, 4, 13, 0]), 0)["status"], "unsupported")
        prefixes(self, kepler.psens10, t)

    def test_entry_sizes(self):
        s = kepler.psens10(bytes(self.table(es=11)), 0)
        self.assertNotIn("dword15", s["entries"][0])
        s = kepler.psens10(bytes(self.table(es=23)), 0)
        self.assertEqual([u[0] for u in s["entries"][0]["unknown"]][-4:], [19, 20, 21, 22])

    def test_devices_and_skip(self):
        b = dcb_with_devices([0x4c, 0x30, 0x4e, 0x99])
        rows = ((1, 0xff, 0, b"\x05\x00\xff\x07\x9c\x82"), (0, 2, 1, struct.pack("<I", 0x0044000a)),
                (0, 3, 1, struct.pack("<I", 0x0045000a)), (0, 0, 0, b"\x05"), (0, 1, 2, b""), (0, 1, 3, b""))
        a = put(b, 0x200, self.table(rows=rows))
        s = kepler.psens10(bytes(b), a, 0)
        e = s["entries"]
        self.assertEqual((e[0]["flag_bit0"], e[0]["device"]["type_name"], e[0]["shunt_raw"], e[0]["config"], e[0]["word7"]),
                         (1, "INA219", 5, 0x07ff, 0x829c))
        self.assertEqual((e[1]["value"], e[1]["value_scaled"], e[1]["bits18_20"], e[1]["bits21_23"]), (10000, True, 1, 2))
        self.assertEqual((e[2]["value"], e[2]["value_scaled"]), (10, False))              # bits 16..17 set: raw
        self.assertTrue(e[3]["skipped_by_r470"]); self.assertNotIn("device", e[3])
        self.assertNotIn("shunt_raw", e[4])                                                 # INA3221: R470 reads no field
        self.assertIn("note", e[5])                                                         # type 0x99: no sensor
        self.assertIn("ina3221", s["evidence"]); self.assertIn("r470-psens10", s["evidence"])

    def test_dispatch_and_kepler_0x20(self):
        b = dcb_with_devices([0x4e])
        t = bytearray([0x20, 4, 21, 2]) + bytes([1, 0, 1, 0, 0]) + struct.pack("<HHHH", 5, 5, 5, 0x7127) + bytes(8)
        t += bytes([5, 0]) + bytes(19)                                                      # class 5
        a = put(b, 0x200, t)
        s = kepler.power_sensors(bytes(b), a, 0, "Kepler")
        self.assertEqual(s["entries"][0]["r470"], {"word13": 0, "byte15": 0, "word17": 0, "word17_r470": 0x1000, "word19": 0})
        self.assertIn("class above 3", s["r470_flag"])
        m = kepler.power_sensors(bytes(b), a, 0, "Maxwell1")
        self.assertNotIn("r470", m["entries"][0]); self.assertNotIn("r470_flag", m)
        self.assertEqual(kepler.power_sensors(bytes(self.table()), 0)["evidence"][0], "r470-psens10")

class PowerPolicy10(unittest.TestCase):
    def test_layouts(self):
        t6 = bytearray([0x10, 12, 6, 2]) + bytes(8) + bytes([0, 0]) + struct.pack("<I", 66000) + bytes([0, 1]) + struct.pack("<I", 75000)
        s = kepler.power_policy(bytes(t6), 0)
        self.assertEqual((s["status"], [e["avg_mw"] for e in s["entries"]]), ("decoded", [66000, 75000]))
        self.assertIn("r470-pp10", s["evidence"]); self.assertIn("reads nothing", s["note"])
        t24 = bytearray([0x10, 29, 24, 1]) + bytes(25) + bytes([0, 1]) + struct.pack("<IIII", 1, 2, 3, 0) + struct.pack("<I", 9) + bytes(2)
        e = kepler.power_policy(bytes(t24), 0)["entries"][0]
        self.assertEqual((e["min_mw"], e["avg_mw"], e["peak_mw"], e["unkn12"]), (1, 2, 3, 9))
        empty = bytearray([0x10, 29, 24, 0]) + bytes(24) + b"\xff"
        self.assertEqual(kepler.power_policy(bytes(empty), 0)["entries"], [])
        for t in (bytes([0x10, 3, 6, 0]), bytes([0x10, 4, 5, 1])):               # our layout bound, not a stock rule
            s = kepler.power_policy(t, 0)
            self.assertEqual(s["status"], "unsupported"); self.assertIn("not a stock rule", s["reason"])
        self.assertEqual(kepler.power_policy(bytes(t6[:-1]), 0)["status"], "truncated")
        self.assertEqual(kepler.power_policy(bytes([0x40, 4, 5, 1]), 0)["status"], "unsupported")   # tables.power_policy
        prefixes(self, kepler.power_policy, t24)

class VirtualPstate10(unittest.TestCase):
    def table(self, hs=0x16, bs=5, ss=2, sc=1, rows=((0x0f, 1900), (0x07, 1000), (0xff, 0))):
        h = bytearray([0x10, hs, bs, ss, sc, len(rows)] + list(range(6, 16)) + [1, 0] + [0xff] * 6)[:hs]
        h += bytes(max(0, hs - len(h)))
        for pid, clk in rows:
            h += bytes([pid]) + struct.pack("<HH", 100, 200) + bytes(max(0, bs - 5)) + b"".join(struct.pack("<H", clk) for _ in range(sc)) + bytes(max(0, sc * (ss - 2)))
        return h

    def test_rows_and_slots(self):
        s = kepler.vpstate10_r470(bytes(self.table()), 0)
        self.assertEqual(s["status"], "decoded")
        self.assertEqual([(e["pstate_id"], e["used_by_r470"], e["clocks_khz"]) for e in s["entries"]],
                         [(0x0f, True, [1900000]), (0x07, True, [1000000]), (0xff, False, [0])])
        self.assertEqual((s["entries"][0]["word1"], s["entries"][0]["word3"]), (100, 200))
        self.assertEqual((s["r470_slots"]["0x00"], s["r470_slots"]["0x11"], s["r470_slots"]["0x12"], s["r470_slots"]["0x10"]), (6, 15, 1, 0))
        self.assertIsNone(s["r470_slots"]["0x13"])                                          # byte 23 past a 0x16 header
        self.assertIn("header_defaults", s)

    def test_short_headers(self):
        s = kepler.vpstate10_r470(bytes(self.table(hs=0x10)), 0)                           # 16 bytes: 16 <- 15, 17 <- 6
        self.assertEqual((s["status"], s["r470_slots"]["0x12"], s["r470_slots"]["0x10"]), ("decoded", 15, 6))
        s = kepler.vpstate10_r470(bytes(self.table(hs=0x12)), 0)
        self.assertEqual((s["r470_slots"]["0x12"], s["r470_slots"]["0x09"], s["r470_slots"]["0x0b"]), (1, None, 0))
        self.assertEqual(kepler.vpstate10_r470(bytes(self.table(hs=0x0f)), 0)["status"], "refused")

    def test_bounds(self):
        self.assertEqual(kepler.vpstate10_r470(bytes(self.table(bs=4)), 0)["status"], "refused")
        s = kepler.vpstate10_r470(bytes(self.table(ss=1)), 0)                               # R470: no row, success
        self.assertEqual((s["status"], s["entries"]), ("decoded", []))
        self.assertIn("returns success", s["note"])
        s = kepler.vpstate10_r470(bytes(self.table(bs=4, rows=())), 0)                      # 0 rows before the base check
        self.assertEqual((s["status"], s["note"]), ("decoded", "no rows (R470 reads nothing)"))
        s = kepler.vpstate10_r470(bytes(self.table(sc=0, rows=())), 0)
        self.assertEqual((s["status"], s["entries"], s["note"]), ("decoded", [], "no rows (R470 reads nothing)"))
        s = kepler.vpstate10_r470(bytes(self.table(sc=0)), 0)                               # no clock sub-entry
        self.assertEqual([e["clocks_khz"] for e in s["entries"]], [[], [], []])
        s = kepler.vpstate10_r470(bytes(self.table(sc=3, ss=3, rows=((0x0f, 500), (0x07, 400)))), 0)   # min(3, rows - 1)
        self.assertEqual(([len(e["clocks_khz"]) for e in s["entries"]], "rows - 1" in s["note"]), ([1, 1], True))
        self.assertEqual(kepler.vpstate10_r470(bytes(self.table())[:-1], 0)["status"], "truncated")
        self.assertEqual(kepler.vpstate10_r470(bytes([0x20, 0x10]), 0)["status"], "unsupported")
        prefixes(self, kepler.vpstate10_r470, self.table())

    def test_generation_dispatch(self):
        t = bytes(self.table(hs=0x14, sc=0, rows=()))
        self.assertEqual(kepler.vpstate10(t, 0, "Maxwell1")["status"], "refused")         # nvdriver master rule
        s = kepler.vpstate10(t, 0, "Kepler")
        self.assertEqual((s["status"], s["evidence"], "master_rule" in s), ("decoded", ["r470-vp10"], True))
        s = kepler.vpstate10(bytes(self.table(hs=0x18)), 0, "Kepler")                       # master decodes; R470 added
        self.assertEqual((s["status"], s["r470"]["status"]), ("decoded", "decoded")); self.assertIn("r470-vp10", s["evidence"])

class VoltageDevice50(unittest.TestCase):
    def header(self, mode, n, mask=0x07, base=306250, step=6250, mn=712500, mx=1150000):
        h = bytearray([0x50, 27, 4, n, mode, 3, mask, 0x10, 0, 1]) + struct.pack("<IIII", mn, mx, base | 1 << 24, step & 0xffffff) + bytes(1)
        return h

    def test_mode1(self):
        t = self.header(1, 8) + b"".join(struct.pack("<I", 1 << 31 | k << 23 | (0x43 + k) << 8 | k) for k in range(8))
        s = kepler.vdt50(bytes(t), 0, "Kepler")
        self.assertEqual(s["status"], "decoded")
        self.assertEqual((s["fields"]["vid_range"], s["fields"]["gpio_vid_mask"], s["fields"]["word7"]), ([65, 135], 7, 0x10))
        self.assertEqual((s["vid_levels"][0], s["vid_levels"][-1], len(s["vid_levels"])), ([65, 712500], [135, 1150000], 71))
        self.assertEqual([(e["valid"], e["index"], e["byte1"]) for e in s["entries"]][:2], [(True, 0, 0x43), (True, 1, 0x44)])
        self.assertIn("r470-vdt50-modes", s["evidence"])
        self.assertEqual(kepler.vdt50(bytes(t), 0, "Maxwell2")["status"], "refused")       # #1416 rule elsewhere
        self.assertEqual(kepler.vdt50(bytes(t[:-1]), 0, "Kepler")["status"], "truncated")
        u = bytearray(t); u[2] = 2
        self.assertEqual(kepler.vdt50(bytes(u), 0, "Kepler")["status"], "refused")         # entry < 4 bytes
        u = bytearray(t); struct.pack_into("<I", u, 22, 0)                                 # step 0: no levels
        self.assertEqual(kepler.vdt50(bytes(u), 0, "Kepler")["vid_levels"], [])
        prefixes(self, lambda b, a: kepler.vdt50(b, a, "Kepler"), t)

    def test_mode0_valid_bit_and_mode2_flag(self):
        t = self.header(0, 2) + struct.pack("<II", 1 << 31 | 900000, 0)
        s = kepler.vdt50(bytes(t), 0, "Kepler")
        self.assertEqual([e["valid_r470"] for e in s["entries"]], [True, False])
        t = bytearray([0x50, 29, 4, 0, 0x02, 0x03, 0x0f, 0, 0, 0xff]) + struct.pack("<IIIhH", 850000, 1150000, 1150000, -25000, 0) + bytes(3)
        s = kepler.vdt50(bytes(t), 0, "Kepler")                                            # bytes 24..25 zero: R470 step positive
        self.assertEqual((s["fields"]["step_uv"], s["r470"]["step_uv"]), (-25000, 40536)); self.assertIn("step_uv", s["r470"]["flag"])
        struct.pack_into("<H", t, 24, 0x00ff)                                              # sign bits present: agree
        s = kepler.vdt50(bytes(t), 0, "Kepler")
        self.assertEqual((s["r470"]["step_uv"], "flag" in s["r470"]), (-25000, False))
        self.assertEqual(kepler.r470_s22(0x00ffcf2c), -12500)

class Cooler(unittest.TestCase):
    def table(self, es=20, rows=((1, 0x11), (1, 1))):
        t = bytearray([0x10, 4, es, len(rows)])
        for en, mode in rows:
            e = bytearray(es); e[0], e[1] = en, mode; struct.pack_into("<HHH", e, 8, 2500, 4096, 0); t += e
        return t

    def test_entries(self):
        s = kepler.cooler(bytes(self.table()), 0)
        self.assertEqual((s["status"], s["r470_selected_entry"], s["entries"][0]["words"][3]), ("decoded", 0, [8, 2, 2500]))
        s = kepler.cooler(bytes(self.table(rows=((0x0f, 0), (0x11, 0x09)))), 0)            # R470: & 0xf and & 7
        self.assertEqual(s["r470_selected_entry"], 1)
        s = kepler.cooler(bytes(self.table(es=16)), 0)
        self.assertEqual(len(s["entries"][0]["words"]), 7)
        s = kepler.cooler(bytes(self.table(es=14)), 0)
        self.assertEqual((len(s["entries"][0]["words"]), s["entries"][0]["unknown"][0][0]), (4, 10))
        s = kepler.cooler(bytes(self.table(es=24)), 0)
        self.assertEqual(len(s["entries"][0]["unknown"]), 4)

    def test_bounds(self):
        self.assertEqual(kepler.cooler(bytes(self.table(rows=((1, 1),) * 11)), 0)["status"], "refused")
        u = self.table(); u[1] = 3
        self.assertEqual(kepler.cooler(bytes(u), 0)["status"], "refused")
        self.assertEqual(kepler.cooler(bytes([0x20, 4, 20, 0]), 0)["status"], "unsupported")
        self.assertEqual(kepler.cooler(bytes(self.table())[:-1], 0)["status"], "truncated")
        self.assertEqual(kepler.cooler(b"", 0)["status"], "absent")
        prefixes(self, kepler.cooler, self.table())

class Pstate40(unittest.TestCase):
    def section(self, sel, mask, bs=25, cc=9):
        t = bytearray([0x40, 30, bs, 4, cc, 1, 0]) + struct.pack("<I", sel | mask << 8) + bytes(19)
        t += bytes([0x0f]) + bytes(bs - 1) + b"".join(struct.pack("<HH", 0x4000 | 1500, 0) for _ in range(cc))
        s = {"status": "decoded", "version": 0x40, "header": {"header_size": 30, "base_entry_size": bs, "clock_entry_size": 4,
             "clock_count": cc}, "p0_memory_clock_mhz": 1500, "evidence": []}
        return kepler.pstate40_r470(bytes(t), 0, s)["r470"]

    def test_lists(self):
        r = self.section(3, 0x1ff)
        self.assertEqual((r["memory_clock_entry"], r["clock_domains"][0]["name"], r["clock_domains"][3]["name"]), (3, "GPC2CLK", "MCLK"))
        self.assertNotIn("flag", r); self.assertNotIn("r470_refuses", r)
        r = self.section(1, 0xfff, cc=12)                                                  # Fermi-shaped list
        self.assertEqual(r["memory_clock_entry"], 5); self.assertIn("flag", r)
        r = self.section(3, 0x1f7)                                                         # MCLK bit clear
        self.assertIsNone(r["memory_clock_entry"])
        r = self.section(4, 0xff, cc=8)
        self.assertEqual(r["memory_clock_entry"], 2)
        r = self.section(7, 0xff)
        self.assertIn("no clock list", r["note"])
        r = self.section(3, 0x1ff, bs=15)
        self.assertIn("base entry < 16", r["r470_refuses"])

class KeplerImage(unittest.TestCase):
    """The pass on a synthetic Kepler image: the 'P'+0x18 section, R470 keys and the absence of notes."""
    def image(self, version=2):
        b = bytearray(synth.build(kepler=True))
        a = put(b, 0x1e00, Cooler().table())
        struct.pack_into("<I", b, synth.P + 0x18, a)
        return bytes(b)

    def test_cooler_section(self):
        d = inventory.describe_bytes(self.image())["decoded"]
        tc = d["thermal_cooler"]
        self.assertEqual((tc["status"], tc["rel"], tc["r470_selected_entry"]), ("decoded", 0x1e00, 0))
        self.assertIn("r470-cooler", tc["evidence"]); self.assertNotIn("r470_note", tc)
        self.assertEqual(inventory.describe_bytes(synth.build(kepler=True))["decoded"]["thermal_cooler"]["status"], "absent")
        self.assertNotIn("thermal_cooler", inventory.describe_bytes(synth.build(power=True))["decoded"])

    def test_vpstate10_composition(self):
        """decode: clocks.vpstate10_detail over kepler.vpstate10 on a Kepler image; the R470 slots and the stock
        (R580) selectors agree on the filled header bytes."""
        d = inventory.describe_bytes(synth.build(kepler=True))["decoded"]
        vp = d["virtual_pstate"]
        self.assertEqual((vp["status"], vp["header"]["header_size"], vp["r470"]["status"]), ("decoded", 0x16, "decoded"))
        slots = vp["r470"]["r470_slots"]
        sel = {x["slot"]: x for x in vp["stock"]["selectors"]}
        self.assertEqual((slots["0x12"], sel[0x12]["value"], slots["0x10"], sel[0x10]["value"]), (1, 1, 0, 0))
        self.assertEqual(vp["stock"]["rated_tdp_selector"], 0)
        self.assertEqual((slots["0x0b"], sel[0x0b]["value"], "stock_default" in sel[0x0b]), (None, 0xff, False))
        self.assertEqual((slots["0x0d"], sel[0x0d]["value"], sel[0x0d]["stock_default"]), (None, 0xff, True))
        for k, v in slots.items():                                                         # the same held header
            self.assertEqual(sel[int(k, 16)]["value"], 0xff if v is None else v, k)
        for k in ("r470-vp10", "vpstate10-slots"):
            self.assertIn(k, vp["evidence"])
        b = bytearray(synth.build(kepler=True)); a = vp["rel"]
        b[a + 1] = 0x14                                                                    # header 0x14: byte 20 not read
        b[a + 20] = 0x33
        vp = clocks.vpstate10_detail(bytes(b), a, kepler.vpstate10(bytes(b), a, "Kepler"))
        slots = vp.get("r470", vp)["r470_slots"]
        sel = {x["slot"]: x for x in vp["stock"]["selectors"]}
        self.assertEqual((sel[0x0b]["value"], sel[0x0b]["stock_default"], slots["0x0b"]), (0, True, 0))

    def test_vdt_and_board_xref_notes(self):
        b = bytearray(synth.build(kepler=True))
        a = int.from_bytes(b[synth.P + 0x0c:synth.P + 0x10], "little")
        b[a] = 0x51
        d = inventory.describe_bytes(bytes(b))["decoded"]
        self.assertIn("0x30, 0x40, 0x50 only", d["voltage"]["r470_rejects"])
        self.assertNotIn("r470_note", d["board_xref"])

    def test_keys_defined(self):
        for k in ("r470-pstate40", "r470-vp10", "r470-psens10", "r470-psens20", "r470-pp10", "pp10", "psens10-nouveau",
                  "r470-vdt50-modes", "r470-cooler", "cooler-envytools"):
            self.assertIn(k, evidence.CITES)
        d = inventory.describe_bytes(self.image())["decoded"]
        for s in d.values():
            for k in (s.get("evidence", []) if isinstance(s, dict) else []):
                self.assertIn(k, evidence.CITES)

    def test_mutations(self):
        rnd = random.Random(50)
        b = self.image()
        hot = [0x1e00 + k for k in range(48)] + list(range(0x400, 0x600)) + list(range(0xa00, 0xaa8))
        statuses = ("decoded", "absent", "unsupported", "refused", "truncated", "partial")
        base = inventory.describe_bytes(b)["decoded"]
        self.assertEqual((base["thermal_cooler"]["status"], base["virtual_pstate"]["status"]), ("decoded", "decoded"))
        changed = 0
        for _ in range(300):
            m = bytearray(b)
            for _ in range(rnd.randint(1, 6)):
                m[rnd.choice(hot)] = rnd.randrange(256)
            r = inventory.describe_bytes(bytes(m))
            json.dumps(r, allow_nan=False)                                                  # finite numbers only
            d = r.get("decoded") or {}
            for k in ("pstate", "virtual_pstate", "voltage", "power_sensors", "power_policy", "thermal_cooler"):
                if k in d:
                    self.assertIn(d[k]["status"], statuses, k)
                    for e in d[k]["evidence"]:
                        self.assertIn(e, evidence.CITES)
            changed += d.get("thermal_cooler", {}).get("status") != "decoded"
        self.assertGreater(changed, 0)                                                      # the mutations reach the table
        for n in (0x400, 0xa10, 0xa40, 0x1e10):
            r = inventory.describe_bytes(b[:n])
            self.assertNotEqual((r.get("decoded") or {}).get("thermal_cooler", {}).get("status"), "decoded", n)

if __name__ == "__main__":
    unittest.main()
