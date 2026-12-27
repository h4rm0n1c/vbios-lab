"""Every form of the Falcon executor that has a documented operation, against a decoder of the instruction bytes.

The executor reads the text that envydis prints, and envydis prints some operands already shifted or sign-extended
(`sethi $r12 0x20000` is the encoding f1 c3 02 00, whose immediate field holds 2). `expected` below never sees that text:
it takes the fields out of the bytes and applies the operation of envytools docs/hw/falcon (isa.rst for the forms and the
extension of the immediate, arith.rst, data.rst, io.rst, branch.rst). The forms that only fuc5 and later have (mov 0x/4x/8x/dx,
st 20/21/35, ld 3f, add..sbb 38, compare 24..26, compare and branch 33, iowr f6/f7, mpush f9/2, mpop fb) are not in those
documents; there only the field positions come from envydis/falcon.c. The register order of mpush comes from stock's firmware, see
test_order_of_mpush. The test skips when envydis is not built.

README.md lists what is tested here; test_readme_lists_the_tested_forms keeps that list equal to these tables.
"""
import os
import random
import re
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
# isa.rst, table of $flags
BITS = {**{f"p{n}": n for n in range(8)}, "c": 8, "o": 9, "s": 10, "z": 11, "ie0": 16, "ie1": 17, "ie2": 18, "is0": 20, "is1": 21,
        "is2": 22, "ta": 24}
SPECIAL = {0: "iv0", 1: "iv1", 3: "tv", 4: "sp", 6: "xcbase", 7: "xdbase", 8: "flags", 0xb: "xtargets"}       # isa.rst, table of $sr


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
    """branch.rst, table of conditions: 00..07 and 10..17 a predicate, 08..0e and 18..1f the arithmetic flags."""
    c, o, s, z = (flags[k] for k in "cosz")
    if sub >= 0x1c:
        return {0x1c: s == o and not z, 0x1d: s != o or z, 0x1e: s != o, 0x1f: s == o}[sub]
    if sub & 8 == 0:
        value = flags[f"p{sub & 7}"]
    else:
        value = {0: c, 1: o, 2: s, 3: z, 4: not c and not z, 5: c or z, 6: True}[sub & 7]
    return bool(value) != bool(sub & 0x10)


