"""Memory switch register words (memprog.py). The PLL and field tests need no image; the capture tests need the corpus."""
import json, os, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import memprog, mcp_server   # noqa: E402

FIXTURE = json.load(open(os.path.join(ROOT, "regress", "memprog-captures.json")))
CONTROL = json.load(open(os.path.join(ROOT, "regress", "memprog-control.json")))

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

    def test_gp107_exact_clock(self):                       # stock 580.178.04 offline with a GTX 1050 Ti VBIOS
        for mhz, want in ((3003, (0x53201, 0x01c70004, 0xfb4f01c7)), (3100, (0x63901, 0xfd091009, 0xf5b0fd09)),
                          (3504, (0x53601, 0xf25f1009, 0xeb74f25f)), (4004, (0x53401, 0x0ed10004, 0x080a0ed1))):
            rows, f = memprog.pll_rows(PASCAL, mem_entry(3, 40), mhz, True)[:2]
            w = {a: v for a, _, v, _, _ in rows}
            self.assertEqual((w[0x132024], w[0x132030], w[0x132034]), want, mhz)
            self.assertLess(abs(f["memory_khz"] - mhz * 1000), 100)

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
        self.assertNotIn(0x340, self.rows())

    def test_gddr5x(self):                                  # words of stock 580.178.04 with a GTX 1080 VBIOS, and of a recorded GTX 1080 Ti (WR 22)
        import struct
        def rows(words, fast, **more):
            d = bytearray(64)
            for i, w in {**words, **more}.items(): struct.pack_into("<I", d, 4 * int(str(i).strip("w")), w)
            return {o: v & m for o, m, v, _, _ in memprog.timing_rows(bytes(d), bytes(11), 3, True, fast=fast, pascal=True)}
        top = {0: 0x13408a33, 1: 0x30f54391, 2: 0x55140700, 4: 0x7d830032, 6: 0x51000608, 13: 0x2a80052b, 14: 0x3041, 15: 0x80000001}
        r = rows(top, 1)
        self.assertEqual([r[o] for o in (0x300, 0x2a0, 0x2a8, 0x340, 0x390, 0x394, 0x508)], [0x67, 0x6d830032, 0x51000608, 0x800, 0x2a80052b, 0x3041, 0x80000001])
        slow = rows(top, 0)
        self.assertEqual((slow[0x2a0], slow[0x2a8]), (0xd5830032, 0x11008608))
        self.assertEqual(rows({1: 0x3115c393, 2: 0x55160800}, 1)[0x300], 0x177)
        self.assertEqual([rows({**top, 2: wr << 16}, 1)[0x300] >> 8 for wr in (16, 20, 21, 22, 28)], [12, 0, 0, 1, 4])

    def test_strap_register(self):
        self.assertEqual((memprog.STRAP["GM"], memprog.STRAP["GP"]), ((0x101000, 2, 0xf), (0x10ebb0, 0, 0x1f)))


    def test_clock_limit(self):
        self.assertEqual([self.rows(limit=l, mhz=m)[0x338] for l, m in ((3800, 4004), (3800, 3800), (3800, 405), (0, 4004))],
                         [(0xc00, 0xc00), (0xc00, 0), (0xc00, 0), (0xc00, 0)])
        self.assertNotIn(0x338, self.rows())

    def test_top_byte_up_to_the_limit(self):                # words of stock 580.178.04: GTX 1060 strap 2 (limit 3999), Tesla P40 strap 1 (3800)
        import struct
        def word(value, **more):
            d = bytearray(52); struct.pack_into("<I", d, 12, value)
            return {o: v & m for o, m, v, _, _ in memprog.timing_rows(bytes(d), bytes(11), 3, False, **more)}[0x29c]
        self.assertEqual([word(w, limit=3999, mhz=m, pascal=True) for w, m in ((0x220018ec, 405), (0x220010ea, 810), (0x230049f8, 3802), (0x230049f8, 4004))],
                         [0x220018ec, 0x10ea, 0x49f8, 0x230049f8])
        self.assertEqual(word(0x230040ec, limit=3800, mhz=3615, pascal=True), 0x40ec)
        self.assertEqual(word(0x220018ac, limit=0, mhz=810, pascal=True), 0x220018ac)
        self.assertEqual(word(0x330018ac, limit=3800, mhz=810, gm10x=True), 0x220018ac)     # _nv044290rm, read only


