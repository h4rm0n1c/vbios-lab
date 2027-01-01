"""Memory configuration decoders (memory.py) on synthetic bytes only. Run: python3 -m unittest discover -s tests"""
import json, os, random, struct, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import synth, inventory, memory, profile, evidence   # noqa: E402

XLAT, INFO, CLOCK, TWEAK, TRAIN, PATTERN, PART = 0x1000, 0x1020, 0x1080, 0x1200, 0x1600, 0x1680, 0x1700

def info_table(entries, esz=5, mode=0, hs=5, version=0x10):
    """entries: (type nibble, strap, group, byte4)."""
    t = bytearray([version, hs, esz, len(entries), mode]) + bytes(hs - 5)
    for ty, strap, grp, b4 in entries:
        e = bytearray(esz); e[0] = ty | (strap & 0xf) << 4; e[1] = grp & 0xf
        if esz >= 5: e[4] = b4
        t += e
    return bytes(t)

def clock11(entries, ss=11, hs=21, bs=19):
    """entries: (min, max, [timing index per strap])."""
    sn = len(entries[0][2])
    t = bytearray([0x11, hs, bs, ss, sn, len(entries)]) + bytes(hs - 6)
    for lo, hi, tim in entries:
        base = bytearray(bs); struct.pack_into("<HH", base, 0, lo, hi)
        struct.pack_into("<I", base, 9, 0x123 | 0x45 << 9 | 1 << 18 | 0x11 << 20)
        struct.pack_into("<I", base, 13, 0xab654321)
        t += base
        for k in tim:
            s = bytearray(ss); s[0] = k; s[1] = 0x80
            if ss > 8: s[8] = 0x80
            if ss > 10: s[10] = 0x40
            t += s
    return bytes(t)

def clock10(entries, ss=12, hs=8, bs=14):
    sn = len(entries[0][2])
    t = bytearray([0x10, hs, bs, ss, sn, len(entries)]) + bytes(hs - 6)
    for lo, hi, tim in entries:
        base = bytearray(bs); struct.pack_into("<HH", base, 0, lo, hi); t += base
        for k in tim:
            s = bytearray(ss); s[0] = 0xfe; s[1] = k; t += s
    return bytes(t)

def tweak20(n, bs=0x33, xs=12, xn=0):
    t = bytearray([0x20, 6, bs, xs, xn, n])
    for i in range(n):
        e = bytearray(bs)
        struct.pack_into("<I", e, 0, 9 | 20 << 8 | 7 << 17 | 4 << 24)
        struct.pack_into("<I", e, 4, (11 + i) | 5 << 7 | 4 << 14 | 3 << 20)
        e[0x2f] = 2 | 3 << 2 | 5 << 5; e[0x30] = 1 | 17 << 3; e[0x31] = 0x88 | 2 | 6 << 4
        if bs >= 0x3c: struct.pack_into("<I", e, 0x38, 300 | 77 << 10)
        t += e
        for k in range(xn):
            t += struct.pack("<III", 0xff000000 | k, 1, 2)
    return bytes(t)

def tweak10(n, es=25):
    t = bytearray([0x10, 6, n, es, 0, 0])
    for i in range(n):
        e = bytearray(range(es)); e[0x0e] = 0xfb; t += e
    return bytes(t)

