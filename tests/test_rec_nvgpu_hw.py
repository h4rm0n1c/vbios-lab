"""nvgpu_hw: an empty answer says whether the headers were searched (not_found + scope) or are missing (not_available);
unknown chip/unit filters are errors listing valid values, never a silent count of 0."""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import nvgpu_hw

# Lines copied from the configured nvgpu tree (tu104/hw_pwr_tu104.h).
HEADER = "#define pwr_falcon_irqsset_r()                                     (0x0010a000U)\n"


class NvgpuEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        Path(tmp.name, "tu104").mkdir()
        Path(tmp.name, "tu104", "hw_pwr_tu104.h").write_text(HEADER)
        p = mock.patch.dict(os.environ, {"VBIOSLAB_NVGPU_HW": tmp.name}); p.start(); self.addCleanup(p.stop)

    def test_found_and_not_found_are_labelled(self):
        r = nvgpu_hw.lookup(name="irqsset")
        self.assertEqual((r["count"], r["evidence_status"]), (1, "found"))
        r = nvgpu_hw.lookup(name="NO_SUCH_REGISTER_NAME")
        self.assertEqual((r["count"], r["evidence_status"]), (0, "not_found"))
        self.assertIn("1 chip", r["scope"])

    def test_unknown_chip_or_unit_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "gv100.*tu104"):
            nvgpu_hw.lookup(name="irqsset", chip="gv100")
        with self.assertRaisesRegex(ValueError, "nounit.*pwr"):
            nvgpu_hw.lookup(name="irqsset", unit="nounit")

    def test_unconfigured_is_not_available(self):
        with mock.patch.object(nvgpu_hw, "configured_root", return_value=None):
            r = nvgpu_hw.lookup(name="irqsset")
        self.assertEqual(r["evidence_status"], "not_available")
        self.assertIn("VBIOSLAB_NVGPU_HW", r["reason"])


if __name__ == "__main__":
    unittest.main()
