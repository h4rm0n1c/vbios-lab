"""Binder call forms: the recorded table, refusals, and the run path. Synthetic: no stock object."""
import json
import os
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import stockhal  # noqa: E402


class FakeRunner:
    """Stands in for the Unicorn runner; records every execute() call."""
    calls = []
    addr2name = {0x1234: "_nv_slot"}
    written = set()

    def __init__(self, *a, **k):
        pass

    def execute(self, binders, form, tag):
        FakeRunner.calls.append((list(binders), form, tag))
        raw = bytearray(32)
        struct.pack_into("<Q", raw, 0, 0x1234)
        return raw


class TableTests(unittest.TestCase):
    def test_every_row_is_complete(self):
        with open(os.path.join(HERE, "..", "vbioslab", "binder_forms.json")) as f:
            rows = json.load(f)["rows"]
        names = [r["binder"] for r in rows]
        self.assertEqual(len(names), len(set(names)), "one row per binder")
        for r in rows:
            self.assertIn(r["form"], stockhal.FORMS, r["binder"])
            self.assertIn(r["status"], ("verified", "unverified"))
            if r["status"] == "verified":
                self.assertTrue(r["classes"], r["binder"])
                p = r["provenance"]
                for key in ("create_function", "call_site", "call_site_offset", "argument_sources",
                            "checked_on_object_sha256", "verified_by", "verified_on"):
                    self.assertTrue(p.get(key), (r["binder"], key))
                self.assertEqual(len(p["checked_on_object_sha256"]), 64)
            else:
                self.assertTrue(r.get("reason"), r["binder"])

    def test_public_data_names_no_private_path(self):
        with open(os.path.join(HERE, "..", "vbioslab", "binder_forms.json")) as f:
            text = f.read()
        for forbidden in ("/home/", "/tmp/", "wk/", ".out"):
            self.assertNotIn(forbidden, text)

    def test_seeds_agree_with_verified_rows(self):
        for seed in stockhal.SEEDS.values():
            for b in seed["binders"]:
                row = stockhal.FORM_ROWS[b]
                self.assertEqual(row["form"], seed["form"], b)
        for b, row in stockhal.FORM_ROWS.items():
            if row["status"] == "verified":
                self.assertEqual(stockhal.BINDER_FORMS[b], row["form"])

    def test_the_audited_orders(self):
        f = {b: stockhal.FORM_ROWS[b]["form"] for b in stockhal.FORM_ROWS}
        self.assertEqual(f["_nv005850rm"], "obj_gpu_rm")      # Perf: Gpu owner before Rm owner
        self.assertEqual(f["_nv005859rm"], "obj_rm_gpu")      # Therm property
        self.assertEqual(f["_nv005847rm"], "obj_rm_gpu")
        self.assertEqual(f["_nv006048rm"], "obj_gpu")
        self.assertEqual(stockhal.FORM_ROWS["_nv005850rm"]["classes"], ["Perf"])
        self.assertEqual(stockhal.FORM_ROWS["_nv005859rm"]["classes"], ["Therm"])


class PrerequisiteDataTests(unittest.TestCase):
    def test_rows_have_status_evidence_and_no_private_path(self):
        path = os.path.join(HERE, "..", "vbioslab", "stock_prerequisites.json")
        with open(path) as f:
            text = f.read()
        facts = json.loads(text)["facts"]
        ids = [r["id"] for r in facts]
        self.assertEqual(len(ids), len(set(ids)))
        for r in facts:
            self.assertIn(r["status"], ("verified", "reported", "open"), r["id"])
            self.assertIn(r["kind"], ("requires-object", "requires-field", "external-input", "order", "open"), r["id"])
            for key in ("subject", "statement", "evidence", "source"):
                self.assertTrue(r.get(key), (r["id"], key))
            if r["status"] == "open":
                self.assertTrue(r.get("unresolved"), r["id"])
        for forbidden in ("/home/", "/tmp/", "wk/", ".out"):
            self.assertNotIn(forbidden, text)

    def test_named_child_offsets_agree_with_the_nvoc_table(self):
        # The prerequisite offsets and constructors agree with the NVOC table.
        with open(os.path.join(HERE, "..", "vbioslab", "nvoc_classes.json")) as f:
            by_name = {r["name"]: r for r in json.load(f)}
        for name, off, ctor in (("OBJBUS", 0x1f78, "_nv006246rm"), ("GraphicsManager", 0x1fb8, "_nv006136rm"),
                                ("Jtag", 0x1e70, "_nv006158rm"), ("OBJFUSE", 0x1e78, "_nv006265rm"),
                                ("OBJBIF", 0x1e88, "_nv006243rm"), ("Therm", 0x2078, "_nv006413rm")):
            self.assertEqual((by_name[name]["gpu_offset"], by_name[name]["constructor"]), (off, ctor), name)