def expected(code, start, regs, flags, sp, dmem, ports):
    """State after one instruction, from its bytes alone: registers, flags, sp, pc, memory or port access."""
    regs, flags, pc, access = list(regs), dict(flags), start + len(code), []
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
        address = (base + imm * (width // 8)) & M32
        if kind == "R":
            regs[reg] = int.from_bytes(dmem[address:address + width // 8], "little")
            access.append((kind, address, width, regs[reg]))
        else:
            access.append((kind, address, width, regs[reg] & ((1 << width) - 1)))

    def port(kind, reg, address=None):
        address = regs[r2] + field(code, 2, 1) * 4 if address is None else address
        if kind == "R":
            regs[reg] = ports[address]
        access.append((kind, address, 32, regs[reg]))

    def push(value):
        nonlocal sp
        sp = (sp - 4) & 0xffff
        access.append(("W", sp, 32, value))

    def pop():
        nonlocal sp
        value = int.from_bytes(dmem[sp:sp + 4], "little")
        access.append(("R", sp, 32, value))
        sp = (sp + 4) & 0xffff
        return value

    def arithmetic3(dst, a, b, operation):
        res, c, o, s, z = alu(operation, width, regs[a], regs[b], int(flags["c"]))
        sized(dst, res)
        flags.update(c=bool(c), o=bool(o), s=bool(s), z=bool(z))

    def compare(kind, b):
        mask = (1 << width) - 1
        a, b = regs[r2] & mask, b & mask
        res, c, o, s, z = alu(2, width, a, b, 0)
        flags["z"] = z
        flags["c"] = signed(a, width) < signed(b, width) if kind == 5 else c
        if kind == 6:
            flags.update(o=bool(o), s=bool(s))

    def unary(dst, source, kind):
        mask = (1 << width) - 1
        a = regs[source] & mask
        res = {0: ~a, 1: -a, 2: a, 3: a >> width // 2 | a << width // 2, 4: 0, 5: a}[kind] & mask
        if kind != 5:
            sized(dst, res)
        if kind not in (2, 4):
            flags.update(o=kind == 1 and res == 1 << (width - 1), s=bool(res >> (width - 1)), z=res == 0)

    def bit(value, number, kind):
        number = 1 << (number & 31)
        return {9: value | number, 0xa: value & ~number, 0xb: value ^ number}[kind] & M32

    r3, sub3 = (code[2] >> 4, code[2] & 0xf) if len(code) > 2 else (0, 0)
    if op < 0xc0 and low in (0x20, 0x24, 0x25, 0x26) and expected.new:       # the two-byte forms of fuc5
        if low == 0x20:
            memory("W", regs[r2], 0, r1)
        else:
            compare(low & 0xf, regs[r1])
    elif op < 0xc0 and low == 0x32:
        sized(r1, regs[r2])
    elif op < 0xc0 and low == 0x3f:
        memory("R", regs[r2], 0, r1)
    elif op < 0xc0 and low == 0x38 and not expected.new:
        if sub3 == 0:
            memory("W", regs[r2], 0, r1)
        elif sub3 == 1:
            memory("W", sp, regs[r1], r2)
        else:
            compare(sub3, regs[r1])
    elif op < 0xc0 and low == 0x39:
        unary(r1, r2, sub3)
    elif op < 0xc0 and low == 0x3b:
        arithmetic3(r2, r2, r1, sub3)
    elif op < 0xc0 and low == 0x3c and sub3 not in (8, 9):
        arithmetic3(r3, r2, r1, sub3)
    elif op < 0xc0 and low == 0x3d:
        unary(r2, r2, sub)
    elif op == 0xf0 and sub == 0xc:
        value = [flags[k] for k in BITS if BITS[k] == code[2] & 31][0]
        regs[r2] = int(value)
        flags.update(s=False, z=not value)
    elif op == 0xf4 and code[1] in (0x31, 0x32, 0x33):
        name = [k for k in BITS if BITS[k] == code[2] & 31][0]
        flags[name] = {0x31: True, 0x32: False, 0x33: not flags[name]}[code[1]]
    elif op == 0xf8:
        if sub == 0 and r2 == 0:
            pc = pop()
    elif op == 0xf9:
        if sub == 0:
            push(regs[r2])
        elif sub == 1:
            sp = (sp + regs[r2]) & 0xffff & ~3
        elif sub == 2:
            for n in range(r2 + 1):                                  # like push $r0, push $r1, ...
                push(regs[n])
        elif sub == 4:
            pc = regs[r2]
        elif sub == 5:
            push(pc)
            pc = regs[r2]
    elif op == 0xfa:
        port("W", r1, regs[r2])
    elif op == 0xfc:
        regs[r2] = pop()
    elif op == 0xfd and sub3 >= 9:
        regs[r2] = bit(regs[r2], regs[r1], sub3)
    elif op == 0xfd or op == 0xff and sub3 < 0xe:
        dst = r2 if op == 0xfd else r3
        regs[dst], changed = unsized(sub3, regs[r2], regs[r1])
        flags.update({k: bool(v) for k, v in changed.items()})
    elif op == 0xfe:
        read = {"sp": sp, "flags": sum(bool(v) << BITS[k] for k, v in flags.items())}
        name = SPECIAL[r1 if sub3 == 0 else r2]
        if sub3 == 1:
            regs[r1] = read.get(name, expected.special.get(name))
        elif name == "sp":
            sp = regs[r2] & 0xffff & ~3
        elif name == "flags":
            flags = {k: bool(regs[r2] >> b & 1) for k, b in BITS.items()}
        else:
            expected.special[name] = regs[r2]

    elif op < 0xc0 and low < 0x10:                                   # 0x: old st, new mov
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
        if op == 0x7e:
            push(pc)
        pc = field(code, 1, 3)
    elif op < 0xc0 and low == 0x3c and code[2] & 0xf in (8, 9):      # R + R*size
        if code[2] & 0xf == 8:
            memory("R", regs[r2], regs[r1], code[2] >> 4)
        else:
            memory("W", regs[r2], regs[code[2] >> 4], r1)
    elif op == 0xff and code[2] & 0xf in (0xe, 0xf):
        address = regs[r2] + regs[r1] * 4
        port("R", code[2] >> 4, address)
    elif op == 0xf3:
        push(pc)
        pc = field(code, 1, 2)
    elif op == 0xfb:                                                 # mpop, mpopret, mpopadd, mpopaddret
        for n in range(r2, -1, -1):
            regs[n] = pop()
        if sub & 6:
            sp = (sp + field(code, 2, len(code) - 2, True)) & 0xffff & ~3
        if sub & 1:
            pc = pop()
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
            if code[1] == 0x21:
                push(pc)
            pc = field(code, 2, size)
        elif condition(code[1], flags):
            pc = start + field(code, 2, size, True)
    else:
        raise AssertionError(code.hex())
    return {"regs": regs, "flags": {k: bool(v) for k, v in flags.items()}, "sp": sp, "pc": pc & 0xffffff, "access": access,
            "special": expected.special}


expected.new, expected.before, expected.special = True, None, {}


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
        for sub in (*range(0xf), *range(0x10, 0x20)):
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


def register_forms():
    """(name, function that makes the bytes with random registers, families)."""
    out = []

    def add(name, *head, families=ANY, r1=True, r2=True, r3=None, sub=None):
        """r1/r2: free nibbles of byte 1 (else 0); sub: low nibble of byte 2, r3: free high nibble."""
        def make(rng):
            code = bytearray(head)
            if len(code) == 1:
                code.append(0)
            code[1] |= (rng.randrange(16) << 4 if r2 else 0) | (rng.randrange(16) if r1 else 0)
            if sub is not None:
                code.append(sub | (rng.randrange(16) << 4 if r3 else 0))
            return bytes(code)
        out.append((name, make, families))
    for w in range(3):
        z, b = w << 6, f"b{8 << w}"
        add(f"st {b} D[R] R (20)", z | 0x20, families=NEW)
        add(f"st {b} D[sp+R] R (21)", z | 0x21, families=NEW)
        add(f"st {b} D[R] R (38)", z | 0x38, families=OLD, sub=0)
        add(f"st {b} D[sp+R] R (38)", z | 0x38, families=OLD, sub=1)
        add(f"st {b} D[R+R] R", z | 0x3c, families=NEW, sub=9, r3=True)
        add(f"ld {b} R D[R]", z | 0x3f, families=NEW)
        add(f"ld {b} R D[sp+R]", z | 0x3a, sub=0)
        add(f"ld {b} R D[R+R]", z | 0x3c, sub=8, r3=True)
        for sub, name in ((4, "cmpu"), (5, "cmps"), (6, "cmp")):
            add(f"{name} {b} R,R (2x)", z | 0x20 | sub, families=NEW)
            add(f"{name} {b} R,R (38)", z | 0x38, families=OLD, sub=sub)
        add(f"mov {b} R,R (32)", z | 0x32, families=NEW)
        for sub, name in enumerate(("not", "neg", "mov", "hswap")):
            add(f"{name} {b} R,R", z | 0x39, sub=sub, families=OLD if name == "mov" else ANY)
        for sub, name in enumerate(("not", "neg", "mov", "hswap", "clear", "setf")):
            if name != "mov":
                add(f"{name} {b} R", z | 0x3d, sub, r1=False)
        for sub, name in ((0, "add"), (1, "adc"), (2, "sub"), (3, "sbb"), (4, "shl"), (5, "shr"), (7, "sar"), (0xc, "shlc"),
                          (0xd, "shrc")):
            add(f"{name} {b} R,R", z | 0x3b, sub=sub)
            add(f"{name} {b} R,R,R", z | 0x3c, sub=sub, r3=True)
    for bit in BITS.values():
        name = next(k for k in BITS if BITS[k] == bit)
        families = ("fuc4",) + NEW if name in ("ie2", "is2") else ANY
        if bit < 12:
            out.append((f"xbit R,$flags {name}", lambda rng, bit=bit: bytes((0xf0, rng.randrange(16) << 4 | 0xc, bit)), ANY))
        for sub, op in ((0x31, "bset"), (0x32, "bclr"), (0x33, "btgl")):
            out.append((f"{op} $flags {name}", lambda rng, sub=sub, bit=bit: bytes((0xf4, sub, bit)), families))
    add("ret", 0xf8, 0, r1=False, r2=False)
    add("push R", 0xf9, 0, r1=False)
    add("add sp,R", 0xf9, 1, r1=False)
    add("mpush R", 0xf9, 2, r1=False, families=NEW)
    add("bra $r", 0xf9, 4, r1=False)
    add("call $r", 0xf9, 5, r1=False)
    add("iowr I[R] R", 0xfa, sub=0)
    add("iowrs I[R] R", 0xfa, sub=1)
    add("mpop R", 0xfb, 0, r1=False, families=NEW)
    add("mpopret R", 0xfb, 1, r1=False, families=NEW)
    add("pop R", 0xfc, 0, r1=False)
    for sub, name in ((0, "mulu"), (1, "muls"), (2, "sext"), (4, "and"), (5, "or"), (6, "xor"), (9, "bset"), (0xa, "bclr"),
                      (0xb, "btgl")):
        add(f"{name} R,R", 0xfd, sub=sub)
    for sub, name in ((0, "mulu"), (1, "muls"), (2, "sext"), (4, "and"), (5, "or"), (6, "xor"), (8, "xbit"), (0xc, "div"),
                      (0xd, "mod")):
        add(f"{name} R,R,R", 0xff, sub=sub, r3=True)
    add("iords R I[R+R]", 0xff, sub=0xe, r3=True)
    add("iord R I[R+R]", 0xff, sub=0xf, r3=True)
    for number, name in SPECIAL.items():
        out.append((f"mov ${name},R", lambda rng, number=number: bytes((0xfe, rng.randrange(16) << 4 | number, 0)), ANY))
        out.append((f"mov R,${name}", lambda rng, number=number: bytes((0xfe, number << 4 | rng.randrange(16), 1)), ANY))
    return out


def readme_table():
    """The tested forms, one line per instruction, as README.md shows them."""
    names = {}
    for name in [row[0] for row in forms() + register_forms()]:
        name = re.sub(r" \((?:\w\w|short register)\)$", "", name)
        name = re.sub(r"^bra cc \S+", "bra condition,", re.sub(r" b(8|16|32)\b", "", name))
        name = re.sub(r"\$flags (?!R).*", "$flags bit", name)
        name = re.sub(r"\$(?:iv0|iv1|tv|sp|xcbase|xdbase|xtargets|flags)(?=,R$)|(?<=^mov R,)\$\w+", "$special", name)
        word, _, operands = name.partition(" ")
        operands = re.sub(r" (?:e|ne) (?:near|far)$", " e/ne", re.sub(r"^R (?=[DI]\[)|(?<=\]) R$", "", operands))
        names.setdefault(word, {})[operands or "-"] = None
    return ["| instruction | tested operands |", "|---|---|"] + [
        f"| `{word}` | {'; '.join(f'`{x}`' if x != '-' else 'none' for x in sorted(names[word]))} |" for word in sorted(names)]


REFUSED = {                                                          # envydis names them, the executor stops at them
    "iret": "f801", "exit": "f802", "xdfence": "f806", "trap": "f808", "setp bit,R": "f2b803", "setp R,R": "fa9b08",
    "bset/bclr/btgl $flags,R": "f9b9", "xbit R,$flags,R": "fe9b0c", "xbit R,$flags ie/is/ta": "f0bc10", "extr R,R,R": "ff9b87",
    "extrs R,R,R": "ff9b83", "mov R,$pc": "fe5b01", "mov R,$tstatus": "fecb01", "cimov (and the other crypt forms)": "f2bc01",
    "fa/7": "fa9b07", "fe/5": "fe9b05", "f9/3": "f9b3"}


def immediates(size, rng):
    top = 1 << (8 * size)
    fixed = {0, 1, 2, 5, 0x1f, 0x7f, 0x80, 0xff, 0x123, 0x3ff, 0x7fff, 0x8000, 0xffff, 0x20000, 0x7fffff, 0x800000, 0xffffff,
             0x7fffffff, 0x80000000, M32}
    return sorted(x for x in fixed if x < top) + [rng.randrange(top) for _ in range(6)]


def defined(name, code):
    """False for the forms that the executor must not run here: a bit field that leaves the register or that sets bits above
    bit 9, a byte compared with a 16-bit immediate, and a compare and branch whose immediate is narrower than the compare
    and has its top bit set (no document says how it is extended)."""
    if name.startswith(("extr", "ins")):
        imm = field(code, 2, len(code) - 2)
        return imm < 0x400 and (name.startswith("ins") or (imm & 31) + (imm >> 5) < 32)
    if name.startswith("bra b"):
        width, size = 8 << (code[0] >> 6), 1 + (code[1] & 0xf in (0xa, 0xb, 0xe, 0xf))
        if 8 * size > width:
            return False
        return 8 * size == width or field(code, 2, size) >> (8 * size - 1) == 0
    return True


class Ports(dict):
    """Any port answers, with a value that names it."""
    def __contains__(self, key):
        return True

    def __missing__(self, key):
        return 0xa5000000 ^ key


def observed(row, regs, flags, sp, dmem, special):
    machine = Falcon([row], io={})
    machine.io = Ports()
    machine.regs, machine.sp = list(regs), sp
    for name, value in flags.items():
        if name[0] == "p":
            machine.predicates[int(name[1])] = value
        else:
            (machine.flags if name in machine.flags else machine.control_flags)[name] = value
    machine.special.update(special)
    machine.dmem[:] = dmem
    machine.known[:] = b"\1" * len(machine.known)
    result = machine.run(start=row["pc"], budget=1)
    if result["reason"] != "step budget":
        return result["reason"]
    access = [(item["op"], item["address"], item["width"], item["value"]) for item in machine.trace["dmem"]]
    access += [(item["op"], item["port"], 32, item["value"]) for item in machine.trace["io"]]
    after = {**{f"p{n}": bool(v) for n, v in enumerate(machine.predicates)},
             **{k: bool(v) for part in (machine.flags, machine.control_flags) for k, v in part.items()}}
    return {"regs": machine.regs, "flags": after, "sp": machine.sp, "pc": machine.pc & 0xffffff, "access": access,
            "special": machine.special}


def decode(isa, codes):
    """Rows of envydis, one per code. Each code has its own slot; whole instructions fill the rest of it."""
    data = b"".join(code + (b"" if len(code) % 2 == 0 else b"\x10\xba\x00")
                    + b"\xf8\x02" * ((SLOT - len(code) - len(code) % 2 * 3) // 2) for code in codes)
    rows = {row["pc"]: row for row in firmware._parse_falcon_listing(firmware._envydis(isa, data, 0, len(data)))}
    return [rows[n * SLOT] for n in range(len(codes))]


def state(rng):
    """Registers that serve as numbers, addresses (aligned, inside DMEM) and carry or no carry."""
    regs = [rng.choice((0, 1, 0x7f, 0x80, 0xffff, 0x7fffffff, 0x80000000, M32, rng.randrange(1 << 32))) for _ in range(16)]
    flags = {k: bool(rng.randrange(2)) for k in BITS}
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
            self.compare(isa, name, code, row, regs, flags, sp, dmem, rng)

    def compare(self, isa, name, code, row, regs, flags, sp, dmem, rng):
        special = {k: rng.randrange(1 << 32) for k in SPECIAL.values() if k not in ("sp", "flags")}
        expected.new, expected.before, expected.special = isa in NEW, regs, dict(special)
        want = expected(code, row["pc"], regs, flags, sp, dmem, Ports())
        got = observed(row, regs, flags, sp, dmem, special)
        for side in (want, got):
            if isinstance(side, dict):
                side["access"] = sorted(side["access"])              # the order in time of one mpush is not known
        self.assertEqual(got, want, f"{isa} {name}: bytes {code.hex()} printed as {row['asm']!r}, before: "
                                    f"{[hex(x) for x in regs]} {flags}")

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

    def test_every_register_form(self):
        for isa in ANY:
            rng, cases = random.Random(f"registers {isa}"), []
            for name, make, families in register_forms():
                if isa in families:
                    cases += [(name, make(rng)) for _ in range(24)]
            for (name, code), row in zip(cases, decode(isa, [code for _, code in cases])):
                with self.subTest(isa=isa, form=name, code=code.hex()):
                    self.assertEqual(row["size"], len(code), (isa, name, code.hex(), row))
                    dmem = bytes(rng.randrange(256) for _ in range(256)) * 256
                    for _ in range(8):
                        regs, flags, sp = state(rng)
                        a, b = code[1] >> 4, code[1] & 0xf
                        if name.startswith(("bra $r", "call $r")):
                            regs[a] &= 0xffffff
                        elif "[sp+R]" in name:
                            regs[b] = rng.randrange(0x40)
                        elif "[R" in name:                           # index first: base and index may be one register
                            index = {0xfa: a, 0xff: b}.get(code[0], code[2] >> 4 if name.startswith("st") and len(code) > 2 else b)
                            regs[index] = rng.randrange(0x40)
                            regs[a] = regs[a] * 4 if a == index and "R+R" in name else rng.randrange(0x400, 0xe000) & ~3
                        self.compare(isa, name, code, row, regs, flags, sp, dmem, rng)

    def test_refused_forms(self):
        codes = [bytes.fromhex(code) for code in REFUSED.values()]
        for name, code, row in zip(REFUSED, codes, decode("fuc6", codes)):
            with self.subTest(form=name, row=row["asm"]):
                got = observed(row, [0] * 16, dict.fromkeys(BITS, False), 0x1000, bytes(0x10000), {})
                self.assertIsInstance(got, str, got)

    def test_compare_and_branch_without_an_established_immediate_stops(self):
        for isa in NEW:
            cases = [(name, head + x.to_bytes(size, "little") + tail)
                     for name, head, size, families, tail in forms() if name.startswith("bra b") and isa in families
                     for x in immediates(size, random.Random(f"compare {isa}"))]
            cases = [(name, code) for name, code in cases if not defined(name, code)]
            self.assertEqual({name.split(" ", 1)[1].rsplit(" ", 2)[0] for name, _ in cases},
                             {"b8 R,I16", "b16 R,I8", "b32 R,I8", "b32 R,I16"})
            for (name, code), row in zip(cases, decode(isa, [code for _, code in cases])):
                with self.subTest(isa=isa, form=name, code=code.hex()):
                    got = observed(row, [0] * 16, dict.fromkeys(BITS, False), 0x1000, bytes(0x10000), {})
                    self.assertIn("unsupported bra", got if isinstance(got, str) else "")

    def test_readme_lists_the_tested_forms(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as file:
            text = file.read()
        self.assertIn("\n".join(readme_table()), text)
        for name in REFUSED:
            self.assertIn(f"`{name.split(' (')[0]}`", text)

    def test_order_of_mpush(self):
        """mpush stores like push $r0, push $r1, ...: stock's own firmware shows it.

        The PMU firmware of GP102 builds the first stack frame of a task by hand (0x583b..0x5854 of the image that the 580.178.04
        driver loads) and starts the task with the code that also restores a task (0x1cc7..0x1ce1). The argument of the task must
        arrive in $r10, where the task code reads it, and the entry address must be what iret takes from the stack.
        """
        build = [b"\xa0\xab", b"\xb8\xae\x44\x00\x02", b"\xdf\x00\x00\x30\x00", b"\xb5\xec\x06", b"\xa0\xef", b"\xb2\xaf",
                 b"\xbd\x94", b"\xb8\xff\x48\x00\x02", b"\xa0\xf9", b"\xb2\xfa"]
        restore = [b"\xfe\xa4\x00", b"\xfc\x80", b"\xfc\x80", b"\xfe\x88\x00", b"\xfb\xf0"]
        rows = decode("fuc5", build + restore)
        self.assertEqual([row["asm"] for row in rows], [
            "st b32 D[$r10] $r11", "sub b32 $r14 $r10 0x44", "mov $r15 0x300000", "st b32 D[$r14+0x18] $r12", "st b32 D[$r14] $r15",
            "mov b32 $r15 $r10", "clear b32 $r9", "sub b32 $r15 $r15 0x48", "st b32 D[$r15] $r9", "mov b32 $r10 $r15",
            "mov $sp $r10", "pop $r8", "pop $r8", "mov $flags $r8", "mpop $r15"])
        machine = Falcon(rows)
        machine.known[:] = b"\1" * len(machine.known)
        machine.regs[10:13] = 0x4000, 0x12345, 0xa5c3
        for row in rows:
            self.assertEqual(machine.run(start=row["pc"], budget=1)["reason"], "step budget")
        self.assertEqual(machine.regs[10], 0xa5c3)
        self.assertEqual([n for n, value in enumerate(machine.regs) if value], [10])
        self.assertEqual(machine.read(machine.sp, 32, 0), 0x12345)          # iret
        self.assertEqual(machine._flags_word(), 0x300000)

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
