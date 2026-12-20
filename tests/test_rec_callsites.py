"""Regressions for real stock relocation, source selection, and paged replies."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import mcp_server  # noqa: E402
import registers  # noqa: E402
import stockhal  # noqa: E402
import tools_callsites  # noqa: E402


class ScannerEvidenceTests(unittest.TestCase):
    def test_tail_jump_helper_is_a_register_reference(self):
        # mov ecx, 0x10a004; jmp rel32. Relocation is at the x86 rel32
        # operand, matching the stock ELF relocation shape.
        code = bytes.fromhex("b9 04 a0 10 00 e9 00 00 00 00")
        refs = []
        tools_callsites._scan_bytes(code, [{"name": "_nv052215rm", "st_value": 0,
            "st_size": len(code), "section": ".text"}], 0x100000,
            helper_calls={5: "_nv053912rm"}, register_refs=refs)
        self.assertEqual([(r["address"], r["kind"], r["argument_register"])
                          for r in refs], [(0x10a004, "tail", "ECX")])

    def test_unestablished_helper_is_not_asserted_as_a_writer(self):
        # The register shape at 0x1 must not inherit ECX as an address without
        # helper specific evidence.
        index = {"register_refs": [{"caller": "_nv031478rm", "helper": "_nv031478rm",
            "access": "write", "address": 1, "argument_register": None,
            "argument_evidence": "unestablished", "status": "unestablished"}]}
        with patch.object(tools_callsites, "_index", return_value=index):
            answer = tools_callsites.t_stock_register_refs("0x1")
        self.assertEqual(answer["writers"], [])
        self.assertEqual(answer["evidence_status"], "not_found")

    def test_index_is_memoized_by_stock_stat_and_schema(self):
        with tempfile.TemporaryDirectory() as td:
            obj = os.path.join(td, "stock.o")
            cache = os.path.join(td, "cache.json")
            with open(obj, "wb") as f:
                f.write(b"test stock input")
            tools_callsites._PROCESS_INDEX.clear()
            tools_callsites._PROCESS_SIGNATURES.clear()
            with patch.object(tools_callsites.stockhal, "configured", return_value={"stock_object": obj}), \
                 patch.object(tools_callsites, "_cache_path", return_value=__import__("pathlib").Path(cache)), \
                 patch.object(tools_callsites, "_build_index", return_value={"schema": tools_callsites._INDEX_SCHEMA,
                     "object_sha256": __import__("hashlib").sha256(b"test stock input").hexdigest(), "register_refs": []}) as build:
                first = tools_callsites._index(build=True)
                second = tools_callsites._index(build=True)
            self.assertIs(first, second)
            build.assert_called_once()
            tools_callsites._PROCESS_INDEX.clear()
            tools_callsites._PROCESS_SIGNATURES.clear()

    def test_real_stock_tail_call_relocations(self):
        obj = stockhal.configured().get("stock_object")
        if not obj or not os.path.isfile(obj):
            self.skipTest("configured stock object unavailable")
        if tools_callsites._index_readiness()["status"] != "prepared":
            self.skipTest("stock callsite index not prepared (python3 -m vbioslab callsites-prepare)")
        for address, expected in (("0x10a004", "_nv052215rm"), ("0x2240c", "_nv031273rm")):
            with self.subTest(address=address):
                result = tools_callsites.t_stock_register_refs(address)
                self.assertIn(expected, result["writers"])


class PagingAndSelectionTests(unittest.TestCase):
    def test_field_writers_pages_reconstruct_full_result(self):
        writers = [{"instruction": i, "displacement": 8, "width": 4, "caller": "_f",
                    "mnemonic": "mov", "base": "RAX", "index": None, "scale": 1,
                    "immediate": i} for i in range(7)]
        with patch.object(tools_callsites, "_index", return_value={"field_writers": writers}):
            pages = [tools_callsites.t_stock_field_writers("0x8", page={"limit": 3, "offset": i})
                     for i in (0, 3, 6)]
        self.assertEqual([w["immediate"] for p in pages for w in p["writers"]], list(range(7)))
        self.assertEqual([p["page"]["total"] for p in pages], [7, 7, 7])

    def test_nv_register_skips_stock_static_unless_requested(self):
        with patch.object(registers, "register", return_value={"address": "0x1"}), \
             patch.object(registers, "traces_meta", return_value=[]), \
             patch.object(stockhal, "configured", return_value={"stock_object": "/unused"}), \
             patch.object(tools_callsites, "t_stock_register_refs") as stock:
            mcp_server.t_register(address="0x1", chip="GV100", sources=["name"])
            stock.assert_not_called()

    def test_nv_register_single_and_multi_default_sources_match(self):
        seen = []
        with patch.object(registers, "register", side_effect=lambda *args, **kwargs: seen.append(args[3]) or {}), \
             patch.object(registers, "registers", side_effect=lambda *args, **kwargs: seen.append(args[2]) or {"registers": []}):
            mcp_server.t_register(address="0x1", chip="GV100")
            mcp_server.t_register(addresses=["0x1", "0x4"], chip="GV100")
        self.assertEqual(seen, [("name", "nvdriver", "traces"), ("name", "nvdriver", "traces")])

    def test_requested_unavailable_sources_are_labelled(self):
        with patch.object(registers, "name", return_value={"error": "envytools not configured"}), \
             patch.object(registers, "nvidia_names", return_value=[]), \
             patch.object(registers, "SWREF", None), \
             patch.object(registers, "_nvdriver_index", side_effect=RuntimeError("git exit 128")), \
             patch("semantic.references", return_value={"count": 0, "references": []}):
            row = registers.register("GV100", 1, sources=("name", "nvdriver"))
        self.assertEqual(row["name_evidence_status"], "not_available")
        self.assertEqual(row["nvdriver"]["evidence_status"], "not_available")

    def test_nvdriver_reports_resolved_commit_and_checked_grep_failure(self):
        sha = "a" * 40
        resolved = type("Result", (), {"stdout": sha + "\n", "stderr": "", "returncode": 0})()
        grep_failed = type("Result", (), {"stdout": "", "stderr": "fatal: bad object", "returncode": 128})()
        with patch.object(registers, "NVDRIVER", "/nvdriver"), \
             patch.object(registers.subprocess, "run", side_effect=[resolved, grep_failed]):
            with self.assertRaisesRegex(RuntimeError, "git exit 128"):
                registers._nvdriver_index("origin/master")


if __name__ == "__main__":
    unittest.main()
