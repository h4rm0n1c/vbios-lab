#!/usr/bin/env python3
"""nvx_pmufacts.py: what one function of a PMU image does, on every path, worked out from its instructions and checked against runs of them.

    python3 nvx_pmufacts.py facts IMAGE:0xADDR [--open 0xADDR,...] [--rounds N]     every path: the conditions, what it writes, calls and returns

[D] Every path through the function is followed with unknown inputs. An expression names where a value comes from: a0..a5 = the arguments
($r10..$r15), b8[x]/b16[x]/b32[x] = what the memory at x holds when the function starts, io[p] = an I/O port, ret1.. = what a call returned,
in3 = a register that nothing has set. `&`, `>>`, `/` are on 32-bit unsigned words, `<s` compares signed, `<` unsigned.
[E] The same function then runs in the Falcon model of vbios-lab with random inputs and random memory; each run must take exactly one of the
paths and end with the same writes, calls and result. `runs` says how many runs did, and on which paths.

Callees: a short one without a branch or a call is followed too; another one (and each of --open) stays a call with its arguments. Memory that is
read after a call is marked (`after 1`), unless every path of the callee is known to write nothing. A path that goes round a loop more than
--rounds times is cut: such a function is not "whole". Two addresses that are written and read under different names are taken as different
(`apart` lists them); a run in which they meet is not compared.
A path on which the firmware does not return is only counted: its conditions are not printed.
"""
import argparse
import functools
import random
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nvx_pmumerge as pm                       # noqa: E402

M32 = 0xffffffff
SMALL = 14


class Unsupported(Exception):
    pass


# --- expressions: an int, or (operation, operand, ...) ------------------------------------------------------------------------------

def signed(v, w=32):
    return v - (1 << w) if v >> (w - 1) & 1 else v


def bits(e):
    """The bits that can be set in the value."""
    if isinstance(e, int):
        return e
    if e[0] == "mem":
        return (1 << e[1]) - 1
    if e[0] == "&":
        return bits(e[1]) & bits(e[2])
    if e[0] in "|^":
        return bits(e[1]) | bits(e[2])
    if e[0] == "<<" and isinstance(e[2], int):
        return bits(e[1]) << e[2] & M32
    if e[0] == ">>" and isinstance(e[2], int):
        return bits(e[1]) >> e[2]
    if e[0] == "?":
        return 1
    if e[0] == "*":
        n = bits(e[1]).bit_length() + bits(e[2]).bit_length()
        return (1 << min(n, 32)) - 1
    if e[0] == "+":
        n = max(bits(e[1]).bit_length(), bits(e[2]).bit_length()) + 1
        return (1 << min(n, 32)) - 1
    return M32


COUNT = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "&": lambda a, b: a & b, "|": lambda a, b: a | b,
         "^": lambda a, b: a ^ b, "<<": lambda a, b: a << (b & 31), ">>": lambda a, b: a >> (b & 31), ">>s": lambda a, b: signed(a) >> (b & 31),
         "/": lambda a, b: M32 if b == 0 else a // b, "%": lambda a, b: a if b == 0 else a % b}
