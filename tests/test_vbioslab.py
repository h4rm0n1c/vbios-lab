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

if __name__ == "__main__":
    unittest.main()
