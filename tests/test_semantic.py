"""vbioslab.semantic: constant evaluation and reference resolution, on synthetic git output."""
import os, sys, tempfile, unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import registers, semantic  # noqa: E402


class EvalTests(unittest.TestCase):
    def test_literals_suffixes_names_and_operators(self):
        env = {"BASE": 0x9a0000}
        self.assertEqual(semantic._eval("0x10_0c80", {}), 0x100c80)
        self.assertEqual(semantic._eval("0x29c_u32", {}), 0x29c)
        self.assertEqual(semantic._eval("BASE + 0x029c", env), 0x9a029c)
        self.assertEqual(semantic._eval("(1 << 4) | 0x2", {}), 0x12)
        self.assertIsNone(semantic._eval("foo(3)", {}))
        self.assertIsNone(semantic._eval("UNKNOWN + 1", {}))
        self.assertIsNone(semantic._eval("u32::MAX", {}))


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = patch.object(semantic, "CACHE", self.tmp.name)
        self.cache.start()
        self.nv = patch.object(registers, "NVDRIVER", "/nvdriver")
        self.nv.start()
        rev = "origin/master"
        consts = (f"{rev}:src/a.rs:1:pub const BASE: u32 = 0x9a_0000;\n"
                  f"{rev}:src/a.rs:2:const CONFIG3: u32 = BASE + 0x29c;\n"
                  f"{rev}:src/a.rs:3:const OFF: u32 = 0x58;\n"
                  f"{rev}:src/b.rs:1:const BASE: u32 = 0x10_0000;\n")
        arrays = f"{rev}:src/a.rs:4:const BASES: [u32; 2] = [0x136400, 0x132a00];\n"
        uses = (f"{rev}:src/a.rs:10:    io.write32(CONFIG3, v);\n"
                f"{rev}:src/a.rs:11:    io.write32(BASE + 0x2a0, v);\n"
                f"{rev}:src/a.rs:12:    rd(BASES[i] + OFF);\n"
                f"{rev}:src/b.rs:9:    rd(BASE + 0x4);\n")
        show = "line1\nline2\nline3\nconst BASES: [u32; 2] = [0x136400, 0x132a00];\n"

        def fake(args):
            out = ""
            if args[0] == "rev-parse":
                out = "c0ffee\n"
            elif args[0] == "show":
                out = show
            elif "[A-Z][A-Z0-9_]{2,}" in args:
                out = uses
            elif any("\\[\\s*[ui]" in a for a in args):
                out = arrays
            else:
                out = consts
            return type("P", (), {"stdout": out, "returncode": 0})()
        self.git = patch.object(semantic, "_git", side_effect=fake)
        self.git.start()

    def tearDown(self):
        self.git.stop(); self.nv.stop(); self.cache.stop(); self.tmp.cleanup()

    def test_constant_base_offset_and_array_element(self):
        idx = semantic.build()
        self.assertEqual([h["line"] for h in semantic.references(0x9a029c, idx)["references"]], [10])
        self.assertEqual([h["line"] for h in semantic.references(0x9a02a0, idx)["references"]], [11])
        via = semantic.references(0x132a58, idx)["references"][0]["via"]
        self.assertIn("BASES[1]", via)
        # The same name with another value in another file resolves by that file's definition.
        self.assertEqual([(h["path"], h["line"]) for h in semantic.references(0x100004, idx)["references"]],
                         [("src/b.rs", 9)])


if __name__ == "__main__":
    unittest.main()
