"""Regression tests on synthetic input only. Run: python3 -m unittest discover -s tests"""
import json, os, struct, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import synth, inventory, container, bit, tables, display, corpuslib, views, catalogue, perf, power, profile, limits   # noqa: E402
import random   # noqa: E402
import stock_fields   # noqa: E402

def run(*args):
    return subprocess.run([sys.executable, "-m", "vbioslab", *args], cwd=ROOT, capture_output=True, text=True)

def put(path, data):
    with open(path, "wb") as stream:
        stream.write(data)
    return path

def checksum(body, start=0, end=None):
    end = len(body) if end is None else end
    body[end - 1] = 0; body[end - 1] = (-sum(body[start:end])) & 0xff

class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.rom = put(os.path.join(self.tmp.name, "synthetic.rom"), synth.build())
    def tearDown(self):
        self.tmp.cleanup()
    def path(self, name):
        return os.path.join(self.tmp.name, name)

class StockFields(unittest.TestCase):
    def test_class_offset_registry_and_objvbios_bit_map_merge(self):
        version = stock_fields.lookup("OBJDCB", "0x17c")
        self.assertEqual(len(version), 1)
        self.assertEqual((version[0]["name"], version[0]["evidence_tag"]), ("dcb_header_version", "D"))
        merged = stock_fields.lookup("OBJVBIOS", "0x510")
        self.assertEqual([r["name"] for r in merged], ["dcb_header_version"])
        bit_rows = stock_fields.lookup("OBJVBIOS", "0x3bc")
        self.assertTrue(bit_rows)
        self.assertTrue(all(row.get("source") == "objvbios_map" for row in bit_rows))
        filtered_bit_rows = stock_fields.lookup("OBJVBIOS", "0x3bc", "GP104")
        self.assertTrue(filtered_bit_rows)
        self.assertTrue(all(row.get("source") == "objvbios_map" for row in filtered_bit_rows))
        self.assertFalse(stock_fields.lookup("KernelFifo", "0x44c", "GV1000"))

    def test_registry_schema_and_status_vocabulary(self):
        statuses = {"merged", "pending", "n/a", "read", "reader", "comparison", "contested"}
        for row in stock_fields.REGISTRY:
            self.assertTrue({"object", "offset", "width", "name", "meaning", "evidence_tag", "citation", "chips", "status"} <= row.keys())
            self.assertIn(row["status"], statuses)

class SyntheticImage(Tmp):
    def test_pll_info_v40_synthetic(self):
        from decode import pll_info
        b=bytearray(0x80); b[0x10:0x15]=bytes([0x40,5,16,1,0x99])
        b[0x15:0x25]=bytes([4])+struct.pack('<H',0x40)+b'\x00'*13
        b[0x40:0x50]=struct.pack('<4H6BH',2000,4000,150,250,1,255,8,255,1,63,0x1234)
        d=pll_info(bytes(b),0,(0,0),{'C':{'version':1,'fields':{'pll_info_ptr':0x10}}})
        self.assertEqual((d['status'],d['header']['record_size'],d['entries'][0]['id']),("decoded",0x99,4))
        self.assertEqual(d['entries'][0]['record']['vco_min_mhz'],2000)
        self.assertEqual(d['entries'][0]['record']['raw_word_14'],0x1234)

    def test_pll_info_v40_two_records(self):
        # the GPC PLL of a GTX 750 Ti: bytes of the image
        from decode import pll_info
        b=bytearray(0x80); b[0x10:0x15]=bytes([0x40,5,16,1,16])
        b[0x15:0x25]=bytes.fromhex('08 40 00 00 70 13 00 95 01 95 01 02 78 05 40 06')
        b[0x40:0x60]=bytes.fromhex('b0 04 64 09 32 00 6e 00 08 08 08 ff 01 3f 38 02 20 03 40 06 28 00 6e 00 0a 0a 08 ff 01 3f 38 02')
        e=pll_info(bytes(b),0,(0,0),{'C':{'version':1,'fields':{'pll_info_ptr':0x10}}})['entries'][0]
        self.assertEqual([e[k] for k in ('register','reference_max_mhz','reference_min_mhz','record_count','switch_low_mhz','switch_high_mhz')],
                         ['0x137000',405,405,2,1400,1600])
        self.assertEqual(list(e['record'].values()),[1200,2404,50,110,8,8,8,255,1,63,0x238])
        self.assertEqual(list(e['record_2'].values()),[800,1600,40,110,10,10,8,255,1,63,0x238])

    def test_pll_info_v40_missing_parts_are_said(self):
        from decode import pll_info
        toks={'C':{'version':1,'fields':{'pll_info_ptr':0x10}}}
        def one(size, count, reg='00 70 13 00'):
            b=bytearray(size); b[0x10:0x15]=bytes([0x40,5,16,1,16])
            b[0x15:0x25]=bytes.fromhex('08 40 00 '+reg+' 95 01 95 01 %02x 78 05 40 06' % count)
            b[0x40:0x50]=bytes.fromhex('b0 04 64 09 32 00 6e 00 08 08 08 ff 01 3f 38 02')
            return pll_info(bytes(b),0,(0,0),toks)['entries'][0]
        e=one(0x58,2)                                   # the file ends inside the second record
        self.assertEqual((e['record_status'],e['record_2_status']),('decoded','truncated')); self.assertNotIn('record_2',e)
        self.assertEqual(one(0x80,3)['records_not_decoded'],2)
        e=one(0x80,1,'00 00 00 00')
        self.assertIsNone(e['register']); self.assertNotIn('record_2_status',e)

    def test_pll_info_v40_short_entries(self):
        from decode import pll_info
        b=bytearray(0x80); b[0x10:0x15]=bytes([0x40,5,11,2,14])
        for i,(ident,ptr) in enumerate(((4,0x40),(5,0x4e))):
            b[0x15+11*i:0x20+11*i]=bytes([ident])+struct.pack('<HIHH',ptr,0x137000,0x11,0x22)
        b[0x40:0x4e]=struct.pack('<4H6B',2000,4000,150,250,1,255,8,255,1,63)
        b[0x4e:0x5c]=struct.pack('<4H6B',600,1200,25,50,2,3,9,99,1,8)
        d=pll_info(bytes(b),0,(0,0),{'C':{'version':1,'fields':{'pll_info_ptr':0x10}}})
        self.assertEqual((d['status'],[e['id'] for e in d['entries']]),("decoded",[4,5]))
        self.assertEqual(d['entries'][1]['record']['vco_max_mhz'],1200)
        self.assertEqual(d['entries'][1]['record']['p_max'],8)
        self.assertIsNone(d['entries'][0]['record']['raw_word_14'])
        self.assertEqual([(e['register'],e['reference_max_mhz'],e['reference_min_mhz']) for e in d['entries']],[('0x137000',0x11,0x22)]*2)
        self.assertNotIn('record_count',d['entries'][0])
        b[0x12]=10
        d=pll_info(bytes(b),0,(0,0),{'C':{'version':1,'fields':{'pll_info_ptr':0x10}}})
        self.assertEqual(d['status'],"refused")

    def test_inventory_record(self):
        r = inventory.describe(self.rom)
        self.assertEqual((r["device"], r["subsystem_at_0x54"], r["prefix_bytes"], r["file_kind"]), ("10de:1380", "1234:5678", 0, "image-at-0"))
        self.assertEqual(r["chain"], [{"type": 0, "len": 0x2000, "complete": True, "last": True}])
        self.assertTrue(r["chain_complete"]); self.assertTrue(r["images"][0]["checksum_zero"])
        self.assertEqual((r["chain_end_rel"], r["trailing_bytes"]), (0x2000, 0))
        self.assertEqual(r["observed"]["version_string"], "12.34.56.78.9A")
        self.assertEqual(r["observed"]["bit_i_version"], "12.34.56.78")
        self.assertTrue(r["bit"]["checksum_valid"])
        t = r["observed"]["P"]["tables"]
        self.assertEqual(sorted(t), ["0x00", "0x10", "0x20", "0x2c", "0x38", "0x44"])
        self.assertEqual([t[k]["bytes"] for k in ("0x00", "0x10", "0x20", "0x38")], [46, 16, 167, 45])
        self.assertNotIn("bytes", t["0x44"])                         # no size rule: upper bound only
        self.assertEqual(r["inferred"]["family"], "GM107")
        self.assertNotIn("raw", json.dumps(r["observed"]))           # no table bytes in the output, only hashes and heads
        self.assertEqual(len(t["0x20"]["head"]), 8)                  # 4 header bytes

    def test_prefix_and_truncation(self):
        body = synth.build()
        r = inventory.describe(put(self.path("prefixed.rom"), b"\x00" * 1536 + body))
        self.assertEqual((r["prefix_bytes"], r["chain_complete"], r["file_kind"]), (1536, True, "other-prefix"))
        plain = inventory.describe(self.rom)
        self.assertEqual(r["observed"]["P"]["tables"]["0x20"]["bytes"], 167)
        self.assertEqual(views.flatten(r["decoded"]), views.flatten(plain["decoded"]))   # image-relative: the prefix changes nothing
        r = inventory.describe(put(self.path("cut.rom"), body[:0x1800]))
        self.assertFalse(r["chain_complete"]); self.assertFalse(r["chain"][0]["complete"])
        self.assertIsNone(r["images"][0]["checksum_zero"])
        self.assertIsNone(r["chain_end_rel"])

    def test_truncated_tables_are_not_read_past_the_file(self):
        r = inventory.describe(put(self.path("cut.rom"), synth.build()[:0x420]))    # inside the voltage map
        d = r["decoded"]
        self.assertEqual(d["voltage_map"]["status"], "truncated")
        self.assertEqual(d["pstate"]["status"], "absent")                        # pointer past the end
        self.assertEqual(d["display"]["status"], "absent")

    @staticmethod
    def efi_image(last):
        img = bytearray(512); img[0:2] = b"\x55\xaa"; img[2] = 1
        struct.pack_into("<H", img, 0x18, 0x1c)
        img[0x1c:0x34] = b"PCIR" + struct.pack("<HHHHB3sHHBBH", 0x10de, 0x1380, 0, 0x18, 0, b"\x00\x00\x03", 1, 1, 3,
                                                0x80 if last else 0, 0)
        checksum(img)
        return bytes(img)

    def test_structure_does_not_depend_on_version_identifiers(self):
        """Community-edited images can carry arbitrary version bytes, which stop envytools from recognising the
        chipset. The decode here keys on the image chain, the BIT header and the device id."""
        plain = inventory.describe(self.rom)
        body = bytearray(synth.build())
        body[0xd0:0xde] = b"de.ad.00.be.ef"
        body[0x1c0:0x1c5] = bytes([0xef, 0xbe, 0x00, 0xad, 0xde])
        body[0x8a] = 0x00                       # NPDE indicator: not the last image although the PCIR says so
        checksum(body)
        rom = b"\x00" * 1536 + bytes(body) + self.efi_image(False) + self.efi_image(False) + self.efi_image(True)
        r = inventory.describe(put(self.path("edited.rom"), rom))
        self.assertEqual((r["device"], r["prefix_bytes"], r["inferred"]["family"]), ("10de:1380", 1536, "GM107"))
        self.assertEqual([c["type"] for c in r["chain"]], [0, 3, 3, 3])
        self.assertEqual([c["last"] for c in r["chain"]], [False, False, False, True])
        self.assertTrue(r["images"][0]["pcir_last"])
        self.assertTrue(r["chain_complete"])
        self.assertEqual(r["observed"]["bit_i_version"], "AD.00.BE.EF")
        self.assertNotIn("version_string", r["observed"])
        for off, table in plain["observed"]["P"]["tables"].items():
            edited = r["observed"]["P"]["tables"][off]
            self.assertEqual((edited["head"], edited.get("sha256")), (table["head"], table.get("sha256")), off)

    def test_inputs_that_are_not_roms(self):
        for name, data in (("empty.rom", b""), ("noise.rom", bytes(range(256)) * 8), ("sig-only.rom", b"\x55\xaa" + b"\x00" * 100),
                           ("bad-pointer.rom", b"\x55\xaa" + b"\x00" * 0x16 + b"\xf0\xff" + b"\x00" * 64)):
            r = inventory.safe_describe(put(self.path(name), data))
            self.assertFalse(r["nvidia"], name); self.assertNotIn("error", r, name)
        body = bytearray(synth.build()); body[0x116:0x118] = b"\xf0\xff"     # 'P' token data pointer outside the file
        r = inventory.safe_describe(put(self.path("wild-P.rom"), body))
        self.assertNotIn("error", r); self.assertEqual(r["observed"]["P"]["tables"], {})
        self.assertIn("truncated", r["decoded"]["bit"]["P"])
        self.assertEqual(r["decoded"]["pstate"]["status"], "absent")

    def test_cli_and_schema(self):
        out = self.path("inv.json")
        done = run("inventory", out, self.tmp.name); self.assertEqual(done.returncode, 0, done.stderr)
        with open(out) as stream:
            self.assertEqual(json.load(stream)["schema"], "vbios-lab/inventory/2")
        self.assertEqual(run().returncode, 2); self.assertEqual(run("nonsense").returncode, 2)
        old = put(self.path("old.json"), json.dumps({"schema": "vbios-lab/inventory/1", "records": []}).encode())
        done = run("population", old, self.path("pop"))
        self.assertNotEqual(done.returncode, 0); self.assertIn("inventory/2", done.stderr)

