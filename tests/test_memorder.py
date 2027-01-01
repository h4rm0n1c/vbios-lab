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
