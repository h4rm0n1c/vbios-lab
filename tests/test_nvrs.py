import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(HERE, "vbioslab"))
import nvrs
import synth
import registers


class NvrsBridgeTests(unittest.TestCase):
    def test_synthetic_nvgi_context_uses_image_coordinates(self):
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(synth.build(nvgi=True, full=True)); f.flush()
            prefix, bit, base, expansion = nvrs._pmu_context(f.name)
            self.assertEqual(prefix, 0x600)
            self.assertGreater(bit, 0)
            self.assertEqual(base, 0x2000)
            self.assertEqual(expansion, 0x200)

    @unittest.skipUnless(os.environ.get("VBIOSLAB_NVDRIVER_SRC"), "nvdriver_src not configured")
    def test_synthetic_rom_runs_through_rust_bridge(self):
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(synth.build(nvgi=True)); f.flush()
            for command in ("devinit", "rom", "pmu-groups", "volt-devices"):
                with self.subTest(command=command):
                    result = nvrs.run_command(f.name, command)
                    self.assertIn("nvdriver_commit", result)
                    self.assertIsInstance(result["result"], dict)
                    if command == "rom": self.assertIn("validate", result["result"])

    def test_unconfigured_build_refuses_with_actionable_message(self):
        if os.environ.get("VBIOSLAB_NVDRIVER_SRC") or registers._CFG.get("nvdriver_src"):
            self.skipTest("nvdriver_src configured")
        with self.assertRaisesRegex(RuntimeError, "VBIOSLAB_NVDRIVER_SRC"):
            nvrs.build()


if __name__ == "__main__":
    unittest.main()
