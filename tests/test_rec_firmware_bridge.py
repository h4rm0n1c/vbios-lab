"""fw_vbios_ucodes uses the one nvrs bridge cache (no second cold build under TMPDIR) and labels a failed nvdriver
cross-check not_available instead of leaving only a note.

Found by the qualification toolchain shims: `python3 -m vbioslab regress` in a sandbox ran `cargo build` for
TMPDIR/vbios-lab-nvrs-bridge 18 times (firmware.py), which with a fresh HOME made rustup download the pinned toolchain;
regress still passed because the failure became nvdriver_devinit_note."""
import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import firmware, nvrs


class FirmwareBridgeTests(unittest.TestCase):
    def test_bridge_uses_default_cache_and_failure_is_labelled(self):
        calls = []
        def fake(path, command, cache_dir=None):
            calls.append(cache_dir)
            raise RuntimeError("nvrs bridge exited 97")
        src = Path(firmware.__file__).read_text()
        self.assertNotIn('"vbios-lab-nvrs-bridge"', src, "second bridge cache under TMPDIR")
        rows = [{"application_id": 4, "target_id": 1}, {"application_id": 5, "descriptor_version": 3}]
        with patch.object(nvrs, "run_command", side_effect=fake):
            firmware._nvdriver_crosscheck("/x.rom", rows)
        self.assertEqual(calls, [None, None])
        self.assertEqual(rows[0]["nvdriver_devinit_evidence_status"], "not_available")
        self.assertEqual(rows[1]["nvdriver_fwsec_evidence_status"], "not_available")
        self.assertIn("exited 97", rows[0]["nvdriver_devinit_note"])


if __name__ == "__main__":
    unittest.main()
