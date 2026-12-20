"""tools/qualify: the qualification harness's own checks, fed with real data shapes captured from 0.9.0 replies,
the configured QEMU log, llvm-objdump of the stock object and nvdriver source (copied here verbatim)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools" / "qualify"))
import mcpclient  # noqa: E402
import oracles  # noqa: E402
import qualify  # noqa: E402
import sandbox  # noqa: E402

# vbios_initregs format=tsv on 0.9.0 (image fd7bf204b922789a, limit=3): header and rows with no row separator.
TSV_090_INITREGS = ("kind\tindex\toffset\tfile_offset\topcode\tname\trole\tregister\tmask\tdata\tconditional\t"
                    "in_script_conditions\tevidence_layer\tcall_path_conditionscalled\t0\t0x936e\t0x996e\t0x7a\tZM_REG\t"
                    "write\t0x200\t\t0x2020\tFalse\t[]\tstatic firmware evidence\t[]called\t0\t0x9374\t0x9974\t0x7a\t"
                    "ZM_REG\twrite\t0x9a10\t\t0x0\tFalse\t[]\tstatic firmware evidence\t[]")
# nv_register format=tsv on 0.9.0 (GV100, two addresses, sources=[name]): newline separated.
TSV_090_NVREG = ("address\tname\tblock\tblock_on_other_chips\tname_on_other_chips\ttrace\treads\twrites\tfirst_line\t"
                 "first_value\tfirst_mark\tlast_line\tlast_value\tlast_mark\twritten_values_in_order\tsegments\t"
                 "stock_symbols\n0x1000\tPBUS+0\tPBUS\tNone" + "\t" * 13 + "\n0x1004\tPBUS+0x4\tPBUS\tNone" + "\t" * 13 + "\n")
# Lines of the configured GM107 trace (trace.20Y2jOXn/qemu.log.gz).
QEMU_LINES = ["vfio_region_write  (0000:0a:00.0:region0+0xe4fc, 0xc80, 4)",
              "vfio_region_write  (0000:0a:00.0:region0+0xe54c, 0xc80, 4)",
              "vfio_region_read  (0000:0a:00.0:region0+0x4, 4) = 0x0",
              "vfio_region_read  (0000:0a:00.0:region0+0x0, 4) = 0x117000a2",
              "vfio_region_read  (0000:0a:00.0:region0+0xe4fc, 4) = 0xc80"]
# llvm-objdump-19 -d -r --no-show-raw-insn --disassemble-symbols=_nv052215rm nv-kernel.o_binary (580.178.04), tail.
OBJDUMP_NV052215 = """
0000000000a1a590 <_nv052215rm>:
  a1a5a3:      \tmovl\t$0x10a004, %ecx         # imm = 0x10A004
  a1a5a8:      \txorl\t%esi, %esi
  a1a5aa:      \tjmp\t0xa1a5af <_nv052215rm+0x1f>
\t\t0000000000a1a5ab:  R_X86_64_PC32\t_nv053912rm-0x4
  a1a5af:      \tnop
