"""nv_register and stock_register_refs repairs from the third 0.9.1 consumer review (client/review/REVIEW.md,
"Defects, ranked": D1, D2, D5, D8, D11).

D1  0x9ff0 on GM107 gave `name: "PTIMER+0xff0"` with `name_evidence_status: found` (review r/082): envytools lookup
    prints the enclosing block plus an offset when rnndb has no register there. That is not a register name.
D2  GP104 0x0 gave `requested_family_evidence_status: found` for NV_CTXSW_GFXP_POOL_CTRL_BLK_PREEMPT_OFFSET only, a
    context-switch image offset with `address_space: not_stated_by_header` (r/081).
D5  stock_register_refs 0x0 gave a bare not_found (r/071) where nv_register stock_static gave scope + not_searched
    (r/087) for the same index.
D8  nvdriver_semantic.ambiguous had no count and the same 128 rows on every nvdriver page (r/033-048). semantic.py does
    not cap it: 128 is the true total at nvdriver e4159100 without tests (156 with include_tools_tests).
D11 the `sources` input description named name, nvdriver, traces but not stock_static.

Hermetic tests use the real output shapes (lookup lines with the ANSI colours of the configured envytools build,
swref lines, the reviewer's reply rows); RealSourceTests repeat the reviewer's calls on the configured sources and
are skipped by name when those are missing."""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import registers  # noqa: E402

NVCHIPSETS = """<?xml version="1.0" encoding="UTF-8"?>
<database>
<enum name="chipset" bare="yes">
\t<value name="NV1"/>
\t<value value="0x117" name="GM107"/>
\t<value value="0x134" name="GP104"/>
\t<value value="0x140" name="GV100"/>
</enum>
</database>
"""
# stdout of the configured envytools build/rnn/lookup -a GM107 <address> (nvdriver-re/reference/envytools).
ESC = "\x1b"
LOOKUP = {
    0x9ff0: f"{ESC}[0;32mPTIMER{ESC}[0m+{ESC}[0;1;31m0xff0{ESC}[0m\n",          # block + offset: no register
    0x9000: f"{ESC}[0;32mPTIMER{ESC}[0m+{ESC}[0;1;31m0{ESC}[0m\n",              # block + 0: no register
    0x9400: f"{ESC}[0;32mPTIMER{ESC}[0m.{ESC}[0;32mTIME_LOW{ESC}[0m => {ESC}[0;33m0{ESC}[0m\n",
    0x9402: f"{ESC}[0;32mPTIMER{ESC}[0m.{ESC}[0;32mTIME_LOW{ESC}[0m+{ESC}[0;1;31m0x2{ESC}[0m => {ESC}[0;33m0{ESC}[0m\n",
}
# Lines from the configured swref headers (maxwell/gm107/dev_pmc.h, dev_nv_xve.h, pascal/gp100/dev_ctxsw_prog.h).
SWREF = {
    "maxwell/gm107/dev_pmc.h": "#define NV_PMC                                0x00000FFF:0x00000000 /* RW--D */\n"
                               "#define NV_PMC_BOOT_0                                    0x00000000 /* R--4R */\n",
    "maxwell/gm107/dev_nv_xve.h": "#define NV_PCFG                             0x00088FFF:0x00088000 /* RW--D */\n"
                                  "#define NV_XVE_ID                            0x00000000 /* R--4R */\n",
    "pascal/gp100/dev_ctxsw_prog.h": "#define NV_CTXSW_GFXP_POOL_CTRL_BLK_PREEMPT_OFFSET                   0x00000000 /* RW-4R */\n",
}
COMMIT = "e4159100d7148f62c53b6d48fc6e8174446b7f57"
# nvdriver_semantic.ambiguous rows of r/033 (GM107 0x0); 128 rows in the reply.
AMBIGUOUS = [{"path": "kernel-open/modeset_bridge/modeset_bridge.c", "line": 82, "via": "FREE", "values": [0, 10]},
             {"path": "kernel-open/nvidia-modeset/nvidia_rs_modeset.c", "line": 886, "via": "FREE", "values": [0, 10]}]


def _lookup(args, **_kw):
    text = LOOKUP.get(int(args[3], 16), "%s[0;1;31m0x%s%s[0m\n" % (ESC, args[3], ESC))
    return type("P", (), {"returncode": 0, "stdout": text, "stderr": ""})()


