"""Property tests for the UNKNOWN contract of the exploratory executor.

A token may never become a concrete value, address, branch decision or
written value.  The property checked here is independent of the executor's
own bookkeeping: if a run with an UNKNOWN input does not stop for an UNKNOWN
reason, then control flow must be the same for every concrete value of that
input.  A token that silently becomes a stand-in makes the unknown run agree
with at most one concrete value, so another value exposes it.

Fixed seed; forms are drawn only from the supported subset.
"""
import random
import sys
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
from falcon_unknown import UnknownFalcon  # noqa: E402

VALUES = (0, 1, 0x7fffffff, 0x80000000, 0x12345678, 0xffffffff)


def _program(rng):
    rows = [
        {"pc": 0, "size": 3, "asm": "iord $r1 0x240"},
        {"pc": 3, "size": 3, "asm": "mov $r2 0x1000"},
    ]
    pc = 6
    end = None
    body = []
    forms = [
        lambda r: f"mov $r{r} $r1",
        lambda r: f"mov b8 $r{r} $r1",
        lambda r: f"mov b16 $r{r} $r1",
        lambda r: f"add b32 $r{r} $r1",
        lambda r: f"and $r{r} $r1 0xff",
        lambda r: f"and $r{r} $r1 0x0",
        lambda r: f"or $r{r} $r1 $r{r}",
        lambda r: f"xor $r{r} $r1 0xf0",
        lambda r: f"shl b32 $r{r} $r1 0x4",
        lambda r: f"shr b32 $r{r} $r1 0x20",
        lambda r: f"sext $r{r} $r1 0x1f",
        lambda r: f"sext $r{r} 0x1f",
        lambda r: f"extr $r{r} $r1 0x4:0xb",
        lambda r: f"xbit $r{r} $r1 0x5",
        lambda r: f"mulu $r{r} $r1 0x3",
        lambda r: f"muls $r{r} $r1",
        lambda r: f"not b16 $r{r} $r1",
        lambda r: f"neg b32 $r{r} $r1",
        lambda r: f"add b8 $r{r} $r1 0x7",
        lambda r: f"adc b32 $r{r} $r1 0x1",
        lambda r: f"setf b32 $r1",
        lambda r: f"div $r{r} $r1 0x3",
        lambda r: f"st b32 D[$r2+0x10] $r1",
        lambda r: f"ld b16 $r{r} D[$r2+0x10]",
        lambda r: f"push $r1",
        lambda r: f"pop $r{r}",
        lambda r: f"bset $flags p{r % 8}",
    ]
    for _ in range(rng.randint(4, 10)):
        body.append(forms[rng.randrange(len(forms))](rng.randrange(3, 8)))
    # flag-dependent branches: these are where a lost flag token shows up
    for _ in range(rng.randint(1, 3)):
        cond = rng.choice(["s", "z", "c", "o", "p1"])
        body.append(f"bra {cond} {{END}}")
    end = pc + 3 * len(body) + 5 + 2
    for asm in body:
        rows.append({"pc": pc, "size": 3, "asm": asm.replace("{END}", hex(end))})
        pc += 3
    # one branch on a register that may hold the token, to the end
    reg = rng.randrange(3, 8)
    rows.append({"pc": pc, "size": 5, "asm": f"bra b32 $r{reg} 0x0 ne 0x{end:x}"})
    rows.append({"pc": end, "size": 2, "asm": "exit"})
    return rows


class UnknownContractPropertyTests(unittest.TestCase):
    def test_token_never_becomes_a_concrete_control_decision(self):
        rng = random.Random(0xC0FFEE)
        stopped = 0
        for _ in range(300):
            rows = _program(rng)
            emu = UnknownFalcon(rows, dmem_size=0x2000, dmem={i: 0 for i in range(0, 0x2000, 4)})
            out = emu.run(start=0, budget=200)
            if "UNKNOWN" in (out["reason"] or ""):
                stopped += 1
                continue
            unknown_pcs = list(emu.trace["pcs"])
            for value in VALUES:
                concrete = UnknownFalcon(rows, dmem_size=0x2000, dmem={i: 0 for i in range(0, 0x2000, 4)}, io={0x240: value})
                concrete.run(start=0, budget=200)
                self.assertEqual(
                    unknown_pcs, concrete.trace["pcs"],
                    f"no UNKNOWN stop, but control flow depends on the input "
                    f"(value {value:#x}) for {[r['asm'] for r in rows]}")
        self.assertGreater(stopped, 0)


if __name__ == "__main__":
    unittest.main()
