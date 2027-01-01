"""0.9.8: units and meanings of raw values. The bytes are those of the EVGA GTX 750 Ti image; the rules are those of the stock
driver 580.178.04 (functions in evidence.py). The raw values keep their old names."""
import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import bit, evidence, memory, perf, power, pwrtables, tables, therm  # noqa: E402

H = bytes.fromhex


class Thermal(unittest.TestCase):
    def test_adjustment(self):
        s = therm.thermal_adjustment(H("1004050201000100090000010000"), 0)
        self.assertEqual([(e["scale"], e["offset_c"], e["word3"]) for e in s["entries"]], [(1.0, 9.0, 0x900), (1.0, 0.0, 0)])

    def test_policy(self):
        s = therm.thermal_policy(H("10061c0400ff" "0100000a8007e00b640012a0ffff007d60002000feff3eff00000000"
                                   "0100e00be00be00b64001220ffff007d20002000feff3eff00000000") + bytes(56), 0)
        e = s["entries"][0]
        self.assertEqual((e["limit_min_c"], e["limit_rated_c"], e["limit_max_c"], e["sampling_ms"]), (60.0, 80.0, 95.0, 100))
        self.assertEqual(e["offsets_c"], [1000.0, 3.0, 1.0, -0.0625, -6.0625])
        # _nv013096rm keeps (word 2 + offset) * 8 in 1/256 degC
        self.assertEqual(list(e["thresholds_c"].values()), [1080.0, 83.0, 81.0, 79.9375, 73.9375])
        self.assertEqual((e["changes"], e["steps_down"], e["steps_up"], e["not_below_base_clock"]), ("vf_point", 2, 1, True))
        self.assertEqual(s["entries"][1]["not_below_base_clock"], False)


class Power(unittest.TestCase):
    def test_topology_channel(self):
        one = H("0101") + struct.pack("<IIiI", 12000000, 0xfe0, -1200, 0)
        s = pwrtables.power_topology(bytes([0x10, 6, 18, 2, 6, 0]) + one + H("0000") + struct.pack("<4I", 0, 0x1000, 0, 0), 0)
        a, b = s["channels"]
        self.assertEqual((a["fixed_voltage_uv"], a["power_slope"], a["power_offset_mw"]), (12000000, 0.9921875, -1200))
        self.assertEqual((a["kind"], a["rail_name"]), ("sensor", "OUTPUT_NVVDD"))
        self.assertNotIn("fixed_voltage_uv", b)                                       # type 0: stock skips it

    def test_leakage_type_3(self):
        s = pwrtables.power_leakage(H("1005150101" "030000000020f40e009f40000041036c0000000000"), 0)
        e, = s["entries"]
        self.assertEqual(e["reference"], {"voltage_uv": 980000, "value": 16543, "clock_mhz": 833, "target_clock_mhz": 108})

    def test_voltage_table_settle_time(self):
        t = H("501d04080303882a11ffc0270900804f1200c0270901c02709000080 00".replace(" ", ""))
        s = power.vdt50(t, 0)
        self.assertEqual((s["header"]["settle_us"], s["fields"]["pwm_duty_step"]), (128, 1))
        short = bytearray(t); short[1] = 27                                            # stock: byte 5 * 64
        self.assertEqual(power.vdt50(bytes(short), 0)["header"]["settle_us"], 192)


