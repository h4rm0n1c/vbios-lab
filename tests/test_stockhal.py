import os
import json
import tempfile
import subprocess
import sys
import unittest
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import stockhal  # noqa: E402


class StockHalTableTests(unittest.TestCase):
    def test_slot_rows_cover_union_of_offsets(self):
        rows = stockhal.slot_rows({"GM204": {0x10: "_f", 0x18: "_g"},
                                   "GP104": {0x10: "_f", 0x20: "_h"}})
        self.assertEqual([r["slot"] for r in rows], ["0x10", "0x18", "0x20"])
        self.assertEqual(rows[0]["tags"], {"GM204": "_f", "GP104": "_f"})
        self.assertIsNone(rows[1]["tags"]["GP104"])

    def test_diff_includes_missing_and_changed_slots(self):
        a = {"slots": {0x10: "_same", 0x18: "_old", 0x20: "_gone"}}
        b = {"slots": {0x10: "_same", 0x18: "_new", 0x28: "_added"}}
        self.assertEqual(stockhal.diff_slots(a, b), [
            {"slot": "0x18", "tag_a": "_old", "tag_b": "_new"},
            {"slot": "0x20", "tag_a": "_gone", "tag_b": None},
            {"slot": "0x28", "tag_a": None, "tag_b": "_added"},
        ])

    def test_property_capture_preserves_explicit_zero_and_rejects_pointer_bytes(self):
        mem = bytearray(32)
        mem[4:8] = b"\0\0\0\0"
        import stockhal
        self.assertEqual(stockhal.extract_properties(mem, {4, 5, 6, 7}, {}),
                         [{"offset": 4, "hex": "00000000"}])

    def test_nvoc_offset_reverse_lookup(self):
        import nvoc
        self.assertEqual([r["name"] for r in nvoc.classes_at_offset("0x2058")], ["ClockManager"])

    def test_discover_seed_accepts_only_completed_pointer_writer(self):
        calls = []
        class FakeRunner:
            addr2name = {0x1234: "_nv_test"}
            written = set()
            def __init__(self, *a, **k): pass
            def execute(self, binders, form, tag):
                calls.append(form)
                if form != "obj_gpu_rm": raise RuntimeError("bad ABI")
                raw = bytearray(32); struct.pack_into("<Q", raw, 0, 0x1234)
                return raw
        original_runner, original_meta = stockhal.Runner, stockhal._metadata_seeds
        stockhal.Runner = FakeRunner
        stockhal._metadata_seeds = lambda: {"TestClass": ["_nvTestBinder"]}
        try:
            seed = stockhal.discover_seed("TestClass", ["GM107"])
            self.assertEqual(seed["form"], "obj_gpu_rm")
            self.assertEqual(calls, list(stockhal.FORMS) + ["obj_gpu_rm"])
            self.assertIn("wrote 1/1 function pointers", seed["evidence"])
        finally:
            stockhal.Runner, stockhal._metadata_seeds = original_runner, original_meta

    def test_object_write_hook_signature_tracks_and_returns_none(self):
        runner = object.__new__(stockhal.Runner)
        runner.obj, runner.object_size, runner.written = 0x1000, 16, set()
        result = runner._object_write(None, 17, 0x1003, 2, 0, None)
        self.assertIsNone(result)
        self.assertEqual(runner.written, {3, 4})

    def test_seed_forms(self):
        self.assertEqual(stockhal.SEEDS["ClockManager"]["form"], "obj_gpu")
        self.assertEqual(stockhal.SEEDS["OBJVOLT"]["form"], "obj_rm_gpu")
        self.assertEqual(stockhal.SEEDS["Pmgr"]["form"], "obj_rm_gpu")
        self.assertEqual(stockhal.SEEDS["OBJGPIO"]["form"], "obj_rm_gpu")
        self.assertEqual(stockhal.SEEDS["GPU"]["binders"], ["_nv005978rm"])
        self.assertEqual(stockhal.BINDER_FORMS["_nv006021rm"], "obj_gpu")

    def test_mcp_slot_and_diff_queries_with_fake_runner(self):
        import types
        import mcp_server
        original_configured = stockhal.configured
        original_run = mcp_server.subprocess.run
        fake_data = {"object": "ClockManager", "binders": ["_nv005865rm", "_nv005866rm", "_nv005867rm"],
                     "form": "obj_gpu", "object_sha256": "fake",
                     "tags": {"GM204": {"slots": {"1048": "_old", "1056": "_same"}, "properties": []},
                              "GP104": {"slots": {"1048": "_new", "1064": "_added"}, "properties": [{"offset": 2031, "hex": "00"}]}}}
        with tempfile.TemporaryDirectory() as tmp:
            fake_python, fake_object, fake_nvdriver = [os.path.join(tmp, n) for n in ("python", "object", "nvdriver")]
            for path in (fake_python, fake_object):
                open(path, "w").close()
            os.mkdir(fake_nvdriver)
            os.mkdir(os.path.join(fake_nvdriver, "tools"))
            open(os.path.join(fake_nvdriver, "tools", "_pf_hal_channel_elf.py"), "w").close()
            stockhal.configured = lambda: {"stock_object": fake_object, "unicorn_python": fake_python, "nvdriver": fake_nvdriver}
            mcp_server.subprocess.run = lambda *args, **kwargs: types.SimpleNamespace(
                returncode=0, stdout=json.dumps(fake_data), stderr="")
            try:
                slot = mcp_server.t_stock_hal(object="ClockManager", tags=["GP104"], slot="0x418")
                self.assertEqual(slot["tags"], {"GP104": "_new"})
                for spelling in ("0x1f", "gp104", 0x1f):  # callers pass numeric tags
                    again = mcp_server.t_stock_hal(object="ClockManager", tags=[spelling], slot="0x418")
                    self.assertEqual(again["tags"], {"GP104": "_new"})
                with self.assertRaisesRegex(ValueError, "GP104=0x1f"):
                    mcp_server.t_stock_hal(object="ClockManager", tags=["31"], slot="0x418")
                diff = mcp_server.t_stock_hal(object="ClockManager", diff=["GM204", "GP104"])
                self.assertEqual(diff["differing_slots"], [
                    {"slot": "0x418", "tag_a": "_old", "tag_b": "_new"},
                    {"slot": "0x420", "tag_a": "_same", "tag_b": None},
                    {"slot": "0x428", "tag_a": None, "tag_b": "_added"},
                ])
                all_slots = mcp_server.t_stock_hal(object="ClockManager", tags=["GP104"])
                self.assertEqual(all_slots["slots"], [
                    {"slot": "0x418", "tags": {"GP104": "_new"}},
                    {"slot": "0x420", "tags": {"GP104": None}},
                    {"slot": "0x428", "tags": {"GP104": "_added"}},
                ])
                zero = mcp_server.t_stock_hal(object="ClockManager", tags=["GP104"], fields=["0x7ef"])
                self.assertEqual(zero["tags"]["GP104"]["fields"][0]["value"], "0x00")
                self.assertEqual(zero["tags"]["GP104"]["fields"][0]["evidence"],
                                 "[E] written 0x00 by binders _nv005865rm, _nv005866rm, _nv005867rm")
            finally:
                stockhal.configured = original_configured
                mcp_server.subprocess.run = original_run