class Fixture(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        root = Path(d.name)
        envy = root / "envytools"
        (envy / "build" / "rnndb-generated").mkdir(parents=True)
        (envy / "build" / "rnndb-generated" / "nvchipsets.xml").write_text(NVCHIPSETS)
        (envy / "build" / "rnn").mkdir()
        (envy / "build" / "rnn" / "lookup").write_text("")
        sw = root / "swref"
        for rel, text in SWREF.items():
            (sw / rel).parent.mkdir(parents=True, exist_ok=True)
            (sw / rel).write_text(text)
        for name, value in (("ENVY", str(envy)), ("SWREF", str(sw)), ("TRACES", []), ("_swref", None),
                            ("_ranges", {})):
            p = patch.object(registers, name, value, create=True); p.start(); self.addCleanup(p.stop)


class BlockPlaceholderTests(Fixture):
    """D1."""

    def test_block_plus_offset_is_not_a_name(self):  # r/082
        with patch.object(registers.subprocess, "run", side_effect=_lookup):
            r = registers.register("GM107", 0x9ff0, sources=("name",))
        self.assertIsNone(r["name"])
        self.assertEqual(r["block"], "PTIMER")
        self.assertEqual(r["name_evidence_status"], "not_found")
        self.assertIn("no register at this address in block PTIMER", r["name_evidence_scope"])
        self.assertIsNone(r["name_on_other_chips"])  # GP104/GV100 print the same placeholder: no name there either
        with patch.object(registers.subprocess, "run", side_effect=_lookup):
            r = registers.register("GM107", 0x9000, sources=("name",))  # "PTIMER+0"
        self.assertEqual((r["name"], r["block"], r["name_evidence_status"]), (None, "PTIMER", "not_found"))

    def test_byte_inside_a_register_stays_a_name(self):
        # PTIMER.TIME_LOW+0x2 is a byte of a real register: lookup gives exactly PTIMER.TIME_LOW at 0x9400.
        with patch.object(registers.subprocess, "run", side_effect=_lookup):
            r = registers.register("GM107", 0x9402, sources=("name",))
            self.assertEqual((r["name"], r["block"], r["name_evidence_status"]), ("PTIMER.TIME_LOW+0x2", "PTIMER", "found"))
            r = registers.register("GM107", 0x9400, sources=("name",))
        self.assertEqual((r["name"], r["name_evidence_status"]), ("PTIMER.TIME_LOW", "found"))

    def test_tsv_row_has_block_and_no_name(self):
        with patch.object(registers.subprocess, "run", side_effect=_lookup):
            row = next(registers.rows(registers.registers("GM107", [0x9ff0], sources=("name",))))
        self.assertEqual((row["name"], row["block"], row["name_status"]), (None, "PTIMER", "not_found"))


class NvidiaRegisterNameStatusTests(Fixture):
    """D2."""

    def test_context_switch_offset_is_not_the_registers_name(self):  # r/081
        r = registers.register("GP104", 0, sources=("name",))
        nn = r["nvidia_names"]
        self.assertEqual([n["name"] for n in nn["requested_family"]], ["NV_CTXSW_GFXP_POOL_CTRL_BLK_PREEMPT_OFFSET"])
        self.assertEqual(nn["requested_family_register_evidence_status"], "not_found")
        self.assertEqual(r["nvidia_names_evidence_status"], "not_found")
        self.assertIn("BAR0 register names", r["nvidia_names_evidence_scope"])
        self.assertEqual(nn["requested_family_other_symbols_evidence_status"], "found")
        self.assertEqual(nn["requested_family_other_symbols_count"], 1)
        self.assertNotIn("requested_family_evidence_status", nn)  # the old mixed status is gone, not reinterpreted
        row = next(registers.rows(registers.registers("GP104", [0], sources=("name",))))
        self.assertEqual(row["nvidia_names_status"], "not_found")

    def test_bar0_name_is_found_and_pci_config_name_counted_apart(self):
        r = registers.register("GM107", 0, sources=("name",))
        nn = r["nvidia_names"]
        self.assertEqual(r["nvidia_names_evidence_status"], "found")
        self.assertEqual(nn["requested_family_register_evidence_status"], "found")
        self.assertEqual(nn["requested_family_other_symbols_count"], 1)  # NV_XVE_ID, PCI config


class StockRegisterRefsScopeTests(Fixture):
    """D5."""

    def test_standalone_reply_has_nv_register_scope_and_not_searched(self):  # r/071 vs r/087
        import mcp_server, stockhal, tools_callsites
        with patch.object(tools_callsites, "_index", return_value={"register_refs": []}), \
             patch.object(stockhal, "configured", return_value={"stock_object": "/stock/nv-kernel.o_binary"}):
            alone = tools_callsites.t_stock_register_refs("0x0")
            inside = mcp_server.t_register(address="0x0", chip="GM107", sources=["stock_static"])["stock_static"]
        # Schema 9 sees "xor ecx,ecx", so reads of PMC_BOOT_0 are listed; the scope and its hedge stay with the answer.
        self.assertIn("_nv037741rm", alone["readers"])
        self.assertIn("does not mean the stock driver never", alone["not_searched"])
        self.assertIn("_nv053907rm (read, ECX argument)", alone["scope"])
        self.assertEqual((alone["scope"], alone["not_searched"]), (inside["scope"], inside["not_searched"]))


class SemanticAmbiguousTests(unittest.TestCase):
    """D8."""

    SEM = {"commit": COMMIT, "address": "0x0", "references": [], "by_kind": {},
           "ambiguous": [dict(AMBIGUOUS[i % 2], line=i + 1) for i in range(128)]}

    def test_ambiguous_has_a_count_and_is_paged(self):
        first = registers._semantic_candidates(self.SEM, False, 0, 100)
        self.assertEqual(first["ambiguous_count"], 128)
        self.assertIn("not capped", first["ambiguous_count_counts"])
        self.assertEqual((len(first["ambiguous"]), first["ambiguous_returned"], first["next_offset"]), (100, 100, 100))
        second = registers._semantic_candidates(self.SEM, False, 100, 100)
        self.assertEqual(second["ambiguous"], self.SEM["ambiguous"][100:])
        self.assertIsNone(second["next_offset"])
        later = registers._semantic_candidates(self.SEM, False, 1000, 1000)  # r/035: same 128 rows on page 2
        self.assertEqual((later["ambiguous"], later["ambiguous_count"]), ([], 128))


class SourcesDescriptionTests(unittest.TestCase):
    """D11."""

    def test_sources_description_names_every_enum_value(self):
        import mcp_server
        tool = next(t for t in mcp_server.tools_list() if t["name"] == "nv_register")
        src = tool["inputSchema"]["properties"]["sources"]
        for value in src["items"]["enum"]:
            self.assertIn(value, src["description"])


def _have_lookup():
    exe = os.path.join(registers.ENVY or "", "build", "rnn", "lookup")
    chips = registers.rnndb_chips() if hasattr(registers, "rnndb_chips") else ["GM107"]  # older trees: no list
    return bool(registers.ENVY) and os.path.exists(exe) and "GM107" in (chips or [])


class RealSourceTests(unittest.TestCase):
    """The reviewer's calls on the configured sources."""

    @unittest.skipUnless(_have_lookup(), "configured envytools lookup with a GM107 variant missing")
    def test_gm107_9ff0_is_not_a_found_name(self):  # r/082
        r = registers.register("GM107", 0x9ff0, sources=("name",))
        self.assertEqual((r["name"], r["block"], r["name_evidence_status"]), (None, "PTIMER", "not_found"))
        self.assertEqual(registers.register("GM107", 0, sources=("name",))["name"], "PMC.ID")

    @unittest.skipUnless(registers.SWREF and os.path.isdir(os.path.join(registers.SWREF or "", "pascal")),
                         "configured swref with a pascal/ directory missing")
    def test_gp104_0_has_no_nvidia_register_name(self):  # r/081
        r = registers.register("GP104", 0, sources=("name",))
        nn = r["nvidia_names"]
        self.assertEqual(r["nvidia_names_evidence_status"], "not_found")
        self.assertTrue(all(n["address_space"] != "inside_device_range" for n in nn["requested_family"]))
        self.assertEqual(nn["requested_family_other_symbols_count"], len(nn["requested_family"]))

    def test_stock_register_refs_0_scope(self):  # r/071
        import stockhal, tools_callsites
        obj = stockhal.configured().get("stock_object")
        if not obj or not os.path.isfile(obj):
            self.skipTest("stock object not configured or missing")
        alone = tools_callsites.t_stock_register_refs("0x0")
        if alone.get("evidence_status") == "not_available":
            self.skipTest("stock callsite index not prepared: " + str(alone.get("reason", ""))[:120])
        # Schema 9 sees "xor ecx,ecx", so reads of PMC_BOOT_0 are listed; the scope and its hedge stay with the answer.
        self.assertIn("_nv037741rm", alone["readers"])
        self.assertIn("does not mean the stock driver never", alone["not_searched"])

    @unittest.skipUnless(registers.NVDRIVER and os.path.isdir(registers.NVDRIVER or ""), "nvdriver not configured")
    def test_gm107_0_ambiguous_count_and_pages(self):  # r/033-048
        import mcp_server
        first = mcp_server.t_register(address="0x0", chip="GM107", sources=["nvdriver"], nvdriver_limit=1000)
        sem = first["nvdriver_semantic"]
        if sem.get("evidence_status") == "not_available":
            self.skipTest("nvdriver semantic index not available: " + sem.get("reason", "")[:120])
        self.assertEqual(len(sem["ambiguous"]), sem["ambiguous_count"])
        later = mcp_server.t_register(address="0x0", chip="GM107", sources=["nvdriver"], nvdriver_limit=1000,
                                      nvdriver_offset=1000)["nvdriver_semantic"]
        self.assertEqual((later["ambiguous"], later["ambiguous_count"]), ([], sem["ambiguous_count"]))
        if sem["commit"] == COMMIT:  # the reviewer's revision: 128 is the whole list, not a cap
            self.assertEqual(sem["ambiguous_count"], 128)


if __name__ == "__main__":
    unittest.main()
