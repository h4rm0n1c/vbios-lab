"""`unpack` (update containers) and `compare` (two boards). All expected bytes are written by hand."""
import contextlib, io, os, struct, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vbioslab"))
import compare, synth, unpack

def entry(name, stored, size, base=0xffff):
    return struct.pack("<IIBHHB", size, len(stored), 0, base, len(name), 0) + name + stored

def container(*entries):
    body = unpack.MARK + bytes(12) + struct.pack("<H", len(entries)) + b"".join(entries)
    return struct.pack("<I", len(body)) + body

class Unpack(unittest.TestCase):
    BASE = bytes(range(256)) * 2                                          # 512 bytes

    def test_raw_image_and_both_forms_of_change(self):
        # skip 2, 2 bytes: 2 and 3; then from 4 on skip 300 (long form), 1 byte: 304
        changes = b"\x02\x02\xaa\xbb" + b"\xff\x01\x2c\x01" + b"\xcc"
        rows = unpack.images(b"program" + container(entry(b"a.rom", self.BASE, 512), entry(b"b.rom", changes, 512, 0)) + b"tail")
        want = bytearray(self.BASE); want[2:4] = b"\xaa\xbb"; want[304] = 0xcc
        self.assertEqual([(r["name"], r["base"], r["data"]) for r in rows], [("a.rom", None, self.BASE), ("b.rom", "a.rom", bytes(want))])

    def test_damaged_containers_are_refused(self):
        raw = entry(b"a.rom", self.BASE, 512)
        for bad in (entry(b"b.rom", b"\x02\x05\xaa", 512, 0),              # fewer bytes than the count
                    entry(b"b.rom", b"\xff\x01\xff\xff\xaa", 512, 0),      # outside the image
                    entry(b"b.rom", b"\xff\x01", 512, 0), entry(b"b.rom", b"", 500, 0),
                    entry(b"b.rom", b"", 512, 1), entry(b"b.rom", self.BASE, 511)):
            with self.assertRaises(ValueError): unpack.images(container(raw, bad))
        self.assertEqual(unpack.images(b"\0" * 64 + unpack.MARK + bytes(40)), [])     # the program's own empty record

    def test_output_names_do_not_come_from_the_package(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "p.bin"); out = os.path.join(d, "out")
            with open(p, "wb") as f: f.write(container(entry(b"../../x\x1b.rom", self.BASE, 512)))
            with contextlib.redirect_stdout(io.StringIO()) as text: unpack.main([p, "--out", out])
            self.assertNotIn("\x1b", text.getvalue())
            (name,) = os.listdir(out)
            self.assertRegex(name, r"^[0-9a-f]{16}\.rom$")
            with open(os.path.join(out, name), "rb") as f: self.assertEqual(f.read(), self.BASE)

class Compare(unittest.TestCase):
    def write(self, d, name, code):
        rom = bytearray(synth.build(pascal=True, board=True)); at = synth.ITOK + 0x40
        rom[at:at + len(code)] = code
        p = os.path.join(d, name)
        with open(p, "wb") as f: f.write(rom)
        return p

    def test_startup_writes(self):
        w = lambda r, v: b"\x7a" + struct.pack("<II", r, v)
        with tempfile.TemporaryDirectory() as d:
            a = self.write(d, "a", w(0x2000, 1) + w(0x3000, 5) + b"\x71")
            b = self.write(d, "b", w(0x3000, 5) + b"\x3a\x08\x0a" + w(0x2000, 1) + b"\x72" + b"\x71")
            r = compare.compare(a, b)["startup_writes"]
            same = compare.compare(a, a)
        self.assertEqual((r["equal"], r["scripts_complete"]), (1, [True, True]))
        self.assertEqual([(x["register"], x["data"], x["condition"]) for x in r["only_a"]], [("0x002000", 1, None)])
        (x,) = r["only_b"]
        self.assertEqual((x["register"], x["data"]), ("0x002000", 1)); self.assertIn("0x021c38", x["condition"])
        self.assertEqual((same["settings"], same["startup_writes"]["only_a"], same["startup_writes"]["only_b"]), ([], [], []))

    def test_settings(self):
        self.assertEqual(compare.settings({"x": [1, {"y": 2}], "path": 1}, {"x": [1, {"y": 3}], "path": 2, "z": 0}), [("/x[1]/y", 2, 3), ("/z", None, 0)])
        self.assertEqual(compare.settings([1], [1, 2]), [("", [1], [1, 2])])

if __name__ == "__main__":
    unittest.main()
