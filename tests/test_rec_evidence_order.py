"""evidence_lookup pages must concatenate to one order whatever the page size.

The qualification paging check found that GV100's 133 nvdriver hits came back in a different order with limit 7 than
with limit 20: hits were selected in (rank, path, line-number) order but each page was re-sorted by the location
string, where "HANDOFF.md:544" sorts before "HANDOFF.md:7"."""
import os, sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import evidence_index as ei

# Ref shape of the evidence index (kind, path, line); same rank, lines that sort differently as text and as numbers.
REFS = [({"kind": "nvdriver", "path": "HANDOFF.md", "line": n}, 1) for n in (7, 9, 544, 60, 1000, 8, 75, 3)]


class EvidenceOrderTests(unittest.TestCase):
    def _all(self, limit):
        out, offset = [], 0
        # nvdriver hits come from the direct search at the resolved commit (0.9.1), not from the index.
        scan = {"refs": [({**r}, k) for r, k in REFS], "commit": "c" * 40, "commit_is_configured_revision": True,
                "lines": {("nvdriver", r["path"], r["line"]): "GV100 line" for r, _k in REFS}}
        with patch.object(ei, "_load_index", return_value=({}, True, 0.0, {})), \
             patch.object(ei, "_scan_nvdriver", side_effect=lambda terms: scan), \
             patch.object(ei, "_nvdriver", return_value="/x"), patch.object(ei, "_revision", return_value="r"), \
             patch.object(ei, "_research_dirs", return_value=[]), patch.dict(os.environ, {"VBIOSLAB_GITHUB_REPO": ""}):
            while offset is not None:
                r = ei.lookup("GV100", limit=limit, offset=offset)["sources"]["nvdriver"]
                out += [h["location"] for h in r["hits"]]
                offset = r["next_offset"]
        return out

    def test_page_size_does_not_change_the_order(self):
        whole = self._all(8)
        self.assertEqual(whole, ["HANDOFF.md:%d" % n for n in sorted(n for (r, _k) in REFS for n in [r["line"]])])
        for limit in (1, 3, 5):
            self.assertEqual(self._all(limit), whole, limit)


if __name__ == "__main__":
    unittest.main()
