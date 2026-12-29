#!/usr/bin/env python3
"""nvx_pmumerge.py: one class for each distinct function of stock's readable PMU images.

    python3 nvx_pmumerge.py build [OUT]     compare all functions of the census and write the classes (default: the model's folder)
    python3 nvx_pmumerge.py diff IMAGE:0xADDR IMAGE:0xADDR      two functions side by side, with what each reference points to

Two functions are the same when their instructions are the same after each reference is replaced by what it points to:
  - a jump inside the function: the number of the target instruction; a call or jump out of it: the class of the function it reaches
    (and the instruction in it), so the classes are refined until nothing changes;
  - a data address: a data object that two images share. Inside one image two addresses are never the same object. Across images a pair of
    addresses is accepted only with a proof (`why` below), one to one over the whole image;
  - every other constant stays as it is. `call`/`lcall`, `bra`/`lbra` and a split `mov` + `sethi` are one instruction each: which form the
    compiler takes depends on the address only.
Which constant is an address: it reaches the base of a D[] access, or an argument that the callee uses as such a base (followed through
calls). Which is code: it reaches an indirect call. The number of an I/O port is a number. Any other constant of unknown use stays a number, unless the images differ in it and the numbers
are a proven pair of data addresses, or are the first instructions of functions of one class.

Proofs of a pair of data addresses:
  unique    a function of 12 or more instructions that exists once in each of the two images, the same but for numbers, has them in one place
  known     functions with the same code, told apart by an address that is proven already
  caller    the callee of the same call in two functions that match by `unique` or `known`
  between   the same place of two like functions, and the same distance to a proven pair below and to one above, which are at most 0x400 apart
A pair that two proofs contradict is dropped unless the votes are 4 to 1 or better (logged).

Not merged, but linked: "constants" = same instructions, callees and data but for some numbers; "data" = the same but for data addresses
whose pairing is not proven; "content" = the same but the constant data behind an address differ.
"""
import bisect
import collections
import gzip
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nvx_fwcensus as fw                      # noqa: E402

LONG = 12
NUM = r"-?0x[0-9a-f]+"
JUMP = re.compile(rf"(l?call|l?bra|jmp)\b(.*?)\b({NUM})$")
MOV = re.compile(rf"mov(?: b32)? (\$r\d+) ({NUM})$")
SETHI = re.compile(rf"sethi (\$r\d+) ({NUM})$")
COPY = re.compile(r"mov(?: b32)? (\$r\d+) (\$r\d+)$")
ADDI = re.compile(rf"(add|sub) b32 (\$r\d+) (?:(\$r\d+) )?({NUM})$")
ADDR = re.compile(r"(add|sub) b32 (\$r\d+) (?:(\$r\d+) )?(\$r\d+)$")
MEM = re.compile(r"(ld|st) (b8|b16|b32) (?:(\$r\d+) )?D\[([^]]+)\](?: (\$r\d+))?$")
PORT = re.compile(r"I\[([^]]+)\]")
ENDS = re.compile(r"(ret|iret|exit|mpopret|mpopaddret)\b")
DEST = fw.WRITES
ARGS = [f"$r{n}" for n in range(10, 16)]


def value(text):
    return int(text, 16) & 0xffffffff


class Function:
    __slots__ = ("image", "at", "pcs", "tokens", "k", "refs", "facts", "roles", "padding", "raw", "n")


