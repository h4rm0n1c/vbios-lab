"""The one envydis listing parser that the firmware modules share."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vbioslab"))
import firmware  # noqa: E402
import fw_dmem  # noqa: E402

LISTING = """00000100: f4 0e 03              B bra 0x103
00000103: 21 00 01             C  mov $r1 0x100
00000106: 3c b9 f8             CB ld b8 $r15 D[$r11+$r9]
00000109: f8 00                   ret
"""


class ListingTests(unittest.TestCase):
    def test_target_markers_are_not_code_bytes(self):
        rows = firmware._parse_falcon_listing(LISTING)
        self.assertEqual([(r["pc"], r["size"]) for r in rows], [(0x100, 3), (0x103, 3), (0x106, 3), (0x109, 2)])
        self.assertEqual(rows[2]["asm"], "ld b8 $r15 D[$r11+$r9]")

    def test_fw_dmem_reads_a_marked_instruction(self):
        insn = fw_dmem.parse_disassembly(LISTING)[2]
        self.assertEqual((insn["mn"], insn["size"], insn["opstr"]), ("ld", "b8", "$r15 D[$r11+$r9]"))


if __name__ == "__main__":
    unittest.main()
