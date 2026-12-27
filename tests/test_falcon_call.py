"""falcon-call: declared inputs only, explicit stop reasons, and the firmware's own arithmetic as a semantic check."""
import contextlib
import io
import json
import operator
import os
import random
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import falcon_call  # noqa: E402
import falcon_exec  # noqa: E402


def loaded(*asm, dmem=b""):
    return {"rows": [{"pc": 4 * i, "size": 4, "asm": a} for i, a in enumerate(asm)], "dmem": dmem, "app": 0x100,
            "identity": {"sha256": "synthetic"}}


def one(program, registers=None, **kwargs):
    reply = falcon_call.run(program, [(0, registers or {})], **kwargs)
    return reply, reply["results"][0]


class DeclaredInputTests(unittest.TestCase):
    def test_return_value_and_identity(self):
        reply, row = one(loaded("add b32 $r10 $r10 $r11", "ret"), {10: 2, 11: 3})
        self.assertEqual((row["outcome"], row["r10"], row["r11"], reply["complete"]), ("returned", "0x5", "0x3", True))
        self.assertEqual(reply["image"]["sha256"], "synthetic")
        self.assertTrue(reply["evidence"].startswith("[E]"))

    def test_an_unset_register_stops_and_gives_no_result(self):
        for asm in ("add b32 $r10 $r10 $r12", "mov b32 $r10 $r12", "ld b32 $r10 D[$r12]", "cmp b32 $r10 $r12",
                    "bra b32 $r12 0x0 e 0x0", "call $r12", "xor $r12 0x1", "sethi $r12 0x1", "neg b32 $r12"):
            reply, row = one(loaded(asm, "ret"), {10: 1})
            self.assertEqual(row["outcome"], "stopped", asm)
            self.assertIn("$r12", row["reason"])
            self.assertNotIn("r10", row)
            self.assertFalse(reply["complete"])

    def test_an_unset_register_survives_save_and_restore_as_unset(self):
        _, row = one(loaded("mpush $r1", "mov $r0 0x5", "mov $r1 0x6", "mpop $r1", "mov b32 $r10 $r1", "ret"), {0: 7})
        self.assertIn("$r1 is read at 0x10", row["reason"])
        for register, outcome in ((0, "returned"), (1, "stopped")):         # each register keeps its own state
            _, row = one(loaded("mpush $r2", "clear b32 $r0", "clear b32 $r1", "clear b32 $r2", "mpop $r2",
                                f"mov b32 $r10 $r{register}", "ret"), {0: 7})
            self.assertEqual((row["outcome"], row.get("r10")), (outcome, "0x7" if register == 0 else None))

    def test_unset_flags_stop(self):
        for asm in ("bra e 0x4", "adc b32 $r10 $r10 $r11", "xbit $r9 $flags z", "bra ne 0x4"):
            self.assertIn("flags are read", one(loaded(asm, "ret"), {10: 1, 11: 1})[1]["reason"], asm)
        self.assertEqual(one(loaded("cmp b32 $r10 0x1", "bra e 0x8", "ret"), {10: 1})[1]["outcome"], "returned")

    def test_unknown_memory_io_and_register_reads_stop_with_the_address(self):
        cases = {"ld b32 $r10 D[$r11]": ({11: 0x300000}, "D[0x300000]"), "iord $r10 I[$r11]": ({11: 0x4100}, "0x4100"),
                 "ld b32 $r9 D[$r11]": ({11: 0x14020400}, "register read 0x020400")}
        for asm, (registers, text) in cases.items():
            _, row = one(loaded(asm, "ret"), registers)
            self.assertEqual(row["outcome"], "stopped")
            self.assertIn(text, row["reason"])

    def test_supplied_replies_are_reported(self):
        reply, row = one(loaded("iord $r10 I[$r11]", "ld b32 $r12 D[$r13]", "add b32 $r10 $r10 $r12", "ret"),
                         {11: 0x4100, 13: 0x14020400}, io={0x4100: [5]}, bar0={0x20400: [6]})
        self.assertEqual(row["r10"], "0xb")
        self.assertEqual(reply["assumptions"]["io"][0]["value"], 5)
        self.assertEqual(reply["assumptions"]["bar0"][0]["register"], 0x20400)

    def test_image_data_is_reported_as_an_assumption_until_it_is_written(self):
        program = loaded("ld b32 $r10 D[$r11]", "ret", dmem=bytes([9, 0, 0, 0]))
        self.assertIn("D[0x0] 4 byte(s) = 0x9", one(program, {11: 0})[0]["assumptions"]["initial_dmem"][0])
        reply, row = one(program, {11: 0}, memory=[(0, b"\4\0\0\0")])
        self.assertEqual((row["r10"], reply["assumptions"]["initial_dmem"]), ("0x4", []))

    def test_other_outcomes_are_named(self):
        self.assertEqual(one(loaded("exit"))[1]["outcome"], "firmware_exit")
        self.assertEqual(one(loaded("lbra 0x0"), steps=5)[1]["outcome"], "step_limit")
        self.assertEqual(one(loaded("mov $r1 0x2", "ret"), until=[4])[1]["state"], {"r1": "0x2"})
        self.assertEqual(one(loaded("trap 0x0"))[1]["outcome"], "stopped")
        self.assertEqual(one(loaded("lbra 0x40"))[1]["outcome"], "stopped")

    def test_a_stub_is_reported_and_clobbers(self):
        reply, row = one(loaded("lcall 0xc", "mov b32 $r11 $r10", "ret", "exit"), {10: 1}, stubs={12: 7})
        self.assertEqual((row["r11"], reply["assumptions"]["stubs"][0]["returned"]), ("0x7", 7))
        _, row = one(loaded("lcall 0xc", "mov b32 $r11 $r10", "ret", "exit"), {10: 1}, stubs={12: None})
        self.assertIn("$r10 is read", row["reason"])

    def test_calls_share_memory_and_stop_at_the_first_failure(self):
        program = loaded("st b32 D[$r10] $r11", "ret", "ld b32 $r10 D[$r10]", "ret", "exit")
        reply = falcon_call.run(program, [(0, {10: 0x300000, 11: 8}), (8, {10: 0x300000}), (16, {}), (0, {})])
        self.assertEqual([r["outcome"] for r in reply["results"]], ["returned", "returned", "firmware_exit"])
        self.assertEqual((reply["results"][1]["r10"], reply["complete"]), ("0x8", False))
        self.assertEqual(reply["dmem_changed"], ["D[0x300000] bytes 08000000"])

    def test_bad_addresses_and_limits_are_refused(self):
        for kwargs in ({"steps": 0}, {"steps": 10 ** 7}, {"until": [2]}, {"memory": [(0x3ff000, b"1")]}):
            with self.assertRaises(ValueError):
                one(loaded("ret"), **kwargs)

    def test_reply_lists_are_bounded(self):
        body = [f"st b32 D[$r10+0x{4 * i:x}] $r11" for i in range(300)] + ["ret"]
        reply, _ = one(loaded(*body), {10: 0x300000, 11: 1})
        self.assertEqual(len(reply["dmem_changed"]), falcon_call.LIST_LIMIT + 1)
        self.assertIn("252 more", reply["dmem_changed"][-1])


