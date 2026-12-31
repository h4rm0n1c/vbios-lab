"""The PMU firmware images (pmu_images.py): one profile per image, and the registers behind the firmware's addresses."""
import os, struct, sys, unittest
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware, pmu_images as pi   # noqa: E402

# GTX 750 Ti, stock 580.178.04, 31 Dec 2026: read by the host beside the running firmware. No word that depends on the chip.
CAPTURE = {0x020154: 0xb000000e, 0x020050: 0x00100000, 0x020270: 0x00600000, 0x0202b0: 0x00600000, 0x020170: 0, 0x020190: 0, 0x0201c0: 0, 0x0201f0: 0}

DEVICE = 0x300000       # the power device of the firmware: instance at +0xe, shift at +0xf, configuration word at +0x10
MEMORY = [(DEVICE + 0xc, bytes((0, 0, 0, 8)) + (0xb000000e).to_bytes(4, "little"))]
SETUP = [(0x10013, {10: DEVICE}, {0x12e8: [0], 0x1050: [0]})] + [(0x10079, {10: DEVICE, 11: n, 12: 0xffffffff}, {}) for n in range(4)]


class Registers(unittest.TestCase):
    def test_an_address_of_the_firmware_is_translated(self):
        for address in (0x10b330, 0x1330, "0x020330"):
            r = pi.register(address, "GM107")
            self.assertEqual((r["register"], r["port"], r["basis"]), ("0x020330", "0x1330", "captured"))
        self.assertIn("does not see", pi.register(0x10b330, "GM107")["note"])
        self.assertEqual(pi.register(0x1330, "GP107")["basis"], "documented")
        self.assertEqual(pi.register(0x10a4a0, "GM107")["register"], "0x10a4a0")
        self.assertEqual(pi.register(0x4a0, "GM107")["register"], "0x10a4a0")
        self.assertEqual(pi.register(0x14132800, "GP104")["register"], "0x132800")

    def test_an_address_without_a_source_is_unknown(self):
        for address in (0x1800, 0x10b800, 0x10bff0, 0x9000, 0x020800, 0x13132800, 0x15000000):
            r = pi.register(address, "GM107")
            self.assertEqual((r["register"], r["basis"]), (None, "unknown"), hex(address))
        with self.assertRaisesRegex(ValueError, "GM107, GM108"):
            pi.register(0x1330, "GK208")

    def test_ports_of_a_listing(self):
        rows = lambda *asm: [{"pc": 4 * i, "asm": a} for i, a in enumerate(asm)]
        one = lambda *asm: pi.port_accesses(rows(*asm), "GM107")[-1]
        self.assertEqual(one("mov $r9 0x1050", "iord $r10 I[$r9]")["register"], "0x020050")
        unit = one("add b32 $r9 $r10 0x4ba", "shl b32 $r9 0x2", "iowr I[$r9] $r11")
        self.assertEqual((unit["port"], unit["step"], unit["register"]), (0x12e8, 4, "0x0202e8"))
        for asm in (("iord $r10 I[$r9]",), ("mov $r9 0x1050", "ld b32 $r9 D[$r0]", "iord $r10 I[$r9]"),
                    ("mov $r9 0x1050", "ret", "iord $r10 I[$r9]"), ("add b32 $r9 $r8 0x1050", "iord $r10 I[$r9]")):
            self.assertIsNone(one(*asm)["register"], asm)


class Images(unittest.TestCase):
    def setUp(self):
        try:
            self.path = Path(firmware._cfg_path("VBIOSLAB_STOCK_OBJECT", "stock_object"))
            self.sections, self.pointers = pi._object(self.path)
        except (RuntimeError, OSError, TypeError) as error:
            self.skipTest("stock object not configured: %s" % error)

    def test_each_profile_is_what_the_object_holds(self):
        for image, p in pi.IMAGES.items():
            for chip in p["chips"]:
                layout, data = pi.records(chip, self.path)
                self.assertEqual((layout["descriptor"], data["descriptor"]), (p["layout"], image))
                self.assertTrue(data["sha256"].startswith(p["sha256"]))
            # The bundle names both records, each behind its tag.
            held = [self.pointers.get(p["bundle"] + at) for at in range(0, 0x28, 8)]
            self.assertIn(int(image, 16), held)
            self.assertIn(int(p["layout"], 16), held)

    def test_the_firmware_writes_the_words_that_the_card_had(self):
        """The setup of the power counter (0x10013, 0x10079), run offline, with each port at the register of the table."""
        import falcon_call as fc
        try:
            loaded = fc.load("GM107", pi.image_of("GM107"))
        except (RuntimeError, OSError) as error:
            self.skipTest("envytools not configured: %s" % error)
        got = {}
        for address, registers, ports in SETUP:
            r = fc.run(loaded, [(address, registers)], memory=MEMORY, io=ports)
            self.assertEqual(r["results"][0]["outcome"], "returned", r["results"][0])
            for x in r["assumptions"]["io"]:
                if x["op"] == "W": got[int(x["register"], 16)] = x["value"]
        self.assertEqual({k: v for k, v in got.items() if k in CAPTURE}, CAPTURE)


if __name__ == "__main__":
    unittest.main()
