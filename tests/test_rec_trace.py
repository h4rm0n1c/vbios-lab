"""Recovery regressions using the configured GM107 QEMU log and real log syntax."""
import gzip, json, os, re, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vbioslab"))
import registers
import mcp_server
import initscript

_CONFIG_PATH = Path(os.environ.get("VBIOSLAB_CONFIG") or Path.home() / ".config/vbios-lab/config.json")
# Named skip, not an import error, when no configuration exists (unittest-no-config gate, isolated HOME).
CONFIG = json.loads(_CONFIG_PATH.read_text()) if _CONFIG_PATH.is_file() else {}
GM107 = next((t for t in CONFIG.get("traces", []) if t.get("chip") == "GM107" and t.get("format") == "qemu-vfio"), None)


class TraceRecoveryTests(unittest.TestCase):
    @unittest.skipUnless(GM107 and Path(GM107.get("path", "")).is_file(), "configured GM107 QEMU trace unavailable")
    def test_real_configured_gm107_write_count_matches_log(self):
        opener = gzip.open if GM107["path"].endswith(".gz") else open
        with opener(GM107["path"], "rt", errors="replace") as f:
            lines = f.readlines()
        writes = sum(bool(re.search(r"vfio_region_write\s+\([^)]*:region0\+0x[0-9a-fA-F]+,\s*0x[0-9a-fA-F]+,\s*\d+\)", line)) for line in lines)
        idx, meta = registers._trace_index(GM107)
        self.assertGreater(writes, 0)
        self.assertEqual(sum(row["writes"] for row in idx.values()), writes)
        self.assertEqual(meta["accesses"], writes + sum(bool(re.search(r"vfio_region_read\s+\([^)]*:region0\+0x[0-9a-fA-F]+,\s*\d+\)\s*=", line)) for line in lines))

    def test_write_shape_and_untruncated_matching(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".qemu", delete=False) as f:
            path = f.name
            for i in range(70): f.write(f"vfio_region_write (0000:0a:00.0:region0+0x1000, 0x{i:x}, 4)\n")
        try:
            registers._trace_cache.clear()
            idx, _ = registers._trace_index({"name": "q", "chip": "GM107", "path": path, "format": "qemu-vfio"})
            self.assertEqual(idx[0x1000]["writes"], 70)
            self.assertEqual(len(idx[0x1000]["writes_list"]), 70)
            saved = registers.TRACES
            registers.TRACES = [{"name": "q", "chip": "GM107", "path": path, "format": "qemu-vfio"}]
            rows = registers.compare_initregs([{"role": "write", "register": 0x1000, "data": 0x45}], "GM107", trace="q")
            self.assertEqual(rows["rows"][0]["observed_trace"]["status"], "written_match")
        finally:
            if "saved" in locals(): registers.TRACES = saved
            os.unlink(path)
            registers._trace_cache.clear()

    def test_special_roles_are_not_static_write_matches_and_missing_trace_errors(self):
        # Self-contained: a temporary QEMU log with one real-syntax write, so the hermetic gate runs this.
        fd, path = tempfile.mkstemp(suffix=".log")
        saved = registers.TRACES
        try:
            with os.fdopen(fd, "w") as f:
                f.write("vfio_region_write  (0000:0a:00.0:region0+0x1000, 0x1, 4)\n")
            registers.TRACES = [{"name": "q", "chip": "GM107", "path": path, "format": "qemu-vfio"}]
            registers._trace_cache.clear()
            for role, status in (("add", "not_statically_comparable_add"), ("NV_COPY", "not_statically_comparable_nv_copy"), ("copy", "not_statically_comparable_copy")):
                rows = registers.compare_initregs([{"role": role, "register": 0x1000, "data": 1}], "GM107", trace="q")
                self.assertEqual(rows["rows"][0]["observed_trace"]["status"], status)
            with self.assertRaisesRegex(ValueError, "no configured trace"):
                registers.compare_initregs([], "UNKNOWN")
        finally:
            registers.TRACES = saved
            os.unlink(path)
            registers._trace_cache.clear()

    @unittest.skipUnless(any(t.get("chip") == "GM107" and Path(t.get("path", "")).is_file() for t in registers.TRACES) and Path("/home/harri/nvidia-vbios-acquired-20261212/modbios/roms/asus-gtx-750-1024-1737771246.rom").is_file(), "GM107 trace not configured for the server, or GM107 VBIOS unavailable")
    def test_real_image_initregs_tsv_is_rectangular_and_records_are_omitted(self):
        import csv, io
        image = "/home/harri/nvidia-vbios-acquired-20261212/modbios/roms/asus-gtx-750-1024-1737771246.rom"
        reply = mcp_server.t_initregs(image, limit=8, format="tsv")
        self.assertNotIn("records", reply)
        rows = list(csv.DictReader(io.StringIO(reply["tsv"]), delimiter="\t"))
        json_page = mcp_server.t_initregs(image, limit=8, format="json")["records"]
        self.assertEqual(len(rows), len(json_page))
        for actual, expected in zip(rows, json_page):
            for col in reply["tsv_columns"]:
                value = expected.get(col, "")
                if isinstance(value, (dict, list)): value = json.dumps(value, sort_keys=True)
                self.assertEqual(actual[col], str(value))
        vs = mcp_server.t_initregs_vs_trace(image, "GM107", format="tsv", limit=8)
        self.assertNotIn("rows", vs)
        lines = vs["tsv"].splitlines()
        self.assertTrue(all(len(line.split("\t")) == len(vs["tsv_columns"]) for line in lines))

    def test_real_shaped_add_and_strap_records_keep_their_semantics(self):
        import struct, tempfile
        from tests.test_initregs import image_with
        code = b"\x97" + struct.pack("<III", 0x2000, 0xff, 7) + b"\x71"
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(image_with(code)); f.flush()
            row = next(r for r in __import__("initscript").registers(f.name)["records"] if r.get("register") == 0x2000)
        self.assertEqual((row["role"], row["data"]), ("add", 7))
        self.assertEqual(registers._matches(row, 8), False)
        strap_count = 7
        code = b"\x8f" + struct.pack("<IBB", 0x5000, 8, 2) + struct.pack("<14I", *range(1, 15)) + b"\x71"
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(image_with(code)); f.flush()
            row = next(r for r in __import__("initscript").registers(f.name)["records"] if r.get("register") == 0x5000)
        self.assertEqual(row["role"], "strap-selected write")
        self.assertEqual(len(row["strap_values"]), strap_count)

    def test_missing_bit_i_is_not_available_not_complete(self):
        with patch.object(initscript, "token_I", return_value=None):
            section = initscript.scripts(b"", 0, (0, 0), {"tokens": []})
        self.assertEqual(section["evidence_status"], "not_available")
        self.assertEqual(section["reason"], "no BIT 'I' token")



class RegisterSummaryTests(unittest.TestCase):
    def test_non_comparable_register_is_not_summarised_as_not_seen(self):
        # Real-shaped QEMU syntax: the register IS written in the trace; its only record is an ADD (not comparable).
        fd, path = tempfile.mkstemp(suffix=".log")
        saved = registers.TRACES
        try:
            with os.fdopen(fd, "w") as f:
                f.write("vfio_region_write  (0000:0a:00.0:region0+0x2070c, 0x1e6e, 4)\n")
                f.write("vfio_region_read  (0000:0a:00.0:region0+0x2070c, 4) = 0x1e6e\n")
            registers.TRACES = [{"name": "q", "chip": "GM107", "path": path, "format": "qemu-vfio"}]
            registers._trace_cache.clear()
            result = registers.compare_initregs([{"role": "add", "register": 0x2070c, "data": 0xf7, "mask": 0xffffff00}], "GM107", trace="q")
            counts = result["registers_with_status"]["q"]
            self.assertNotIn("not_seen", counts, counts)
            self.assertEqual(counts.get("not_statically_comparable_add"), 1, counts)
        finally:
            registers.TRACES = saved
            os.unlink(path)
            registers._trace_cache.clear()
