"""0.9.1 recovery regressions for stock HAL answers: C8 (function= chip coverage), C9 (diff with chips that did not
run; fields leaking through the result cache), F16 (stock_control dossier errors, decoder revision), one meaning
per label, and the stock_gpu_children reply size.

Shapes come from real runs: binder rows as stockhal.bind writes them (slot offset -> stock function name,
not_executed text from Runner.execute), the Perf slot 0x138 = _nv050393rm binding of the 0.9.0 reproduction, the
GitHub cache exactly as evidence_index.refresh writes it (schema 1: no state, no diff), ripgrep's exit status 2,
and child records with the keys nvoc._run_gpu returns. Tests that need the configured stock object and Unicorn
Python are skipped by name when those are missing.
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import stockhal  # noqa: E402
import mcp_server  # noqa: E402
import tools_nvoc  # noqa: E402


PERF_SLOT, PERF_FUNCTION = 0x138, "_nv050393rm"   # 0.9.0 reproduction: Perf binds it at 0x138 on GM107..GV100


class SlotRunner:
    """Stands in for stockhal.Runner: every binder installs PERF_FUNCTION at PERF_SLOT on every chip."""
    addr2name = {0x10001000: PERF_FUNCTION}
    written = set()
    calls = []

    def __init__(self, *a, **k):
        pass

    def execute(self, binders, form, tag):
        SlotRunner.calls.append((list(binders), tag))
        raw = bytearray(0x200)
        struct.pack_into("<Q", raw, PERF_SLOT, 0x10001000)
        return raw


class StockEnv(unittest.TestCase):
    """A private stock object, cache and Unicorn path; the live cache is never read or written."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.obj = os.path.join(self.tmp.name, "object")
        with open(self.obj, "wb") as f:
            f.write(b"stock object stand-in")
        self.py = os.path.join(self.tmp.name, "python")
        open(self.py, "w").close()
        self.saved = (stockhal.Runner, stockhal.configured, os.environ.get("VBIOSLAB_STOCKHAL_CACHE"),
                      mcp_server.subprocess.run)
        stockhal.Runner = SlotRunner
        stockhal.configured = lambda: {"stock_object": self.obj, "unicorn_python": self.py, "nvdriver": None}
        os.environ["VBIOSLAB_STOCKHAL_CACHE"] = os.path.join(self.tmp.name, "cache")
        SlotRunner.calls = []
        stockhal._FUNCTION_INDEX_CACHE.clear()
        mcp_server._stock_hal_results.clear()

    def tearDown(self):
        stockhal.Runner, stockhal.configured, cache, mcp_server.subprocess.run = self.saved
        if cache is None:
            os.environ.pop("VBIOSLAB_STOCKHAL_CACHE", None)
        else:
            os.environ["VBIOSLAB_STOCKHAL_CACHE"] = cache
        stockhal._FUNCTION_INDEX_CACHE.clear()
        mcp_server._stock_hal_results.clear()
        self.tmp.cleanup()

    def run_in_process(self):
        """mcp_server starts `python -I stockhal.py NAME --tags ...`; run the same bind() in this process."""
        started = []

        def fake_run(cmd, **_kw):
            name = cmd[3]
            tags = cmd[cmd.index("--tags") + 1:]
            started.append((name, tags))
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    stockhal.main([name, "--tags", *tags])
            except Exception as exc:  # the real process prints the error and exits 1
                return types.SimpleNamespace(returncode=1, stdout="", stderr=f"{type(exc).__name__}: {exc}")
            return types.SimpleNamespace(returncode=0, stdout=out.getvalue(), stderr="")
        mcp_server.subprocess.run = fake_run
        return started


