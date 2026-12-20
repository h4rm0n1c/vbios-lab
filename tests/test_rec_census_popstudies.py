"""Regression coverage for recovery defects C4, C13 and C14."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import program_census as census
import popstudies as ps
import tools_program_census as tpc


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
            {"source": "vbios", "code": b"same", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
             "provenance": {"image": "body.bin", "image_identity_internal": "a" * 64}},
            {"source": "vbios", "code": b"same", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
             "provenance": {"image": "body.bin", "image_identity_internal": "b" * 64}},
            {"source": "vbios", "code": b"same", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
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


class ConsumerContract(unittest.TestCase):
    @staticmethod
    def fixture():
        return {"schema": 14, "algorithm": "fixture", "program_count": 1, "decode_successes": 1,
            "decode_failures": [], "family_count": 1, "family_edges": 0,
            "families": [{"family_id": "F0001", "members": ["abc123"]}],
            "source_stats": {"stock": {"record_counts": {"GP104": 1}},
                             "firmware": {"root_available": True, "files": 2}},
            "programs": [{"program_id": "abc123", "family_id": "F0001", "engine": ["PMU"], "chips": ["GP104", "GV100"],
                "application": [], "target": [], "falcon_version": "fuc6", "generations": ["Pascal"],
                "device_ids": [], "corpus_image_count": 2, "corpus_images": ["body.bin"],
                "corpus_image_identities": [{"name": "body.bin", "sha256": "a" * 64, "chips": ["GP104"]},
                                            {"name": "body.bin", "sha256": "b" * 64, "chips": ["GV100"]}],
                "corpus_image_counts_by_chip": {"GP104": 1, "GV100": 1}, "io_register_unresolved_count": 1,
                "segmentation_confidence": "high", "identity": {"code_size": 100},
                "reachable_code": {"bytes": 1, "instructions": 1, "coverage": 0.013},
                "opcode_histogram": {"adc b32": 1, "iowr I[$r0]": 1},
                "opcode_sites": [{"pc": "0x10", "form": "adc b32", "listing": "adc b32 $r1 0x1"},
                                 {"pc": "0x20", "form": "iowr I[$r0]", "listing": "iowr I[$r0] $r1", "register": 0x40}],
                "io_accesses": [{"pc": "0x20", "operation": "iowr", "register": 0x40, "listing": "iowr I[$r0] $r1"},
                                {"pc": "0x24", "operation": "iowr", "register": None, "listing": "iowr I[$r7] $r1"}],
                "high_address_accesses": [], "unnamed_sites": [], "unresolved_data_accesses": [],
                "read_derived_data_accesses": [], "provenance": [], "segmentation_fields": []}]}

    def call_fixture(self, fixture, **args):
        old_cache, old_key = dict(tpc._CENSUS_CACHE), tpc._CENSUS_CACHE_KEY
        original = tpc.program_census.build_census
        tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None
        tpc.program_census.build_census = lambda **_: fixture
        try:
            args.setdefault("sources", ["stock"])
            args.setdefault("chips", ["GP104"])
            return tpc.fw_program_census(**args)
        finally:
            tpc.program_census.build_census = original
            tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE.update(old_cache); tpc._CENSUS_CACHE_KEY = old_key

    def test_scopes_values_units_and_effective_filters(self):
        fixture = self.fixture()
        with self.assertRaisesRegex(ValueError, "unsupported argument.*program_id"):
            self.call_fixture(fixture, view="sites", program_id="abc123")
        with self.assertRaisesRegex(ValueError, "unknown chip.*GP104"):
            self.call_fixture(fixture, view="programs", chip="GP1")
        with self.assertRaisesRegex(ValueError, "unknown engine.*PMU"):
            self.call_fixture(fixture, view="programs", engine="pmuX")
        with self.assertRaisesRegex(ValueError, "unknown family.*F0001"):
            self.call_fixture(fixture, view="programs", family="F9999")
        with self.assertRaisesRegex(ValueError, "unknown opcode_form.*adc b32"):
            self.call_fixture(fixture, view="programs", opcode_form="adc")
        with self.assertRaisesRegex(ValueError, "io_register must be an integer"):
            self.call_fixture(fixture, view="programs", io_register=1.5)
        with self.assertRaisesRegex(ValueError, "positive integer"):
            self.call_fixture(fixture, view="programs", limit=0)
        with self.assertRaisesRegex(ValueError, "unknown stock chip.*GP104"):
            self.call_fixture(fixture, view="programs", chips=["NOPE"])
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            self.call_fixture(fixture, view="sites", io_register=0x40, high_part=0x14000000)
        out = self.call_fixture(fixture, view="programs", chip="GP104")
        self.assertEqual(out["filters"], {"view": "programs", "chip": "GP104"})
        self.assertEqual(out["scope"]["chips_apply_to"], "stock source only")
        self.assertEqual(out["programs"][0]["corpus_image_count"], 1)
        self.assertEqual(out["programs"][0]["corpus_image_count_scope"], "chip:GP104")
        self.assertEqual(len(out["programs"][0]["corpus_image_identities"]), 1)

    def test_opcode_form_semantics_and_unresolved_write_coverage(self):
        fixture = self.fixture()
        programs = self.call_fixture(fixture, view="programs", opcode_form="adc b32")
        sites = self.call_fixture(fixture, view="sites", opcode_form="adc b32")
        self.assertEqual(programs["page"]["total"], 1)
        self.assertEqual(sites["page"]["total"], 1)
        self.assertEqual(sites["sites"][0]["form"], "adc b32")
        io = self.call_fixture(fixture, view="sites", io_register=0x40)
        self.assertEqual(io["unresolved_register_write_programs_in_scope"], 1)
        self.assertEqual(io["unresolved_register_write_sites_in_scope"], 1)
        self.assertTrue(any("median=1.3%" in x for x in io["limitations"]))
        self.assertTrue(any("iord/iords" in x for x in io["limitations"]))

    def test_firmware_root_is_required_when_scoped(self):
        with tempfile.TemporaryDirectory() as d:
            missing = os.path.join(d, "missing")
            with self.assertRaisesRegex(ValueError, "firmware_root is unavailable"):
                self.call_fixture(self.fixture(), view="programs", sources=["firmware"], firmware_root=missing)

    def test_overview_exposes_source_scope_and_root_availability(self):
        with tempfile.TemporaryDirectory() as root:
            out = self.call_fixture(self.fixture(), sources=["firmware"], firmware_root=root)
        self.assertTrue(out["root_available"])
        self.assertEqual(out["scope"]["sources"], ["firmware"])
        self.assertEqual(out["scope"]["chips_apply_to"], "stock source only")
        self.assertIn("opcode_forms", out["valid_values"])
        self.assertEqual(out["source_counts"]["firmware"]["root_available"], True)

    def test_provenance_has_reconcilable_image_identity(self):
        ctx = {"source": "vbios", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
               "provenance": {"image": "body.bin", "image_identity_internal": "c" * 64}}
        out = census._safe_context(ctx)
        self.assertEqual(out["image_identity"], "c" * 16)
        self.assertEqual(out["image_identity_kind"], "image_sha256")
        self.assertEqual(out["provenance"]["image"], "body.bin")
        stock = census._safe_context({"source": "stock", "chip": "GP104", "generation": "Pascal", "engine": "PMU",
                                      "code": b"stock", "provenance": {"record": "PMU LS image"}})
        self.assertEqual(stock["source_object"], "PMU LS image")
        self.assertEqual(stock["image_identity_kind"], "code_sha256")
        self.assertEqual(len(stock["image_identity"]), 16)

    def test_stat_fingerprint_invalidates_changed_added_and_removed_files(self):
        fixture_calls = []
        old_cache, old_key = dict(tpc._CENSUS_CACHE), tpc._CENSUS_CACHE_KEY
        original = tpc.program_census.build_census
        with tempfile.TemporaryDirectory() as root:
            def build(**kwargs):
                n = sum(1 for p in __import__("pathlib").Path(kwargs["firmware_root"]).rglob("*") if p.is_file())
                fixture_calls.append(n)
                return {"schema": 14, "algorithm": "fingerprint-test", "programs": [], "families": [],
                        "source_stats": {"firmware": {"root_available": True, "files": n}}}
            tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None
            tpc.program_census.build_census = build
            try:
                first = os.path.join(root, "a.bin")
                with open(first, "wb") as f: f.write(b"a")
                self.assertEqual(tpc.fw_program_census(sources=["firmware"], firmware_root=root)["source_counts"]["firmware"]["files"], 1)
                with open(first, "wb") as f: f.write(b"changed")
                with open(os.path.join(root, "b.bin"), "wb") as f: f.write(b"b")
                self.assertEqual(tpc.fw_program_census(sources=["firmware"], firmware_root=root)["source_counts"]["firmware"]["files"], 2)
                os.unlink(first)
                self.assertEqual(tpc.fw_program_census(sources=["firmware"], firmware_root=root)["source_counts"]["firmware"]["files"], 1)
                os.unlink(os.path.join(root, "b.bin"))
                self.assertEqual(tpc.fw_program_census(sources=["firmware"], firmware_root=root)["source_counts"]["firmware"]["files"], 0)
                self.assertEqual(fixture_calls, [1, 2, 1, 0])
            finally:
                tpc.program_census.build_census = original
                tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE.update(old_cache); tpc._CENSUS_CACHE_KEY = old_key

    def test_clip_is_exercised_through_mcp_binding(self):
        import mcp_server
        fixture = self.fixture()
        fixture["programs"][0]["io_accesses"][0]["listing"] = "iowr " + "x" * 50000
        old_cache, old_key = dict(tpc._CENSUS_CACHE), tpc._CENSUS_CACHE_KEY
        original = tpc.program_census.build_census
        tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None
        tpc.program_census.build_census = lambda **_: fixture
        try:
            result = mcp_server.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                "params": {"name": "fw_program_census", "arguments": {"view": "program", "program_id": "abc123", "section": "io_accesses", "sources": ["stock"], "chips": ["GP104"]}}})
            reply = json.loads(result["content"][0]["text"])
            self.assertTrue(any(item.get("_clipped") for item in reply["items"]))
            self.assertTrue(reply["budget_shortened"])
        finally:
            tpc.program_census.build_census = original
            tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE.update(old_cache); tpc._CENSUS_CACHE_KEY = old_key


if __name__ == "__main__":
    unittest.main()
