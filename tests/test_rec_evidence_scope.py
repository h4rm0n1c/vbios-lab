"""0.9.1 consumer review, defects 1 and 7: evidence_lookup gave confident false negatives and undercounts for nvdriver,
kept found/not_found on a stale index, and did not say which nvdriver commit it searched.

Real shapes from the review (client/review/r/):
- r/132 `evidence_lookup query=gddr5x_timings`: nvdriver `not_found`, scope "every indexed line of this source",
  although nvdriver has src/nvidia/src/gpu/gddr5x_timings.rs; research 3 hits, all heading/table/list lines.
- r/120 `query=PMC_BOOT_0`: nvdriver 10 hits, all docs/tools heading/list/comment lines; no source code line.
- both replies: `revision: "origin/master"` and no commit; warning "index built at ... is older than 43 changed
  source files" while every status stayed found/not_found; lookup_seconds 17.7 on a cache hit.

Root causes: the index held nvdriver lines only when they carried an RM symbol, a hex literal, #N, a heading or a
table row, from seven top-level paths, and it kept words only on heading/table/list lines (all sources), so a module
or register name in code or prose was never indexed. A stale index did not change any status. The stale fallback
decompressed every cached index on every call.
"""
import gzip
import json
import marshal
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import evidence_index as ei  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e.invalid", GIT_COMMITTER_NAME="T",
               GIT_COMMITTER_EMAIL="t@e.invalid", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")

# nvdriver lines of the shapes nv_register returned (r/030) and the tree has (src/nvidia/src/gpu/gddr5x_timings.rs).
NVDRIVER_FILES = {
    "src/nvidia/src/gpu.rs": "pub mod gddr5x_timings;\npub mod hbm_clock;\n",
    "src/nvidia/src/gpu/gddr5x_timings.rs": (
        "//! GDDR5X timing profiles.\n"
        "const FBPA_BROADCAST_BASE: u32 = 0x9a0000;\n"
        "pub fn apply_opt_in_gddr5x_timings(pci: &Pci) -> Result<(), Error> {\n"
        "    let boot0 = pci.bar0_read32(PMC_BOOT_0);\n"
        "    Ok(())\n"
        "}\n"),
    "src/nvidia/src/gpu/regs.rs": "pub const PMC_BOOT_0: u32 = 0x0;\nlet arch = (read(NV_PMC_BOOT_0) >> 20) & 0x1f;\n",
    "analysis/notes.md": "The gddr5x_timings module reads PMC_BOOT_0 first.\n",
    "docs/PARITY.md": "| GV100 | `PMC_BOOT_0` canary |\n",
}
GDDR5X_LINES = {"src/nvidia/src/gpu.rs:1", "src/nvidia/src/gpu/gddr5x_timings.rs:3", "analysis/notes.md:1"}
PMC_LINES = {"src/nvidia/src/gpu/gddr5x_timings.rs:4", "src/nvidia/src/gpu/regs.rs:1", "src/nvidia/src/gpu/regs.rs:2",
             "analysis/notes.md:1", "docs/PARITY.md:1"}
# research prose line of r/132's shape (gv100-unreferenced-writes-2026-12-17.md:87 is a list line; this is prose).
RESEARCH_PROSE = "nvdriver uses FBPA_BROADCAST_BASE = 0x9a0000 in gddr5x_timings.rs:43 but only offsets 0x210.\n"


def _git_repo(root, files):
    repo = root / "nvd"
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    for args in (["init", "-q", "-b", "master"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=GIT_ENV)
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                            text=True).stdout.strip()
    return repo, commit


def _all_locations(query, kind):
    out, offset = [], 0
    while offset is not None:
        group = ei.lookup(query, limit=200, offset=offset)["sources"][kind]
        out += [h["location"] for h in group["hits"]]
        offset = group["next_offset"]
    return out


