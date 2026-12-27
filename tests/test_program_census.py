"""Synthetic and configured-source tests for reusable Falcon census."""
import os
import sys
import unittest
from unittest.mock import patch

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


class ConstantTransferTests(unittest.TestCase):
    def test_sethi_replaces_the_high_half(self):
        state = census._transfer_constant("mov $r12 -0x4ee", {})
        state = census._transfer_constant("sethi $r12 0x20000", state)
        self.assertEqual(state, {"$r12": 0x2fb12})
        self.assertEqual(census._transfer_constant("sethi $r12 0x0", state), {"$r12": 0xfb12})
        self.assertEqual(census._transfer_constant("sethi $r12 0x20000", {}), {})

    def test_three_operand_result_goes_to_the_destination(self):
        self.assertEqual(census._transfer_constant("add b32 $r1 $r2 0x5", {"$r1": 9, "$r2": 1}), {"$r1": 6, "$r2": 1})
        self.assertEqual(census._transfer_constant("add b32 $r1 $r2 0x5", {"$r1": 9}), {})

    def test_every_instruction_that_can_write_a_register_drops_its_value(self):
        known = {"$r1": 0x100, "$r9": 0x1178}
        for writer in ("mulu $r9 0x100", "muls $r9 0x100", "sar b32 $r9 0x1", "sbb b32 $r9 0x1", "sext $r9 0x7",
                       "extrs $r9 $r1 0x0:0x3", "hswap b32 $r9", "bset $r9 0x1f", "ins $r9 $r1 0x0:0x3", "pop $r9",
                       "mov $r9 $sp", "mov b8 $r9 $r1", "add b16 $r9 0x1", "clear b8 $r9", "mpop $r15"):
            with self.subTest(writer=writer):
                self.assertEqual(census._transfer_constant(writer, known), {"$r1": 0x100} if writer != "mpop $r15" else {})
        for writer in ("mpopret $r0", "iret", "trap 0x0", "call 0x0", "??? $r1 $r9 [unknown instruction]",
                       "unkfa/7 $r1 $r9 [unknown instruction]", "unkfe/5 $r1 $r9 [unknown instruction]"):
            with self.subTest(writer=writer):
                self.assertEqual(census._transfer_constant(writer, known), {})
        for other in ("st b32 D[$r9] $r1", "cmp b32 $r9 0x1", "push $r9", "iowr I[$r9] $r1", "mov $sp $r9",
                      "bset $flags $r9", "mpush $r15"):
            with self.subTest(other=other):
                self.assertEqual(census._transfer_constant(other, known), known)

    def test_an_overwritten_register_loses_its_read_taint(self):
        for writer in ("pop $r2", "mpop $r2", "call 0x0", "clear b32 $r2", "mov $r2 0x4", "mov b32 $r2 $r4",
                       "mov $r2 $sp", "not b32 $r2 $r4", "extrs $r2 $r4 0x0:0x3", "add b32 $r2 $r4 0x1"):
            with self.subTest(writer=writer):
                self.assertEqual(self.read_derived("mov b32 $r2 $r1", writer), 0)

    @staticmethod
    def read_derived(*asms):
        """Read-derived accesses through $r2 after `asms`; $r1 holds a value read from a port."""
        rows = {n: {"pc": n, "size": 1, "asm": asm}
                for n, asm in enumerate(("iord $r1 I[0x12c]", *asms, "ld b32 $r3 D[$r2]", "ret"))}
        return len(census._read_derived_accesses(rows, set(rows), [0]))

    def test_a_computation_in_place_keeps_read_taint(self):
        for op in ("mulu $r2 0x4", "muls $r2 0x4", "sar b32 $r2 0x1", "sbb b32 $r2 0x1", "shlc b32 $r2 0x1",
                   "shrc b32 $r2 0x1", "sext $r2 0x7", "hswap b32 $r2", "bset $r2 0x1", "bclr $r2 0x0",
                   "btgl $r2 0x1", "ins $r2 $r4 0x0:0x3", "extrs $r2 $r2 0x0:0x3", "div $r2 $r2 0x4",
                   "mod $r2 $r2 0x4", "add b32 $r2 0x4", "add b32 $r2 $r4", "not b32 $r2", "sethi $r2 0x20000",
                   "mov b8 $r2 $r4", "clear b16 $r2", "push $r2", "unkfa/7 $r2 $r4 [unknown instruction]"):
            with self.subTest(op=op):
                self.assertEqual(self.read_derived("mov b32 $r2 $r1", op), 1)

    def test_a_computation_passes_on_the_read_taint_of_its_sources(self):
        for op in ("mulu $r2 $r1 0x4", "muls $r2 $r1 0x4", "sar b32 $r2 $r1 0x1", "sbb b32 $r2 $r1 0x1",
                   "shlc b32 $r2 $r1 0x1", "shrc b32 $r2 $r1 0x1", "sext $r2 $r1 0x7", "hswap b32 $r2 $r1",
                   "bset $r2 $r1", "bclr $r2 $r1", "btgl $r2 $r1", "ins $r2 $r1 0x0:0x3", "extrs $r2 $r1 0x0:0x3",
                   "div $r2 $r1 0x4", "mod $r2 $r1 0x4"):
            with self.subTest(op=op):
                self.assertEqual(self.read_derived(op), 1)

    def test_site_addresses_wrap_at_32_bits(self):
        asms = ("iowr I[$r9+0x8] $r2", "st b32 D[$r9+0x8] $r2")
        rows = {n: {"pc": n, "size": 1, "asm": asm} for n, asm in enumerate(asms)}
        constants = {n: {"$r9": 0xfffffffc} for n in rows}
        _, _, io, high, unresolved = census._site_data(rows, set(rows), constants, [0x100], bytes(2), 0)
        self.assertEqual((io[0]["register"], high, unresolved), (4, [], []))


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
    def setUp(self):
        # Unit tests with a mocked census must not read the real configured inventory; the index-stamp contract has
        # its own tests (test_rec_census_index.py).
        import tools_program_census as tpc
        patcher = patch.object(tpc, "_check_vbios_index", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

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

    def test_overview_is_aggregate_only_with_allowlisted_fields(self):
        import json
        import tools_program_census as tpc
        out = tpc.census_overview(self._census(250))
        self.assertEqual(out["totals"]["programs"], 250)
        self.assertEqual(set(out), {"schema", "algorithm", "totals", "source_counts", "views", "detail_budget_bytes", "analysis_limitations", "full_detail", "count_definitions"})
        self.assertLess(len(json.dumps(out)), 4096)

    def test_unfiltered_tool_call_returns_overview_not_full_census(self):
        import tools_program_census as tpc
        original = tpc.program_census.build_census
        tpc.program_census.build_census = lambda **_: self._census(40)
        try:
            out = tpc.fw_program_census(view="programs", limit=5)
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
        self.assertIn("views", out)

    def test_mcp_reuses_one_census_across_pages(self):
        import tools_program_census as tpc
        old_cache, old_key = dict(tpc._CENSUS_CACHE), tpc._CENSUS_CACHE_KEY
        old_site_key, old_site_cache = tpc._SITE_CACHE_KEY, tpc._SITE_CACHE
        old_program_key, old_programs = tpc._PROGRAMS_CACHE_KEY, tpc._PROGRAMS_CACHE
        original = tpc.program_census.build_census
        original_match, original_sites = tpc._match_filters, tpc._site_items
        calls, match_calls, site_calls = [], [], []
        tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None
        tpc._SITE_CACHE_KEY = None; tpc._SITE_CACHE = None
        tpc._PROGRAMS_CACHE_KEY = None; tpc._PROGRAMS_CACHE = None
        tpc.program_census.build_census = lambda **_: (calls.append(1) or self._census(7))
        tpc._match_filters = lambda p, a: (match_calls.append(1) or original_match(p, a))
        tpc._site_items = lambda p, a: (site_calls.append(1) or original_sites(p, a))
        try:
            tpc.fw_program_census(view="programs", limit=1, offset=0)
            tpc.fw_program_census(view="programs", limit=1, offset=1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(match_calls), 7)
            tpc.fw_program_census(view="sites", limit=1, offset=0)
            tpc.fw_program_census(view="sites", limit=1, offset=1)
            self.assertEqual(len(site_calls), 1)
        finally:
            tpc.program_census.build_census = original
            tpc._match_filters, tpc._site_items = original_match, original_sites
            tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE.update(old_cache); tpc._CENSUS_CACHE_KEY = old_key
            tpc._SITE_CACHE_KEY = old_site_key; tpc._SITE_CACHE = old_site_cache
            tpc._PROGRAMS_CACHE_KEY = old_program_key; tpc._PROGRAMS_CACHE = old_programs

    def test_io_and_empty_filter_limitations_are_in_mcp_replies(self):
        import tools_program_census as tpc
        census = {"programs": [{"program_id": "abc123", "family_id": None, "engine": ["PMU"], "chips": ["GP104"],
            "identity": {"code_size": 4}, "io_accesses": [], "high_address_accesses": [], "opcode_histogram": {},
            "unnamed_sites": [], "provenance": [], "segmentation_fields": [], "unresolved_data_accesses": [],
            "read_derived_data_accesses": []}], "families": [], "source_stats": {}}
        old_cache, old_key = dict(tpc._CENSUS_CACHE), tpc._CENSUS_CACHE_KEY
        old_site_key, old_site_cache = tpc._SITE_CACHE_KEY, tpc._SITE_CACHE
        old_program_key, old_programs = tpc._PROGRAMS_CACHE_KEY, tpc._PROGRAMS_CACHE
        original = tpc.program_census.build_census
        tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE_KEY = None
        tpc._SITE_CACHE_KEY = None; tpc._SITE_CACHE = None
        tpc._PROGRAMS_CACHE_KEY = None; tpc._PROGRAMS_CACHE = None
        tpc.program_census.build_census = lambda **_: census
        try:
            summary = tpc.fw_program_census(view="program", program_id="abc123")
            self.assertIn("iord/iords", summary["section_count_limitations"]["io_accesses"])
            empty = tpc.fw_program_census(view="programs", io_register=0)
            self.assertTrue(any("iord/iords" in x for x in empty["limitations"]))
            self.assertTrue(any("median about 13%" in x for x in empty["limitations"]))
            empty_sites = tpc.fw_program_census(view="sites", io_register=0)
            self.assertTrue(any("iord/iords" in x for x in empty_sites["limitations"]))
        finally:
            tpc.program_census.build_census = original
            tpc._CENSUS_CACHE.clear(); tpc._CENSUS_CACHE.update(old_cache); tpc._CENSUS_CACHE_KEY = old_key
            tpc._SITE_CACHE_KEY = old_site_key; tpc._SITE_CACHE = old_site_cache
            tpc._PROGRAMS_CACHE_KEY = old_program_key; tpc._PROGRAMS_CACHE = old_programs

    def test_pagination_and_budget_clip(self):
        import json
        import tools_program_census as tpc
        page, meta = tpc._page(list(range(8)), 3, 3)
        self.assertEqual(page, [3, 4, 5]); self.assertEqual(meta["next_offset"], 6)
        out = tpc._bounded({"items": ["z" * 50000], "page": {"offset": 0, "limit": 4, "returned": 1, "total": 1, "next_offset": None}})
        self.assertTrue(out["budget_shortened"])
        self.assertTrue(out["items"][0]["_clipped"])
        self.assertEqual(len(out["items"][0]["original_sha256"]), 64)
        inner = json.dumps(out, indent=1)
        envelope = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": inner}]}})
        self.assertLessEqual(len(envelope.encode()), tpc.DETAIL_BUDGET)

    def test_view_validation_and_prefix_ambiguity(self):
        import tools_program_census as tpc
        fixture = {"programs": [{"program_id": "abc1"}, {"program_id": "abc2"}]}
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            tpc._program(fixture, "abc")
        self.assertFalse(tpc._match_filters({"family_id": None}, {"family": "F0001"}))
        self.assertIn("iord/iords", tpc._filter_limitations({"io_register": 0}, 0)[0])
        self.assertIn("median about 13%", tpc._filter_limitations({"opcode_form": "missing"}, 0)[0])
        original = tpc.program_census.build_census
        tpc.program_census.build_census = lambda **_: self._census(1)
        try:
            with self.assertRaisesRegex(ValueError, "valid views"):
                tpc.fw_program_census(view="wat")
            with self.assertRaisesRegex(ValueError, "valid sections"):
                tpc.fw_program_census(view="program", program_id="000000000000", section="wat")
        finally:
            tpc.program_census.build_census = original
