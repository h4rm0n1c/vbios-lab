"""Synthetic regression tests for bounded firmware metadata parsing."""
import hashlib
import os
import struct
import sys
import tempfile
import types
import unittest
import shutil
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402
import registers  # noqa: E402


def _envydis_built():
    try:
        return (firmware._cfg_path("VBIOSLAB_ENVYTOOLS", "envytools") / "build/envydis/envydis").exists()
    except RuntimeError:
        return False


def synthetic_rom(v2=False, v3=False):
    b = bytearray(0x400)
    b[0:2] = b"\x55\xaa"
    struct.pack_into("<H", b, 0x18, 0x20)
    b[0x20:0x24] = b"PCIR"
    struct.pack_into("<H", b, 0x24, 0x10de)
    struct.pack_into("<H", b, 0x26, 0x1db1)  # GV100 catalogue family
    struct.pack_into("<H", b, 0x2a, 0x18)
    b[0x35] = 0x80
    struct.pack_into("<H", b, 0x30, 2)  # image length in 512-byte blocks
    # BIT header with one 'p' v2 token whose data points to table 0x180.
    b[0x80:0x86] = b"\xff\xb8BIT\x00"
    b[0x88:0x8b] = bytes((12, 6, 1))
    b[0x8c:0x92] = bytes((ord("p"), 2, 4, 0, 0xc0, 0))
    b[0x8b] = (-sum(b[0x80:0x8b])) & 0xff
    struct.pack_into("<I", b, 0xc0, 0x180)
    # Falcon table v1, one DEVINIT/PMU row and 0x30-byte descriptor.
    b[0x180:0x186] = bytes((1, 6, 6, 1, 1, 0x30))
    b[0x186:0x18c] = bytes((0x85, 0) if v3 else (5, 0) if v2 else (4, 1)) + struct.pack("<I", 0x200)
    if v3:
        descriptor_size = 44 + 384
        struct.pack_into("<I", b, 0x200, (descriptor_size << 16) | (3 << 8) | 1)
        struct.pack_into("<I", b, 0x20c, 0)
        struct.pack_into("<4I", b, 0x210, 0x1000, 16, 0x2000, 0x3000)
        struct.pack_into("<I", b, 0x220, 4)
        struct.pack_into("<H", b, 0x224, 7)
        b[0x226:0x228] = bytes((3, 1))
        struct.pack_into("<H", b, 0x228, 2)
        b[0x22c:0x22c + 384] = bytes([0x5a]) * 384
        b[0x200 + descriptor_size:0x200 + descriptor_size + 16] = bytes(range(16))
        b[0x200 + descriptor_size + 16:0x200 + descriptor_size + 20] = b"data"
    elif v2:
        struct.pack_into("<I", b, 0x200, 0x003c0201)
        struct.pack_into("<9I", b, 0x210, 0, 0, 16, 0, 0, 0, 16, 0, 4)
        b[0x23c:0x24c] = bytes(range(16))
        b[0x24c:0x250] = b"data"
    else:
        vals = (16, 16, 4, 8, 0x1000, 16, 0x2000, 4, 8, 0, 0x3000, 4)
        struct.pack_into("<12I", b, 0x200, *vals)
        b[0x230:0x240] = bytes(range(16))
    return bytes(b)