class Image:
    def __init__(self, row, code, dmem):
        self.id, self.dmem = row["id"], dmem
        self.delta = delta = row["layout"]["delta"]
        rows = [(pc - delta, size, text) for a, b in row["layout"]["code"] for pc, size, text in fw.envydis(code[a:min(b, len(code))], "fuc6", a)]
        self.heads = sorted(int(a, 16) for a in row["census"]["functions"])
        self.why = {int(a, 16): x["why"] for a, x in row["census"]["functions"].items()}
        self.written = {(o if b == "g" else int(b[3:], 16) + o) for _f, b, o, rw, _pc in row["census"]["dmem"] if rw == "W" and b.startswith("g")
                        and ">" not in b and "+" not in b}
        self.written |= {a for _f, a, rw, _pc in row["census"]["tables"] if rw == "W"}
        self.fragments = self.fold(rows)
        bodies = collections.defaultdict(list)
        for r in rows:
            i = bisect.bisect_right(self.heads, r[0]) - 1
            if i >= 0:
                bodies[self.heads[i]].append(r)
        self.where = {}
        self.functions = {h: self.function(h, b) for h, b in bodies.items()}
        self.type_arguments()

    def fold(self, rows):
        """{first address: the function it is in} of the census's functions that are only a part of one. The census also starts a function where
        a constant happens to be the address of an instruction after a jump, and where no earlier branch goes past. If nobody calls it and a
        jump crosses its start, to or from the function before it, it belongs to that function. self.heads keeps the real ones."""
        jumps = []
        for pc, _size, text in rows:
            if (m := JUMP.match(text)) and "call" not in m[1]:
                jumps.append((pc, value(m[3]) if m[1] == "lbra" else value(m[3]) - self.delta))
        called = {h for h in self.heads if self.why[h] == "called"}
        fixed = sorted(called | {self.heads[0]})
        cross = collections.defaultdict(list)          # stretch between two called functions -> jumps inside it that reach no called start
        for pc, t in jumps:
            i = bisect.bisect_right(fixed, pc) - 1
            if i >= 0 and t not in called and bisect.bisect_right(fixed, t) - 1 == i:
                cross[fixed[i]].append((min(pc, t), max(pc, t)))
        part, owner = {}, None
        for h in self.heads:
            if h in called or owner is None:
                owner = h
                continue
            base = fixed[bisect.bisect_right(fixed, h) - 1]
            if any(lo < h <= hi and lo >= owner for lo, hi in cross[base]):
                part[h] = owner
            else:
                owner = h
        self.heads = [h for h in self.heads if h not in part]
        return part

    def function(self, head, body):
        f = Function()
        f.image, f.at = self.id, head
        last = max((i for i, r in enumerate(body) if fw.TERMINAL.match(r[2])), default=-1)
        tail = body[last + 1:]
        if tail and all(r[2].startswith("mov $r0 0x0") or "[incomplete]" in r[2] for r in tail):      # zero bytes up to the end of a page
            body = body[:last + 1]
        f.padding = not body
        f.raw = body
        f.n = len(body)
        # mov + sethi of one register in one block: one constant
        targets = set()
        for pc, size, text in body:
            if m := JUMP.match(text):
                targets.add(value(m[3]) if m[1] in ("call", "lcall", "lbra") else value(m[3]) - self.delta)
        items, pending = [], {}
        for pc, size, text in body:
            if pc in targets:
                pending = {}
            if m := SETHI.match(text):
                if m[1] in pending:
                    items[pending[m[1]]][3] = items[pending[m[1]]][3] & 0xffff | value(m[2])
                    items[pending[m[1]]][4] = True
                    self.where[pc] = head, pending.pop(m[1])
                    continue
            for reg in re.findall(r"\$r\d+", text):
                pending.pop(reg, None)
            self.where[pc] = head, len(items)
            if m := MOV.match(text):
                pending[m[1]] = len(items)
                items.append([pc, size, text, value(m[2]), False])
            else:
                if JUMP.match(text) or ENDS.match(text) or text.startswith(("call", "lcall")):
                    pending = {}
                items.append([pc, size, text, None, False])
        f.pcs = [i[0] for i in items]
        f.tokens, f.k, f.refs = [], {}, {}
        for n, (pc, size, text, v, _s) in enumerate(items):
            if v is not None:
                f.k[n] = v
                text = f"mov {MOV.match(text)[1]} #"
            elif m := JUMP.match(text):
                kind = m[1]
                t = value(m[3]) if kind in ("call", "lcall", "lbra") else value(m[3]) - self.delta
                f.refs[n] = t
                text = ("call" if "call" in kind else "jump") + m[2].rstrip() + " @"
            f.tokens.append(text)
        self.flow(f)
        return f

    def flow(self, f):
        """What each constant and argument is used for: facts (origin, use). Origins: ("k", instruction), ("p", n), ("m",) a loaded word, ("r",)."""
        n = len(f.tokens)
        index = {pc: i for i, pc in enumerate(f.pcs)}
        lead = {0} | {index[t] for t in f.refs.values() if t in index}
        for i, t in enumerate(f.tokens):
            if (t.startswith("jump") or ENDS.match(t)) and i + 1 < n:
                lead.add(i + 1)
        starts = sorted(lead)
        entry = {0: {r: frozenset({("p", i)}) for i, r in enumerate(ARGS)}} if n else {}
        work, facts, addk = [0] if n else [], set(), {}
        none = frozenset()

        def use(reg, what, state):
            for o in state.get(reg, none):
                facts.add((o, what))

        while work:
            b = work.pop()
            state = dict(entry[b])
            j = bisect.bisect_right(starts, b)
            end = starts[j] if j < len(starts) else n
            onward = []
            for i in range(b, end):
                t = f.tokens[i]
                if i in f.k:
                    if i in addk:
                        pass
                    else:
                        state[t.split()[1]] = frozenset({("k", i)})
                        continue
                if t.startswith(("call", "jump")) and i in f.refs:
                    target = f.refs[i]
                    out = target not in index
                    if t.startswith("call") or out:
                        for a, r in enumerate(ARGS):
                            use(r, ("arg", i, a), state)
                    if t.startswith("call"):
                        for r in range(9, 16):
                            state.pop(f"$r{r}", None)
                        state["$r10"] = frozenset({("r", i)})
                        continue
                    if not out:
                        onward.append(index[target])
                    if t != "jump @":
                        if i + 1 < n:
                            onward.append(i + 1)
                    break
                if t.startswith("call"):
                    use(t.split()[-1], ("code",), state)
                    for r in range(9, 16):
                        state.pop(f"$r{r}", None)
                    state["$r10"] = frozenset({("r", i)})
                    continue
                if ENDS.match(t):
                    use("$r10", ("returned",), state)
                    break
                if m := MEM.match(t):
                    op, width, dst, inside, src = m.groups()
                    reg, off, idx = fw.operand(inside)
                    regs = [r for r in (reg, idx) if r and r.startswith("$r")]
                    if len(regs) == 2 and "*" not in inside:
                        a, b2 = (state.get(r, none) for r in regs)
                        sure = [r for r in regs if any(o[0] == "k" for o in state.get(r, none))]
                        for r in regs:
                            use(r, ("base",) if len(sure) < 2 and (r in sure or not sure) else ("maybe",), state)
                    elif reg:
                        use(reg, ("base",), state)
                    if op == "st" and src:
                        use(src, ("stored",), state)
                    if op == "ld" and dst:
                        state[dst] = frozenset({("m",)}) if width == "b32" else none
                    continue
                if m := COPY.match(t):
                    state[m[1]] = state.get(m[2], none)
                    continue
                if m := ADDI.match(t):
                    op, dst, src, imm = m.groups()
                    old = state.get(src or dst, none)
                    if op == "add" and not old and 0x100 <= value(imm) < 0x10000000:
                        addk[i] = value(imm)           # an index and a constant: the constant may be the table's address
                        state[dst] = frozenset({("k", i)})
                    else:
                        state[dst] = old
                    continue
                if m := ADDR.match(t):
                    op, dst, a, b2 = m.groups()
                    x, y = state.get(a or dst, none), state.get(b2, none)
                    if op == "sub":
                        state[dst] = x
                    else:
                        if x and y:                    # a pointer and a constant, or two of a kind: which is the base is open
                            facts.update((o, ("maybe",)) for o in x | y if o[0] == "k")
                            keep = frozenset(o for o in x | y if o[0] != "k") or x | y
                            state[dst] = keep
                        else:
                            state[dst] = x | y
                    continue
                if m := PORT.search(t):
                    for reg in re.findall(r"\$r\d+", m[1]):
                        use(reg, ("port",), state)
                    if t.startswith("iord"):
                        state.pop(t.split()[1], None)
                    continue
                if t.startswith(("cmp", "bra", "push", "mpush", "xd", "st")):
                    continue
                if m := re.match(r"mpopret|mpop|pop (\$r\d+)", t):
                    for r in range(0, 16):
                        if not (m[1] and m[1] != f"$r{r}"):
                            state.pop(f"$r{r}", None)
                    continue
                if m := DEST.match(t):
                    state.pop(m[1], None)
            else:
                if end < n:
                    onward.append(end)
            for s in onward:
                have = entry.get(s)
                if have is None:
                    entry[s] = dict(state)
                    work.append(s)
                else:
                    changed = False
                    for r, o in state.items():
                        if not o <= have.get(r, none):
                            have[r] = have.get(r, none) | o
                            changed = True
                    if changed:
                        work.append(s)
        for i, v in addk.items():
            f.k[i] = v
            f.tokens[i] = re.sub(rf" {NUM}$", " #", f.tokens[i])
        f.facts = facts

    def type_arguments(self):
        """The arguments that a function uses as a base or as code, also through the functions that it calls. Then the role of each constant."""
        self.pointer, passes = {}, collections.defaultdict(set)
        for f in self.functions.values():
            for origin, what in f.facts:
                if origin[0] != "p":
                    continue
                if what[0] in ("base", "code"):
                    self.pointer.setdefault((f.at, origin[1]), what[0])
                elif what[0] == "arg":
                    passes[f.refs[what[1]], what[2]].add((f.at, origin[1]))
        work = list(self.pointer)
        while work:
            key = work.pop()
            for user in passes.get(key, ()):
                if user not in self.pointer:
                    self.pointer[user] = self.pointer[key]
                    work.append(user)
        for f in self.functions.values():
            roles = collections.defaultdict(set)
            for origin, what in f.facts:
                if origin[0] == "k":
                    kind = self.pointer.get((f.refs[what[1]], what[2])) if what[0] == "arg" else what[0] if what[0] in ("base", "code") else None
                    if kind or what[0] == "port":
                        roles[origin[1]].add(kind or "port")
            f.roles = {i: "N" if "port" in roles[i] else "C" if "code" in roles[i] else "A" if "base" in roles[i] and 0x20 < f.k[i] < 0x10000000 else "U" for i in f.k}


