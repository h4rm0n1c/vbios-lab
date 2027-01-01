"""0.9.8: answers of 0.9.7 that were wrong. Expected values come from the stock driver 580.178.04, executed offline on the
VBIOS of an EVGA GTX 750 Ti (instruction addresses in evidence.py), or from the bytes of the entry."""
import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import bit, mcp_server, objvbios, power, synth  # noqa: E402


def sensors(*entries, device=0x4e):
    """An image with a Power Sensors 0x20 table at 0x200 and a DCB whose I2C device 0 has the type `device`."""
    b = bytearray(0x400)
    struct.pack_into("<H", b, 0x36, 0x100)
    struct.pack_into("<I", b, 0x106, power.display.DCB_SIG)
    struct.pack_into("<H", b, 0x112, 0x180)
    b[0x180:0x188] = bytes([0x40, 4, 1, 4, device, 0x80, 0, 0])
    b[0x200:0x204] = bytes([0x20, 4, 21, len(entries)])
    for i, e in enumerate(entries):
        b[0x204 + 21 * i:0x204 + 21 * i + len(e)] = e
    return power.power_sensors(bytes(b), 0x200, 0)["entries"]


class PowerSensorClasses(unittest.TestCase):
    BOARD = bytes.fromhex("0205000000140000003000000100000000000000 00".replace(" ", ""))   # entry 0 of the GTX 750 Ti

    def test_class_2_has_no_shunt_and_no_i2c_device(self):
        # 0.9.7: shunts 20 / 0 / 48 mOhm, config 256 and I2C device 5.
        row, = sensors(self.BOARD)
        self.assertEqual((row["class"], row["sensor_type_index"]), (2, 5))
        for name in ("shunt_raw", "shunt_mohm", "shunt_fx8_8", "config", "i2c_device_index", "device", "flag"):
            self.assertNotIn(name, row)
        # No byte is lost: 0.13.0 names bytes 1, 5, 11, 12, bit 0 of byte 2 and bits 7:4 of byte 9; the rest would be in `unknown`, if it were not zero.
        self.assertEqual((row["instance"], row["reports"], row["window_code"], row["mode"], row["leakage_equation"], row["scale_equation"]),
                         (0, "power", 20, 3, 0, 1))
        self.assertNotIn("unknown", row)
        other, = sensors(self.BOARD[:14] + b"\x07" + self.BOARD[15:])
        self.assertEqual(other["unknown"], [[14, 1, 7]])

    def test_class_3_and_class_0(self):
        three, none = sensors(bytes([3, 1, 0, 0, 0, 5, 0, 5, 0]), bytes(21))
        self.assertNotIn("shunt_mohm", three); self.assertNotIn("shunt_mohm", none)
        self.assertTrue(none["skipped_by_stock"])

    def test_ina219_has_one_shunt_and_the_config_after_it(self):
        # The entry of 51 images. 0.9.7: shunts 5 / 3183 / 16384 mOhm, config 0 and "shunt above 100 mOhm".
        row, = sensors(bytes([1, 0, 0, 0, 0]) + struct.pack("<HHH", 5, 0x0c6f, 0x4000), device=0x4c)
        self.assertEqual((row["shunt_mohm"], row["config"]), ([5], 0x0c6f))
        self.assertNotIn("flag", row)
        self.assertEqual(row["calibration"], 0x4000); self.assertNotIn("unknown", row)

    def test_ina3221_is_as_before(self):
        row, = sensors(bytes([1, 0, 1, 0, 0]) + struct.pack("<HHHH", 0x500, 0x500, 0x200, 0x7407))
        self.assertEqual((row["shunt_mohm"], row["config"]), ([5.0, 5.0, 2.0], 0x7407))

    def test_an_unknown_device_gets_no_shunts(self):
        row, = sensors(bytes([1, 0, 0, 0, 0]) + struct.pack("<HHH", 20000, 0, 0), device=0x4b)
        self.assertNotIn("shunt_mohm", row); self.assertIn("note", row)


