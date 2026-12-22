"""Executor smoke test on the stock PMU firmware, extracted at test time.

No firmware bytes are stored in the repository: the PMU LS layout and image
are read from the configured stock object through the existing nvdriver
extractor, and the test skips with a named reason when the stock object,
nvdriver source or envytools are not configured.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402
import ls_layout  # noqa: E402
from falcon_exec import Falcon  # noqa: E402

PMU_DESCRIPTORS = {"GV100": ("0x114f6e0", "0x114f6f8", "fuc6"),
                   "GP104": ("0x114f680", "0x114f698", "fuc5")}


class StockExecutorSmokeTests(unittest.TestCase):
    def _code(self, chip):
        layout_id, image_id, isa = PMU_DESCRIPTORS[chip]
        try:
            records = firmware._stock_records(chip)
        except RuntimeError as error:
            self.skipTest(f"stock object or nvdriver extraction tool not configured: {error}")
        layout = next(r["_data"] for r in records if r["descriptor"] == layout_id)
        image = next(r["_data"] for r in records if r["descriptor"] == image_id)
        desc = ls_layout.decode(layout, "v2")
        app = desc["fields"]["app_start_offset"]
        start = app + desc["fields"]["app_resident_code_offset"]
        return image[start:start + desc["fields"]["app_resident_code_size"]], isa

    def test_pmu_code_decodes_and_executes_deterministically(self):
        for chip in PMU_DESCRIPTORS:
            with self.subTest(chip=chip):
                code, isa = self._code(chip)
                try:
                    listing = firmware._envydis(isa, code, 0, len(code))
                except Exception as error:  # envytools not configured/built
                    self.skipTest(f"envytools envydis unavailable: {type(error).__name__}")
                rows = firmware._parse_falcon_listing(listing)
                self.assertTrue(rows)
                first = Falcon(rows, dmem_size=0x10000).run(start=0, budget=100)
                second = Falcon(rows, dmem_size=0x10000).run(start=0, budget=100)
                self.assertEqual(first["steps"], second["steps"])
                self.assertEqual(first["reason"], second["reason"])
                self.assertGreater(first["steps"], 0)


if __name__ == "__main__":
    unittest.main()
