"""Reproductions for the review of the binder-form change. Synthetic: no stock object."""
import copy
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import stockhal  # noqa: E402


class FakeRunner:
    calls = []
    kwargs = []
    addr2name = {0x1234: "_nv_slot"}
    written = set()

    def __init__(self, *a, **k):
        FakeRunner.kwargs.append(k)

    def execute(self, binders, form, tag):
        FakeRunner.calls.append((list(binders), form, tag))
        raw = bytearray(32)
        struct.pack_into("<Q", raw, 0, 0x1234)
        return raw


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.obj = os.path.join(self.tmp.name, "object")
        with open(self.obj, "wb") as f:
            f.write(b"synthetic")
        self.digest = hashlib.sha256(b"synthetic").hexdigest()
        self.saved = (stockhal.Runner, stockhal.configured, os.environ.get("VBIOSLAB_STOCKHAL_CACHE"))
        stockhal.Runner = FakeRunner
        self.py = os.path.join(self.tmp.name, "python")
        with open(self.py, "w"):
            pass
        stockhal.configured = lambda: {"stock_object": self.obj, "unicorn_python": self.py, "nvdriver": None}
        self.cache = os.path.join(self.tmp.name, "cache")
        os.environ["VBIOSLAB_STOCKHAL_CACHE"] = self.cache
        FakeRunner.calls, FakeRunner.kwargs = [], []
        stockhal._FUNCTION_INDEX_CACHE.clear()

    def tearDown(self):
        stockhal.Runner, stockhal.configured, cache = self.saved
        if cache is None:
            os.environ.pop("VBIOSLAB_STOCKHAL_CACHE", None)
        else:
            os.environ["VBIOSLAB_STOCKHAL_CACHE"] = cache
        self.tmp.cleanup()


class CacheLabelTests(Env):
    def old_key_path(self, binder, form):
        key = hashlib.sha256((binder + "\0" + form + "\0" + self.digest + "\0write-tracking-v2").encode()).hexdigest()
        return os.path.join(self.cache, key + ".json")

    def test_entry_written_before_the_change_is_not_returned_as_verified(self):
        # What the pre-change code wrote for a discovered, caller-chosen or inferred run of these keys.
        os.makedirs(self.cache)
        stale = {"GM107": {"slots": {"0": "_stale_from_old_run"}, "properties": []}}
        for binder, form in (("ClockManager", "obj_gpu"), ("_nv005850rm", "obj_gpu_rm")):
            with open(self.old_key_path(binder, form), "w") as f:
                json.dump(stale, f)
        for binder in ("ClockManager", "_nv005850rm"):
            r = stockhal.bind(binder, tags=["GM107"])
            self.assertNotIn("_stale_from_old_run", json.dumps(r["tags"]), binder)
        self.assertEqual(len(FakeRunner.calls), 2)

    def test_changed_data_file_invalidates_a_cached_row(self):
        stockhal.bind("_nv005935rm", tags=["GM107"])           # unverified row
        before = len(FakeRunner.calls)
        saved = stockhal.FORM_ROWS, stockhal.TABLE_SHA256
        rows = copy.deepcopy(stockhal.FORM_ROWS)
        rows["_nv005935rm"]["status"] = "verified"
        rows["_nv005935rm"]["provenance"] = copy.deepcopy(stockhal.FORM_ROWS["_nv006021rm"]["provenance"])
        stockhal.FORM_ROWS, stockhal.TABLE_SHA256 = rows, "different"
        try:
            r = stockhal.bind("_nv005935rm", tags=["GM107"])
        finally:
            stockhal.FORM_ROWS, stockhal.TABLE_SHA256 = saved
        self.assertGreater(len(FakeRunner.calls), before, "a row that changed status must be re-run, not reused")
        self.assertEqual(r["form_status"], "verified")

    def test_cache_entry_records_what_was_run(self):
        stockhal.bind("_nv006048rm,_nv005859rm", tags=["GM107"])
        files = [os.path.join(self.cache, n) for n in os.listdir(self.cache) if n.endswith(".json")]
        meta = [json.load(open(p)).get("_meta") for p in files]
        meta = [m for m in meta if m]
        self.assertTrue(meta)
        self.assertEqual(meta[0]["binders"], ["_nv006048rm", "_nv005859rm"])
        self.assertEqual(meta[0]["forms"], {"_nv006048rm": "obj_gpu", "_nv005859rm": "obj_rm_gpu"})
        self.assertEqual(meta[0]["object_sha256"], self.digest)
        self.assertEqual(meta[0]["table_sha256"], stockhal.TABLE_SHA256)


