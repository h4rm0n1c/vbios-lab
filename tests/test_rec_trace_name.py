"""nv_register trace= : a configured trace name selects that trace; an unknown name is an error listing valid names.

Candidate regression (29e38a3): the unknown-name check compared the caller's name with a key that configured trace
entries do not have, so every named trace was reported "unknown" and not_available even when its hits were listed."""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import registers

# Line shape of the configured GM107 log (trace.20Y2jOXn/qemu.log.gz).
LOG = ("vfio_region_write  (0000:0a:00.0:region0+0xe4fc, 0xc80, 4)\n"
       "vfio_region_write  (0000:0a:00.0:region0+0xe4fc, 0xc81, 4)\n")


class TraceNameTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        log = Path(d.name, "gm107.qemu"); log.write_text(LOG)
        self.traces = [{"name": "gm107-test", "chip": "GM107", "format": "qemu-vfio", "path": str(log)}]
        p = patch.object(registers, "TRACES", self.traces); p.start(); self.addCleanup(p.stop)

    def test_named_configured_trace_is_used(self):
        r = registers.register("GM107", 0xe4fc, sources=("traces",), trace="gm107-test")
        self.assertEqual([t["writes"] for t in r["traces"]], [2])
        self.assertEqual(r["traces_evidence_status"], "found")

    def test_unknown_trace_is_an_error_naming_valid_traces(self):
        with self.assertRaisesRegex(ValueError, "no_such_trace.*gm107-test"):
            registers.register("GM107", 0xe4fc, sources=("traces",), trace="no_such_trace")
        with self.assertRaisesRegex(ValueError, "no_such_trace.*gm107-test"):
            registers.registers("GM107", [0xe4fc], sources=("traces",), trace="no_such_trace")


if __name__ == "__main__":
    unittest.main()
