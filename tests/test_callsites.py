"""Synthetic indirect-call scanner tests; configured stock test contains no stock bytes."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import stockhal  # noqa: E402
from tools_callsites import _scan_bytes, t_stock_callsites  # noqa: E402


class ScannerTests(unittest.TestCase):
    def test_calls_and_tail_jumps_record_displacement_and_caller(self):
        code = bytes.fromhex("ff 90 f8 0e 00 00 41 ff a4 24 38 01 00 00 c3")
        symbols = [{"name": "_nv000001rm", "st_value": 0, "st_size": len(code),
                    "section": ".text"}]
        rows = _scan_bytes(code, symbols, 0x1000)
        self.assertEqual([(r["kind"], r["register"], r["displacement"], r["caller"])
                          for r in rows], [("call", "RAX", 0xef8, "_nv000001rm"),
                                           ("tail", "R12", 0x138, "_nv000001rm")])
        self.assertEqual([r["instruction"] for r in rows], [0x1000, 0x1006])

    def test_register_indirect_without_displacement_is_included(self):
        rows = _scan_bytes(bytes.fromhex("ff 10 c3"),
                           [{"name": "_f", "st_value": 0, "st_size": 3, "section": ".text"}], 0x2000)
        self.assertEqual(rows[0]["displacement"], 0)
        self.assertEqual(rows[0]["register"], "RAX")

    def test_relocation_backed_thunk_uses_preceding_slot_load(self):
        code = bytes.fromhex("49 8b 87 f8 0e 00 00 e8 00 00 00 00 c3")
        rows = _scan_bytes(code,
                           [{"name": "_nv000002rm", "st_value": 0, "st_size": len(code),
                             "section": ".text"}], 0x3000,
                           thunk_calls={7: "__x86_indirect_thunk_rax"})
        self.assertEqual(rows, [{"instruction": 0x3007, "source_instruction": 0x3000,
                                 "caller": "_nv000002rm", "register": "R15",
                                 "displacement": 0xef8, "kind": "call_thunk"}])

    def test_store_scanner_captures_immediate_and_indexed_forms(self):
        code = bytes.fromhex("c6 86 19 09 00 00 01 41 c6 84 8f 26 09 00 00 02 48 89 87 20 09 00 00 c3")
        writers = []
        _scan_bytes(code, [{"name": "_f", "st_value": 0, "st_size": len(code), "section": ".text"}],
                    0x5000, field_writers=writers)
        self.assertEqual([(w["displacement"], w["width"], w["immediate"], w["index"])
                          for w in writers], [(0x919, 1, 1, None), (0x926, 1, 2, "RCX"), (0x920, 8, None, None)])


@unittest.skipUnless(all(stockhal.configured().get(k) and os.path.exists(stockhal.configured()[k])
                         for k in ("stock_object", "unicorn_python", "nvdriver")) and
                     os.path.isfile(os.path.join(stockhal.configured().get("nvdriver", ""), "tools", "_pf_hal_channel_elf.py")),
                     "stock object, Unicorn Python and nvdriver are not configured")
class ConfiguredStockTests(unittest.TestCase):
    def test_memory_system_ef8_includes_known_caller(self):
        result = t_stock_callsites(slot="0xef8", object="MemorySystem")
        self.assertIn("_nv045880rm", {row["caller"] for row in result["callsites"]})

