import unittest
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
from falcon_exec import Falcon


class FalconExecTests(unittest.TestCase):
    def test_dmem_write_read_trace(self):
        rows = [
            {"pc": 0, "size": 4, "asm": "mov $r1 0x1318"},
            {"pc": 4, "size": 3, "asm": "mov $r2 0x1234"},
            {"pc": 7, "size": 3, "asm": "st b32 D[$r1] $r2"},
            {"pc": 10, "size": 3, "asm": "ld b32 $r3 D[$r1]"},
            {"pc": 13, "size": 1, "asm": "exit"},
        ]
        result = Falcon(rows).run()
        self.assertEqual(result["reason"], "unsupported exit at PC 0xd: exit")
        self.assertEqual(result["trace"]["dmem"], [
            {"pc": 7, "op": "W", "address": 0x1318, "width": 32, "value": 0x1234},
            {"pc": 10, "op": "R", "address": 0x1318, "width": 32, "value": 0x1234},
        ])

    def test_unknown_dmem_and_io_stop_explicitly(self):
        rows = [{"pc": 0, "size": 3, "asm": "ld b32 $r1 D[$r0]"}]
        self.assertIn("unknown DMEM", Falcon(rows).run()["reason"])
        rows = [{"pc": 0, "size": 3, "asm": "iord $r1 0x24"}]
        self.assertIn("unknown I/O port", Falcon(rows).run()["reason"])

    def test_direct_call_return_and_budget(self):
        rows = [
            {"pc": 0, "size": 4, "asm": "lcall 0x8"},
            {"pc": 4, "size": 1, "asm": "exit"},
            {"pc": 8, "size": 1, "asm": "ret"},
        ]
        result = Falcon(rows).run(budget=1)
        self.assertEqual(result["reason"], "step budget")
        result = Falcon(rows).run()
        self.assertEqual(result["reason"], "unsupported exit at PC 0x4: exit")
        self.assertEqual(result["trace"]["calls"], [{"pc": 0, "target": 8}])

    def test_stack_pointer_add_wraps_to_dmem_span(self):
        rows = [{"pc": 0, "size": 3, "asm": "add $sp -0x4"}]
        emu = Falcon(rows, dmem_size=0x4000)
        emu.sp = 0x2000
        result = emu.run()
        self.assertEqual(emu.sp, 0x1ffc)
        self.assertEqual(result["reason"], "no instruction row at PC 0x3")


if __name__ == "__main__":
    unittest.main()
