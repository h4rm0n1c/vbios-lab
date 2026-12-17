"""vbioslab.registers: hex-literal matching, trace indexing, and the envytools name layer when it is built."""
import os, re, sys, tempfile, unittest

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
        self.tmp.write("MARK 1.0 bind\nR 101000 0x8 1.1\nMARK 0.0 Lost 7 events.\nMARK 2.0 workload\n"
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
        self.assertEqual((row["reads"], row["writes"], row["lost_events"]), (2, 2, 7))
        self.assertEqual(row["first"], {"kind": "R", "value": "0x8", "line": 2, "mark": "bind"})
        self.assertEqual(row["last"]["value"], "0x9")
        self.assertEqual(row["written_values"], {"0x9": 2})

    def test_absent_address_and_other_chip(self):
        self.assertEqual(registers.trace_hits(0x100c80, "GP104")[0]["accesses"], 0)
        self.assertEqual(registers.trace_hits(0x101000, "GV100"), [])


@unittest.skipUnless(os.path.exists(os.path.join(registers.ENVY, "build", "rnn", "lookup")), "envytools lookup not built")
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
