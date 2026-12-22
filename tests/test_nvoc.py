import json
import os
import struct
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import nvoc  # noqa: E402
import stockhal  # noqa: E402


class NvOcStaticTests(unittest.TestCase):
    def test_spi_class_metadata(self):
        result = nvoc.class_info("0x824313")
        row = result["class"]
        self.assertEqual(row["name"], "Spi")
        self.assertEqual(row["gpu_offset"], "0x20f0")
        self.assertEqual(row["descriptor"], "_nv003265rm")
        self.assertEqual(row["constructor"], "_nv006401rm")
        self.assertEqual(row["parent"], "_nv002840rm")

    def test_class_can_be_queried_by_name(self):
        self.assertEqual(nvoc.class_info("Pmgr")["class"]["class_id"], "0x894574")

    def test_child_table_decoder_uses_sixteen_byte_records(self):
        raw = struct.pack("<IIQ", 0x824313, 1, 0x12345678) + struct.pack("<IIQ", 0x894574, 0, 0xabcdef)
        rows = nvoc.decode_child_table(raw, 2)
        self.assertEqual([(r["name"], r["instances"]) for r in rows], [("Spi", 1), ("Pmgr", 0)])
        with self.assertRaises(ValueError):
            nvoc.decode_child_table(raw, 3)

    def test_children_carry_gpu_offset_and_binders(self):
        record = {"children": [{"class_id": "0x6c1e56", "instances": 1}, {"class_id": "0x1", "instances": 1}]}
        out = nvoc._with_gpu_fields(record)["children"]
        self.assertEqual((out[0]["gpu_offset"], out[0]["hal_binders"]), ("0x2078", ["_nv006048rm"]))
        self.assertNotIn("gpu_offset", out[1])

    def test_wrong_name_lists_similar_ones(self):
        for wrong, right in (("OBJPMU", "Pmu"), ("ClkManager", "ClockManager"), ("Volt", "OBJVOLT"), ("Fifo", "KernelFifo")):
            with self.assertRaisesRegex(ValueError, f"similar names: .*{right}"):
                nvoc.class_info(wrong)
        with self.assertRaisesRegex(ValueError, "no similar name"):
            nvoc.class_info("NoSuchClass")

    def test_unknown_class_id_is_explicit(self):
        self.assertFalse(nvoc.class_info("0xdeadbeef")["known"])

    def test_stage_vtable_slot_lookup(self):
        result = nvoc.class_vtable_slot("0x894574", "0x1c8")
        self.assertEqual(result["chip_basis"], "GV100 0x23")
        self.assertEqual(result["matches"][0]["wrapper"], "_nv004555rm")


class NvOcToolTests(unittest.TestCase):
    def test_mcp_tools_are_registered(self):
        import mcp_server
        for name in ("stock_nvoc_class", "stock_nvoc_vtable_slot", "stock_gpu_children", "stock_gpu_hal_slot"):
            self.assertIn(name, mcp_server.TOOLS)

    @unittest.skipUnless(all(stockhal.configured().values()), "stock object, Unicorn Python and nvdriver are not configured")
    def test_real_stock_child_lists_include_spi_and_pmgr(self):
        rows = nvoc.gpu_children(["GP102", "GP104", "GP106", "GP107", "GP108", "GM107", "GM108", "GM200", "GM204", "GM206", "GP100", "GV100"])["tags"]
        self.assertEqual(set(rows), set(stockhal.ALL_TAGS))
        for tag, result in rows.items():
            present = {int(row["class_id"], 0) for row in result["children"] if row["instances"]}
            self.assertIn(0x824313, present, tag)
            self.assertIn(0x894574, present, tag)
            self.assertEqual(result["evidence"].split()[-1], "[D]")


if __name__ == "__main__":
    unittest.main()
