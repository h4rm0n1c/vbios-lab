"""Memory switch register words (memprog.py). The PLL and field tests need no image; the capture tests need the corpus."""
import json, os, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import memprog, mcp_server   # noqa: E402

FIXTURE = json.load(open(os.path.join(ROOT, "regress", "memprog-captures.json")))

def entry(ident, ref, vco, inp, n, p):
    return {"id": ident, "record_status": "decoded", "reference_min_mhz": ref,
            "record": dict(vco_min_mhz=vco[0], vco_max_mhz=vco[1], input_min_mhz=inp[0], input_max_mhz=inp[1],
                           m_min=1, m_max=255, n_min=n, n_max=255, p_min=p[0], p_max=p[1])}

PASCAL = {"entries": [entry(12, 27, (800, 1620), (12, 38), 28, (1, 31)), entry(4, 250, (2500, 5000), (250, 300), 8, (1, 2))]}
GM107 = {"entries": [entry(12, 27, (800, 1600), (25, 50), 8, (1, 63)), entry(4, 200, (1500, 3000), (100, 250), 8, (1, 63))]}

def mem_entry(flags, amount, sdm=0x40):
    e = bytearray(20); e[8], e[17], e[18] = sdm, flags, amount
    return bytes(e)


class Pll(unittest.TestCase):
    def words(self, pll, e, mhz):
        return {a: v for a, _, v, _, _ in memprog.pll_rows(pll, e, mhz)[0]}

    def test_gm107_stock_words(self):
        self.assertEqual(self.words(GM107, mem_entry(3, 0x32), 405), {0x132024: 0x32c01, 0x132030: 0x10001009, 0x132034: 0x08cd1000})
        self.assertEqual(self.words(GM107, mem_entry(0xb, 0x28), 2700),
                         {0x132024: 0xe3701, 0x132030: 0x10001009, 0x132034: 0x08d51000, 0x132004: 0x11901})

    def test_p40_stock_words(self):
        self.assertEqual(self.words(PASCAL, mem_entry(3, 40), 3615), {0x132024: 0x53301, 0x132030: 4, 0x132034: 0xf9690000, 0x132004: 0x10d01})
        self.assertEqual(self.words(PASCAL, mem_entry(3, 50), 405), {0x132024: 0x43b01, 0x132030: 0x10000006, 0x132034: 0x06671000})

    def test_frequency_above_stock(self):
        for mhz in range(3400, 4500, 37):
            f = memprog.pll_rows(PASCAL, mem_entry(3, 40), mhz)[1]["memory_khz"]
            self.assertLess(abs(f - mhz * 1000) / (mhz * 1000), 0.006, mhz)

    def test_no_spread_leaves_the_limits_zero(self):
        w = self.words(PASCAL, mem_entry(0, 40), 3615)
        self.assertEqual((w[0x132030], w[0x132034]), (0, 0))

    def test_spread_without_width(self):
        self.assertEqual(memprog.spread(1, 0x34, 0x555, 0, 1, 27000), (1, 0x05550555))

    def test_refused_paths(self):
        for mhz, e, why in ((2000, mem_entry(3, 40), "doubled"), (3615, mem_entry(3, 40, sdm=0), "integer-only")):
            with self.assertRaisesRegex(memprog.Refused, why):
                memprog.pll_rows(PASCAL, e, mhz)
        with self.assertRaisesRegex(memprog.Refused, "no PLL info entry"):
            memprog.pll_rows({}, mem_entry(3, 40), 405)


class Timing(unittest.TestCase):
    def rows(self, **k):
        import struct
        d = bytearray(range(52)); struct.pack_into("<I", d, 4, 24 | 5 << 7); struct.pack_into("<I", d, 8, 27 << 16)
        d[46], d[47] = 0x91, 0x00
        s = bytearray(11); s[6], s[8] = 0x22, 0x40
        return {o: (m, v & m) for o, m, v, _, _ in memprog.timing_rows(bytes(d), s, **{"info3": None, "x5": False, **k})}

    def test_mode_registers(self):
        r = self.rows()
        self.assertEqual((r[0x300], r[0x354], r[0x344], r[0xd40], r[0x330]),
                         ((0xfff, 0x71d), (3, 3), (0xff0, 0x220), (0x20, 0x20), (0xf, 4)))

    def test_board_scopes(self):
        self.assertEqual([self.rows(info3=x)[0x330] for x in (2, 3, 0x0a)], [(0x3f, 0x24), (0x3f, 0x14), (0x3f, 0x24)])
        r = self.rows(x5=True)
        self.assertNotIn(0x300, r); self.assertEqual(r[0x2a0][0], 0xefffffff)

    def test_strap_register(self):
        self.assertEqual((memprog.STRAP["GM"], memprog.STRAP["GP"]), ((0x101000, 2, 0xf), (0x10ebb0, 0, 0x1f)))


    def test_clock_limit(self):
        self.assertEqual([self.rows(limit=l, mhz=m)[0x338] for l, m in ((3800, 4004), (3800, 3800), (3800, 405), (0, 4004))],
                         [(0xc00, 0xc00), (0xc00, 0), (0xc00, 0), (0xc00, 0)])
        self.assertNotIn(0x338, self.rows())


def image(prefix):
    path = mcp_server.image_path(prefix)
    if not os.path.isfile(path): raise OSError("indexed image is not on this machine: %s" % path)
    return path


class Captures(unittest.TestCase):
    """Derived words against captured stock scripts. An image that the index does not hold is a named skip."""

    def test_captured_words(self):
        compared, missing = 0, set()
        for c in FIXTURE["captures"]:
            with self.subTest(board=c["board"], script=c["script"]):
                try:
                    path = image(c["rom_sha256_prefix"])
                except (OSError, ValueError):
                    missing.add(c["board"]); continue
                rows = {x["address"]: (int(x["mask"], 16), x["value"]) for x in memprog.build(path, c["strap"], c["mhz"])["registers"]}
                got = {a: rows[a][1] for a in c["writes"]}
                self.assertEqual(got, {a: "0x%08x" % (int(v, 16) & rows[a][0]) for a, v in c["writes"].items()})
                compared += len(got)
        if missing:
            self.skipTest("images not in VBIOSLAB_INDEX: %s; %d values compared" % (", ".join(sorted(missing)), compared))
        self.assertEqual(compared, 207)

    def test_wrong_strap_does_not_match(self):
        c = next(c for c in FIXTURE["captures"] if c["board"] == "GTX 750 Ti" and c["mhz"] == 2700)
        try:
            path = image(c["rom_sha256_prefix"])
        except (OSError, ValueError):
            self.skipTest("GTX 750 Ti image not in VBIOSLAB_INDEX")
        rows = {x["address"]: x["value"] for x in memprog.build(path, 5, 2700)["registers"]}
        self.assertNotEqual(rows["0x10f290"], c["writes"]["0x10f290"])
        with self.assertRaisesRegex(memprog.Refused, "no Memory Clock Table entry"):
            memprog.build(path, 3, 2700)
        top = memprog.build(path, 6, 3400)
        above = memprog.build(path, 6, 3600)            # above all rows stock uses the last row
        self.assertEqual((top["above_table"], above["above_table"]), (False, True))
        self.assertEqual((top["timing_index"], top["range_mhz"]), (above["timing_index"], above["range_mhz"]))
        for strap, mhz in ((-10, 2700), (16, 2700), (6, 0)):
            with self.assertRaises(memprog.Refused): memprog.build(path, strap, mhz)


if __name__ == "__main__":
    unittest.main()