class Chain(Tmp):
    """The PCI ROM image chain as stock walks it (nvdriver master rom_validate::npde, #1470 lessons)."""
    def test_npde_at_the_aligned_absolute_position(self):
        body = bytearray(synth.build())
        body[0x60:0x78] = b"\x00" * 0x18
        body[0x64:0x7c] = synth.pci_image(0x2000, 0, True)[0x60:0x78]        # PCIR at 0x64: 0x64 + 0x18 = 0x7c
        struct.pack_into("<H", body, 0x18, 0x64)
        struct.pack_into("<H", body, 0x64 + 0x10, 8)                         # PCIR: 4 KiB; NPDE (at 0x80): 8 KiB
        checksum(body, 0, 0x1000)
        imgs, _ = container.chain(bytes(body), 0)
        self.assertEqual(imgs[0]["npde"]["offset"], 0x80)                    # (0x64 + 0x18 + 0xf) & ~0xf, not 0x64 + 0x20
        self.assertEqual((imgs[0]["pcir_blocks"], imgs[0]["length"]), (8, 0x2000))
        self.assertTrue(imgs[0]["checksum_zero"])                            # checksum over the PCIR length

    def test_npde_alignment_is_counted_from_the_image(self):
        r = inventory.describe_bytes(b"\0" * 8 + synth.build())            # a prefix that is not 16-byte aligned
        self.assertEqual((r["prefix_bytes"], r["images"][0]["npde"]["offset"], r["chain_complete"]), (8, 0x88, True))

    def two_images(self, npde_len, npde_blocks, indicator, rev=0x0101):
        body = bytearray(synth.build())
        struct.pack_into("<HHHB", body, 0x84, rev, npde_len, npde_blocks, indicator)
        checksum(body)
        return bytes(body) + SyntheticImage.efi_image(True)

    def test_npde_length_is_a_16_bit_word(self):
        imgs, _ = container.chain(self.two_images(0x0100, 16, 0x00), 0)     # low byte 0 would be a short NPDE
        self.assertEqual([i["code_type"] for i in imgs], [0, 3])

    def test_short_npde_rule(self):
        imgs, notes = container.chain(self.two_images(0x0a, 15, 0x80), 0)   # fewer blocks than the PCIR: the chain goes on
        self.assertEqual((imgs[0]["last"], imgs[0]["length"]), (False, 15 * 512))
        self.assertEqual(notes, ["no image signature at file 0x1e00"])
        imgs, _ = container.chain(self.two_images(0x0a, 16, 0x00), 0)       # same blocks: the PCIR last bit holds
        self.assertEqual(len(imgs), 1)

    def test_npde_revision_is_checked(self):
        imgs, _ = container.chain(self.two_images(0x0c, 16, 0x00, rev=0x0200), 0)
        self.assertIsNone(imgs[0]["npde"]); self.assertEqual(len(imgs), 1)

    @staticmethod
    def stock_chain(spec):
        return b"".join(bytes(synth.pci_image(size, code, last, npde=(k == 0)))
                        for k, (size, code, last) in enumerate(spec))

    def test_expansion_uses_the_npde_corrected_image0_length(self):
        img0 = synth.pci_image(0x2000, 0, last=False, npde_blocks=8)[:0x1000]
        body = bytes(img0) + bytes(synth.pci_image(0x200, 0xe0, last=True))
        imgs, _ = container.chain(body, 0)
        self.assertEqual([(i["rel"], i["code_type"], i["length"]) for i in imgs],
                         [(0, 0, 0x1000), (0x1000, 0xe0, 0x200)])
        self.assertEqual(container.expansion(body, 0), (0x1000, 0))
        self.assertEqual(container.uefi_skip_expansion(body, 0), (0x2000, 0))

    def test_expansion_uefi_last_layout_has_no_stock_shift(self):
        body = self.stock_chain([(0x1000, 0, False), (0x200, 0xe0, False), (0x200, 0x70, False), (0x200, 3, True)])
        self.assertEqual([i["code_type"] for i in container.chain(body, 0)[0]], [0, 0xe0, 0x70, 3])
        self.assertEqual(container.expansion(body, 0), (0x1000, 0))
        self.assertEqual(container.uefi_skip_expansion(body, 0), (0x1000, 0x200))
        self.assertEqual(container.resolve(0x1100, container.expansion(body, 0)), 0x1100)

    def test_expansion_uefi_before_e0_shifts_by_the_uefi_length(self):
        body = self.stock_chain([(0x1000, 0, False), (0x200, 3, False), (0x400, 0xe0, True)])
        self.assertEqual(container.expansion(body, 0), (0x1000, 0x200))
        self.assertEqual(container.uefi_skip_expansion(body, 0), (0x1000, 0x200))
        self.assertEqual(container.resolve(0x1001, container.expansion(body, 0)), 0x1201)

    def test_multi_image_chain_expansion_and_inforom(self):
        r = inventory.describe(put(self.path("full.rom"), synth.build(full=True)))
        self.assertEqual([c["type"] for c in r["chain"]], [0, 3, 0xe0, 0x70, 0x70])
        self.assertEqual((r["expansion"]["image0_end"], r["expansion"]["delta"]), (0x2000, 0x200))
        self.assertTrue(r["chain_complete"])
        pts = r["decoded"]["perf_test_spec"]
        self.assertEqual((pts["rel"], pts["fields_positional"][0]), (0x2300, [2, 1, 60]))   # stored 0x2100, moved by 0x200
        io = r["decoded"]["inforom"]
        self.assertEqual(io["status"], "located")
        self.assertEqual(io["seen"], ["ISBN BV", "ISBN RI"])                 # a BV record does not end the walk
        self.assertEqual((io["isbn_rel"], io["size"]), (0x2800 + 0x100, 0x400))
        self.assertTrue(io["jffs_at_area_file"])

    def test_ifr_prefix_image_relative_coordinates(self):
        plain = inventory.describe(put(self.path("full.rom"), synth.build(full=True)))
        r = inventory.describe(put(self.path("nvgi.rom"), synth.build(full=True, nvgi=True)))
        self.assertEqual((r["file_kind"], r["prefix_bytes"], r["ifr"]["version"], r["ifr"]["status"]), ("raw-ifr", 0x600, 1, "ok"))
        self.assertEqual(views.flatten({k: v for k, v in r["decoded"].items() if k != "inforom"}),
                         views.flatten({k: v for k, v in plain["decoded"].items() if k != "inforom"}))
        a, b = r["decoded"]["inforom"], plain["decoded"]["inforom"]
        self.assertEqual(a["area_rel"], b["area_rel"]); self.assertEqual(a["area_file"], b["area_file"] + 0x600)
        self.assertTrue(a["jffs_at_area_file"])

    def test_ifr_versions(self):
        p = bytearray(synth.ifr_prefix())
        self.assertEqual(container.ifr(bytes(p))["base"], 0x600)
        q = bytearray(p); struct.pack_into("<I", q, 0x14, 0x602)
        self.assertEqual(container.ifr(bytes(q))["status"], "misaligned base (stock 0x1e)")
        for ver in (0, 4):
            q = bytearray(p); q[5] = ver
            self.assertEqual(container.ifr(bytes(q))["status"], "unsupported version (stock 0x56)")
        v3 = bytearray(0x3000); v3[0:8] = b"NVGI" + struct.pack("<I", 3 << 8); struct.pack_into("<II", v3, 8, 0x100, 0)
        struct.pack_into("<I", v3, 0x100, 0x800)                             # directory at 0x800
        self.assertEqual(container.ifr(bytes(v3))["status"], "no RFRD (stock 0x25)")
        v3[0x1800:0x1804] = b"RFRD"; struct.pack_into("<I", v3, 0x1808, 0x2000)
        self.assertEqual(container.ifr(bytes(v3))["base"], 0x2000)
        self.assertEqual(container.ifr(b"NVGI")["status"], "truncated")