"""
# nvdriver src/nvidia/src/gpu/pmu_volt.rs at 0ec167a0a (parse_vbios_volt_devices, abridged around the literal).
PMU_VOLT = """
pub fn parse_vbios_volt_devices(table: &[u8], out: &mut [VbiosVoltDevice]) -> usize {
    let esz = usize::from(table[2]);
    for idx in 0..count {
        let step_uv = if esz >= 26 {
            u32::from(le::u16(e, 24))
        } else {
            5_000
        };
        out[n] = VbiosVoltDevice {
            index: idx as u8,
            dev_type,
            pwm_period_raw: 0x00a0,
            volt_step_uv: if step_uv == 0 { 5_000 } else { step_uv },
            min_uv: MIN_SAFE_VOLT_UV,
            max_uv: MAX_SAFE_VOLT_UV,
        };
        n += 1;
    }
    n
}
"""


def reply(result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": 1}
    msg.update({"error": error} if error else {"result": result})
    return mcpclient.Reply(msg, 100, 0.1)


def text_reply(obj, is_error=False):
    return reply({"content": [{"type": "text", "text": obj if isinstance(obj, str) else json.dumps(obj)}],
                  "isError": is_error})


class TsvTests(unittest.TestCase):
    def test_090_initregs_tsv_does_not_round_trip(self):
        rows, err = qualify.parse_tsv(TSV_090_INITREGS)
        # One merged line: the header swallows the rows, so three records cannot come back.
        self.assertTrue(err or len(rows) - 1 != 2)

    def test_newline_separated_tsv_round_trips(self):
        rows, err = qualify.parse_tsv(TSV_090_NVREG)
        self.assertIsNone(err)
        self.assertEqual(len(rows) - 1, 2)

    def test_ragged_rows_are_refused(self):
        rows, err = qualify.parse_tsv("a\tb\n1\t2\n3\n")
        self.assertIsNone(rows)
        self.assertIn("ragged", err)


class NameRejectionTests(unittest.TestCase):
    def test_090_empty_trace_list_is_not_a_rejection(self):
        r = text_reply({"chip": "GM107", "address": "0xe4fc", "traces": []})
        self.assertFalse(qualify.names_rejected(r, "no_such_trace"))

    def test_unnamed_error_counts_only_when_valid_input_succeeds(self):
        r = text_reply("ValueError: class must be an id (e.g. 0x824313) or known name", is_error=True)
        self.assertTrue(qualify.names_rejected(r, "NoSuchClass", lambda: text_reply({"class": "ClockManager"})))
        # The corpus-contract refusal of a mismatched index is not name validation.
        refused = text_reply("ValueError: corpus index ... was written by 'vbios-lab 0.9.0', this server is "
                             "'vbios-lab 0.9.1'", is_error=True)
        self.assertFalse(qualify.names_rejected(refused, "Maxwell", lambda: refused))

    def test_error_naming_the_value_is_a_rejection(self):
        r = text_reply("unknown trace 'no_such_trace'; configured: trace.20Y2jOXn", is_error=True)
        self.assertTrue(qualify.names_rejected(r, "no_such_trace"))

    def test_per_source_not_available_is_a_rejection(self):
        r = text_reply({"traces": {"evidence_status": "not_available", "reason": "unknown trace no_such_trace"}})
        self.assertTrue(qualify.names_rejected(r, "no_such_trace"))

    def test_error_about_something_else_is_not(self):
        r = text_reply({"nvdriver": {"error": "git grep failed"}, "traces": []})
        self.assertFalse(qualify.names_rejected(r, "no_such_trace"))


class OracleParserTests(unittest.TestCase):
    def test_qemu_tally_counts_real_write_lines(self):
        reads, writes = oracles.tally_qemu(QEMU_LINES)
        self.assertEqual(writes[0xe4fc], 1)
        self.assertEqual(sum(writes.values()), 2)
        self.assertEqual(sum(reads.values()), 3)

    def test_objdump_tail_call_with_ecx_immediate(self):
        sites = oracles.helper_sites(OBJDUMP_NV052215, ("_nv053912rm",))
        self.assertEqual(sites, [("jmp", "_nv053912rm", 0x10a004)])

    def test_nvdriver_volt_literal_fields(self):
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False) as f:
            f.write(PMU_VOLT)
        try:
            fields = oracles.volt_struct_fields(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(sorted(fields), ["dev_type", "index", "max_uv", "min_uv", "pwm_period_raw", "volt_step_uv"])
        self.assertEqual(fields["pwm_period_raw"], "0x00a0")

    def test_census_tally_090_program_shape(self):
        # 0.9.0 census program: histogram counts one reachable iord, io_accesses is empty.
        census = {"programs": [{"opcode_histogram": {"iord": 1, "mov": 21, "iowr": 2},
                                "io_accesses": [{"operation": "iowr"}, {"operation": "iowr"}]}]}
        hist, ops = oracles.census_tally(census)
        self.assertEqual(hist["iord"], 1)
        self.assertEqual(ops["iord"], 0)
        self.assertEqual(hist["iowr"], ops["iowr"])

    def test_rom_bit_tokens(self):
        bit = b"\xff\xb8BIT\x00" + bytes([0x00, 0x01, 12, 6, 2, 0]) + b"B\x02\x00\x00\x00\x00" + b"P\x02\x00\x00\x00\x00"
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"\x55\xaa" + b"\x00" * 30 + bit)
        try:
            self.assertEqual(oracles.rom_bit_tokens(f.name), ["B", "P"])
        finally:
            os.unlink(f.name)
        with tempfile.NamedTemporaryFile(delete=False) as f:  # like afa9b787f215b264: a ROM with no BIT table
            f.write(b"\x55\xaa" + b"\x00" * 26 + b"PCIR" + b"\x00" * 64)
        try:
            self.assertEqual(oracles.rom_bit_tokens(f.name), [])
        finally:
            os.unlink(f.name)


class FakePager:
    """Serves rows the way the census views page them (page object with total and next_offset)."""
    def __init__(self, rows, skew=0):
        self.rows, self.skew = rows, skew

    def call(self, tool, args, timeout):
        off, lim = args["offset"], args["limit"]
        start = max(0, off - self.skew) if off else 0  # skew>0 repeats rows at page boundaries
        items = self.rows[start:start + lim]
        nxt = off + lim if off + lim < len(self.rows) else None
        return text_reply({"programs": items, "page": {"offset": off, "limit": lim, "total": len(self.rows),
                                                       "next_offset": nxt}})


class PagingTests(unittest.TestCase):
    ROWS = [{"program_id": f"{i:04x}"} for i in range(53)]

    def test_pages_reconstruct_the_set(self):
        rows, pages, err = qualify.page_rows(FakePager(self.ROWS), "fw_program_census", {}, 20, "programs", 5)
        self.assertIsNone(err)
        self.assertEqual((rows, pages, qualify.page_rows.total), (self.ROWS, 3, 53))

    def test_boundary_repeats_are_visible(self):
        rows, _, _ = qualify.page_rows(FakePager(self.ROWS, skew=1), "fw_program_census", {}, 20, "programs", 5)
        keys = [qualify.canon(r) for r in rows]
        self.assertNotEqual(len(keys), len(set(keys)))


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        self.git = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], check=True, env=env,
                                             capture_output=True, text=True).stdout.strip()
        self.git("init", "-q")
        (self.repo / "a.py").write_text("x = 1\n")
        self.git("add", "a.py")
        self.git("commit", "-q", "-m", "one")
        self.head = self.git("rev-parse", "HEAD")

    def test_clean_worktree(self):
        p = qualify.tree_provenance(self.repo)
        self.assertEqual((p["commit"], p["dirty"]), (self.head, False))

    def test_dirty_worktree_is_flagged(self):
        (self.repo / "a.py").write_text("x = 2\n")
        p = qualify.tree_provenance(self.repo)
        self.assertTrue(p["dirty"])
        self.assertEqual(p["changed"], ["a.py"])

    def test_snapshot_verified_against_claimed_commit(self):
        snap = self.tmp / "snap"
        snap.mkdir()
        shutil.copy(self.repo / "a.py", snap / "a.py")
        p = qualify.tree_provenance(snap, self.head, self.repo)
        self.assertEqual((p["commit"], p["dirty"]), (self.head, False))
        (snap / "a.py").write_text("x = 3\n")
        p = qualify.tree_provenance(snap, self.head, self.repo)
        self.assertIsNone(p["commit"])
        self.assertTrue(p["dirty"])
        self.assertEqual(p["differ"], ["a.py"])

    def test_snapshot_inside_another_repository_hashes_its_own_files(self):
        # The snapshot sits in a repository whose a.py differs; its own edit must still be found.
        (self.repo / "a.py").write_text("x = 9\n")
        self.git("commit", "-q", "-am", "two")
        snap = self.repo / "nested"
        snap.mkdir()
        (snap / "a.py").write_text("x = 1\n")
        p = qualify.tree_provenance(snap, self.head, self.repo)
        self.assertEqual((p["commit"], p["dirty"]), (self.head, False))
        (snap / "a.py").write_text("x = 4\n")
        self.assertTrue(qualify.tree_provenance(snap, self.head, self.repo)["dirty"])

    def test_unverifiable_directory_has_no_commit(self):
        snap = self.tmp / "plain"
        snap.mkdir()
        p = qualify.tree_provenance(snap)
        self.assertIsNone(p["commit"])


class AuditHookTests(unittest.TestCase):
    def test_hook_records_only_watched_paths(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        watched, other = tmp / "home/.cache/vbios-lab", tmp / "elsewhere"
        watched.mkdir(parents=True)
        other.mkdir()
        (watched / "corpus-inventory.json").write_text("{}")
        (other / "x").write_text("")
        log = tmp / "audit.jsonl"
        env = sandbox.env_for(HERE.parent, tmp / "sandbox-home", audit_log=log,
                              watch=sandbox.watched_roots(tmp / "home"))
        code = f"open({str(watched / 'corpus-inventory.json')!r}).read(); open({str(other / 'x')!r}).read()"
        subprocess.run([sys.executable, "-c", code], env=env, check=True)
        recs = sandbox.read_audit(log)
        self.assertEqual([r["paths"] for r in recs if r["event"] == "open"],
                         [[str(watched / "corpus-inventory.json")]])

    def test_sandbox_env_drops_inherited_vbioslab_settings(self):
        os.environ["VBIOSLAB_INDEX"] = "/home/someone/.cache/vbios-lab/corpus-inventory.json"
        try:
            env = sandbox.env_for(HERE.parent, "/tmp/qualify-home")
        finally:
            del os.environ["VBIOSLAB_INDEX"]
        self.assertNotIn("VBIOSLAB_INDEX", env)
        self.assertEqual(env["HOME"], str(Path("/tmp/qualify-home").resolve()))
        self.assertTrue(env["XDG_CACHE_HOME"].startswith(env["HOME"]))


class SpecTests(unittest.TestCase):
    def test_transport_spec_is_consistent(self):
        spec = json.loads((HERE.parent / "tools/qualify/transport.json").read_text())
        for name, entry in spec["tools"].items():
            self.assertTrue("skip" in entry or {"default", "realistic"} <= set(entry), name)
        for probe in spec["unknown_names"]:
            self.assertIn(probe["name"], json.dumps(probe["args"]) + probe["tool"])


if __name__ == "__main__":
    unittest.main()