class FirmwareSyntheticTests(unittest.TestCase):
    def test_vbios_ucode_table_descriptor_and_hash(self):
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(synthetic_rom()); f.flush()
            result = firmware._falcon_table(f.name, rust_devinit=False)
        self.assertEqual(result["status"], "decoded")
        self.assertEqual(result["chip"], "GV100")
        self.assertEqual(result["images"][0]["application"], "DEVINIT")
        self.assertEqual(result["images"][0]["target"], "PMU")
        self.assertEqual(result["images"][0]["descriptor_fields"]["imem_phys_base"], 0x1000)
        self.assertEqual(result["images"][0]["payload_sha256"], hashlib.sha256(bytes(range(16))).hexdigest())

    def test_fwsec_v2_descriptor_uses_stock_offsets_and_bounds(self):
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(synthetic_rom(v2=True)); f.flush()
            result = firmware._falcon_table(f.name, rust_devinit=False)
        row = result["images"][0]
        self.assertEqual((row["descriptor_version"], row["descriptor_size"]), (2, 60))
        self.assertEqual(row["descriptor_fields"]["imem_load_size"], 16)
        self.assertEqual(row["descriptor_fields"]["dmem_load_size"], 4)
        self.assertEqual(row["payload_size"], 20)
        self.assertEqual(row["data_file_offset"], "0x24c")

    def test_fwsec_v3_exposes_signature_location(self):
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(synthetic_rom(v3=True)); f.flush()
            result = firmware._falcon_table(f.name, rust_devinit=False)
        row = result["images"][0]
        self.assertEqual((row["application_id"], row["descriptor_version"], row["descriptor_size"]), (0x85, 3, 428))
        self.assertEqual(row["signature_size"], 384)
        self.assertEqual(row["descriptor_fields"]["engine_id"], 7)

    def test_disassembly_limit_rejects_over_512(self):
        from tools_firmware import fw_disasm
        with self.assertRaisesRegex(ValueError, "<= 512"):
            fw_disasm(source="stock", image="unused", chip="GV100", length=513)

    def test_falcon_listing_pc_is_hex_byte_offset(self):
        rows = firmware._parse_falcon_listing("00009936: 7e 10 5e 00           lcall 0x5e10\n")
        self.assertEqual(rows, [{"pc": 0x9936, "size": 4, "asm": "lcall 0x5e10", "absolute": True}])

    def test_envydis_base_and_length_are_passed_as_hex(self):
        # envytools envydis.c reads -b and -l with sscanf("%x").
        seen = {}
        def fake_run(args, **kwargs):
            seen["args"] = args
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        with patch.object(firmware, "_cfg_path", return_value=Path("/nonexistent")), \
                patch.object(Path, "exists", return_value=True), \
                patch.object(firmware.subprocess, "run", side_effect=fake_run):
            firmware._envydis("fuc5", bytes(0x100), 0x3920, 0x100)
        args = seen["args"]
        self.assertEqual(args[args.index("-b") + 1], "3920")
        self.assertEqual(args[args.index("-l") + 1], "100")

    def test_envydis_pc_relative_target_uses_decode_base(self):
        if not _envydis_built():
            reason = "envytools envydis is not configured or is not built"
            required = {x.strip() for x in os.environ.get("VBIOSLAB_REQUIRE_OPTIONAL", "").split(",") if x.strip()}
            if "envytools" in required:
                self.fail("VBIOSLAB_REQUIRE_OPTIONAL=envytools: " + reason)
            self.skipTest(reason)
        # Synthetic encoding of the envydis falcon.c row 0x933 (bra sz REG1 IMM8 e LFBTARG):
        # bra b32 $r10 0x0 e <PC + 0x10>. LFBTARG is a pc-relative 16-bit field.
        rows = firmware._parse_falcon_listing(
            firmware._envydis("fuc5", bytes([0xb3, 0xa9, 0x00, 0x10, 0x00]), 0x1200, 5))
        self.assertEqual(rows, [{"pc": 0x1200, "size": 5, "asm": "bra b32 $r10 0x0 e 0x1210", "absolute": False,
                                 "immediate_bits": 8}])

    def test_falcon_index_invalidates_overwritten_base_and_keeps_indexed_operand(self):
        listing = (
            "00000000: 89 98 13 00           mov $r9 0x1398\n"
            "00000004: fe 49 01              mov $r9 $sp\n"
            "00000007: bf 99                 ld b32 $r9 D[$r9]\n"
            "00000009: 89 18 13 00           mov $r9 0x1318\n"
            "0000000d: bc 9f a8              ld b32 $r10 D[$r9+$r15*0x4]\n"
        )
        with patch.object(firmware, "_envydis", return_value=listing):
            index = firmware._falcon_index_data(bytes(16), "test-sha")
        self.assertEqual(index["schema"], firmware.INDEX_FORMAT)
        self.assertNotIn("instructions", index)
        direct, indexed = index["dmem_accesses"]
        self.assertFalse(direct["resolved"])
        self.assertIsNone(direct["address"])
        self.assertIsNone(direct["base_value"])
        self.assertEqual(indexed["base_value"], 0x1318)
        self.assertIsNone(indexed["address"])
        self.assertEqual(indexed["memory_operand"], "D[$r9+$r15*0x4]")

    def test_index_constant_of_mov_and_sethi(self):
        # 4c 12 fb, f1 c3 02 00, then f1 c3 00 00 and a load through the register: only the high half changes.
        listing = ("00000000: 4c 12 fb        mov $r12 -0x4ee\n00000003: f1 c3 02 00     sethi $r12 0x20000\n"
                   "00000007: f1 c3 00 00     sethi $r12 0x0\n0000000b: 98 cd 01        ld b32 $r13 D[$r12+0x4]\n"
                   "0000000e: f1 e3 02 00     sethi $r14 0x20000\n00000012: 98 ed 01        ld b32 $r13 D[$r14+0x4]\n")
        with patch("firmware._envydis", return_value=listing):
            index = firmware._falcon_index_data(bytes(0x15), "a" * 64)
        self.assertEqual([c["value"] for c in index["constants"]], [0xfffffb12, 0x2fb12, 0xfb12])
        self.assertEqual([a["address"] for a in index["dmem_accesses"]], [0xfb16, None])

    def index_of(self, *asms):
        listing = "".join(f"{n:08x}: 00              {asm}\n" for n, asm in enumerate(asms))
        with patch("firmware._envydis", return_value=listing):
            return firmware._falcon_index_data(bytes(len(asms)), "a" * 64)

    def test_index_drops_a_register_after_every_instruction_that_can_write_it(self):
        writers = ("mulu $r9 0x100", "muls $r9 0x100", "sar b32 $r9 0x1", "sbb b32 $r9 0x1", "sext $r9 0x7",
                   "extrs $r9 $r1 0x0:0x3", "hswap b32 $r9", "bset $r9 0x1f", "ins $r9 $r1 0x0:0x3", "pop $r9",
                   "mov $r9 $sp", "mov b8 $r9 $r1", "clear b8 $r9", "mpop $r15", "mpopret $r0", "iret", "trap 0x0",
                   "call 0x0", "??? $r1 $r9 [unknown: 00 00 07] [unknown instruction]")
        for writer in writers:
            with self.subTest(writer=writer):
                index = self.index_of("mov $r9 0x1178", writer, "sethi $r9 0x20000", "ld b32 $r1 D[$r9]")
                self.assertEqual([c["value"] for c in index["constants"]], [0x1178])
                self.assertIsNone(index["dmem_accesses"][-1]["address"])
        for other in ("st b32 D[$r9] $r1", "cmp b32 $r9 0x1", "push $r9", "iowr I[$r9] $r1", "mov $sp $r9",
                      "bset $flags $r9", "mpush $r15", "mpop $r8", "mulu $r8 0x100"):
            with self.subTest(other=other):
                index = self.index_of("mov $r9 0x1178", other, "ld b32 $r1 D[$r9]")
                self.assertEqual(index["dmem_accesses"][-1]["address"], 0x1178)

    def test_index_clear_b32_gives_zero(self):
        index = self.index_of("clear b32 $r9", "sethi $r9 0x20000", "ld b32 $r1 D[$r9]")
        self.assertEqual([c["value"] for c in index["constants"]], [0x20000])
        self.assertEqual(index["dmem_accesses"][0]["address"], 0x20000)

    def test_index_address_wraps_at_32_bits(self):
        index = self.index_of("mov $r9 -0x4", "ld b32 $r1 D[$r9+0x8]")
        self.assertEqual(index["dmem_accesses"][0]["address"], 4)

    def test_envydis_gets_base_and_length_in_hex(self):
        seen = {}

        def run(argv, **kwargs):
            seen["argv"] = argv
            return unittest.mock.Mock(returncode=0, stdout=b"", stderr=b"")

        with patch.object(firmware, "_cfg_path", return_value=firmware.Path("/nonexistent/envytools")), \
                patch.object(firmware.Path, "exists", return_value=True), \
                patch.object(firmware.subprocess, "run", side_effect=run):
            firmware._envydis("fuc5", bytes(0x1a), 0x3921, 0x1a)
        argv = seen["argv"]
        self.assertEqual(argv[argv.index("-b") + 1], "3921")
        self.assertEqual(argv[argv.index("-l") + 1], "1a")

    @unittest.skipUnless(_envydis_built(), "envytools is not configured or envydis is not built")
    def test_envydis_addresses_and_branch_targets_at_a_base(self):
        # bra b32 $r10 0x0 e +0x153; ret. The branch target is relative to the instruction address.
        code = bytes.fromhex("b3a9005301f800")
        for base in (0, 9, 0x10, 0x3921):
            rows = firmware._parse_falcon_listing(firmware._envydis("fuc5", code, base, len(code)))
            self.assertEqual([r["pc"] for r in rows], [base, base + 5], hex(base))
            self.assertTrue(rows[0]["asm"].endswith(hex(base + 0x153)), (hex(base), rows[0]["asm"]))
            self.assertEqual(rows[1]["asm"], "ret")
        # Every byte is decoded: the length is a limit, and it is not below the byte count.
        rows = firmware._parse_falcon_listing(firmware._envydis("fuc5", code * 40, 0x100, len(code) * 40))
        self.assertEqual(sum(r["size"] for r in rows), len(code) * 40)
        self.assertEqual(rows[-1]["pc"], 0x100 + len(code) * 40 - 2)

    def test_stock_unconfigured_error_is_actionable(self):
        # This test is valid with or without a local config and does not read a source artifact.
        with self.assertRaises(ValueError):
            firmware.stock_list("unsupported")

    @unittest.skipUnless(os.path.isfile(os.path.expanduser(registers._CFG.get("stock_object", ""))),
                         "stock object is not configured")
    def test_real_stock_list_is_metadata_only(self):
        result = firmware.stock_list("GV100")
        self.assertEqual(result["count"], 85)
        self.assertTrue(any(x["name"] == "PMU LS image" for x in result["images"]))
        self.assertTrue(all("_data" not in x for x in result["images"]))

    @unittest.skipUnless(os.path.isfile(os.path.expanduser(registers._CFG.get("nvdriver_src", "")) +
                                        "/src/nvidia/src/gpu/ucode/gsp_rm_boot_tu10x.bin"),
                         "nvdriver GSP ucode source is not configured")
    def test_real_gsp_descriptors_are_metadata(self):
        result = firmware.stock_list("TU102")
        self.assertTrue(any(x["name"] == "GSP-RM RISC-V bootloader" for x in result["images"]))
        booter = next(x for x in result["images"] if x["name"] == "SEC2 Booter Load")
        self.assertGreater(booter["descriptor_fields"]["signature_size"], 0)
        self.assertTrue(all("_data" not in x for x in result["images"]))
        info = firmware.stock_info("TU102", "GSP-RM RISC-V bootloader")
        self.assertEqual(info["descriptor_fields"]["descriptor_version"], 4)

    @unittest.skipUnless(shutil.which("llvm-objcopy-19") and shutil.which("llvm-objdump-19"),
                         "LLVM RISC-V disassembly tools are not installed")
    def test_riscv_llvm_backend_disassembles_bounded_bytes(self):
        text = firmware._riscv_disasm(bytes.fromhex("13 05 00 00 67 80 00 00"), 0)
        self.assertIn("li\ta0, 0", text)
        self.assertIn("ret", text)


if __name__ == "__main__":
    unittest.main()
