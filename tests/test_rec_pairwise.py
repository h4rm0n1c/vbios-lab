"""vbios_pairwise on an image without a BIT table (bit: null, observed: {}) must say so, not raise KeyError 'P'.

Found by the qualification harness: GM107 fd7bf204b922789a against afa9b787f215b264 (ASUS G501JW, 10de:139b, a
70144-byte image whose inventory record has bit: null and observed: {}) raised KeyError 'P' in 0.9.0 and the candidate."""
import io, sys, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import pairwise

NO_BIT = {"sha256": "afa9b787f215b264" + "0" * 48, "prefix_bytes": 0, "bit": None, "observed": {}, "decoded": {}}
WITH_P = {"sha256": "fd7bf204b922789a" + "0" * 48, "prefix_bytes": 0,
          "bit": {"tokens": [{"id": "2", "version": 1, "size": 4, "ptr": 0x100, "rel": 0x100}]},
          "observed": {"P": {"tables": {"0x00": {"ptr": 0x200, "rel": 0x200, "version": 64},
                                        "0x04": {"ptr": 0x240, "rel": 0x240, "version": 17}}}}, "decoded": {}}


class PairwiseNoBitTests(unittest.TestCase):
    def _raw(self, a, b):
        buf = io.StringIO()
        with patch.object(pairwise, "window", wraps=pairwise.window), \
             patch("corpuslib.file_bytes", return_value=bytes(0x400)), redirect_stdout(buf):
            pairwise.raw(a, b)
        return buf.getvalue()

    def test_image_without_bit_table_is_reported_not_raised(self):
        out = self._raw(WITH_P, NO_BIT)
        self.assertIn("B has no BIT table", out)
        self.assertNotIn("identical", out)
        out = self._raw(NO_BIT, WITH_P)
        self.assertIn("A has no BIT table", out)

    def test_tables_still_compared_when_both_have_p(self):
        out = self._raw(WITH_P, WITH_P)
        self.assertEqual(out.count("identical"), 2)


if __name__ == "__main__":
    unittest.main()
