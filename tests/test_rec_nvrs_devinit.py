"""nvrs_vbios devinit: a missing PMU Devinit row is scoped to that parser path, not read as 'no init data'.

Real shape: GM107 fd7bf204b922789a (asus-gtx-750) through nvdriver 0ec167a0 gives
{"status": "error", "error": "NoDevinitEntry"}; the image has BIT 'I' init scripts."""
import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import nvrs

REAL = {"nvdriver_commit": "0ec167a0a3c1994945d9ed9160a5b19d26d23ac7", "nvdriver_tree": "/x", "nvdriver_dirty": False,
        "result": {"status": "error", "error": "NoDevinitEntry"}}


class DevinitApplicabilityTests(unittest.TestCase):
    def test_absent_devinit_row_is_scoped_not_found(self):
        for err in ("NoDevinitEntry", "NoPmuLookupTable", "NoFalconDataToken"):
            item = dict(REAL, result={"status": "error", "error": err})
            with patch.object(nvrs, "run_command", return_value=item):
                out = nvrs.nvrs_vbios("/x.rom")["commands"][0]
            self.assertEqual(out["evidence_status"], "not_found", err)
            self.assertIn("application 4 / target 1", out["scope"])
            self.assertIn("vbios_initregs", out["scope"])

    def test_other_parser_errors_are_not_relabelled(self):
        item = dict(REAL, result={"status": "error", "error": "BadUcodeDesc"})
        with patch.object(nvrs, "run_command", return_value=item):
            out = nvrs.nvrs_vbios("/x.rom")["commands"][0]
        self.assertNotIn("evidence_status", out)


if __name__ == "__main__":
    unittest.main()