class BitTokens(Tmp):
    def test_checksum_valid_header_is_preferred(self):
        body = bytearray(synth.build())
        decoy = 0x30                                                         # an earlier header with a bad checksum
        body[decoy:decoy + 12] = b"\xff\xb8BIT\x00" + bytes([0, 1, 12, 6, 0, 0x55])
        r = inventory.describe_bytes(bytes(body))
        self.assertEqual((r["bit"]["offset"], r["bit"]["checksum_valid"]), (0x100, True))
        body[0x10b] ^= 1                                                     # the real one is now bad as well
        r = inventory.describe_bytes(bytes(body))
        self.assertEqual((r["bit"]["offset"], r["bit"]["checksum_valid"]), (decoy, False))

    def test_token_size_8_has_32_bit_pointers(self):
        b = bytearray(0x200)
        b[0x10:0x1c] = b"\xff\xb8BIT\x00" + bytes([0, 1, 12, 8, 1, 0]); b[0x1b] = (-sum(b[0x10:0x1b])) & 0xff
        b[0x1c:0x24] = bytes([ord("U"), 1]) + struct.pack("<HI", 3, 0x100)
        d = bit.directory(bytes(b), 0, (0, 0), len(b))
        self.assertEqual(d["tokens"][0]["ptr"], 0x100)

    def test_bios_data_versions(self):
        v2 = struct.pack("<IBBHHH", 0x82073200, 0x50, 0, 1, 2, 0x07a8) + bytes(21)
        s = bit.tok_B(2, v2)
        self.assertEqual((s["fields"]["frame_count"], s["fields"]["bios_version_string"]), (0x07a8, "82.07.32.00.50"))
        self.assertNotIn("board_id", s["fields"])
        v1 = struct.pack("<IBBHHHH", 0x60001000, 1, 0, 0, 0, 0x1234, 0x0555) + bytes(8)
        s = bit.tok_B(1, v1)
        self.assertEqual((s["fields"]["board_id"], s["fields"]["frame_count"]), (0x1234, 0x0555))
        self.assertEqual(bit.tok_B(2, v2[:20])["status"], "unsupported")
        self.assertEqual(bit.tok_B(3, v2)["status"], "unsupported")

    def test_clock_memory_display_tokens(self):
        c1 = bit.tok_C(1, struct.pack("<IIHHHH", 0, 0, 0x514e, 0, 0, 0x913d))
        self.assertEqual((c1["fields"]["pll_info_ptr"], c1["fields"]["noise_aware_pll_table_ptr"]), (0x514e, 0x913d))
        self.assertNotIn("fifo_table_ptr", c1["fields"])
        self.assertNotIn("noise_aware_pll_table_ptr", bit.tok_C(1, bytes(14))["fields"])
        c2 = bit.tok_C(2, struct.pack("<7I", 0x100, 0x200, 0x300, 0x400, 5, 6, 7))
        self.assertEqual((c2["fields"]["pll_info_ptr"], c2["fields"]["clocks_table_ptr"]), (0x100, 0x300))
        self.assertEqual(bit.tok_C(2, bytes(23))["status"], "unsupported")
        m = bit.tok_M(2, bytes([0x10]) + struct.pack("<HHIIH", 0x4ef3, 0x4fa9, 0, 0, 0x5e) + b"\0\0")
        self.assertEqual((m["fields"]["strap_xlat_table_ptr"], m["fields"]["mem_info_table_ptr"]), (0x4ef3, 0x4fa9))
        self.assertEqual(m["fields"]["partition_table_ptr"], 0x5e)            # 15..28 bytes: a word at 13
        self.assertEqual(bit.tok_M(2, bytes(29))["unknown"][-1][:2], [25, 4])
        self.assertEqual(bit.tok_M(1, bytes(13))["status"], "unsupported")
        u = bit.tok_U(1, bytes([0x9f, 0x50, 0x00]))
        self.assertEqual(u["fields"], {"display_scripting_table_ptr": 0x509f, "display_control_flags": 0})

    def test_perf_pointers_by_version_and_size(self):
        d = b"".join(struct.pack("<I", 0x1000 + 4 * k) for k in range(11))   # 44 bytes: dword 11 is past the token
        p2 = bit.tok_P(2, d)["fields"]
        self.assertEqual((p2["voltage_table_ptr"], p2["thermal_table_ptr"], p2["power_sensors_table_ptr"]), (0x100c, 0x1010, 0x1028))
        self.assertNotIn("power_policy_table_ptr", p2)
        p1 = bit.tok_P(1, d)["fields"]
        self.assertEqual((p1["thermal_table_ptr"], p1["voltage_table_ptr"]), (0x100c, 0x1010))   # exchanged in version 1
        self.assertEqual(bit.tok_P(3, d)["status"], "unsupported")

class Tables(unittest.TestCase):
    def setUp(self):
        self.b = synth.build(); self.r = inventory.describe_bytes(self.b); self.d = self.r["decoded"]

    def at(self, key):
        return self.r["observed"]["P"]["tables"][key]["rel"]

    def test_pstate40(self):
        ps = self.d["pstate"]
        self.assertEqual((ps["status"], ps["p0_memory_clock_mhz"]), ("decoded", 1234))
        self.assertEqual([e["pstate_id"] for e in ps["entries"]], [0x07, 0x0f])
        other = tables.pstate40(self.b, self.at("0x00"), family="GF110")
        self.assertNotIn("p0_memory_clock_mhz", other); self.assertIn("note", other)
        self.assertIn("pstate40-gm20x", tables.pstate40(self.b, self.at("0x00"), family="GM204")["evidence"])
        self.assertEqual(tables.pstate40(self.b[:self.at("0x00") + 20], self.at("0x00"), "GM107")["status"], "truncated")
        self.assertEqual(tables.pstate40(bytes([0x50, 6]), 0)["status"], "unsupported")

    def test_vpstate10(self):
        vp = self.d["virtual_pstate"]
        self.assertEqual((vp["vpstate_0x400"]["row"], vp["vpstate_0x400"]["clock_raw"]), (0, 2000))
        self.assertEqual(vp["vpstate_0x400"]["evidence"], ["vpstate10"])
        self.assertIn("note", vp)                                            # 0x18-byte header
        b = bytearray(self.b); a = self.at("0x38"); b[a + 16] = 2
        vp = tables.vpstate10(bytes(b), a)
        self.assertEqual((vp["vpstate_0x400"]["row"], vp["vpstate_0x400"]["evidence"]), (2, ["vpstate10-row"]))
        b[a + 2] = 6
        self.assertEqual(tables.vpstate10(bytes(b), a)["status"], "refused")
        self.assertEqual(tables.vpstate10(bytes([0x20, 0x18]), 0)["status"], "unsupported")

    def test_voltage_map(self):
        vm = self.d["voltage_map"]
        self.assertEqual([(e["mode"], e["min"], e["max"]) for e in vm["entries"]], [(0, 100, 200), (1, -5, 5), (2, 0, 0), (3, 7, 9)])
        self.assertEqual(vm["entries"][0]["coefficients"], [1, -2, 3])       # mode byte 0xe0: bits 4:0 are the mode
        self.assertEqual(vm["entries"][3]["coefficients"], [0x0100])
        self.assertEqual((vm["header"]["word10"], vm["header"]["word13"]), (5, 7))
        a = self.at("0x20"); b = bytearray(self.b)
        b[a + 15] = 0xe4
        self.assertEqual(tables.vmap20(bytes(b), a)["status"], "refused")    # mode 4 rejects the table
        b = bytearray(self.b); b[a + 2] = 0x21
        self.assertEqual(tables.vmap20(bytes(b), a)["status"], "refused")
        self.assertEqual(tables.vmap20(self.b[:a + 15 + 0x26 + 10], a)["status"], "truncated")
        self.assertEqual(tables.vmap20(bytes([0x10, 9]), 0)["status"], "unsupported")

    def test_voltage_map_evaluation_is_pure_arithmetic_on_caller_inputs(self):
        vm = {"header": {"entry_count": 3, "byte4": 1, "word10": 0},
              "entries": [{"mode": 0, "link": 1, "min": 0, "max": 2000000, "coefficients": [100000, 200, 3]},
                          {"mode": 0, "link": 0xff, "min": 0, "max": 2000000, "coefficients": [5000, 0, 0]},
                          {"mode": 3, "link": 0xff, "min": 0, "max": 2000000, "coefficients": [0x0001]}]}
        e = tables.vmap20_evaluate(vm, 1000, 1, ("none",))
        # (c1*S + (c2*S*S + 5000)/10000 + c0 + 5)/10 = (200000 + 300 + 100000 + 5)/10
        self.assertEqual(e["entries"][:2], [30030, 500])
        self.assertEqual(e["chains"][0], 30530)                                # entry 0 + linked entry 1
        self.assertEqual(e["entries"][2], 30530)                               # mode 3: the larger of chains 1 and 0
        mid = tables.vmap20_evaluate(vm, 1000, 2, ("none",))                   # fuse version differs: midpoints
        self.assertEqual((mid["evaluates"], mid["entries"][0]), (False, 1000000))
        vm["entries"][1]["link"] = 0
        self.assertIn("refused", tables.vmap20_evaluate(vm, 1000, 1, ("none",)))   # a cycle

    def test_thermal(self):
        th = self.d["thermal"]
        self.assertEqual((th["records"], th["end"]), ([[0x11, 0x1234], [0x22, 0x5678]], "end id 0xfe"))
        a = self.at("0x10")
        self.assertEqual(tables.thermal(self.b[:a + 9], a)["status"], "truncated")
        self.assertEqual(tables.thermal(bytes([0x1f, 4, 3, 1, 1, 0, 0]), 0)["status"], "refused")
        self.assertEqual(tables.thermal(bytes([0x24, 4, 3, 81]), 0)["status"], "refused")

    def test_power_policy(self):
        pp = self.d["power_policy"]
        self.assertEqual(pp["tgp_mw"], {"min": 25000, "rated": 41000, "max": 41000, "class": 1})
        self.assertEqual([e["class"] for e in pp["entries"]], [2, 3, 1])
        a = self.at("0x2c")
        for patch, why in (((9, 0xff), "no TGP"), ((1, 6), "refused"), ((2, 21), "refused"), ((31, 0x0a), "refused")):
            b = bytearray(self.b); b[a + patch[0]] = patch[1]
            s = tables.power_policy(bytes(b), a)
            if why == "no TGP":
                self.assertIsNone(s["tgp_mw"]); self.assertIn("note", s)
            else:
                self.assertEqual(s["status"], "refused", patch)
        b30 = synth.build(pp30=True)
        r = inventory.describe_bytes(b30)
        self.assertEqual((r["decoded"]["power_policy"]["version"], r["decoded"]["power_policy"]["tgp_mw"]["rated"]), (0x30, 41000))
        self.assertEqual(tables.power_policy(bytes([0x10, 0, 0, 0]), 0)["status"], "unsupported")
        self.assertEqual(tables.power_policy(self.b[:a + 31 + 40], a)["status"], "truncated")

    def test_perf_test_spec_and_factory_oc(self):
        self.assertEqual(self.d["perf_test_spec"]["fields_positional"][-1], [13, 1, 52])
        a = self.at("0x44"); b = bytearray(self.b)
        b[a + 1] = 13; self.assertEqual(len(tables.perf_test_spec(bytes(b), a)["fields_positional"]), 7)
        b[a + 1] = 12; self.assertEqual(tables.perf_test_spec(bytes(b), a)["status"], "refused")
        foc = bytes([0x10, 6, 5, 1, 5, 2]) + bytes([1]) + struct.pack("<i", -100000) + bytes([1]) + struct.pack("<I", 3000000) + bytes(5)
        s = tables.factory_oc(foc, 0)
        self.assertEqual((s["section1"], s["section2"]), ([[1, -100000]], [[1, 3000000], [0, 0]]))
        self.assertEqual(tables.factory_oc(bytes([0x20]) + foc[1:], 0)["status"], "unsupported")
        self.assertEqual(self.d["factory_oc"]["status"], "absent")            # 'P' of 104 bytes has no +0x98

