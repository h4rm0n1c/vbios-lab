"""stock_callsites, stock_field_writers and stock_register_refs never build the callsite index during a lookup.

A cold build scans every .text function of the stock object (152 s measured for 580.178.04, over the 60 s request
budget). Lookups on a missing or stale index answer not_available, name the preparation command and say what the
cache holds; `python3 -m vbioslab callsites-prepare` builds it. Rows below use the real index row shapes.
"""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import mcp_server  # noqa: E402
import registers  # noqa: E402
import stockhal  # noqa: E402
import tools_callsites  # noqa: E402

COMMAND = "python3 -m vbioslab callsites-prepare"
SCHEMA = 8   # tools_callsites._INDEX_SCHEMA in 0.9.1; written out so this file also loads against 0.9.0 code


def no_build(_obj):
    raise AssertionError("lookup started a cold callsite index build")


# One row of each kind as the 580.178.04 index stores them (schema 8).
SITE = {"caller": "_nv045880rm", "displacement": 0xef8, "instruction": 0x6ab5c3e, "kind": "call", "register": "RAX",
        "receiver": {"class": None, "provenance": "unresolved: receiver register is not derived from a known GPU child offset"}}
WRITER = {"base": "RDI", "caller": "_nv045880rm", "displacement": 0x10, "immediate": None, "index": None,
          "instruction": 0x6ab5c20, "mnemonic": "mov", "scale": 1, "width": 8}
REF = {"access": "write", "address": 0x10a004, "address_evidence": "linear_predecessor_candidate",
       "argument_evidence": "sampled", "argument_register": "ECX", "caller": "_nv052215rm", "expression": None,
       "helper": "_nv053912rm", "instruction": 0x6c7f1e5, "kind": "tail", "status": "candidate"}


def index_for(digest):
    return {"schema": SCHEMA, "object_sha256": digest, "image_base": 0x616f810, "sites": [dict(SITE)],
            "field_writers": [dict(WRITER)], "register_refs": [dict(REF)], "evidence": "candidates"}


