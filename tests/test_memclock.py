"""`memory_clocks` (vbioslab/memclock.py). The expected rows are answers of stock 580.178.04 (_nv045096rm, run offline with the memory
tables of a GTX 750 Ti image; row maxima 162, 540, 1200 and 3500 MHz)."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vbioslab"))
import evidence, memclock

STOCK = {100: 0, 161: 0, 162: 0, 162.999: 0, 163: 1, 405: 1, 540.999: 1, 541: 2, 1200: 2, 1200.999: 2, 1201: 3, 2505: 3, 3500.999: 3, 3501: 3, 7000: 3}

def row(index, lo, hi, timing=(0, 0xff), delta=0):
    return {"index": index, "min_mhz": lo, "max_mhz": hi, "unused": hi == 0, "straps": [{"timing_index": t, "max_mhz_delta": delta} for t in timing]}

TABLE = {"entries": [row(0, 0, 162, (4, 0xff)), row(1, 0, 540), row(2, 541, 1200), row(3, 1300, 3500, (0, 7))]}

def board(p0=2505, offset=(-2100, 1000)):
    return {"memory": {"clock": TABLE, "configurations": {"configurations": [{"ramcfg_index": 0}, {"ramcfg_index": 1}]}},
            "clock_ranges": {"pstates": {"P0": {"MCLK": [p0, p0]}, "P8": {"MCLK": [405, 405]}}, "offsets": {"P0": {"MCLK": list(offset)}}}}

class MemoryClocks(unittest.TestCase):
    def test_row_as_stock(self):
        for mhz, want in STOCK.items():
            e, above = memclock.choose(TABLE, mhz)
            self.assertEqual((mhz, e["index"], above), (mhz, want, mhz >= 3501))

    def test_order_is_by_maximum_and_the_first_of_two_equal_rows_counts(self):
        t = {"entries": [row(0, 1300, 3500), row(1, 0, 162), row(2, 0, 162), row(3, 0, 0), row(4, 163, 1200)]}
        self.assertEqual([memclock.choose(t, m)[0]["index"] for m in (100, 163, 1201, 9000)], [1, 4, 0, 0])

    def test_offset_of_a_strap_moves_the_maximum(self):
        t = {"entries": [row(0, 0, 162, delta=-10), row(1, 0, 540)]}
        self.assertEqual([memclock.choose(t, m)[0]["index"] for m in (152, 153)], [0, 1])

    def test_section(self):
        m = memclock.memory_clocks(board(), "Maxwell1")
        self.assertEqual(m["pstates"]["P0"], [{"mhz": 2505, "row": 3, "row_mhz": [1300, 3500], "timing_by_strap_index": {"0": 0, "1": 7}}])
        self.assertEqual(m["pstates"]["P8"][0]["timing_by_strap_index"], {"0": 0, "1": None})
        self.assertEqual((m["table_top_mhz"], m["highest_with_offset_mhz"], m["offset_goes_above_table"]), (3500, 3505, True))
        self.assertNotIn("note", m)
        self.assertFalse(memclock.memory_clocks(board(offset=(0, 995)), "Maxwell1")["offset_goes_above_table"])
        self.assertTrue(memclock.memory_clocks(board(p0=3600), "Pascal")["pstates"]["P0"][0]["above_table"])
        self.assertIn("assumption", memclock.memory_clocks(board(), "Kepler")["note"])

    def test_each_strap_chooses_its_own_row(self):
        """Strap 1 moves the maximum of row 0 to 1162 MHz: by the stock rule 1000 MHz is then in row 0 there, and above the table on strap 0."""
        low = {**row(0, 0, 162), "straps": [{"timing_index": 4, "max_mhz_delta": 0}, {"timing_index": 5, "max_mhz_delta": 1000}]}
        b = board(p0=1000, offset=(0, 100))
        b["memory"]["clock"] = {"entries": [low, row(1, 163, 540, (6, 7))]}
        m = memclock.memory_clocks(b, "Maxwell1")
        self.assertEqual(m["pstates"]["P0"], [{"mhz": 1000, "row": 1, "row_mhz": [163, 540], "timing_by_strap_index": {"0": 6, "1": 5},
                                               "row_by_strap_index": {"0": 1, "1": 0}, "above_table_by_strap_index": {"0": True, "1": False}, "above_table": True}])
        self.assertEqual((m["table_top_mhz"], m["offset_goes_above_table"]), (540, True))

    def test_nothing_to_choose_from(self):
        self.assertIsNone(memclock.choose({"entries": [row(0, 0, 0)]}, 405))
        self.assertEqual(memclock.memory_clocks({}, "Pascal")["status"], "absent")
        self.assertEqual(memclock.memory_clocks({**board(), "clock_ranges": {}}, "Pascal")["status"], "absent")

    def test_evidence(self):
        self.assertIn("mem-row-choice", evidence.CITES)

if __name__ == "__main__":
    unittest.main()