class PascalTables(unittest.TestCase):
    """Clocks table, P-state 5.0, vP-state 2.x, Factory OC, VFE, voltage device / rail, power sensors (synth --pascal)."""
    def setUp(self):
        self.b = synth.build(pascal=True); self.r = inventory.describe_bytes(self.b); self.d = self.r["decoded"]

    def at(self, key):
        return self.r["observed"]["P"]["tables"][key]["rel"]

    def test_clock_domains(self):
        cd = self.d["clock_domains"]
        self.assertEqual((cd["status"], cd["header"]["clocks_hal"], cd["hal"]["domain0"], cd["hal"]["mclk_index"]), ("decoded", 2, "GPC2CLK", 2))
        self.assertEqual([e["usage"] for e in cd["entries"]][:3], ["MASTER", "SLAVE", "MASTER"])
        self.assertEqual((cd["entries"][0]["oc_delta_min_mhz"], cd["entries"][0]["oc_delta_max_mhz"]), (-300, 2000))
        self.assertEqual(cd["entries"][2]["domain"], "MCLK"); self.assertIn("clkdom-hal2", cd["evidence"])
        c = bytearray(self.b[synth.CLOCKS:synth.CLOCKS + 0x60])
        self.assertEqual(perf.clock_domains(bytes([0x20]) + bytes(c[1:]), 0)["status"], "unsupported")
        c[4] = 12; self.assertIn("note", perf.clock_domains(bytes(c), 0))                  # clocksHAL outside 0..9
        c[1] = 4; self.assertEqual(perf.clock_domains(bytes(c), 0)["status"], "refused")
        self.assertEqual(perf.clock_domains(bytes(c[:4]), 0)["status"], "truncated")

    def test_pstate50(self):
        ps = self.d["pstate"]
        self.assertEqual((ps["status"], ps["version"], ps["header"]["boot_level"]), ("decoded", 0x50, 7))
        p0 = ps["entries"][1]
        self.assertEqual((p0["level"], p0["p0"], p0["pstate"]), (0x0f, True, 0))
        self.assertEqual({k: p0["clocks"][0][k] for k in ("nominal_mhz", "min_mhz", "max_mhz", "domain")},
                         {"nominal_mhz": 1100, "min_mhz": 300, "max_mhz": 3500, "domain": "GPC2CLK"})
        self.assertEqual((ps["p0"]["gpc_max_khz"], ps["p0"]["mclk_mhz"]), (1750000, 3600))   # GPC2CLK MHz x 500; max(3500, 3600)
        a = self.at("0x00"); b = bytearray(self.b)
        b[a + 1] = 9; self.assertEqual(perf.pstate50(bytes(b), a)["status"], "refused")
        self.assertEqual(perf.pstate50(self.b[:a + 40], a)["status"], "truncated")
        self.assertIn("note", perf.pstate50(self.b, a, None))                              # no Clocks table: domains not named
        self.assertEqual(tables.pstate40(self.b, a)["status"], "unsupported")

    def test_vpstate2x(self):
        vp = self.d["virtual_pstate"]
        self.assertEqual(vp["header"]["indices"], {"rated_tdp": 0, "turbo_boost": 2, "boost": 1, "cuda_max": 1})
        self.assertEqual((vp["vpstate_0x400"]["row"], vp["vpstate_0x400"]["khz"]), (2, 1550000))
        self.assertEqual(vp["entries"][0]["second_field_raw"][0], 0x1234)                   # bits 14..27 kept raw
        a = self.at("0x38"); b = bytearray(self.b)
        b[a + 7] = 1                                                                       # TURBO_BOOST names row 1
        self.assertTrue(perf.vpstate2x(bytes(b), a, self.d["clock_domains"])["semantic"]["turbo_boost"]["valid"])
        b[a + 7] = 9                                                                       # beyond the rows
        self.assertNotIn("vpstate_0x400", perf.vpstate2x(bytes(b), a, self.d["clock_domains"]))
        b = bytearray(self.b); b[a + 16 + 41 * 2] = 0x10                                    # level 0x10 under clocksHAL 2
        self.assertNotIn("vpstate_0x400", perf.vpstate2x(bytes(b), a, self.d["clock_domains"]))
        b = bytearray(self.b); struct.pack_into("<I", b, a + 16 + 41 * 2 + 1, 8000)          # 4000000 kHz: dropped (#786)
        self.assertIn("flag", perf.vpstate2x(bytes(b), a, self.d["clock_domains"])["semantic"]["turbo_boost"])
        b = bytearray(self.b); b[a + 1] = 10
        self.assertEqual(perf.vpstate2x(bytes(b), a)["status"], "refused")
        self.assertEqual(tables.vpstate10(self.b, a)["status"], "unsupported")

    def test_factory_oc_semantics(self):
        s = self.d["factory_oc"]["semantic"]
        self.assertEqual((s["gpc_delta_khz"], s["factory_base_khz"], s["factory_boost_khz"], s["base_minus_delta_khz"]),
                         (200000, 3000000, 3300000, 2800000))
        self.assertEqual((s["section1_domains"], s["mclk_delta_khz"], s["clock"]), ([0, 2], 150000, "GPC2CLK"))
        self.assertTrue(s["flag_is_value_nonzero"])
        foc = tables.factory_oc(bytes([0x10, 6, 5, 2, 5, 2]) + bytes([1]) + struct.pack("<i", 1) + bytes([0]) + struct.pack("<i", 5)
                                + bytes([0]) + bytes(4) + bytes([1]) + struct.pack("<i", 7), 0)
        s = perf.factory_oc_semantics(foc, self.d["clock_domains"])["semantic"]
        self.assertEqual((s["factory_base_khz"], s["mclk_delta_khz"], s["flag_is_value_nonzero"]), (None, None, False))
        foc = tables.factory_oc(bytes([0x10, 6, 5, 2, 5, 0]) + bytes([1]) + struct.pack("<i", 0) + bytes([1]) + struct.pack("<i", 999000), 0)
        self.assertIn("mclk_delta_flag", perf.factory_oc_semantics(foc, self.d["clock_domains"])["semantic"])   # outside -900..900 MHz

    def test_vfe_voltage_device_rail(self):
        vm = self.d["voltage_map"]
        self.assertEqual((vm["version"], vm["variable_types"], vm["equation_type_counts"]), (0x30, [1, 3], {"quadratic": 1, "min/max": 1}))
        self.assertEqual((vm["equations"][0]["next"], vm["equations"][0]["output_type"], vm["equations"][1]["next"]), (1, 2, None))
        a = self.at("0x20"); b = bytearray(self.b); b[a + 7] = 9
        self.assertIn("flag", power.vfe30(bytes(b), a))
        self.assertEqual(power.vfe30(self.b[:a + 60], a)["status"], "truncated")
        vd = self.d["voltage_device"]["entries"]
        self.assertEqual([(e["pwm"], e["operation"], e["min_uv"], e["max_uv"], e["base_uv"], e["offset_scale_uv"]) for e in vd],
                         [(True, "DEFAULT", 400000, 1250000, 400000, 900000), (True, "LPWR_SLEEP", 400000, 1250000, 400000, 900000)])
        self.assertEqual(vd[0]["pwm_frequency_hz"], 500000)
        self.assertEqual(self.d["voltage_rail"]["entries"][0]["boot_uv"], 850000)
        self.assertEqual(self.d["voltage_rail"]["entries"][0]["alt_rel_limit_vfe"], None)
        self.assertEqual(power.voltage_device(bytes([0x10, 4, 20, 1]) + bytes(20), 0)["status"], "refused")
        self.assertEqual(power.voltage_rail(bytes([0x30, 5, 11, 1]) + bytes(20), 0)["status"], "unsupported")

    def test_power_policy_3x_class(self):
        # _nv013040rm: class = byte 0x42 of the entry << 4 | byte 0 & 0xf, for entries of 0x43 bytes and more
        def table(entry_size, classes, index=0):
            head = bytearray(0x22)
            head[:4] = bytes((0x30, len(head), entry_size, len(classes)))
            head[0x0a] = index
            for low, high in classes:
                entry = bytearray(entry_size)
                entry[0] = 0x30 | low                      # the high nibble of byte 0 is not part of the class
                entry[2:14] = struct.pack("<3I", 1, 2, 3)
                if entry_size > 0x42:
                    entry[0x42] = high
                head += entry
            return bytes(head)
        rows = [(1, 0), (0, 0), (7, 0), (0, 1), (3, 1)]     # 1, 0, 7, 0x10, 0x13
        s = tables.power_policy(table(0x43, rows), 0)
        self.assertEqual([(e["class"], e["skipped_by_stock"]) for e in s["entries"]],
                         [(1, False), (0, True), (7, True), (0x10, False), (0x13, False)])
        self.assertEqual(s["tgp_mw"], {"min": 1, "rated": 2, "max": 3, "class": 1})
        for size in (46, 54, 0x42):                         # no byte 0x42: the low nibble alone
            s = tables.power_policy(table(size, rows[:3] + [(3, 0)]), 0)
            self.assertEqual([(e["class"], e["skipped_by_stock"]) for e in s["entries"]],
                             [(1, False), (0, True), (7, True), (3, False)])
        for bad in ((0xb, 0), (7, 1), (4, 1), (0, 2)):      # 0xb, 0x17, 0x14, 0x20: stock rejects the whole table
            self.assertEqual(tables.power_policy(table(0x43, [(1, 0), bad]), 0)["status"], "refused", bad)
        s = tables.power_policy(table(46, [(1, 0), (0, 0)], index=1), 0)   # the board limit entry is one that stock skips
        self.assertIsNone(s["tgp_mw"])
        self.assertIn("stock skips", s["note"])
        self.assertIn("stock skips", limits.limits({"power_policy": s}, generation="Pascal")["power_note"])

    def test_power_sensors_and_ina3221(self):
        e = self.d["power_sensors"]["entries"]
        self.assertEqual((e[0]["class"], e[0]["shunt_fx8_8"], e[0]["shunt_mohm"], e[0]["config"]), (1, True, [5.0, 5.0, 2.0], 0x7127))
        dev = e[0]["device"]
        self.assertEqual((dev["type_name"], dev["address_7bit"], dev["logical_port"], dev["port"]["i2c"]), ("INA3221", 0x40, 2, 2))
        self.assertNotIn("device", e[1])                                                   # class 2: no I2C device
        self.assertIn("ina3221", self.d["power_sensors"]["evidence"])
        a = self.at("0x28"); b = bytearray(self.b); b[a + 8 + 2] = 0                       # integer mOhm: 0x500 = 1280 mOhm
        self.assertIn("flag", power.power_sensors(bytes(b), a, 0)["entries"][0])
        b = bytearray(self.b); b[synth.CCB + 4] = 0x0f                                     # primary port "none"
        self.assertIsNone(power.power_sensors(bytes(b), a, 0)["entries"][0]["device"]["logical_port"])
        b = bytearray(self.b); struct.pack_into("<H", b, synth.DCB + 0x12, 0)
        self.assertEqual(power.power_sensors(bytes(b), a, 0)["entries"][0]["device"], "no I2C devices table")
        self.assertEqual(power.power_sensors(bytes([0x10, 4, 11, 0]), 0)["status"], "unsupported")
        self.assertEqual(power.power_sensors(bytes([0x20, 8, 12, 1]) + bytes(20), 0)["status"], "refused")

    def test_summary_and_select_fields(self):
        s = views.summary(self.r)
        self.assertEqual((s["clocks_hal"], s["p0_gpc_max_khz"], s["vpstate_0x400_khz"], s["foc_mclk_delta_khz"]), (2, 1750000, 1550000, 150000))
        self.assertEqual((s["power_monitors"], s["shunts_mohm"], s["voltage_devices"], s["rail_boot_uv"]),
                         ("INA3221@0x40/port2", "5/5/2", "DEFAULT:0+LPWR_SLEEP:0", "850000"))
        self.assertIsNone(s["structure_note"])

    def test_structure_note_for_a_foreign_device_id(self):
        b = bytearray(synth.build())                                                       # Maxwell tables under a Pascal id
        struct.pack_into("<H", b, 0x60 + 6, 0x1c82); synth.fix_checksum(b)
        r = inventory.describe_bytes(bytes(b))
        self.assertEqual(r["inferred"]["family"], "GP107"); self.assertIn("0x40", r["inferred"]["structure_note"])

