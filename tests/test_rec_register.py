"""nv_register repairs from the 0.9.1 consumer review (client/review/REVIEW.md defects 2, 5, 6, 7, 8, 9).

2  traces were `not_found` when no configured trace covers the chip (GP104, r/125) and an unknown chip (GX999,
   r/122) was accepted with `name_evidence_status: found`.
5  nvdriver "lines" were literal-token occurrences (0x0: 60,678 rows = 14,444 lines), duplicates had no count, text
   was cut without a flag, the default scope hid that test/vector files under src/ are included; semantic matches
   were headlined as references.
6  nvidia_names mixed every chip, NVSwitch, PCI config and context-image names into one list for the chip.
7  nothing in a reply said which nvdriver revision each source was read at.
8  stock_static `not_found` for 0x0 while the trace shows 830 stock reads; the scope did not say what was searched.
9  format=tsv with sources=["nvdriver"] dropped all nvdriver data (r/031) and printed `None` for unrequested names.

Hermetic tests build sources in the shapes of the real ones (lines copied from the configured envytools build,
swref headers, nvdriver and the reviewer's replies); RealSourceTests repeat the reviewer's calls on the configured
sources and are skipped by name when those are missing."""
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import registers  # noqa: E402

# build/rnndb-generated/nvchipsets.xml of the configured envytools (shape; subset of the 92 variants).
NVCHIPSETS = """<?xml version="1.0" encoding="UTF-8"?>
<database>
<enum name="chipset" bare="yes">
\t<value name="NV1"/>
\t<value value="0x117" name="GM107"/>
\t<value value="0x134" name="GP104"/>
\t<value value="0x140" name="GV100"/>
\t<value value="0x162" name="TU102"/>
</enum>
</database>
"""
# Lines copied from the configured swref headers (maxwell/gm107/dev_pmc.h:26-27, dev_nv_xve.h:26-27,
# nvswitch/lr10/dev_nvs_master.h:100, pascal/gp100/dev_ctxsw_prog.h, nv_ref.h:52).
SWREF = {
    "maxwell/gm107/dev_pmc.h": "#define NV_PMC                                0x00000FFF:0x00000000 /* RW--D */\n"
                               "#define NV_PMC_BOOT_0                                    0x00000000 /* R--4R */\n",
    "maxwell/gm107/dev_nv_xve.h": "#define NV_PCFG                             0x00088FFF:0x00088000 /* RW--D */\n"
                                  "#define NV_XVE_ID                            0x00000000 /* R--4R */\n",
    "ampere/ga102/dev_pmc.h": "#define NV_PMC                                0x00000FFF:0x00000000 /* RW--D */\n"
                              "#define NV_PMC_BOOT_0                                    0x00000000 /* R--4R */\n",
    "nvswitch/lr10/dev_nvs_master.h": "#define NV_PSMC_BOOT_0                                    0x00000000 /* R--4R */\n",
    "pascal/gp100/dev_ctxsw_prog.h": "#define NV_CTXSW_GFXP_POOL_CTRL_BLK_PREEMPT_OFFSET                   0x00000000 /* RW-4R */\n",
    "nv_ref.h": "#define NV_CONFIG_PCI_NV_0                               0x00000000 /* R--4R */\n",
}
# Line shape of the configured GM107 trace (trace.20Y2jOXn/qemu.log.gz), register 0x0 read as in r/092.
QEMU = "vfio_region_read  (0000:0a:00.0:region0+0x0, 4) = 0x117000a2\n" * 3
COMMIT = "e4159100d7148f62c53b6d48fc6e8174446b7f57"
# nvdriver lines as git grep prints them (src/nvidia/src/gpu/pf_illumination_vectors.rs:222 at e4159100, a test file
# and a source line); the long vector line is longer than TEXT_MAX.
LONG = "Case { display: 0x2, mode: 0x0, write_status: 0x35, out_mode: 0x0, trace: &[] }," + " " * 200 + "// 0x0"
GREP = "\n".join([
    f"{COMMIT}:src/nvidia/src/gpu/pf_illumination_vectors.rs:222:{LONG}",
    f"{COMMIT}:src/nvidia/tests/recorded_trace.rs:10:    W(0x0, 0x0), R(0x0, 0x0),",
    f"{COMMIT}:src/nvidia/src/gpu/chip_arch.rs:7:const NV_PMC_BOOT_0: u32 = 0x0;\twith a tab",
    f"{COMMIT}:src/nvidia/kernel/README.txt:3:boot register 0x0000_0000",
]) + "\n"
# Reply of stock_register_refs 0x0 (r/093) without the vbios_lab stamp.
STOCK_REFS_0 = {"address": "0x0", "readers": [], "writers": [], "references": [], "non_constant_candidates": [],
                "evidence_status": "not_found",
                "scope": "configured stock object; established helper argument registers and constant references",
                "limits": "Known helper symbols and same-basic-block MOV/LEA propagation only."}