class FunctionCoverageTests(StockEnv):
    """C8: a function= answer built from a cache that holds only some chips must say so."""

    def test_perf_cached_on_gm107_only_is_partial_not_verified_complete(self):
        stockhal.bind("Perf", tags=["GM107"])          # what the live cache held: Perf on GM107 only
        r = mcp_server.t_stock_hal(function=PERF_FUNCTION)
        perf = [b for b in r["bindings"] if b["object"] == "Perf"]
        self.assertEqual(perf[0]["tags"], ["GM107"])
        self.assertEqual(r["evidence_status"], "partial")
        self.assertEqual(r["coverage"]["partial"]["Perf"], stockhal.ALL_TAGS[1:])
        self.assertEqual(perf[0]["not_run_tags"], stockhal.ALL_TAGS[1:])
        self.assertIn("run_missing=true", r["run_missing"])

    def test_objects_without_a_form_are_listed_with_why(self):
        r = mcp_server.t_stock_hal(function=PERF_FUNCTION, tags=["GM107"])
        c = r["coverage"]
        self.assertIn("Fan", c["needs_discovery"])
        self.assertIn("OBJVOLT", c["uncached"])
        self.assertEqual(r["evidence_status"], "partial")
        self.assertEqual(c["objects_searched"], c["objects_complete"] + sum(
            len(c.get(k, ())) for k in ("partial", "uncached", "needs_discovery", "not_runnable")))

    def test_run_missing_fills_every_runnable_object_then_answers_completely(self):
        started = self.run_in_process()
        stockhal.bind("Perf", tags=["GM107"])
        r = mcp_server.t_stock_hal(function=PERF_FUNCTION, tags=["GM107", "GM204", "GP104", "GV100"], run_missing=True)
        self.assertIn(("Perf", ["GM204", "GP104", "GV100"]), started)     # only the missing chips of Perf
        perf = [b for b in r["bindings"] if b["object"] == "Perf"]
        self.assertEqual(perf[0]["tags"], ["GM107", "GM204", "GP104", "GV100"])
        self.assertNotIn("not_run_tags", perf[0])
        self.assertIn("Perf", r["runs"])
        c = r["coverage"]
        left = [o for k in ("partial", "uncached", "needs_discovery", "not_runnable") for o in c.get(k, ())]
        for name in left:   # anything still missing says why (its run, or the resolver's refusal)
            self.assertTrue(name in c.get("not_runnable", {}) or name in r["runs"], name)
        self.assertEqual(r["evidence_status"], "partial" if left else "found")
        again = mcp_server.t_stock_hal(function=PERF_FUNCTION, tags=["GM107", "GM204", "GP104", "GV100"])
        self.assertEqual(again["evidence_status"], r["evidence_status"])
        self.assertNotIn("run_missing", again if not left else {})

    def test_complete_coverage_and_no_binding_is_not_found_with_scope(self):
        self.run_in_process()
        r = mcp_server.t_stock_hal(function="_nv000000rm", tags=["GM107"], run_missing=True)
        if any(k in r["coverage"] for k in ("partial", "uncached", "needs_discovery", "not_runnable")):
            self.assertEqual(r["evidence_status"], "partial")
        else:
            self.assertEqual(r["evidence_status"], "not_found")
        self.assertIn("objects", r["scope"])

    def test_function_refuses_arguments_it_would_ignore(self):
        with self.assertRaisesRegex(ValueError, "do not apply"):
            mcp_server.t_stock_hal(function=PERF_FUNCTION, object="Perf")
        with self.assertRaisesRegex(ValueError, "run_missing applies only to function"):
            mcp_server.t_stock_hal(object="Perf", run_missing=True)

    def test_stock_callsites_function_carries_the_same_coverage(self):
        import tools_callsites
        stockhal.bind("Perf", tags=["GM107"])
        index = {"sites": [{"displacement": PERF_SLOT, "caller": "_nv000001rm", "instruction": 0x10}],
                 "evidence": "scan [I]"}
        with mock.patch.object(tools_callsites, "_index", return_value=index):
            r = tools_callsites.t_stock_callsites(function=PERF_FUNCTION)
        # A site with no resolved receiver is a slot candidate (0.9.1 consumer review #4: three groups).
        self.assertEqual(len(r["callsites_slot_candidates"]), 1)
        self.assertEqual(r["evidence_status"], "partial")
        self.assertIn("Perf", r["binding_coverage"]["partial"])
        self.assertEqual(r["callsites_slot_candidates"][0]["bindings"],
                         [{"object": "Perf", "slot": "0x138", "tags": ["GM107"]}])