class RefusalTests(unittest.TestCase):
    def test_wrong_class_is_refused(self):
        with self.assertRaisesRegex(ValueError, "binder of Perf, not of Therm"):
            stockhal.check_classes(["_nv005850rm"], "Therm")
        self.assertEqual(stockhal.check_classes(["_nv005859rm"], "Therm"), ["Therm"])

    def test_binders_of_two_classes_cannot_share_an_object(self):
        with self.assertRaisesRegex(ValueError, "different classes"):
            stockhal.check_classes(["_nv006048rm", "_nv005850rm"])

    def test_unknown_class_is_not_guessed(self):
        self.assertIsNone(stockhal.check_classes(["_nv_not_recorded"], "Therm"))

    def test_verified_form_cannot_be_overridden(self):
        with self.assertRaisesRegex(ValueError, "requires verified form obj_gpu_rm"):
            stockhal.plan("_nv005850rm", "obj_rm_gpu")

    def test_binder_without_row_needs_a_form_and_is_unverified(self):
        with self.assertRaisesRegex(ValueError, "no recorded call form"):
            stockhal.plan("_nv_not_recorded")
        p = stockhal.plan("_nv_not_recorded", "obj_gpu")
        self.assertEqual((p["form"], p["form_status"]), ("obj_gpu", "unverified"))
        self.assertIn("no recorded row", p["form_basis"])


class BindTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.obj = os.path.join(self.tmp.name, "object")
        with open(self.obj, "wb") as f:
            f.write(b"synthetic")
        self.saved = (stockhal.Runner, stockhal.configured, os.environ.get("VBIOSLAB_STOCKHAL_CACHE"))
        stockhal.Runner = FakeRunner
        stockhal.configured = lambda: {"stock_object": self.obj, "unicorn_python": "x", "nvdriver": None}
        os.environ["VBIOSLAB_STOCKHAL_CACHE"] = os.path.join(self.tmp.name, "cache")
        FakeRunner.calls = []

    def tearDown(self):
        stockhal.Runner, stockhal.configured, cache = self.saved
        if cache is None:
            os.environ.pop("VBIOSLAB_STOCKHAL_CACHE", None)
        else:
            os.environ["VBIOSLAB_STOCKHAL_CACHE"] = cache
        self.tmp.cleanup()

    def test_sequence_runs_each_binder_on_its_own_recorded_form(self):
        r = stockhal.bind("_nv006048rm,_nv005859rm", tags=["GM107"], on_class="Therm")
        self.assertEqual(FakeRunner.calls, [(["_nv006048rm", "_nv005859rm"],
                                             {"_nv006048rm": "obj_gpu", "_nv005859rm": "obj_rm_gpu"}, 0x18)])
        self.assertEqual(r["form_status"], "verified")
        self.assertEqual(r["classes"], ["Therm"])
        self.assertNotIn("form_warning", r)
        self.assertIn("call at 0x06e18562", r["form_basis"])

    def test_perf_property_binder_uses_the_reversed_order(self):
        stockhal.bind("_nv005850rm", tags=["GP104"], on_class="Perf")
        self.assertEqual(FakeRunner.calls[0][1], "obj_gpu_rm")

    def test_other_class_binder_is_refused_before_running(self):
        with self.assertRaises(ValueError):
            stockhal.bind("_nv005850rm", tags=["GM107"], on_class="Therm")
        self.assertEqual(FakeRunner.calls, [])

    def test_mixed_class_sequence_is_refused_before_running(self):
        with self.assertRaises(ValueError):
            stockhal.bind("_nv006048rm,_nv005850rm", tags=["GM107"])
        self.assertEqual(FakeRunner.calls, [])

    def test_unrecorded_binder_with_explicit_form_is_flagged(self):
        r = stockhal.bind("_nv_not_recorded", form="obj_gpu", tags=["GM107"])
        self.assertEqual(r["form_status"], "unverified")
        self.assertIn("not verified", r["form_warning"])

    def test_unrecorded_binder_without_form_does_not_run(self):
        with self.assertRaises(ValueError):
            stockhal.bind("_nv_not_recorded", tags=["GM107"])
        self.assertEqual(FakeRunner.calls, [])

    def test_unverified_recorded_seed_is_reported_unverified(self):
        r = stockhal.bind("_nv005935rm", tags=["GM107"])
        self.assertEqual(r["form"], "obj_gpu_rm")
        self.assertEqual(r["form_status"], "unverified")
        self.assertIn("form_warning", r)

    def test_class_with_verified_rows_skips_discovery(self):
        def boom(*a, **k):
            raise AssertionError("discover_seed must not run for a verified class")
        saved = stockhal.discover_binders
        stockhal.discover_binders = boom
        try:
            r = stockhal.bind("ClockManager", tags=["GM107"])
        finally:
            stockhal.discover_binders = saved
        self.assertEqual((r["form"], r["form_status"]), ("obj_gpu", "verified"))

    def test_class_without_verified_rows_is_inferred(self):
        saved = (stockhal.discover_binders, stockhal._metadata_seeds)
        stockhal._metadata_seeds = lambda: {"Guess": ["_nv_guess"]}
        stockhal.discover_binders = lambda binders, fixed=None: {
            "binders": ["_nv_guess"], "form": "obj_gpu_rm", "form_status": "inferred",
            "evidence": "form obj_gpu_rm completed and wrote 1/1 function pointers; chosen by most chip variation [I]"}
        try:
            r = stockhal.bind("Guess", tags=["GM107"])
        finally:
            stockhal.discover_binders, stockhal._metadata_seeds = saved
        self.assertEqual(r["form_status"], "inferred")
        self.assertIn("heuristic", r["form_basis"])
        self.assertIn("form_warning", r)

    def test_single_binder_cache_entry_is_written(self):
        stockhal.bind("_nv006021rm", tags=["GM107"])
        digest = __import__("hashlib").sha256(b"synthetic").hexdigest()
        self.assertTrue(os.path.isfile(stockhal._cache_file("_nv006021rm", ["_nv006021rm"],
                                                            {"_nv006021rm": "obj_gpu"}, digest)))