class Fixture(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        root = Path(d.name)
        envy = root / "envytools"
        (envy / "build" / "rnndb-generated").mkdir(parents=True)
        (envy / "build" / "rnndb-generated" / "nvchipsets.xml").write_text(NVCHIPSETS)
        (envy / "build" / "rnn").mkdir()
        (envy / "build" / "rnn" / "lookup").write_text("")  # never run for the chips these tests name
        sw = root / "swref"
        for rel, text in SWREF.items():
            (sw / rel).parent.mkdir(parents=True, exist_ok=True)
            (sw / rel).write_text(text)
        log = root / "gm107.qemu"; log.write_text(QEMU)
        self.traces = [{"name": "trace.20Y2jOXn", "chip": "GM107", "format": "qemu-vfio", "path": str(log)}]
        for name, value in (("ENVY", str(envy)), ("SWREF", str(sw)), ("TRACES", self.traces), ("_swref", None),
                            ("_ranges", {}), ("_trace_cache", {}), ("_segment_cache", {}), ("_nvref_cache", {})):
            p = patch.object(registers, name, value, create=True); p.start(); self.addCleanup(p.stop)

    def index(self):
        """The literal index built from git output of the real shape."""
        resolved = type("P", (), {"stdout": COMMIT + "\n", "stderr": "", "returncode": 0})()
        grep = type("P", (), {"stdout": GREP, "stderr": "", "returncode": 0})()
        with patch.object(registers, "NVDRIVER", "/nvdriver"), \
             patch.object(registers.subprocess, "run", side_effect=[resolved, grep]):
            return registers._nvdriver_index("origin/master")


class ChipAndTraceStatusTests(Fixture):
    """Defect 2."""

    def test_unknown_chip_is_an_error_listing_valid_chips(self):  # r/122
        for call in (lambda: registers.register("GX999", 0, sources=("name", "traces")),
                     lambda: registers.registers("GX999", [0], sources=("name", "traces"))):
            with self.assertRaises(ValueError) as cm:
                call()
            msg = str(cm.exception)
            self.assertIn("GX999", msg)
            for valid in ("GM107", "GP104", "TU102", "GA102", "trace"):  # rnndb, swref and configured-trace chips
                self.assertIn(valid, msg)

    def test_unknown_chip_is_refused_by_the_tool(self):
        import mcp_server
        with self.assertRaisesRegex(ValueError, "unknown chip 'GX999'"):
            mcp_server.t_register(address="0x0", chip="GX999", sources=["name", "traces"])

    def test_without_rnndb_list_an_unlisted_chip_is_accepted_unchecked(self):
        # swref and trace lists alone would refuse real chips such as GP104 (no pascal/gp104 swref directory).
        os.unlink(os.path.join(registers.ENVY, "build", "rnndb-generated", "nvchipsets.xml"))
        r = registers.register("GP104", 0, sources=("traces",))
        self.assertEqual(r["chip_check"]["evidence_status"], "not_available")
        self.assertEqual(r["traces_evidence_status"], "not_available")
        self.assertNotIn("chip_check", registers.register("GM107", 0, sources=("traces",)))

    def test_chip_without_configured_trace_is_not_available(self):  # r/125
        r = registers.register("GP104", 0, sources=("traces",))
        self.assertEqual(r["traces"], [])
        self.assertEqual(r["traces_evidence_status"], "not_available")
        self.assertIn("GP104", r["traces_evidence_reason"])
        self.assertIn("trace.20Y2jOXn (GM107)", r["traces_evidence_reason"])
        self.assertNotIn("traces_evidence_scope", r)

    def test_covered_chip_is_still_found_or_not_found(self):
        self.assertEqual(registers.register("GM107", 0, sources=("traces",))["traces_evidence_status"], "found")
        r = registers.register("GM107", 0xffeffc, sources=("traces",))  # r/124
        self.assertEqual(r["traces_evidence_status"], "not_found")
        self.assertIn("trace.20Y2jOXn", r["traces_evidence_scope"])

    def test_named_trace_of_another_chip_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "GM107 trace, not GP104"):
            registers.register("GP104", 0, sources=("traces",), trace="trace.20Y2jOXn")

    def test_chip_rnndb_does_not_know_gets_no_rnndb_name(self):
        # GA102 is a swref chip but no rnndb variant: lookup would decode 0x0 as NV1-era PMC.ID.
        with patch.object(registers.subprocess, "run", side_effect=AssertionError("lookup must not run")):
            r = registers.register("GA102", 0, sources=("name",))
        self.assertIsNone(r["name"])
        self.assertEqual(r["name_evidence_status"], "not_available")
        self.assertIn("no chipset variant GA102", r["name_evidence_reason"])

    def test_lookup_variant_error_is_not_a_name(self):
        # Real lookup behaviour for an unknown variant: message on stderr, exit 0, a no-variant decode on stdout.
        out = type("P", (), {"returncode": 0, "stdout": "PMC.ID => { REV_MINOR = 0 }\n",
                             "stderr": "Variant GX999 doesn't exist in enum chipset!\n"})()
        os.unlink(os.path.join(registers.ENVY, "build", "rnndb-generated", "nvchipsets.xml"))  # no variant list
        with patch.object(registers.subprocess, "run", return_value=out):
            self.assertIn("error", registers.name("GX999", 0))