def _not_executed(binder):
    # Runner.execute's text, as bind() stores it for a chip whose run raised.
    return (f"not executed: {binder} failed at 0x1006e2a4 (_nv012345rm): Invalid memory read "
            "(UC_ERR_READ_UNMAPPED)")


class DiffAndFieldsTests(StockEnv):
    """C9: a chip that did not run is neither 'same' nor 'different'; fields do not leak between requests."""

    def serve(self, tags, form_status="verified"):
        data = {"object": "_nv005859rm", "binders": ["_nv005859rm"], "form": "obj_rm_gpu", "forms": {},
                "form_status": form_status, "form_basis": "BASIS", "classes": ["Therm"], "object_sha256": "f",
                "evidence": "executed stock binder in Unicorn [D]", "tags": tags}
        mcp_server.subprocess.run = lambda cmd, **k: types.SimpleNamespace(
            returncode=0, stdout=json.dumps(data), stderr="")

    def test_diff_with_one_chip_not_executed_is_refused(self):
        self.serve({"GM107": {"slots": {"8": "_nv006000rm", "16": "_nv006001rm"}, "properties": []},
                    "GP104": {"not_executed": _not_executed("_nv005859rm")}})
        with self.assertRaisesRegex(RuntimeError, "diff refused: not executed on GP104"):
            mcp_server.t_stock_hal(binder="_nv005859rm", diff=["GM107", "GP104"])

    def test_diff_with_both_chips_not_executed_is_refused(self):
        self.serve({"GM107": {"not_executed": _not_executed("_nv005859rm")},
                    "GP104": {"not_executed": _not_executed("_nv005859rm")}})
        with self.assertRaisesRegex(RuntimeError, "diff refused"):
            mcp_server.t_stock_hal(binder="_nv005859rm", diff=["GM107", "GP104"])

    def test_diff_of_two_executed_chips_states_found_or_not_found(self):
        same = {"slots": {"8": "_nv006000rm"}, "properties": [{"offset": 32, "hex": "01"}]}
        self.serve({"GM107": copy.deepcopy(same), "GP104": copy.deepcopy(same)})
        r = mcp_server.t_stock_hal(binder="_nv005859rm", diff=["GM107", "GP104"])
        self.assertEqual((r["evidence_status"], r["differing_slots"]), ("not_found", []))
        self.assertIn("both executed runs", r["scope"])

    def test_all_chips_not_executed_is_not_available(self):
        self.serve({"GM107": {"not_executed": _not_executed("_nv005859rm")}})
        r = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"])
        self.assertEqual(r["evidence_status"], "not_available")
        s = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"], slot=8)
        self.assertEqual(s["evidence_status"], "not_available")
        self.assertIn("GM107", s["not_executed"])

    def test_some_chips_not_executed_is_partial(self):
        self.serve({"GM107": {"slots": {"8": "_nv006000rm"}, "properties": []},
                    "GP104": {"not_executed": _not_executed("_nv005859rm")}})
        r = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107", "GP104"])
        self.assertEqual(r["evidence_status"], "partial")
        self.assertEqual(list(r["not_executed"]), ["GP104"])

    def test_fields_do_not_leak_into_a_later_request(self):
        self.serve({"GM107": {"slots": {"8": "_nv006000rm"}, "properties": [{"offset": 32, "hex": "0102"}]}})
        with_fields = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"], fields=["0x20"])
        self.assertEqual(with_fields["tags"]["GM107"]["fields"][0]["value"], "0x01")
        later = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"])
        self.assertNotIn("fields", later["tags"]["GM107"])
        cached = next(iter(mcp_server._stock_hal_results.values()))
        self.assertNotIn("fields", cached["tags"]["GM107"])
        self.assertNotIn("slots", cached)          # derived views stay out of the shared cache too


