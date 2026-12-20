"""fw_program_census must apply the same index-stamp contract as the other corpus tools (upgrade finding)."""
import json, os, sys, tempfile, unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import tools_program_census as tpc  # noqa: E402


class CensusIndexStamp(unittest.TestCase):
    def _stale_index(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump({"schema": "vbios-lab/inventory/2", "tool": "vbios-lab 0.7.0", "layers": [], "records": []}, f)
        self.addCleanup(os.unlink, path)
        return path

    def test_stale_index_is_refused_before_building(self):
        path = self._stale_index()
        tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VBIOSLAB_ALLOW_INDEX_MISMATCH", None)
            with patch.object(tpc.program_census, "build_census", side_effect=AssertionError("built from a stale index")):
                with self.assertRaisesRegex(ValueError, "vbios-lab 0.7.0"):
                    tpc.fw_program_census(sources=["vbios"], index_path=path)

    def test_override_is_visible_in_the_reply(self):
        path = self._stale_index()
        tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None
        fake = {"schema": 14, "programs": [], "families": [], "source_stats": {}, "program_count": 0, "family_count": 0}
        with patch.dict(os.environ, {"VBIOSLAB_ALLOW_INDEX_MISMATCH": "1"}):
            with patch.object(tpc.program_census, "build_census", return_value=fake):
                reply = tpc.fw_program_census(sources=["vbios"], index_path=path)
        self.assertFalse(reply["index"]["version_match"])
        self.assertIn("VBIOSLAB_ALLOW_INDEX_MISMATCH=1", reply["index"]["warning"])
        tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None


if __name__ == "__main__":
    unittest.main()