class MaxwellPowerTables(unittest.TestCase):
    """Voltage Device Table 5.0, Power Sensors, Boost 0x11 and CSTEP 0x10 (synth --power)."""
    def setUp(self):
        self.b = synth.build(power=True); self.r = inventory.describe_bytes(self.b); self.d = self.r["decoded"]

    def test_vdt50(self):
        v = self.d["voltage"]
        self.assertEqual(v["fields"], {"mode": 3, "pwm": True, "pwm_frequency_hz": 1000000, "min_uv": 600000, "max_uv": 1200000,
                                       "base_uv": 600000, "offset_scale_uv": 500000, "pwm_duty_step": 1})
        self.assertEqual(v["unknown"][3], [21, 1, 1])                                      # byte 21 stays raw
        self.assertEqual([power.vid_pwm_uv(v["fields"], 100, d) for d in (0, 50, 100, 101)], [600000, 850000, 1100000, None])
        self.assertIsNone(power.vid_pwm_uv(v["fields"], 0, 0))
        neg = dict(v["fields"], base_uv=1100000, offset_scale_uv=power.s22(-500000 & 0x3fffff))
        self.assertEqual(neg["offset_scale_uv"], -500000)
        self.assertEqual(power.vid_pwm_uv(neg, 100, 40), 800000)                           # duty counted from the period
        a = self.r["observed"]["P"]["tables"]["0x0c"]["rel"]; b = bytearray(self.b)
        b[a + 4] = 0x02                                                                    # GPIO mode: decoded (envytools)
        g = power.vdt50(bytes(b), a)
        self.assertEqual((g["status"], g["fields"]["pwm"], g["nvdriver_1416"]), ("decoded", False, "refused: mode is not PWM (3)"))
        b[a + 4] = 0x01
        self.assertEqual(power.vdt50(bytes(b), a)["status"], "refused")
        b[a + 1] = 25; self.assertEqual(power.vdt50(bytes(b), a)["status"], "refused")
        self.assertEqual(power.vdt50(self.b[:a + 20], a)["status"], "truncated")
        self.assertEqual(power.vdt50(bytes([0x40, 29]), 0)["status"], "unsupported")

    def test_boost_cstep_sensors(self):
        bo = self.d["boost"]
        self.assertEqual([(r["level"], r["domain_index"], r["min_mhz"], r["max_mhz"]) for r in bo["rows"]], [(7, 0, 300, 900), (15, 0, 300, 2400)])
        self.assertEqual(bo["rows"][1]["sub_entries"][0], {"domain": 4, "percent": 90, "min_mhz": 1000, "max_mhz": 2400})
        cs = self.d["cstep"]
        self.assertEqual([(x["level"], x["first_entry"], x["last_entry"]) for x in cs["index"]], [(7, 0, 0), (15, 1, 3)])
        self.assertEqual([(x["mhz"], x["voltage_map_entry"]) for x in cs["entries"]], [(900, 10), (1000, 11), (1100, 12)])
        self.assertEqual(perf.boost(bytes([0x10, 6]), 0)["status"], "unsupported")
        self.assertEqual(perf.cstep(bytes([0x10, 7, 8, 2, 5, 200]) + bytes(20), 0)["status"], "truncated")
        self.assertEqual(perf.cstep(bytes([0x10, 7, 3, 2, 5, 1, 0]) + bytes(20), 0)["status"], "refused")
        ps = self.d["power_sensors"]["entries"]
        self.assertEqual([(e["class"], e.get("sensor_type_index"), e.get("skipped_by_stock")) for e in ps], [(2, 5, None), (0, None, True)])
        s = views.summary(self.r)
        self.assertEqual((s["vdt50_pwm_hz"], s["boost_p0_max_mhz"], s["cstep_entries"], s["power_sensor_classes"]), (1000000, 2400, 3, "2"))
        self.assertIsNone(s["shunts_mohm"])

class KeplerTables(unittest.TestCase):
    """Kepler-shaped image (synth --kepler): table shapes, VID GPIO levels, R470 evidence and notes."""
    def setUp(self):
        self.b = synth.build(kepler=True); self.r = inventory.describe_bytes(self.b); self.d = self.r["decoded"]

    def test_identity_and_shapes(self):
        inf = self.r["inferred"]
        self.assertEqual((inf["family"], inf["generation"]), ("GK104", "Kepler"))
        self.assertIn("arch 0x0e impl 0x4", inf["nvdriver_boot42"]); self.assertNotIn("structure_note", inf)
        self.assertEqual(self.r["observed"]["P"]["size"], 100)
        ps = self.d["pstate"]
        self.assertEqual((ps["header"]["header_size"], ps["header"]["base_entry_size"]), (30, 25))
        self.assertEqual([e["pstate_id"] for e in ps["entries"]], [0x07, 0x0f])
        self.assertEqual(ps["p0_memory_clock_mhz"], 3000)                                # domain 3: envytools memclk
        self.assertIn("pstate40-kepler", ps["evidence"])
        vp = self.d["virtual_pstate"]
        self.assertEqual((vp["header"]["header_size"], vp["vpstate_0x400"]["row"]), (0x16, 1))
        self.assertEqual(self.d["perf_test_spec"]["header_size"], 13)
        self.assertEqual(self.d["power_sensors"]["header"]["header_size"], 4)

    def test_vid_gpio_levels(self):
        v = self.d["voltage"]
        self.assertEqual(v["fields"], {"mode": 2, "pwm": False, "gpio_vid_mask": 0x0f, "min_uv": 850000, "max_uv": 1150000,
                                       "base_uv": 1150000, "step_uv": -25000})
        self.assertEqual((v["vid_levels"][0], v["vid_levels"][-1], len(v["vid_levels"])), ([0, 1150000], [12, 850000], 13))
        self.assertIn("vdt50-gpio", v["evidence"])

    def test_vid_gpio_entries_mode_0(self):
        t = bytearray([0x50, 27, 4, 3, 0x00, 0x03, 0x07]) + bytes(20)
        for uv, vid in ((900000, 0), (950000, 1), (1000000, 2)):
            t += struct.pack("<I", uv | (vid << 7) << 16 | 1 << 21)
        v = power.vdt50(bytes(t), 0)
        self.assertEqual((v["status"], v["fields"]["gpio_vid_mask"]), ("decoded", 7))
        self.assertEqual([(e["uv"], e["vid"], e["unknown"][0][2]) for e in v["entries"]], [(900000, 0, 1), (950000, 1, 1), (1000000, 2, 1)])
        self.assertEqual(power.vdt50(bytes(t[:35]), 0)["status"], "truncated")
        b = bytearray(self.b); a = self.r["observed"]["P"]["tables"]["0x0c"]["rel"]; b[a:a + len(t)] = t
        r = inventory.describe_bytes(bytes(b))                                             # summary of a mode-0 table
        self.assertEqual((r["decoded"]["voltage"]["fields"]["mode"], views.summary(r)["vdt50_min_max_uv"]), (0, None))
        t[4] = 0x01                                                                        # mode 1: not decoded
        self.assertEqual(power.vdt50(bytes(t), 0)["status"], "refused")

    def test_r470_evidence_and_notes(self):
        ev = {k: s["evidence"] for k, s in self.d.items() if k != "bit" and s.get("status") != "absent"}
        for name, key in (("voltage_map", "r470-vmap20"), ("thermal", "r470-thermal"), ("perf_test_spec", "r470-pts"),
                          ("boost", "r470-boost"), ("cstep", "r470-cstep"), ("voltage", "r470-vdt50"), ("power_policy", "r470-pp20")):
            self.assertIn(key, ev[name], name); self.assertNotIn("r470_note", self.d[name])
        for name, key in (("pstate", "r470-pstate40"), ("virtual_pstate", "r470-vp10"), ("power_sensors", "r470-psens20")):
            self.assertIn(key, ev[name], name); self.assertNotIn("r470_note", self.d[name], name)   # 0.5.0: R470 readers
        self.assertNotIn("r470_note", self.d["display"])
        m = inventory.describe_bytes(synth.build(power=True))["decoded"]                  # no R470 tags on Maxwell
        self.assertFalse(any(k.startswith("r470") for s in m.values() if isinstance(s, dict) for k in s.get("evidence", [])))
        self.assertFalse(any("r470_note" in s for s in m.values() if isinstance(s, dict)))

    def test_profile_prints_r470_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = put(os.path.join(tmp, "k.rom"), self.b)
            p = profile.build(path)
            keys = {c["key"] for c in p["citations"]}
            self.assertTrue({"r470-vmap20", "r470-psens20", "vdt50-gpio"} <= keys)
            self.assertIn("stock-derived (R470)", "\n".join(profile.text(p)))

