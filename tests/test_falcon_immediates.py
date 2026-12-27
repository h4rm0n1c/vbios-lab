"""Every immediate form of the Falcon executor against a decoder of the instruction bytes.

The executor reads the text that envydis prints, and envydis prints some operands already shifted or sign-extended
(`sethi $r12 0x20000` is the encoding f1 c3 02 00, whose immediate field holds 2). `expected` below never sees that text:
it takes the fields out of the bytes and applies the operation of envytools docs/hw/falcon (isa.rst for the forms and the
extension of the immediate, arith.rst, data.rst, io.rst, branch.rst). The forms that only fuc5 and later have (mov 0x/4x/8x/dx,
st 35, add..sbb 38, compare and branch 33, iowr f6/f7, mpopadd fb) are not in those documents; there only the field positions
come from envydis/falcon.c. The test skips when envydis is not built.
"""
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402
from falcon_exec import Falcon  # noqa: E402

M32 = 0xffffffff
OLD, NEW = ("fuc3", "fuc4"), ("fuc5", "fuc6")
ANY = OLD + NEW
SLOT = 16                                                            # bytes between two test instructions


def signed(value, bits):
    return value - (1 << bits) if value >> (bits - 1) & 1 else value


def field(code, at, size, extend=False):
    value = int.from_bytes(code[at:at + size], "little")
    return signed(value, 8 * size) if extend else value


def alu(sub, width, a, b, carry):
    """arith.rst: add adc sub sbb (0..3) and shl shr sar shlc shrc (4 5 7 c d): (result, c, o, s, z)."""
    mask, top = (1 << width) - 1, width - 1
    a &= mask
    sign = lambda x: x >> top & 1                                                               # noqa: E731
    if sub < 4:
        carry = carry if sub & 1 else 0
        b &= mask
        if sub < 2:
            wide, real = a + b + carry, signed(a, width) + signed(b, width) + carry
            c = wide > mask
        else:
            wide, real = a - b - carry, signed(a, width) - signed(b, width) - carry
            c = wide < 0
        res = wide & mask
        return res, c, signed(res, width) != real, sign(res), res == 0
    n = b & {8: 7, 16: 15, 32: 31}[width]
    if sub in (4, 0xc):
        res = a << n | (carry << (n - 1) if sub == 0xc and n else 0)
        c = a >> (width - n) & 1 if n else 0
    else:
        res = (signed(a, width) if sub == 7 else a) >> n | (carry << (width - n) if sub == 0xd and n else 0)
        c = a >> (n - 1) & 1 if n else 0
    res &= mask
    return res, c, 0, sign(res), res == 0


def unsized(sub, a, b):
    """The unsized operations with an immediate: (result, flags that change)."""
    if sub in (0, 1):
        x, y = a & 0xffff, b & 0xffff
        return ((signed(x, 16) * signed(y, 16)) if sub else x * y) & M32, {}
    if sub == 2:
        res = signed(a & ((2 << (b & 31)) - 1), (b & 31) + 1) & M32
        return res, {"s": res >> 31, "z": res == 0}
    if sub in (3, 7):
        low, size = b & 31, (b >> 5 & 31) + 1
        res = a >> low & ((1 << size) - 1)
        fill = sub == 3 and res >> (size - 1) & 1
        res = signed(res, size) & M32 if fill else res
        return res, {"s": fill, "z": res == 0}
    if sub in (4, 5, 6):
        res = {4: a & b, 5: a | b, 6: a ^ b}[sub]
        return res, {"c": 0, "o": 0, "s": res >> 31, "z": res == 0}
    if sub == 8:
        res = a >> (b & 31) & 1
        return res, {"s": 0, "z": res == 0}
    if sub in (0xc, 0xd):
        div = M32 if b == 0 else a // b
        return (div if sub == 0xc else (a - div * b)) & M32, {}
    raise AssertionError(sub)


def condition(sub, flags):
    """branch.rst, table of conditions 08..0e and 18..1f."""
    c, o, s, z = (flags[k] for k in "cosz")
    if sub >= 0x1c:
        return {0x1c: s == o and not z, 0x1d: s != o or z, 0x1e: s != o, 0x1f: s == o}[sub]
    value = {0: c, 1: o, 2: s, 3: z, 4: not c and not z, 5: c or z, 6: True}[sub & 7]
    return bool(value) != bool(sub & 0x10)