class _Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "research").mkdir()
        (self.root / "research" / "note.md").write_text(RESEARCH_PROSE)
        self.repo, self.commit = _git_repo(self.root, NVDRIVER_FILES)
        self.old_local_root = ei.LOCAL_ROOT
        ei.LOCAL_ROOT = self.root / "lab"
        ei._INDEX_CACHE = ei._GH_DATA = ei._CONTEXT_CACHE = ei._STALE_CACHE = None
        self.patches = [patch.object(ei, "_nvdriver", return_value=str(self.repo)),
                        patch.object(ei, "_revision", return_value="master"),
                        patch.object(ei, "_research_dirs", return_value=[str(self.root / "research")]),
                        patch.object(ei, "CFG", {}),
                        patch.dict(os.environ, {"VBIOSLAB_GITHUB_REPO": ""}),
                        patch.object(ei, "_index_cache_root", return_value=self.root / "index-cache")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        ei.LOCAL_ROOT = self.old_local_root
        ei._INDEX_CACHE = ei._GH_DATA = ei._CONTEXT_CACHE = ei._STALE_CACHE = None
        self.tmp.cleanup()


class NvdriverCompleteSearchTests(_Sandbox):
    def test_module_name_in_code_is_found_not_a_false_negative(self):
        """r/132: `gddr5x_timings` was nvdriver not_found 'every indexed line of this source'."""
        result = ei.lookup("gddr5x_timings", limit=5)
        nv = result["sources"]["nvdriver"]
        self.assertEqual(nv["evidence_status"], "found", nv)
        self.assertEqual(nv["count"], len(GDDR5X_LINES))
        self.assertEqual(set(_all_locations("gddr5x_timings", "nvdriver")), GDDR5X_LINES)

    def test_register_name_counts_every_source_line(self):
        """r/120: PMC_BOOT_0 gave 10 hits, all docs/tools; source code lines were never indexed."""
        nv = ei.lookup("PMC_BOOT_0", limit=200)["sources"]["nvdriver"]
        self.assertEqual(nv["count"], len(PMC_LINES), nv)
        self.assertEqual({h["location"] for h in nv["hits"]}, PMC_LINES)

    def test_reply_names_the_searched_commit_and_exact_scope(self):
        """Defect 7: the reply said only revision 'origin/master'; now the exact commit and whether it is the
        configured revision now, and a scope naming the repository, commit and match rule."""
        for query in ("gddr5x_timings", "no_such_identifier_anywhere"):
            nv = ei.lookup(query)["sources"]["nvdriver"]
            self.assertEqual(nv["commit"], self.commit)
            self.assertIs(nv["commit_is_configured_revision"], True)
            self.assertIn(self.commit, nv["scope"])
            self.assertIn("every tracked text file", nv["scope"])
            self.assertIn(repr(query), nv["scope"])
        self.assertEqual(ei.lookup("no_such_identifier_anywhere")["sources"]["nvdriver"]["evidence_status"],
                         "not_found")

    def test_symbol_query_searches_the_commit_not_the_index(self):
        """Symbol/hex lookups read nvdriver at the resolved commit too (index paths left out analysis/)."""
        nv = ei.lookup("0x9a0000")["sources"]["nvdriver"]
        self.assertEqual(nv["evidence_status"], "found")
        self.assertEqual({h["location"] for h in nv["hits"]}, {"src/nvidia/src/gpu/gddr5x_timings.rs:2"})
        self.assertEqual(nv["commit"], self.commit)

    def test_unresolvable_revision_is_not_available_not_not_found(self):
        with patch.object(ei, "_revision", return_value="origin/does-not-exist"):
            nv = ei.lookup("gddr5x_timings")["sources"]["nvdriver"]
        self.assertEqual(nv["evidence_status"], "not_available", nv)
        self.assertIn("does not resolve", nv["reason"])
        self.assertNotIn("scope", nv)


class TextQueryAllSourcesTests(_Sandbox):
    def test_prose_lines_count_in_research_and_github(self):
        """r/132 research: 3 hits, all heading/table/list lines; the index kept no words from prose lines."""
        gh = self.root / "gh.json"
        gh.write_text(json.dumps({"repo": "acme/x", "updated_at": "2026-12-19T21:36:06Z", "items": [{
            "number": 202, "title": "GDDR5X timing profiles", "html_url": "https://github/202", "author": "m",
            "updated_at": "2026-12-02", "body": "Adds the gddr5x_timings module.\n- `src/nvidia/src/gpu/gddr5x_timings.rs`:",
            "comments": [{"id": 7, "body": "cargo test: 8 new gddr5x_timings unit tests pass", "html_url": "c7",
                          "author": "r", "created_at": "2026-12-02"}]}]}))
        with patch.dict(os.environ, {"VBIOSLAB_GITHUB_REPO": "acme/x"}), \
                patch.object(ei, "_github_cache_path", return_value=gh):
            result = ei.lookup("gddr5x_timings")
        research, github = result["sources"]["research"], result["sources"]["github"]
        self.assertEqual((research["evidence_status"], research["count"]), ("found", 1), research)
        self.assertEqual(github["count"], 3, github)
        self.assertIn("2026-12-19T21:36:06Z", github["scope"])

    def test_too_short_text_is_refused_not_answered_empty(self):
        with self.assertRaisesRegex(ValueError, "at least 3"):
            ei.lookup("ab")


class StaleIndexTests(_Sandbox):
    def _stale_index(self):
        """An index of the research note as it was, then the note changes: the index no longer matches."""
        note = self.root / "research" / "note.md"
        note.write_text("only _nv000255rm\n")
        ei.lookup("_nv000255rm", rebuild=True)
        note.write_text("the requested symbol moved to _nv000256rm\n")
        ei._INDEX_CACHE = ei._STALE_CACHE = None

    def test_stale_index_is_partial_with_coverage_not_found(self):
        """The review's 43-changed-files warning left found/not_found standing; a stale source is partial."""
        self._stale_index()
        for query, count in (("_nv000255rm", 1), ("_nv000256rm", 0)):
            research = ei.lookup(query)["sources"]["research"]
            self.assertEqual(research["evidence_status"], "partial", (query, research))
            self.assertEqual(research["count"], count)
            self.assertEqual(research["coverage"]["changed_files"], ["note.md"])
            self.assertIn("evidence-rebuild", research["coverage"]["remedy"])

    def test_stale_fallback_is_chosen_once_per_state(self):
        """lookup_seconds 17-25 s on a cache hit: every call decompressed every cached index again."""
        self._stale_index()
        real = gzip.decompress
        with patch.object(ei.gzip, "decompress", side_effect=real) as decompress:
            first = ei._load_index()
            calls = decompress.call_count
            second = ei._load_index()
        self.assertTrue(first[4] and second[4])
        self.assertGreater(calls, 0)
        self.assertEqual(decompress.call_count, calls, "second lookup re-read the cached indexes")


GH_ITEMS = {"repo": "acme/x", "updated_at": "2026-12-21T00:00:00Z", "items": [{
    "number": 7, "title": "t", "body": "fixes _nv000255rm", "html_url": "https://github/7", "author": "a",
    "updated_at": "2026-12-20", "comments": []}]}


class UpgradeExerciseTests(_Sandbox):
    """0.9.1 upgrade exercise (upgrade/REPORT.md C4-C7, logs s3*/s5*)."""

    def _gh(self):
        return [patch.dict(os.environ, {"VBIOSLAB_GITHUB_REPO": "acme/x"}),
                patch.object(ei, "_github_cache_path", return_value=self.root / "gh.json")]

    def test_c4_github_cache_copied_in_after_the_build_is_partial(self):
        """The index was built without the GitHub cache; the cache was then copied back: GitHub was not_found with
        'older than 0 changed source files'."""
        ps = self._gh()
        for p in ps:
            p.start()
        try:
            ei.lookup("_nv000255rm", rebuild=True)
            (self.root / "gh.json").write_text(json.dumps(GH_ITEMS))
            ei._INDEX_CACHE = ei._STALE_CACHE = ei._GH_DATA = None
            result = ei.lookup("_nv000255rm")
        finally:
            for p in ps:
                p.stop()
        github = result["sources"]["github"]
        self.assertEqual(github["evidence_status"], "partial", github)
        self.assertIn("2026-12-21T00:00:00Z", github["coverage"]["not_searched"])
        self.assertTrue(any("GitHub cache" in w for w in result["warnings"]), result["warnings"])
        self.assertFalse(any("older than 0 changed" in w for w in result["warnings"]), result["warnings"])

    def test_c5_missing_github_cache_names_the_command(self):
        ps = self._gh()
        for p in ps:
            p.start()
        try:
            github = ei.lookup("gddr5x_timings")["sources"]["github"]
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(github["evidence_status"], "not_available")
        self.assertIn("evidence-refresh", github["reason"])

    def test_c6_stale_warning_names_the_command_not_a_daily_rebuild(self):
        note = self.root / "research" / "note.md"
        note.write_text("only _nv000255rm\n")
        ei.lookup("_nv000255rm", rebuild=True)
        note.write_text("changed\n")
        ei._INDEX_CACHE = ei._STALE_CACHE = None
        warnings = ei.lookup("_nv000255rm")["warnings"]
        self.assertTrue(warnings and all("daily rebuild" not in w for w in warnings), warnings)
        self.assertTrue(any("python3 -m vbioslab evidence-rebuild" in w for w in warnings), warnings)

    def test_c7_no_index_and_large_inputs_answers_without_an_inline_build(self):
        """First use rebuilt the index inside the call (117-120 s); a large build is now left to evidence-rebuild."""
        with patch.object(ei, "INLINE_BUILD_BYTES", 10, create=True), \
                patch.object(ei, "_build_index", side_effect=AssertionError("built inside the lookup")):
            symbol = ei.lookup("0x9a0000")
            text = ei.lookup("gddr5x_timings")
        research = symbol["sources"]["research"]
        self.assertEqual(research["evidence_status"], "not_available", research)
        self.assertIn("evidence-rebuild", research["reason"])
        self.assertEqual(symbol["sources"]["nvdriver"]["evidence_status"], "found")
        self.assertEqual(text["sources"]["research"]["evidence_status"], "found")


class IndexSchemaTests(_Sandbox):
    def test_new_index_is_unreadable_to_older_code_and_old_index_still_serves(self):
        """An index without nvdriver lines must not carry schema 6: 0.9.0-era code read nvdriver from it and would
        answer nvdriver not_found. Schema 6 indexes (with nvdriver lines) still serve this code as stale candidates."""
        (self.root / "research" / "note.md").write_text("only _nv000255rm\n")
        ei.lookup("_nv000255rm", rebuild=True)
        (path,) = (self.root / "index-cache").glob("*.marshal.gz")
        payload = marshal.loads(gzip.decompress(path.read_bytes()))
        self.assertNotEqual(payload["metadata"]["schema"], 6)
        self.assertFalse(any(row[0] == 0 for row in payload["refs"]), "nvdriver rows in the index")
        payload["metadata"]["schema"] = 6
        path.unlink()
        with gzip.open(self.root / "index-cache" / "old.marshal.gz", "wb") as stream:
            marshal.dump(payload, stream)
        ei._INDEX_CACHE = ei._STALE_CACHE = None
        research = ei.lookup("_nv000255rm")["sources"]["research"]
        self.assertEqual((research["evidence_status"], research["count"]), ("found", 1), research)


class LiveConfiguredTests(unittest.TestCase):
    """The reviewer's call against the configured nvdriver checkout (skipped when it is not configured)."""

    def setUp(self):
        self.repo = ei._nvdriver()
        if not self.repo or not os.path.isdir(self.repo):
            self.skipTest("nvdriver not configured (config nvdriver / VBIOSLAB_NVDRIVER)")
        self.commit = ei._commit(self.repo, ei._revision())
        if not self.commit:
            self.skipTest(f"configured nvdriver revision {ei._revision()} does not resolve")
        p = subprocess.run(["git", "-C", self.repo, "cat-file", "-e",
                            f"{self.commit}:src/nvidia/src/gpu/gddr5x_timings.rs"], capture_output=True)
        if p.returncode:
            self.skipTest("configured nvdriver revision has no src/nvidia/src/gpu/gddr5x_timings.rs")
        ei._INDEX_CACHE = ei._GH_DATA = ei._CONTEXT_CACHE = ei._STALE_CACHE = None

    def _grep_count(self, text):
        p = subprocess.run(["git", "-C", self.repo, "grep", "-c", "-I", "-i", "-F", "-e", text, self.commit],
                           capture_output=True, text=True)
        return sum(int(line.rsplit(":", 1)[1]) for line in p.stdout.splitlines())

    def test_r132_gddr5x_timings(self):
        nv = ei.lookup("gddr5x_timings", limit=5)["sources"]["nvdriver"]
        self.assertEqual(nv["evidence_status"], "found", nv)
        self.assertEqual(nv["commit"], self.commit)
        self.assertEqual(nv["count"], self._grep_count("gddr5x_timings"))
        locations = _all_locations("gddr5x_timings", "nvdriver")
        # The module's own file does not name itself; its declaration `pub mod gddr5x_timings;` is in gpu.rs.
        self.assertTrue(any(loc.startswith("src/nvidia/src/gpu.rs:") for loc in locations), locations)
        self.assertIn("file names are not matched", nv["scope"])

    def test_r120_pmc_boot_0_counts_source_lines(self):
        nv = ei.lookup("PMC_BOOT_0", limit=200)["sources"]["nvdriver"]
        self.assertEqual(nv["count"], self._grep_count("PMC_BOOT_0"))
        source = [h for h in nv["hits"] if h["location"].startswith(("src/", "kernel-open/"))]
        self.assertGreaterEqual(len(source), 50, "the review found about 100 PMC_BOOT_0 source lines (r/030)")


if __name__ == "__main__":
    unittest.main()
