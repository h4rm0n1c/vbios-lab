"""vbioslab.registers: hex-literal matching, trace indexing, and the envytools name layer when it is built."""
import gzip, os, re, sys, tempfile, unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import registers  # noqa: E402


class LiteralTests(unittest.TestCase):
    def test_every_spelling_matches_and_neighbours_do_not(self):
        pat = re.compile(registers.literal_pattern(0x100c80))
        for hit in ("0x100c80", "0x10_0c80", "0x0010_0C80", "0X00100c80", "(0x100c80)"):
            self.assertTrue(pat.search(hit), hit)
        for miss in ("0x100c84", "0x1100c80", "0x100c800", "100c80"):
            self.assertFalse(pat.search(miss), miss)


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        self.tmp.write("MARK 1.0 bind\nR 101000 0x8 1.1\nMARK 0.0 Lost 7 events.\nMARK 0.0 Lost 3 events.\nMARK 2.0 workload\n"
                       "W 101000 0x9 2.1\nW 101000 0x9 2.2\nR 101000 0x9 2.3\n")
        self.tmp.close()
        self.saved = registers.TRACES
        registers.TRACES = [{"name": "synthetic", "chip": "GP104", "path": self.tmp.name}]
        registers._trace_cache.clear()

    def tearDown(self):
        registers.TRACES = self.saved
        registers._trace_cache.clear()
        os.unlink(self.tmp.name)

    def test_counts_values_phase_and_lost_events(self):
        (row,) = registers.trace_hits(0x101000, "GP104")
        self.assertEqual((row["reads"], row["writes"], row["lost_events_between_first_and_last"]), (2, 2, 10))
        self.assertEqual(row["first"], {"kind": "R", "value": "0x8", "line": 2, "mark": "bind"})
        self.assertEqual(row["last"], {"kind": "R", "value": "0x9", "line": 8, "mark": "workload"})
        self.assertEqual(row["writes_in_order"], [{"line": 6, "value": "0x9", "mark": "workload"},
                                                  {"line": 7, "value": "0x9", "mark": "workload"}])
        (meta,) = registers.traces_meta("GP104")
        self.assertEqual(meta["lost_marks"], [{"first_line": 3, "last_line": 4,
                                               "marks": [{"line": 3, "lost": 7, "mark": "bind"},
                                                         {"line": 4, "lost": 3, "mark": "bind"}],
                                               "lost": 10}])

    def test_absent_address_has_the_same_keys_and_other_chips_are_skipped(self):
        (row,) = registers.trace_hits(0x100c80, "GP104")
        self.assertEqual(set(row), set(registers.trace_hits(0x101000, "GP104")[0]))
        self.assertEqual((row["reads"], row["writes"], row["first"], row["writes_in_order"]), (0, 0, None, []))
        self.assertEqual(registers.trace_hits(0x101000, "GV100"), [])

    def test_flat_rows_for_tsv(self):
        res = registers.registers("GP104", ["0x101000", "0x100c80"], sources=("traces",))
        rows = list(registers.rows(res))
        self.assertEqual([r["address"] for r in rows], ["0x101000", "0x100c80"])
        self.assertEqual(rows[0]["written_values_in_order"], "0x9,0x9")
        self.assertEqual(set(rows[0]), set(registers.TSV_COLUMNS))
        self.assertIsNone(rows[0]["block"])
        self.assertIsNone(rows[0]["block_on_other_chips"])

    def test_qemu_vfio_gzip_first_read_and_all_access(self):
        path = self.tmp.name + ".gz"
        try:
            with gzip.open(path, "wt") as f:
                f.write("vfio_region_write  (0000:0a:00.0:region0+0x137f20, 4) = 0x1\n"
                        "vfio_region_read  (0000:0a:00.0:region0+0x137f20, 4) = 0x130f9985\n"
                        "vfio_region_read  (0000:0a:00.0:region0+0x137f20, 4) = 0x2\n")
            registers.TRACES = [{"name": "gm107-fixture", "chip": "GM107", "path": path, "format": "qemu-vfio"}]
            registers._trace_cache.clear()
            (first,) = registers.trace_hits(0x137f20, "GM107", query="first_read")
            self.assertEqual((first["chip"], first["trace"], first["first_read"]["value"]),
                             ("GM107", "gm107-fixture", "0x130f9985"))
            self.assertEqual(len(first["accesses"]), 1)
            (all_access,) = registers.trace_hits(0x137f20, "GM107", trace="gm107-fixture", query="all_access")
            self.assertEqual([(a["kind"], a["value"], a["width"]) for a in all_access["accesses"]],
                             [("W", "0x1", 4), ("R", "0x130f9985", 4), ("R", "0x2", 4)])
        finally:
            registers.TRACES = [{"name": "synthetic", "chip": "GP104", "path": self.tmp.name}]
            registers._trace_cache.clear()
            if os.path.exists(path): os.unlink(path)

    def test_qemu_vfio_plain_text(self):
        path = self.tmp.name + ".qemu"
        with open(path, "w") as f:
            f.write("vfio_region_read (0000:0a:00.0:region0+0x137f20, 4) = 0x1\n")
        try:
            registers.TRACES = [{"name": "plain-qemu", "chip": "GM107", "path": path, "format": "qemu-vfio"}]
            registers._trace_cache.clear()
            (row,) = registers.trace_hits(0x137f20, "GM107", query="first_read")
            self.assertEqual(row["first_read"]["value"], "0x1")
        finally:
            registers.TRACES = [{"name": "synthetic", "chip": "GP104", "path": self.tmp.name}]
            registers._trace_cache.clear()
            os.unlink(path)

    def test_rows_keep_fallback_block_separate(self):
        result = {"registers": [{"address": "0x118000", "block": None, "block_on_other_chips": "PBFB", "traces": []}]}
        row = next(registers.rows(result))
        self.assertIsNone(row["block"])
        self.assertEqual(row["block_on_other_chips"], "PBFB")

    def test_nvdriver_index_scans_once_and_filters_optional_paths(self):
        commit = "a" * 40
        resolved = type("P", (), {"stdout": commit + "\n", "stderr": "", "returncode": 0})()
        out = f"{commit}:src/a.c:1:0x100c80\n{commit}:kernel-open/b.h:2:0x0010_0C80\n{commit}:tools/a.py:3:0x100c80\n{commit}:tests/a.py:4:0x100c80\n"
        grep = type("P", (), {"stdout": out, "stderr": "", "returncode": 0})()
        registers._nvref_cache.clear()
        with patch.object(registers, "NVDRIVER", "/nvdriver"), patch.object(registers.subprocess, "run", side_effect=[resolved, grep]) as run:
            idx = registers._nvdriver_index("origin/master")
            self.assertEqual(len(idx[0x100c80]), 4)  # mock output ignores path filters; command paths below are authoritative
            self.assertEqual(run.call_count, 2)
            self.assertIn("rev-parse", run.call_args_list[0].args[0])
            self.assertIn("src", run.call_args_list[1].args[0])
            self.assertNotIn("tools", run.call_args_list[1].args[0])
        registers._nvref_cache.clear()
        with patch.object(registers, "NVDRIVER", "/nvdriver"), patch.object(registers.subprocess, "run", side_effect=[resolved, grep]) as run:
            with patch("semantic.build", return_value={"commit": commit}), patch("semantic.references", return_value={"count": 0, "references": []}):
                batch = registers.registers("GV100", ["0x100c80", "0x200"], sources=("nvdriver",), include_tools_tests=True)
            self.assertEqual(run.call_count, 2)
            cmd = run.call_args_list[1].args[0]
            self.assertIn("tools", cmd); self.assertIn("tests", cmd)
            self.assertTrue(all("nvdriver" in r for r in batch["registers"]))
            self.assertEqual(batch["registers"][0]["nvdriver"]["lines"][0]["kind"], "src")
            self.assertEqual({h["kind"] for h in batch["registers"][0]["nvdriver"]["lines"]},
                             {"src", "kernel", "tool", "test"})
        registers._nvref_cache.clear()

    def test_block(self):
        self.assertEqual(registers.block("PGRAPH.GPC_BROADCAST.X"), "PGRAPH")
        self.assertEqual(registers.block("PCOPY[0]+0x200"), "PCOPY")
        self.assertIsNone(registers.block(None))

    def test_devinit_trace_comparison_and_loss_context(self):
        with open(self.tmp.name, "w") as f:
            f.write("MARK 0 bind\nMARK 0 Lost 5 events.\nMARK 1 work\n"
                    "W 101000 0x9 2\nW 101004 0x5 3\nW 101008 0x9 4\nW 10100c 0x5 5\n"
                    "W 101014 0x2 6\nR 101010 0x3 7\n")
        registers._trace_cache.clear()
        records = [{"kind": "called", "index": 0, "opcode": "0x7a", "role": "write", "register": 0x101000, "data": 9},
                   {"kind": "called", "index": 0, "opcode": "0x6e", "role": "masked write", "register": 0x101004, "mask": 0xfffffffc, "data": 1},
                   {"kind": "called", "index": 0, "opcode": "0x58", "role": "sequence write", "register": 0x101008, "data": [8, 9]},
                   {"kind": "called", "index": 0, "opcode": "0x8f", "role": "strap-indexed write", "register": 0x10100c,
                    "data": [4, 5], "strap_values": [{"strap_index": 0, "value": 4}, {"strap_index": 1, "value": 5}]},
                   {"kind": "called", "index": 0, "opcode": "0x7a", "role": "write", "register": 0x101014, "data": 3},
                   {"kind": "called", "index": 0, "opcode": "0x7a", "role": "write", "register": 0x101010, "data": 3},
                   {"kind": "called", "index": 0, "opcode": "0x7a", "role": "write", "register": 0x100c80, "data": 1}]
        segment = {"id": 4, "first_line": 1, "last_line": 9, "stage": "synthetic"}
        with patch.object(registers, "segment_at", return_value=segment):
            result = registers.compare_initregs(records, "GP104")
        match, masked, sequence, strap, diff, read_only, absent = result["rows"]
        self.assertEqual(match["observed_trace"]["status"], "written_match")
        self.assertEqual(match["observed_trace"]["segment"], segment)
        self.assertEqual(masked["observed_trace"]["status"], "written_match")
        self.assertEqual(sequence["observed_trace"]["status"], "written_match")
        self.assertEqual((strap["observed_trace"]["status"], strap["observed_trace"]["matched_strap_index"]), ("written_match", 1))
        self.assertEqual(diff["observed_trace"]["status"], "partial")
        self.assertEqual(diff["observed_trace"]["status_before_loss"], "written_diff")
        self.assertEqual(read_only["observed_trace"]["status"], "partial")
        self.assertEqual(read_only["observed_trace"]["status_before_loss"], "read_only")
        self.assertEqual(absent["observed_trace"]["status"], "partial")
        self.assertEqual(absent["observed_trace"]["trace_lost_events"], registers.traces_meta("GP104")[0]["lost_events"])
        self.assertGreater(absent["observed_trace"]["trace_lost_events"], 0)
        # R = (R & 0xffffffff) | 0 constrains no bit, so agreement with the trace says nothing.
        identity = [{"kind": "called", "index": 0, "opcode": "0x6e", "role": "masked write", "register": 0x101000,
                     "mask": 0xffffffff, "data": 0}]
        with patch.object(registers, "segment_at", return_value=segment):
            (row,) = registers.compare_initregs(identity, "GP104")["rows"]
        self.assertEqual(row["observed_trace"]["status"], "written_unconstrained")
        # Seven registers, one record each: every register's status set is a single status.
        self.assertEqual(result["registers_with_status"]["synthetic"], {"partial": 3, "written_match": 4})
        self.assertEqual(result["register_status_sets"]["synthetic"], {"partial": 3, "written_match": 4})