def image(info=None, clock=None, tweak=None, xlat=bytes(range(16)), count=7, mver=2, msize=17, kepler=False, extra=None):
    """The synthetic Maxwell (or Kepler) image with memory tables at 0x1000..0x1800 (invented values)."""
    rom = bytearray(synth.build(kepler=kepler))
    M = synth.M_
    rom[M:M + 17] = bytes(17)
    if mver == 2:
        rom[M:M + 17] = bytes([count]) + struct.pack("<HHIIHH", XLAT if xlat else 0, INFO if info else 0, TRAIN, PATTERN, PART, 0)
    else:   # version 1: reset script, count, xlat, four script pointers
        rom[M:M + 13] = struct.pack("<HBH", 0x51f0, count, XLAT if xlat else 0) + struct.pack("<HHHH", 1, 2, 3, 4)
    tok = synth.BIT + 12 + 6 * 4                           # the 'M' token entry of synth.build()
    rom[tok + 1] = mver; struct.pack_into("<H", rom, tok + 2, msize)
    rom[synth.BIT + 11] = 0; rom[synth.BIT + 11] = (-sum(rom[synth.BIT:synth.BIT + 12])) & 0xff
    if xlat: rom[XLAT:XLAT + len(xlat)] = xlat
    if info: rom[INFO:INFO + len(info)] = info
    if clock: rom[CLOCK:CLOCK + len(clock)] = clock; struct.pack_into("<I", rom, synth.P + 4, CLOCK)
    if tweak: rom[TWEAK:TWEAK + len(tweak)] = tweak; struct.pack_into("<I", rom, synth.P + 8, TWEAK)
    rom[TRAIN:TRAIN + 8 + 3 * 5] = bytes([0x10, 8, 1, 1, 4, 3]) + struct.pack("<H", 1250) + bytes([1, 0, 0, 1, 1]) + \
        bytes([4, 1, 1, 1, 1]) + bytes([0x16, 0, 1, 0, 1])
    rom[PATTERN:PATTERN + 5 + 2 * 8] = bytes([0x10, 5, 4, 4, 2]) + bytes([0x48, 4, 1, 0]) + bytes(4) + bytes([2, 4, 0x42, 0]) + b"\x01\x02\x03\x04"
    rom[PART:PART + 4 + 2 * 2] = bytes([0x10, 4, 2, 2, 1, 2, 3, 4])
    for a, data in (extra or {}).items():
        rom[a:a + len(data)] = data
    assert len(rom) == synth.IMG0
    synth.fix_checksum(rom)
    return bytes(rom)

STD_INFO = info_table([(3, 0, 0, 0), (3, 1, 1, 0), (1, 2, 1, 0), (0xf, 3, 0, 0), (3, 4, 2, 0x10 | 0x40), (3, 4, 3, 1)])
STD_CLOCK = clock11([(0, 405, [1, 2, 3, 0xff]), (406, 3505, [4, 5, 6, 0xff])])

class Token(unittest.TestCase):
    def test_version_1_formats_by_size(self):
        d = struct.pack("<HBH", 0x1111, 9, 0x2222) + struct.pack("<HHHH", 3, 4, 5, 6)
        self.assertEqual(memory.token(1, d[:2])["fields"], {"memory_reset_table_ptr": 0x1111})
        self.assertEqual(memory.token(1, d[:5])["fields"]["strap_xlat_table_ptr"], 0x2222)
        f9 = memory.token(1, d[:9])["fields"]
        self.assertEqual((f9["data_dqs_on_ptr"], "data_dlcell_on_ptr" in f9), (4, False))
        self.assertEqual(memory.token(1, d)["fields"]["data_dlcell_off_ptr"], 6)
        self.assertEqual(memory.token(1, d)["evidence"], ["bit-M-v1"])
        self.assertEqual(memory.token(1, b"\x01")["status"], "unsupported")
    def test_version_2_pointers(self):
        d = bytes([7]) + struct.pack("<HHIIH", 1, 2, 3, 4, 5) + bytes(2)
        f = memory.token(2, d)["fields"]
        self.assertEqual((f["train_table_ptr"], f["train_pattern_table_ptr"], f["partition_table_ptr"]), (3, 4, 5))
        f29 = memory.token(2, bytes([7]) + struct.pack("<HH6I", 1, 2, 3, 4, 0x12345, 6, 7, 8))["fields"]
        self.assertEqual(f29["partition_table_ptr"], 0x12345)                 # dword at 13 from 29 bytes
        self.assertNotIn("partition_table_ptr", memory.token(2, d[:13])["fields"])
        self.assertEqual(memory.token(2, d[:12])["status"], "unsupported")
        self.assertEqual(memory.token(3, bytes(33))["status"], "unsupported")

