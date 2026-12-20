"""A lossy trace never gives `found` counts (fresh consumer review, defect 2: GV100 0x0 reported reads 3314, writes 0,
traces_evidence_status found with 14,522,752 events lost between its first and last access)."""
import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import registers

TRACE = {"name": "v100-sxm2-b3-stock-580", "chip": "GV100"}
HIT = {"trace": "v100-sxm2-b3-stock-580", "chip": "GV100", "reads": 3314, "writes": 0,
       "lost_events_between_first_and_last": 14522752}


class TraceLossTests(unittest.TestCase):
    def _reply(self, lost):
        meta = [{"trace": TRACE["name"], "lost_events": lost}]
        with patch.object(registers, "TRACES", [TRACE]), \
             patch.object(registers, "trace_hits", return_value=[dict(HIT)]), \
             patch.object(registers, "traces_meta", return_value=meta), \
             patch.object(registers, "trace_nvdriver_commits", return_value={}):
            return registers.register("GV100", 0x0, sources=("traces",))

    def test_lossy_trace_with_hits_is_partial(self):
        r = self._reply(14522752)
        self.assertEqual(r["traces_evidence_status"], "partial")
        self.assertIn("lower bounds", r["traces_evidence_coverage"])

    def test_lossless_trace_with_hits_is_found(self):
        self.assertEqual(self._reply(0)["traces_evidence_status"], "found")


if __name__ == "__main__":
    unittest.main()