class CacheMetaTests(Env):
    def test_entry_whose_meta_does_not_match_is_ignored(self):
        stockhal.bind("_nv006021rm", tags=["GM107"])
        (name,) = [n for n in os.listdir(self.cache) if n.endswith(".json")]
        path = os.path.join(self.cache, name)
        with open(path) as f:
            entry = json.load(f)
        entry["_meta"]["table_sha256"] = "older data file"
        entry["GM107"]["slots"] = {"0": "_from_elsewhere"}
        with open(path, "w") as f:
            json.dump(entry, f)
        before = len(FakeRunner.calls)
        r = stockhal.bind("_nv006021rm", tags=["GM107"])
        self.assertGreater(len(FakeRunner.calls), before)
        self.assertNotIn("_from_elsewhere", json.dumps(r["tags"]))


class DiscoveryFixesVerifiedFormsTests(Env):
    def test_discovery_only_chooses_for_binders_without_a_row(self):
        seen = []
        saved = stockhal.discover_binders
        stockhal.discover_binders = lambda binders, fixed=None: (seen.append((list(binders), dict(fixed or {}))), {
            "binders": binders, "form": "obj_gpu", "evidence": "e [I]", "form_status": "inferred"})[1]
        try:
            r = stockhal.bind("Pmu", tags=["GM107"])
        finally:
            stockhal.discover_binders = saved
        binders, fixed = seen[0]
        self.assertEqual(fixed["_nv006035rm"], "obj_gpu")
        self.assertNotIn("_nv006034rm", fixed)       # the binder with no row is the one being chosen
        self.assertEqual(r["form_status"], "inferred")

    def test_function_answer_labels_a_discovered_class_inferred(self):
        import mcp_server
        saved = stockhal.discover_binders, stockhal._metadata_seeds
        stockhal._metadata_seeds = lambda: {"Guess": ["_nv_guess"]}
        stockhal.discover_binders = lambda binders, fixed=None: {
            "binders": binders, "form": "obj_gpu", "evidence": "e [I]", "form_status": "inferred"}
        try:
            stockhal.bind("Guess", tags=["GM107"])
            stockhal._FUNCTION_INDEX_CACHE.clear()
            idx = stockhal.cached_bindings("_nv_slot", {"Guess": ["_nv_guess"]}, ["GM107"], self.digest)
        finally:
            stockhal.discover_binders, stockhal._metadata_seeds = saved
        self.assertEqual([b["form_status"] for b in idx["bindings"]], ["inferred"])


class CliTests(Env):
    def test_cli_refuses_wrong_class_and_prints_provenance(self):
        with self.assertRaisesRegex(ValueError, "not of Therm"):
            stockhal.main(["_nv005850rm", "--on-class", "Therm", "--tags", "GM107"])
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            stockhal.main(["_nv005859rm", "--on-class", "Therm", "--tags", "GM107"])
        r = json.loads(out.getvalue())
        self.assertEqual((r["form_status"], r["classes"]), ("verified", ["Therm"]))
        self.assertIn("call at 0x06e18562", r["form_basis"])