class InfoTable(unittest.TestCase):
    def test_entries_and_stock_bits(self):
        s = memory.mem_info(STD_INFO, 0)
        self.assertEqual((s["status"], s["header"]["entry_count"]), ("decoded", 6))
        e = s["entries"]
        self.assertEqual([x["type"] for x in e], ["GDDR5", "GDDR5", "DDR3", "skip", "GDDR5", "GDDR5"])
        self.assertEqual((e[2]["stock_type_name"], e[0]["stock_type"]), ("SDDR3", 0x08))
        self.assertEqual((e[4]["strap"], e[4]["stock_strap"], e[4]["group"], e[4]["stock_group"]), (4, 20, 2, 18))
        self.assertEqual((e[5]["slot"], e[3]["skip"]), (1, True))
        self.assertTrue(all(x["type_nibble"] != 0 or x["type"] == "DDR2" for x in e))
    def test_four_byte_entries_have_no_slot(self):
        s = memory.mem_info(info_table([(3, 5, 2, 0)], esz=4), 0)
        self.assertEqual((s["status"], s["entries"][0]["slot"], s["entries"][0]["stock_strap"]), ("decoded", 0, 5))
    def test_refused_unsupported_truncated(self):
        for kw in ({"esz": 6}, {"esz": 13}, {"esz": 16}):
            self.assertEqual(memory.mem_info(info_table([(3, 0, 0, 0)], **kw), 0)["status"], "refused", kw)
        self.assertEqual(memory.mem_info(bytes([0x10, 4, 5, 1, 0]) + bytes(5), 0)["status"], "refused")   # header 4
        self.assertEqual(memory.mem_info(info_table([]), 0)["status"], "refused")                       # no entries
        self.assertEqual(memory.mem_info(info_table([(3, 0, 0, 0)], version=0x11), 0)["status"], "unsupported")
        self.assertEqual(memory.mem_info(STD_INFO[:-3], 0)["status"], "truncated")
        self.assertEqual(memory.mem_info(STD_INFO[:3], 0)["status"], "truncated")
        self.assertEqual(memory.mem_info(STD_INFO, len(STD_INFO))["status"], "absent")
        self.assertIn("note", memory.mem_info(info_table([(3, 0, 0, 0)], mode=4), 0))
        self.assertEqual(memory.mem_info(info_table([(3, 0, 0, 0)], esz=22, hs=7), 0)["status"], "decoded")