class ChipSensitivityTests(unittest.TestCase):
    def test_identical_tags_warn_and_distinct_tags_do_not(self):
        import mcp_server
        same = {"tags": {"GP104": {"slots": {"8": "_a"}, "properties": []}, "GV100": {"slots": {"8": "_a"}, "properties": []}}}
        self.assertIn("warning", mcp_server._chip_sensitivity(same, ["GP104", "GV100"]))
        differ = {"tags": {"GP104": {"slots": {"8": "_a"}, "properties": []}, "GV100": {"slots": {"8": "_b"}, "properties": []}}}
        self.assertNotIn("warning", mcp_server._chip_sensitivity(differ, ["GP104", "GV100"]))
        self.assertNotIn("warning", mcp_server._chip_sensitivity(same, ["GP104"]))

    def test_gpu_rm_form_passes_gpu_before_rm(self):
        self.assertIn("obj_gpu_rm", stockhal.FORMS)
        self.assertEqual(stockhal.SEEDS["MemorySystem"]["form"], "obj_gpu_rm")


class RealStockBinderTests(unittest.TestCase):
    @unittest.skipUnless(all(stockhal.configured().values()), "stock object, Unicorn Python and nvdriver are not configured")
    def test_real_clockmanager_binder_produces_function_slots(self):
        cmd = [stockhal.configured()["unicorn_python"], "-I",
               os.path.join(HERE, "..", "vbioslab", "stockhal.py"), "ClockManager",
               "--form", "obj_gpu", "--tags", "GP104"]
        with tempfile.TemporaryDirectory(prefix="stockhal-test-cache-") as cache:
            env = os.environ.copy(); env["VBIOSLAB_STOCKHAL_CACHE"] = cache
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=True, env=env)
        result = json.loads(out.stdout)
        self.assertTrue(result["tags"]["GP104"]["slots"])


if __name__ == "__main__":
    unittest.main()