COUNT["%"] = lambda a, b: a - (M32 if b == 0 else a // b) * b


def op(o, a, b):
    if isinstance(a, int) and isinstance(b, int):
        return COUNT[o](a, b) & M32
    if o == "-" and isinstance(b, int):
        o, b = "+", -b & M32
    if o in ("+", "&", "|", "^", "*") and isinstance(a, int):
        a, b = b, a
    if isinstance(b, int):
        if b == 0:
            if o in ("+", "|", "^", "<<", ">>", ">>s"):
                return a
            if o in ("&", "*"):
                return 0
        if o == "*" and b == 1:
            return a
        if o == "+" and a[0] == "+" and isinstance(a[2], int):
            return op("+", a[1], a[2] + b & M32)
        if o == "&":
            if bits(a) & ~b & M32 == 0:
                return a
            if bits(a) & b == 0:
                return 0
            if a[0] == "&" and isinstance(a[2], int):
                return op("&", a[1], a[2] & b)
            if a[0] in ("|", "^"):              # parts of a word that was put together
                x, y = op("&", a[1], b), op("&", a[2], b)
                if x == 0 or y == 0 or isinstance(x, int) or isinstance(y, int):
                    return op(a[0], x, y)
        if o == ">>" and bits(a) >> (b & 31) == 0:
            return 0
        if o == "|" and a[0] == "|" and isinstance(a[2], int):
            return op("|", a[1], a[2] | b)
    if o == "^" and a == b or o == "-" and a == b:
        return 0
    if o in "&|" and a == b:
        return a
    return (o, a, b)


def low(e, w):
    return e if w == 32 else op("&", e, (1 << w) - 1)


def merge(old, new, w):
    """A write of the low w bits: the others stay."""
    return low(new, w) if w == 32 else op("|", op("&", old, M32 << w & M32), low(new, w))


def sign(e, w):
    if w == 32:
        return e
    if isinstance(e, int):
        return signed(e & (1 << w) - 1, w) & M32
    return ("sext", w, low(e, w)) if bits(e) >> (w - 1) else e


def text(e, names=None, top=True):
    t = functools.partial(text, names=names, top=False)
    if names and not isinstance(e, int) and e in names:
        return names[e]
    if isinstance(e, int):
        if names and e in names:
            return names[e]
        return f"{e:#x}" if e > 9 else str(e)
    if e[0] in ("in", "a", "ret"):
        return f"{e[0]}{e[1]}"
    if e[0] == "sp":
        return "frame"
    if e[0] == "lost":
        return "?"
    if e[0] == "mem":
        return f"b{e[1]}[{text(e[2], names)}{f' after {e[3]}' if e[3] else ''}]"
    if e[0] == "io":
        return f"io[{text(e[1], names)}{f' #{e[2]}' if e[2] else ''}]"
    if e[0] == "?":
        return f"({condition(e[1], names)} ? 1 : 0)"
    if e[0] == "sext":
        return f"sext{e[1]}({text(e[2], names)})"
    if e[0] == "+" and isinstance(e[2], int) and e[2] > 0xfffff000:
        s = f"{t(e[1])} - {-e[2] & M32:#x}"
    else:
        s = f"{t(e[1])} {e[0]} {t(e[2])}"
    return s if top else f"({s})"


def condition(c, names=None):
    kind, w, a, b = c
    return f"{text(a, names, False)} {kind} {text(b, names, False)}" + ("" if w == 32 else f" (b{w})")


NOT = {"==": "!=", "<": ">=", "<s": ">=s", "!=": "==", ">=": "<", ">=s": "<s", ">": "<=", "<=": ">", ">s": "<=s", "<=s": ">s"}


def judge(kind, w, a, b):
    a, b = a & (1 << w) - 1, b & (1 << w) - 1
    if kind.endswith("s"):
        a, b, kind = signed(a, w), signed(b, w), kind[:-1]
    return {"==": a == b, "!=": a != b, "<": a < b, ">=": a >= b, ">": a > b, "<=": a <= b}[kind]


# --- every path ---------------------------------------------------------------------------------------------------------------------

class State:
    __slots__ = ("pc", "regs", "flags", "frames", "saved", "mem", "log", "conds", "epoch", "ios", "calls", "turns", "order", "apart", "every", "kept")

    def copy(self):
        s = State()
        s.pc, s.flags, s.epoch, s.calls = self.pc, self.flags, self.epoch, self.calls
        s.regs, s.frames, s.mem, s.log, s.conds, s.ios, s.turns, s.order, s.every, s.kept = (
            type(x)(x) for x in (self.regs, self.frames, self.mem, self.log, self.conds, self.ios, self.turns, self.order, self.every, self.kept))
        s.apart = self.apart
        return s


BRANCH = {"e": ("==",), "z": ("==",), "ne": ("!=",), "nz": ("!=",), "b": ("<",), "c": ("<",), "ae": (">=",), "nc": (">=",), "a": (">",), "be": ("<=",),
          "l": ("<s",), "ge": (">=s",), "g": (">s",), "le": ("<=s",)}
LOGIC = {"and": "&", "or": "|", "xor": "^"}


class Paths:
    def __init__(self, image, start, opened=(), rounds=3, limit=400, inside=False, depth=0):
        self.image, self.start, self.rounds, self.limit, self.inside, self.depth = image, start, rounds, limit, inside, depth
        self.rows, self.next = {}, {}
        for f in image.functions.values():
            for pc, size, t in f.raw:
                self.rows[pc], self.next[pc] = t, pc + size
        self.opened, self.followed, self.done, self.cut, self.apart = set(opened), set(), [], 0, set()
        self.whole = True

    def small(self, pc):
        f = self.image.functions.get(pc)
        if f is None or pc in self.opened or f.n > SMALL:
            return False
        return all(not t.startswith(("call", "exit", "jump", "bset $flags", "bclr $flags", "sleep", "??", "unk", "iret")) for t in f.tokens)

    def pure(self, pc):
        """Every path of the callee is known, and none writes, calls something that does, or touches a port."""
        known = self.image.__dict__.setdefault("pure", {})
        if pc not in known:
            known[pc] = False                    # a callee that leads back to itself
            if pc in self.image.functions and self.depth < 6:
                p = Paths(self.image, pc, depth=self.depth + 1)
                try:
                    p.run()
                    known[pc] = p.whole and all(how == "returns" and all(x[0] == "call" and self.pure(x[2]) for x in s.log) for s, how in p.done)
                except Unsupported:
                    pass
        return known[pc]

    def run(self):
        s = State()
        s.pc, s.flags, s.epoch, s.calls, s.saved = self.start, None, 0, 0, None
        s.regs = [("in", n) for n in range(10)] + [("a", n) for n in range(6)] + [("sp", 0)]
        s.frames, s.mem, s.log, s.conds, s.ios, s.turns, s.order, s.apart, s.every, s.kept = [], {}, [], {}, {}, {}, [], self.apart, [], set()
        todo = [s]
        while todo:
            s = todo.pop()
            if len(self.done) > self.limit:
                raise Unsupported(f"more than {self.limit} paths")
            todo += self.step(s)
        return self.done

    def step(self, s):
        while True:
            pc = s.pc
            t = self.rows.get(pc)
            if t is None:
                raise Unsupported(f"no code at {pc:#x}")
            s.order.append(pc)
            s.pc = self.next[pc]
            out = self.one(s, pc, t)
            if out is not None:
                return out

    def jump(self, s, pc, target):
        if target <= pc:
            s.turns[pc] = s.turns.get(pc, 0) + 1
            if s.turns[pc] > self.rounds:
                self.cut += 1
                self.whole = False
                return False
        s.pc = target
        return True

    def back(self, s):
        """A return: of a followed callee, or the end of the path."""
        if s.frames:
            s.pc = s.frames.pop()
            return None
        self.done.append((s, "returns"))
        return []

    def load(self, s, w, at):
        for (a, width), v in reversed(list(s.mem.items())):
            if a == at:
                if width == w:
                    return v
                if w < width:
                    return low(v, w)
                raise Unsupported("a load wider than the store before it")
            base = lambda x: (x[1], x[2]) if isinstance(x, tuple) and x[0] == "+" and isinstance(x[2], int) else (x, 0) if isinstance(x, tuple) else (0, x)
            (p, i), (q, j) = base(a), base(at)
            if p == q:
                if i < j + w // 8 and j < i + width // 8:
                    if i <= j and j + w // 8 <= i + width // 8:
                        return low(op(">>", v, 8 * (j - i)), w)
                    raise Unsupported("a load that only partly meets a store")
            elif not (self.stack(a) != self.stack(at)):
                self.apart.add((a, at))
        if self.stack(at) and not s.epoch and not self.inside:
            raise Unsupported("a stack word that nothing has set")
        return ("mem", w, at, s.epoch)

    @staticmethod
    def stack(x):
        return isinstance(x, tuple) and (x[0] == "sp" or x[0] == "+" and Paths.stack(x[1]))

    def store(self, s, w, at, v):
        v = low(v, w)
        for key in [k for k in s.mem if k[0] == at]:
            if key[1] > w:
                old = s.mem[key]
                v2 = op("|", op("&", old, (1 << key[1]) - (1 << w)), v)
                s.mem[key] = v2
                break
            del s.mem[key]
        else:
            s.mem[at, w] = v
        s.every.append((w, at, v))
        if not self.stack(at):
            s.log.append(("write", w, at, v))

    def split(self, s, pc, cond, target):
        """Both ways of a branch; one when the path or plain numbers decide it."""
        kind, w, a, b = cond
        a, b = low(a, w), low(b, w)
        if isinstance(a, int) and not isinstance(b, int) and kind in ("==", "!="):
            a, b = b, a
        if isinstance(a, tuple) and a[0] == "?" and isinstance(b, int) and kind in ("==", "!=") and b in (0, 1):
            k2, w, a, b2 = a[1]
            kind, b = (k2 if (kind == "==") == (b == 1) else NOT[k2]), b2
        answer = None
        if isinstance(a, int) and isinstance(b, int):
            answer = judge(kind, w, a, b)
        elif a == b:
            answer = kind in ("==", ">=", "<=", ">=s", "<=s")
        elif isinstance(b, int):
            top = bits(a)
            if kind == "==" and b & ~top:
                answer = False
            elif kind == "!=" and b & ~top:
                answer = True
            elif kind in ("<", ">=") and b > top:
                answer = kind == "<"
            elif kind in (">", "<=") and b >= top:
                answer = kind == "<="
        if answer is None and kind in ("<s", ">=s") and b == 0 and w == 32 and a[0] == "^":      # the sign of x ^ y, when both signs are known
            signs = [next((truth == (k[0] == "<s") for k, truth in s.conds.items() if k[0] in ("<s", ">=s") and k[1:] == (32, x, 0)), None) for x in a[1:]]
            if None not in signs:
                answer = (signs[0] != signs[1]) == (kind == "<s")
        key = (kind, w, a, b)
        if answer is None:
            for k, truth in s.conds.items():
                if k == key:
                    answer = truth
                elif k == (NOT[kind], w, a, b):
                    answer = not truth
                elif k[1:3] == key[1:3] and isinstance(b, int) and isinstance(k[3], int):
                    know = k[0] if truth else NOT[k[0]]
                    if know == "==":
                        answer = judge(kind, w, k[3], b)
                    else:                    # an order known before may settle this one
                        ok = [v for v in {0, 1, b - 1, b, b + 1, k[3] - 1, k[3], k[3] + 1, (1 << w) - 1, 1 << (w - 1), (1 << (w - 1)) - 1} if 0 <= v < 1 << w and v & ~bits(a) == 0 and judge(know, w, v, k[3])]
                        got = {judge(kind, w, v, b) for v in ok}
                        if len(got) == 1 and bits(a) in ((1 << w) - 1, 0xff, 0xffff, M32):
                            answer = got.pop()
                if answer is not None:
                    break
        out = []
        for truth in (True, False):
            if answer is not None and truth != answer:
                continue
            n = s.copy() if answer is None else s
            if answer is None:
                n.conds[key] = truth
            if truth:
                if self.jump(n, pc, target):
                    out.append(n)
            else:
                out.append(n)
        return out

    def flag(self, s, name):
        f = s.flags
        if f is None:
            raise Unsupported("flags that nothing has set")
        kind = BRANCH[name][0]
        if f[0] == "cmp":
            return (kind, *f[1:])
        if f[0] == "logic" and kind not in ("<", ">=", ">", "<=") or kind in ("==", "!="):
            return (kind, f[1], f[2], 0)
        raise Unsupported(f"condition {name} after {f[0]}")

    def one(self, s, pc, t):
        r = s.regs
        R = lambda name: r[int(name[2:])]
        V = lambda name: R(name) if name.startswith("$r") else pm.value(name)

        def put(name, v, w=32):
            n = int(name[2:])
            r[n] = v if w == 32 else merge(r[n], v, w)

        def address(inside):
            if inside.startswith("$sp"):
                return op("+", r[16], pm.value(inside[4:]) if "+" in inside else 0)
            a, _, b = inside.partition("+")
            if "*" in b:
                b, _, k = b.partition("*")
                return op("+", R(a), op("*", R(b), pm.value(k)))
            return op("+", R(a), V(b) if b else 0)
        if m := pm.JUMP.match(t):
            kind, middle, number = m.groups()
            target = pm.value(number) if kind in ("call", "lcall", "lbra") else pm.value(number) - self.image.delta
            middle = middle.split()
            if "call" in kind:
                if self.small(target) and len(s.frames) < 4:
                    self.followed.add(target)
                    s.frames.append(s.pc)
                    s.pc = target
                    return None
                return self.call(s, target)
            if not middle:
                return None if self.jump(s, pc, target) else []
            if len(middle) == 1:
                return self.split(s, pc, self.flag(s, middle[0]), target)
            w, a, b, cond = int(middle[0][1:]), R(middle[1]), V(middle[2]), middle[3]
            return self.split(s, pc, (BRANCH[cond][0], w, a, b), target)
        o, _, rest = t.partition(" ")
        if o in ("call", "lcall"):
            return self.call(s, R(rest.split()[-1]))
        if o == "ret":
            return self.back(s)
        if o == "exit":
            self.done.append((s, "stops"))
            return []
        if m := re.match(r"mpush \$r(\d+)$", t):
            n = int(m[1]) + 1
            r[16] = op("+", r[16], -4 * n & M32)
            for i in range(n):                  # $r0 is at the highest address
                self.store(s, 32, op("+", r[16], 4 * (n - 1 - i)), r[i])
                s.kept.add(op("+", r[16], 4 * i))
            return None
        if m := re.match(r"(mpopret|mpopaddret|mpop) \$r(\d+)(?: (0x[0-9a-f]+))?$", t):
            n = int(m[2]) + 1
            for i in range(n):
                r[i] = self.load(s, 32, op("+", r[16], 4 * (n - 1 - i)))
            r[16] = op("+", r[16], 4 * n + (pm.value(m[3]) if m[3] else 0))
            return self.back(s) if m[1] != "mpop" else None
        if m := re.match(r"(push|pop) (\$r\d+)$", t):
            if m[1] == "push":
                r[16] = op("+", r[16], M32 - 3)
                self.store(s, 32, r[16], R(m[2]))
                s.kept.add(r[16])
            else:
                put(m[2], self.load(s, 32, r[16]))
                r[16] = op("+", r[16], 4)
            return None
        if m := re.match(r"add \$sp (\S+)$", t):
            r[16] = op("+", r[16], V(m[1]))
            return None
        if m := re.match(r"mov (\$r\d+) \$sp$", t):
            put(m[1], r[16])
            return None
        if m := re.match(r"mov(?: b(8|16|32))? (\$r\d+) (\$r\d+|-?0x[0-9a-f]+)$", t):
            put(m[2], V(m[3]), int(m[1] or 32))
            return None
        if m := re.match(r"clear b(\d+) (\$r\d+)$", t):
            put(m[2], 0, int(m[1]))
            return None
        if m := re.match(r"sethi (\$r\d+) (\S+)$", t):
            put(m[1], op("|", low(R(m[1]), 16), pm.value(m[2])))
            return None
        if m := re.match(r"ld b(\d+) (\$r\d+) D\[(.+)\]$", t):
            put(m[2], self.load(s, int(m[1]), address(m[3])))
            return None
        if m := re.match(r"st b(\d+) D\[(.+)\] (\$r\d+)$", t):
            self.store(s, int(m[1]), address(m[2]), R(m[3]))
            return None
        if m := re.match(r"iords? (\$r\d+) I\[(.+)\]$", t):
            at = address(m[2])
            n = s.ios[at] = s.ios.get(at, -1) + 1
            put(m[1], ("io", at, n))
            s.log.append(("in", at, n))
            return None
        if m := re.match(r"iowrs? I\[(.+)\] (\$r\d+)$", t):
            s.log.append(("out", address(m[1]), R(m[2])))
            return None
        if m := re.match(r"cmp(u|s)? b(\d+) (\$r\d+) (\S+)$", t):
            w = int(m[2])
            s.flags = ("cmp", w, low(R(m[3]), w), low(V(m[4]), w))
            return None
        if m := re.match(r"(and|or|xor) (\$r\d+)(?: (\$r\d+))? (\S+)$", t):
            v = op(LOGIC[m[1]], R(m[3] or m[2]), V(m[4]))
            put(m[2], v)
            s.flags = ("logic", 32, v)
            return None
        if m := re.match(r"(add|sub|shl|shr|sar) b(\d+) (\$r\d+)(?: (\$r\d+))? (\S+)$", t):
            w, a, b = int(m[2]), low(R(m[4] or m[3]), int(m[2])), low(V(m[5]), int(m[2]))
            if m[1] in ("shl", "shr", "sar"):
                b = op("&", b, w - 1)
            if m[1] == "sar":
                v = low(op(">>s", sign(a, w), b), w)
            else:
                v = low(op({"add": "+", "sub": "-", "shl": "<<", "shr": ">>"}[m[1]], a, b), w)
            put(m[3], v, w)
            s.flags = ("cmp", w, a, b) if m[1] == "sub" else (m[1], w, v)
            return None
        if m := re.match(r"(mulu|muls) (\$r\d+)(?: (\$r\d+))? (\S+)$", t):
            a, b = low(R(m[3] or m[2]), 16), low(V(m[4]), 16)
            put(m[2], op("*", sign(a, 16), sign(b, 16)) if m[1] == "muls" else op("*", a, b))
            return None
        if m := re.match(r"(div|mod) (\$r\d+) (\$r\d+) (\S+)$", t):
            put(m[2], op("/" if m[1] == "div" else "%", R(m[3]), V(m[4])))
            return None
        if m := re.match(r"(not|neg) b(\d+) (\$r\d+)(?: (\$r\d+))?$", t):
            w = int(m[2])
            a = low(R(m[4] or m[3]), w)
            v = low(op("^", a, (1 << w) - 1) if m[1] == "not" else op("-", 0, a), w)
            put(m[3], v, w)
            s.flags = (m[1], w, v)
            return None
        if m := re.match(r"extr(s)? (\$r\d+) (\$r\d+) (0x[0-9a-f]+):(0x[0-9a-f]+)$", t):
            lo, hi = int(m[4], 16), int(m[5], 16)
            v = op("&", op(">>", R(m[3]), lo), (1 << (hi - lo + 1)) - 1)
            v = sign(v, hi - lo + 1) if m[1] else v
            put(m[2], v)
            s.flags = ("extr", 32, v)
            return None
        if m := re.match(r"ins (\$r\d+) (\$r\d+) (0x[0-9a-f]+):(0x[0-9a-f]+)$", t):
            lo, hi = int(m[3], 16), int(m[4], 16)
            mask = (1 << (hi - lo + 1)) - 1
            put(m[1], op("|", op("&", R(m[1]), ~(mask << lo) & M32), op("<<", op("&", R(m[2]), mask), lo)))
            return None
        if m := re.match(r"sext (\$r\d+)(?: (\$r\d+))? (0x[0-9a-f]+)$", t):
            v = sign(R(m[2] or m[1]), pm.value(m[3]) + 1)
            put(m[1], v)
            s.flags = ("logic", 32, v)
            return None
        if m := re.match(r"xbit (\$r\d+) \$flags (z|c)$", t):
            c = self.flag(s, m[2])
            v = int(judge(*c)) if isinstance(c[2], int) and isinstance(c[3], int) else ("?", c)
            put(m[1], v)
            s.flags = ("logic", 32, v)
            return None
        if m := re.match(r"xbit (\$r\d+) (\$r\d+) (\S+)$", t):
            v = op("&", op(">>", R(m[2]), op("&", V(m[3]), 31)), 1)
            put(m[1], v)
            s.flags = ("logic", 32, v)
            return None
        if m := re.match(r"(bset|bclr) (\$r\d+) (\S+)$", t):
            bit = op("<<", 1, op("&", V(m[3]), 31))
            put(m[2], op("|", R(m[2]), bit) if m[1] == "bset" else op("&", R(m[2]), op("^", bit, M32)))
            return None
        raise Unsupported(f"{pc:#x} {t}")

    def call(self, s, target):
        s.calls += 1
        s.log.append(("call", s.calls, target, tuple(s.regs[10:16])))
        s.every.append(s.calls)
        if not isinstance(target, int) or not self.pure(target):
            s.epoch = s.calls
            off = lambda x: (x[2] if isinstance(x[2], int) else 0x80000000) if x[0] == "+" else 0      # an offset that is not known: anywhere
            given = [signed(off(a)) for a in s.regs[10:16] if self.stack(a)]
            for key in list(s.mem):                # the callee can write anywhere but in the saved registers and in the frame below what it was given
                if not self.stack(key[0]) or key[0] not in s.kept and any(signed(off(key[0])) >= g for g in given):
                    del s.mem[key]
        s.regs[9:16] = [("in", 9)] + [("ret", s.calls)] + [("lost", s.calls, n) for n in range(5)]
        s.flags = None
        return None


# --- the same function in the Falcon model ------------------------------------------------------------------------------------------

def value_of(e, env):
    if isinstance(e, int):
        return e
    if e in env["seen"]:
        return env["seen"][e]
    o = e[0]
    if o == "mem":
        v = env["memory"](value_of(e[2], env), e[1], e[3])
    elif o in ("in", "a", "ret", "io", "sp"):
        v = env[o](*e[1:]) if o != "io" else env["io"](value_of(e[1], env), e[2])
    elif o == "sext":
        v = signed(value_of(e[2], env), e[1]) & M32
    elif o == "?":
        v = int(judge(e[1][0], e[1][1], value_of(e[1][2], env), value_of(e[1][3], env)))
    else:
        v = COUNT[o](value_of(e[1], env), value_of(e[2], env)) & M32
    env["seen"][e] = v
    return v


def runs(paths, count=2000, seed=1):
    """{path number: runs} and the first run that does not agree with the paths, or None."""
    sys.path.append(str(pm.fw.VBL / "vbioslab"))
    from falcon_exec import Falcon, Stop
    image, rng = paths.image, random.Random(seed)
    constants = [0, 1, 2, 3, 0xff, 0xffff, M32, 0x80000000, 0x7fffffff]
    for f in [image.functions[image.where[paths.start][0]], *(image.functions[a] for a in paths.followed)]:
        constants += [pm.value(x) + d & M32 for _pc, _s, t in f.raw for x in re.findall(pm.NUM, t) for d in (-1, 0, 1) if not pm.JUMP.match(t) or t.startswith("bra b")]

    top = 0x7f000000
    rows = [{"pc": pc, "size": paths.next[pc] - pc, "asm": _absolute(t, image.delta)} for pc, t in paths.rows.items()]
    model = Falcon(rows)
    class Run(Falcon):
        def read(self, addr, width, pc):
            return int.from_bytes(bytes(self.byte(addr + i & M32) for i in range(width // 8)), "little")

        def byte(self, a):
            if a not in self.now:
                self.draw(a & ~3)
            return self.now[a]

        def draw(self, a):
            v = rng.choice(constants) if rng.random() < .6 else rng.choice(self.drawn) if self.drawn and rng.random() < .4 else rng.getrandbits(32)
            self.drawn.append(v)
            for i, b in enumerate(v.to_bytes(4, "little")):
                if a + i not in self.now:
                    self.first[a + i] = self.now[a + i] = b

        def write(self, addr, width, value, pc):
            for i in range(width // 8):
                self.byte(addr + i & M32)
            for i, b in enumerate((value & (1 << width) - 1).to_bytes(width // 8, "little")):
                self.now[addr + i & M32] = b
            if not top - 0x10000 < addr < top + 0x1000:
                self.log.append(("write", width, addr, value & (1 << width) - 1))

        def _translate(self, pc):
            return pc >> 8, None

        def _step(self, pc, asm):
            if asm == "exit":
                raise Stop("stops")
            m = re.match(r"l?call (?:b32 )?(\S+)", asm)
            if m:
                target = self.regs[int(m[1][2:])] if m[1].startswith("$r") else int(m[1], 16)
                if target not in paths.followed or m[1].startswith("$r") or len(self.back) >= 4:
                    self.log.append(("call", target, tuple(self.regs[10:16])))
                    v = rng.choice([0, 1, rng.choice(constants), rng.getrandbits(32)])
                    self.rets.append(v)
                    self.regs[9:16] = [rng.getrandbits(32) for _ in range(7)]
                    self.regs[10] = v
                    return
                self.back.append(self.pc)
                self.pc = target
                return
            if asm == "ret":
                return self.leave()
            if m := re.match(r"(mpopret|mpopaddret|mpop) \$r(\d+)(?: (0x[0-9a-f]+))?$", asm):
                for i in range(int(m[2]) + 1):
                    self.regs[i] = self.read(self.sp + 4 * (int(m[2]) - i), 32, pc)
                self.sp += 4 * (int(m[2]) + 1) + int(m[3] or "0", 16)
                return self.leave() if m[1] != "mpop" else None
            if m := re.match(r"iords? \$r(\d+) I\[\$r(\d+)(?:\+(0x[0-9a-f]+))?\]", asm):
                port = self.regs[int(m[2])] + int(m[3] or "0", 16) & M32
                v = rng.choice([0, rng.choice(constants), rng.getrandbits(32)])
                self.ports.setdefault(port, []).append(v)
                self.regs[int(m[1])] = v
                self.log.append(("in", port))
                return
            if m := re.match(r"iowrs? I\[\$r(\d+)(?:\+(0x[0-9a-f]+))?\] \$r(\d+)", asm):
                self.log.append(("out", self.regs[int(m[1])] + int(m[2] or "0", 16) & M32, self.regs[int(m[3])]))
                return
            if re.match(r"add \$sp ", asm):
                self.sp = self.sp + signed(pm.value(asm.split()[-1])) & M32
                return
            if m := re.match(r"mov \$r(\d+) \$sp$", asm):
                self.regs[int(m[1])] = self.sp
                return
            super()._step(pc, asm)

        def leave(self):
            if not self.back:
                raise Stop("returns")
            self.pc = self.back.pop()

    cpu = Run.__new__(Run)
    cpu.__dict__.update(model.__dict__)
    cpu.sp_mask = M32
    seen, wrong, pcs, cutruns = {}, None, set(), 0
    for n in range(count):
        cpu.regs = [rng.choice(constants) if rng.random() < .5 else rng.getrandbits(32) for _ in range(16)]
        if rng.random() < .3:
            i, j = rng.randrange(10, 16), rng.randrange(10, 16)
            cpu.regs[i] = cpu.regs[j]
        cpu.flags = dict.fromkeys("zcos", False)
        cpu.sp, cpu.now, cpu.first, cpu.log, cpu.rets, cpu.ports, cpu.back, cpu.drawn = top, {}, {}, [], [], {}, [], []
        cpu.trace = {k: [] for k in ("pcs", "calls", "dmem", "io", "xfer")}
        start = list(cpu.regs)
        end = cpu.run(paths.start, 4000)
        pcs |= set(cpu.trace["pcs"])
        if end["reason"] not in ("returns", "stops"):
            if end["reason"] == "step budget":
                cutruns += 1
                continue
            return seen, (n, end["reason"]), pcs, cutruns

        def memory(a, w, epoch):
            for i in range(w // 8):
                if a + i & M32 not in cpu.first and a + i & M32 not in cpu.now:
                    cpu.draw(a + i & M32 & ~3)
            now = {}
            if epoch:                           # a stubbed call changes no memory: what is there is the first content and what the path wrote before
                for x in env["path"].every:
                    if x == epoch:
                        break
                    if isinstance(x, tuple):
                        at, v = value_of(x[1], env), value_of(x[2], env)
                        now.update({at + i & M32: v >> 8 * i & 0xff for i in range(x[0] // 8)})
            return int.from_bytes(bytes(now.get(a + i & M32, cpu.first.get(a + i & M32, 0)) for i in range(w // 8)), "little")
        env = {"seen": {}, "memory": memory, "in": lambda i: start[i], "a": lambda i: start[10 + i], "ret": lambda i: cpu.rets[i - 1],
               "io": lambda p, i: cpu.ports[p][i], "sp": lambda _i: top}
        hits = []
        for number, (s, how) in enumerate(paths.done):
            env["seen"], env["path"] = {}, s
            try:
                if how == end["reason"] and all(judge(k[0], k[1], value_of(k[2], env), value_of(k[3], env)) == truth for k, truth in s.conds.items()):
                    hits.append(number)
            except (KeyError, IndexError):      # it asks for something that this run never read: not its path
                pass
        meet = {}
        for x, y in paths.apart:
            env["seen"], env["path"] = {}, paths.done[hits[0]][0] if hits else paths.done[0][0]
            try:
                meet[x, y] = abs(signed(value_of(x, env) - value_of(y, env) & M32)) < 4
            except (KeyError, IndexError):
                pass
        if any(meet.values()) or not hits and paths.cut:
            cutruns += 1
            continue
        if not hits:
            return seen, (n, "no path fits"), pcs, cutruns
        if len(hits) > 1:
            return seen, (n, f"paths {hits} fit"), pcs, cutruns
        s, how = paths.done[hits[0]]
        env["seen"], env["path"] = {}, s
        try:
            for x in s.log:
                [value_of(v, env) for v in x[1:] if x[0] != "call"]
        except KeyError:                        # it writes something that a call left over
            cutruns += 1
            continue
        if any(x[0] == "write" and top - 0x10000 < value_of(x[2], env) < top + 0x1000 for x in s.log):
            cutruns += 1                        # a random pointer has met the stack
            continue
        log = [("write", x[1], value_of(x[2], env), value_of(x[3], env)) if x[0] == "write" else ("in", value_of(x[1], env)) if x[0] == "in" else
               ("out", value_of(x[1], env), value_of(x[2], env)) if x[0] == "out" else ("call", value_of(x[2], env), arguments(x[3], env)) for x in s.log]
        got = [("call", x[1], tuple(None if e is None else v for e, v in zip(y[2], x[2]))) if x[0] == y[0] == "call" else x for x, y in zip(cpu.log, log)] + cpu.log[len(log):]
        same = log == got and (how == "stops" or all(value_of(s.regs[i], env) == cpu.regs[i] for i in (*range(9), 10)))
        if not same:
            return seen, (n, f"path {hits[0]}: {log} is not {got}, result {cpu.regs[10]:#x}"), pcs, cutruns
        seen[hits[0]] = seen.get(hits[0], 0) + 1
    return seen, None, pcs, cutruns


def arguments(values, env):
    """The argument registers of a call; None where a call before it left something that nobody knows."""
    out = []
    for v in values:
        try:
            out.append(value_of(v, env))
        except KeyError:
            out.append(None)
    return tuple(out)


def _absolute(t, delta):
    """An instruction of the listing as the model reads it. Branch targets are payload addresses there; the model wants those of the code."""
    if (m := pm.JUMP.match(t)) and m[1] == "bra":
        return f"bra{m[2]}{pm.value(m[3]) - delta:#x}"
    if m := pm.SETHI.match(t):                  # the listing gives the whole word (0x20000); the model takes the upper half as it is encoded (0x2)
        return f"sethi {m[1]} {pm.value(m[2]) >> 16:#x}"
    if m := re.match(r"(mul[us]) (\$r\d+) (-?0x[0-9a-f]+)$", t):
        return f"{m[1]} {m[2]} {m[2]} {m[3]}"
    return t


# --- print --------------------------------------------------------------------------------------------------------------------------

def repeated(paths, names):
    """(definitions, names) of the longer expressions that come back three times or more: x1 = ..."""
    count = {}

    def visit(e):
        if isinstance(e, tuple) and e[0] not in ("in", "a", "ret", "sp", "lost"):
            count[e] = count.get(e, 0) + 1
            for x in (e[1][2:] if e[0] == "?" else e[1:]):
                visit(x)
    for s, _how in paths.done:
        for k in s.conds:
            visit(k[2]), visit(k[3])
        for x in s.log:
            for v in x[3] if x[0] == "call" else x[1:]:
                visit(v)
        visit(s.regs[10])
    names, out = dict(names or {}), []
    for e in sorted((e for e, n in count.items() if n >= 3), key=lambda e: len(text(e))):
        t = text(e, names)
        if len(t) > 14 and e not in names:
            names[e] = f"x{len(out) + 1}"
            out.append(f"{names[e]} = {t}")
    return out, names


def lines(paths, names=None, code=None):
    """The text of every path. `code` maps a callee's address to what to call it."""
    defs, names = repeated(paths, names)
    paths_text = []
    callee = lambda t: (code or {}).get(t, f"{t:#x}") if isinstance(t, int) else f"the function at {text(t, names)}"
    for n, (s, how) in enumerate(paths.done, 1):
        if how == "stops":
            paths_text.append(f"path {n}: does not return")
            continue
        when = "; ".join(condition(k if truth else (NOT[k[0]], *k[1:]), names) for k, truth in s.conds.items()) or "always"
        paths_text.append(f"path {n}: when {when}")
        for x in s.log:
            if x[0] == "write":
                paths_text.append(f"    b{x[1]}[{text(x[2], names)}] = {text(x[3], names)}")
            elif x[0] == "out":
                paths_text.append(f"    io[{text(x[1], names)}] = {text(x[2], names)}")
            elif x[0] == "in":
                paths_text.append(f"    reads io[{text(x[1], names)}]")
            else:
                need = needs(paths.image, x[2]) if isinstance(x[2], int) else {n for n in range(6) if x[3][n][0] != "lost"} if all(isinstance(v, tuple) for v in x[3]) else set(range(6))
                args = [f"{'' if set(range(n)) <= need else f'a{n}='}{text(a, names)}" for n, a in enumerate(x[3]) if n in need]
                paths_text.append(f"    ret{x[1]} = {callee(x[2])}({', '.join(args)})")
        r10 = s.regs[10]
        byte = not isinstance(r10, int) and (isinstance(low(r10, 8), int) or r10[0] == "|" and isinstance(r10[1], tuple) and r10[1][-1] == 0xffffff00)
        paths_text.append("    " + (how if how != "returns" else f"returns {text(low(r10, 8), names)} (one byte; the bits above it are left over)" if byte else f"returns {text(r10, names)}"))
    used = []
    for d in reversed(defs):                       # only the names that the text needs
        if any(re.search(rf"\b{d.split(' ')[0]}\b", x) for x in paths_text + used):
            used.append(d)
    return used[::-1] + paths_text


def needs(image, pc, depth=0):
    """The argument registers (0..5) that a function reads before it sets them, also through its callees."""
    known = image.__dict__.setdefault("needs", {})
    f = image.functions.get(pc)
    if pc in known or f is None or depth > 8:
        return known.get(pc, set(range(6)))
    known[pc] = set()
    index = {p: i for i, p in enumerate(f.pcs)}
    out, seen, work = set(), set(), [(0, frozenset(range(6)))]
    while work:
        i, open_ = work.pop()
        while i < len(f.tokens) and (i, open_) not in seen:
            seen.add((i, open_))
            t = f.tokens[i]
            names = [int(x) - 10 for x in re.findall(r"\$r(1[0-5])", t)]
            if t.startswith(("call", "jump")):
                out |= set(names) & open_
                if t.startswith("call") or f.refs[i] not in index:
                    out |= (needs(image, f.refs[i], depth + 1) if i in f.refs else set(range(6))) & open_
                    if t.startswith("call"):
                        open_ = frozenset()
                else:
                    work.append((index[f.refs[i]], open_))
                if t == "jump @":
                    break
            elif pm.ENDS.match(t):
                break
            else:
                sets = names[:1] if names and not t.startswith(("st", "iowr", "cmp", "push", "xd")) and re.match(r"\S+(?: b\d+)? \$r1[0-5]\b", t) else []
                whole = sets and (len(names) > 1 or re.match(r"(mov|ld|clear|xbit|iord|pop)", t)) and not re.match(r"(and|or|xor|add|sub|shl|shr|sar|mulu|muls)(?: b\d+)? \$r\d+ \S+$", t)
                reads = names[1:] if whole else names
                if whole and re.match(r"clear b(8|16)|mov b(8|16) ", t):
                    whole = True                # the rest of the register is left over, not an argument
                out |= set(reads) & open_
                if whole:
                    open_ = open_ - set(sets)
            i += 1
    known[pc] = out
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["facts"])
    ap.add_argument("item")
    ap.add_argument("--open", default="")
    ap.add_argument("--rounds", type=int, default=3)
    ns = ap.parse_args(argv)
    image, _, at = ns.item.rpartition(":")
    p = Paths(pm.load([image])[image], int(at, 16), [int(x, 16) for x in ns.open.split(",") if x], ns.rounds)
    p.run()
    seen, wrong, _pcs, left = runs(p)
    print("\n".join(lines(p)))
    print(f"{len(p.done)} paths, {'whole' if p.whole else f'{p.cut} cut at a loop'}; runs: {sum(seen.values())} agree on {len(seen)} paths, {left} not compared; "
          f"{'no difference' if wrong is None else 'DIFFERENT in run ' + str(wrong[0])}; followed callees: {[hex(a) for a in sorted(p.followed)]}; "
          f"apart: {[(text(a), text(b)) for a, b in p.apart][:6]}")
    return 0 if wrong is None else 1


if __name__ == "__main__":
    sys.exit(main())