class FakeMu:
    def __init__(self):
        self.regs, self.starts = {}, []
    def mem_write(self, *a): pass
    def mem_read(self, a, n): return bytes(n)
    def reg_write(self, reg, value): self.regs[reg] = value
    def emu_start(self, start, end, count=0):
        self.starts.append((start, dict(self.regs)))


class ExecuteArgumentOrderTests(unittest.TestCase):
    def runner(self):
        r = object.__new__(stockhal.Runner)
        r.mu, r.written = FakeMu(), set()
        r.obj, r.rm, r.gpu, r.stack, r.ret, r.object_size = 1, 2, 3, 0x1000000, 0x2000, 8
        r.RDI, r.RSI, r.RDX, r.RCX, r.R8, r.R9, r.RSP, r.RBP, r.RIP = range(100, 109)
        r.funcs = {"_a": None, "_b": None}
        r.faddr = lambda name: {"_a": 0xa, "_b": 0xb}[name]
        return r

    def test_each_form_loads_the_registers_in_its_order(self):
        for form, expected in (("obj_gpu", (1, 3)), ("obj_rm_gpu", (1, 2, 3)), ("obj_gpu_rm", (1, 3, 2))):
            r = self.runner()
            r.execute(["_a"], form, 0x18)
            regs = r.mu.starts[0][1]
            self.assertEqual(tuple(regs[x] for x in (100, 101, 102)[:len(expected)]), expected, form)

    def test_sequence_form_map_is_applied_per_binder(self):
        r = self.runner()
        r.execute(["_a", "_b"], {"_a": "obj_gpu", "_b": "obj_rm_gpu"}, 0x18)
        (_, first), (_, second) = r.mu.starts
        self.assertEqual((first[101], second[101], second[102]), (3, 2, 3))

    def test_unknown_form_is_refused_not_defaulted(self):
        with self.assertRaisesRegex(ValueError, "form must be one of"):
            self.runner().execute(["_a"], "obj_typo", 0x18)


