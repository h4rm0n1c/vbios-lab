"""vbioslab.semantic: constant evaluation and reference resolution, on synthetic git output."""
import os, re, sys, tempfile, unittest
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
            elif "-l" in args:
                out = ""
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


class StrideHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = patch.object(semantic, "CACHE", self.tmp.name)
        self.cache.start()
        self.nv = patch.object(registers, "NVDRIVER", "/nvdriver")
        self.nv.start()
        self.rev = "origin/master"
        self.files = {"src/s.rs": [
            "pub const BASE: u32 = 0x2000;",
            "const STRIDE: u32 = 0x40;",
            "const OFF: u32 = 0x8;",
            "const W: u32 = 0x3000;",
            "const V: u32 = 0x5000;",
            "const ROWS: [u32; 2] = [0x10, 0x20];",
            "pub fn write(io: &mut Io, port: u32) {",
            "    let x = BASE + port * STRIDE;",
            "    io.write32(x + OFF, 1);",
            "    io.write32(W + 2 * port + OFF, 3);",
            "    for link in 0..3u32 {",
            "        io.write32(V + link * 0x10, 4);",
            "    }",
            "    for (i, &w) in ROWS.iter().enumerate() {",
            "        io.write32(0x6000 + i * 4, w);",
            "    }",
            "}",
            "pub const fn port_reg(port: u32, off: u32) -> Option<u32> {",
            "    if port < 10 { Some(0x4000 + port * 0x20 + off) } else { None }",
            "}",
            "const fn plain(x: u32) -> u32 { 0x4800 + x * 0x10 }",
            "fn use_helper(io: &mut Io, p: u32) {",
            "    let r = port_reg(p, OFF).ok_or(E)?;",
            "    io.write32(r, 1);",
            "    io.write32(plain(p) + 4, 2);",
            "    io.write32(port_reg(2, OFF).unwrap(), 3);",
            "}",
            "fn runtime_base(io: &mut Io, s: &S) {",
            "    io.write32(s.base + 0x10, 1);",
            "}",
        ]}

        def fake(args):
            out = ""
            if args[0] == "rev-parse":
                out = "abcdef\n"
            elif args[0] == "show":
                path = args[1].split(":", 1)[1]
                out = "\n".join(self.files[path]) + "\n"
            elif args[0] == "grep":
                if "-l" in args:
                    out = "".join("%s:%s\n" % (self.rev, p) for p in self.files)
                else:
                    flag = "-P" if "-P" in args else "-E"
                    pat = re.compile(args[args.index(flag) + 1])
                    lines = []
                    for path, content in self.files.items():
                        for lno, line in enumerate(content, 1):
                            if pat.search(line):
                                lines.append("%s:%s:%d:%s" % (self.rev, path, lno, line))
                    out = "\n".join(lines) + ("\n" if lines else "")
            else:
                out = ""
            return type("P", (), {"stdout": out, "returncode": 0})()
        self.git = patch.object(semantic, "_git", side_effect=fake)
        self.git.start()

    def tearDown(self):
        self.git.stop(); self.nv.stop(); self.cache.stop(); self.tmp.cleanup()

    def test_stride_local_bounds_array_and_helper_labels(self):
        idx = semantic.build()
        refs = lambda a: semantic.references(a, idx)
        # Local alias of BASE + expr * STRIDE, then + OFF.
        r = refs(0x2000 + 3 * 0x40 + 0x8)
        self.assertTrue(any("BASE + k*STRIDE + OFF, k=3" in h["via"] for h in r["references"]))
        # CONST + CONST2 * EXPR + OFF (the factor order reversed).
        r = refs(0x3000 + 5 * 2 + 0x8)
        self.assertTrue(any("W + k*0x2 + OFF, k=5" in h["via"] for h in r["references"]))
        # A loop bound is literal: 0..3 has k 0..2, so k=3 is outside.
        self.assertGreater(refs(0x5000 + 2 * 0x10)["count"], 0)
        self.assertEqual(refs(0x5000 + 3 * 0x10)["count"], 0)
        # An array literal's length bounds an enumerate loop: ROWS has length 2.
        self.assertGreater(refs(0x6000 + 1 * 4)["count"], 0)
        self.assertEqual(refs(0x6000 + 2 * 4)["count"], 0)
        # Helper with an offset parameter, called with a constant offset that is the second argument.
        self.assertTrue(any("port_reg:" in h["via"] and "k=2" in h["via"] for h in refs(0x4000 + 2 * 0x20 + 0x8)["references"]))
        # Helper call followed by + OFFSET, labelled with the helper name.
        self.assertTrue(any(h["via"].startswith("plain:") and "k=3" in h["via"]
                            for h in refs(0x4800 + 3 * 0x10 + 4)["references"]))
        # A literal helper index only matches that k, not a different instance.
        literal_line = next(i for i, l in enumerate(self.files["src/s.rs"], 1) if "port_reg(2, OFF)" in l)
        lines_4048 = {h["line"] for h in refs(0x4048)["references"]}
        lines_4068 = {h["line"] for h in refs(0x4068)["references"]}
        self.assertIn(literal_line, lines_4048)
        self.assertNotIn(literal_line, lines_4068)
        # A base read from a struct field is not a constant and stays out.
        self.assertEqual(refs(0x9010)["count"], 0)


if __name__ == "__main__":
    unittest.main()