class MalformedInput(unittest.TestCase):
    """Truncations and byte mutations of every synthetic variant: every one becomes a record, nothing raises."""
    VARIANTS = ({}, {"power": True}, {"pascal": True, "nvgi": True}, {"full": True, "nvgi": True}, {"pp30": True, "ccb41": True},
                {"kepler": True, "nvgi": True})

    def check(self, b):
        r = inventory.describe_bytes(b)
        views.flatten(r.get("decoded", {})); views.summary(r)
        return r

    def test_truncations(self):
        for kw in self.VARIANTS:
            b = synth.build(**kw)
            for n in list(range(0, len(b), 61)) + [len(b) - 1]:
                with self.subTest(variant=kw, length=n):
                    self.check(b[:n])

    def test_mutations(self):
        rnd = random.Random(20261214)
        for kw in self.VARIANTS:
            base = synth.build(**kw)
            for _ in range(150):
                b = bytearray(base)
                for _ in range(rnd.choice((1, 4, 16))):
                    b[rnd.randrange(len(b))] = rnd.choice((0, 0xff, rnd.randrange(256)))
                with self.subTest(variant=kw):
                    self.check(bytes(b))

    def test_profile_text_of_every_variant(self):
        with tempfile.TemporaryDirectory() as tmp:
            for kw in self.VARIANTS:
                path = os.path.join(tmp, "v.rom")
                put(path, synth.build(**kw))
                p = profile.build(path, (1500, 1, ("none",)))
                self.assertIn("citations", p); self.assertTrue(profile.text(p))

class Display(unittest.TestCase):
    def test_dcb_ccb40_connectors(self):
        d = display.dcb(synth.build(), 0)
        self.assertEqual([(o["type_name"], o["i2c"], o["connector"], o["or_mask"]) for o in d["outputs"]],
                         [("TMDS", 0, 0, 1), ("DP", 1, 1, 2)])
        self.assertEqual(d["ccb"]["ports"], {"0": {"i2c": 0, "aux": None, "speed_code": 2, "speed_khz": 200, "access": 5},
                                             "1": {"i2c": None, "aux": 1, "access": 6}})
        self.assertEqual([o["connector_type"] for o in d["outputs"]], [0x30, 0x46])
        self.assertEqual(d["outputs"][1]["hotplug_mask"], 2)
        self.assertEqual(d["output_ports"], [{"index": 0, "type_name": "TMDS", "i2c": 0, "aux": None},
                                             {"index": 1, "type_name": "DP", "i2c": None, "aux": 1}])
        self.assertIn("ccb40", d["evidence"])

    def test_ccb_entry_rules(self):
        self.assertEqual(display.ccb_entry(0x40, 0x05000588)["i2c"], 8)        # port 3:0, speed 7:4, bit 8 ignored
        self.assertEqual(display.ccb_entry(0x30, 0x05000080)["speed_code"], 8)
        self.assertEqual(display.ccb_entry(0x40, 0x80000003), {"i2c": None, "aux": None, "access": 0x80, "unused": False})
        self.assertTrue(display.ccb_entry(0x41, 0x3ff)["unused"])
        self.assertEqual(display.ccb_entry(0x41, 0x2 | 0x3 << 5 | 4 << 28), {"i2c": 2, "aux": 3, "speed_code": 4, "speed_khz": 800, "unused": False})
        d = display.dcb(synth.build(ccb41=True), 0)
        self.assertEqual((d["ccb"]["version"], d["ccb"]["ports"]["1"]), (0x41, {"i2c": None, "aux": 1}))
        self.assertIn("ccb41", d["evidence"])

    def test_dcb_refusals(self):
        base = bytearray(synth.build())
        for patch, status in (((0x800, 0x30), "unsupported"), ((0x806, 0), "refused"), ((0x803, 6), "refused"), ((0x801, 22), "refused")):
            b = bytearray(base); b[patch[0]] = patch[1]
            self.assertEqual(display.dcb(bytes(b), 0)["status"], status, patch)
        b = bytearray(base); struct.pack_into("<I", b, 0x800 + 27, 0x01000308)  # type 8
        d = display.dcb(bytes(b), 0)
        self.assertEqual(d["outputs"][0]["type_name"], "WFD"); self.assertIn("dcb-wfd", d["evidence"])
        self.assertEqual(display.dcb(bytes(base[:0x800 + 27 + 4]), 0)["status"], "truncated")

class Commands(Tmp):
    def test_new_subcommand_help(self):
        for command in ("pstate40-domains", "program-census"):
            for option in ("--help", "-h"):
                with self.subTest(command=command, option=option):
                    done = run(command, option)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertIn("usage:", done.stdout.lower())

    def inventory(self, *paths):
        inv = self.path("inv.json")
        done = run("inventory", inv, *paths); self.assertEqual(done.returncode, 0, done.stderr)
        with open(inv) as stream:
            return inv, json.load(stream)["records"]

    def test_population_and_pairwise_commands(self):
        body = bytearray(synth.build()); body[0x404] ^= 0x01; checksum(body)      # voltage-map header byte 4
        other = put(self.path("other.rom"), bytes(body))
        inv, recs = self.inventory(self.rom, other)
        out = self.path("pop")
        done = run("population", inv, out, "--no-figure"); self.assertEqual(done.returncode, 0, done.stderr)
        with open(os.path.join(out, "tables.tsv")) as stream:
            rows = stream.read().splitlines()
        self.assertEqual(len(rows), 1 + 2 * 6)
        head = rows[0].split("\t"); vm = [dict(zip(head, r.split("\t"))) for r in rows[1:] if "\t0x20\t" in r]
        self.assertEqual({r["sized_bytes"] for r in vm}, {"167"})
        self.assertEqual({r["extent_bytes"] for r in vm}, {"167"})
        self.assertEqual(len({r["sized_sha256"] for r in vm}), 2)
        pts = [dict(zip(head, r.split("\t"))) for r in rows[1:] if "\t0x44\t" in r]
        self.assertEqual({r["sized_bytes"] for r in pts}, {""})
        with open(os.path.join(out, "distributions.tsv")) as stream:
            dist = [l.split("\t") for l in stream.read().splitlines()[1:]]
        self.assertIn(["GM107", "2", "tgp_rated_mw", "41000", "2"], dist)
        self.assertIn(["GM107", "2", "ccb_ports", "0:i2c0 1:aux1", "2"], dist)
        done = run("pairwise", inv, recs[0]["sha256"], recs[1]["sha256"]); self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("P+0x20 VOLT MAPPING: 1 of 167 bytes differ", done.stdout)
        self.assertIn("P+0x10 THERMAL: identical", done.stdout)
        self.assertRegex(done.stdout, r"voltage_map \(decoded\): 1 of \d+ fields differ\n    header.byte4: [01] \| [01]")
        self.assertRegex(done.stdout, r"thermal \(decoded\): identical")

    def test_a_moved_table_is_a_position_difference(self):
        body = bytearray(synth.build())
        a = struct.unpack_from("<I", body, synth.P + 0x44)[0]
        body[0x700:0x70e] = body[a:a + 14]; struct.pack_into("<I", body, synth.P + 0x44, 0x700); checksum(body)
        inv, recs = self.inventory(self.rom, put(self.path("moved.rom"), bytes(body)))
        done = run("pairwise", inv, recs[0]["sha256"], recs[1]["sha256"])
        self.assertIn("perf_test_spec (decoded): 0 of", done.stdout)
        self.assertIn("1 position fields differ", done.stdout)

    def test_identity_is_the_full_hash(self):
        """Two files that differ in one byte are two images; a key that matches both is refused."""
        body = bytearray(synth.build()); body[0x700] ^= 1
        twin = put(self.path("twin.rom"), bytes(body))
        copy = put(self.path("copy.rom"), synth.build())
        inv, recs = self.inventory(self.rom, twin, copy)
        self.assertEqual(len({r["sha256"] for r in recs}), 2)
        self.assertEqual(len(corpuslib.unique(recs)), 2)                       # copies count once
        h = sorted({r["sha256"] for r in recs})
        common = os.path.commonprefix(h)
        done = run("pairwise", inv, common, h[1])
        self.assertNotEqual(done.returncode, 0); self.assertIn("2 images", done.stderr)
        self.assertEqual(run("pairwise", inv, h[0], h[1]).returncode, 0)
        with open(self.rom, "ab") as stream:                                   # the file changed after the inventory
            stream.write(b"\0")
        rec = next(r for r in recs if r["path"] == self.rom)
        with self.assertRaises(ValueError):
            corpuslib._cache.clear(); corpuslib.file_bytes(rec)

    def test_profile_command(self):
        js = self.path("p.json")
        done = run("profile", self.rom, "--json", js, "--voltage-eval", "1500:1:none")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("TGP limits (mW): {'min': 25000", done.stdout)
        self.assertIn("not decoded:", done.stdout)
        with open(js) as stream:
            p = json.load(stream)
        self.assertEqual(p["identity"]["sha256"], inventory.sha(synth.build()))
        self.assertEqual(p["identity"]["bios_version"], "12.34.56.78.9A")
        self.assertIn("pp20", {c["key"] for c in p["citations"]})
        self.assertEqual(p["voltage_map_evaluation"]["inputs"]["fuse_speedo"], 1500)
        self.assertEqual(run("profile").returncode, 2)
        noise = put(self.path("noise.bin"), bytes(range(256)))
        self.assertIn("no NVIDIA PCI ROM image", run("profile", noise).stdout)