EDGES = ((0xffffffff, 2), (0x100000001, 3), ((1 << 64) - 1, 0x10001), (0x80000000, 1 << 32), (5, 1 << 40))


class StockTests(unittest.TestCase):
    """64-bit arithmetic routines of the PMU images. NVIDIA's compiler produced them, so a wrong meaning of an
    instruction in the interpreter gives a wrong number here."""
    ROUTINES = {"mul": 0x1a821, "div": 0x1a360, "shl": 0x1a7cd, "shr": 0x1a779, "round_div": 0x1a2e3}

    @classmethod
    def setUpClass(cls):
        try:
            cls.image = falcon_call.load("GV100", "0x114f6f8")
        except (RuntimeError, OSError) as error:
            raise unittest.SkipTest(f"stock object, nvdriver extractor or envytools not configured: {error}")

    def check(self, count, seed=20261222):
        rng, used, wrong = random.Random(seed), set(), 0
        for name, address in self.ROUTINES.items():
            for n in range(count):
                a, b = EDGES[n] if n < len(EDGES) else (rng.getrandbits(64) >> rng.randrange(64) for _ in range(2))
                b = rng.randrange(64) if name in ("shl", "shr") else b or 1
                rounded = a + (b >> 1)
                expected = {"mul": operator.mul, "div": operator.floordiv, "shl": operator.lshift,
                            "shr": operator.rshift, "round_div": lambda x, y: (rounded if rounded < 1 << 64 else x) // y
                            }[name](a, b) & (1 << 64) - 1
                registers = {10: a & 0xffffffff, 11: a >> 32, 12: b & 0xffffffff}
                if name in ("mul", "div"):
                    registers[13] = b >> 32
                memory = []
                if name == "round_div":     # (result *, a *, b *)
                    registers = {10: 0x300000, 11: 0x300010, 12: 0x300020}
                    memory = [(0x300010, a.to_bytes(8, "little")), (0x300020, b.to_bytes(8, "little"))]
                cpu_used = falcon_call.CallFalcon._step
                with mock.patch.object(falcon_call.CallFalcon, "_step", autospec=True, side_effect=lambda s, pc, asm:
                                       (used.add(falcon_call.mnemonic(asm)), cpu_used(s, pc, asm))[1]):
                    row = falcon_call.run(self.image, [(address, registers)], memory=memory)
                result = row["dmem_changed"]
                row = row["results"][0]
                if name == "round_div" and row["outcome"] == "returned":
                    words = {int(x[4:].split("]")[0], 16): int.from_bytes(bytes.fromhex(x[-8:]), "little") for x in result}
                    row.update(r10=hex(words[0x300000]), r11=hex(words[0x300004]))
                wrong += row["outcome"] != "returned" or int(row["r10"], 16) | int(row["r11"], 16) << 32 != expected
        return used, wrong

    def test_the_firmware_multiplies_divides_and_shifts_correctly(self):
        used, wrong = self.check(60)
        self.assertEqual(wrong, 0)
        self.assertLessEqual(falcon_call.ARITHMETIC_CHECK, used)

    def test_the_check_notices_a_wrong_instruction(self):
        original = falcon_exec.Falcon._step
        for wrong_op, right_op in (("add", "adc"), ("shr", "shrc"), ("muls", "mulu"), ("sub", "add")):
            def broken(cpu, pc, asm, a=right_op, b=wrong_op):
                return original(cpu, pc, asm.replace(a + " ", b + " ", 1) if asm.startswith(a + " ") else asm)
            with mock.patch.object(falcon_exec.Falcon, "_step", broken):
                self.assertGreater(self.check(25)[1], 0, right_op)

    def test_command_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = falcon_call.main(["--chip", "GV100", "--image", "0x114f6f8", "--call",
                                     "p:0x1a921,r10=7,r11=0,r12=6,r13=0"])
        self.assertEqual((code, json.loads(out.getvalue())["results"][0]["r10"]), (0, "0x2a"))


if __name__ == "__main__":
    unittest.main()