class NvidiaNamesScopeTests(Fixture):
    """Defect 6."""

    def test_names_are_split_by_family_with_address_space(self):  # r/030: 22 names for GM107 0x0
        r = registers.register("GM107", 0, sources=("name",))
        nn = r["nvidia_names"]
        fam = {(n["name"], n["header"]): n for n in nn["requested_family"]}
        self.assertEqual(set(fam), {("NV_PMC_BOOT_0", "maxwell/gm107/dev_pmc.h"), ("NV_XVE_ID", "maxwell/gm107/dev_nv_xve.h")})
        boot = fam[("NV_PMC_BOOT_0", "maxwell/gm107/dev_pmc.h")]
        self.assertEqual((boot["address_space"], boot["device_range"]["name"], boot["same_chip"]), ("inside_device_range", "NV_PMC", True))
        self.assertEqual(nn["requested_family"][0]["name"], "NV_PMC_BOOT_0")  # the BAR0 name first
        xve = fam[("NV_XVE_ID", "maxwell/gm107/dev_nv_xve.h")]
        self.assertEqual(xve["address_space"], "outside_declared_device_ranges")  # PCI config offset, NV_PCFG at 0x88000
        other = {n["header"]: n for n in nn["other_chips_and_devices"]}
        self.assertEqual(other["nvswitch/lr10/dev_nvs_master.h"]["device_class"], "nvswitch")
        self.assertEqual(other["nv_ref.h"]["device_class"], "all_chips_reference")
        self.assertEqual(other["pascal/gp100/dev_ctxsw_prog.h"]["chip_dir"], "gp100")
        self.assertIn("not names for this chip", nn["note"])
        self.assertEqual(r["nvidia_names_evidence_status"], "found")

    def test_family_without_names_is_not_found_with_others_listed_apart(self):
        r = registers.register("GV100", 0, sources=("name",))  # no volta/ header defines 0x0 here
        self.assertEqual(r["nvidia_names"]["requested_family"], [])
        self.assertEqual(r["nvidia_names_evidence_status"], "not_available")  # fixture has no volta/ directory
        Path(registers.SWREF, "volta", "gv100").mkdir(parents=True)
        registers._swref = None
        r = registers.register("GV100", 0, sources=("name",))
        self.assertEqual(r["nvidia_names_evidence_status"], "not_found")
        self.assertIn("volta/", r["nvidia_names_evidence_scope"])
        self.assertIn("listed apart", r["nvidia_names_evidence_scope"])


