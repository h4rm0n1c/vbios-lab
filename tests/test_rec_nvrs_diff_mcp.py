"""nvrs_diff over MCP (owner decision 1): a chip is required, the refusal gives the exact full-corpus CLI command,
an unknown chip is an error listing the indexed chips, and nvrs_diff / vbios_pairwise apply the index-stamp contract."""
import json, os, sys, tempfile, unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import mcp_server  # noqa: E402
import nvrs_diff  # noqa: E402
from _version import __version__  # noqa: E402


def _index(tool, records=()):
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump({"schema": "vbios-lab/inventory/2", "tool": tool, "layers": [], "records": list(records)}, f)
    return path


REC = {"path": "/x/a.rom", "sha256": "ab" * 32, "nvidia": True, "inferred": {"family": "GM107"}}


class NvrsDiffMcpTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("VBIOSLAB_ALLOW_INDEX_MISMATCH", None)

    def _use(self, path):
        self.addCleanup(os.unlink, path)
        p = patch.object(mcp_server, "INDEX", path); p.start(); self.addCleanup(p.stop)

    def test_chip_is_required_and_refusal_names_the_cli(self):
        self._use(_index("vbios-lab " + __version__, [REC]))
        with patch.object(mcp_server, "nvrs_diff", side_effect=AssertionError("ran the whole corpus")):
            with self.assertRaises(ValueError) as cm:
                mcp_server.t_nvrs_diff()
        msg = str(cm.exception)
        self.assertIn("python3 -m vbioslab nvrs-diff --index " + os.path.abspath(mcp_server.INDEX), msg)
        self.assertIn("--out ", msg)
        self.assertIn("chip", msg)

    def test_unknown_chip_lists_indexed_chips(self):
        path = _index("vbios-lab x", [REC]); self.addCleanup(os.unlink, path)
        with self.assertRaisesRegex(ValueError, "GX999.*GM107"):
            nvrs_diff.diff(path, "GX999")

    def test_stale_index_is_refused(self):
        self._use(_index("vbios-lab 0.7.0", [REC]))
        with patch.object(mcp_server, "nvrs_diff", side_effect=AssertionError("ran on a stale index")):
            with self.assertRaisesRegex(ValueError, "vbios-lab 0.7.0"):
                mcp_server.t_nvrs_diff(chip="GM107")
        with patch.object(mcp_server.vpairwise, "main", side_effect=AssertionError("ran on a stale index")):
            with self.assertRaisesRegex(ValueError, "vbios-lab 0.7.0"):
                mcp_server.t_pairwise("ab" * 8, "ab" * 8)


if __name__ == "__main__":
    unittest.main()