class CorpusTooling(Tmp):
    """Incremental inventory, coverage, duplicates, provenance and select (synthetic files and manifests)."""
    def corpus(self):
        a = self.rom
        b = put(self.path("pascal.rom"), synth.build(pascal=True, nvgi=True))
        c = put(self.path("copy.rom"), synth.build())                       # duplicate of a
        d = put(self.path("wrapped.rom"), b"\0" * 0x200 + synth.build())    # wrapper variant of a
        e = put(self.path("pp30.rom"), synth.build(pp30=True))
        return [a, b, c, d, e]

    def inv(self, out, *args):
        done = run("inventory", out, *args); self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def synthetic_identity_conflict(self):
        path = put(self.path("identity-conflict.rom"), synth.build(pascal=True))
        record = inventory.describe(path)
        record["inferred"].update(family="GP107", generation="Pascal")
        record["file_kind"] = "image-at-0"
        record["images"][0].update(rel=0, length=0xf000, code_type=0, complete=True)
        record["bit"]["checksum_valid"] = True
        p = next(t for t in record["bit"]["tokens"] if t["id"] == "P")
        p.update(version=2, size=0x30)
        record["decoded"]["pstate"].update(version=0x40, status="decoded")
        observed_tables = record["observed"].setdefault("P", {"tables": {}}).setdefault("tables", {})
        observed_tables["0x00"].update(version=0x40)
        return record

    def test_update_reuses_records_and_matches_a_fresh_run(self):
        files = self.corpus()
        lst = self.path("list.txt")
        with open(lst, "w") as stream:
            stream.write("\n".join(files[:3]) + "\n" + self.path("gone.rom") + "\n")
        inc = self.path("inc.json")
        self.inv(inc, "--files-from", lst)
        with open(inc) as stream:
            self.assertEqual(len(json.load(stream)["records"]), 3)            # the missing path is skipped
        out = self.inv(inc, *files, "--update")
        self.assertIn("reused 3 by path/size/mtime, 0 by SHA-256, read 2", out)
        os.utime(files[2], ns=(1, 1))                                        # copy.rom: new mtime, same content
        out = self.inv(inc, *files, "--update")
        self.assertIn("reused 4 by path/size/mtime, 1 by SHA-256, read 0", out)
        fresh = self.path("fresh.json"); self.inv(fresh, *files)
        with open(inc, "rb") as x, open(fresh, "rb") as y:
            self.assertEqual(x.read(), y.read())                             # same output as a fresh run
        # Older schema-2 files under the same tool version lack new derived fields.
        with open(inc) as stream:
            old = json.load(stream)
        for record in old["records"]: record.pop("identity_conflict", None)
        with open(inc, "w") as stream: json.dump(old, stream)
        self.inv(inc, *files, "--update")
        with open(inc, "rb") as x, open(fresh, "rb") as y:
            self.assertEqual(x.read(), y.read())                             # derived identity is refreshed on reuse
        body = bytearray(synth.build()); body[0x700] ^= 1                    # a changed file is read again
        put(files[0], bytes(body)); os.utime(files[0], ns=(2, 2))
        self.assertIn("read 1", self.inv(inc, *files, "--update"))
        with open(inc) as stream:
            data = json.load(stream)
        data["tool"] = "vbios-lab 0.0.0"
        with open(inc, "w") as stream:
            json.dump(data, stream)
        self.assertIn("read 5", self.inv(inc, *files, "--update"))          # another tool version: no reuse

    def manifest(self, files):
        m = self.path("collection.tsv")
        h = [inventory.describe(p)["sha256"] for p in files]
        rows = ["path\tsha256\tsource_url\tlisted_model\tlisted_bios_version\tchip\tstatus",
                f"{os.path.basename(files[0])}\t{h[0]}\thttps://example.invalid/a\tGTX 750 Ti\t12.34.56.78.9A\tGM107",
                f"{files[1]}\t{h[1]}\thttps://example.invalid/b\tGTX 1050 Ti\t12.34.56.78.9B\tGP104",
                f"{self.path('gone.rom')}\t{'0' * 64}\thttps://other.invalid/c\tx\t-\t",
                f"{files[4]}\t{'1' * 64}\t-\tGP102 board\t\t",
                f"{files[1]}\t{h[1]}\t-\tlaptop\t1.23\t",
                f"never.rom\t-\thttps://example.invalid/d\tx\t\t\tfailed"]
        with open(m, "w") as stream:
            stream.write("\n".join(rows) + "\n")
        bad = put(self.path("noheader.tsv"), b"N551JK\tok\thttps://example.invalid\n")
        return m, bad

    def test_coverage_duplicates_and_sources(self):
        files = self.corpus(); inv = self.path("inv.json"); self.inv(inv, *files)
        m, bad = self.manifest(files)
        out = self.path("cov")
        done = run("coverage", inv, "--manifest", m, "--manifest", bad, "--out", out)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("manifest refused", done.stdout)
        with open(os.path.join(out, "coverage.tsv")) as stream:
            rows = {(r[0], r[1]): (int(r[2]), int(r[3])) for r in (l.split("\t") for l in stream.read().splitlines()[1:])}
        self.assertEqual(rows[("total", "all")], (4, 3))                     # 4 distinct files, 3 first images
        self.assertEqual(rows[("generation", "Pascal")], (1, 1))
        self.assertEqual(rows[("board", "10de:1c82 4321:abcd")], (1, 1))
        self.assertEqual(rows[("source", "example.invalid")], (2, 2))       # a (and its copy, by SHA-256) and b
        self.assertEqual(rows[("table", "Maxwell1/power_policy 0x30 decoded")], (1, 1))
        with open(os.path.join(out, "duplicates.tsv")) as stream:
            kinds = [l.split("\t")[0] for l in stream.read().splitlines()[1:]]
        self.assertEqual((kinds.count("duplicate"), kinds.count("wrapper-variant")), (2, 2))

    def test_coverage_exclusion_is_visible_and_explicitly_reversible(self):
        clean = inventory.describe(self.rom)
        conflict = self.synthetic_identity_conflict()
        inv = self.path("conflicts.json")
        with open(inv, "w") as stream:
            json.dump({"schema": inventory.SCHEMA, "tool": inventory.TOOL, "records": [clean, conflict]}, stream)
        out = self.path("cov-conflicts")
        done = run("coverage", inv, "--out", out)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("excluded 1", done.stdout)
        with open(os.path.join(out, "coverage.tsv")) as stream:
            rows = [line.split("\t") for line in stream.read().splitlines()[1:]]
        self.assertIn(["identity_conflicts", "excluded_by_default", "1", "1"], rows)
        included = run("coverage", inv, "--include-identity-conflicts")
        self.assertEqual(included.returncode, 0, included.stderr)
        self.assertIn("included 1", included.stdout)
        self.assertIn("Pascal", included.stdout)

    def test_population_summary_records_default_exclusion_and_opt_in(self):
        clean = inventory.describe(self.rom)
        conflict = self.synthetic_identity_conflict()
        inv = self.path("population-conflicts.json")
        with open(inv, "w") as stream:
            json.dump({"schema": inventory.SCHEMA, "tool": inventory.TOOL, "records": [clean, conflict]}, stream)
        out = self.path("population-default")
        done = run("population", inv, out, "--no-figure")
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(os.path.join(out, "summary.json")) as stream: summary = json.load(stream)
        self.assertEqual((summary["indexed_images"], summary["images_counted"], summary["identity_conflicts_excluded"]), (2, 1, 1))
        include = self.path("population-include")
        done = run("population", inv, include, "--include-identity-conflicts", "--no-figure")
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(os.path.join(include, "summary.json")) as stream: summary = json.load(stream)
        self.assertEqual((summary["images_counted"], summary["identity_conflicts_included"]), (2, 1))
        with open(os.path.join(include, "roms.tsv")) as stream:
            rows = [line.split("\t") for line in stream.read().splitlines()]
        self.assertIn("identity_conflict", rows[0])
        self.assertEqual(sum(row[rows[0].index("identity_conflict")] == "True" for row in rows[1:]), 1)

    def test_provenance(self):
        files = self.corpus(); inv = self.path("inv.json"); self.inv(inv, *files)
        m, _ = self.manifest(files)
        done = run("provenance", inv, "--manifest", m); self.assertEqual(done.returncode, 0, done.stderr)
        got = {l.split(":")[0]: int(l.split(":")[1]) for l in done.stdout.splitlines() if not l.startswith(" ") and ":" in l
               and l.split(":")[1].strip().isdigit()}
        self.assertEqual(got, {"identity-conflict": 0, "no-provenance": 1, "missing": 1, "failed-rows": 1, "sha256-mismatch": 1, "bios-version": 1,
                               "bios-version-not-comparable": 1, "chip": 2})
        self.assertIn("listed GP104, catalogue GP107", done.stdout)
        self.assertIn("listed GP102, catalogue GM107", done.stdout)          # the model names a chip

    def test_select(self):
        files = self.corpus(); inv = self.path("inv.json"); self.inv(inv, *files)
        def sel(*conds):
            done = run("select", inv, *conds); self.assertEqual(done.returncode, 0, done.stderr)
            return [l.split("\t")[1] for l in done.stdout.splitlines()]
        self.assertEqual([os.path.basename(p) for p in sel("chip=GP107")], ["pascal.rom"])
        self.assertEqual(len(sel("chip", "in", "GM107,GP107")), 4)
        self.assertEqual(len(sel("generation=Maxwell1", "power_policy_version>=0x30")), 1)
        self.assertEqual(len(sel("version:power_policy=0x20", "has:voltage_map")), 2)
        self.assertEqual(len(sel("has:factory_oc", "subsystem.location=npde+0x10")), 1)
        self.assertEqual(len(sel("!has:factory_oc")), 3)
        self.assertEqual(len(sel("p0_gpc_max_khz>=1000000", "power_monitors~INA3221")), 1)
        self.assertEqual(len(sel("decoded.pstate.header.entry_count=2", "file_kind~prefix")), 1)
        self.assertEqual(sel("tgp_rated_mw>99999999"), [])
        self.assertEqual(sel("no_such_field=1"), [])
        self.assertEqual(sorted(sel("chip=GM107")), sorted(sel("chip~gm1")))
        self.assertEqual(run("select", inv, "(chip").returncode, 1)
        import selection
        with self.assertRaises(SystemExit):
            selection.parse(["__import__('os')"])
        for text in ("nan", "NaN", "inf", "-inf", "1e999"):  # Python reads these as numbers
            with self.assertRaises(SystemExit, msg=text):
                selection.parse(["size>=" + text])
            self.assertFalse(selection.compare(5, "<=", text), text)
        self.assertTrue(selection.compare(5, "<=", "5.5"))