class LabelTests(StockEnv):
    """One meaning per label across stock_hal views, stock_gpu_hal_slot and stock_gpu_children."""

    def test_tag_follows_form_status_in_every_view(self):
        rows = {"GM107": {"slots": {"8": "_nv006000rm"}, "properties": [{"offset": 32, "hex": "01"}]},
                "GP104": {"slots": {"8": "_nv006001rm"}, "properties": []}}
        for status, tag in (("verified", "[D]"), ("unverified", "[I]"), ("inferred", "[I]")):
            mcp_server._stock_hal_results.clear()
            DiffAndFieldsTests.serve(self, copy.deepcopy(rows), status)
            answers = [mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107", "GP104"]),
                       mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"], slot=8),
                       mcp_server.t_stock_hal(binder="_nv005859rm", diff=["GM107", "GP104"])]
            for a in answers:
                self.assertEqual(a["form_status"], status)
                self.assertTrue(a["evidence"].endswith(tag), (status, a["evidence"]))
            f = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"], fields=[32])
            self.assertTrue(f["tags"]["GM107"]["fields"][0]["evidence"].endswith(tag))

    def test_library_bind_labels_an_unverified_form_inferential(self):
        r = stockhal.bind("_nv005937rm", tags=["GM107"])          # recorded, unverified row
        self.assertEqual((r["form_status"], r["evidence"][-3:]), ("unverified", "[I]"))
        r = stockhal.bind("_nv005859rm", tags=["GM107"])          # verified row
        self.assertEqual((r["form_status"], r["evidence"][-3:]), ("verified", "[D]"))

    def test_gpu_tools_label_the_gpu_binder_as_stock_hal_does(self):
        hal = stockhal.bind("_nv005978rm", tags=["GM107"])
        with mock.patch.object(tools_nvoc.nvoc, "gpu_hal_slot", return_value={
                "slot": "0x2e0", "tags": {"GM107": {"function": "_nv030444rm", "address": "0x1607a2c0"},
                                          "GV100": {"function": None, "address": None}},
                "evidence": "stock _nv005978rm GPU HAL binder executed in Unicorn [D]"}):
            slot = tools_nvoc.stock_gpu_hal_slot("0x2e0", ["GM107", "GV100"])
        self.assertEqual(slot["form_status"], hal["form_status"])
        self.assertEqual(slot["evidence"][-3:], hal["evidence"][-3:])
        self.assertEqual(slot["tags"]["GV100"]["evidence_status"], "not_found")
        with mock.patch.object(tools_nvoc.nvoc, "gpu_children", return_value=_children_reply(["GM107"], 3)):
            kids = tools_nvoc.stock_gpu_children(["GM107"])
        self.assertEqual((kids["form_status"], kids["evidence"][-3:]), (hal["form_status"], hal["evidence"][-3:]))


def _children_reply(tags, per_tag):
    """nvoc.gpu_children's reply shape (keys of nvoc._run_gpu plus _with_gpu_fields)."""
    out = {}
    for i, tag in enumerate(tags):
        children = [{"class_id": f"0x{0x800000 + n:x}", "name": f"Class{n}", "instances": 1,
                     "descriptor_address": f"0x{0x160b5820 + 0x80 * n:x}", "gpu_offset": f"0x{0x2000 + 8 * n:x}",
                     "hal_binders": ["_nv005997rm", "_nv006028rm"]} for n in range(per_tag)]
        out[tag] = {"tag": tag, "chip_index": f"0x{0x18 + i:x}", "gpu_hal_slot": "0x2e0",
                    "gpu_hal_function": "_nv030444rm", "count": per_tag, "children": children,
                    "evidence": "stock _nv005978rm and returned child-list function executed in Unicorn [D]"}
    return {"object_sha256": "0" * 64, "tags": out}