class NvdriverLineTests(Fixture):
    """Defects 5 and 7."""

    def test_one_row_per_line_with_occurrences_and_cut_flag(self):
        r = registers.nvdriver_refs(0, literal_index=self.index(), limit=10)
        self.assertEqual(r["count"], 4)  # lines, not the 9 literal tokens
        self.assertEqual(r["occurrences"], 3 + 4 + 1 + 1)
        self.assertIn("distinct source lines", r["count_counts"])
        rows = {(x["path"], x["line"]): x for x in r["lines"]}
        vec = rows[("src/nvidia/src/gpu/pf_illumination_vectors.rs", 222)]
        self.assertEqual((vec["occurrences"], vec["text_truncated"], vec["text_chars"]), (3, True, len(LONG)))
        self.assertEqual(len(vec["text"]), registers.TEXT_MAX)
        self.assertEqual(rows[("src/nvidia/kernel/README.txt", 3)]["literals"], ["0x0000_0000"])
        self.assertFalse(rows[("src/nvidia/src/gpu/chip_arch.rs", 7)]["text_truncated"])
        self.assertEqual(r["by_file_class"], {"docs": {"lines": 1, "occurrences": 1, "files": 1},
                                              "src": {"lines": 1, "occurrences": 1, "files": 1},
                                              "tools_tests": {"lines": 1, "occurrences": 4, "files": 1},
                                              "vectors": {"lines": 1, "occurrences": 3, "files": 1}})
        self.assertIn("src/, kernel-open/", r["scope"])
        self.assertIn("test, fixture, vector and documentation files inside src/", r["scope"])
        self.assertIn("include_tools_tests", r["scope"])

    def test_paging_is_over_lines(self):
        idx = self.index()
        got, offset = [], 0
        while offset is not None:
            page = registers.nvdriver_refs(0, literal_index=idx, offset=offset, limit=3)
            got += page["lines"]; offset = page["next_offset"]
        self.assertEqual(len(got), 4)
        self.assertEqual(len({(x["path"], x["line"]) for x in got}), 4)

    def test_semantic_matches_are_labelled_candidates_and_revisions_reported(self):
        idx = self.index()
        sem = {"commit": "0ec167a0" + "0" * 32, "address": "0x0", "count": 1, "by_kind": {"constant": 1},
               "references": [{"path": "src/nvidia/kernel/bar1_bringup.rs", "line": 119, "via": "RESULT_PASS (= 0x0)",
                               "text": "const RESULT_PASS: u32 = 0;", "kind": "constant"}], "ambiguous": []}
        with patch("semantic.build", return_value={"commit": sem["commit"]}), patch("semantic.references", return_value=sem):
            r = registers.register("GM107", 0, sources=("nvdriver",), literal_index=idx)
        s = r["nvdriver_semantic"]
        self.assertEqual((s["result_kind"], s["candidate_count"]), ("candidates", 1))
        self.assertNotIn("references", s)
        self.assertIn("not confirmed", s["label"])
        rev = r["nvdriver_revisions"]
        self.assertEqual(rev["by_source"], {"nvdriver": COMMIT, "nvdriver_semantic": sem["commit"]})
        self.assertFalse(rev["consistent"])
        self.assertIn("different commits", rev["warning"])

    def test_revisions_agree(self):
        idx = self.index()
        with patch("semantic.build", return_value={"commit": COMMIT}), \
             patch("semantic.references", return_value={"commit": COMMIT, "references": [], "ambiguous": []}):
            r = registers.register("GM107", 0, sources=("nvdriver",), literal_index=idx)
        self.assertTrue(r["nvdriver_revisions"]["consistent"])
        self.assertNotIn("warning", r["nvdriver_revisions"])


class TsvTests(Fixture):
    """Defect 9 (r/031: format=tsv, sources=["nvdriver"], nvdriver_offset=1000, nvdriver_limit=1000)."""

    def tool(self, **kw):
        import mcp_server
        idx = self.index()
        with patch.object(registers, "_nvdriver_index", return_value=idx), \
             patch("semantic.build", return_value={"commit": COMMIT}), \
             patch("semantic.references", return_value={"commit": COMMIT, "references": [], "ambiguous": []}):
            return mcp_server.t_register(**kw)

    @staticmethod
    def table(text):
        lines = text.split("\n")
        head = lines[0].split("\t")
        rows = [dict(zip(head, l.split("\t"))) for l in lines[1:]]
        for l in lines[1:]:
            assert len(l.split("\t")) == len(head), l
        return rows

    def test_nvdriver_rows_reach_the_tsv(self):
        r = self.tool(address="0x0", chip="GM107", sources=["nvdriver"], format="tsv", nvdriver_limit=1000)
        (row,) = self.table(r["tsv"])
        self.assertEqual((row["name"], row["name_status"], row["traces_status"]), ("", "not_requested", "not_requested"))
        self.assertEqual((row["nvdriver_status"], row["nvdriver_lines"], row["nvdriver_occurrences"]), ("found", "4", "9"))
        self.assertNotIn("None", r["tsv"])
        lines = self.table(r["nvdriver_lines_tsv"])
        self.assertEqual(len(lines), 4)
        tabbed = [l for l in lines if l["path"].endswith("chip_arch.rs")][0]
        self.assertEqual(tabbed["text"], "const NV_PMC_BOOT_0: u32 = 0x0;\\twith a tab")  # tab escaped, row intact
        self.assertIn("nvdriver_semantic_tsv", r)
        self.assertNotIn("trace_writes_tsv", r)  # traces not requested: no table, status says not_requested

    def test_page_beyond_the_end_still_reports_the_source(self):
        r = self.tool(address="0x0", chip="GM107", sources=["nvdriver"], format="tsv", nvdriver_limit=1000,
                      nvdriver_offset=1000)
        (row,) = self.table(r["tsv"])
        self.assertEqual((row["nvdriver_lines"], row["nvdriver_returned"], row["nvdriver_offset"]), ("4", "0", "1000"))

    def test_trace_tables(self):
        r = self.tool(address="0x0", chip="GM107", sources=["traces"], format="tsv", query="all_access")
        (row,) = self.table(r["tsv"])
        self.assertEqual((row["reads"], row["traces_status"], row["nvdriver_status"]), ("3", "found", "not_requested"))
        self.assertEqual(len(self.table(r["trace_accesses_tsv"])), 3)