class Identity(unittest.TestCase):
    """Chip from the device catalogue (no numeric ranges); version-aware subsystem location."""
    def test_catalogue_ids_fixed_in_0_3_0(self):
        for dev, chip, gen in ((0x137a, "GM108", "Maxwell1"), (0x137b, "GM108", "Maxwell1"), (0x1617, "GM204", "Maxwell2"),
                               (0x1d81, "GV100", "Volta"), (0x1db1, "GV100", "Volta"), (0x1db4, "GV100", "Volta"),
                               (0x1db5, "GV100", "Volta"), (0x1db6, "GV100", "Volta"), (0x1dba, "GV100", "Volta"),
                               (0x1b06, "GP102", "Pascal"), (0x1b80, "GP104", "Pascal"), (0x1c03, "GP106", "Pascal"),
                               (0x1be0, "GP104", "Pascal"), (0x100a, "GK110", "Kepler"), (0x1380, "GM107", "Maxwell1")):
            e = catalogue.lookup(dev)
            self.assertEqual((e["chip"], e["generation"]), (chip, gen), hex(dev))
        self.assertEqual(catalogue.lookup(0x1dba)["label"], "GV100GL")
        self.assertEqual(catalogue.lookup(0x1380)["boot42"], "arch 0x11 impl 0x7")

    def test_catalogue_apple_firmware_ids(self):
        for dev, chip, gen in ((0x0407, "G84", "Tesla"), (0x0647, "G96", "Tesla"), (0x0863, "C79", "Tesla"),
                               (0x0869, "MCP7A", "Tesla"), (0x08a0, "MCP89", "Tesla"), (0x0a29, "GT216", "Tesla"),
                               (0x0df2, "GF108", "Fermi")):
            e = catalogue.lookup(dev)
            self.assertEqual((e["chip"], e["generation"]), (chip, gen), hex(dev))
        self.assertFalse(0x08b1 in catalogue.CATALOGUE)                  # not in pci.ids 2025.06.09: stays unknown

    def test_unlisted_ids_are_unknown_not_guessed(self):
        for dev in (0x1383, 0x13b5, 0x1d7f, 0x1db9, 0xffff):         # inside the old numeric ranges, not in pci.ids
            self.assertFalse(dev in catalogue.CATALOGUE, hex(dev))
            self.assertEqual(inventory.family(dev), "unknown", hex(dev))
            self.assertIsNone(catalogue.lookup(dev)["generation"])

    def test_catalogue_rows_parse(self):
        self.assertEqual(catalogue.parse("1234 GM999GLM Invented Board / Other\n\n"), {0x1234: ("GM999GLM", "Invented Board / Other")})
        self.assertEqual([catalogue.chip_of(x) for x in ("GK110B", "GP104BM", "TU117GLM", "G92", "C79", "MCP7A",
                                                                  "MCP89", "nForce")],
                         ["GK110", "GP104", "TU117", "G92", "C79", "MCP7A", "MCP89", None])

    def test_record_identity(self):
        r = inventory.describe_bytes(synth.build())
        self.assertEqual((r["inferred"]["family"], r["inferred"]["generation"], r["inferred"]["pci_ids_name"]),
                         ("GM107", "Maxwell1", "GeForce GTX 750 Ti"))
        self.assertEqual(r["subsystem"], {"value": "1234:5678", "location": "image+0x54", "evidence": ["subsystem-0x54"]})

    def test_pascal_subsystem_is_in_the_npde(self):
        b = synth.build(pascal=True, nvgi=True)
        r = inventory.describe_bytes(b)
        self.assertEqual((r["device"], r["inferred"]["family"], r["subsystem_at_0x54"]), ("10de:1c82", "GP107", "4d50:4449"))
        s = r["subsystem"]
        self.assertEqual((s["value"], s["location"], s["ifr_header"], s["agrees_with_ifr_header"]),
                         ("4321:abcd", "npde+0x10", "4321:abcd", True))
        self.assertEqual(views.summary(r)["subsystem"], "4321:abcd")

    def test_subsystem_unknown_with_reason(self):
        b = bytearray(synth.build(pascal=True)); npde = inventory.describe_bytes(bytes(b))["images"][0]["npde"]["offset"]
        b[npde + 0x10:npde + 0x14] = bytes(4)                               # NPDE dword 0 and "PMID" at +0x54
        s = inventory.describe_bytes(bytes(b))["subsystem"]
        self.assertIsNone(s["value"]); self.assertIn("PMID", s["reason"])
        b[0x54:0x58] = bytes(4); b[npde + 6] = 0x0c                         # short NPDE, 0000:0000 at +0x54
        s = inventory.describe_bytes(bytes(b))["subsystem"]
        self.assertEqual(s["reason"], "image+0x54 reads 0000:0000; no NPDE of 0x14 bytes or more")
        b[0x54:0x58] = struct.pack("<HH", 0x1111, 0x2222)                   # a short NPDE: +0x54 is used
        self.assertEqual(inventory.describe_bytes(bytes(b))["subsystem"]["location"], "image+0x54")
        cut = synth.build(pascal=True)[:0x56]                               # never read past the file
        self.assertIsNone(inventory.describe_bytes(cut).get("subsystem", {}).get("value"))

ENVY_TEXT = """BIOS size 0x2000 [orig: 0x{orig:x}]
Subsystem id: 0x1234:0x5678
DCB table at 0x5000 version 4.0 unk16 0x01
DCB 0: type 2 [TMDS] I2C 0 heads 0 1 CONN 0 [0x30] conntag 0 LOCAL OR 0 links 0 1 HDMI
DCB 1: type 6 [DP] I2C 3 heads 0 1 CONN 1 [0x46] conntag 1 LOCAL OR 1 links 0

I2C table at 0x5100 version 4.0 defaults 2 5
I2C 0: type 0x05 [PNVIO] loc 0 unk00_4 8
I2C 3: type 0x06 [AUXCH] loc 0 shared 6

GPIO table at 0x4f00 version 4.1
GPIO 0: line 0 tag 0x81 [VID_PWM0] OUT DEF 0 param 1 gpio: normal
GPIO 16: line 16 tag 0x09 [FAN_PWM] IN DEF 0 HW gpio: normal
GPIO 17: line 17 tag 0x09 [FAN_PWM] IN DEF 0 HW gpio: normal

CONN table at 0x5200 version 4.0
CONN 0: type 0x30 [DVI_D] tag 0x00
CONN 1: type 0x46 [DP] tag 0x01

Init script table at 0x4b00: 1 main scripts
Init script 0 at 0x9000:
0x00009000: 7a 00 02 00 00 01 00 00 00                     ZM_REG\tR[0x000200] = 0x00000001
0x00009009: 6e 10 e6 11 00 ff ff ff ff 00 00 00 00        NV_REG\tR[0x11e610] &= 0xffffffff |= 0x00000000
0x00009016: 7a 00 02 00 00 03 00 00 00                     ZM_REG\tR[0x000200] = 0x00000003
0x0000901f: 71                                             DONE
"""

class EnvytoolsAdapter(Tmp):
    """The adapter reads nvbios text. The text here is written by hand in that format; no real decode."""
    def row(self, rom, orig):
        inv = self.path("inv.json"); self.assertEqual(run("inventory", inv, rom).returncode, 0)
        with open(inv) as stream:
            sha = json.load(stream)["records"][0]["sha256"]
        envy = self.path("envy"); os.makedirs(envy, exist_ok=True)
        with open(os.path.join(envy, sha + ".txt"), "w") as stream:
            stream.write(ENVY_TEXT.format(orig=orig))
        out = self.path("board.tsv")
        done = run("envytools", inv, envy, out); self.assertEqual(done.returncode, 0, done.stderr)
        with open(out) as stream:
            head, row = (line.split("\t") for line in stream.read().splitlines()[:2])
        os.remove(os.path.join(envy, sha + ".txt"))
        return dict(zip(head, row))

    def test_board_structure_row(self):
        r = self.row(self.rom, 0x2000)
        self.assertEqual((r["envytools_frame"], r["dcb_version"], r["dcb_outputs"], r["connectors"]), ("image", "4.0", "TMDS+DP", "DVI_D+DP"))
        self.assertEqual((r["i2c_ports"], r["gpio_tags"]), ("2", "FAN_PWM+VID_PWM0"))
        self.assertEqual((r["init_main_scripts"], r["init_reg_targets"]), ("1", "2"))
        self.assertEqual(len(r["init_reg_set_sha256"]), 64)
        inv = self.path("inv.json")
        self.assertNotEqual(run("envytools", inv, self.path("envy"), self.path("x.tsv")).returncode, 0)   # no text: no row

    def test_text_made_on_a_prefixed_file_is_not_used_for_dcb(self):
        pre = put(self.path("pre.rom"), b"\0" * 0x200 + synth.build())
        os.remove(self.rom)
        r = self.row(pre, 0x2200)
        self.assertEqual((r["envytools_frame"], r["dcb_outputs"]), ("file", ""))

class TableExtent(Tmp):
    """Regression: an early version hashed a fixed 32-byte window at each pointer, so two images that differ
    only in the NEXT table were reported as differing in this one."""
    def test_a_small_table_is_not_compared_through_its_neighbour(self):
        a = bytearray(synth.build()); b = bytearray(a)
        t = inventory.describe(self.rom)["observed"]["P"]["tables"]
        thermal, vp = t["0x10"]["rel"], t["0x38"]["rel"]
        self.assertEqual(vp - thermal, 16)
        b[vp + 0x18 + 5] ^= 0x01; checksum(b)
        os.remove(self.rom)
        pa, pb = put(self.path("a.rom"), bytes(a)), put(self.path("b.rom"), bytes(b))
        inv, out = self.path("inv.json"), self.path("pop")
        self.assertEqual(run("inventory", inv, pa, pb).returncode, 0)
        self.assertEqual(run("population", inv, out, "--no-figure").returncode, 0)
        with open(os.path.join(out, "tables.tsv")) as stream:
            lines = stream.read().splitlines()
        head = lines[0].split("\t"); rows = [dict(zip(head, l.split("\t"))) for l in lines[1:]]
        th = [r for r in rows if r["p_offset"] == "0x10"]; vr = [r for r in rows if r["p_offset"] == "0x38"]
        self.assertEqual({r["extent_bytes"] for r in th}, {"16"})
        self.assertEqual(len({r["extent_sha256"] for r in th}), 1)
        self.assertEqual(len({r["extent_sha256"] for r in vr}), 2)

    def test_population_output_is_deterministic(self):
        other = bytearray(synth.build(pp30=True))
        inv = self.path("inv.json"); self.assertEqual(run("inventory", inv, self.rom, put(self.path("b.rom"), bytes(other))).returncode, 0)
        rev = self.path("rev.json"); self.assertEqual(run("inventory", rev, self.path("b.rom"), self.rom).returncode, 0)
        outs = []
        for name, src in (("one", inv), ("two", inv), ("three", rev)):
            out = self.path(name); self.assertEqual(run("population", src, out, "--no-figure").returncode, 0)
            got = []
            for f in ("tables.tsv", "roms.tsv", "decoded.tsv", "distributions.tsv"):
                with open(os.path.join(out, f), "rb") as stream:
                    got.append(stream.read())
            outs.append(got)
        self.assertEqual(outs[0], outs[1]); self.assertEqual(outs[0], outs[2])

if __name__ == "__main__":
    unittest.main()
