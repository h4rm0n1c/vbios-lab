"""0.9.8 board tables. The bytes are those of an EVGA GTX 750 Ti. Expected values come from the stock driver 580.178.04
that was executed offline on this VBIOS, or from a recorded start of the board (stated at each test), not from the decoder."""
import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import bit, boardext as X, mcp_server  # noqa: E402

H = bytes.fromhex
COOLER = H("10041a01 01001e4bff020010000009580f0200000000850b8813004b0000")
POLICY = H("10042101 010000c8004200beff232b0a01000280001e304b00a0054c04200a5b06400b6810")
TEST = H("1004050100000a1027")
DIDT = H("10040505 900f0080 00000000 00000000 900f00fc 00000000 7af3ee0f 11111111 11499224 49000000 00000000")
NAPLL = H("100b0703010752d8270505 0001003b0f2403 10000000000000 10000000000000")
FIELDS = H("100307 00c600 048200 05a200 076005 084008 09600d 0a4010")
REGISTERS = H("100d05") + b"".join(H("34") + struct.pack("<III", r, 0, 0) for r in (0x101000, 0x214a8, 0x214a0, 0x212d4, 0x214a4))


class StockValues(unittest.TestCase):
    def test_didt_gives_the_recorded_register_writes(self):
        # The first writes of the recorded start: control 0x419ed8, then the data words in 0x419ee0, then the next unit.
        s = X.didt(DIDT, 0, "Maxwell1")
        writes = [(w["control_register"], w["control"]) for w in s["writes"]]
        self.assertEqual(writes, [("0x419ed8", 0x80000f90), ("0x419ad0", 0), ("0x419ae0", 0), ("0x419af0", 0xfc000f90), ("0x419af8", 0)])
        self.assertEqual([w["data_register"] for w in s["writes"]], ["0x419ee0", "0x419ad4", "0x419ae4", "0x419af4", "0x419afc"])
        self.assertEqual(s["data"], [0x0feef37a, 0x11111111, 0x24924911, 0x49, 0])
        self.assertNotIn("writes", X.didt(DIDT, 0, "Maxwell2"))             # the register list is that of GM107
        self.assertEqual(mcp_server._declared_size(s["header"]), len(DIDT))

    def test_didt_counts_words_not_entries(self):
        self.assertEqual(X.didt(b"\x10\x04\x06\x05" + bytes(48), 0)["status"], "refused")
        s = X.didt(b"\x20\x04\x09\x03" + struct.pack("<BII", 1, 2, 3) + bytes(9) + struct.pack("<BII", 4, 5, 6), 0)
        self.assertEqual([(e["index"], e["type"], e["dword1"], e["dword5"]) for e in s["entries"]], [(0, 1, 2, 3), (2, 4, 5, 6)])
        self.assertEqual(X.didt(b"\x20\x04\x08\x01" + bytes(9), 0)["status"], "refused")

    def test_fan_cooler(self):
        # Stock stored 0x4ccd (0.30) and 0xc000 (0.75) for the duty limits and 0x20f58 for the PWM frequency.
        e, = X.fan_cooler(COOLER, 0)["entries"]
        self.assertEqual([round(e[k] * 65536 / 100) for k in ("duty_min_percent", "duty_max_percent", "max_fan_duty_percent")],
                         [0x4ccd, 0xc000, 0xc000])
        self.assertEqual((e["pwm_frequency_hz"], e["max_fan_hold_ms"], e["tach_gpio_function"], e["pwm_gpio_function"]),
                         (0x20f58, 0x1388, None, 9))

    def test_a_short_cooler_entry_has_no_max_fan_duty(self):
        s = X.fan_cooler(H("10041601") + COOLER[4:26], 0)
        self.assertNotIn("max_fan_duty_percent", s["entries"][0]); self.assertEqual(s["entries"][0]["max_fan_hold_ms"], 5000)
        self.assertEqual(X.fan_cooler(H("10041501") + bytes(26), 0)["status"], "refused")
        self.assertTrue(X.fan_cooler(COOLER[:4] + bytes(26), 0)["entries"][0]["skipped_by_stock"])

    def test_fan_policy(self):
        # Stock stored the temperatures as 1/256 degC: 0x2d00, 0x5100, 0x5a00.
        e, = X.fan_policy(POLICY, 0)["entries"]
        self.assertEqual([p["temp_c"] * 256 for p in e["curve"]], [0x2d00, 0x5100, 0x5a00])
        self.assertEqual([p["rpm"] for p in e["curve"]], [0x44c, 0x65b, 0x1068])
        self.assertEqual([p["duty_percent"] for p in e["curve"]], [30, 48, 75])
        self.assertEqual((e["sampling_ms"], e["cooler_index"], e["controls"]), (200, 0, "duty"))
        self.assertNotIn("thermal_channel_index", e)

    def test_fan_policy_with_the_channel_byte(self):
        row = POLICY[4:] + bytes(53 - 33)
        for last, want in ((0, 0), (0xff, None)):
            e, = X.fan_policy(H("10053601ff") + row + bytes([last]), 0)["entries"]
            self.assertEqual(e["thermal_channel_index"], want); self.assertEqual(e["curve"][0]["temp_c"], 45)

    def test_fan_filter_and_stop(self):
        # A GTX 970 row with a fan that stops: 38 and 59 degrees, 13 W and 60 W, power channel 2
        row = bytearray(54); row[:5] = H("01070064 00".replace(" ", ""))
        struct.pack_into("<3H2B2H", row, 5, 98, 65438, 11043, 10, 1, 640, 160)
        struct.pack_into("<2H2I2HI", row, 33, 1216, 1888, 13000, 60000, 184, 5000, 2)
        e, = X.fan_policy(H("10053601ff") + bytes(row), 0)["entries"]
        f = e["filter"]
        self.assertEqual((f["slow_gain_min"] + f["slow_gain_max"], f["slow_gain_exponent"], f["slow_every_samples"], f["width_cooling_c"], f["width_heating_c"]), (1.0, 10, 1, 20, 5))
        self.assertEqual(e["fan_stop"], {"on_by_default": True, "stop_below_c": 38, "start_from_c": 59, "stop_below_mw": 13000, "start_from_mw": 60000, "power_filter_gain": 184 / 4096,
                                         "minimum_run_ms": 5000, "power_channel_index": 2})
        self.assertEqual((e["controls"], e["unknown"]), ("speed", [[20, 1, 0]]))
        row[1] = 1                                                        # the board cannot stop its fan: the values have no effect
        e, = X.fan_policy(H("10053601ff") + bytes(row), 0)["entries"]
        self.assertIsNone(e["fan_stop"]); self.assertIn([33, 2, 1216], e["unknown"])

    def test_speed_loop(self):
        e, = X.fan_cooler(COOLER, 0)["entries"]
        two = bytearray(COOLER); two[4] = 2; two[4 + 22] = 5
        f, = X.fan_cooler(bytes(two), 0)["entries"]
        self.assertEqual((e["pwm_scale"], e["pwm_offset"], f["max_duty_drop_percent"]), (1.0, 0, 5))
        self.assertAlmostEqual(f["speed_gain"], int.from_bytes(COOLER[22:24], "little") / 65536)
        self.assertEqual(f["tach_pulses_per_revolution"], COOLER[9])

    def test_fan_test(self):
        e, = X.fan_test(TEST, 0)["entries"]
        self.assertEqual((e["type"], e["skipped_by_stock"], e["duty_percent"], e["unknown"]), (0, True, 10, [[3, 2, 0x2710]]))
        s = X.fan_test(b"\x15" + TEST[1:], 0)                                     # _nv000201rm checks byte 0 & 0xf0 only
        self.assertEqual((s["status"], s["version"]), ("decoded", 0x15))
        self.assertEqual(X.fan_test(b"\x20" + TEST[1:], 0)["status"], "unsupported")

    def test_memory_clock_by_strap(self):
        # _nv013033rm: 15 - selector is the P-state, byte 1 & 0xf must be 3, the value is & 0x3fff.
        t = H("100602020401") + H("0d03") + struct.pack("<4H", 0x4000 | 2505, 0, 900, 0x3fff)
        s = X.pstate_memory_clock(t, 0); e, = s["entries"]
        self.assertEqual((e["pstate"], e["used_by_stock"], e["mhz_by_strap"], e["bits14_15_by_strap"]),
                         (2, True, [2505, 0, 900, 0x3fff], [1, 0, 0, 0]))
        self.assertEqual(mcp_server._declared_size(s["header"]), len(t))
        self.assertEqual([list(X.pstate_of(x)) for x in (0xff, 0x10, 0x20)], [["not_used"], ["selector_0x10"], ["unknown_selector"]])
        t = H("100604020201") + H("0d03") + struct.pack("<3H", 111, 222, 333)       # header 4, value 2: stock reads entry + (strap + 1) x 2
        self.assertEqual(X.pstate_memory_clock(t, 0)["entries"][0]["mhz_by_strap"], [111, 222])
        self.assertEqual(X.pstate_memory_clock(H("10050202 0401") + bytes(20), 0)["status"], "refused")

    def test_noise_aware_pll(self):
        s = X.noise_aware_pll(NAPLL, 0)
        self.assertEqual([(e["clock_domain"], e["mhz_1"], e["mhz_3"], e.get("skipped_by_stock", False)) for e in s["entries"]],
                         [(0, 1, 3899, False), (16, 0, 0, True), (16, 0, 0, True)])
        t = b"\x20\x0b\x09\x01" + bytes(7) + struct.pack("<BII", 8, 0xfffffd4b, 7)
        e = X.noise_aware_pll(t, 0)["entries"][0]
        self.assertEqual((e["pll_id"], e["scale_slope"], e["scale_offset"]), (8, -693, 7))
        self.assertEqual(X.noise_aware_pll(b"\x30" + NAPLL[1:], 0)["status"], "unsupported")

    def test_virtual_straps(self):
        # The memory strap of this board is in bits 5:2 of 0x101000 (nouveau nvbios_ramcfg_strap reads the same bits).
        b = bytes(16) + FIELDS + REGISTERS
        V = bit.tok_V(1, struct.pack("<3H", 16, 16 + len(FIELDS), 0))
        s = X.virtual_straps(b, 0, (0, 0), V)
        by = {f["id"]: f for f in s["fields"]}
        self.assertEqual((by[5]["name"], by[5]["register"], by[5]["low_bit"], by[5]["high_bit"]), ("memory strap", "0x101000", 2, 5))
        self.assertEqual((by[0]["name"], by[0]["low_bit"], by[0]["high_bit"]), ("crystal frequency", 6, 6))
        self.assertEqual((by[10]["register"], by[10]["high_bit"]), ("0x0214a4", 2))
        self.assertEqual({r["access_bits"] for r in s["registers"]}, {32})
        self.assertEqual(X.virtual_straps(b, 0, (0, 0), None)["status"], "absent")

    def test_a_register_behind_an_index(self):
        reg = H("100d01") + b"\xa0" + struct.pack("<III", 0x3d5, 0x3d4, 0x8a)      # _nv000919rm kind 5: index 0x3d4, data 0x3d5
        b = H("100301000004") + reg
        s = X.virtual_straps(b, 0, (0, 0), {"status": "decoded", "fields": {"strap_field_table_ptr": 0, "strap_register_table_ptr": 6, "strap_translation_table_ptr": 0}})
        self.assertEqual(s["status"], "absent")                                    # a zero pointer is no table
        s = X.virtual_straps(b"\0" + b, 0, (0, 0), {"status": "decoded", "fields": {"strap_field_table_ptr": 1, "strap_register_table_ptr": 7, "strap_translation_table_ptr": 0}})
        self.assertEqual((s["registers"][0]["index_register"], s["registers"][0]["index_value"], s["registers"][0]["access_bits"]), ("0x0003d4", 0x8a, 8))
        self.assertTrue(s["fields"][0]["register_index_out_of_range"])             # bits 15:10 = 1, one register only

    def test_dp_info(self):
        # Layout of the board: 9-byte header, output pointers, two sets of 40 rows. Stock stored row 1 as 0, 0x1c, 0x0c, 0x33.
        head = H("40090201130204280c") + struct.pack("<H", 0x300)
        rows = bytearray(2 * 40 * 4); rows[0:8] = H("00160022001c0c33"); rows[160:164] = H("01020304")
        out = struct.pack("<HHB6HBB", 6, 0xf41, 2, 0x5a79, 0x5b83, 0x5c76, 0x5da0, 0x5d8f, 0x5bc5, 1, 0xff)
        b = bytes(16) + head + rows; b += bytes(0x300 - len(b)) + out
        s = X.dp_info(b, 0, (0, 0), bit.tok_d(1, struct.pack("<H", 16)))
        self.assertEqual(s["level_sets"][0][1], [0, 0x1c, 0x0c, 0x33]); self.assertEqual(s["level_sets"][1][0], [1, 2, 3, 4])
        o, = s["outputs"]
        self.assertEqual((o["type"], o["mask"], o["link_compare_ptr"], o["level_set"]), (6, 0xf41, 0x5c76, 1))
        self.assertEqual(o["scripts"], ["0x5a79", "0x5b83", "0x5da0", "0x5d8f", "0x5bc5"])
        self.assertEqual(mcp_server._declared_size(s["header"]), len(head) + len(rows))
        self.assertEqual(X.dp_info(b[:-1], 0, (0, 0), bit.tok_d(1, struct.pack("<H", 16)))["status"], "truncated")