class GpuChildrenPagingTests(unittest.TestCase):
    """The default reply was 207,659 bytes (12 tags, 851 children); it is now bounded and pages losslessly."""

    def setUp(self):
        patcher = mock.patch.object(tools_nvoc.nvoc, "gpu_children",
                                    side_effect=lambda tags=None: _children_reply(tags or stockhal.ALL_TAGS, 72))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_default_reply_is_bounded(self):
        r = tools_nvoc.stock_gpu_children()
        self.assertEqual((r["total_rows"], r["returned"], r["next_offset"]), (12 * 72, 100, 100))
        self.assertLess(len(json.dumps(r, indent=1)), 32 * 1024)
        self.assertEqual(set(r["tags"]), set(stockhal.ALL_TAGS))
        self.assertEqual(r["tags"]["GM107"]["count"], 72)

    def test_pages_reconstruct_every_row_once(self):
        seen, offset = [], 0
        while offset is not None:
            page = tools_nvoc.stock_gpu_children(offset=offset, limit=250)
            seen.extend((row["tag"], row["class_id"]) for row in page["rows"])
            offset = page["next_offset"]
        expected = [(t, f"0x{0x800000 + n:x}") for t in stockhal.ALL_TAGS for n in range(72)]
        self.assertEqual(seen, expected)

    def test_out_of_range_paging_is_an_error_not_a_clamp(self):
        for kw in ({"limit": 0}, {"limit": 5000}, {"offset": -1}, {"offset": 10_000}, {"limit": "many"}):
            with self.assertRaises(ValueError, msg=kw):
                tools_nvoc.stock_gpu_children(**kw)


class ControlDossierTests(unittest.TestCase):
    """F16: ripgrep and GitHub-cache failures are reported, not shown as 'no matches'/'no open PRs'."""

    def dossier(self, github_payload, rg_result, write_cache=True):
        import evidence_index
        stock_result = {"query": "0x20809001", "controls": [{"id": 545849345, "handler": "_nv057541rm"}]}
        with tempfile.TemporaryDirectory() as tmp:
            cache = os.path.join(tmp, "github.json")
            if write_cache:
                with open(cache, "w") as f:
                    f.write(github_payload if isinstance(github_payload, str) else json.dumps(github_payload))
            with mock.patch.object(stockhal, "stock_controls", return_value=dict(stock_result)), \
                 mock.patch.object(stockhal, "configured", return_value={"nvdriver_src": tmp}), \
                 mock.patch.object(evidence_index, "_github_cache_path", return_value=__import__("pathlib").Path(cache)), \
                 mock.patch.object(evidence_index, "CFG", {"github_repo": "org/repo"}), \
                 mock.patch.object(mcp_server.shutil, "which", return_value="/usr/bin/rg"), \
                 mock.patch.object(mcp_server.subprocess, "run", return_value=rg_result):
                return mcp_server.t_stock_control("0x20809001", dossier=True)["dossier"]

    # evidence_index.refresh's item (cache schema 1): no state, no diff.
    REAL_ITEM = {"number": 1833, "title": "Pascal cold POST", "body": "", "html_url": "https://github.com/o/r/pull/1833",
                 "author": "someone", "updated_at": "2026-12-17T00:00:00Z", "is_pull_request": True, "comments": []}

    def test_ripgrep_error_is_reported(self):
        rg = subprocess.CompletedProcess(["rg"], 2, stdout="",
                                         stderr="rg: /src/private: Permission denied (os error 13)\n")
        d = self.dossier({"schema": 1, "updated_at": "2026-12-19T21:36:06Z", "items": []}, rg)
        self.assertEqual(d["source_locations_status"], "not_available")
        self.assertIn("Permission denied", d["source_search_errors"]["_nv057541rm"])

    def test_ripgrep_no_match_is_not_found_with_scope(self):
        rg = subprocess.CompletedProcess(["rg"], 1, stdout="", stderr="")
        d = self.dossier({"schema": 1, "updated_at": "2026-12-19T21:36:06Z", "items": []}, rg)
        self.assertEqual(d["source_locations_status"], "not_found")
        self.assertIn("source_locations_scope", d)

    def test_unreadable_github_cache_is_reported(self):
        rg = subprocess.CompletedProcess(["rg"], 1, stdout="", stderr="")
        d = self.dossier('{"schema": 1, "items": [', rg)
        self.assertEqual(d["open_prs_status"], "not_available")
        self.assertIn("could not be read", d["github_cache_error"])

    def test_missing_github_cache_is_reported(self):
        rg = subprocess.CompletedProcess(["rg"], 1, stdout="", stderr="")
        d = self.dossier(None, rg, write_cache=False)
        self.assertEqual(d["open_prs_status"], "not_available")
        self.assertIn("evidence_refresh", d["github_cache_error"])

    def test_real_cache_schema_without_state_cannot_answer_open_prs(self):
        rg = subprocess.CompletedProcess(["rg"], 1, stdout="", stderr="")
        d = self.dossier({"schema": 1, "repo": "o/r", "updated_at": "2026-12-19T21:36:06Z",
                          "items": [self.REAL_ITEM]}, rg)
        self.assertEqual(d["open_prs_status"], "not_available")
        self.assertIn("no state", d["open_prs_reason"])

    def test_open_pr_without_diff_is_partial(self):
        rg = subprocess.CompletedProcess(["rg"], 1, stdout="", stderr="")
        d = self.dossier({"updated_at": "2026-12-19T21:36:06Z", "items": [dict(self.REAL_ITEM, state="OPEN")]}, rg)
        self.assertEqual(d["open_prs_status"], "partial")
        self.assertEqual(d["open_prs_coverage"]["open_without_cached_diff"], 1)


