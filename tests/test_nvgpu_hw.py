"""The public nvgpu indexer is exercised only with invented macro fixtures."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import nvgpu_hw
import mcp_server

FIXTURE = """#define gr_fecs_method_push_adr_halt_pipeline_v() (0x04U)
#define gr_fecs_method_push_adr_wfi_golden_save_v() (0x09U)
#define gr_fecs_method_push_adr_discover_image_size_v() (0x10U)
#define gr_fecs_method_push_adr_discover_zcull_v() (0x16U)
#define gr_fecs_method_push_adr_discover_pm_v() (0x25U)
#define gr_status_r() (0x00400000U)
#define gr_status_busy_f() (0x1U)
#define gr_status_mask_m() (0x3U)
#define gr_status_shift_s() (0x4U)
#define gr_status_array_r(i) \\
    (0x00400100U + ((i) * 4U))
"""

class NvgpuHwTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "gk20a"
        self.root.mkdir()
        (self.root / "hw_gr_gk20a.h").write_text(FIXTURE)
        self.src = Path(self.tmp.name) / "source.rs"
        self.src.write_text("""const FECS_METHOD_GOLDEN_IMAGE_SAVE: u32 = 0x04;
const FECS_METHOD_WFI_GOLDEN_SAVE: u32 = 0x09;
const FECS_METHOD_DISCOVER_IMAGE_SIZE: u32 = 0x10;
const FECS_METHOD_DISCOVER_ZCULL: u32 = 0x16;
const FECS_METHOD_DISCOVER_PM: u32 = 0x25;
const FECS_METHOD_DISCOVER_ZCULL_IMAGE_SIZE: u32 = 0x16;
const FECS_METHOD_DISCOVER_PM_IMAGE_SIZE: u32 = 0x25;
""")
        self.patch = mock.patch.dict(os.environ, {"VBIOSLAB_NVGPU_HW": self.tmp.name})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        nvgpu_hw._index.cache_clear()

    def test_macro_kinds_and_lookups(self):
        rows = nvgpu_hw.records()
        self.assertEqual(len(rows), 10)
        self.assertEqual(nvgpu_hw.lookup(address="0x400000")["matches"][0]["name"], "gr_status_r")
        self.assertEqual(nvgpu_hw.lookup(value="0x9", unit="gr")["matches"][0]["name"], "gr_fecs_method_push_adr_wfi_golden_save_v")
        self.assertEqual({r["macro"] for r in rows if r["name"].startswith("gr_status")}, {"r", "f", "m", "s"})
        self.assertEqual(nvgpu_hw.lookup(name="gr_status_array_r")["matches"][0]["line"], 10)

    def test_fecs_checker_catches_only_misnamed_golden_save(self):
        result = nvgpu_hw.check([str(self.src)])
        self.assertEqual([(r["source"]["name"], r["nvgpu"]["name"]) for r in result["findings"]],
                         [("FECS_METHOD_GOLDEN_IMAGE_SAVE", "gr_fecs_method_push_adr_halt_pipeline_v")])
        self.assertEqual(result["unknown_count"], 0)

    def test_tool_is_registered(self):
        self.assertIn("nvgpu_hw", mcp_server.TOOLS)
        self.assertIn("nv_names_check", mcp_server.TOOLS)

    def test_missing_header_source_names_setting(self):
        with mock.patch.object(nvgpu_hw, "configured_root", return_value=None):
            result = nvgpu_hw.check([str(self.src)])
        self.assertIn("VBIOSLAB_NVGPU_HW", result["error"])

if __name__ == "__main__":
    unittest.main()