class Names(unittest.TestCase):
    def test_the_pointers_left_the_unnamed_list(self):
        d = bytearray(0x68)
        for o in (0x24, 0x54, 0x58, 0x5c, 0x60, 0x64): struct.pack_into("<I", d, o, 0x1000 + o)
        s = bit.tok_P(2, bytes(d))
        self.assertEqual((s["fields"]["pstate_memory_clock_table_ptr"], s["fields"]["fan_cooler_table_ptr"], s["fields"]["fan_policy_table_ptr"],
                          s["fields"]["didt_table_ptr"], s["fields"]["fan_test_table_ptr"]), (0x1054, 0x1058, 0x105c, 0x1060, 0x1064))
        self.assertEqual(s["public_pointers"]["0x24"], 0x1024); self.assertNotIn("0x60", s["public_pointers"])


class CutTables(unittest.TestCase):
    def test_a_cut_table_never_decodes_and_never_raises(self):
        for fn, t in ((X.fan_cooler, COOLER), (X.fan_policy, POLICY), (X.fan_test, TEST), (X.didt, DIDT), (X.noise_aware_pll, NAPLL),
                      (X.pstate_memory_clock, H("1006020204010d03") + bytes(8))):
            self.assertEqual(fn(t, 0)["status"], "decoded")
            for n in range(len(t)):
                self.assertNotEqual(fn(t[:n], 0)["status"], "decoded", (fn.__name__, n))


if __name__ == "__main__":
    unittest.main()