def load(which=None):
    census = {i["sha256"]: i for i in fw.read(fw.CACHE / "fw-census.json.gz")["images"] if i["unit"] == "pmu" and "census" in i}
    stock, _ = fw.stock_images()
    return {i["id"]: Image(census[i["sha256"]], i["_code"], i["_dmem"]) for i in stock if i["sha256"] in census and (not which or i["id"] in which)}


class Pairs:
    """The data objects: a union of (image, address), at most one address of each image in one object."""
    def __init__(self):
        self.up, self.members, self.why, self.dropped = {}, {}, {}, []

    def find(self, x):
        while self.up.get(x, x) != x:
            x = self.up[x]
        return x

    def proven(self, x):
        return x in self.up

    def join(self, a, b, why):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        ma, mb = self.members.get(ra, {ra[0]: ra[1]}), self.members.get(rb, {rb[0]: rb[1]})
        if any(ma[i] != mb[i] for i in ma.keys() & mb.keys()):
            self.dropped.append((a, b, why, "the object has another address in one of the images"))
            return False
        for x in (a, b):
            self.up.setdefault(x, x)
            self.why.setdefault(x, why)
        self.up[rb] = ra
        self.up.setdefault(ra, ra)
        self.members[ra] = {**ma, **mb}
        self.members.pop(rb, None)
        return True