class DiscoveryAuditTests(unittest.TestCase):
    def test_audit_reports_pick_ties_and_disagreement(self):
        class R:
            addr2name = {}
            written = set()
            def __init__(self, *a, **k): pass
            def execute(self, binders, form, tag):
                if form == "obj_gpu":
                    raise RuntimeError("unmapped read")
                self.written = {0}
                # obj_rm_gpu varies with the chip tag, obj_gpu_rm does not
                return bytearray([tag if form == "obj_rm_gpu" else 1])
        saved = stockhal.Runner, stockhal.FORM_ROWS
        stockhal.Runner = R
        stockhal.FORM_ROWS = {"_x": {"form": "obj_gpu_rm", "status": "verified"},
                              "_y": {"form": "obj_rm_gpu", "status": "verified"}}
        try:
            rows = {r["binder"]: r for r in stockhal.audit_discovery(["_x", "_y"])}
        finally:
            stockhal.Runner, stockhal.FORM_ROWS = saved
        self.assertEqual(rows["_x"]["discovery_pick"], "obj_rm_gpu")
        self.assertFalse(rows["_x"]["agrees"])           # the heuristic picks a plausible wrong form
        self.assertTrue(rows["_y"]["agrees"])
        self.assertEqual(len(rows["_y"]["failed"]), 1)


class McpTests(unittest.TestCase):
    def setUp(self):
        import mcp_server
        self.m = mcp_server
        self.saved = (stockhal.configured, mcp_server.subprocess.run)
        self.tmp = tempfile.TemporaryDirectory()
        py, obj = (os.path.join(self.tmp.name, n) for n in ("py", "obj"))
        for p in (py, obj):
            with open(p, "w"):
                pass
        stockhal.configured = lambda: {"stock_object": obj, "unicorn_python": py, "nvdriver": None}
        self.cmds = []
        data = {"object": "x", "binders": ["_nv005859rm"], "form": "obj_rm_gpu", "form_status": "verified",
                "object_sha256": "f", "tags": {"GM107": {"slots": {}, "properties": [{"offset": 851, "hex": "00"}]}}}
        def run(cmd, **k):
            self.cmds.append(cmd)
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(data), stderr="")
        mcp_server.subprocess.run = run
        mcp_server._stock_hal_results.clear()

    def tearDown(self):
        stockhal.configured, self.m.subprocess.run = self.saved
        self.tmp.cleanup()

    def test_explicit_form_that_disagrees_with_a_verified_row_is_refused(self):
        with self.assertRaisesRegex(ValueError, "requires verified form obj_rm_gpu"):
            self.m.t_stock_hal(binder="_nv005859rm", form="obj_gpu_rm", tags=["GM107"])
        self.assertEqual(self.cmds, [])

    def test_wrong_class_is_refused_before_a_process_starts(self):
        with self.assertRaisesRegex(ValueError, "binder of Perf, not of Therm"):
            self.m.t_stock_hal(binder="_nv005850rm", on_class="Therm", tags=["GM107"])
        self.assertEqual(self.cmds, [])

    def test_unrecorded_binder_needs_a_form(self):
        with self.assertRaisesRegex(ValueError, "pass form="):
            self.m.t_stock_hal(binder="_nv_not_recorded", tags=["GM107"])

    def test_sequence_and_class_reach_the_runner_and_status_comes_back(self):
        r = self.m.t_stock_hal(binder="_nv006048rm,_nv005859rm", on_class="Therm", tags=["GM107"], fields=[0x353])
        cmd = self.cmds[0]
        self.assertIn("_nv006048rm,_nv005859rm", cmd)
        self.assertIn("--on-class", cmd)
        self.assertEqual(cmd[cmd.index("--on-class") + 1], "Therm")
        self.assertEqual(r["form_status"], "verified")
        slot = self.m.t_stock_hal(binder="_nv005859rm", tags=["GM107"], slot=0)
        self.assertEqual(slot["form_status"], "verified")


class ManifestCacheTests(unittest.TestCase):
    def test_manifest_name_carries_the_format_and_adopts_current_table_entries(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"VBIOSLAB_STOCKHAL_CACHE": td}):
            path = stockhal._form_manifest_file("a" * 64)
            self.assertTrue(path.endswith("." + stockhal.CACHE_FORMAT + ".json"))
            legacy = stockhal._form_manifest_legacy_file(path)
            Path(legacy).write_text(json.dumps({
                "ClockManager": {"form": "gpu", "evidence": "e", "table_sha256": stockhal.TABLE_SHA256},
                "Other": {"form": "other", "evidence": "o", "table_sha256": "0" * 64}}))
            got = stockhal._read_form_manifest("a" * 64)
            self.assertEqual(list(got), ["ClockManager"])
            self.assertTrue(Path(path).is_file(), "adopted by copy")
            self.assertTrue(Path(legacy).is_file(), "the legacy manifest is kept")


if __name__ == "__main__":
    unittest.main()
