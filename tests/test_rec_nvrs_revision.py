"""nvrs_* replies say which nvdriver commit the transforms ran at and whether it is the commit nv_register and
evidence_lookup read (fresh consumer review, defect 3: 0ec167a0 vs e4159100 with no warning)."""
import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import mcp_server


class RevisionNoteTests(unittest.TestCase):
    def _note(self, used, ref):
        class P: stdout = ref + "\n"
        with patch.object(mcp_server.subprocess, "run", return_value=P()):
            return mcp_server._nvdriver_revision_note(used)

    def test_different_commits_are_flagged(self):
        n = self._note(["0ec167a0a3c1994945d9ed9160a5b19d26d23ac7"], "e4159100d7148f62c53b6d48fc6e8174446b7f57")
        self.assertFalse(n["same_commit"])
        self.assertIn("do not join", n["note"])

    def test_same_commit_is_stated(self):
        c = "e4159100d7148f62c53b6d48fc6e8174446b7f57"
        self.assertTrue(self._note([c], c)["same_commit"])


if __name__ == "__main__":
    unittest.main()