class Compare:
    def __init__(self, images):
        self.images = images
        self.f = {(i, a): f for i, im in images.items() for a, f in im.functions.items() if not f.padding}
        self.pairs = Pairs()
        self._differs, self.contradicted, self.outvoted, self.content, self.tables = {}, set(), set(), {}, []
        shape = collections.defaultdict(list)
        for key, f in self.f.items():
            im = images[f.image]
            index = {pc: n for n, pc in enumerate(f.pcs)}
            body = []
            for n, t in enumerate(f.tokens):
                if n in f.refs:
                    t += f" {index[f.refs[n]]}" if f.refs[n] in index else " out"
                elif n in f.k:
                    t += " " + f.roles[n]
                body.append(t)
            shape[tuple(body)].append(key)
        self.shape = {}
        self.outs = {}
        for n, (body, keys) in enumerate(shape.items()):
            for key in keys:
                self.shape[key] = n
                f, im = self.f[key], images[key[0]]
                index = set(f.pcs)
                self.outs[key] = [(i, t, *((key[0], im.where[t][0]), im.where[t][1])) if t in im.where else (i, t, None, None)
                                  for i, t in sorted(f.refs.items()) if t not in index]
        self.groups = [keys for keys in shape.values()]
        self.used = collections.defaultdict(set)
        for key, f in self.f.items():
            self.used[key[0]] |= {f.k[i] for i in f.k if f.roles[i] == "A"}
        self.codelike = set()                    # (shape, instruction): the images differ in the number and all of them are first instructions
        for n, keys in enumerate(self.groups):
            for i, role in self.f[keys[0]].roles.items():
                if role == "U" and len(keys) > 1:
                    vs = {(k[0], self.f[k].k[i]) for k in keys}
                    if len({v for _, v in vs}) > 1 and all(v > 0x20 and v in images[im].functions for im, v in vs):
                        self.codelike.add((n, i))

    def token(self, key, i, cls, data=True, numbers=True):
        f = self.f[key]
        v, role = f.k[i], f.roles[i]
        if role == "N":
            return ("n", v) if numbers else "n"
        if not numbers and role != "C":
            return "a" if role == "A" else "n"
        if role == "C" or (self.shape[key], i) in self.codelike:
            t = (key[0], v)
            return ("code", cls.get(t, t)) if t in self.f else ("n", v)
        if role == "A":
            if not data:
                return "a"
            root = self.pairs.find((key[0], v))
            return ("data", root, self.content.get((root, key[0])))
        x = (key[0], v)
        if data and self.pairs.proven(x) and (len(self.pairs.members[self.pairs.find(x)]) > 1) and self.differs(key, i):
            return ("data", self.pairs.find(x))
        return ("n", v)

    def differs(self, key, i):
        n = self.shape[key]
        got = self._differs.get((n, i))
        if got is None:
            got = self._differs[n, i] = len({self.f[k].k[i] for k in self.groups[n]}) > 1
        return got

    def classes(self, data=True, numbers=True):
        """Refine until stable: the key of a function = its shape, its constants, its data objects and the classes of what it reaches."""
        cls = dict(self.shape)
        count = len(set(cls.values()))
        rounds = 0
        while True:
            rounds += 1
            ids, new = {}, {}
            for key, f in self.f.items():
                sig = (self.shape[key], tuple(self.token(key, i, cls, data, numbers) for i in sorted(f.k)),
                       tuple((cls.get(t, t), at) if t else ("no code", a) for _i, a, t, at in self.outs[key]))
                new[key] = ids.setdefault(sig, len(ids))
            cls = new
            if len(ids) == count:
                self.rounds = rounds
                return cls
            count = len(ids)

    def vector(self, key):
        f = self.f[key]
        return tuple(f.k[i] for i in sorted(f.k) if f.roles[i] == "A")

    def pair_up(self):
        """One round of proofs. True when it found a new pair."""
        coarse = self.classes(data=False, numbers=False)
        fine = self.classes()
        groups = collections.defaultdict(lambda: collections.defaultdict(dict))
        for key in self.f:
            groups[coarse[key]][key[0]].setdefault(self.vector(key), key)
        votes = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.Counter()))
        why = {}

        def propose(a, b, how):
            fa, fb = self.f[a], self.f[b]
            for i in sorted(fa.k):
                x, y = (a[0], fa.k[i]), (b[0], fb.k[i])
                if fa.roles[i] == "U" and x[1] != y[1] and x[1] in self.used[a[0]] and y[1] in self.used[b[0]] or fa.roles[i] == "A":
                    votes[a[0], b[0]][x][y] += 1
                    votes[b[0], a[0]][y][x] += 1
                    why.setdefault((x, y), how)

        matched = []
        for g, by_image in groups.items():
            names = sorted(by_image)
            for p, a in enumerate(names):
                for b in names[p + 1:]:
                    va, vb = by_image[a], by_image[b]
                    if len(va) == 1 and len(vb) == 1:
                        ka, kb = next(iter(va.values())), next(iter(vb.values()))
                        if self.f[ka].n >= LONG:
                            propose(ka, kb, f"unique: {ka[0]}:{ka[1]:#x} = {kb[0]}:{kb[1]:#x}")
                            matched.append((ka, kb))
                        continue
                    if len(va) * len(vb) > 40000:
                        continue
                    fits, back = collections.defaultdict(list), collections.defaultdict(list)
                    for x in va:
                        for y in vb:
                            same = 0
                            for s, t in zip(x, y):
                                s, t = (a, s), (b, t)
                                if self.pairs.find(s) == self.pairs.find(t):
                                    same += 1
                                elif self.partner(s, b) is not None or self.partner(t, a) is not None:
                                    break
                            else:
                                if same:
                                    fits[x].append(y), back[y].append(x)
                    for x, ys in fits.items():
                        if len(ys) == 1 and len(back[ys[0]]) == 1:
                            ka, kb = va[x], vb[ys[0]]
                            propose(ka, kb, f"known: {ka[0]}:{ka[1]:#x} = {kb[0]}:{kb[1]:#x}")
                            if self.f[ka].n >= LONG:
                                matched.append((ka, kb))
        for a, b in matched:
            for (i, _t, ta, na), (_i, _u, tb, nb) in zip(self.outs[a], self.outs[b]):
                if ta and tb and na == nb == 0 and fine[ta] != fine[tb] and coarse[ta] == coarse[tb]:
                    propose(ta, tb, f"caller: call {i} of {a[0]}:{a[1]:#x} = {b[0]}:{b[1]:#x}")
        found = 0
        for (ia, ib), rows in sorted(votes.items()):
            if ia > ib:
                continue
            for x, ys in sorted(rows.items()):
                (y, top), *rest = ys.most_common()
                other = votes[ib, ia][y].most_common()
                against = max([n for _, n in rest] + [n for z, n in other if z != x], default=0)
                if against and (top < 4 * against or other[0][0] != x):
                    self.contradicted.add((x, y))
                    continue
                if against:
                    self.outvoted.add((x, y, top, against))
                found += self.pairs.join(x, y, why[x, y])
        return found

    def partner(self, x, image):
        return self.pairs.members.get(self.pairs.find(x), {}).get(image) if self.pairs.proven(x) else None

    def between(self):
        """Addresses that are still open: the same distance to a proven pair on both sides, and used at the same place of two like functions."""
        found, names, likely = 0, sorted(self.images), collections.defaultdict(set)
        for keys in self.groups:
            first = {}
            for key in keys:
                first.setdefault(key[0], []).append(key)
            single = [v[0] for v in first.values() if len(v) == 1]
            for n, a in enumerate(single):
                for b in single[n + 1:]:
                    a1, b1 = sorted((a, b))
                    for i in self.f[a1].k:
                        if self.f[a1].roles[i] in "AU" and self.f[a1].k[i] != self.f[b1].k[i]:
                            likely[a1[0], b1[0]].add((self.f[a1].k[i], self.f[b1].k[i]))
        for p, a in enumerate(names):
            for b in names[p + 1:]:
                both = sorted((m[a], m[b]) for m in self.pairs.members.values() if a in m and b in m)
                lows = [x for x, _ in both]
                for v, w in sorted(likely[a, b]):
                    if self.partner((a, v), b) is not None or self.partner((b, w), a) is not None:
                        continue
                    i = bisect.bisect_left(lows, v)
                    if 0 < i < len(both):
                        (a0, b0), (a1, b1) = both[i - 1], both[i]
                        if a1 - a0 == b1 - b0 and a1 - a0 <= 0x400 and w == v - a0 + b0:
                            found += self.pairs.join((a, v), (b, w), f"between: {a0:#x}..{a1:#x} = {b0:#x}..{b1:#x}")
        return found

    def contents(self):
        """{(object, image): number of its content} of the pairs whose initial bytes differ and that no function is seen to write. How far an
        object goes is not known: up to the next address that the image's code uses, at most 0x80 bytes, the shortest of the images."""
        out, self.tables = {}, []
        for root, m in self.pairs.members.items():
            n = min(min([x - a for x in self.used[i] if x > a], default=0x80) for i, a in m.items())
            n = min(n, 0x80)
            data = {i: self.images[i].dmem[a:a + n] for i, a in m.items()}
            if len(m) < 2 or len(set(data.values())) == 1 or any(len(d) < n for d in data.values()):
                continue
            if any(a <= w < a + n for i, a in m.items() for w in self.images[i].written):
                continue
            words, same = collections.defaultdict(list), n >= 4
            for i, a in sorted(m.items()):
                step = 4 - a % 4 if a % 4 else 0
                words[i].append(data[i][:step])
                for o in range(step, n, 4):
                    v = int.from_bytes(data[i][o:o + 4], "little")
                    x = (i, v)
                    words[i].append(("code", self.cls[x]) if v > 0x20 and x in self.cls else ("data", self.pairs.find(x)) if v > 0x20 and self.pairs.proven(x) else data[i][o:o + 4])
            ids = {}
            for i in sorted(words):
                out[root, i] = ids.setdefault(tuple(words[i]), len(ids))
            if len(ids) > 1:
                self.tables.append((dict(m), n, {i: out[root, i] for i in m}))
            else:
                for i in words:
                    del out[root, i]
        return out

    def differences(self, a, b):
        """What tells two functions of one shape apart: [(instruction, kind, value in a, value in b)]."""
        fa, fb, out = self.f[a], self.f[b], []
        for i in sorted(fa.k):
            x, y = self.token(a, i, self.cls), self.token(b, i, self.cls)
            if x != y:
                kind = "constant" if x[0] == y[0] == "n" else "code" if "code" in (x[0], y[0]) else "data"
                if kind == "data" and x[0] == y[0] == "data":
                    kind = "content" if x[1] == y[1] else "data not proven" if not (self.pairs.proven(x[1]) and self.pairs.proven(y[1])) else "data"
                out.append((i, kind, fa.k[i], fb.k[i]))
        for (i, t, ka, na), (_i, u, kb, nb) in zip(self.outs[a], self.outs[b]):
            if (self.cls.get(ka), na) != (self.cls.get(kb), nb):
                out.append((i, "callee", t, u))
        return out

    def verify(self):
        """The merge checked again from the raw listing: for two members of a class, each instruction text must be equal, or differ in numbers
        that are a jump inside the function, a function of one class, or a proven pair of data. [(a, b, pc, text, text)] of what is left."""
        by = collections.defaultdict(list)
        for key, c in self.cls.items():
            by[c].append(key)
        wrong, checked = [], 0
        loose = lambda t: re.sub(r"^l(call|bra)", r"\1", t)
        for keys in by.values():
            a = keys[0]
            for b in keys[1:]:
                checked += 1
                fa, fb = self.f[a], self.f[b]
                da, db = self.images[a[0]].delta, self.images[b[0]].delta
                ra = [r for r in fa.raw if not SETHI.match(r[2]) or r[0] in fa.pcs]
                rb = [r for r in fb.raw if not SETHI.match(r[2]) or r[0] in fb.pcs]
                if len(ra) != len(rb):
                    wrong.append((a, b, 0, len(ra), len(rb)))
                    continue
                for i, (x, y) in enumerate(zip(ra, rb)):
                    s, t = loose(x[2]), loose(y[2])
                    if s == t and not JUMP.match(x[2]) and i not in fa.k:
                        continue
                    if re.sub(NUM, "#", s) != re.sub(NUM, "#", t):
                        wrong.append((a, b, x[0], x[2], y[2]))
                        continue
                    if JUMP.match(x[2]):
                        p, q = (value(re.findall(NUM, r[2])[-1]) - (0 if r[2].startswith(("call", "lcall", "lbra")) else d) for r, d in ((x, da), (y, db)))
                        inside = p in fa.pcs and q in fb.pcs and fa.pcs.index(p) == fb.pcs.index(q)
                        wa, wb = self.images[a[0]].where.get(p), self.images[b[0]].where.get(q)
                        if inside or wa and wb and wa[1] == wb[1] and self.cls.get((a[0], wa[0])) == self.cls.get((b[0], wb[0])) is not None or p == q and not (wa or wb):
                            continue
                        wrong.append((a, b, x[0], x[2], y[2]))
                        continue
                    p, q = fa.k.get(i), fb.k.get(i)
                    if p is not None and fa.pcs[i] == x[0] and fb.pcs[i] == y[0] and (p == q and fa.roles[i] != "A" or self.pairs.find((a[0], p)) == self.pairs.find((b[0], q))
                                                      or (a[0], p) in self.cls and self.cls[a[0], p] == self.cls.get((b[0], q))
                                                      or a[0] == b[0] and p == q):
                        continue
                    wrong.append((a, b, x[0], x[2], y[2]))
        return checked, wrong

    def run(self):
        self.log = []
        for turn in range(40):
            n = self.pair_up()
            m = 0 if n else self.between()
            self.log.append((turn + 1, n, m, len(self.pairs.members)))
            if not n and not m:
                break
        self.cls = self.classes()
        for _ in range(5):                         # the constant data behind a pair can hold code addresses, so it depends on the classes
            before, self.content = self.content, self.contents()
            if before == self.content:
                break
            self.cls = self.classes()
        self.family = self.classes(data=False, numbers=False)
        ids = {}                                   # the function's own code is the same; what it calls is the same but for numbers or data
        self.own = {key: ids.setdefault((self.family[key], tuple(self.token(key, i, self.family) for i in sorted(f.k))), len(ids)) for key, f in self.f.items()}
        return self.cls


