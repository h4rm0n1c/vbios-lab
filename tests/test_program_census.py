"""Synthetic and configured-source tests for reusable Falcon census."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402
import program_census as census  # noqa: E402


def configured_envydis():
    try:
        path = firmware._cfg_path("VBIOSLAB_ENVYTOOLS", "envytools") / "build/envydis/envydis"
        return path.is_file()
    except (RuntimeError, OSError):
        return False


class ProgramCensusSyntheticTests(unittest.TestCase):
    def test_gr_bootloader_recurring_headers(self):
        import struct
        legacy = bytearray(0x240)
        struct.pack_into("<6I", legacy, 0, 0x3b1d14f0, 1, 0, 0x20, 0x40, 0x200)
        self.assertEqual(census._parse_gr_bootloader(bytes(legacy))[0], bytes(0x200))
        compact = bytearray(0x120)
        struct.pack_into("<6I", compact, 0, 0x3b1d14f0, 1, 0, 0x20, 0x100, 0)
        self.assertEqual(census._parse_gr_bootloader(bytes(compact))[4], "heuristic")

    def test_join_constant_propagation_intersects_predecessors(self):
        rows = {
            0: {"pc": 0, "size": 1, "asm": "mov $r1 0x164"},
            1: {"pc": 1, "size": 1, "asm": "bra $p0 0x3"},
            2: {"pc": 2, "size": 1, "asm": "mov $r1 0x164"},
            3: {"pc": 3, "size": 1, "asm": "iowrs I[$r1] $r2"},
            4: {"pc": 4, "size": 1, "asm": "ret"},
        }
        pcs, stops, constants = census._reachable(rows, [0], 0, 5)
        # The branch arms converge; equal constants survive the join.
        self.assertEqual(pcs, {0, 1, 2, 3, 4})
        self.assertEqual(constants[3].get("$r1"), 0x164)

    def test_read_taint_tracks_register_formed_high_address(self):
        rows = {
            0: {"pc": 0, "size": 1, "asm": "iord $r1 I[0x12c]"},
            1: {"pc": 1, "size": 1, "asm": "or $r2 $r1 0x14000000"},
            2: {"pc": 2, "size": 1, "asm": "ld b32 $r3 D[$r2]"},
            3: {"pc": 3, "size": 1, "asm": "ret"},
        }
        found = census._read_derived_accesses(rows, {0, 1, 2, 3}, [0])
        self.assertEqual(len(found), 1)
        self.assertIn("I-read@0x0:0x12c", found[0]["read_origins"])
        self.assertEqual(found[0]["known_high_parts"], ["0x14000000"])

    def test_query_reports_which_program_and_where(self):
        fixture = {"programs": [{"program_id": "abc123", "family_id": "F0001",
            "opcode_histogram": {"unkfa/7": 1}, "unnamed_sites": [{"pc": "0x10", "form": "unkfa/7"}],
            "io_accesses": [{"pc": "0x20", "register": 0x164}],
            "high_address_accesses": [{"pc": "0x30", "high_part": "0x14000000"}]}]}
        result = census.query_census(fixture, opcode_form="unkfa/7")
        self.assertEqual(result["programs"][0]["program_id"], "abc123")
        self.assertEqual(result["sites"][0]["pc"], "0x10")
        self.assertEqual(census.query_census(fixture, io_register="0x164")["site_count"], 1)
        self.assertEqual(census.query_census(fixture, high_part="0x14000000")["site_count"], 1)

    @unittest.skipUnless(configured_envydis(), "configured envytools envydis binary is unavailable")
    def test_synthetic_code_reachable_decode_without_firmware(self):
        result = census.inspect_code(bytes(32), "fuc6", base=0, entries=(0,))
        self.assertGreater(result["reachable_instructions"], 0)
        self.assertGreater(result["coverage"], 0)
        self.assertIn("opcode_histogram", result)


class ProgramCensusConfiguredTests(unittest.TestCase):
    def test_configured_stock_extracts_or_skips_cleanly(self):
        try:
            rows = census.firmware._stock_records("GP104")
        except (RuntimeError, OSError, ValueError) as exc:
            self.skipTest(f"configured GP104 stock source unavailable: {type(exc).__name__}")
        contexts, stats = census._stock_contexts(("GP104",))
        self.assertGreater(len(rows), 0)
        self.assertEqual(stats["record_counts"]["GP104"], len(rows))
        self.assertTrue(contexts or stats["unsegmented"])


if __name__ == "__main__":
    unittest.main()


class CensusOverviewTests(unittest.TestCase):
    """The unfiltered MCP call must stay bounded; the full census is tens of megabytes."""

    @staticmethod
    def _census(n):
        sites = [{"form": "op", "pc": f"0x{i:x}", "listing": "x" * 200} for i in range(500)]
        programs = [{"program_id": f"{i:012x}", "family_id": "F0001", "engine": ["PMU"],
                     "identity": {"code_size": 4096}, "provenance": [{"ctx": "y" * 5000}] * 20,
                     "unnamed_sites": sites, "high_address_accesses": sites, "io_accesses": []}
                    for i in range(n)]
        return {"schema": 1, "program_count": n, "programs": programs,
                "families": [{"family_id": "F0001", "members": [p["program_id"] for p in programs]}],
                "source_stats": {"stock": {"unsegmented": [{"record": i} for i in range(300)]}}}

    def test_overview_pages_programs_and_drops_site_lists(self):
        import json
        import tools_program_census as tpc
        out = tpc.census_overview(self._census(250), limit=3)
        self.assertEqual(len(out["programs"]), 3)
        self.assertEqual(out["page"], {"offset": 0, "limit": 3, "returned": 3, "total": 250, "next_offset": 3})
        self.assertNotIn("unnamed_sites", out["programs"][0])
        self.assertNotIn("provenance", out["programs"][0])
        self.assertEqual(out["programs"][0]["counts"]["unnamed_sites"], 500)
        self.assertEqual(out["programs"][0]["code_size"], 4096)
        self.assertEqual(out["families"][0]["member_count"], 250)
        self.assertEqual(out["source_stats"]["stock"]["unsegmented"]["count"], 300)
        self.assertLess(len(json.dumps(out)), 20_000)
        last = tpc.census_overview(self._census(250), limit=100, offset=200)
        self.assertEqual(last["page"]["returned"], 50)
        self.assertIsNone(last["page"]["next_offset"])

    def test_unfiltered_tool_call_returns_overview_not_full_census(self):
        import tools_program_census as tpc
        original = tpc.program_census.build_census
        tpc.program_census.build_census = lambda **_: self._census(40)
        try:
            out = tpc.fw_program_census(limit=5)
        finally:
            tpc.program_census.build_census = original
        self.assertEqual(out["page"]["returned"], 5)
        self.assertNotIn("unnamed_sites", out["programs"][0])

    def test_unfiltered_default_page_is_small(self):
        import tools_program_census as tpc
        original = tpc.program_census.build_census
        tpc.program_census.build_census = lambda **_: self._census(80)
        try:
            out = tpc.fw_program_census()
        finally:
            tpc.program_census.build_census = original
        self.assertEqual(out["page"]["returned"], tpc.OVERVIEW_DEFAULT_LIMIT)