class Control(unittest.TestCase):
    """control_rows against stock's own scripts, for the tables of two boards and for each single changed table bit."""

    def test_each_table_bit(self):
        compared = 0
        for s in CONTROL["sets"]:
            full = lambda r: r if r > 0xffff else 0x9a0000 + r if r > 0xfff else (0x9a0000 if s["pascal"] else 0x10f000) + r
            for part, byte, bit, changed in [("", 0, 0, {})] + s["runs"]:
                rows = [[bytearray(size) for size in s["sizes"]] for _ in s["rows"]]
                for row, given in zip(rows, s["rows"]):
                    for entry, values in zip(row, given):
                        for at, value in values.items(): entry[int(at, 16)] = value
                if part:
                    for i in s["tweak_shared_by"] if part == "T" else [s["row"]]: rows[i]["BST".index(part)][byte] ^= 1 << bit
                got, _kept = memprog.control_rows(rows[s["row"]], rows, s.get("kind") or ("P" if s["pascal"] else "M"), s["dram_pll"])
                stock = {int(r, 16): v for r, v in {**s["base"], **changed}.items()}
                for r, mask, value, why, _key in got:
                    word = stock.get(full(r))
                    if word is None: continue       # the switch does not write it
                    with self.subTest(board=s["board"], khz=s["khz"], changed=(part, hex(byte), bit), register=hex(full(r)), rule=why):
                        self.assertEqual(int(word, 16) & mask, value)
                    compared += 1
        self.assertEqual(compared, 15023)

    def test_a_field_that_no_row_uses_is_kept(self):
        base, strap, tweak = bytes(20), bytes(11), bytearray(0x44)
        rows, kept = memprog.control_rows((base, strap, tweak), [(base, strap, tweak)], "P")
        self.assertNotIn(0x100778, [r[0] for r in rows])
        self.assertIn((0x100778, 0x777), [k[:2] for k in kept])
        tweak[0x30] = 3
        rows, kept = memprog.control_rows((base, strap, bytes(0x44)), [(base, strap, bytes(0x44)), (base, strap, tweak)], "P")
        self.assertIn((0x100778, 0x700, 0), [r[:3] for r in rows])        # another row uses it: stock writes the 0 of this row
        self.assertIn((0x100778, 0x77), [k[:2] for k in kept])

    def test_slots_fill_in_the_order_of_the_rows(self):
        def row(i): b = bytearray(20); b[0x11] = i << 2; return bytes(b), bytes(11), bytes(0x44)
        def slot(i, order): return [v for r, _m, v, *_ in memprog.control_rows(row(i), [row(x) for x in order], "P")[0] if r == 0x65c]
        self.assertEqual([slot(i, (0, 1, 2)) for i in (0, 1, 2)], [[0], [0x11], [0x22]])
        self.assertEqual([slot(2, (0, 2, 2)), slot(3, (0, 3))], [[0x11], []])

    def test_slots_are_in_the_order_of_the_clock(self):     # _nv045883rm sorts the rows
        def row(i, mhz): b = bytearray(20); b[0x11] = i << 2; b[2:4] = (mhz | 0x4000).to_bytes(2, "little"); return bytes(b), bytes(11), bytes(0x44)
        used = [row(1, 3000), row(2, 810), row(0, 405)]
        self.assertEqual([v for u in used for r, _m, v, *_ in memprog.control_rows(u, used, "P")[0] if r == 0x65c], [0x22, 0x11, 0])


def image(prefix):
    path = mcp_server.image_path(prefix)
    if not os.path.isfile(path): raise OSError("indexed image is not on this machine: %s" % path)
    return path


class Voltage(unittest.TestCase):
    GPIO = {"entries": [dict(function=f, pin=p, on_data=0, on_enable=1, off_data=1, off_enable=1) for f, p in ((0x18, 8), (0x2e, 10))]}

    def rows(self, own, *others, pascal=True):
        used = [(None, bytes([0, 0, b])) for b in (own, *others)]
        return {a: v for a, _, v, _, _ in memprog.voltage_rows(bytes([0, 0, own]), used, self.GPIO, pascal)}

    def test_lines(self):
        self.assertEqual(self.rows(0x0c, 0), {0xd630: 0x1000, 0xd638: 0x1000})
        self.assertEqual(self.rows(0, 0x0c), {0xd630: 0, 0xd638: 0})
        self.assertEqual(self.rows(4, 4), {})                # FBVDDQ: the rows must differ. FBVREF: a row must have the bit
        self.assertEqual(self.rows(8, 8), {0xd638: 0x1000})

    def test_maxwell_always_selects_on(self):                # stock with a GTX 750 Ti VBIOS that has both lines
        for own, other in ((0x0c, 0), (8, 4)):
            self.assertEqual(self.rows(own, other, pascal=False), {0xd630: 0, 0xd638: 0x1000})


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
                want = {a: "0x%08x" % (int(v, 16) & rows[a][0]) for a, v in c["writes"].items()}
                self.assertEqual([a for a in sorted(want) if got[a] != want[a]], c.get("differs", []))
                compared += len(got)
        if missing:
            self.skipTest("images not in VBIOSLAB_INDEX: %s; %d values compared" % (", ".join(sorted(missing)), compared))
        self.assertEqual(compared, 495)

    def test_wrong_strap_does_not_match(self):
        c = next(c for c in FIXTURE["captures"] if c["board"] == "GTX 750 Ti" and c["mhz"] == 2700)
        try:
            path = image(c["rom_sha256_prefix"])
        except (OSError, ValueError):
            self.skipTest("GTX 750 Ti image not in VBIOSLAB_INDEX")
        rows = {x["address"]: x["value"] for x in memprog.build(path, 4, 2700)["registers"]}
        self.assertNotEqual(rows["0x10f290"], c["writes"]["0x10f290"])
        with self.assertRaisesRegex(memprog.Refused, "no Memory Clock Table entry"):
            memprog.build(path, 3, 2700)
        top = memprog.build(path, 6, 3400)
        above = memprog.build(path, 6, 3600)            # above all rows stock uses the last row
        self.assertEqual((top["above_table"], above["above_table"]), (False, True))
        self.assertEqual((top["timing_index"], top["range_mhz"]), (above["timing_index"], above["range_mhz"]))
        for strap, mhz in ((-10, 2700), (16, 2700), (6, 0)):
            with self.assertRaises(memprog.Refused): memprog.build(path, strap, mhz)

    def test_empty_timing_entry_is_refused(self):
        try:
            path = image("a613efc82e8b49fe")
        except (OSError, ValueError):
            self.skipTest("GTX 1050 Ti image not in VBIOSLAB_INDEX")
        with self.assertRaisesRegex(memprog.Refused, "empty"):       # stock's builder returned 0xffff, from 12 of 12 start states
            memprog.build(path, 2, 2505)
        self.assertEqual(memprog.build(path, 2, 3504)["mhz"], 3504)  # stock builds this one


if __name__ == "__main__":
    unittest.main()
