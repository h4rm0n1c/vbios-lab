"""Regression coverage for recovery defects C4, C13 and C14."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import program_census as census
import popstudies as ps


class CensusRepairs(unittest.TestCase):
    def test_real_envydis_io_read_forms_are_extracted(self):
        # These operand layouts occur in envydis Falcon listings in the checked-in
        # Nouveau Falcon sources (for example gr/fuc/hub.fuc and engine/ce/fuc/com.fuc).
        rows = {
            0: {"pc": 0, "size": 4, "asm": "iord $r10 I[$r8 + 0x200]"},
            4: {"pc": 4, "size": 4, "asm": "iords $r4 I[0x12c]"},
        }
        hist, _, io, _, _ = census._site_data(rows, {0, 4}, {0: {"$r8": 0x400}, 4: {}}, [], bytes(8), 0)
        self.assertEqual(hist["iord"], 1)
        self.assertEqual(hist["iords"], 1)
        self.assertEqual([x["operation"] for x in io], ["iord", "iords"])
        self.assertEqual([x["register"] for x in io], [0x600, 0x12c])
        self.assertEqual(io[0]["destination_register"], "$r10")

    def test_read_with_unresolved_register_operand_is_retained(self):
        rows = {0: {"pc": 0, "size": 4, "asm": "iord $r1 I[$r7 + 0x200]"}}
        _, _, io, _, _ = census._site_data(rows, {0}, {0: {}}, [], bytes(4), 0)
        self.assertEqual(len(io), 1)
        self.assertIsNone(io[0]["register"])
        self.assertEqual(io[0]["resolution"], "unresolved")

    def test_corpus_images_preserve_each_identity_and_readable_name(self):
        p = {"contexts": [
            {"source": "vbios", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
             "provenance": {"image": "body.bin", "image_identity_internal": "a" * 64}},
            {"source": "vbios", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
             "provenance": {"image": "body.bin", "image_identity_internal": "b" * 64}},
            {"source": "vbios", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
             "provenance": {"image": "alias.bin", "image_identity_internal": "a" * 64}},
        ], "engines": [], "apps": set(), "app_ids": set(), "targets": set(), "target_ids": set(),
           "isas": set(), "isa": "fuc6", "generations": set(), "chips": set(), "code_size": 4,
           "segmentation_confidence": "high", "reachable": {}, "histogram": {}, "unnamed": [], "io": [],
           "high": [], "unresolved_data": [], "read_derived": []}
        out = census._public_program("abcd", p, None)
        self.assertEqual(out["corpus_image_count"], 2)
        self.assertEqual(out["corpus_images"], ["alias.bin", "body.bin"])
        self.assertEqual([x["sha256"] for x in out["corpus_image_identities"]], ["a" * 64, "b" * 64])

    def test_both_undecoded_sides_are_not_comparable(self):
        self.assertTrue(ps.noncomparable({"status": "refused"}, {"status": "unsupported"}))
        self.assertFalse(ps.noncomparable({"status": "decoded"}, {"status": "unsupported"}))
        self.assertFalse(ps.noncomparable({"status": "absent"}, {"status": "absent"}))

    def test_configured_real_census_io_tallies_match_opcode_histograms(self):
        try:
            census.firmware._stock_records("GP104")
        except (RuntimeError, OSError, ValueError) as exc:
            self.skipTest(f"configured GP104 stock source unavailable: {type(exc).__name__}")
        result = census.build_census(sources=("stock",), chips=("GP104",), use_cache=False)
        self.assertGreater(result["program_count"], 0)
        for p in result["programs"]:
            operations = {}
            for access in p["io_accesses"]:
                operations[access["operation"]] = operations.get(access["operation"], 0) + 1
            for operation, count in operations.items():
                histogram_count = sum(n for form, n in p["opcode_histogram"].items()
                                      if form == operation or form.startswith(operation + " "))
                self.assertEqual(count, histogram_count,
                                 (p["program_id"], operation, count, histogram_count))


if __name__ == "__main__":
    unittest.main()