def expected(code, start, regs, flags, sp, dmem, ports):
    """State after one instruction, from its bytes alone: registers, flags, sp, pc, memory or port access."""
    regs, flags, pc, access = list(regs), dict(flags), start + len(code), None
    op, width = code[0], 8 << (code[0] >> 6)
    low, r2, r1 = op & 0x3f, code[1] >> 4, code[1] & 0xf
    sub = r1

    def sized(dst, value):
        mask = (1 << width) - 1
        regs[dst] = regs[dst] & ~mask & M32 | value & mask

    def arithmetic(dst, source, operation, imm):
        res, c, o, s, z = alu(operation, width, regs[source], imm, int(flags["c"]))
        sized(dst, res)
        flags.update(c=bool(c), o=bool(o), s=bool(s), z=bool(z))

    def memory(kind, base, imm, reg):
        nonlocal access
        address = (base + imm * (width // 8)) & M32
        if kind == "R":
            regs[reg] = int.from_bytes(dmem[address:address + width // 8], "little")
            access = (kind, address, width, regs[reg])
        else:
            access = (kind, address, width, regs[reg] & ((1 << width) - 1))

    def port(kind, reg):
        nonlocal access
        address = regs[r2] + field(code, 2, 1) * 4
        if kind == "R":
            regs[reg] = ports[address]
        access = (kind, address, 32, regs[reg])

    if op < 0xc0 and low < 0x10:                                     # 0x: old st, new mov
        if op >> 4 & 3 == 0 and len(code) == 2 + (op >> 6) and expected.new:
            regs[r1] = 0
            regs[op & 0xf] = field(code, 1, len(code) - 1, True) & M32
            if op & 0xf != r1:
                regs[r1] = expected.before[r1]
        else:
            memory("W", regs[r2], field(code, 2, 1), r1)
    elif op < 0xc0 and low < 0x20:
        if low == 0x18:
            memory("R", regs[r2], field(code, 2, 1), r1)
        else:
            arithmetic(r1, r2, low & 0xf, field(code, 2, 1))
    elif op < 0xc0 and low == 0x21 and expected.new:
        index = regs[r1]                                             # st D[$sp + R*size], fuc5 and later
        memory("W", sp, index, r2)
    elif op < 0xc0 and low == 0x3a and code[2] & 0xf == 0:
        memory("R", sp, regs[r1], r2)
    elif op < 0xc0 and low < 0x30:
        arithmetic(r1, r2, low & 0xf, field(code, 2, 2))             # old fuc only
    elif op < 0xc0 and low in (0x30, 0x31):
        size = 1 + (low & 1)
        if sub == 1:
            memory("W", sp, field(code, 2, 1), r2)
        else:
            mask, imm = (1 << width) - 1, field(code, 2, size, sub != 4)
            a, b = regs[r2] & mask, imm & mask
            res, c, o, s, z = alu(2, width, a, b, 0)
            flags["z"] = z
            flags["c"] = signed(a, width) < signed(b, width) if sub == 5 else c
            if sub == 6:
                flags.update(o=bool(o), s=bool(s))
    elif op < 0xc0 and low == 0x33:
        size = 1 + (sub in (0xa, 0xb, 0xe, 0xf))
        equal = regs[r2] & ((1 << width) - 1) == field(code, 2, size)
        if equal == (sub in (0, 9, 0xa, 0xb)):
            pc = start + field(code, 2 + size, len(code) - 2 - size, True)
    elif op < 0xc0 and low == 0x34:
        memory("R", sp, field(code, 2, 1), r2)
    elif op < 0xc0 and low == 0x35:
        memory("W", regs[r2], field(code, 2, 1), r1)
    elif op < 0xc0 and low in (0x36, 0x37):
        arithmetic(r2, r2, sub, field(code, 2, 1 + (low & 1)))
    elif op < 0xc0 and low == 0x38:
        arithmetic(r1, r2, code[4] & 0xf, field(code, 2, 2))
    elif op in (0x3e, 0x7e):
        pc = field(code, 1, 3)
    elif op < 0xc0 and low == 0x3c and code[2] & 0xf in (8, 9):      # R + R*size
        if code[2] & 0xf == 8:
            memory("R", regs[r2], regs[r1], code[2] >> 4)
        else:
            memory("W", regs[r2], regs[code[2] >> 4], r1)
    elif op == 0xff and code[2] & 0xf in (0xe, 0xf):
        address = regs[r2] + regs[r1] * 4
        regs[code[2] >> 4] = ports[address]
        access = ("R", address, 32, regs[code[2] >> 4])
    elif op == 0xf3:
        pc = field(code, 1, 2)
    elif op == 0xfb:                                                 # mpopadd, mpopaddret (the order of the registers: falcon_exec.py)
        word = lambda at: int.from_bytes(dmem[at:at + 4], "little")                             # noqa: E731
        for n in range(r2 + 1):
            regs[n] = word(sp + 4 * n)
        sp = (sp + 4 * (r2 + 1) + field(code, 2, len(code) - 2, True)) & 0xffff
        if sub & 1:
            pc, sp = word(sp), sp + 4
    elif op in (0xce, 0xcf):
        port("R", r1)
    elif op in (0xf6, 0xf7) or op in (0xd0, 0xd1) and not expected.new:
        port("W", r1)
    elif op >> 4 == 0xd:
        regs[op & 0xf] = field(code, 1, 4)
    elif op >> 4 in (0xc, 0xe):
        size, sub = 1 + (op >> 5 & 1), op & 0xf
        imm = field(code, 2, size, sub == 1)
        if sub == 0xb:
            at, n = imm & 31, (imm >> 5 & 31) + 1
            if at + n <= 32:
                mask = ((1 << n) - 1) << at
                regs[r1] = regs[r1] & ~mask & M32 | regs[r2] << at & mask
        else:
            regs[r1], changed = unsized(sub, regs[r2], imm)
            flags.update({k: bool(v) for k, v in changed.items()})
    elif op in (0xf0, 0xf1):
        size = 1 + (op & 1)
        if sub == 3:
            regs[r2] = regs[r2] & 0xffff | field(code, 2, size) << 16
        elif sub == 7:
            regs[r2] = field(code, 2, size, True) & M32
        elif sub in (9, 0xa, 0xb):
            bit = 1 << (field(code, 2, size) & 31)
            regs[r2] = {9: regs[r2] | bit, 0xa: regs[r2] & ~bit, 0xb: regs[r2] ^ bit}[sub]
        else:
            regs[r2], changed = unsized(sub, regs[r2], field(code, 2, size, sub == 1))
            flags.update({k: bool(v) for k, v in changed.items()})
    elif op in (0xf4, 0xf5):
        size = 1 + (op & 1)
        if code[1] == 0x30:
            sp = (sp + field(code, 2, size, True)) & 0xffff & ~3
        elif code[1] >= 0x20:
            pc = field(code, 2, size)
        elif condition(code[1], flags):
            pc = start + field(code, 2, size, True)
    else:
        raise AssertionError(code.hex())
    return {"regs": regs, "flags": flags, "sp": sp, "pc": pc & 0xffffff, "access": access}


expected.new, expected.before = True, None


def forms():
    """(name, bytes with the immediate left out, size of the immediate, families, bytes after it)."""
    out = []

    def add(name, head, size, families=ANY, tail=b""):
        out.append((name, bytes(head), size, families, tail))
    for w in range(3):
        z = w << 6
        for sub, name in enumerate(("add", "adc", "sub", "sbb", "shl", "shr", None, "sar")):
            if name:
                add(f"{name} b{8 << w} R,R,I8", (z | 0x10 | sub, 0xba), 1)
                add(f"{name} b{8 << w} R,I8", (z | 0x36, 0xb0 | sub), 1)
                if sub < 4:
                    add(f"{name} b{8 << w} R,I16", (z | 0x37, 0xb0 | sub), 2)
                    add(f"{name} b{8 << w} R,R,I16", (z | 0x20 | sub, 0xba), 2, OLD)
                    add(f"{name} b{8 << w} R,R,I16 (38)", (z | 0x38, 0xba), 2, NEW, bytes([sub]))
        for sub, name in ((0xc, "shlc"), (0xd, "shrc")):
            add(f"{name} b{8 << w} R,R,I8", (z | 0x10 | sub, 0xba), 1)
            add(f"{name} b{8 << w} R,I8", (z | 0x36, 0xb0 | sub), 1)
        for sub, name in ((4, "cmpu"), (5, "cmps"), (6, "cmp")):
            for size in (1, 2):
                add(f"{name} b{8 << w} R,I{8 * size}", (z | 0x2f + size, 0xb0 | sub), size)
        add(f"ld b{8 << w} D[R+I8]", (z | 0x18, 0xba), 1)
        add(f"ld b{8 << w} D[sp+I8]", (z | 0x34, 0xb0), 1)
        add(f"st b{8 << w} D[sp+I8]", (z | 0x30, 0xb1), 1)
        add(f"st b{8 << w} D[R+I8]", (z, 0xba), 1, OLD)
        add(f"st b{8 << w} D[R+I8] (35)", (z | 0x35, 0xba), 1, NEW)
        add(f"ld b{8 << w} D[sp+R]", (z | 0x3a, 0xba, 0), 0)
        add(f"st b{8 << w} D[sp+R]", (z | 0x21, 0xba), 0, NEW)
        for sub, size, name in ((0, 1, "e"), (4, 1, "ne"), (0xa, 2, "e"), (0xe, 2, "ne")):
            add(f"bra b{8 << w} R,I{8 * size} {name} near", (z | 0x33, 0xb0 | sub), size, NEW, b"\xf0")
        for sub, size, name in ((9, 1, "e"), (0xd, 1, "ne"), (0xb, 2, "e"), (0xf, 2, "ne")):
            add(f"bra b{8 << w} R,I{8 * size} {name} far", (z | 0x33, 0xb0 | sub), size, NEW, b"\x00\xff")
        add(f"mov R,I{8 * (w + 1)} (short register)", (z | 0xb,), w + 1, NEW)
    add("mov R,I32", (0xdb,), 4, NEW)
    names = {0: "mulu", 1: "muls", 2: "sext", 3: "extrs", 4: "and", 5: "or", 6: "xor", 7: "extr", 8: "xbit", 0xb: "ins",
             0xc: "div", 0xd: "mod"}
    for sub, name in names.items():
        add(f"{name} R,R,I8", (0xc0 | sub, 0xba), 1)
        if sub not in (2, 8):
            add(f"{name} R,R,I16", (0xe0 | sub, 0xba), 2)
    for sub, name in ((0, "mulu"), (1, "muls"), (3, "sethi"), (4, "and"), (5, "or"), (6, "xor")):
        for size in (1, 2):
            add(f"{name} R,I{8 * size}", (0xef + size, 0xb0 | sub), size)
    for size in (1, 2):
        add(f"mov R,I{8 * size}", (0xef + size, 0xb7), size, OLD)
        add(f"add sp,I{8 * size}", (0xf3 + size, 0x30), size)
        for sub in (*range(8, 0xf), *range(0x18, 0x20)):
            add(f"bra cc {sub:#x} I{8 * size}", (0xf3 + size, sub), size)
    for sub, name in ((2, "sext"), (9, "bset"), (0xa, "bclr"), (0xb, "btgl")):
        add(f"{name} R,I8", (0xf0, 0xb0 | sub), 1)
    add("iord I[R+I8]", (0xcf, 0xba), 1)
    add("iords I[R+I8]", (0xce, 0xba), 1)
    for op, name in ((0, "iowr"), (1, "iowrs")):
        add(f"{name} I[R+I8]", (0xd0 | op, 0xba), 1, OLD)
        add(f"{name} I[R+I8] (f6)", (0xf6 | op, 0xba), 1, NEW)
    for w in range(3):
        add(f"ld b{8 << w} D[R+R]", (w << 6 | 0x3c, 0xba, 0x98), 0)
        add(f"st b{8 << w} D[R+R]", (w << 6 | 0x3c, 0xba, 0x99), 0, NEW)
    add("iord I[R+R]", (0xff, 0xba, 0x9f), 0)
    add("iords I[R+R]", (0xff, 0xba, 0x9e), 0)
    add("call I16 (f3)", (0xf3,), 2, NEW)
    for size, sub in ((1, 4), (2, 2)):
        add(f"mpopadd I{8 * size}", (0xfb, 0x30 | sub), size, NEW)
        add(f"mpopaddret I{8 * size}", (0xfb, 0x31 | sub), size, NEW)
    add("call I16", (0xf4 | 1, 0x21), 2, OLD)
    add("lcall I24", (0x7e,), 3, ("fuc4",) + NEW)
    add("lbra I24", (0x3e,), 3, ("fuc4",) + NEW)
    return out


def immediates(size, rng):
    top = 1 << (8 * size)
    fixed = {0, 1, 2, 5, 0x1f, 0x7f, 0x80, 0xff, 0x123, 0x3ff, 0x7fff, 0x8000, 0xffff, 0x20000, 0x7fffff, 0x800000, 0xffffff,
             0x7fffffff, 0x80000000, M32}
    return sorted(x for x in fixed if x < top) + [rng.randrange(top) for _ in range(6)]


def defined(name, code):
    """False where the documents give no result: a bit field that leaves the register or that sets bits above bit 9, and a
    byte compared with a 16-bit immediate."""
    if name.startswith(("extr", "ins")):
        imm = field(code, 2, len(code) - 2)
        return imm < 0x400 and (name.startswith("ins") or (imm & 31) + (imm >> 5) < 32)
    if name.startswith("mpopadd"):      # the model refuses an address that is not a multiple of 4
        return code[2] & 3 == 0 and code[-1] < 8
    return not name.startswith("bra b8 R,I16")


class Ports(dict):
    """Any port answers, with a value that names it."""
    def __contains__(self, key):
        return True

    def __missing__(self, key):
        return 0xa5000000 ^ key


def observed(row, regs, flags, sp, dmem, before_stack):
    machine = Falcon([row], io={})
    machine.io = Ports()
    machine.regs, machine.sp = list(regs), sp
    machine.flags.update(flags)
    machine.dmem[:] = dmem
    machine.known[:] = b"\1" * len(machine.known)
    result = machine.run(start=row["pc"], budget=1)
    if result["reason"] != "step budget":
        return result["reason"]
    access = None
    for item in machine.trace["dmem"]:
        access = (item["op"], item["address"], item["width"], item["value"])
    for item in machine.trace["io"]:
        access = (item["op"], item["port"], 32, item["value"])
    if row["asm"].split()[0] in ("call", "lcall"):
        access, machine.sp = None, before_stack
    if row["asm"].startswith("mpop"):
        access = None
    return {"regs": machine.regs, "flags": {k: bool(v) for k, v in machine.flags.items()}, "sp": machine.sp,
            "pc": machine.pc & 0xffffff, "access": access}


def decode(isa, codes):
    """Rows of envydis, one per code. Each code has its own slot; whole instructions fill the rest of it."""
    data = b"".join(code + (b"" if len(code) % 2 == 0 else b"\x10\xba\x00")
                    + b"\xf8\x02" * ((SLOT - len(code) - len(code) % 2 * 3) // 2) for code in codes)
    rows = {row["pc"]: row for row in firmware._parse_falcon_listing(firmware._envydis(isa, data, 0, len(data)))}
    return [rows[n * SLOT] for n in range(len(codes))]


def state(rng):
    """Registers that serve as numbers, addresses (aligned, inside DMEM) and carry or no carry."""
    regs = [rng.choice((0, 1, 0x7f, 0x80, 0xffff, 0x7fffffff, 0x80000000, M32, rng.randrange(1 << 32))) for _ in range(16)]
    flags = {k: bool(rng.randrange(2)) for k in "coSz".lower()}
    return regs, flags, rng.randrange(0x400, 0xe000) & ~3


class ImmediateFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            decode("fuc5", [b"\xf1\xc3\x02\x00"])
        except Exception as error:  # envytools not configured or not built
            raise unittest.SkipTest(f"envydis unavailable: {type(error).__name__}")

    def check(self, isa, name, code, row, rng):
        self.assertEqual(row["size"], len(code), (isa, name, code.hex(), row))
        dmem = bytes(rng.randrange(256) for _ in range(256)) * 256
        for _ in range(4):
            regs, flags, sp = state(rng)
            if "[" in name:
                regs[0xb] = rng.randrange(0x400, 0xe000) & ~3
                if name.endswith("D[sp+R]"):
                    regs[0xa] = regs[0xb] = rng.randrange(0x40)
                elif name.endswith("[R+R]"):
                    regs[0xa] = regs[9] = rng.randrange(0x40)
            expected.new, expected.before = isa in NEW, regs
            want = expected(code, row["pc"], regs, flags, sp, dmem, Ports())
            got = observed(row, regs, flags, sp, dmem, sp)
            self.assertEqual(got, want, f"{isa} {name}: bytes {code.hex()} printed as {row['asm']!r}, r11={regs[11]:#x}")

    def test_every_form(self):
        for isa in ANY:
            rng = random.Random(f"immediates {isa}")
            cases = []
            for name, head, size, families, tail in forms():
                if isa in families:
                    cases += [(name, head + x.to_bytes(size, "little") + tail) for x in immediates(size, rng)]
            cases = [(name, code) for name, code in cases if defined(name, code)]
            for (name, code), row in zip(cases, decode(isa, [code for _, code in cases])):
                with self.subTest(isa=isa, form=name, code=code.hex()):
                    self.check(isa, name, code, row, rng)

    def test_mov_and_sethi_build_the_address_of_a_stock_function(self):
        # GP102 PMU image, 0x22e4e: a task code address passed as an argument. Above 64 KiB only sethi can reach it.
        rows = decode("fuc5", [b"\x4c\x12\xfb", b"\xf1\xc3\x02\x00", b"\xf1\xc3\x23\x81"])
        self.assertEqual([row["asm"] for row in rows], ["mov $r12 -0x4ee", "sethi $r12 0x20000", "sethi $r12 0x81230000"])
        machine = Falcon(rows)
        seen = []
        for row in rows:
            machine.run(start=row["pc"], budget=1)
            seen.append(machine.regs[12])
        self.assertEqual(seen, [0xfffffb12, 0x2fb12, 0x8123fb12])


if __name__ == "__main__":
    unittest.main()