DECODER = r'''
import argparse, json, pathlib
ap = argparse.ArgumentParser(); ap.add_argument("obj"); ap.add_argument("--names"); ap.add_argument("--out")
a = ap.parse_args()
pathlib.Path(a.out).write_text(json.dumps({"methods": [{"id": 0x20809001, "handler": "HANDLER", "class": 1}],
                                           "class_defs": [{"classId": 1, "name": "Subdevice"}]}))
'''


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class DecoderRevisionTests(unittest.TestCase):
    """F16: the reported decoder revision is the one that produced the cached table; the key includes the decoder."""

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        return subprocess.run(["git", "-C", self.src, *args], check=True, capture_output=True, text=True, env=env).stdout.strip()

    def write_decoder(self, handler):
        with open(os.path.join(self.src, "tools", "decode_rmapi_tables.py"), "w") as f:
            f.write(DECODER.replace("HANDLER", handler))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "nvdriver")
        os.makedirs(os.path.join(self.src, "tools"))
        self.git("init", "-q")
        self.write_decoder("_nv057541rm")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "decoder")
        self.obj = os.path.join(self.tmp.name, "object")
        with open(self.obj, "wb") as f:
            f.write(b"object")
        self.saved = (stockhal.configured, os.environ.get("VBIOSLAB_STOCKHAL_CACHE"))
        stockhal.configured = lambda: {"stock_object": self.obj, "unicorn_python": sys.executable,
                                       "nvdriver_src": self.src}
        os.environ["VBIOSLAB_STOCKHAL_CACHE"] = os.path.join(self.tmp.name, "cache")
        stockhal._CONTROL_CACHE.clear()

    def tearDown(self):
        stockhal.configured, cache = self.saved
        if cache is None:
            os.environ.pop("VBIOSLAB_STOCKHAL_CACHE", None)
        else:
            os.environ["VBIOSLAB_STOCKHAL_CACHE"] = cache
        stockhal._CONTROL_CACHE.clear()
        self.tmp.cleanup()

    def test_revision_is_recorded_with_the_entry_and_the_decoder_is_in_the_key(self):
        first_rev = self.git("rev-parse", "HEAD")
        r1 = stockhal.stock_controls("0x20809001")
        self.assertEqual((r1["decoder_revision"], r1["controls"][0]["handler"]), (first_rev, "_nv057541rm"))
        # HEAD moves without touching the decoder: the cached table stands, under the revision that made it.
        with open(os.path.join(self.src, "README"), "w") as f:
            f.write("x")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "unrelated")
        stockhal._CONTROL_CACHE.clear()
        r2 = stockhal.stock_controls("0x20809001")
        self.assertEqual(r2["decoder_revision"], first_rev)
        self.assertEqual(r2["decoder"]["cache_key"], r1["decoder"]["cache_key"])
        # The decoder changes: a new key, a fresh decode, and a dirty revision because it is uncommitted.
        self.write_decoder("_nv099999rm")
        stockhal._CONTROL_CACHE.clear()
        r3 = stockhal.stock_controls("0x20809001")
        self.assertNotEqual(r3["decoder"]["cache_key"], r1["decoder"]["cache_key"])
        self.assertEqual(r3["controls"][0]["handler"], "_nv099999rm")
        self.assertEqual(r3["decoder_revision"], self.git("rev-parse", "HEAD") + "-dirty")

    def test_unknown_control_is_not_found_with_scope(self):
        r = stockhal.stock_controls("0x1")
        self.assertEqual((r["count"], r["evidence_status"]), (0, "not_found"))
        self.assertIn("1 decoded control methods", r["scope"])


