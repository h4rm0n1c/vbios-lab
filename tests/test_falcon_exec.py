import unittest
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
from falcon_exec import Falcon
from falcon_unknown import UnknownFalcon


class FalconExecTests(unittest.TestCase):
    def test_multi_source_unknown_provenance_survives_alu_dmem_and_flags(self):
        rows = [
            {"pc": 0, "size": 3, "asm": "iord $r1 0x240"},
            {"pc": 3, "size": 3, "asm": "iord $r2 0x244"},
            {"pc": 6, "size": 3, "asm": "add b32 $r3 $r1 $r2"},
            {"pc": 9, "size": 3, "asm": "mov $r4 0x100"},
            {"pc": 12, "size": 3, "asm": "st b32 D[$r4] $r3"},
            {"pc": 15, "size": 3, "asm": "ld b32 $r5 D[$r4]"},
            {"pc": 18, "size": 2, "asm": "bra z 0x20"},
        ]
        out = UnknownFalcon(rows).run(start=0, budget=20)
        self.assertIn("UNKNOWN(I/O 0x240", out["reason"])
        self.assertIn("UNKNOWN(I/O 0x244", out["reason"])
        self.assertIn("branch condition", out["reason"])
        stored = next(x for x in out["trace"]["dmem"] if x["op"] == "W")
        self.assertIn("UNKNOWN(I/O 0x240", stored["unknown"])
        self.assertIn("UNKNOWN(I/O 0x244", stored["unknown"])

    def test_opt_in_unknown_token_can_be_stored_then_stops_at_branch(self):
        rows = [
            {"pc": 0, "size": 3, "asm": "mov $r2 0x100"},
            {"pc": 3, "size": 3, "asm": "iord $r1 0x240"},
            {"pc": 6, "size": 3, "asm": "st b32 D[$r2] $r1"},
            {"pc": 9, "size": 3, "asm": "ld b32 $r3 D[$r2]"},
            {"pc": 12, "size": 3, "asm": "and $r3 0x1"},
            {"pc": 15, "size": 2, "asm": "bra z 0x20"},
        ]
        out = UnknownFalcon(rows).run(start=0, budget=20)
        self.assertIn("UNKNOWN", out["reason"])
        self.assertIn("branch condition", out["reason"])
        self.assertEqual(out["trace"]["unknowns"][0]["source"], "I/O 0x240")
        self.assertTrue(any(x.get("unknown") for x in out["trace"]["dmem"]))

    def test_three_operand_form_does_not_carry_a_stale_token_in_its_destination(self):
        # r14 holds an UNKNOWN token; `mulu $r14 $r10 $r11` overwrites it from known
        # sources, so the following branch on r14 must not stop. The two-operand
        # `add $r14 $r10` (r14 += r10) still reads r14 and must keep the token.
        base = [
            {"pc": 0, "size": 3, "asm": "iord $r14 0x24"},
            {"pc": 3, "size": 3, "asm": "mov $r10 0x2"},
            {"pc": 6, "size": 3, "asm": "mov $r11 0x3"},
        ]
        three = base + [
            {"pc": 9, "size": 3, "asm": "mulu $r14 $r10 $r11"},
            {"pc": 12, "size": 4, "asm": "bra b32 $r14 0x6 e 0x20"},
        ]
        out = UnknownFalcon(three).run(start=0, budget=5)
        self.assertNotIn("UNKNOWN", out["reason"] or "")
        two = base + [
            {"pc": 9, "size": 3, "asm": "add b32 $r14 $r10"},
            {"pc": 12, "size": 4, "asm": "bra b32 $r14 0x6 e 0x20"},
        ]
        out = UnknownFalcon(two).run(start=0, budget=5)
        self.assertIn("UNKNOWN", out["reason"])
        self.assertIn("branch condition", out["reason"])

    def test_opt_in_bit0_branch_choices_are_labeled(self):
        rows = [{"pc": 0, "size": 3, "asm": "iord $r1 0x240"}]
        for bit in (0, 1):
            out = UnknownFalcon(rows, branch_io240=bit).run(start=0, budget=1)
            self.assertEqual(out["trace"]["branch_choices"][0]["bit0"], bit)

    def test_opt_in_concrete_aperture_write_is_recorded_and_read_back(self):
        rows = [
            {"pc": 0, "size": 4, "asm": "mov $r1 0x18132a70"},
            {"pc": 4, "size": 3, "asm": "mov $r2 0x12345678"},
            {"pc": 7, "size": 3, "asm": "st b32 D[$r1] $r2"},
            {"pc": 10, "size": 3, "asm": "ld b32 $r3 D[$r1]"},
            {"pc": 13, "size": 1, "asm": "exit"},
        ]
        out = UnknownFalcon(
            rows, inferred_fuc6_dmem_vm="tag-only",
            aperture_inputs={0x18132a70: 0xdeadbeef},
        ).run(start=0, budget=10)
        self.assertIn("unsupported exit", out["reason"])
        self.assertEqual(out["trace"]["aperture_writes"], [{
            "step": 3, "pc": 7, "address": 0x18132a70, "width": 32,
            "value": 0x12345678, "space": 2, "offset": 0x132a70,
        }])
        self.assertEqual(out["trace"]["own_write_reads"], [{
            "step": 4, "pc": 10, "address": 0x18132a70, "width": 32,
            "value": 0x12345678, "source": "own write",
        }])
        self.assertEqual(out["trace"]["pcs"][-3:], [7, 10, 13])

    def test_opt_in_unknown_aperture_write_value_or_address_still_stops(self):
        value_rows = [
            {"pc": 0, "size": 4, "asm": "mov $r1 0x18132a70"},
            {"pc": 4, "size": 3, "asm": "iord $r2 0x777"},
            {"pc": 7, "size": 3, "asm": "st b32 D[$r1] $r2"},
        ]
        address_rows = [
            {"pc": 0, "size": 3, "asm": "iord $r1 0x777"},
            {"pc": 3, "size": 4, "asm": "mov $r2 0x12345678"},
            {"pc": 7, "size": 3, "asm": "st b32 D[$r1] $r2"},
        ]
        for rows, sink in ((value_rows, "MMIO write value"), (address_rows, "address")):
            with self.subTest(sink=sink):
                out = UnknownFalcon(rows, inferred_fuc6_dmem_vm="tag-only").run(start=0, budget=10)
                self.assertIn("UNKNOWN", out["reason"])
                self.assertIn(sink, out["reason"])
                self.assertEqual(out["trace"]["aperture_writes"], [])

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
                         [(0x74, 0x30), (0x78, 0x20), (0x7c, 0x10),
                          (0x74, 0x30), (0x78, 0x20), (0x7c, 0x10)])      # $r0 is at the highest address

    def test_sethi_replaces_only_the_high_half(self):
        rows = [{"pc": 0, "size": 3, "asm": "mov $r9 -0x4ee"}, {"pc": 3, "size": 4, "asm": "sethi $r9 0x20000"}]
        emu = Falcon(rows)
        emu.run(budget=2)
        self.assertEqual(emu.regs[9], 0x2fb12)      # envydis prints the operand of sethi already shifted

    def test_mpush_puts_r0_at_the_highest_address(self):
        emu = Falcon([{"pc": 0, "size": 2, "asm": "mpush $r2"}], dmem_size=0x100)
        emu.sp, emu.regs[:3] = 0x80, [0x10, 0x20, 0x30]
        emu.run(budget=1)
        self.assertEqual([emu.read(a, 32, 0) for a in (0x74, 0x78, 0x7c)], [0x30, 0x20, 0x10])
        self.assertEqual(emu.sp, 0x74)

    def test_mpop_takes_r0_from_the_highest_address(self):
        emu = Falcon([{"pc": 0, "size": 2, "asm": "mpop $r2"}], dmem_size=0x100, dmem={0x74: 3, 0x78: 2, 0x7c: 1})
        emu.sp = 0x74
        emu.run(budget=1)
        self.assertEqual((emu.regs[:3], emu.sp), ([1, 2, 3], 0x80))

    def test_mpopadd_keeps_sp_aligned(self):
        for amount, sp in (("0x2", 0x84), ("0x7", 0x88), ("-0x2", 0x80), ("-0x8", 0x7c)):
            rows = [{"pc": 0, "size": 3, "asm": f"mpopadd $r0 {amount}"}]
            emu = Falcon(rows, dmem_size=0x100, dmem={0x80: 7})
            emu.sp = 0x80
            emu.run(budget=1)
            self.assertEqual((emu.regs[0], emu.sp), (7, sp), amount)

    def test_compare_and_branch_stops_where_the_immediate_is_not_established(self):
        def outcome(asm, size, bits=None):
            row = {"pc": 0, "size": size, "asm": asm}
            if bits:
                row["immediate_bits"] = bits
            return Falcon([row]).run(budget=1)["reason"]
        for case in (("bra b16 $r1 0x80 e 0x40", 4), ("bra b32 $r1 0x80 ne 0x40", 5, 8),
                     ("bra b32 $r1 0x8000 e 0x40", 5, 16), ("bra b8 $r1 0x180 e 0x40", 5, 16),
                     ("bra b8 $r1 0x1 e 0x40", 6), ("bra b32 $r1 0x80 e 0x40", 5), ("bra b8 $r1 0x1 e 0x40", 5)):
            self.assertIn("unsupported bra", outcome(*case), case)
        for case in (("bra b8 $r1 0x80 e 0x40", 4), ("bra b16 $r1 0x8000 e 0x40", 6), ("bra b32 $r1 0x7f e 0x40", 5),
                     ("bra b32 $r1 0x80 e 0x40", 5, 16), ("bra b32 $r1 0x7fff e 0x40", 6)):
            self.assertEqual(outcome(*case), "step budget", case)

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
        self.assertEqual(result["reason"], "unknown I/O port UC_CAPS (0x108) at PC 0x6")

    def test_iord_base_form_is_not_scaled(self):
        # Public fuc5 bytes cf 99 00 decode as IORI with BASE=$r9 and IDX=0.
        rows = [{"pc": 0, "size": 3, "asm": "iord $r9 I[$r9]"}]
        emu = Falcon(rows, io={0x108: 0x12345678})
        emu.regs[9] = 0x108
        result = emu.run()
        self.assertEqual(emu.regs[9], 0x12345678)
        self.assertEqual(result["trace"]["io"], [
            {"pc": 0, "op": "R", "port": 0x108, "value": 0x12345678}])

    def test_uc_caps_is_a_named_io_input(self):
        rows = [{"pc": 0, "size": 3, "asm": "iord $r1 I[$r2]"}]
        emu = Falcon(rows, uc_caps=0x400e0100)
        emu.regs[2] = 0x108
        out = emu.run()
        self.assertEqual(emu.regs[1], 0x400e0100)
        self.assertEqual(out["trace"]["io"][0]["port"], 0x108)

    def test_iord_register_index_form_scales_only_index(self):
        # envytools envydis IORR operand syntax and io.rst BASE + IDX * 4.
        rows = [{"pc": 0, "size": 3, "asm": "iord $r2 I[$r3+$r4*0x4]"}]
        emu = Falcon(rows, io={0x108: 0x12345678})
        emu.regs[3], emu.regs[4] = 0x100, 2
        emu.run()
        self.assertEqual(emu.regs[2], 0x12345678)

    def test_io_reads_consume_scripted_values_in_order(self):
        # kernel.fuc:rd32_wait polls MMIO_CTRL, then kernel.fuc:rd32 reads DATA.
        rows = [
            {"pc": 0, "size": 3, "asm": "iord $r1 I[$r2]"},
            {"pc": 3, "size": 3, "asm": "iord $r1 I[$r2]"},
        ]
        emu = Falcon(rows, io={0x108: [0x1000, 0]})
        emu.regs[2] = 0x108
        out = emu.run()
        self.assertEqual([x["value"] for x in out["trace"]["io"]], [0x1000, 0])

    def test_xcld_page_tags_and_translated_instruction_fetch(self):
        # envytools xfer.rst + vm.rst: xcld maps ext_offset>>8 to local/0x100,
        # then xcwait completes it and fetch resolves virtual to physical page.
        rows = [
            {"pc": 0, "size": 3, "asm": "mov $r1 0x200"},
            {"pc": 3, "size": 3, "asm": "mov $r2 0x100"},
            {"pc": 6, "size": 3, "asm": "xcld $r1 $r2"},
            {"pc": 9, "size": 1, "asm": "xcwait"},
            {"pc": 10, "size": 4, "asm": "bra 0x200"},
        ]
        def decode_page(_page, base):
            return [{"pc": base, "size": 3, "asm": "mov $r0 0x5"},
                    {"pc": base + 3, "size": 1, "asm": "exit"}]
        emu = Falcon(rows, external_code=bytes(0x300), decode_code_page=decode_page)
        out = emu.run(start=0)
        self.assertEqual(emu.regs[0], 5)
        self.assertIn("unsupported exit", out["reason"])
        self.assertEqual(emu.code_tlb[1], (2, 1))

    def test_mid_page_decode_uses_virtual_pc_for_relative_targets(self):
        # Physical page 1 holds virtual page 2. A PC-relative branch decoded
        # there must target virtual addresses (envydis computes POS + offset).
        rows = [{"pc": 0, "size": 4, "asm": "bra 0x203"}]
        code = bytearray(0x300)
        bases = []
        def decode_page(page, base):
            bases.append(base)
            # Stand-in decoder for "bra <POS + 0x10>" at every requested start.
            return [{"pc": base, "size": 3, "asm": f"bra 0x{base + 0x10:x}"}]
        emu = Falcon(rows, decode_code_page=decode_page, initial_code=bytes(code),
                     tlb_pages={1: (2, 1)})
        out = emu.run(start=0, budget=2)
        self.assertEqual(bases, [0x203])
        self.assertEqual(out["trace"]["pcs"], [0, 0x203])
        self.assertEqual(out["pc"], 0x213)

    def test_xcld_reload_drops_rows_of_previous_page_contents(self):
        rows = [
            {"pc": 0, "size": 3, "asm": "mov $r1 0x200"},
            {"pc": 3, "size": 3, "asm": "mov $r2 0x100"},
            {"pc": 6, "size": 3, "asm": "xcld $r1 $r2"},
            {"pc": 9, "size": 1, "asm": "xcwait"},
            {"pc": 10, "size": 4, "asm": "bra 0x205"},
        ]
        def decode_page(_page, base):
            return [{"pc": base, "size": 1, "asm": "exit"}]
        emu = Falcon(rows, external_code=bytes(0x300), decode_code_page=decode_page)
        # A row left from whatever the physical page held before the load.
        emu.physical_rows[0x105] = {"pc": 0x105, "size": 3, "asm": "mov $r0 0x7"}
        out = emu.run(start=0)
        self.assertNotIn(0x105, [k for k, v in emu.physical_rows.items() if v["asm"] == "mov $r0 0x7"])
        self.assertEqual(emu.regs[0], 0)
        self.assertIn("unsupported exit at PC 0x205", out["reason"])

    def test_instruction_crossing_page_fetches_second_page_through_tlb(self):
        # envytools vm.rst: an instruction may cross a page boundary; each page
        # is translated separately. Virtual pages 2,3 live in physical pages 5,1.
        code = bytearray(0x600)
        code[0x5fe:0x600] = b"\xaa\xbb"
        code[0x100:0x102] = b"\xcc\xdd"
        seen = []
        def decode(data, base):
            seen.append((bytes(data[:4]), base))
            if len(data) >= 4:
                return [{"pc": base, "size": 4, "asm": "mov $r1 0x4"}]
            return [{"pc": base, "size": 4, "asm": "?? ?? mov $r1 0x4 [incomplete]"}]
        rows = [{"pc": 0, "size": 4, "asm": "bra 0x2fe"}]
        emu = Falcon(rows, decode_code_page=decode, initial_code=bytes(code),
                     tlb_pages={5: (2, 1), 1: (3, 1)})
        out = emu.run(start=0, budget=2)
        self.assertEqual(seen[0], (b"\xaa\xbb\xcc\xdd", 0x2fe))
        self.assertEqual(emu.regs[1], 4)
        self.assertEqual(out["trace"]["pcs"], [0, 0x2fe])
        # Same instruction with the second page unmapped: fetch trap on that page.
        emu = Falcon(rows, decode_code_page=decode, initial_code=bytes(code), tlb_pages={5: (2, 1), 1: (0, 0)})
        out = emu.run(start=0, budget=2)
        self.assertIn("code TLB fetch trap at PC 0x300: no hit", out["reason"])
        self.assertIn("crosses into the faulting page", out["reason"])

    def test_vector_registers_are_stored_without_delivery(self):
        # envytools isa.rst/intr.rst: $iv0, $iv1 and $tv hold vector addresses;
        # mov $flags loads the documented bitfields without interrupt delivery.
        rows = [
            {"pc": 0, "size": 4, "asm": "mov $r9 0x5ad8"},
            {"pc": 4, "size": 3, "asm": "mov $tv $r9"},
            {"pc": 7, "size": 3, "asm": "mov $iv0 $r9"},
            {"pc": 10, "size": 3, "asm": "mov $r1 $tv"},
            {"pc": 13, "size": 3, "asm": "mov $flags $r9"},
        ]
        emu = Falcon(rows)
        out = emu.run()
        self.assertEqual((emu.special["tv"], emu.special["iv0"], emu.regs[1]), (0x5ad8, 0x5ad8, 0x5ad8))
        self.assertEqual(emu.flags, {"c": False, "o": True, "s": False, "z": True})
        self.assertEqual(emu.predicates, [False, False, False, True, True, False, True, True])
        self.assertEqual(out["reason"], "no instruction row at PC 0x10")

    def test_mov_flags_both_directions(self):
        # envytools isa.rst $flags bits: p0-7, c=8, o=9, s=10, z=11.
        emu = Falcon([{"pc": 0, "size": 3, "asm": "mov $r1 $flags"}])
        emu.flags.update(c=True, z=True)
        emu.predicates[1] = True
        emu.run()
        self.assertEqual(emu.regs[1], 0x902)
        emu = Falcon([{"pc": 0, "size": 3, "asm": "mov $flags $r1"}])
        emu.regs[1] = 0x100
        emu.run()
        self.assertEqual(emu.flags, {"c": True, "o": False, "s": False, "z": False})
        self.assertEqual(emu.predicates, [False] * 8)

    def test_flag_bit_clear_and_interrupt_enable_flag_set(self):
        # envytools isa.rst $flags bits; intr.rst delivery requires a pending
        # active enabled interrupt, which this executor never has.
        rows = [
            {"pc": 0, "size": 3, "asm": "bset $flags p3"},
            {"pc": 3, "size": 3, "asm": "bclr $flags ie0"},
            {"pc": 6, "size": 3, "asm": "btgl $flags z"},
            {"pc": 9, "size": 3, "asm": "bset $flags ie1"},
        ]
        emu = Falcon(rows)
        out = emu.run()
        self.assertTrue(emu.predicates[3])
        self.assertFalse(emu.control_flags["ie0"])
        self.assertTrue(emu.flags["z"])
        self.assertTrue(emu.control_flags["ie1"])
        self.assertEqual(out["reason"], "no instruction row at PC 0xc")
        self.assertEqual(out["trace"]["pcs"], [0, 3, 6, 9])

    def test_sext_follows_arith_rst(self):
        # envytools arith.rst sext: sign bit index SRC2 & 0x1f; sets s and z.
        rows = [{"pc": 0, "size": 3, "asm": "sext $r15 $r0 0xf"},
                {"pc": 3, "size": 3, "asm": "sext $r14 $r1 0x27"}]
        emu = Falcon(rows)
        emu.regs[0], emu.regs[1] = 0x12348001, 0xff7f
        emu.run()
        self.assertEqual(emu.regs[15], 0xffff8001)
        self.assertEqual(emu.regs[14], 0x7f)   # bit 0x27 & 0x1f = 7 is clear
        self.assertEqual((emu.flags["s"], emu.flags["z"]), (False, False))

    def test_sleep_is_nop_when_flag_clear_and_stops_when_set(self):
        # envytools proc.rst sleep: nop if the flag is clear; otherwise SLEEPING.
        emu = Falcon([
            {"pc": 0, "size": 3, "asm": "sleep $p0"},
            {"pc": 3, "size": 3, "asm": "mov $r1 0x1"},
            {"pc": 6, "size": 3, "asm": "sleep $p0"},
        ])
        emu.run()
        self.assertEqual(emu.regs[1], 1)
        emu.predicates[0] = True
        emu.pc = 6
        out = emu.run(budget=2)
        self.assertIn("SLEEPING state, which is not modelled", out["reason"])

    def test_ins_bitfield_sets_no_flags(self):
        # envytools arith.rst ins: insert SRC1 low bits into DST field low..high.
        emu = Falcon([{"pc": 0, "size": 3, "asm": "ins $r1 $r2 0x3:0x7"}])
        emu.regs[1], emu.regs[2] = 0x12345678, 0x7
        emu.flags.update(c=True, o=True, s=True, z=True)
        emu.run()
        self.assertEqual(emu.regs[1], 0x12345638)
        self.assertEqual(emu.flags, {"c": True, "o": True, "s": True, "z": True})

    def test_setf_flags_from_value(self):
        # envytools arith.rst setf: o=0, s/z from SRC; carry is unchanged.
        emu = Falcon([{"pc": 0, "size": 2, "asm": "setf b32 $r1"}])
        emu.regs[1] = 0x80000000
        emu.flags.update(c=True, o=True, z=True)
        emu.run()
        self.assertEqual(emu.flags, {"c": True, "o": False, "s": True, "z": False})

    def test_unary_sized_ops_follow_arith_rst(self):
        # envytools arith.rst not/neg/hswap: sized, set o, s, z; neg o on 1 << (sz-1).
        rows = [{"pc": 0, "size": 2, "asm": "neg b16 $r15 $r15"},
                {"pc": 2, "size": 2, "asm": "not b8 $r1 $r2"},
                {"pc": 4, "size": 2, "asm": "hswap b32 $r3 $r3"},
                {"pc": 6, "size": 2, "asm": "neg b8 $r4 $r4"}]
        emu = Falcon(rows)
        emu.regs[15], emu.regs[1], emu.regs[2], emu.regs[3], emu.regs[4] = 0xabcd0001, 0x11223344, 0x0f, 0x12345678, 0x80
        emu.run()
        self.assertEqual(emu.regs[15], 0xabcdffff)
        self.assertEqual(emu.regs[1], 0x112233f0)
        self.assertEqual(emu.regs[3], 0x56781234)
        self.assertEqual(emu.regs[4], 0x80)
        self.assertEqual((emu.flags["o"], emu.flags["s"], emu.flags["z"]), (True, True, False))

    def test_sp_based_load_and_store(self):
        # envytools data.rst / envydis DATA*SP operands: D[$sp+imm].
        rows = [{"pc": 0, "size": 3, "asm": "st b32 D[$sp+0x24] $r10"},
                {"pc": 3, "size": 3, "asm": "ld b16 $r1 D[$sp+0x24]"}]
        emu = Falcon(rows)
        emu.sp, emu.regs[10] = 0x6000, 0x12345678
        emu.run()
        self.assertEqual(emu.trace["dmem"][0]["address"], 0x6024)
        self.assertEqual(emu.regs[1], 0x5678)

    def test_unknown_opcode_stops_with_its_own_reason(self):
        rows = [{"pc": 0, "size": 3, "asm": "??? $r9 $r14 [unknown: 00 00 07] [unknown instruction]"}]
        out = Falcon(rows).run()
        self.assertIn("opcode without known semantics", out["reason"])
        self.assertEqual(out["trace"]["pcs"], [])

    def _fuc6_rows(self):
        # fa/7 $r9 $r14 (bytes fa 9e 07) then f9/3 $r9 (bytes f9 93), then a load.
        code = bytes([0xfa, 0x9e, 0x07, 0xf9, 0x93]) + bytes(0x100 - 5)
        rows = [{"pc": 0, "size": 3, "asm": "??? $r9 $r14 [unknown: 00 00 07] [unknown instruction]"},
                {"pc": 3, "size": 2, "asm": "??? $r9 [unknown: 00 03] [unknown instruction]"},
                {"pc": 5, "size": 3, "asm": "ld b32 $r1 D[$r2]"}]
        return rows, code

    def test_fuc6_encodings_stop_unless_an_inferred_candidate_is_selected(self):
        rows, code = self._fuc6_rows()
        out = Falcon(rows, initial_code=code).run()
        self.assertIn("opcode without known semantics", out["reason"])
        self.assertNotIn("inferred_semantics", out)
        with self.assertRaises(ValueError):
            Falcon(rows, initial_code=code, inferred_fuc6_dmem_vm="established")

    def test_inferred_fuc6_candidates_are_labelled_and_differ_only_in_translation(self):
        rows, code = self._fuc6_rows()
        results = {}
        for candidate in Falcon.INFERRED_FUC6_DMEM_VM:
            emu = Falcon(rows, initial_code=code, dmem={0x300: 0x11, 0x500: 0x22},
                         inferred_fuc6_dmem_vm=candidate)
            emu.regs[9], emu.regs[14], emu.regs[2] = 0x500, 3, 0x500
            out = emu.run(budget=3)
            self.assertTrue(out["inferred_semantics"].startswith("INFERRED, NOT ESTABLISHED"))
            self.assertTrue(out["reason"].startswith(f"[inferred {candidate}]"))
            self.assertEqual(emu.dmem_tags.get(3), 5 if candidate != "tag-invalidate-translate" else 5)
            results[candidate] = (emu.regs[1], out["reason"])
        # tag-only: physical D[0x500]; translate: virtual page 5 -> physical page 3.
        self.assertEqual(results["tag-only"][0], 0x22)
        self.assertEqual(results["tag-translate"][0], 0x11)
        emu = Falcon(rows, initial_code=code, dmem={0x300: 0x11}, inferred_fuc6_dmem_vm="tag-translate")
        emu.regs[9], emu.regs[14], emu.regs[2] = 0x500, 3, 0x600
        self.assertIn("DMEM translation miss at PC 0x5: D[0x600]", emu.run(budget=3)["reason"])

    def test_inferred_high_address_requires_aperture_enable_and_stops(self):
        base = [
            {"pc": 0, "size": 3, "asm": "mov $r1 0x14000a00"},
            {"pc": 3, "size": 3, "asm": "mov $r2 0x164"},
            {"pc": 6, "size": 3, "asm": "mov $r3 0x107a6"},
            {"pc": 9, "size": 3, "asm": "iowrs I[$r2] $r3"},
            {"pc": 12, "size": 3, "asm": "ld b32 $r4 D[$r1]"},
        ]
        emu = Falcon(base, inferred_fuc6_dmem_vm="tag-translate")
        out = emu.run(start=0, budget=10)
        self.assertEqual(out["steps"], 5)
        self.assertTrue(emu.inferred_aperture_enabled)
        self.assertTrue(out["reason"].startswith("[inferred tag-translate] "))
        for text in ("external register access through the aperture",
                     "I/O 0x164 bit 16 is 1", "read32 D[0x14000a00]",
                     "bit28 set, space 1, offset 0xa00",
                     "aperture data path not modelled", "no register value supplied"):
            self.assertIn(text, out["reason"])
        self.assertEqual(out["trace"]["dmem"], [])
        write_rows = [
            {"pc": 0, "size": 3, "asm": "mov $r1 0x14000a00"},
            {"pc": 3, "size": 3, "asm": "mov $r2 0x164"},
            {"pc": 6, "size": 3, "asm": "mov $r3 0x10000"},
            {"pc": 9, "size": 3, "asm": "iowrs I[$r2] $r3"},
            {"pc": 12, "size": 3, "asm": "st b32 D[$r1] $r4"},
        ]
        out = Falcon(write_rows, inferred_fuc6_dmem_vm="tag-only").run(start=0, budget=10)
        self.assertIn("external register access through the aperture", out["reason"])
        self.assertIn("write32 D[0x14000a00]", out["reason"])
        self.assertIn("I/O 0x164 bit 16 is 1", out["reason"])
        self.assertEqual(out["trace"]["dmem"], [])
        # Disabled aperture: same stop classification, with bit16 reported clear.
        disabled = [{"pc": 0, "size": 3, "asm": "mov $r1 0x14000a00"},
                    {"pc": 3, "size": 3, "asm": "ld b32 $r4 D[$r1]"}]
        out = Falcon(disabled, inferred_fuc6_dmem_vm="tag-only").run(start=0, budget=10)
        self.assertIn("I/O 0x164 bit 16 is 0", out["reason"])
        self.assertIn("external register access through the aperture", out["reason"])
        self.assertEqual(out["steps"], 2)
        # The default option keeps its original non-inferred DMEM fault.
        out = Falcon(disabled).run(start=0, budget=10)
        self.assertIn("DMEM fault", out["reason"])
        self.assertNotIn("aperture", out["reason"])

    def test_inferred_va_bound_and_width_classification(self):
        high = [{"pc": 0, "size": 3, "asm": "mov $r1 0x1000000"},
                {"pc": 3, "size": 3, "asm": "ld b32 $r4 D[$r1]"}]
        out = Falcon(high, inferred_fuc6_dmem_vm="tag-translate").run(start=0, budget=5)
        self.assertIn("DMEM virtual address above inferred VA bound 0x1000000", out["reason"])
        self.assertIn("read32 D[0x1000000]", out["reason"])
        narrow = [{"pc": 0, "size": 3, "asm": "mov $r1 0x14000a00"},
                  {"pc": 3, "size": 3, "asm": "mov $r2 0x164"},
                  {"pc": 6, "size": 3, "asm": "mov $r3 0x10000"},
                  {"pc": 9, "size": 3, "asm": "iowrs I[$r2] $r3"},
                  {"pc": 12, "size": 3, "asm": "ld b8 $r4 D[$r1]"}]
        out = Falcon(narrow, inferred_fuc6_dmem_vm="tag-translate").run(start=0, budget=10)
        self.assertIn("external register access through the aperture", out["reason"])
        self.assertIn("non-32-bit high-aperture access is unestablished", out["reason"])

    def test_gv100_trace_inputs_opt_in_serves_only_observed_reads(self):
        # OPT-IN experiment: supply only the recorded static GV100 reads and
        # stop at the first unsupported aperture access (PBUS+0x70).
        rows = [
            {"pc": 0, "size": 3, "asm": "mov $r1 0x14000a00"},
            {"pc": 3, "size": 3, "asm": "mov $r2 0x164"},
            {"pc": 6, "size": 3, "asm": "mov $r3 0x107a6"},
            {"pc": 9, "size": 3, "asm": "iowrs I[$r2] $r3"},
            {"pc": 12, "size": 3, "asm": "ld b32 $r4 D[$r1]"},
            {"pc": 15, "size": 3, "asm": "mov $r1 0x14001070"},
            {"pc": 18, "size": 3, "asm": "ld b32 $r5 D[$r1]"},
        ]
        out = Falcon(rows, inferred_fuc6_dmem_vm="tag-only").run(start=0, budget=10)
        self.assertIn("read32 D[0x14000a00]", out["reason"])
        self.assertNotIn("aperture_inputs", out["trace"])
        out = Falcon(rows, inferred_fuc6_dmem_vm="tag-only",
                     gv100_trace_inputs=True).run(start=0, budget=10)
        self.assertEqual(out["steps"], 7)
        self.assertIn("read32 D[0x14001070]", out["reason"])
        self.assertIn("external register access through the aperture", out["reason"])
        self.assertIn("gv100_trace_inputs", out)
        self.assertIn("nvdriver reports/original-mmiotrace-b3-first/b3-bar0.txt", out["gv100_trace_inputs"])
        self.assertIn("not distributed with vbios-lab", out["gv100_trace_inputs"])
        events = out["trace"]["aperture_inputs"]
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["pc"], events[0]["address"], events[0]["value"],
                          events[0]["register"], events[0]["trace_lines"]),
                         (12, 0x14000a00, 0x140a1000, "PMC.NEW_ID (NV_PMC_BOOT_42)", [5, 8]))
        rows_pci = rows[:4] + [{"pc": 12, "size": 3, "asm": "ld b32 $r4 D[$r1]"}]
        rows_pci[0] = {"pc": 0, "size": 3, "asm": "mov $r1 0x14088000"}
        out = Falcon(rows_pci, inferred_fuc6_dmem_vm="tag-only",
                     gv100_trace_inputs=True).run(start=0, budget=10)
        self.assertEqual(out["trace"]["aperture_inputs"][0]["value"], 0x1db510de)
        # Writes are never supplied; enabling without the inferred model is an error.
        write_rows = rows[:4] + [{"pc": 12, "size": 3, "asm": "st b32 D[$r1] $r4"}]
        out = Falcon(write_rows, inferred_fuc6_dmem_vm="tag-only",
                     gv100_trace_inputs=True).run(start=0, budget=10)
        self.assertIn("write32 D[0x14000a00]", out["reason"])
        self.assertNotIn("aperture_inputs", out["trace"])
        with self.assertRaises(ValueError):
            Falcon(rows, gv100_trace_inputs=True)

    def test_incomplete_decode_stops(self):
        rows = [{"pc": 0, "size": 3, "asm": "?? ?? B bra b32 $r10 0x0 e 0x0 [incomplete]"}]
        out = Falcon(rows).run()
        self.assertIn("incomplete instruction decode at PC 0x0", out["reason"])
        self.assertEqual(out["trace"]["pcs"], [])

    def test_code_fetch_unmapped_page_reports_vm_no_hit(self):
        rows = [
            {"pc": 0, "size": 4, "asm": "bra 0x100"},
            {"pc": 0x100, "size": 3, "asm": "mov $r0 0x1"},
        ]
        out = Falcon(rows, tlb_pages={1: (0, 0)}).run(start=0)
        self.assertIn("no hit (tstatus 0xa)", out["reason"])

    def test_division_zero_and_unsigned_quotient(self):
        # envytools arith.rst and nouveau kernel.fuc:ticks_to_us.
        rows = [{"pc": 0, "size": 3, "asm": "div $r1 $r2 $r3"}]
        emu = Falcon(rows)
        emu.regs[2], emu.regs[3] = 0xffffffff, 324
        emu.run()
        self.assertEqual(emu.regs[1], 0xffffffff // 324)
        emu = Falcon(rows)
        emu.regs[2], emu.regs[3] = 17, 0
        emu.run()
        self.assertEqual(emu.regs[1], 0xffffffff)

    def test_dmem_register_index_scales_by_access_width(self):
        # envytools data.rst: BASE + IDX * (sz/8).
        rows = [{"pc": 0, "size": 3, "asm": "ld b32 $r1 D[$r2+$r3]"}]
        emu = Falcon(rows, dmem={0x28: 0x12345678})
        emu.regs[2], emu.regs[3] = 0x20, 2
        emu.run()
        self.assertEqual(emu.regs[1], 0x12345678)

    def test_shift_with_carry_instructions(self):
        # envytools arith.rst: shlc/shrc shift in carry as the first bit, rest 0.
        emu = Falcon([{"pc": 0, "size": 3, "asm": "shlc b32 $r1 0x1"}])
        emu.regs[1] = 0x40000001
        emu.flags["c"] = True
        emu.run()
        self.assertEqual(emu.regs[1], 0x80000003)
        self.assertEqual(emu.flags, {"c": False, "o": False, "s": True, "z": False})
        emu = Falcon([{"pc": 0, "size": 3, "asm": "shrc b16 $r4 0x1"}])
        emu.regs[4] = 0x12348001
        emu.flags["c"] = True
        emu.run()
        self.assertEqual(emu.regs[4], 0x1234c000)
        self.assertEqual(emu.flags, {"c": True, "o": False, "s": True, "z": False})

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

    def test_public_arith_fuc_multiply_accumulate_rows(self):
        # nouveau arith.fuc:mulu32_32_64 uses these mulu/add/adc forms.
        rows = [
            {"pc": 0, "size": 3, "asm": "mulu $r3 $r1 $r2"},
            {"pc": 3, "size": 3, "asm": "add b32 $r12 $r3"},
            {"pc": 6, "size": 3, "asm": "adc b32 $r11 $r4"},
        ]
        emu = Falcon(rows)
        emu.regs[1], emu.regs[2] = 2, 3
        emu.regs[12], emu.regs[11], emu.regs[4] = 0xfffffffc, 0xfffffffe, 1
        emu.run()
        self.assertEqual(emu.regs[3], 6)
        self.assertEqual((emu.regs[11] << 32) | emu.regs[12], 2)

    def test_cmpu_and_unsigned_branch_conditions(self):
        # envytools arith.rst cmpu and branch.rst b/ae conditions.
        rows = [
            {"pc": 0, "size": 3, "asm": "cmpu $r1 $r2"},
            {"pc": 3, "size": 4, "asm": "bra b 0x10"},
            {"pc": 7, "size": 3, "asm": "mov $r0 0x2"},
            {"pc": 0x10, "size": 3, "asm": "mov $r0 0x1"},
        ]
        emu = Falcon(rows)
        emu.regs[1], emu.regs[2] = 4, 5
        emu.run()
        self.assertEqual(emu.regs[0], 1)

    def test_bit_manipulation_register_and_immediate_forms(self):
        # envytools arith.rst bset/bclr/btgl register/immediate forms.
        emu = Falcon([
            {"pc": 0, "size": 3, "asm": "bset $r1 $r2"},
            {"pc": 3, "size": 3, "asm": "bclr $r1 0x2"},
            {"pc": 6, "size": 3, "asm": "btgl $r1 $r2"},
        ])
        emu.regs[1], emu.regs[2] = 0x0, 0x3
        emu.run()
        self.assertEqual(emu.regs[1], 0x0)  # 0x8 -> clear bit2 -> btgl bit3 -> 0
        emu = Falcon([{"pc": 0, "size": 3, "asm": "btgl $r1 0x4"}])
        emu.regs[1] = 0x0
        emu.run()
        self.assertEqual(emu.regs[1], 0x10)

    def test_xbit_register_and_immediate_forms(self):
        # envytools arith.rst xbit R1,R2,I8 and R3,R2,R1 forms.
        emu = Falcon([{"pc": 0, "size": 3, "asm": "xbit $r1 $r2 0x7"}])
        emu.regs[2] = 0x80
        emu.flags["z"] = True
        emu.run()
        self.assertEqual(emu.regs[1], 1)
        self.assertEqual((emu.flags["s"], emu.flags["z"]), (False, False))
        emu = Falcon([{"pc": 0, "size": 3, "asm": "xbit $r1 $r2 $r3"}])
        emu.regs[2], emu.regs[3] = 0x80, 8
        emu.run()
        self.assertEqual(emu.regs[1], 0)
        self.assertEqual((emu.flags["s"], emu.flags["z"]), (False, True))

    def test_xbit_reads_named_flag(self):
        # envytools arith.rst: xbit from $flags writes bit 0 to DST.
        emu = Falcon([{"pc": 0, "size": 3, "asm": "xbit $r1 $flags z"}])
        emu.flags["z"] = True
        emu.run()
        self.assertEqual(emu.regs[1], 1)
        self.assertTrue(emu.flags["z"] is False)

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

    def test_ret_reads_stack_address_without_tracked_call(self):
        # envytools branch.rst ret: $pc = LD(32, $sp); $sp += 4.
        emu = Falcon([
            {"pc": 0, "size": 3, "asm": "mov $r1 0x8"},
            {"pc": 3, "size": 2, "asm": "push $r1"},
            {"pc": 5, "size": 1, "asm": "ret"},
            {"pc": 6, "size": 1, "asm": "exit"},
            {"pc": 8, "size": 3, "asm": "mov $r0 0x5"},
        ])
        emu.sp = 0x80
        emu.run()
        self.assertEqual((emu.regs[0], emu.sp), (5, 0x80))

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

    def test_stack_pointer_add_register_form(self):
        # envytools data.rst add $sp, R2: $sp += SRC, stack pointer aligned.
        emu = Falcon([{"pc": 0, "size": 2, "asm": "add $sp $r1"}])
        emu.sp, emu.regs[1] = 0x80, 0x7
        emu.run()
        self.assertEqual(emu.sp, 0x84)

    def test_sp_forces_low_two_bits_clear_per_envytools_stack_rule(self):
        rows = [{"pc": 0, "size": 3, "asm": "mov $sp $r1"}]
        emu = Falcon(rows, dmem_size=0x100)
        emu.regs[1] = 0x83
        emu.run()
        self.assertEqual(emu.sp, 0x80)

    def test_envydis_negative_immediates_for_cmp_cmps_muls(self):
        # envytools arith.rst: cmp/cmps/muls immediates are sign-extended and
        # envydis prints them as -0x...; cmps affects only c and z.
        emu = Falcon([
            {"pc": 0, "size": 3, "asm": "mov $r2 0x2"},
            {"pc": 3, "size": 4, "asm": "muls $r3 $r2 -0x1"},
            {"pc": 7, "size": 3, "asm": "cmp b32 $r2 -0x1"},
        ])
        emu.run()
        self.assertEqual(emu.regs[3], 0xfffffffe)
        self.assertEqual(emu.flags, {"c": True, "o": False, "s": False, "z": False})
        emu = Falcon([
            {"pc": 0, "size": 3, "asm": "mov $r1 0x1"},
            {"pc": 3, "size": 3, "asm": "cmps b32 $r1 -0x1"},
        ])
        emu.flags.update(c=True, o=True, s=True)
        emu.run()
        self.assertEqual(emu.flags, {"c": False, "o": True, "s": True, "z": False})

    def test_two_register_muls_signed_16x16_to_32_vectors(self):
        # envytools docs/hw/falcon/arith.rst: DST aliases SRC1 for the
        # R2,R2,R1 form; operands are signed low 16 bits and all 32 product
        # bits are retained. Hand-computed signed vectors exercise negatives.
        for lhs, rhs, expected in (
            (0x8000, 0x0002, 0xffff0000),  # -32768 * 2
            (0xffff, 0x8000, 0x00008000),  # -1 * -32768
            (0x8000, 0x8000, 0x40000000),  # -32768 * -32768
        ):
            with self.subTest(lhs=hex(lhs), rhs=hex(rhs)):
                emu = Falcon([
                    {"pc": 0, "size": 3, "asm": f"mov $r1 {hex(lhs)}"},
                    {"pc": 3, "size": 3, "asm": f"mov $r2 {hex(rhs)}"},
                    {"pc": 6, "size": 3, "asm": "muls $r1 $r2"},
                ])
                emu.flags.update(c=True, o=True, s=True, z=True)
                emu.run()
                self.assertEqual(emu.regs[1], expected)
                self.assertEqual(emu.flags, {"c": True, "o": True, "s": True, "z": True})

    def test_envydis_predicate_operand_spellings(self):
        # envydis prints predicate operands as $pN and inverted branches as
        # "bra not $pX" (envytools branch.rst/isa.rst); bare pN stays accepted.
        emu = Falcon([
            {"pc": 0, "size": 3, "asm": "bset $flags $p2"},
            {"pc": 3, "size": 3, "asm": "xbit $r1 $flags $p2"},
            {"pc": 6, "size": 3, "asm": "bclr $flags $p2"},
            {"pc": 9, "size": 3, "asm": "xbit $r2 $flags $p2"},
        ])
        emu.run()
        self.assertEqual((emu.regs[1], emu.regs[2], emu.predicates[2]), (1, 0, False))
        for asm, preds, expected in (
                ("bra $p1 0x7", {1: True}, 2),
                ("bra not $p1 0x7", {1: False}, 2),
                ("bra not $p1 0x7", {1: True}, 1),
                ("bra $p1 0x7", {1: False}, 1)):
            emu = Falcon([
                {"pc": 0, "size": 4, "asm": asm},
                {"pc": 4, "size": 3, "asm": "mov $r0 0x1"},
                {"pc": 7, "size": 3, "asm": "mov $r0 0x2"},
            ])
            for i, v in preds.items():
                emu.predicates[i] = v
            emu.run(budget=2)
            self.assertEqual(emu.regs[0], expected, asm)

    def test_conditional_branch_obeys_zero_flag(self):
        # envytools/docs/hw/falcon/branch.rst defines a condition operand.
        rows = [
            {"pc": 0, "size": 4, "asm": "bra z 0x10"},
            {"pc": 4, "size": 3, "asm": "mov $r0 0x2"},
            {"pc": 0x10, "size": 3, "asm": "mov $r0 0x1"},
        ]
        emu = Falcon(rows)
        emu.run()
        self.assertEqual(emu.regs[0], 2)

    def test_sized_clear_preserves_unmodified_high_bits(self):
        # envytools arith.rst intro: for b8/b16 sized instructions the high
        # 24/16 bits of the destination are unmodified. The dependency shadow
        # must agree: the upper bytes keep their UNKNOWN dependency, the low
        # byte is known zero.
        emu = Falcon([{"pc": 0, "size": 2, "asm": "clear b8 $r1"}])
        emu.regs[1] = 0x12345678
        emu.run(budget=1)
        self.assertEqual(emu.regs[1], 0x12345600)
        emu = Falcon([{"pc": 0, "size": 2, "asm": "clear b16 $r1"}])
        emu.regs[1] = 0x12345678
        emu.run(budget=1)
        self.assertEqual(emu.regs[1], 0x12340000)

        rows = [
            {"pc": 0, "size": 5, "asm": "mov $r1 0x12340000"},
            {"pc": 5, "size": 3, "asm": "iord $r2 0x240"},
            {"pc": 8, "size": 3, "asm": "mov b16 $r1 $r2"},
            {"pc": 0xb, "size": 2, "asm": "clear b8 $r1"},
            {"pc": 0xd, "size": 3, "asm": "and $r4 $r1 0x100"},
            {"pc": 0x10, "size": 2, "asm": "bra z 0x18"},
            {"pc": 0x12, "size": 2, "asm": "bra 0x18"},
            {"pc": 0x18, "size": 2, "asm": "exit"},
        ]
        out = UnknownFalcon(rows).run(start=0, budget=7)
        self.assertIn("UNKNOWN", out["reason"])
        self.assertIn("branch condition", out["reason"])
        # a b32 clear drops the whole token
        rows[3] = {"pc": 0xb, "size": 2, "asm": "clear b32 $r1"}
        out = UnknownFalcon(rows).run(start=0, budget=7)
        self.assertNotIn("UNKNOWN", out["reason"] or "")

    def test_ret_with_unknown_return_address_stops(self):
        # A return address read from DMEM as UNKNOWN must not become the
        # concrete stand-in 0 and continue.
        rows = [
            {"pc": 0x0, "size": 3, "asm": "mov $r1 0x100"},
            {"pc": 0x3, "size": 3, "asm": "iord $r2 0x240"},
            {"pc": 0x6, "size": 3, "asm": "st b32 D[$r1] $r2"},
            {"pc": 0x9, "size": 3, "asm": "mov $sp $r1"},
            {"pc": 0xc, "size": 2, "asm": "ret"},
            {"pc": 0xe, "size": 2, "asm": "exit"},
        ]
        out = UnknownFalcon(rows).run(start=0, budget=5)
        self.assertIn("UNKNOWN", out["reason"])
        self.assertIn("return address", out["reason"])

    def test_unconsumed_unknown_read_is_never_left_pending(self):
        # The token read for an unknown return address used to stay in
        # pending_unknown and be attached to the next instruction's
        # destination. It must not survive the instruction that produced it.
        rows = [
            {"pc": 0x0, "size": 3, "asm": "mov $r1 0x100"},
            {"pc": 0x3, "size": 3, "asm": "iord $r2 0x240"},
            {"pc": 0x6, "size": 3, "asm": "st b32 D[$r1] $r2"},
            {"pc": 0x9, "size": 3, "asm": "mov $sp $r1"},
            {"pc": 0xc, "size": 2, "asm": "ret"},
        ]
        emu = UnknownFalcon(rows)
        emu.run(start=0, budget=5)
        self.assertIsNone(emu.pending_unknown)

    def test_sext_two_operand_flags_keep_destination_dependency(self):
        # arith.rst: sext R2, I8 reads the old destination as SRC1 and sets
        # s/z from the result, so an UNKNOWN destination must taint them.
        rows = [
            {"pc": 0x0, "size": 3, "asm": "iord $r1 0x240"},
            {"pc": 0x3, "size": 3, "asm": "sext $r1 0x1f"},
            {"pc": 0x6, "size": 2, "asm": "bra s 0x10"},
            {"pc": 0x8, "size": 2, "asm": "bra 0x10"},
            {"pc": 0x10, "size": 2, "asm": "exit"},
        ]
        out = UnknownFalcon(rows).run(start=0, budget=5)
        self.assertIn("UNKNOWN", out["reason"])
        self.assertIn("branch condition", out["reason"])

    def test_two_register_mulu_alias_matches_arith_rst(self):
        # arith.rst lists the R2,R2,R1 form for both multiplies: DST aliases
        # SRC1, inputs are the low 16 bits, 16x16 -> 32, no flags.
        emu = Falcon([{"pc": 0, "size": 3, "asm": "mulu $r1 $r2"}])
        emu.regs[1], emu.regs[2] = 0xffff, 0xffff
        emu.flags["c"] = True
        emu.run(budget=1)
        self.assertEqual(emu.regs[1], 0xfffe0001)
        self.assertTrue(emu.flags["c"])
        emu = Falcon([{"pc": 0, "size": 3, "asm": "muls $r1 $r2"}])
        emu.regs[1], emu.regs[2] = 0x8001, 0x2
        emu.run(budget=1)
        self.assertEqual(emu.regs[1], (-0x7fff * 2) & 0xffffffff)

    def test_xcld_stops_when_external_base_or_port_is_not_modelled(self):
        rows = [
            {"pc": 0, "size": 5, "asm": "mov $r1 0x0"},
            {"pc": 5, "size": 3, "asm": "mov $r2 0x0"},
            {"pc": 8, "size": 2, "asm": "xcld $r1 $r2"},
        ]
        emu = Falcon(rows, external_code=bytes(0x200),
                     decode_code_page=lambda code, base: [])
        emu.special["xcbase"] = 1
        out = emu.run(start=0, budget=3)
        self.assertIn("external base/port is not modelled", out["reason"])
        emu = Falcon(rows, external_code=bytes(0x200),
                     decode_code_page=lambda code, base: [])
        emu.special["xtargets"] = 2
        out = emu.run(start=0, budget=3)
        self.assertIn("external base/port is not modelled", out["reason"])
        emu = Falcon(rows, external_code=bytes(0x200),
                     decode_code_page=lambda code, base: [])
        out = emu.run(start=0, budget=3)
        self.assertNotIn("external base/port", out["reason"])

    def test_vtlb_multihit_reports_last_physical_page_per_vm_rst(self):
        # vm.rst VTLB: phys = i on every match, so the multihit result carries
        # the last matching physical page; bit 30 marks the multihit.
        emu = Falcon([{"pc": 0, "size": 3, "asm": "vtlb $r1 $r2"}],
                     tlb_pages={3: (5, 1), 5: (5, 1)})
        emu.regs[2] = 0x0500
        emu.run(budget=1)
        self.assertEqual(emu.regs[1], 5 | (1 << 24) | 0x40000000)

    def test_itlb_keeps_secret_page_per_vm_rst(self):
        # vm.rst ITLB: a page containing secret code cannot be cleared.
        emu = Falcon([{"pc": 0, "size": 2, "asm": "itlb $r1"}], tlb_pages={7: (3, 4)})
        emu.regs[1] = 7
        emu.run(budget=1)
        self.assertIn(7, emu.code_tlb)
        emu = Falcon([{"pc": 0, "size": 2, "asm": "itlb $r1"}], tlb_pages={7: (3, 1)})
        emu.regs[1] = 7
        emu.run(budget=1)
        self.assertNotIn(7, emu.code_tlb)

    def test_every_result_carries_the_exploratory_evidence_label(self):
        for emu in (Falcon([{"pc": 0, "size": 2, "asm": "exit"}]),
                    UnknownFalcon([{"pc": 0, "size": 3, "asm": "iord $r1 0x240"}],
                                  inferred_fuc6_dmem_vm="tag-only")):
            out = emu.run(start=0, budget=1)
            self.assertEqual(out["evidence"],
                             "EXPLORATORY EXECUTION [E]: interpreter result, not hardware behaviour")

if __name__ == "__main__":
    unittest.main()
