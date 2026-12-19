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
        out = "origin/master:src/a.c:1:0x100c80\norigin/master:kernel-open/b.h:2:0x0010_0C80\norigin/master:tools/a.py:3:0x100c80\norigin/master:tests/a.py:4:0x100c80\n"
        fake = type("P", (), {"stdout": out, "returncode": 0})()
        registers._nvref_cache.clear()
        with patch.object(registers, "NVDRIVER", "/nvdriver"), patch.object(registers.subprocess, "run", return_value=fake) as run:
            idx = registers._nvdriver_index("origin/master")
            self.assertEqual(len(idx[0x100c80]), 4)  # mock output ignores path filters; command paths below are authoritative
            self.assertEqual(run.call_count, 1)
            self.assertIn("src", run.call_args.args[0])
            self.assertNotIn("tools", run.call_args.args[0])
        registers._nvref_cache.clear()
        with patch.object(registers, "NVDRIVER", "/nvdriver"), patch.object(registers.subprocess, "run", return_value=fake) as run:
            with patch("semantic.references", return_value={"count": 0, "references": []}):
                batch = registers.registers("GV100", ["0x100c80", "0x200"], sources=("nvdriver",), include_tools_tests=True)
            self.assertEqual(run.call_count, 1)
            cmd = run.call_args.args[0]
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
        self.assertEqual(diff["observed_trace"]["status"], "written_diff")
        self.assertEqual(read_only["observed_trace"]["status"], "read_only")
        self.assertEqual(absent["observed_trace"]["status"], "not_seen")
        self.assertEqual(absent["observed_trace"]["trace_lost_events"], registers.traces_meta("GP104")[0]["lost_events"])
        self.assertGreater(absent["observed_trace"]["trace_lost_events"], 0)
        # R = (R & 0xffffffff) | 0 constrains no bit, so agreement with the trace says nothing.
        identity = [{"kind": "called", "index": 0, "opcode": "0x6e", "role": "masked write", "register": 0x101000,
                     "mask": 0xffffffff, "data": 0}]
        with patch.object(registers, "segment_at", return_value=segment):
            (row,) = registers.compare_initregs(identity, "GP104")["rows"]
        self.assertEqual(row["observed_trace"]["status"], "written_unconstrained")
        self.assertEqual(result["register_counts"]["synthetic"], {"not_seen": 1, "read_only": 1, "written_diff": 1, "written_match": 4})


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
