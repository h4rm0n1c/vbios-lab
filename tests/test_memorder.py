"""The memory switch script (memorder.py). The first tests need no image; the script tests need the images of the corpus."""
import hashlib, json, os, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import memorder, mcp_server   # noqa: E402

FIXTURE = json.load(open(os.path.join(ROOT, "regress", "memorder-scripts.json")))["cases"]
RECORDED = json.load(open(os.path.join(ROOT, "regress", "memseq-p40.json")))["scripts"]


def image(prefix, board):
    own = os.path.join(ROOT, "nvx", "deps", {"gm107": "gm107", "p40": "p40"}.get(board, "-"), "vbios.rom")
    if os.path.isfile(own) and hashlib.sha256(open(own, "rb").read()).hexdigest().startswith(prefix): return own
    path = mcp_server.image_path(prefix)
    if not os.path.isfile(path): raise OSError("indexed image is not on this machine: %s" % path)
    return path


class Rules(unittest.TestCase):
    def test_write_only_if_different(self):
        s = memorder.Script({0x9a0824: 5})
        s.update(0x9a0824, 5, "same")
        self.assertEqual(s.steps, [])
        s.update(0x9a0824, 7, "other")
        self.assertEqual([x["step"] for x in s.steps], ["[0x9a0824]=0x00000007"])

    def test_unknown_register_is_not_invented(self):
        s = memorder.Script({})
        s.write(0x9a0824, s.old(0x9a0824).set(0x30000), "set two bits")
        self.assertEqual((s.steps[0]["mask"], s.steps[0]["value"], s.steps[0]["needs"]), ("0x00030000", "0x00030000", ["0x9a0824"]))
        s.update(0x9a0808, 1, "write if different")
        self.assertEqual((s.steps[1]["only_if"], s.steps[1]["needs"]), ("0x9a0808 differs", ["0x9a0808"]))

    def test_partition_registers_come_from_the_first_partition(self):
        self.assertEqual(memorder.Script({0x900200: 9}).old(0x9a0200).v, 9)

    def test_regs_argument(self):
        self.assertEqual(memorder.parse_regs('{"0x9a0200": "0x10", "retrain_once": 1}'), ({0x9a0200: 16}, {"retrain_once": 1}))


class Scripts(unittest.TestCase):
    """The model against scripts of stock's builder. An image that the index does not hold is a named skip."""

    def test_words_are_the_end_of_each_script(self):
        """Each word of memprog is what the register holds after stock's script. Two are not: the script slots in 0x..65c depend on the
        clock when the driver loaded, and stock leaves bit 0 of 0x..390 clear when the word was there before."""
        import memprog, re
        compared = 0
        for c in FIXTURE:
            try:
                path = image(c["rom_sha256_prefix"], c["board"])
            except (OSError, ValueError):
                continue
            end = {int(a, 16): v for a, v in c["regs"].items()}
            for step in c["steps"]:
                write = re.match(r"\[0x(\w+)\]=0x(\w+)", step)
                if write: end[int(write[1], 16)] = int(write[2], 16)
            for w in memprog.build(path, c["strap"], c["mhz"])["registers"]:
                at, mask = int(w["address"], 16), int(w["mask"], 16)
                if at not in end or at & 0xfff == 0x65c: continue
                if at == 0x9a0390: mask &= ~1
                self.assertEqual(end[at] & mask, int(w["value"], 16) & mask, (c["board"], c["case"], w["address"]))
                compared += 1
        if not compared: self.skipTest("no image of the fixture is indexed")

    def test_rows_out_of_order(self):
        """Stock sorts the clock rows before it uses them. With the rows of a GTX 1080 Ti in reverse order it built the same 49 scripts."""
        import memprog, tempfile
        done = 0
        for c in FIXTURE:
            try:
                path = image(c["rom_sha256_prefix"], c["board"])
            except (OSError, ValueError):
                continue
            t = memprog.tables(path, c["strap"], c["mhz"])
            h, rows = t["clock"]["header"], [e["index"] for e in t["clock"]["entries"] if not e["unused"]]
            size = h["base_entry_size"] + h["strap_entry_count"] * h["strap_entry_size"]
            start = t["base"] + t["clock"]["rel"] + h["header_size"]
            data = bytearray(t["bytes"])
            for to, source in zip(rows, reversed(rows)):
                data[start + to * size:start + (to + 1) * size] = t["bytes"][start + source * size:start + (source + 1) * size]
            self.assertNotEqual(data, t["bytes"])
            with tempfile.NamedTemporaryFile(suffix=".rom") as f:
                f.write(data); f.flush()
                regs = {int(a, 16): v for a, v in c["regs"].items()}
                got = memorder.build(f.name, c["strap"], c["mhz"], None, regs, c["state"], bool(c["trained"]))
            self.assertEqual([x["step"] for x in got["steps"]], c["steps"], (c["board"], c["case"])); done += 1
        if not done: self.skipTest("no image of the fixture is indexed")

    def test_partition_mask(self):
        for mask in (0, 1 << 16, -1):
            with self.assertRaisesRegex(memorder.Refused, "fbp_mask"):
                memorder.build("none", 0, 405, 810, {}, {"fbp_mask": mask})

    def test_stock_scripts(self):
        compared, missing = 0, set()
        for c in FIXTURE:
            with self.subTest(board=c["board"], case=c["case"]):
                try:
                    path = image(c["rom_sha256_prefix"], c["board"])
                except (OSError, ValueError):
                    missing.add(c["board"]); continue
                regs = {int(a, 16): v for a, v in c["regs"].items()}
                got = memorder.build(path, c["strap"], c["mhz"], None, regs, c["state"], bool(c["trained"]))
                self.assertEqual([s["step"] for s in got["steps"]], c["steps"])
                self.assertFalse([s for s in got["steps"] if s.get("needs")])
                compared += 1
        if missing:
            self.skipTest("images not in VBIOSLAB_INDEX: %s; %d scripts compared" % (", ".join(sorted(missing)), compared))
        self.assertEqual(compared, len(FIXTURE))


if __name__ == "__main__":
    unittest.main()