class ClockTable(unittest.TestCase):
    def test_version_11(self):
        s = memory.mem_clock(STD_CLOCK, 0)
        self.assertEqual((s["status"], s["header"]["strap_entry_count"], len(s["entries"])), ("decoded", 4, 2))
        e = s["entries"][1]
        self.assertEqual((e["min_mhz"], e["max_mhz"], [x["timing_index"] for x in e["straps"]]), (406, 3505, [4, 5, 6, 0xff]))
        self.assertEqual(e["config0"], {"read_settings0": 0x123, "write_settings0": 0x45, "read_settings1": 0x11})
        self.assertEqual((e["config1"]["read_settings0"], e["config1"]["timing_settings0"]), (1, 0xab))
        st = e["straps"][0]
        self.assertEqual((st["alignment_mode_pin"], st["mrs7_gddr5"], st["gddr5x_internal_vrefc"]), (1, 1, 1))
    def test_header_names_and_script_pointer(self):
        t = bytearray(clock11([(0, 1, [1])], ss=26, hs=26, bs=20))
        t[6:16] = bytes([0x03, 0x14, 0x78, 0x56, 0x34, 0x12, 0x0a, 0x00, 0x05, 0x00])
        t[26 + 4:26 + 8] = bytes([0x44, 0x33, 0x22, 0x11])
        s = memory.mem_clock(bytes(t), 0)
        h = s["header"]
        self.assertEqual((h["flags"], h["fbvdd_settle_time"], h["cfg_power_value"], h["fbvddq_high"], h["fbvddq_low"]), (3, 20, 0x12345678, 10, 5))
        self.assertEqual((h["unknown"], s["entries"][0]["script_ptr"]), ([], 0x11223344))
    def test_frequency_bits_and_unused(self):
        s = memory.mem_clock(clock11([(0x4000 | 100, 0, [1])]), 0)
        e = s["entries"][0]
        self.assertEqual((e["min_mhz"], e["frequency_high_bits"], e["unused"]), (100, [1, 0], True))
    def test_version_10(self):
        s = memory.mem_clock(clock10([(0, 800, [7, 0xff])]), 0)
        st = s["entries"][0]["straps"]
        self.assertEqual((s["status"], st[0]["timing_index"], st[0]["max_mhz_delta"], st[1]["timing_index"]), ("decoded", 7, -2, 0xff))
        self.assertEqual(memory.mem_clock(clock10([(0, 800, [7])], hs=12), 0)["status"], "decoded")
    def test_unusual_sizes(self):
        self.assertEqual(memory.mem_clock(clock11([(0, 1, [1])], ss=26, hs=26, bs=20), 0)["status"], "decoded")  # Pascal / Volta
        self.assertEqual(memory.mem_clock(clock11([(0, 1, [1])], ss=52, hs=28, bs=24), 0)["status"], "decoded")
        for kw in ({"hs": 17}, {"bs": 18}, {"ss": 7}, {"hs": 0x19}):
            self.assertEqual(memory.mem_clock(clock11([(0, 1, [1])], **kw), 0)["status"], "refused", kw)
        for kw in ({"hs": 9}, {"bs": 6}, {"ss": 8}):
            self.assertEqual(memory.mem_clock(clock10([(0, 1, [1])], **kw), 0)["status"], "refused", kw)
    def test_unsupported_and_truncated(self):
        self.assertEqual(memory.mem_clock(b"\x12" + STD_CLOCK[1:], 0)["status"], "unsupported")
        self.assertEqual(memory.mem_clock(STD_CLOCK[:-1], 0)["status"], "truncated")
        self.assertEqual(len(memory.mem_clock(STD_CLOCK[:-1], 0)["entries"]), 1)
        self.assertEqual(memory.mem_clock(STD_CLOCK[:10], 0)["status"], "truncated")

class TweakTable(unittest.TestCase):
    def test_version_20_kepler_shape(self):
        s = memory.mem_tweak(tweak20(3), 0)
        self.assertEqual((s["status"], len(s["entries"]), s["header"]["envytools_count_byte3"]), ("decoded", 3, 12))
        e = s["entries"][2]
        self.assertEqual(e["config"][0], {"RC": 9, "RFC": 20, "RAS": 7, "RP": 4})
        self.assertEqual(e["config"][1], {"CL": 13, "WL": 5, "RD_RCD": 4, "WR_RCD": 3})
        n = e["named"]
        self.assertEqual((n["drive_strength"], n["voltage0"], n["voltage1"], n["voltage2"], n["R2P"], n["voltage3"], n["voltage4"]),
                         (2, 3, 5, 1, 17, 2, 6))
        self.assertNotIn("RDCRC", n)                                          # byte 0x33 is past a 0x33-byte entry
        self.assertIn([0x31, 1, 0x88], e["unknown"])                          # reserved bits 3 and 7 stay raw
    def test_count_is_byte_5_and_larger_entries(self):
        s = memory.mem_tweak(tweak20(14, bs=0x44, xs=12, xn=2), 0)
        self.assertEqual((s["status"], len(s["entries"])), ("decoded", 14))
        self.assertEqual(s["entries"][0]["named"]["TIMING22"], {"RFCSBA": 300, "RFCSBR": 77})
        self.assertEqual(s["entries"][0]["extended"], [[0, 1, 2], [1, 1, 2]])  # low 24 bits of the first dword
        self.assertEqual(memory.mem_tweak(tweak20(1, bs=0x4a), 0)["status"], "decoded")   # Volta: 74 bytes
        self.assertEqual(memory.mem_tweak(tweak20(1, bs=0x40), 0)["entries"][0]["named"]["TIMING22"]["RFCSBA"], 300)
    def test_refused(self):
        self.assertEqual(memory.mem_tweak(tweak20(1, bs=0x34), 0)["status"], "refused")
        self.assertEqual(memory.mem_tweak(tweak20(1, xs=8, xn=1), 0)["status"], "refused")
        self.assertEqual(memory.mem_tweak(bytes([0x20, 5, 0x33, 12, 0, 1]) + bytes(0x33), 0)["status"], "refused")
        self.assertEqual(memory.mem_tweak(tweak10(1, es=21), 0)["status"], "refused")
        self.assertEqual(memory.mem_tweak(b"\x30" + tweak10(1)[1:], 0)["status"], "unsupported")
        self.assertEqual(memory.mem_tweak(tweak20(2)[:-1], 0)["status"], "truncated")
    def test_version_10_names(self):
        s = memory.mem_tweak(tweak10(2), 0)
        n = s["entries"][1]["named"]
        self.assertEqual((n["WR"], n["CL"], n["RFC"], n["CWL"], n["ODT"]), (0, 2, 5, 0x13, 3))
        self.assertIn([0x0e, 1, 0xf8], s["entries"][1]["unknown"])