class Clocks(unittest.TestCase):
    def test_cstep_steps(self):
        t = bytes([0x10, 6, 4, 0, 5, 2]) + struct.pack("<HBBB", 628, 26, 1, 18) + struct.pack("<HBBB", 540, 1, 0xfe, 18)
        s = perf.cstep(t, 0)
        self.assertEqual([(e["step_code"], e["step_flags"]) for e in s["entries"]], [(26, 1), (1, 2)])
        self.assertIn("GPC2CLK", s["note"])

    def test_cstep_offset_pairs(self):
        # Index records of a GTX 750 Ti image: key, first and last step, lowest and highest offset; header +6 bit 0 says that the pairs count.
        rows = struct.pack("<HBBhh", 0xe0, 0, 0, 0, 0) + struct.pack("<HBBhh", 0x1e0, 1, 1, -2000, 2000)
        step = struct.pack("<HBBB", 628, 26, 1, 18)
        of = lambda head, r=rows, n=8: [x.get("offset_mhz") for x in perf.cstep(bytes([0x10, len(head) + 6, n, 2, 5, 1]) + head + r + step, 0)["index"]]
        self.assertEqual(of(b"\1"), [[0, 0], [-2000, 2000]])
        self.assertEqual((of(b"\0"), of(b""), of(b"\1", rows[:4] + rows[8:12], 4)), ([None] * 2,) * 3)

    def test_pstate_memory_offset_pair(self):
        # Entry byte 13 bit 4: the words at +28 and +30 are the pair. An entry shorter than 32 bytes has none, and stock then reads 0.
        def of(size, flag, pair=(100, 250)):
            e = bytearray(size); e[0] = 15; e[13] = flag
            if size >= 32:
                e[28:32] = struct.pack("<HH", *pair)
            return tables.pstate40(bytes([0x40, 6, size, 4, 1, 1]) + bytes(e) + bytes(4), 0)["entries"][0].get("memory_offset_mhz")
        self.assertEqual((of(32, 0x10), of(26, 0x10), of(32, 0), of(26, 0xef)), ([100, 250], [0, 0], None, None))

    def test_notebook_bit(self):
        d = bytearray(70); d[5] = 0x10
        self.assertEqual([bit.tok_i(2, bytes(x))["fields"]["notebook"] for x in (d, bytes(70))], [True, False])

    def test_voltage_map_header(self):
        def head(override, third=2):
            return bytes([0x20, 13, 34, 0, 1]) + struct.pack("<HBBBHB", 200, 1, 0, 3, override, third)
        h = tables.vmap20(head(0), 0)["header"]
        self.assertEqual((h["limit_entries"], h["speedo_override"]), ([1, 0, 2], None))
        h = tables.vmap20(head(1500, 0xff), 0)["header"]
        self.assertEqual((h["limit_entries"], h["speedo_override"], h["word10"]), ([1, 0, None], 1500, 1500))


class Memory(unittest.TestCase):
    def test_script_list_and_index(self):
        # Header of the board: 21 bytes, scripts at 0x754d, 3 of them; base entry +17 = 3 (index 0) and 0x0a (index 2).
        t = H("111513000002004000000000000000004d75000003")
        base = lambda b17: struct.pack("<HHIBII", 0, 162, 0, 0, 0, 0) + bytes([b17, 0])
        t = t[:3] + bytes([11, 0, 2]) + t[6:] + base(3) + base(0x0a)
        s = memory.mem_clock(t, 0)
        self.assertEqual((s["header"]["script_list_ptr"], s["header"]["script_count"]), (0x754d, 3))
        self.assertEqual([e["script_index"] for e in s["entries"]], [0, 2])

    def test_short_header_has_the_pointer_in_the_entry(self):
        t = bytes([0x11, 16, 17, 11, 0, 1]) + bytes(10) + struct.pack("<HHIBII", 0, 162, 0xa906, 0, 0, 0)
        e, = memory.mem_clock(t, 0)["entries"]
        self.assertEqual(e["script_ptr"], 0xa906); self.assertNotIn("script_index", e)

    def test_bit_m_names(self):
        f = bit.tok_M(2, bytes([16]) + struct.pack("<HHIIH", 1, 2, 3, 4, 5))["fields"]
        self.assertEqual((f["train_table_ptr"], f["train_pattern_table_ptr"], f["partition_table_ptr"]), (3, 4, 5))


class Citations(unittest.TestCase):
    def test_the_new_keys_exist(self):
        for k in ("therm-units", "mhz-2x", "cstep-step", "vmap20-header", "vdt50-settle", "bit-M-public"):
            self.assertIn(k, evidence.CITES)


if __name__ == "__main__":
    unittest.main()