class StockStaticScopeTests(Fixture):
    """Defect 8 (r/092, r/093: stock_static not_found for 0x0 while the GM107 trace shows the stock driver reading it)."""

    def test_scope_says_what_was_searched_and_traces_contradict_never(self):
        import mcp_server, stockhal, tools_callsites
        with patch.object(stockhal, "configured", return_value={"stock_object": "/unused"}), \
             patch.object(tools_callsites, "t_stock_register_refs", return_value=dict(STOCK_REFS_0)):
            r = mcp_server.t_register(address="0x0", chip="GM107", sources=["traces", "stock_static"])
            tsv = mcp_server.t_register(address="0x0", chip="GM107", sources=["traces", "stock_static"], format="tsv")
        ss = r["stock_static"]
        self.assertEqual(ss["evidence_status"], "not_found")
        for helper in tools_callsites._REGISTER_ARGUMENTS:
            self.assertIn(helper, ss["scope"])
        self.assertIn("constant equal to this address", ss["scope"])
        self.assertIn("does not mean the stock driver never", ss["not_searched"])
        self.assertIn("trace.20Y2jOXn 3 reads", ss["observed_in_traces"])
        (row,) = TsvTests.table(tsv["tsv"])
        self.assertEqual(row["stock_static_status"], "not_found")
        self.assertIn("stock_static observed_in_traces: trace.20Y2jOXn 3 reads", row["source_notes"])
        self.assertIn("stock_static scope: calls in the configured stock object", row["source_notes"])


def _real_ready():
    rnndb = getattr(registers, "rnndb_chips", lambda: registers.ENVY)  # (base tree: no list function)
    return registers.NVDRIVER and rnndb() and registers.SWREF and any(
        t.get("chip") == "GM107" for t in registers.TRACES)


@unittest.skipUnless(_real_ready(), "nvdriver, envytools rnndb (build/rnndb-generated), swref or the GM107 trace is not configured")
class RealSourceTests(unittest.TestCase):
    """The reviewer's calls on the configured sources."""

    def test_r122_r125(self):
        import mcp_server
        with self.assertRaisesRegex(ValueError, "unknown chip 'GX999'"):
            mcp_server.t_register(address="0x0", chip="GX999", sources=["name", "traces"])
        r = mcp_server.t_register(address="0x0", chip="GP104", sources=["traces"])
        self.assertEqual(r["traces_evidence_status"], "not_available")

    def test_r030_lines_and_classes(self):
        import mcp_server
        r = mcp_server.t_register(address="0x0", chip="GM107", sources=["name", "nvdriver"], nvdriver_limit=1000)
        nv = r["nvdriver"]
        self.assertLess(nv["count"], nv["occurrences"])
        self.assertEqual(sum(c["lines"] for c in nv["by_file_class"].values()), nv["count"])
        self.assertEqual(sum(c["occurrences"] for c in nv["by_file_class"].values()), nv["occurrences"])
        if nv["rev"] == COMMIT:  # the reviewer's revision: 60,678 rows were 14,444 distinct lines (r/T3)
            self.assertEqual((nv["count"], nv["occurrences"]), (14444, 60678))
        fam = {(n["name"], n["header"]) for n in r["nvidia_names"]["requested_family"]}
        self.assertIn(("NV_PMC_BOOT_0", "maxwell/gm107/dev_pmc.h"), fam)
        self.assertTrue(all(n["header"].startswith("maxwell/") for n in r["nvidia_names"]["requested_family"]))
        self.assertEqual(r["nvdriver_semantic"]["result_kind"], "candidates")
        self.assertTrue(r["nvdriver_revisions"]["consistent"])


if __name__ == "__main__":
    unittest.main()
