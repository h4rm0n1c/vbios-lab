"""Regression tests on synthetic input only. Run: python3 -m unittest discover -s tests"""
import json, os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import synth, inventory, pairwise   # noqa: E402

def run(*args):
    return subprocess.run([sys.executable, "-m", "vbioslab", *args], cwd=ROOT, capture_output=True, text=True)

class SyntheticImage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.rom = os.path.join(self.tmp.name, "synthetic.rom")
        self.put(self.rom, synth.build())
    @staticmethod
    def put(path, data):
        with open(path, "wb") as stream:
            stream.write(data)

    def tearDown(self):
        self.tmp.cleanup()

    def test_inventory_record(self):
        r = inventory.describe(self.rom)
        self.assertEqual((r["device"], r["subsystem_at_0x54"], r["prefix_bytes"]), ("10de:1380", "1234:5678", 0))
        self.assertEqual(r["chain"], [{"type": 0, "len": 0x2000, "complete": True, "last": True}])
        self.assertTrue(r["chain_complete"]); self.assertTrue(r["images"][0]["checksum_zero"])
        self.assertEqual(r["observed"]["version_string"], "12.34.56.78.9A")
        self.assertEqual(r["observed"]["bit_i_version"], "12.34.56.78")
        tables = r["observed"]["P"]["tables"]
        self.assertEqual(sorted(tables), ["0x00", "0x10", "0x20", "0x38", "0x44"])
        self.assertEqual((tables["0x00"]["bytes"], tables["0x10"]["bytes"], tables["0x20"]["bytes"], tables["0x38"]["bytes"]), (30, 16, 167, 45))
        self.assertNotIn("bytes", tables["0x44"])           # no size rule for this table: upper bound only
        self.assertEqual(r["inferred"]["family"], "GM107")

    def test_prefix_and_truncation(self):
        body = synth.build()
        prefixed = os.path.join(self.tmp.name, "prefixed.rom"); self.put(prefixed, b"\x00" * 1536 + body)
        r = inventory.describe(prefixed)
        self.assertEqual((r["prefix_bytes"], r["chain_complete"]), (1536, True))
        self.assertEqual(r["observed"]["P"]["tables"]["0x20"]["bytes"], 167)
        cut = os.path.join(self.tmp.name, "cut.rom"); self.put(cut, body[:0x1800])
        r = inventory.describe(cut)
        self.assertFalse(r["chain_complete"]); self.assertFalse(r["chain"][0]["complete"])
        self.assertIsNone(r["images"][0]["checksum_zero"])

    @staticmethod
    def efi_image(last):
        """A minimal 512-byte EFI image (code type 3), invented bytes, checksum zero."""
        import struct
        img = bytearray(512); img[0:2] = b"\x55\xaa"; img[2] = 1
        struct.pack_into("<H", img, 0x18, 0x1c)
        img[0x1c:0x34] = b"PCIR" + struct.pack("<HHHHB3sHHBBH", 0x10de, 0x1380, 0, 0x18, 0, b"\x00\x00\x03", 1, 1, 3,
                                                0x80 if last else 0, 0)
        img[-1] = (-sum(img[:-1])) & 0xff
        return bytes(img)

    def test_structure_does_not_depend_on_version_identifiers(self):
        """Community-edited images can carry arbitrary version bytes (one reported pair: de.ad.00.be.ef
        and 41.6b.32.37.01), which stop envytools from recognising the chipset. The structural decode
        here keys on the PCI ROM chain, the BIT header and the device id, never on those bytes."""
        plain = inventory.describe(self.rom)
        body = bytearray(synth.build())
        body[0xd0:0xde] = b"de.ad.00.be.ef"                   # edited version string (not upper-case hex)
        body[0x1c0:0x1c5] = bytes([0xef, 0xbe, 0x00, 0xad, 0xde])   # edited BIT 'i' version bytes
        body[0x8a] = 0x00                                      # first image no longer the last: EFI images follow
        body[-1] = 0; body[-1] = (-sum(body)) & 0xff
        rom = b"\x00" * 1536 + bytes(body) + self.efi_image(False) + self.efi_image(False) + self.efi_image(True)
        p = os.path.join(self.tmp.name, "edited.rom"); self.put(p, rom)
        r = inventory.describe(p)
        self.assertEqual((r["device"], r["prefix_bytes"], r["inferred"]["family"]), ("10de:1380", 1536, "GM107"))
        self.assertEqual([c["type"] for c in r["chain"]], [0, 3, 3, 3])
        self.assertEqual([c["last"] for c in r["chain"]], [False, False, False, True])
        self.assertTrue(r["chain_complete"])
        self.assertEqual(r["observed"]["bit_i_version"], "AD.00.BE.EF")
        self.assertNotIn("version_string", r["observed"])     # only upper-case hex is taken as a version string
        for off, table in plain["observed"]["P"]["tables"].items():
            edited = r["observed"]["P"]["tables"][off]
            self.assertEqual((edited["head"], edited.get("sha256")), (table["head"], table.get("sha256")), off)

    def test_inputs_that_are_not_roms(self):
        for name, data in (("empty.rom", b""), ("noise.rom", bytes(range(256)) * 8), ("sig-only.rom", b"\x55\xaa" + b"\x00" * 100),
                           ("bad-pointer.rom", b"\x55\xaa" + b"\x00" * 0x16 + b"\xf0\xff" + b"\x00" * 64)):
            p = os.path.join(self.tmp.name, name); self.put(p, data)
            r = inventory.safe_describe(p)
            self.assertFalse(r["nvidia"], name); self.assertNotIn("error", r, name)
        # a 'P' token that points outside the image is recorded without tables, not a crash
        body = bytearray(synth.build()); body[0x116:0x118] = b"\xf0\xff"
        p = os.path.join(self.tmp.name, "wild-P.rom"); self.put(p, body)
        r = inventory.safe_describe(p)
        self.assertNotIn("error", r); self.assertEqual(r["observed"]["P"]["tables"], {})

    def test_cli_and_schema(self):
        out = os.path.join(self.tmp.name, "inv.json")
        done = run("inventory", out, self.tmp.name); self.assertEqual(done.returncode, 0, done.stderr)
        data = json.load(open(out)); self.assertEqual(data["schema"], "vbios-lab/inventory/1")
        self.assertEqual(run().returncode, 2); self.assertEqual(run("nonsense").returncode, 2)

    def test_population_and_pairwise_commands(self):
        body = bytearray(synth.build()); other = os.path.join(self.tmp.name, "other.rom")
        body[0x404] ^= 0x01; body[-1] = (-sum(body[:-1])) & 0xff      # one byte of the voltage-map header differs
        self.put(other, bytes(body))
        inv = os.path.join(self.tmp.name, "inv.json"); out = os.path.join(self.tmp.name, "pop")
        self.assertEqual(run("inventory", inv, self.rom, other).returncode, 0)
        done = run("population", inv, out); self.assertEqual(done.returncode, 0, done.stderr)
        rows = open(os.path.join(out, "tables.tsv")).read().splitlines()
        self.assertEqual(len(rows), 1 + 2 * 5)
        head = rows[0].split("\t"); vm = [dict(zip(head, r.split("\t"))) for r in rows[1:] if "\t0x20\t" in r]
        self.assertEqual({r["sized_bytes"] for r in vm}, {"167"})          # known extent
        self.assertEqual({r["extent_bytes"] for r in vm}, {"167"})         # upper bound: here the next table follows at once
        self.assertEqual(len({r["sized_sha256"] for r in vm}), 2)
        pts = [dict(zip(head, r.split("\t"))) for r in rows[1:] if "\t0x44\t" in r]
        self.assertEqual({r["sized_bytes"] for r in pts}, {""})            # no size rule: upper bound only
        recs = json.load(open(inv))["records"]
        done = run("pairwise", inv, recs[0]["sha256"][:12], recs[1]["sha256"][:12]); self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("P+0x20 VOLT MAPPING: 1 of 167 bytes differ", done.stdout)
        self.assertIn("P+0x10 THERMAL: identical", done.stdout)
        self.assertIn("fields: 1 of 5 differ", done.stdout)

    def test_field_models(self):
        b = synth.build(); r = inventory.describe(self.rom); t = r["observed"]["P"]["tables"]
        vm = pairwise.vmap(b[t["0x20"]["ptr"]:t["0x20"]["ptr"] + 167])
        self.assertEqual(vm["entry 0"][:4], (0, 0x55, 100, 200))       # mode byte 0xe0: only bits 4:0 are the mode
        self.assertEqual(vm["entry 1"][:4], (1, 0x55, -5, 5))          # 22-bit sign extension
        self.assertEqual(vm["entry 3"][0], 3)
        th = pairwise.thermal(b[t["0x10"]["ptr"]:t["0x10"]["ptr"] + 16])
        self.assertEqual((th["record 0"], th["record 2"]), ((0x11, 0x1234), (0xfe, 0)))
        vp = pairwise.vpstate(b[t["0x38"]["ptr"]:t["0x38"]["ptr"] + 45])
        self.assertEqual((vp["row 0"], vp["row 2"]), ((0x0f, 2000), (0x0f, 1000)))   # rows start after the 0x18-byte header