class ClassNamePathTests(Env):
    def test_class_with_a_verified_binder_refuses_a_conflicting_form(self):
        with self.assertRaisesRegex(ValueError, "_nv006035rm requires verified form obj_gpu"):
            stockhal.bind("Pmu", form="obj_rm_gpu", tags=["GM107"])
        self.assertEqual(FakeRunner.calls, [])

    def test_class_uses_the_verified_form_per_binder(self):
        r = stockhal.bind("Pmu", tags=["GM107"])
        self.assertEqual(r["forms"]["_nv006035rm"], "obj_gpu")
        self.assertEqual(FakeRunner.calls[-1][1]["_nv006035rm"], "obj_gpu")
        self.assertNotEqual(r["form_status"], "verified")      # the other Pmu binders have no verified row

    def test_mcp_class_name_refuses_the_same_way(self):
        import mcp_server
        saved = mcp_server.subprocess.run
        mcp_server.subprocess.run = lambda *a, **k: self.fail("a process must not start")
        try:
            with self.assertRaisesRegex(ValueError, "_nv006035rm requires verified form"):
                mcp_server.t_stock_hal(object="Pmu", form="obj_rm_gpu", tags=["GM107"])
        finally:
            mcp_server.subprocess.run = saved

    def test_seed_name_and_mcp_agree_for_an_unverified_row(self):
        import mcp_server
        r = stockhal.bind("_nv005937rm", form="obj_gpu", tags=["GM107"])
        self.assertEqual(r["form_status"], "unverified")
        seen = []
        saved = mcp_server.subprocess.run
        data = {"object": "x", "binders": ["_nv005937rm"], "form": "obj_gpu", "form_status": "unverified",
                "object_sha256": "f", "tags": {"GM107": {"slots": {}, "properties": []}}}
        mcp_server.subprocess.run = lambda cmd, **k: (seen.append(cmd), types.SimpleNamespace(
            returncode=0, stdout=json.dumps(data), stderr=""))[1]
        mcp_server._stock_hal_results.clear()
        try:
            mcp_server.t_stock_hal(binder="_nv005937rm", form="obj_gpu", tags=["GM107"])
            mcp_server._stock_hal_results.clear()
            mcp_server.t_stock_hal(binder="_nv005937rm", tags=["GM107"])
        finally:
            mcp_server.subprocess.run = saved
        self.assertIn("--form", seen[0])
        self.assertNotIn("--form", seen[1], "the MCP must not pass a form the caller never named")


class McpProvenanceTests(Env):
    def setUp(self):
        super().setUp()
        import mcp_server
        self.m = mcp_server
        self.saved_run = mcp_server.subprocess.run
        data = {"object": "x", "binders": ["_nv005859rm"], "form": "obj_rm_gpu", "form_status": "verified",
                "form_basis": "BASIS", "classes": ["Therm"], "object_sha256": "f",
                "tags": {"GM107": {"slots": {"8": "_a"}, "properties": []},
                         "GP104": {"slots": {"8": "_b"}, "properties": []}}}
        mcp_server.subprocess.run = lambda cmd, **k: types.SimpleNamespace(
            returncode=0, stdout=json.dumps(data), stderr="")
        mcp_server._stock_hal_results.clear()

    def tearDown(self):
        self.m.subprocess.run = self.saved_run
        super().tearDown()

    def test_slot_and_diff_carry_the_provenance(self):
        for r in (self.m.t_stock_hal(binder="_nv005859rm", tags=["GM107"], slot=8),
                  self.m.t_stock_hal(binder="_nv005859rm", diff=["GM107", "GP104"])):
            self.assertEqual(r["form_status"], "verified")
            self.assertEqual(r["form_basis"], "BASIS")
            self.assertEqual(r["classes"], ["Therm"])

    def test_function_answer_says_how_each_binding_was_produced(self):
        stockhal.bind("ClockManager", tags=["GM107"])
        r = self.m.t_stock_hal(function="_nv_slot", tags=["GM107"])
        self.assertTrue(r["bindings"])
        for b in r["bindings"]:
            self.assertIn(b["form_status"], ("verified", "unverified", "inferred"))
            self.assertIn("form", b)
        self.assertIn("form_status", r)


