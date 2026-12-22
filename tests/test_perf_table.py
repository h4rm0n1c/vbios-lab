"""Perf table (BIT 'P' perf, version 0x40) readings folded into P-state 4.0. Run: python3 -m unittest discover -s tests"""
import hashlib, os, struct, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import evidence, inventory, tables  # noqa: E402

NEW = ("pcie_speed_code", "pcie_speed_gt_s", "clock_frequencies_mhz")
# HP and Lenovo K1100M (10de:0ff6): (path in the configured corpus, SHA-256 prefix, base entry size)
HP = ("~/nvidia-vbios-acquired-20261214/oem/hp-sp103523/extract/roms/10de0ff6-e9b8bb8172cd.rom", "e9b8bb8172cd", 26)
LENOVO = ("~/nvidia-vbios-acquired-20261214/oem/lenovo-w540/extract/roms/10de0ff6-d70500fd0d9a.rom", "d70500fd0d9a", 25)

P7 = (7, 1, 2.5, [810, 810, 810, 405, 810, 405, 405, 324, 540])
P10 = (10, 0, 5.0, [810, 810, 810, 800, 810, 1080, 540, 324, 540])
P15 = (15, 2, 8.0, [810, 810, 810, 1400, 810, 1080, 540, 324, 540])
FF = (255, None, None, None)


def table(entries, base=12, words=(0x4288, 0xc195), header=6):
    """A synthetic 0x40 table. `entries` is (P-state id, byte +0x0b) per entry."""
    out = bytearray([0x40, header, base, 4, len(words), len(entries)]) + bytes(header - 6)
    for pid, flags in entries:
        e = bytearray(base)
        e[0] = pid
        if base > 11:
            e[11] = flags
        out += e + b"".join(struct.pack("<HH", w, 0) for w in words)
    return bytes(out)


def readings(row):
    return tuple(row[k] for k in NEW)


class PerfTableSynthetic(unittest.TestCase):
    def test_pcie_codes_and_clock_mask(self):
        p = tables.pstate40(table([(7, 0x20), (8, 0x01), (10, 0x02), (15, 0x03)]), 0)
        self.assertEqual([readings(r) for r in p["entries"]],
                         [(0, 5.0, [648, 405]), (1, 2.5, [648, 405]), (2, 8.0, [648, 405]), (3, 2.5, [648, 405])])
        self.assertIn("perf40", p["evidence"])
        for r in p["entries"]:
            self.assertNotIn("pcie_speed_envytools_gt_s", r)

    def test_one_representation_each(self):
        row = tables.pstate40(table([(15, 2)]), 0)["entries"][0]
        for k in ("pcie_speed", "pcie_gen", "clock_frequencies_khz"):
            self.assertNotIn(k, row)

    def test_envytools_disagreement_is_shown(self):
        p = tables.pstate40(table([(15, 0x00), (10, 0x26)]), 0)
        self.assertEqual([(r["pcie_speed_gt_s"], r["pcie_speed_envytools_gt_s"]) for r in p["entries"]],
                         [(5.0, 8.0), (8.0, 5.0)])
        self.assertEqual(evidence.CITES["perf40"][1], "contested")

    def test_unused_entry_has_no_readings(self):
        p = tables.pstate40(table([(0xff, 0x26), (15, 2)]), 0)
        self.assertEqual(readings(p["entries"][0]), (None, None, None))
        self.assertNotIn("pcie_speed_envytools_gt_s", p["entries"][0])
        self.assertEqual(p["entries"][0]["clock_words"], [0x4288, 0xc195])
        only = tables.pstate40(table([(0xff, 2)]), 0)
        self.assertNotIn("perf40", only["evidence"])

    def test_short_base_entry_has_no_pcie_reading(self):
        for base in (1, 11):
            row = tables.pstate40(table([(15, 2)], base=base), 0)["entries"][0]
            self.assertEqual(readings(row), (None, None, [648, 405]), base)

    def test_truncation_keeps_whole_entries_only(self):
        b = table([(15, 2), (10, 1)])
        p = tables.pstate40(b[:-1], 0)
        self.assertEqual((p["status"], [readings(r) for r in p["entries"]]), ("truncated", [(2, 8.0, [648, 405])]))
        self.assertIn("perf40", p["evidence"])
        p = tables.pstate40(b[:10], 0)
        self.assertEqual((p["status"], p["entries"]), ("truncated", []))
        self.assertNotIn("perf40", p["evidence"])

    def test_perf40_not_cited_when_nothing_is_read(self):
        for data, status in ((b"", "absent"), (bytes([0x41, 6, 4, 4, 4, 2]), "unsupported"),
                             (bytes([0x40, 6]), "truncated"), (bytes([0x40, 5, 12, 4, 2, 1]), "refused")):
            p = tables.pstate40(data, 0)
            self.assertEqual(p["status"], status)
            self.assertNotIn("perf40", p["evidence"], status)


class PerfTableK1100M(unittest.TestCase):
    def check(self, image, rows):
        path, sha, base = os.path.expanduser(image[0]), image[1], image[2]
        if not os.path.isfile(path):
            self.skipTest("corpus image absent: " + path)
        with open(path, "rb") as stream:
            b = stream.read()
        self.assertTrue(hashlib.sha256(b).hexdigest().startswith(sha))
        p = inventory.describe_bytes(b, path)["decoded"]["pstate"]
        self.assertEqual((p["status"], p["version"], p["header"]["base_entry_size"], p["header"]["clock_count"]),
                         ("decoded", 0x40, base, 9))
        self.assertEqual([(r["pstate_id"],) + readings(r) for r in p["entries"]], rows)
        self.assertEqual(p["p0_memory_clock_mhz"], 1400)
        self.assertIn("perf40", p["evidence"])

    def test_hp(self):
        self.check(HP, [P7, P10, FF, FF, P15])

    def test_lenovo(self):
        self.check(LENOVO, [P7, P10, FF, P15, FF])


if __name__ == "__main__":
    unittest.main()