ENVY_TEXT = """Subsystem id: 0x1234:0x5678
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

class EnvytoolsAdapter(unittest.TestCase):
    """The adapter reads nvbios text. The text here is written by hand in that format; no real decode."""
    def test_board_structure_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom = os.path.join(tmp, "synthetic.rom"); SyntheticImage.put(rom, synth.build())
            inv = os.path.join(tmp, "inv.json"); self.assertEqual(run("inventory", inv, rom).returncode, 0)
            with open(inv) as stream:
                sha = json.load(stream)["records"][0]["sha256"]
            envy = os.path.join(tmp, "envy"); os.mkdir(envy)
            with open(os.path.join(envy, sha[:16] + ".txt"), "w") as stream:
                stream.write(ENVY_TEXT)
            out = os.path.join(tmp, "board.tsv")
            done = run("envytools", inv, envy, out); self.assertEqual(done.returncode, 0, done.stderr)
            with open(out) as stream:
                head, row = (line.rstrip("\n").split("\t") for line in stream.read().splitlines()[:2])
            r = dict(zip(head, row))
            self.assertEqual((r["dcb_version"], r["dcb_outputs"], r["connectors"]), ("4.0", "TMDS+DP", "DVI_D+DP"))
            self.assertEqual((r["i2c_ports"], r["gpio_tags"]), ("2", "FAN_PWM+VID_PWM0"))      # tags are a set
            self.assertEqual((r["init_main_scripts"], r["init_reg_targets"]), ("1", "2"))        # 0x000200 twice counts once
            # An image with no nvbios output is left out of the table, not reported with empty fields.
            os.remove(os.path.join(envy, sha[:16] + ".txt"))
            done = run("envytools", inv, envy, out)
            self.assertNotEqual(done.returncode, 0)

class TableExtent(unittest.TestCase):
    """Regression: an early version hashed a fixed 32-byte window at each pointer. For a table shorter than
    32 bytes that window runs into the next table, so two images that differ only in the NEXT table were
    reported as differing in this one."""
    def test_a_small_table_is_not_compared_through_its_neighbour(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = bytearray(synth.build()); b = bytearray(a)
            inv_a = inventory.describe(SyntheticImage.put(os.path.join(tmp, "a.rom"), bytes(a)) or os.path.join(tmp, "a.rom"))
            thermal = inv_a["observed"]["P"]["tables"]["0x10"]["ptr"]; vp = inv_a["observed"]["P"]["tables"]["0x38"]["ptr"]
            self.assertEqual(vp - thermal, 16)                       # the 16-byte thermal table is followed at once
            b[vp + 0x18 + 5] ^= 0x01; b[-1] = (-sum(b[:-1])) & 0xff  # change a clock in the NEXT table only
            SyntheticImage.put(os.path.join(tmp, "b.rom"), bytes(b))
            inv = os.path.join(tmp, "inv.json"); out = os.path.join(tmp, "pop")
            self.assertEqual(run("inventory", inv, os.path.join(tmp, "a.rom"), os.path.join(tmp, "b.rom")).returncode, 0)
            self.assertEqual(run("population", inv, out).returncode, 0)
            with open(os.path.join(out, "tables.tsv")) as stream:
                lines = stream.read().splitlines()
            head = lines[0].split("\t"); rows = [dict(zip(head, l.split("\t"))) for l in lines[1:]]
            thermal_rows = [r for r in rows if r["p_offset"] == "0x10"]; vp_rows = [r for r in rows if r["p_offset"] == "0x38"]
            self.assertEqual({r["extent_bytes"] for r in thermal_rows}, {"16"})
            self.assertEqual(len({r["extent_sha256"] for r in thermal_rows}), 1)     # same thermal table in both
            self.assertEqual(len({r["extent_sha256"] for r in vp_rows}), 2)          # the difference is where it is

    def test_population_output_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom = os.path.join(tmp, "a.rom"); SyntheticImage.put(rom, synth.build())
            inv = os.path.join(tmp, "inv.json"); self.assertEqual(run("inventory", inv, rom).returncode, 0)
            outs = []
            for name in ("one", "two"):
                out = os.path.join(tmp, name); self.assertEqual(run("population", inv, out).returncode, 0)
                with open(os.path.join(out, "tables.tsv"), "rb") as t, open(os.path.join(out, "roms.tsv"), "rb") as r:
                    outs.append((t.read(), r.read()))
            self.assertEqual(outs[0], outs[1])

if __name__ == "__main__":
    unittest.main()