# Which member stands for its class: a chip that we know and that has public inputs first, the V100's image last.
ORDER = ("pmu.gp102.", "pmu.gp100.", "pmu.gm200.", "pmu.gm107.", "pmu.x.0x114f728", "pmu.x.0x114f848", "pmu.gv100.")


def rank(key):
    return next(n for n, p in enumerate(ORDER) if key[0].startswith(p)), key


def result(c):
    """What the model keeps: classes, the likes of each class, parts of functions, data objects."""
    label = lambda key: f"{key[0]}:0x{key[1]:x}"
    by, own, family = collections.defaultdict(list), collections.defaultdict(set), collections.defaultdict(set)
    for key, n in c.cls.items():
        by[n].append(key)
    lead = {n: min(keys, key=rank) for n, keys in by.items()}
    for n, key in lead.items():
        own[c.own[key]].add(n)
        family[c.family[key]].add(n)
    likes = {}
    for ns in family.values():
        done = []
        for n in sorted(ns, key=lambda n: rank(lead[n])):
            if done and c.f[lead[n]].n >= 4:
                best = min((c.differences(d, lead[n]) for d in done[:40]), key=len)
                other = next(d for d in done if c.differences(d, lead[n]) == best)
                likes[label(lead[n])] = {"like": label(other), "but": best}
            done.append(lead[n])
    return {
        "made": "python3 nvx_pmumerge.py build",
        "classes": {label(lead[n]): {"members": [label(k) for k in sorted(keys, key=rank)], "instructions": c.f[lead[n]].n} for n, keys in by.items()},
        "own": [sorted(label(lead[n]) for n in ns) for ns in own.values() if len(ns) > 1],
        "families": len(family), "own_count": len(own), "likes": likes,
        "parts": {label((i, a)): label((i, o)) for i, im in c.images.items() for a, o in im.fragments.items()},
        "fill": [label((i, a)) for i, im in c.images.items() for a, f in im.functions.items() if f.padding],
        "data": [{"at": m, "why": {i: c.pairs.why[i, a] for i, a in m.items()}} for m in c.pairs.members.values()],
        "content": [{"at": m, "bytes": n, "content": ids} for m, n, ids in c.tables],
        "outvoted": [[*x, *y, a, b] for x, y, a, b in sorted(c.outvoted)], "contradicted": sorted([*x, *y] for x, y in c.contradicted), "dropped": [str(x) for x in c.pairs.dropped],
    }


