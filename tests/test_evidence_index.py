"""Offline tests for reverse evidence lookup and incremental GitHub cache refresh."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import evidence_index as ei  # noqa: E402


class NormalizationTests(unittest.TestCase):
    def test_hex_spelling_and_symbol_suffix(self):
        terms = ei._terms("0x0010_0c80")
        self.assertEqual(terms["hexes"], {0x100c80})
        self.assertIsNotNone(ei._line_matches("value = 0X100C80", terms))
        self.assertIsNone(ei._line_matches("value = 0x100c84", terms))
        self.assertEqual(ei._terms("000255")["symbols"], {"_nv000255rm"})
        self.assertEqual(ei._terms("#1771")["issue"], 1771)

    def test_symbol_rank_precedes_address(self):
        terms = ei._terms("_nv031028rm")
        self.assertEqual(ei._line_matches("_nv031028rm handles 0x2e0", terms), 0)

    def test_composite_query_requires_both_parts_and_issue_is_explicit(self):
        terms = ei._terms("0x2e0 _nv031028rm")
        self.assertEqual(ei._line_matches("_nv031028rm reads object+0x2e0", terms), 0)
        self.assertIsNone(ei._line_matches("_nv031028rm has no offset here", terms))
        issue = ei._terms("#1771")
        self.assertEqual(ei._line_matches("see issue #1771", issue), 2)
        self.assertIsNone(ei._line_matches("device index 1771", issue))

    def test_ghidra_address_and_symbol_are_bidirectional(self):
        smap = {"status": "available", "address_to_name": {0x063d08f0: "_nv037435rm"},
                "name_to_address": {"_nv037435rm": 0x063d08f0}}
        with patch.object(ei, "_symbol_map", return_value=smap):
            address = ei._terms("0x063d08f0")
            symbol = ei._terms("_nv037435rm")
        self.assertIn("_nv037435rm", address["symbols"])
        self.assertIn(0x063d08f0, symbol["hexes"])

    def test_stock_map_requires_both_calibration_anchors(self):
        rows = [{"name": "_nv037435rm", "st_value": 0x100, "section": ".text"},
                {"name": "_nv060038rm", "st_value": 0x200, "section": ".text"}]
        result = ei._build_symbol_map(rows)
        self.assertEqual(result["status"], "calibration failed")
        rows[1]["st_value"] = 0x063cc480 - (0x063d08f0 - 0x100)
        result = ei._build_symbol_map(rows)
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["name_to_address"]["_nv037435rm"], 0x063d08f0)


class ReadOnlyGuardTests(unittest.TestCase):
    def test_guard_requires_explicit_get_and_rejects_mutations(self):
        ei._guard_gh(["gh", "api", "--method", "GET", "repos/x/y/issues", "-f", "state=all"])
        for args in (["gh", "api", "repos/x/y/issues", "-f", "title=oops"],
                     ["gh", "api", "--method", "POST", "repos/x/y/issues"],
                     ["gh", "api", "--method", "GET", "--method", "POST", "repos/x/y/issues"]):
            with self.assertRaises(ValueError):
                ei._guard_gh(args)

    def test_gh_api_command_pins_get_even_with_query_fields(self):
        fake = type("P", (), {"stdout": "[[{\"number\":1}]]", "returncode": 0, "stderr": ""})()
        with patch.object(ei.subprocess, "run", return_value=fake) as run:
            self.assertEqual(ei._gh_json("acme/test", "repos/acme/test/issues", {"state": "all"}), [{"number": 1}])
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--method") + 1], "GET")
        self.assertIn("-f", args)


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "research").mkdir()
        (self.root / "research" / "note.md").write_text("Parser _nv000255rm reads [D] Power Policy\nvalue at 0x0010_0c80\n")
        self.old_local_root = ei.LOCAL_ROOT
        ei.LOCAL_ROOT = self.root
        ei._INDEX_CACHE = None
        ei._GH_DATA = None
        ei._CONTEXT_CACHE = None

    def tearDown(self):
        ei.LOCAL_ROOT = self.old_local_root
        self.tmp.cleanup()

    def test_stale_index_is_served_and_explicit_rebuild_replaces_it(self):
        import gzip, marshal
        cache = self.root / "idx"
        old_meta = {"schema": 6, "nvdriver_commit": None, "github_repo": None,
                    "files": {"note.md": [1, 10, "research"]}}
        new_meta = {**old_meta, "files": {"note.md": [2, 12, "research"]}}
        old_index = {"refs": [], "paths": [], "tokens": {"old": []}}
        cache.mkdir()
        old_path = cache / "old.marshal.gz"
        with gzip.open(old_path, "wb") as stream:
            marshal.dump({"metadata": old_meta, "built_at": "2026-12-16T00:00:00+00:00", **old_index}, stream)
        with patch.object(ei, "_cache_metadata", return_value=new_meta), \
             patch.object(ei, "_index_cache_root", return_value=cache), \
             patch.object(ei, "_build_index", return_value={"new": []}) as build:
            stale = ei._load_index()
            self.assertIn("older than 1 changed source files", stale[4][0])
            self.assertTrue(stale[1])
            build.assert_not_called()
            fresh = ei._load_index(rebuild=True)
            self.assertFalse(fresh[1])
            build.assert_called_once_with(new_meta)
            self.assertTrue((cache / (ei.hashlib.sha256(ei.json.dumps(new_meta, sort_keys=True, separators=(",", ":")).encode()).hexdigest() + ".marshal.gz")).exists())

    def test_fresh_cache_hit_and_missing_cache_build(self):
        with patch.object(ei, "_cache_metadata", return_value={"schema": 6, "files": {}}), \
             patch.object(ei, "_index_cache_root", return_value=self.root / "fresh"), \
             patch.object(ei, "_build_index", return_value={"token": []}) as build:
            first = ei._load_index(rebuild=True)
            ei._INDEX_CACHE = None
            second = ei._load_index()
            self.assertFalse(first[1])
            self.assertTrue(second[1])
            build.assert_called_once()

    def test_unwritable_cache_builds_in_memory_with_warning(self):
        with patch.object(ei, "_cache_metadata", return_value={"schema": 6, "files": {}}), \
             patch.object(ei, "_index_cache_root", return_value=self.root / "blocked"), \
             patch.object(ei.Path, "mkdir", side_effect=PermissionError("read-only")), \
             patch.object(ei, "_build_index", return_value={"token": []}) as build:
            result = ei._load_index()
        self.assertFalse(result[1])
        self.assertIn("not writable", result[4][0])
        build.assert_called_once()

    def test_searches_fake_sources_and_reports_tags(self):
        (self.root / "vbioslab").mkdir()
        (self.root / "vbioslab" / "evidence.py").write_text('"_nv000255rm [I] here"\n')
        (self.root / "vbioslab" / "objvbios_map.json").write_text('{}\n')
        (self.root / "docs").mkdir()
        (self.root / "docs" / "doc.md").write_text("_nv000255rm docs [A]\n")
        with patch.object(ei, "_nvdriver", return_value=None), patch.object(ei, "_research_dirs", return_value=[str(self.root / "research")]), \
             patch.object(ei, "CFG", {"github_repo": "acme/test"}), patch.object(ei, "_github_cache_path", return_value=self.root / "cache.json"), \
             patch.object(ei, "_index_cache_root", return_value=self.root / "index-cache"):
            (self.root / "cache.json").write_text(json.dumps({"repo": "acme/test", "items": [{
                "number": 8, "title": "Power Policy", "body": "", "html_url": "https://github/8", "author": "alice",
                "updated_at": "2026-01-01", "comments": [{"id": 12, "body": "_nv000255rm [O]", "html_url": "https://github/c/12",
                                                               "author": "bob", "created_at": "2026-01-02"}]}]}))
            result = ei.lookup("_nv000255rm")
            cached = ei.lookup("_nv000255rm")
            table_name = ei.lookup("Power Policy")
        self.assertGreaterEqual(result["counts"]["research"], 1)
        self.assertGreaterEqual(result["counts"]["vbios-lab"], 2)
        github_hits = result["sources"]["github"]["hits"]
        self.assertEqual(github_hits[0]["comment_id"], 12)
        self.assertEqual(github_hits[0]["author"], "bob")
        self.assertEqual(github_hits[0]["evidence_tag"], "O")
        self.assertFalse(result["sources"]["nvdriver"]["configured"])
        self.assertTrue(any(w.startswith("nvdriver:") for w in result["warnings"]))
        self.assertTrue(cached["index"]["cache_hit"])
        self.assertEqual(cached["counts"], result["counts"])
        self.assertGreaterEqual(table_name["counts"]["research"], 1)

    def test_nvdriver_and_github_hits_together(self):
        """Regression: with nvdriver and GitHub both configured, GitHub refs (no path) crashed context reading."""
        import subprocess
        repo = self.root / "nvd"
        repo.mkdir()
        (repo / "src").mkdir()
        (repo / "src" / "a.rs").write_text("// _nv000255rm stock parser\n")
        env = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e.invalid",
                   GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@e.invalid")
        for args in (["init", "-q", "-b", "master"], ["add", "-A"], ["commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)
        (self.root / "cache.json").write_text(json.dumps({"repo": "acme/test", "items": [{
            "number": 8, "title": "t", "body": "_nv000255rm [O]", "html_url": "https://github/8", "author": "a",
            "updated_at": "2026-01-01", "comments": []}]}))
        with patch.object(ei, "_nvdriver", return_value=str(repo)), patch.object(ei, "_revision", return_value="master"), \
             patch.object(ei, "_research_dirs", return_value=[]), patch.object(ei, "CFG", {"github_repo": "acme/test"}), \
             patch.object(ei, "_github_cache_path", return_value=self.root / "cache.json"), \
             patch.object(ei, "_index_cache_root", return_value=self.root / "index-cache"):
            result = ei.lookup("_nv000255rm")
        self.assertGreaterEqual(result["counts"]["nvdriver"], 1)
        self.assertGreaterEqual(result["counts"]["github"], 1)

    def test_address_query_finds_underscored_literal(self):
        (self.root / "vbioslab").mkdir(exist_ok=True)
        (self.root / "vbioslab" / "evidence.py").write_text("0x0010_0c80\n")
        (self.root / "vbioslab" / "objvbios_map.json").write_text("{}")
        (self.root / "docs").mkdir(exist_ok=True)
        with patch.object(ei, "_nvdriver", return_value=None), patch.object(ei, "_research_dirs", return_value=[]), \
             patch.object(ei, "CFG", {}), patch.object(ei, "_index_cache_root", return_value=self.root / "index-cache"):
            result = ei.lookup("0x100c80")
        self.assertEqual(result["counts"]["vbios-lab"], 1)

    def test_changed_research_file_serves_stale_index_until_rebuild(self):
        note = self.root / "research" / "note.md"
        note.write_text("only _nv000255rm\n")
        with patch.object(ei, "_nvdriver", return_value=None), patch.object(ei, "_research_dirs", return_value=[str(self.root / "research")]), \
             patch.object(ei, "CFG", {}), patch.object(ei, "_index_cache_root", return_value=self.root / "index-cache"):
            first = ei.lookup("_nv000255rm")
            note.write_text("the requested symbol was removed from this note\n")
            second = ei.lookup("_nv000255rm")
            rebuilt = ei.lookup("_nv000255rm", rebuild=True)
        self.assertEqual(first["counts"]["research"], 1)
        self.assertEqual(second["counts"]["research"], 1)
        self.assertTrue(any("older than 1 changed source files" in w for w in second["warnings"]))
        self.assertEqual(rebuilt["counts"]["research"], 0)
        self.assertFalse(rebuilt["index"]["cache_hit"])


class RefreshTests(unittest.TestCase):
    def test_refresh_writes_issue_comment_and_review_data_without_network(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "cache.json"
            responses = {
                "repos/acme/test/issues": [{"number": 7, "title": "issue", "body": "body", "html_url": "u",
                                            "user": {"login": "a"}, "updated_at": "2026-01-01", "comments": 1,
                                            "pull_request": {}}],
                "repos/acme/test/issues/comments": [{"id": 3, "body": "comment", "html_url": "cu", "issue_url": "https://api/issues/7",
                                                      "user": {"login": "b"}, "created_at": "2026-01-01", "updated_at": "2026-01-01"}],
                "repos/acme/test/pulls/comments": [{"id": 4, "body": "review", "html_url": "ru", "pull_request_url": "https://api/pulls/7",
                                                     "user": {"login": "c"}, "created_at": "2026-01-02", "updated_at": "2026-01-02"}],
            }
            def fake(repo, endpoint, params=None):
                return responses[endpoint]
            with patch.object(ei, "_github_cache_path", return_value=path), patch.object(ei, "_gh_json", side_effect=fake):
                result = ei.refresh("acme/test")
            self.assertTrue(result["ok"])
            obj = json.loads(path.read_text())
            self.assertEqual(len(obj["items"][0]["comments"]), 2)
            self.assertEqual(obj["items"][0]["comments"][1]["author"], "c")


class CacheIdentityTests(unittest.TestCase):
    """A cache name carries its schema, so another version neither overwrites nor misreads it."""

    def test_github_cache_is_schema_named_and_adopts_a_same_schema_legacy_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            payload = {"schema": ei.GITHUB_SCHEMA, "repo": "acme/test", "updated_at": "2026-01-01", "items": []}
            legacy = root / "acme__test.json"
            legacy.write_text(json.dumps(payload))
            with patch.object(ei, "CACHE_DIR", root):
                path, data = ei._github_cache("acme/test")
            self.assertEqual(path.name, f"acme__test.schema{ei.GITHUB_SCHEMA}.json")
            self.assertEqual(data["updated_at"], "2026-01-01")
            self.assertTrue(path.is_file(), "adopted by copy")
            self.assertEqual(json.loads(legacy.read_text()), payload, "the legacy cache is kept")

    def test_github_cache_of_another_schema_is_not_read_or_rewritten(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            legacy = root / "acme__test.json"
            content = json.dumps({"schema": ei.GITHUB_SCHEMA + 1, "items": [{"number": 1}]})
            legacy.write_text(content)
            with patch.object(ei, "CACHE_DIR", root):
                path, data = ei._github_cache("acme/test")
            self.assertIsNone(data)
            self.assertFalse(path.exists())
            self.assertEqual(legacy.read_text(), content)

    def test_symbol_map_cache_is_schema_named_and_adopts_the_legacy_shape(self):
        digest = "a" * 64
        payload = {"object_sha256": digest, "status": "available", "image_base": 0x1000,
                   "address_to_name": {"4096": "_nv000001rm"}, "name_to_address": {"_nv000001rm": 4096}}
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"VBIOSLAB_SYMBOL_CACHE": td}):
            path = ei._stock_symbol_map_path(digest)
            self.assertEqual(path.name, f"{digest}.schema{ei.SYMBOL_SCHEMA}.json")
            legacy = ei._stock_symbol_legacy_path(path)
            self.assertEqual(legacy.name, digest + ".json")
            legacy.write_text(json.dumps(payload))
            cached = ei._read_symbol_cache(legacy, digest)
            self.assertIsNotNone(cached)
            ei._adopt_symbol_cache(path, cached)
            self.assertEqual(ei._read_symbol_cache(path, digest)["image_base"], 0x1000)
            self.assertTrue(legacy.is_file(), "the legacy map is kept")


if __name__ == "__main__":
    unittest.main()