class FalconNameTests(unittest.TestCase):
    def test_attributed_names_do_not_overwrite_envytools_name(self):
        with patch.object(registers, "name", return_value="PDAEMON.CAPS2"):
            r = registers.register("GP104", 0x10a12c, sources=("name",))
        self.assertEqual(r["name"], "PDAEMON.CAPS2")
        fn = r["falcon_names"]
        self.assertEqual((fn["address"], fn["base"], fn["offset"], fn["block"]),
                         ("0x10a12c", "0x10a000", "0x12c", "PDAEMON/PMU"))
        self.assertIn("separate from envytools rnndb", fn["name_layer"])
        names = {n["name"]: n for n in fn["names"]}
        self.assertIn("CAPS2", names)
        self.assertIn("HWCFG1", names)
        self.assertEqual({f["name"] for f in names["CAPS2"]["fields"]},
                         {"VERSION", "CRYPT", "SUBVERSION", "CODE_PORTS", "DATA_PORTS",
                          "VM_PAGES_LOG2", "UNK27", "IO_ADDR_TYPE", "UAS", "UNK31"})
        self.assertTrue(any("IO_ADDR_TYPE" in c and "PRIV_DIRECT" in c for c in fn["conflicts"]))
        for entry in fn["names"]:
            for key in ("source", "author", "licence", "version", "where", "applicability",
                        "confidence", "name_evidence", "fields"):
                self.assertTrue(entry.get(key), (entry.get("name"), key))

    def test_falcon_name_entries_cover_conflicts_and_unidentified_register(self):
        cases = {
            0x10a160: ["UAS_IO_WINDOW", "TSEC_FALCON_CMEMBASE"],
            0x10a164: ["UAS_CONFIG", "TSEC_FALCON_DMEMAPERT"],
            0x10a168: ["UAS_FAULT_ADDR", "EXTERRADDR", "TSEC_FALCON_EXTERRADDR"],
            0x10a16c: ["UAS_FAULT_STATUS", "EXTERRSTAT", "TSEC_FALCON_EXTERRSTAT"],
            0x10a240: ["UNK240", "SCTL"],
            0x10a244: ["TSEC_FALCON_SSTAT", "SERRSTAT"],
            0x10a268: ["DMEM_BOUNDARY"],
        }
        for address, expected in cases.items():
            with patch.object(registers, "name", return_value=None), patch.object(registers, "nvidia_names", return_value=[]):
                r = registers.register("GP104", address, sources=("name",))
            file_entry = r["falcon_names"]
            self.assertEqual([n["name"] for n in file_entry["names"]], expected)
            self.assertTrue(file_entry["conflicts"], address)
            for entry in file_entry["names"]:
                self.assertIn("licence", entry)
                self.assertIn("name_evidence", entry)
                self.assertIn("confidence", entry)
                self.assertIn("applicability", entry)
        with patch.object(registers, "name", return_value=None), patch.object(registers, "nvidia_names", return_value=[]):
            r = registers.register("GP104", 0x10a26c, sources=("name",))
        self.assertTrue(r["falcon_names"]["unidentified"])
        self.assertEqual(r["falcon_names"]["names"], [])
        self.assertIn("unidentified", r["falcon_names"]["note"])
        # Fields in the two names for 0x164 both expose ENABLE at bit 16.
        with patch.object(registers, "name", return_value=None), patch.object(registers, "nvidia_names", return_value=[]):
            r = registers.register("GP104", 0x10a164, sources=("name",))
        for entry in r["falcon_names"]["names"]:
            self.assertIn({"name": "ENABLE", "bits": "16"}, entry["fields"])

    def test_names_available_without_envytools_and_only_in_the_falcon_block(self):
        with patch.object(registers, "name", return_value={"error": "envytools not configured"}):
            r = registers.register("GP104", 0x10a164, sources=("name",))
        self.assertIn("name_error", r)
        self.assertIn("falcon_names", r)
        with patch.object(registers, "name", return_value="OTHER"), patch.object(registers, "nvidia_names", return_value=[]):
            r = registers.register("GP104", 0x101000, sources=("name",))
        self.assertNotIn("falcon_names", r)
        with patch.object(registers, "name", return_value=None), patch.object(registers, "nvidia_names", return_value=[]):
            batch = registers.registers("GP104", ["0x10a12c", "0x10a26c"], sources=("name",))
        self.assertIn("falcon_name_layer", batch)
        self.assertEqual(batch["registers"][0]["falcon_names"]["offset"], "0x12c")
        self.assertTrue(batch["registers"][1]["falcon_names"]["unidentified"])
        # Unknown offsets inside the block have no fabricated entry.
        import falcon_registers
        self.assertIsNone(falcon_registers.falcon_names(0x10a130))
        self.assertIsNone(falcon_registers.falcon_names(0x1012c))


@unittest.skipUnless(registers.ENVY and os.path.exists(os.path.join(registers.ENVY, "build", "rnn", "lookup")), "envytools not configured or lookup not built")
class NameTests(unittest.TestCase):
    def test_name_only_without_value_and_fields_with_value(self):
        self.assertEqual(registers.name("GP104", 0x101000), "PSTRAPS.STRAPS0_PRIMARY")
        self.assertIn("RAMCFG = 0x2", registers.name("GP104", 0x101000, 8))

    def test_unknown_address_falls_back_to_older_chips(self):
        r = registers.register("GP104", 0x10f290, sources=("name",))
        self.assertIsNone(r["name"])
        self.assertEqual(r["name_on_other_chips"]["GM204"], "PBFB_BROADCAST.MEM_TIMINGS_0")


if __name__ == "__main__":
    unittest.main()