def show(c, a, b):
    import difflib
    fa, fb = c.f[a], c.f[b]
    print(a, b, "one class" if c.cls[a] == c.cls[b] else "same but for " + str([(i, k, hex(x), hex(y)) for i, k, x, y in c.differences(a, b)]) if c.shape[a] == c.shape[b] else "different code")

    def line(key, i):
        f = c.f[key]
        extra = f"  {f.k[i]:#x} {c.token(key, i, c.cls)}" if i in f.k else f"  {f.refs[i]:#x}" if i in f.refs else ""
        return f"{f.pcs[i]:x} {f.tokens[i]}{extra}"
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, fa.tokens, fb.tokens, autojunk=False).get_opcodes():
        for n in range(max(i2 - i1, j2 - j1)):
            print(" " if op == "equal" else "*", (line(a, i1 + n) if i1 + n < i2 else "").ljust(70), line(b, j1 + n) if j1 + n < j2 else "")


def main(argv):
    if not argv or argv[0] not in ("build", "diff"):
        sys.exit(__doc__)
    c = Compare(load())
    c.run()
    if argv[0] == "diff":
        return show(c, *[(i, int(a, 16)) for i, a in (x.rsplit(":", 1) for x in argv[1:3])])
    checked, wrong = c.verify()
    if wrong:
        sys.exit(f"the merge is wrong for {len(wrong)} instructions, nothing written: {wrong[:5]}")
    out = Path(argv[1]) if len(argv) > 1 else fw.CACHE
    r = result(c)
    fw.write(out / "pmu-classes.json.gz", r)
    print(f"{len(c.f):,} functions, {len(r['classes']):,} distinct; {len(r['parts'])} parts of functions, {len(r['fill'])} stretches of zero bytes; "
          f"{checked:,} members checked again against their class; {len(r['data'])} data objects")


if __name__ == "__main__":
    main(sys.argv[1:])