class Isolated(unittest.TestCase):
    """A stock object and an empty callsite cache in a temporary directory."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.obj = os.path.join(self.td.name, "nv-kernel.o_binary")
        Path(self.obj).write_bytes(b"\x7fELF stock stand-in")
        self.digest = hashlib.sha256(b"\x7fELF stock stand-in").hexdigest()
        self.cache_dir = os.path.join(self.td.name, "callsites")
        for p in (patch.object(tools_callsites.stockhal, "configured", return_value={"stock_object": self.obj}),
                  patch.dict(os.environ, {"VBIOSLAB_CALLSITES_CACHE": self.cache_dir})):
            p.start()
            self.addCleanup(p.stop)
        tools_callsites._PROCESS_INDEX.clear()
        tools_callsites._PROCESS_SIGNATURES.clear()
        self.addCleanup(tools_callsites._PROCESS_INDEX.clear)
        self.addCleanup(tools_callsites._PROCESS_SIGNATURES.clear)

    def cache_file(self):
        return Path(self.cache_dir, f"{self.digest}.schema{SCHEMA}.json")

    def legacy_file(self):
        return Path(self.cache_dir, self.digest + ".json")

    def lookups(self):
        return {"slot": lambda: tools_callsites.t_stock_callsites(slot="0xef8"),
                "caller": lambda: tools_callsites.t_stock_callsites(caller="_nv045880rm"),
                "function": lambda: tools_callsites.t_stock_callsites(function="_nv030444rm"),
                "slot+object": lambda: tools_callsites.t_stock_callsites(slot="0xef8", object="MemorySystem"),
                "field_writers": lambda: tools_callsites.t_stock_field_writers("0x10"),
                "register_refs": lambda: tools_callsites.t_stock_register_refs("0x10a004")}


class ColdLookupTests(Isolated):
    def test_cold_lookups_answer_not_available_without_building(self):
        with patch.object(tools_callsites, "_build_index", side_effect=no_build):
            for name, lookup in self.lookups().items():
                with self.subTest(lookup=name):
                    answer = lookup()
                    self.assertEqual(answer["evidence_status"], "not_available")
                    self.assertEqual(answer["prepare"], COMMAND)
                    self.assertIn(COMMAND, answer["reason"])
                    self.assertIn("not an answer that no call sites exist", answer["reason"])
                    self.assertEqual(answer["index"]["status"], "absent")
                    self.assertEqual(answer["index"]["object_sha256"], self.digest)
                    self.assertNotIn("callsites", answer)
                    self.assertNotIn("writers", answer)

    def test_other_schema_file_at_the_legacy_name_is_ignored_and_kept(self):
        # The 0.9.0 cache (schema 7) at the old name must not make this schema's reader stale, and must never be
        # overwritten: a schema-8 lookup reads only its own file.
        os.makedirs(self.cache_dir)
        legacy = self.legacy_file()
        content = json.dumps({"schema": SCHEMA - 1, "object_sha256": self.digest, "sites": [SITE],
                              "field_writers": [], "register_refs": []})
        legacy.write_text(content)
        with patch.object(tools_callsites, "_build_index", side_effect=no_build):
            answer = tools_callsites.t_stock_callsites(function="_nv030444rm")
        self.assertEqual(answer["evidence_status"], "not_available")
        self.assertEqual(answer["index"]["status"], "absent")
        self.assertNotIn("found", answer["index"])
        self.assertEqual(legacy.read_text(), content, "another schema's file is never rewritten")
        self.assertFalse(self.cache_file().exists(), "a lookup adopts or writes nothing here")

    def test_same_schema_legacy_index_is_adopted_by_copy(self):
        # The expensive artefact survives the naming change: a copy under the schema name, the old file kept.
        os.makedirs(self.cache_dir)
        legacy = self.legacy_file()
        content = json.dumps(index_for(self.digest))
        legacy.write_text(content)
        with patch.object(tools_callsites, "_build_index", side_effect=no_build):
            answer = tools_callsites.t_stock_callsites(slot="0xef8")
        self.assertEqual(answer["callsites"][0]["caller"], "_nv045880rm")
        self.assertEqual(legacy.read_text(), content, "the legacy file is kept")
        self.assertEqual(self.cache_file().read_text(), content, "adopted by copy under the schema name")

    def test_nv_register_stock_static_names_the_preparation_command(self):
        with patch.object(tools_callsites, "_build_index", side_effect=no_build), \
             patch.object(registers, "register", return_value={"address": "0x10a004"}), \
             patch.object(registers, "traces_meta", return_value=[]):
            row = mcp_server.t_register(address="0x10a004", chip="GM107", sources=["stock_static"])
        self.assertEqual(row["stock_static"]["evidence_status"], "not_available")
        self.assertEqual(row["stock_static"]["prepare"], COMMAND)

    def test_function_partial_bindings_name_the_preparation_command(self):
        os.makedirs(self.cache_dir)
        self.cache_file().write_text(json.dumps(index_for(self.digest)))
        searched = {"function": "_nv030444rm", "evidence_status": "partial", "bindings": [
                        {"object": "MemorySystem", "slot": "0xef8", "tags": ["GM107"], "form": "gpu",
                         "form_status": "verified"}],
                    "coverage": {"requested_tags": ["GM107"], "objects_searched": 50, "objects_complete": 5,
                                 "uncached": ["MemoryManager"]},
                    "run_missing": "45 objects have no run on some requested tags, so the function may be bound "
                                   "there; call again with run_missing=true to run them (estimate about 214 s, "
                                   "cached afterwards) or narrow tags"}
        with patch.object(mcp_server, "t_stock_hal", return_value=searched):
            answer = tools_callsites.t_stock_callsites(function="_nv030444rm")
        self.assertEqual(answer["evidence_status"], "partial")
        self.assertEqual(len(answer["callsites_slot_candidates"]), 1)   # receiver unresolved: a slot candidate
        self.assertIn(COMMAND, answer["prepare"])


class PrepareTests(Isolated):
    def index(self):
        return index_for(self.digest)

    def test_prepare_builds_once_then_lookups_read_it(self):
        complete = {"status": "complete", "objects_searched": 50, "objects_complete": 50}
        with patch.object(tools_callsites, "_build_index", side_effect=lambda _obj: self.index()) as build, \
             patch.object(tools_callsites, "_bindings", return_value=complete), \
             contextlib.redirect_stderr(io.StringIO()):
            report = tools_callsites.prepare()
            again = tools_callsites.prepare()
        build.assert_called_once()
        self.assertTrue(report["ready"])
        self.assertEqual(report["index"]["status"], "prepared")
        self.assertEqual((report["index"]["sites"], report["index"]["field_writers"], report["index"]["register_refs"]),
                         (1, 1, 1))
        self.assertEqual(report["index"]["built_at_source"], "recorded at build")
        self.assertTrue(again["ready"])
        saved = json.loads(self.cache_file().read_text())
        self.assertEqual(saved["built"]["object"], os.path.realpath(self.obj))
        self.assertFalse(self.legacy_file().exists(), "prepare writes only the schema-specific name")
        # A new server process reads the prepared file and builds nothing.
        tools_callsites._PROCESS_INDEX.clear()
        with patch.object(tools_callsites, "_build_index", side_effect=no_build):
            rows = tools_callsites.t_stock_callsites(slot="0xef8")
            refs = tools_callsites.t_stock_register_refs("0x10a004")
        self.assertEqual([r["caller"] for r in rows["callsites"]], ["_nv045880rm"])
        self.assertEqual(refs["writers"], ["_nv052215rm"])

    def test_warm_slot_answer_keeps_its_keys(self):
        os.makedirs(self.cache_dir)
        self.cache_file().write_text(json.dumps(self.index()))
        with patch.object(tools_callsites, "_build_index", side_effect=no_build):
            answer = tools_callsites.t_stock_callsites(slot="0xef8")
        # 0.9.1 consumer review #10: a slot answer also states its evidence_status, scope, counts and that
        # direct calls are not indexed; nothing from preparation or readiness leaks into it.
        self.assertEqual(sorted(answer), ["callsites", "counts", "direct_calls", "evidence", "evidence_status",
                                          "object", "scope", "slot"])
        self.assertEqual(answer["callsites"][0]["instruction"], "0x6ab5c3e")

    def test_status_reports_readiness_and_builds_nothing(self):
        out = io.StringIO()
        with patch.object(tools_callsites, "_build_index", side_effect=no_build), \
             patch.object(tools_callsites, "_bindings", return_value={"status": "partial", "objects_complete": 5}), \
             contextlib.redirect_stdout(out):
            rc = tools_callsites.main(["--status"])
        report = json.loads(out.getvalue())
        self.assertEqual(rc, 1)            # README: exit status 1 means something is still not prepared
        self.assertFalse(report["ready"])
        self.assertEqual(report["index"]["status"], "absent")
        self.assertEqual(report["prepare"], COMMAND)


def _configured():
    paths = stockhal.configured()
    return all(paths.get(k) and os.path.exists(paths[k]) for k in ("stock_object", "unicorn_python"))


@unittest.skipUnless(_configured(), "stock object and Unicorn Python are not configured")
class ConfiguredColdTests(unittest.TestCase):
    """The qualification's realistic call on the real stock object with an empty callsite cache."""

    def test_realistic_function_lookup_is_fast_and_names_the_command(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"VBIOSLAB_CALLSITES_CACHE": td}), \
             patch.object(tools_callsites, "_build_index", side_effect=no_build):
            tools_callsites._PROCESS_INDEX.clear()
            started = time.monotonic()
            answer = tools_callsites.t_stock_callsites(function="_nv030444rm")
            seconds = time.monotonic() - started
            tools_callsites._PROCESS_INDEX.clear()
        self.assertEqual(answer["evidence_status"], "not_available")
        self.assertEqual(answer["index"]["object_sha256"], hashlib.sha256(
            Path(stockhal.configured()["stock_object"]).read_bytes()).hexdigest())
        self.assertLess(seconds, 30)

    def test_cli_status_on_an_empty_cache(self):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ, VBIOSLAB_CALLSITES_CACHE=td)
            out = subprocess.run([sys.executable, "-m", "vbioslab", "callsites-prepare", "--status"],
                                 cwd=os.path.join(HERE, ".."), env=env, capture_output=True, text=True, timeout=300)
            self.assertEqual(os.listdir(td), [])
        self.assertEqual(out.returncode, 1, out.stderr)    # not ready: README's exit status 1 (upgrade D4)
        report = json.loads(out.stdout)
        self.assertEqual(report["index"]["status"], "absent")
        self.assertIn(report["bindings"]["status"], ("complete", "partial"))
        self.assertEqual(report["prepare"], COMMAND)


if __name__ == "__main__":
    unittest.main()