class Image(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
    def tearDown(self):
        self.tmp.cleanup()
    def put(self, data):
        p = os.path.join(self.tmp.name, "m.rom")
        with open(p, "wb") as f: f.write(data)
        return p
    def mem(self, **kw):
        return inventory.describe_bytes(image(**kw))["decoded"]["memory"]

    def test_full_section_and_configurations(self):
        m = self.mem(info=STD_INFO, clock=STD_CLOCK, tweak=tweak20(8))
        self.assertEqual({k: m[k]["status"] for k in ("token", "strap_xlat", "info", "clock", "tweak", "train", "train_pattern", "partition")},
                         dict.fromkeys(("token", "strap_xlat", "info", "clock", "tweak", "train", "train_pattern", "partition"), "decoded"))
        self.assertEqual(m["train"]["header"]["training_clock_mhz"], 1250)
        self.assertEqual(m["train"]["entries"][1]["pattern_by_strap"], [1, 1, 1, 1])
        self.assertEqual((m["train_pattern"]["entries"][1]["mode"], m["train_pattern"]["entries"][1]["bits"]), (2, 2))
        c = m["configurations"]
        self.assertEqual((c["source"], c["types"], c["mixed_types"]), ("Memory Information Table", ["DDR3", "GDDR5"], True))
        by = {r["ramcfg_index"]: r for r in c["configurations"]}
        self.assertEqual(sorted(by), [0, 1, 3, 18])
        self.assertEqual((by[1]["straps"], by[1]["types"]), ([1, 2], ["DDR3", "GDDR5"]))
        self.assertEqual([p["timing_index"] for p in by[1]["per_frequency"]], [2, 5])
        self.assertEqual([p["timing_index"] for p in by[3]["per_frequency"]], [None, None])   # 0xff: no tweak entry
        self.assertEqual((c["distinct_indices"], c["distinct_signatures"]), (4, 4))
        self.assertIn("strap index 18", by[18]["per_frequency"][0]["note"])
        self.assertNotIn("selected", json.dumps(m))                           # nothing is selected without a strap

    def test_select_by_strap(self):
        m = self.mem(info=STD_INFO, clock=STD_CLOCK, tweak=tweak20(8))
        s = memory.select(m, 2)
        self.assertEqual((s["label"], s["rule"], s["ramcfg_index"]), ("selected for strap 2 given by the user",
                                                                       "Memory Information Table group", 1))
        self.assertEqual([r["ramcfg"]["timing_index"] for r in s["per_frequency"]], [2, 5])
        self.assertEqual(s["per_frequency"][1]["timing"]["config"][1]["CL"], 16)
        self.assertEqual(memory.select(m, 3)["ramcfg_index"], None)           # type 0xf: stock skips it
        self.assertEqual(memory.select(m, 3)["nouveau_index"], 0)             # nouveau does not
        s20 = memory.select(m, 20)
        self.assertEqual((s20["ramcfg_index"], [e["slot"] for e in s20["info_entries"]]), (18, [0]))
        self.assertTrue(s20["nouveau_differs"])
        s4 = memory.select(m, 4)                                                # strap 4 (4-bit) only in slot 1
        self.assertEqual((s4["ramcfg_index"], s4["info_entries"][0]["slot"]), (3, 1))
        self.assertEqual(memory.select(m, 9)["rule"], "no Memory Information Table entry for this strap")
        m4 = self.mem(info=info_table([(6, 0, 0, 0), (6, 1, 1, 0)], esz=8, mode=4, hs=7), clock=STD_CLOCK)
        s4 = memory.select(m4, 1)
        self.assertEqual((s4["ramcfg_index"], s4["nouveau_index"]), (None, 1))
        self.assertIn("selection mode 4", s4["rule"])
        self.assertIn("0x205e4", s4["rule"])
        for mode, word in ((2, "refuses the table (0x56)"), (6, "returns success and selects no entry")):
            mm = self.mem(info=info_table([(6, 0, 0, 0), (6, 1, 1, 0)], esz=8, mode=mode, hs=7), clock=STD_CLOCK)
            self.assertIn(word, memory.select(mm, 1)["rule"], mode)
            self.assertIn("modes 5..7 return success", mm["info"]["note"])
        self.assertIn("refuses", memory.select(self.mem(info=info_table([(3, 0, 0, 0)], mode=2), clock=STD_CLOCK), 0)["rule"])
        self.assertEqual(m4["configurations"]["types"], ["HBM2"])

    def test_hbm_identity_of_a_row(self):
        # type 6; maker = bits 15:12, density = 23:20, part = 26:24 and 19:16; second dword: stack height 24, mask 31:25
        rows = struct.pack("<4I", 0x02421666, 0xe7000000, 0x00000003, 0xffffffff)
        e = memory.mem_info(bytes([0x10, 5, 8, 2, 4]) + rows, 0)["entries"]
        self.assertEqual(e[0]["hbm"], {"manufacturer": 1, "density": 4, "part": 0x22, "stack_height": 1, "part_mask": 0x73})
        self.assertNotIn("hbm", e[1])                                         # GDDR5

    def test_row_selects_by_entry_index_in_mode_4(self):
        # entry 2 has strap 5 and group 1: index, strap and group differ, so only the index can find it
        entries = [(6, 0, 0, 0), (0xf, 1, 2, 0), (6, 5, 1, 0)]
        m4 = self.mem(info=info_table(entries, esz=8, mode=4, hs=7), clock=STD_CLOCK)
        s = memory.select(m4, row=2)
        self.assertEqual((s["ramcfg_index"], s["row"], [e["index"] for e in s["info_entries"]]), (1, 2, [2]))
        self.assertNotIn("strap", s)
        self.assertEqual(s["per_frequency"][0]["entry"], 0)
        for row, word in ((1, "marked unused"), (5, "absent")):
            self.assertEqual(memory.select(m4, row=row)["ramcfg_index"], None)
            self.assertIn(word, memory.select(m4, row=row)["rule"])
        m0 = self.mem(info=info_table(entries, esz=8, hs=7), clock=STD_CLOCK)
        self.assertEqual(memory.select(m0, row=2)["ramcfg_index"], None)
        self.assertEqual(memory.select(m0, 5)["ramcfg_index"], 1)

    def test_two_entries_for_one_strap_and_slot(self):
        info = lambda second: self.mem(info=info_table([(3, 1, 1, 0), (3, 1, second, 0)]), clock=STD_CLOCK)
        self.assertEqual(memory.select(info(1), 1)["ramcfg_index"], 1)
        s = memory.select(info(2), 1)
        self.assertEqual(s["ramcfg_index"], None)
        self.assertIn("entries 0, 1", s["rule"])

    def test_xlat_fallback_and_version_1(self):
        m = self.mem(info=None, clock=STD_CLOCK, xlat=bytes([3, 2, 1, 0] * 4))
        self.assertEqual(m["configurations"]["source"], "strap translation table")
        self.assertEqual((memory.select(m, 1)["ramcfg_index"], memory.select(m, 1)["rule"]), (2, "strap translation table"))
        self.assertEqual(memory.select(m, 17)["ramcfg_index"], None)
        m1 = self.mem(mver=1, msize=13, clock=STD_CLOCK, xlat=bytes([1] * 16))
        self.assertEqual((m1["token"]["version"], m1["token"]["fields"]["strap_xlat_table_ptr"]), (1, XLAT))
        self.assertEqual(memory.select(m1, 5)["ramcfg_index"], 1)
        m0 = self.mem(info=None, xlat=None, clock=STD_CLOCK)
        self.assertEqual((m0["configurations"]["distinct_indices"], memory.select(m0, 2)["ramcfg_index"]), (4, 2))
        big = self.mem(info=None, clock=STD_CLOCK, xlat=bytes([9] * 16), count=7)
        self.assertEqual(big["strap_xlat"]["above_count"], list(range(16)))
        self.assertIn("above the strap data count", memory.select(big, 0)["note"])

    def test_profile_strap_option(self):
        p = self.put(image(info=STD_INFO, clock=STD_CLOCK, tweak=tweak20(8)))
        self.assertNotIn("memory_selected", profile.build(p))
        self.assertEqual(profile.build(p, strap=1)["memory_selected"]["ramcfg_index"], 1)
        run = lambda *a: subprocess.run([sys.executable, "-m", "vbioslab", "profile", p, *a], cwd=ROOT, capture_output=True, text=True)
        out = run().stdout
        self.assertIn("available configurations (Memory Information Table)", out)
        self.assertNotIn("selected for strap", out)
        self.assertIn("selected for strap 1 given by the user", run("--strap", "1").stdout)
        self.assertEqual(run("--strap", "32").returncode, 2)
        txt = "\n".join(profile.text(profile.build(p, strap=20)))
        self.assertIn("nouveau's rule", txt)
        cites = {c["key"] for c in profile.build(p)["citations"]}
        self.assertTrue({"mem-info", "mem-clock", "mem-tweak", "mem-strap", "mem-config"} <= cites)

    def test_kepler_and_evidence_keys(self):
        r = inventory.describe_bytes(image(info=STD_INFO, clock=STD_CLOCK, tweak=tweak20(8), kepler=True))
        self.assertIn("r470-memory", r["decoded"]["memory"]["evidence"])
        keys = set()
        def walk(x):
            if isinstance(x, dict):
                keys.update(x.get("evidence", [])); [walk(v) for v in x.values()]
            elif isinstance(x, list):
                [walk(v) for v in x]
        walk(r["decoded"]["memory"])
        self.assertTrue(keys <= set(evidence.CITES))

    def test_pointers_outside_the_file(self):
        m = self.mem(info=STD_INFO, clock=STD_CLOCK, tweak=tweak20(8),
                     extra={0x1ffe: b"\x10", synth.M_ + 3: struct.pack("<H", 0x1ffe), synth.P + 8: struct.pack("<I", 0x7fff0000)})
        self.assertEqual((m["info"]["status"], m["tweak"]["status"]), ("truncated", "absent"))

    def test_truncation_and_mutation_never_raise(self):
        img = image(info=STD_INFO, clock=STD_CLOCK, tweak=tweak20(8, bs=0x44, xn=1))
        for cut in range(0x1000, 0x1800, 7):
            m = inventory.describe_bytes(img[:cut])["decoded"]["memory"]
            self.assertIn(m["status"], ("decoded", "absent"))
        rnd = random.Random(5)
        for _ in range(150):
            b = bytearray(img)
            for _ in range(6):
                b[rnd.randrange(0x1000, 0x1800)] = rnd.randrange(256)
            m = inventory.describe_bytes(bytes(b))["decoded"]["memory"]
            memory.select(m, rnd.randrange(32)); memory.text(m, memory.select(m, 1))

if __name__ == "__main__":
    unittest.main()