class HygieneTests(unittest.TestCase):
    # The forbidden words are assembled so that this file does not contain them.
    WORDS = [re.compile(w, re.I) for w in ("cl" + "aude", "son" + "net", r"\bj" + "ob\\b", "work" + "er", "coordi" + "nator",
                                            "vbl-" + "binders", r"\bbr" + "ief\\b", r"\bm" + "odel [0-9]", "an" + "thropic", "code" + "x")]
    PATHS = ("/home/", "/tmp/", "wk/", ".o" + "ut/")

    def files(self):
        out = [os.path.join(ROOT, "vbioslab", n) for n in ("binder_forms.json", "stock_prerequisites.json")]
        out += [os.path.join(ROOT, "docs", n) for n in ("stock-prerequisites.md", "stock-hal.md")]
        out += [os.path.join(HERE, n) for n in ("test_stockhal_forms.py", "test_stockhal_review.py")]
        return out

    def test_no_internal_wording_or_private_path_in_what_this_change_adds(self):
        for p in self.files():
            with open(p) as f:
                for n, line in enumerate(f, 1):
                    for rx in self.WORDS:
                        self.assertIsNone(rx.search(line), (os.path.basename(p), n, line.strip()[:80]))
                    if not p.endswith("stock-hal.md"):   # one older line there names a /tmp path
                        for bad in self.PATHS:
                            if bad in line and not p.endswith(".py"):
                                self.fail((os.path.basename(p), n, bad))


class DiscoveryScoringTests(Env):
    def test_discovery_tracks_writes_so_property_bytes_count(self):
        stockhal.discover_seed("Perf", ["GM107"])
        self.assertTrue(FakeRunner.kwargs)
        self.assertTrue(all(k.get("track_writes") for k in FakeRunner.kwargs))


class ClassCheckTests(Env):
    def test_class_of_a_binder_without_a_row_comes_from_the_nvoc_table(self):
        with self.assertRaisesRegex(ValueError, "not of Therm"):
            stockhal.bind("_nv005937rm", form="obj_gpu_rm", on_class="Therm", tags=["GM107"])

    def test_unknown_class_with_on_class_is_flagged_not_silent(self):
        r = stockhal.bind("_nv_not_recorded", form="obj_gpu", on_class="Therm", tags=["GM107"])
        self.assertIn("not checked", r["class_check"])

    def test_known_plus_unknown_sequence_is_flagged(self):
        with self.assertRaisesRegex(ValueError, "no recorded call form"):
            stockhal.bind("_nv006048rm,_nv_not_recorded", tags=["GM107"])
        r = stockhal.bind("_nv006048rm,_nv_not_recorded", form="obj_gpu", tags=["GM107"])
        self.assertIn("not known", r["class_check"])
        self.assertEqual(r["form_status"], "unverified")


class LoadValidationTests(unittest.TestCase):
    def row(self, **k):
        r = {"binder": "_x", "classes": ["C"], "role": "hal", "form": "obj_gpu", "status": "unverified", "reason": "r"}
        r.update(k)
        return r

    def test_bad_rows_fail_loudly(self):
        v = stockhal.validate_rows
        v([self.row()])
        for bad, msg in (([self.row(), self.row()], "duplicate"),
                         ([self.row(form="obj_typo")], "form"),
                         ([self.row(status="maybe")], "status"),
                         ([{"binder": "_y"}], "missing"),
                         ([self.row(status="verified")], "provenance"),
                         ([self.row(reason=None)], "reason"),
                         ([self.row(classes="Therm")], "classes"),
                         (["not a row"], "row")):
            with self.assertRaisesRegex(ValueError, msg):
                v(bad)


class SequenceFormTests(Env):
    def test_invalid_form_in_a_sequence_is_refused_before_running(self):
        with self.assertRaisesRegex(ValueError, "form must be one of"):
            stockhal.bind("_nv_a,_nv_b", form="obj_typo", tags=["GM107"])
        self.assertEqual(FakeRunner.calls, [])
        self.assertFalse(os.path.isdir(self.cache))


if __name__ == "__main__":
    unittest.main()