def _real_config():
    paths = stockhal.configured()
    return all(paths.get(k) and os.path.exists(paths[k]) for k in ("stock_object", "unicorn_python", "nvdriver"))


@unittest.skipUnless(_real_config(), "stock object, Unicorn Python and nvdriver are not configured")
class RealStockTests(unittest.TestCase):
    """The 0.9.0 reproduction on the configured 580.178.04 object, in a private cache."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = os.environ.get("VBIOSLAB_STOCKHAL_CACHE")
        os.environ["VBIOSLAB_STOCKHAL_CACHE"] = self.tmp.name
        stockhal._FUNCTION_INDEX_CACHE.clear()
        mcp_server._stock_hal_results.clear()

    def tearDown(self):
        if self.saved is None:
            os.environ.pop("VBIOSLAB_STOCKHAL_CACHE", None)
        else:
            os.environ["VBIOSLAB_STOCKHAL_CACHE"] = self.saved
        stockhal._FUNCTION_INDEX_CACHE.clear()
        mcp_server._stock_hal_results.clear()
        self.tmp.cleanup()

    def test_perf_function_answer_is_partial_until_perf_runs_on_every_chip(self):
        tags = ["GM107", "GM204", "GP104", "GV100"]
        mcp_server.t_stock_hal(object="Perf", tags=["GM107"])        # a cache holding Perf on GM107 only
        r = mcp_server.t_stock_hal(function=PERF_FUNCTION, tags=tags)
        perf = [b for b in r["bindings"] if b["object"] == "Perf"]
        self.assertEqual((perf[0]["slot"], perf[0]["tags"]), (f"0x{PERF_SLOT:x}", ["GM107"]))
        self.assertEqual(perf[0]["not_run_tags"], tags[1:])
        self.assertEqual(r["evidence_status"], "partial")
        mcp_server._stock_hal_results.clear()
        mcp_server.t_stock_hal(object="Perf", tags=tags)              # run Perf's missing chips
        r = mcp_server.t_stock_hal(function=PERF_FUNCTION, tags=tags)
        perf = [b for b in r["bindings"] if b["object"] == "Perf"]
        self.assertEqual(perf[0]["tags"], tags)                     # bound on all four (0.9.0 said GM107 only)
        self.assertNotIn("not_run_tags", perf[0])

    def test_gpu_children_default_reply_is_bounded(self):
        r = tools_nvoc.stock_gpu_children()
        size = len(json.dumps(r, indent=1))
        self.assertLess(size, 32 * 1024, size)
        self.assertGreater(r["total_rows"], 800)
        self.assertEqual(r["form_status"], stockhal.form_status("_nv005978rm"))


if __name__ == "__main__":
    unittest.main()
