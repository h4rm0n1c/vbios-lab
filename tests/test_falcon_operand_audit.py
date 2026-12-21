import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
from falcon_unknown import UnknownFalcon


class FalconOperandAuditTests(unittest.TestCase):
    def test_sized_byte_dependency_cases(self):
        cases = (
            # A b8 reader must ignore a token confined to source upper bytes.
            ("partial_read_upper", ["mov b8 $r2 $r1"], {1: [None, "upper", None, None]}, "r2", set()),
            # b8 replaces byte zero but keeps the old destination upper bytes.
            ("partial_write_keeps_upper", ["mov b8 $r1 $r2"],
             {1: ["oldlo", "oldhi", None, None], 2: ["new", None, None, None]}, "r1",
             {"new", "oldhi"}),
            # Later full-width use must join dependency sets from all bytes.
            ("full_width_reunions", ["add b32 $r4 $r3 0x1"],
             {3: ["low", "high", None, None]}, "r4", {"low", "high"}),
        )
        for name, instructions, layout, output, expected in cases:
            with self.subTest(form=name):
                rows = [{"pc": i * 3, "size": 3, "asm": asm} for i, asm in enumerate(instructions)]
                f = UnknownFalcon(rows)
                for reg, labels in layout.items():
                    deps = [f._unknown(label, 0) if isinstance(label, str) else None for label in labels]
                    f._put_reg_bytes(reg, deps)
                f.run(start=0, budget=len(rows))
                token = f.unknown_regs.get(int(output[1:]))
                actual = set() if token is None else {x.source for x in getattr(token, "sources", (token,))}
                self.assertEqual(actual, expected)

    def test_gp104_new_id_partial_byte_chain_has_no_index_dependency(self):
        rows = [
            {"pc": 0x5b05, "size": 3, "asm": "mov b8 $r13 $r11"},
            {"pc": 0x5aef, "size": 3, "asm": "mov b8 $r12 $r13"},
            {"pc": 0x5b37, "size": 3, "asm": "mov b8 $r10 $r12"},
            {"pc": 0x351c, "size": 3, "asm": "mov b8 $r2 $r10"},
            {"pc": 0x354b, "size": 3, "asm": "and $r11 $r2 0xff"},
            {"pc": 0x3552, "size": 3, "asm": "ld b16 $r12 D[$r3+$r11*0x2]"},
        ]
        f = UnknownFalcon(rows)
        newid = f._unknown("NEW_ID", 0x4aa0)
        f._put_reg_bytes(13, [newid] * 4)
        f.regs[3] = 0x27a0
        f.run(start=0, budget=6)
        self.assertNotIn(11, f.unknown_regs)
        self.assertNotIn("UNKNOWN", f.trace.get("reason", ""))

    def test_sized_store_reads_only_stored_bytes(self):
        f = UnknownFalcon([{"pc": 0, "size": 3, "asm": "st b8 D[$r3] $r1"}])
        f.regs[3] = 0x100
        f._put_reg_bytes(1, [None, f._unknown("upper-only", 0), None, None])
        out = f.run(start=0, budget=1)
        self.assertNotIn("MMIO write value", out["reason"])
        self.assertFalse(f.unknown_dmem)

    def test_immediate_and_masks_dependencies_by_byte(self):
        cases = (
            ("clear_upper_half", "and $r0 $r13 0xffff", 13,
             ["b0", "b1", "b2", "b3"], ["b0", "b1", None, None]),
            ("keep_only_byte_one", "and $r0 $r13 0xff00", 13,
             ["b0", "b1", "b2", "b3"], [None, "b1", None, None]),
            ("two_operand_mask", "and $r1 0xff00", 1,
             ["b0", "b1", "b2", "b3"], [None, "b1", None, None]),
            ("partial_byte_mask_keeps_dependency", "and $r0 $r13 0x0f", 13,
             ["b0", "b1", "b2", "b3"], ["b0", None, None, None]),
        )
        for name, asm, source, labels, expected in cases:
            with self.subTest(form=name):
                f = UnknownFalcon([{"pc": 0, "size": 3, "asm": asm}])
                source_tokens = [f._unknown(label, 0) for label in labels]
                f._put_reg_bytes(source, source_tokens)
                dst = int(re.search(r"\$(r\d+)", asm)[1][1:])
                if dst != source:
                    dest_tokens = [f._unknown("dst2", 0), f._unknown("dst3", 0)]
                    f._put_reg_bytes(dst, [None, None, *dest_tokens])
                f.run(start=0, budget=1)
                got = [x.source if x is not None else None for x in f._reg_bytes(dst)]
                self.assertEqual(got, expected)

    def test_register_register_and_remains_conservative(self):
        f = UnknownFalcon([{"pc": 0, "size": 3, "asm": "and $r3 $r1 $r2"}])
        a = [f._unknown(f"a{i}", 0) for i in range(4)]
        b = [f._unknown(f"b{i}", 0) for i in range(4)]
        f._put_reg_bytes(1, a)
        f._put_reg_bytes(2, b)
        f.run(start=0, budget=1)
        expected = {x.source for x in a + b}
        self.assertEqual({x.source for x in f.unknown_regs[3].sources}, expected)

    # One isolated instruction per case. Every listed input gets a unique token.
    # Expected outputs are the register/flag shadow read sets from arith.rst.
    CASES = (
        ("clear", "clear b8 $r1", {1}, {}, set()),
        ("mov_reg", "mov $r3 $r1", {1}, {"r3": {1}}, set()),
        ("mov_b32", "mov b32 $r3 $r1", {1, 3}, {"r3": {1}}, set()),
        ("add3", "add b32 $r3 $r1 $r2", {1, 2}, {"r3": {1, 2}}, {1, 2}),
        ("add2", "add b32 $r1 $r2", {1, 2}, {"r1": {1, 2}}, {1, 2}),
        ("adc3", "adc b16 $r3 $r1 $r2", {1, 2}, {"r3": {1, 2}}, {1, 2}),
        ("sub3", "sub b8 $r3 $r1 0x1", {1}, {"r3": {1}}, {1}),
        ("sbb3", "sbb b32 $r3 $r1 $r2", {1, 2}, {"r3": {1, 2}}, {1, 2}),
        ("and3", "and $r3 $r1 0x40", {1}, {"r3": {1}}, {1}),
        ("and_zero", "and $r1 0x0", {1}, {}, set()),
        ("or3", "or $r3 $r1 $r2", {1, 2}, {"r3": {1, 2}}, {1, 2}),
        ("xor2", "xor $r1 $r2", {1, 2}, {"r1": {1, 2}}, {1, 2}),
        ("mulu3", "mulu $r3 $r1 $r2", {1, 2}, {"r3": {1, 2}}, set()),
        ("muls_2reg", "muls $r1 $r2", {1, 2}, {"r1": {1, 2}}, set()),
        ("shift3", "shl b16 $r3 $r1 $r2", {1, 2}, {"r3": {1, 2}}, {1, 2}),
        ("shlc_reads_carry", "shlc b32 $r3 $r1 0x1", {1}, {"r3": {1}}, {1}),
        ("mov_b8_partial", "mov b8 $r1 $r2", {1, 2}, {"r1": {1, 2}}, set()),
        ("mov_b8_preserves_dest", "mov b8 $r1 $r2", {1}, {"r1": {1}}, set()),
        ("sethi_partial", "sethi $r1 0x1234", {1}, {"r1": {1}}, set()),
        ("neg_in_place", "neg b32 $r1", {1}, {"r1": {1}}, {1}),
        ("not_3op", "not b32 $r3 $r1", {1}, {"r3": {1}}, {1}),
        ("hswap_in_place", "hswap b16 $r1", {1}, {"r1": {1}}, {1}),
        ("ins_partial", "ins $r1 $r2 0x4:0x7", {1, 2}, {"r1": {1, 2}}, set()),
        ("extr", "extr $r3 $r1 0x4:0x7", {1}, {"r3": {1}}, {1}),
        ("sext", "sext $r3 $r1 0x7", {1}, {"r3": {1}}, {1}),
        ("div", "div $r3 $r1 $r2", {1, 2}, {"r3": {1, 2}}, set()),
        ("xbit", "xbit $r3 $r1 0x7", {1}, {"r3": {1}}, {1}),
        ("bset", "bset $r1 $r2", {1, 2}, {"r1": {1, 2}}, set()),
        ("cmp_flags_only", "cmp b32 $r1 $r2", {1, 2}, {}, {1, 2}),
        ("cmpu_flags_only", "cmpu b16 $r1 $r2", {1, 2}, {}, {1, 2}),
        ("setf_flags_only", "setf b32 $r1", {1}, {}, {1}),
    )

    def test_documented_register_and_flags_dependencies(self):
        for name, asm, inputs, outputs, flag_inputs in self.CASES:
            with self.subTest(form=name):
                f = UnknownFalcon([{"pc": 0, "size": 3, "asm": asm}])
                f.regs[3] = 0x100
                tokens = {}
                for reg in inputs:
                    token = f._unknown(f"input-r{reg}", 0)
                    f.unknown_regs[reg] = token
                    tokens[reg] = token
                f.run(start=0, budget=1)
                for out, deps in outputs.items():
                    self.assertEqual({x.source for x in f.unknown_regs[int(out[1:])].sources}
                                     if hasattr(f.unknown_regs.get(int(out[1:])), "sources")
                                     else {f.unknown_regs[int(out[1:])].source},
                                     {tokens[i].source for i in deps}, name)
                if name.startswith("cmp"):
                    self.assertIs(f.unknown_regs[1], tokens[1])
                if flag_inputs:
                    self.assertEqual({x.source for x in f.trace["flags_unknown"].sources}
                                     if hasattr(f.trace["flags_unknown"], "sources")
                                     else {f.trace["flags_unknown"].source},
                                     {tokens[i].source for i in flag_inputs})

    def test_memory_io_and_carry_forms_keep_distinct_input_tokens(self):
        f = UnknownFalcon([{"pc": 0, "size": 3, "asm": "adc b32 $r3 $r1 $r2"}])
        a, b, c = (f._unknown(label, 0) for label in ("a", "b", "carry"))
        f.unknown_regs.update({1: a, 2: b})
        f.trace["flags_unknown"] = c
        f.run(start=0, budget=1)
        self.assertEqual({x.source for x in f.unknown_regs[3].sources}, {"a", "b", "carry"})

        store = UnknownFalcon([{"pc": 0, "size": 3, "asm": "st b32 D[$r3] $r1"}])
        store.regs[3] = 0x100
        t = store._unknown("stored", 0)
        store.unknown_regs[1] = t
        store.run(start=0, budget=1)
        self.assertEqual(store.unknown_dmem[0x100].source, "stored")

        load = UnknownFalcon([{"pc": 0, "size": 3, "asm": "ld b32 $r2 D[$r3]"}])
        load.regs[3] = 0x100
        load.unknown_dmem[0x100] = t
        load.run(start=0, budget=1)
        self.assertIs(load.unknown_regs[2], t)

        io = UnknownFalcon([{"pc": 0, "size": 3, "asm": "iord $r2 0x244"}])
        io.run(start=0, budget=1)
        self.assertEqual(io.unknown_regs[2].source, "I/O 0x244")

        flags_to_reg = UnknownFalcon([{"pc": 0, "size": 3, "asm": "mov $r2 $flags"}])
        flag = flags_to_reg._unknown("flags-input", 0)
        flags_to_reg.trace["flags_unknown"] = flag
        flags_to_reg.run(start=0, budget=1)
        self.assertIs(flags_to_reg.unknown_regs[2], flag)

        reg_to_flags = UnknownFalcon([{"pc": 0, "size": 3, "asm": "mov $flags $r2"}])
        reg = reg_to_flags._unknown("reg-input", 0)
        reg_to_flags.unknown_regs[2] = reg
        reg_to_flags.run(start=0, budget=1)
        self.assertEqual(reg_to_flags.trace["flags_unknown"].sources[0], reg)

    def test_control_address_io_and_xfer_forms_report_their_read_sinks(self):
        cases = (
            ("iowr 0x10 $r1", 1, "I/O write value"),
            ("ld b32 $r2 D[$r1]", 1, "reaches address"),
            ("st b32 D[$r1] $r2", 1, "reaches address"),
            ("call $r1", 1, "call/branch target"),
            ("xcld $r1 $r2", 1, "reaches address"),
        )
        for asm, tainted_reg, expected in cases:
            with self.subTest(asm=asm):
                f = UnknownFalcon([{"pc": 0, "size": 3, "asm": asm}])
                f.unknown_regs[tainted_reg] = f._unknown("sink-input", 0)
                out = f.run(start=0, budget=1)
                self.assertIn(expected, out["reason"])

        sleep = UnknownFalcon([{"pc": 0, "size": 2, "asm": "sleep z"}])
        sleep.trace["flags_unknown"] = sleep._unknown("flag-input", 0)
        out = sleep.run(start=0, budget=1)
        self.assertIn("sleep condition", out["reason"])

    def test_stack_and_xfer_special_register_dependencies(self):
        stack = UnknownFalcon([
            {"pc": 0, "size": 3, "asm": "mov $sp $r1"},
            {"pc": 3, "size": 3, "asm": "ld b32 $r2 D[$sp]"},
        ])
        stack.unknown_regs[1] = stack._unknown("sp-input", 0)
        out = stack.run(start=0, budget=2)
        self.assertIn("stack/address", out["reason"])
        self.assertIn("UNKNOWN(sp-input", out["reason"])

        xfer = UnknownFalcon([
            {"pc": 0, "size": 3, "asm": "mov $xcbase $r1"},
            {"pc": 3, "size": 3, "asm": "xcld $r2 $r3"},
        ])
        xfer.unknown_regs[1] = xfer._unknown("xcbase-input", 0)
        out = xfer.run(start=0, budget=2)
        self.assertIn("xfer parameter", out["reason"])
        self.assertIn("UNKNOWN(xcbase-input", out["reason"])

        stack_copy = UnknownFalcon([
            {"pc": 0, "size": 2, "asm": "push $r1"},
            {"pc": 2, "size": 2, "asm": "pop $r2"},
        ])
        stack_token = stack_copy._unknown("stack-value", 0)
        stack_copy.unknown_regs[1] = stack_token
        stack_copy.run(start=0, budget=2)
        self.assertIs(stack_copy.unknown_regs[2], stack_token)

    def test_flag_provenance_is_limited_to_flags_each_form_writes(self):
        setf_c = UnknownFalcon([
            {"pc": 0, "size": 3, "asm": "iord $r1 0x240"},
            {"pc": 3, "size": 3, "asm": "setf b32 $r1"},
            {"pc": 6, "size": 2, "asm": "bra c 0x20"},
        ])
        out = setf_c.run(start=0, budget=3)
        self.assertNotIn("UNKNOWN", out["reason"])
        setf_z = UnknownFalcon([
            {"pc": 0, "size": 3, "asm": "iord $r1 0x240"},
            {"pc": 3, "size": 3, "asm": "setf b32 $r1"},
            {"pc": 6, "size": 2, "asm": "bra z 0x20"},
        ])
        out = setf_z.run(start=0, budget=3)
        self.assertIn("branch condition", out["reason"])


if __name__ == "__main__":
    unittest.main()
