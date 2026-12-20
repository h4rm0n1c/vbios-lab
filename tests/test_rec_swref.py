"""C11: a configured swref directory that is missing or holds no headers is missing evidence, not 'no NVIDIA names'."""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import registers


class SwrefAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, registers, "_swref", registers._swref)
        registers._swref = None

    def test_missing_directory_is_not_available(self):
        with patch.object(registers, "SWREF", "/nonexistent/qualify-swref"):
            with self.assertRaises(OSError):
                registers.nvidia_names(0x1000)
        self.assertIsNone(registers._swref, "a failed load must not be cached as an empty index")

    def test_directory_without_headers_is_not_available(self):
        with tempfile.TemporaryDirectory() as d, patch.object(registers, "SWREF", d):
            with self.assertRaises(OSError):
                registers.nvidia_names(0x1000)

    def test_real_header_shape_is_indexed(self):
        # Line copied from the configured swref: rubin/gr100/dev_pmc.h:26
        with tempfile.TemporaryDirectory() as d:
            Path(d, "gr100").mkdir()
            Path(d, "gr100", "dev_pmc.h").write_text(
                "#define NV_PMC_BOOT_0                                    0x00000000 /* R--4R */\n")
            with patch.object(registers, "SWREF", d):
                self.assertEqual(registers.nvidia_names(0), [{"name": "NV_PMC_BOOT_0", "header": "gr100/dev_pmc.h"}])
                self.assertEqual(registers.nvidia_names(4), [])

    def test_names_in_one_header_have_a_stable_order(self):
        # Two defines at one address in one header (as NV_PMC_BOOT_0 / NV_PMC_ZB_BOOT_0 can be): the order must not
        # depend on the process hash seed.
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            Path(d, "gr100").mkdir()
            Path(d, "gr100", "dev_pmc.h").write_text(
                "#define NV_PMC_ZB_BOOT_0                                 0x00000000 /* R--4R */\n"
                "#define NV_PMC_BOOT_0                                    0x00000000 /* R--4R */\n")
            code = ("import sys; sys.path.insert(0, %r); import registers; registers.SWREF = %r; "
                    "print([n['name'] for n in registers.nvidia_names(0)])"
                    % (str(Path(registers.__file__).parent), d))
            outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                   env={**os.environ, "PYTHONHASHSEED": str(s)}).stdout for s in range(8)}
        self.assertEqual(outs, {"['NV_PMC_BOOT_0', 'NV_PMC_ZB_BOOT_0']\n"})


if __name__ == "__main__":
    unittest.main()