class BitCVersion1(unittest.TestCase):
    TOKEN = struct.pack("<IIHHHH", 0, 0, 0x5139, 0x9c4e, 0, 0x913d)       # the token of the GTX 750 Ti

    def test_names(self):
        f = bit.tok_C(1, self.TOKEN)["fields"]
        self.assertEqual((f["pll_info_ptr"], f["noise_aware_pll_table_ptr"]), (0x5139, 0x913d))
        self.assertNotIn("fifo_table_ptr", f)
        self.assertNotIn("noise_aware_pll_table_ptr", bit.tok_C(1, self.TOKEN[:14])["fields"])

    def test_the_stock_fields_hold_what_the_parser_stored(self):
        # Recorded run: 0x5139 went to OBJVBIOS+0x36c (0x63d2419) and 0x913d to +0x370 (0x63d2427).
        stored = {}
        for r in objvbios.MAP:
            if (r["token"], r["version"], r["format"]) == ("C", 1, "2d4w") and r["objvbios_offset"]:
                stored[int(r["objvbios_offset"], 16)] = int.from_bytes(self.TOKEN[r["payload_offset"]:][:r["width"]], "little")
        self.assertEqual(stored, {0x39c: 0, 0x36c: 0x5139, 0x370: 0x913d})

    def test_each_word_of_the_token_has_a_row(self):
        for fmt, size in (("2d3w", 14), ("2d4w", 16)):
            rows = [r for r in objvbios.MAP if (r["token"], r["version"], r["format"]) == ("C", 1, fmt)]
            self.assertEqual([r["payload_offset"] for r in rows], [0, 4, 8, 10, 12, 14][:len(rows)])
            self.assertEqual(rows[-1]["payload_offset"] + rows[-1]["width"], size)
            self.assertIsNone(rows[1]["objvbios_offset"])          # the clock script pointer: read, never stored


class Locate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "a.rom")
        b = bytearray(synth.build(kepler=True))
        d = mcp_server.vprofile.inventory.describe_bytes(bytes(b))
        p = next(t for t in d["bit"]["tokens"] if t["id"] == "P")
        # Free bytes behind the last table of 'P'.
        with open(cls.path, "wb") as f: f.write(b)
        cls.other = max(start + size for start, size, _ in mcp_server._extents(mcp_server.vprofile.build(cls.path)) if start < 0x8000) + 0x20
        struct.pack_into("<I", b, d["prefix_bytes"] + p["rel"] + 0x24, cls.other)
        with open(cls.path, "wb") as f: f.write(b)
        cls.sensors = d["decoded"]["power_sensors"]

    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()

    def test_a_table_without_a_decoder_is_named(self):
        # 0.9.7 gave a byte of such a table the name of the next lower table that has a decoder.
        r = mcp_server.t_locate(self.path, self.other + 4, "image")
        self.assertIn("0x24 (VENTURA)", r["nearest_table_below"]["name"]); self.assertEqual(r["nearest_table_below"]["distance"], "0x4")
        self.assertIsNone(r["in_table"])
        self.assertTrue(any("0x24" in x for x in mcp_server.t_locate(self.path, self.other, "image")["tables_at"]))

    def test_the_table_that_holds_an_address(self):
        h = self.sensors["header"]; size = h["header_size"] + h["entry_size"] * h["entry_count"]
        inside = mcp_server.t_locate(self.path, self.sensors["rel"] + size - 1, "image")["in_table"]
        self.assertEqual(inside, {"section": "power_sensors", "offset": hex(size - 1), "declared_size": size})
        after = mcp_server.t_locate(self.path, self.sensors["rel"] + size, "image")["in_table"]
        self.assertTrue(after is None or after["section"] != "power_sensors")


if __name__ == "__main__":
    unittest.main()
