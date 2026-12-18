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

    def test_mpush_mpop_restore_registers_and_stack(self):
        rows = [
            {"pc": 0, "size": 2, "asm": "mpush $r2"},
            {"pc": 2, "size": 2, "asm": "clear b32 $r0"},
            {"pc": 4, "size": 2, "asm": "clear b32 $r1"},
            {"pc": 6, "size": 2, "asm": "clear b32 $r2"},
            {"pc": 8, "size": 2, "asm": "mpop $r2"},
        ]
        emu = Falcon(rows, dmem_size=0x100)
        emu.sp = 0x80
        emu.regs[:3] = [0x10, 0x20, 0x30]
        result = emu.run()
        self.assertEqual(result["reason"], "no instruction row at PC 0xa")
        self.assertEqual(emu.regs[:3], [0x10, 0x20, 0x30])
        self.assertEqual(emu.sp, 0x80)
        self.assertEqual([(x["address"], x["value"]) for x in result["trace"]["dmem"]],
                         [(0x74, 0x10), (0x78, 0x20), (0x7c, 0x30),
                          (0x74, 0x10), (0x78, 0x20), (0x7c, 0x30)])

    def test_sized_mov_preserves_high_register_bits(self):
        rows = [{"pc": 0, "size": 2, "asm": "mov b8 $r1 $r2"}]
        emu = Falcon(rows)
        emu.regs[1], emu.regs[2] = 0x12345678, 0xabcdef90
        emu.run()
        self.assertEqual(emu.regs[1], 0x12345690)

    def test_shift_and_indexed_io_stop(self):
        rows = [
            {"pc": 0, "size": 3, "asm": "shr b32 $r1 0x8"},
            {"pc": 3, "size": 3, "asm": "or $r1 $r3"},
            {"pc": 6, "size": 3, "asm": "iord $r2 I[$r3]"},
        ]
        emu = Falcon(rows)
        emu.regs[1], emu.regs[3] = 0x12340000, 0x108
        result = emu.run()
        self.assertEqual(emu.regs[1], 0x123508)
        self.assertEqual(result["reason"], "unknown I/O port 0x420 at PC 0x6")

    def test_indexed_io_uses_word_scaled_index_from_envytools_rule(self):
        # envytools/docs/hw/falcon/io.rst: IORD(BASE + IDX * 4, ...).
        rows = [{"pc": 0, "size": 3, "asm": "iord $r2 I[$r3]"}]
        emu = Falcon(rows, io={0x420: 0x12345678})
        emu.regs[3] = 0x108
        result = emu.run()
        self.assertEqual(emu.regs[2], 0x12345678)
        self.assertEqual(result["trace"]["io"], [
            {"pc": 0, "op": "R", "port": 0x420, "value": 0x12345678}])

    def test_shift_and_logic_set_falcon_v3_flags(self):
        # envytools/docs/hw/falcon/arith.rst: sized shifts and v3 logical ops.
        rows = [
            {"pc": 0, "size": 3, "asm": "shr b8 $r1 0x1"},
            {"pc": 3, "size": 3, "asm": "and $r1 0x0"},
        ]
        emu = Falcon(rows)
        emu.regs[1] = 0x81
        emu.run()
        self.assertEqual(emu.regs[1], 0)
        self.assertEqual(emu.flags, {"z": True, "c": False, "o": False, "s": False})

    def test_unaligned_dmem_access_stops_per_envytools_rule(self):
        # envytools/docs/hw/falcon/data.rst: unaligned multi-byte accesses are unsupported.
        rows = [{"pc": 0, "size": 3, "asm": "ld b32 $r1 D[$r2]"}]
        emu = Falcon(rows, dmem={0x10: 0x1234})
        emu.regs[2] = 0x11
        self.assertIn("unaligned DMEM read32", emu.run()["reason"])

    def test_mpush_mpopaddret_and_return_invariant(self):
        rows = [
            {"pc": 0, "size": 4, "asm": "lcall 0x8"},
            {"pc": 4, "size": 1, "asm": "exit"},
            {"pc": 8, "size": 2, "asm": "mpush $r1"},
            {"pc": 10, "size": 2, "asm": "mpopaddret $r1 0x0"},
        ]
        self.assertIn("unsupported exit", Falcon(rows).run()["reason"])

        # Corrupt the saved return word; a return must stop with the invariant.
        rows = [
            {"pc": 0, "size": 4, "asm": "lcall 0x8"},
            {"pc": 4, "size": 1, "asm": "exit"},
            {"pc": 8, "size": 4, "asm": "mov $r0 0xdead"},
            {"pc": 12, "size": 3, "asm": "mov $r1 $sp"},
            {"pc": 15, "size": 3, "asm": "st b32 D[$r1] $r0"},
            {"pc": 18, "size": 1, "asm": "ret"},
        ]
        result = Falcon(rows).run()
        self.assertIn("return invariant failed", result["reason"])
        self.assertIn("0xdead", result["reason"])

    def test_mpopret_mpopadd_and_register_limit(self):
        rows = [
            {"pc": 0, "size": 4, "asm": "lcall 0x8"},
            {"pc": 4, "size": 1, "asm": "exit"},
            {"pc": 8, "size": 2, "asm": "mpush $r15"},
            {"pc": 10, "size": 2, "asm": "mpopret $r15"},
        ]
        emu = Falcon(rows, dmem_size=0x100)
        emu.regs[15] = 0xf00d
        self.assertIn("unsupported exit", emu.run()["reason"])
        self.assertEqual(emu.regs[15], 0xf00d)

        rows = [{"pc": 0, "size": 2, "asm": "mpopadd $r0 0x4"}]
        emu = Falcon(rows, dmem_size=0x100)
        emu.sp = 0x20
        emu.write(0x20, 32, 0x55, 0)
        emu.trace["dmem"].clear()
        emu.run()
        self.assertEqual(emu.regs[0], 0x55)
        self.assertEqual(emu.sp, 0x28)

        bad = Falcon([{"pc": 0, "size": 2, "asm": "mpush $r16"}])
        self.assertIn("invalid mpush register", bad.run()["reason"])

    def test_stack_pointer_add_wraps_to_dmem_span(self):
        rows = [{"pc": 0, "size": 3, "asm": "add $sp -0x4"}]
        emu = Falcon(rows, dmem_size=0x4000)
        emu.sp = 0x2000
        result = emu.run()
        self.assertEqual(emu.sp, 0x1ffc)
        self.assertEqual(result["reason"], "no instruction row at PC 0x3")

    def test_sp_forces_low_two_bits_clear_per_envytools_stack_rule(self):
        rows = [{"pc": 0, "size": 3, "asm": "mov $sp $r1"}]
        emu = Falcon(rows, dmem_size=0x100)
        emu.regs[1] = 0x83
        emu.run()
        self.assertEqual(emu.sp, 0x80)

    def test_conditional_branch_stops_instead_of_becoming_unconditional(self):
        # envytools/docs/hw/falcon/branch.rst defines a condition operand.
        rows = [{"pc": 0, "size": 4, "asm": "bra z 0x10"}]
        result = Falcon(rows).run()
        self.assertIn("unsupported bra", result["reason"])


if __name__ == "__main__":
    unittest.main()
