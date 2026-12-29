"""Name stock functions by matching them with the public source of the same driver version.

    nvx_match.py extract OBJECT OUT.pickle     what each function of a relocatable object holds: calls with constant arguments, constants, strings
    nvx_match.py match STOCK.pickle PUBLIC.pickle --out names.tsv

PUBLIC is nv-kernel.o built from open-gpu-kernel-modules of the driver's version (`make` in src/nvidia); it keeps the names. The strongest mark
is the source line: every assert and log call of a release build passes __LINE__ or a hash made from it as a constant.
"""
import argparse, collections, difflib, os, pickle, re, struct, sys
from pathlib import Path

ARGS = {"edi": 0, "rdi": 0, "esi": 1, "rsi": 1, "edx": 2, "rdx": 2, "ecx": 3, "rcx": 3, "r8d": 4, "r8": 4, "r9d": 5, "r9": 5}
CLOBBERED = {f"{r}{s}" for r in ("r10", "r11") for s in ("", "d")}


def extract(path):
    import capstone
    from elftools.elf.elffile import ELFFile
    elf = ELFFile(open(path, "rb"))
    text = elf.get_section_by_name(".text")
    index, data, base = [i for i, s in enumerate(elf.iter_sections()) if s.name == ".text"][0], text.data(), text["sh_addr"]
    symbols = list(elf.get_section_by_name(".symtab").iter_symbols())
    functions = sorted((s["st_value"] - base, s["st_size"], s.name) for s in symbols if s["st_shndx"] == index and s["st_info"]["type"] == "STT_FUNC")
    starts = {a: n for a, _s, n in functions}
    sections = {i: (s, s.data() if s["sh_type"] != "SHT_NOBITS" else b"") for i, s in enumerate(elf.iter_sections()) if s["sh_flags"] & 2}
    relocs = {}
    for r in elf.get_section_by_name(".rela.text").iter_relocations():
        relocs[r["r_offset"]] = (symbols[r["r_info_sym"]], r["r_addend"], r["r_info_type"])

    def target(at, last):
        """(name, None) or (None, string or None) of the relocation inside an instruction that ends at `last`."""
        for o in range(at + 1, last):
            if o in relocs:
                sym, add, kind = relocs[o]
                add += last - o if kind in (2, 4) else 0                   # PC-relative: counted from the end of the instruction
                sec = sym["st_shndx"]
                if sec == "SHN_UNDEF":
                    return sym.name, None
                place = sym["st_value"] + add
                if sec == index:
                    return starts.get(place - base), None
                if sec in sections:
                    s, blob = sections[sec]
                    i = place - s["sh_addr"]
                    end = blob.find(b"\0", i) if 0 <= i < len(blob) else -1
                    if s.name.startswith(".rodata") and 3 < end - i < 400 and all(9 <= c < 127 for c in blob[i:end]):
                        return None, blob[i:end].decode()
                    return (sym.name if sym["st_info"]["type"] == "STT_OBJECT" and add == 0 else None), None
        return None, None
    engine, out = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64), {}
    for start, size, name in functions:
        calls, constants, strings, offsets, held, n, refs = [], collections.Counter(), [], collections.Counter(), {}, 0, []
        for at, length, op, args in engine.disasm_lite(data[start:start + size], start):
            n += 1
            reloc = any(o in relocs for o in range(at + 1, at + length))
            if op in ("call", "jmp") or op[0] == "j":
                to = None
                if args.startswith("0x"):
                    to = target(at, at + length)[0] if reloc else starts.get(int(args, 16))
                    if op != "call" and (to is None or to == name):
                        continue
                    if op != "call" and not reloc and start <= int(args, 16) < start + size:
                        continue
                calls.append((to, dict(held), op != "call"))
                held = {}
                continue
            first, _, second = args.partition(", ")
            where, string = target(at, at + length) if reloc else (None, None)
            if string:
                strings.append(string)
            elif where:
                refs.append(where)
            if first in ARGS:
                if op == "mov" and re.fullmatch(r"-?0x[0-9a-f]+|\d", second) and not reloc:
                    held[ARGS[first]] = int(second, 0) & 0xffffffff
                elif op == "xor" and first == second:
                    held[ARGS[first]] = 0
                elif op not in ("cmp", "test"):
                    held.pop(ARGS[first], None)
                    if string:
                        held[ARGS[first]] = string
            if not reloc:
                for v in re.findall(r"(?:^|, )(0x[0-9a-f]+)$", args):
                    if int(v, 16) >= 0x20:
                        constants[int(v, 16)] += 1
                for v in re.findall(r"\[\w+ \+ (0x[0-9a-f]+)\]", args):
                    if "[rsp" not in args and "[rbp" not in args:
                        offsets[int(v, 16)] += 1
        out[name] = dict(size=size, n=n, calls=calls, constants=constants, strings=strings, offsets=offsets, refs=refs, at=start)
    return out



# Which argument of an assert, check or log call holds the source line. The stock names were read from their bodies (meaning.tsv, nvassert.c).
STOCK_LINES = {"_nv046744rm": 0, "_nv046745rm": 0, "_nv046747rm": 1, "_nv046752rm": 2, "_nv046751rm": 1}
STOCK_LOG = "_nv047869rm"                                                                  # (file id, line << 16 | level and types, ...)
PUBLIC_LINES = {"nvAssertFailedNoLog": 2, "nvAssertOkFailedNoLog": 3, "nvCheckOkFailedNoLog": 4, "nvCheckFailedNoLog": 3, "nvAssertFailed": 2,
                "nvAssertOkFailed": 3, "nvCheckFailed": 3, "nvCheckOkFailed": 4, "nvDbg_Printf": 1}
SUFFIX = re.compile(r"\.(constprop|part|isra|cold|localalias)\b.*")


def stock_lines(f):
    """(file id, sorted lines) of a stock function; lines of code that was inlined from other files are left out."""
    by_file = collections.defaultdict(set)
    for to, args, _tail in f["calls"]:
        if to == STOCK_LOG and 0 in args and 1 in args and isinstance(args[1], int):
            by_file[args[0]].add(args[1] >> 16)
    asserts = {args[STOCK_LINES[to]] for to, args, _t in f["calls"] if to in STOCK_LINES and isinstance(args.get(STOCK_LINES[to]), int)}
    if not by_file:
        return None, sorted(asserts)
    best = max(by_file, key=lambda k: len(by_file[k]))
    others = set().union(*(v for k, v in by_file.items() if k != best))
    return best, sorted(by_file[best] | (asserts - others))


def public_lines(f):
    return sorted({args[PUBLIC_LINES[to]] for to, args, _t in f["calls"] if to in PUBLIC_LINES and isinstance(args.get(PUBLIC_LINES[to]), int)})


def gaps(lines):
    for i, a in enumerate(lines):
        for b in lines[i + 1:i + 4]:
            yield b - a, a


class Matcher:
    def __init__(self, stock, public, files):
        self.S, self.P, self.file = stock, public, files                    # files: public function -> source file
        self.sl = {f: stock_lines(x) for f, x in stock.items()}
        self.pl = {f: public_lines(x) for f, x in public.items()}
        self.names, self.taken, self.how, self.blind, self.callers = {}, {}, {}, False, {}
        self.asserts = set(STOCK_LINES) | {STOCK_LOG}

    def take(self, s, p, how):
        if s in self.names or p in self.taken:
            return False
        self.names[s], self.taken[p], self.how[s] = p, s, how
        return True

    def by_gaps(self):
        """Functions whose lines have the same distances from each other: a block that the public source lacks shifts all lines after it alike."""
        index = collections.defaultdict(set)
        for p, lines in self.pl.items():
            for g, a in gaps(lines):
                index[g].add((p, a))
        found = []
        for s, (ident, lines) in self.sl.items():
            if len(lines) < 3:
                continue
            votes = collections.defaultdict(set)
            for g, a in gaps(lines):
                for p, b in index.get(g, ()) if len(index.get(g, ())) < 300 else ():       # a common distance says nothing and costs time
                    votes[p, a - b] |= {a, a + g}
            ranked = sorted(((len(v), k) for k, v in votes.items() if k[1] >= 0), reverse=True)
            if not ranked:
                continue
            top, (p, shift) = ranked[0]
            second = next((n for n, k in ranked[1:] if k[0] != p), 0)
            union = len(set(lines) | {x + shift for x in self.pl[p]})
            found.append((top / union, top, s, p, shift, second, union))
        for score, top, s, p, shift, second, union in sorted(found, reverse=True):
            if top >= 4 and score >= .6 and second <= top / 2 or top >= 3 and score == 1 and second < top:
                self.take(s, p, f"lines: {top} of {union} source lines at the same distances, all {shift} later in stock")

    def file_map(self):
        votes = collections.defaultdict(collections.Counter)
        for s, p in self.names.items():
            if self.sl[s][0] is not None and p in self.file and self.pl.get(p):
                votes[self.sl[s][0]][self.file[p]] += 1
        return {ident: c.most_common(1)[0][0] for ident, c in votes.items() if c.most_common(1)[0][1] * 3 >= 2 * sum(c.values())}

    def by_file(self):
        """The other functions of a file: their lines lie between those of matched neighbours, so the shift is known within bounds."""
        added, idents = 0, self.file_map()
        members, candidates = collections.defaultdict(list), collections.defaultdict(list)
        for s, (ident, lines) in self.sl.items():
            if ident in idents and lines:
                members[ident].append(s)
        for p, lines in self.pl.items():
            if lines and p in self.file:
                candidates[self.file[p]].append(p)
        for ident, path in idents.items():
            anchors = sorted((self.sl[s][1][0], self.sl[s][1][0] - self.shifted(s)) for s in members[ident] if s in self.names and self.shifted(s) is not None)
            if not anchors:
                continue
            for s in members[ident]:
                if s in self.names:
                    continue
                lines = self.sl[s][1]
                low = max((d for a, d in anchors if a <= lines[0]), default=0)
                high = min((d for a, d in anchors if a >= lines[0]), default=None)
                fits = []
                for p in candidates[path]:
                    if p in self.taken:
                        continue
                    for shift in {a - b for a in lines for b in self.pl[p]}:
                        if shift < low or high is not None and shift > high:
                            continue
                        same = set(lines) & {x + shift for x in self.pl[p]}
                        fits.append((len(same) / len(set(lines) | {x + shift for x in self.pl[p]}), len(same), p, shift))
                fits.sort(reverse=True)
                if not fits:
                    continue
                score, n, p, shift = fits[0]
                rival = next((f for f in fits[1:] if f[2] != p), (0, 0))
                exact = high is not None and low == high
                if score >= rival[0] + .2 and (exact and score >= .5 or n >= 2 and score >= .6) and self.similar(s, p)[0] >= .3:
                    added += self.take(s, p, f"file: {n} source lines between matched functions of {path}, all {shift} later in stock" + (", the shift is fixed" if exact else ""))
        return added

    def shifted(self, s):
        """Public line of the first common line of a matched pair."""
        lines, other = self.sl[s][1], self.pl.get(self.names[s], ())
        votes = collections.Counter(a - b for a in lines for b in other if a >= b)
        if not votes:
            return None
        shift, n = votes.most_common(1)[0]
        return lines[0] - shift if n >= 2 or len(lines) == 1 or len(other) == 1 else None

    def tokens(self, f, side):
        """The calls of a function in order; one that is matched already has the same token on both sides."""
        out = []
        for to, args, _tail in (self.S if side == "s" else self.P)[f]["calls"]:
            if to is None or side == "s" and to in self.asserts or side == "p" and to in PUBLIC_LINES or to.startswith("__x86"):
                continue
            to = SUFFIX.sub("", to) if side == "p" else to
            known = self.names.get(to) if side == "s" else (to if to in self.taken else None)
            shared = to if to in self.common else None
            out.append((SUFFIX.sub("", known) if known else shared, to))
        return out

    def by_calls(self):
        """Callees at the same place between known calls of matched callers."""
        votes, callers = collections.defaultdict(collections.Counter), collections.defaultdict(set)
        for s, p in list(self.names.items()):
            if p not in self.P:                   # a name without a body in the public object
                continue
            a, b = self.tokens(s, "s"), self.tokens(p, "p")
            if all(t for t, _x in a) or all(t for t, _x in b):
                continue
            known_b = [t for t, _ in b]
            blocks, last = [], (0, 0)
            m = difflib.SequenceMatcher(None, [t or f"?s{n}" for n, (t, _x) in enumerate(a)], [t or f"?p{n}" for n, t in enumerate(known_b)], autojunk=False)
            for block in m.get_matching_blocks():
                blocks.append((a[last[0]:block.a], b[last[1]:block.b]))
                last = block.a + block.size, block.b + block.size
            for left, right in blocks:
                left, right = [x for t, x in left if t is None], [x for t, x in right if t is None]
                if left and len(left) == len(right):
                    for x, y in zip(left, right):
                        votes[x][y] += 1 if len(left) > 1 else 2
                        callers[x, y].add(s)
        added, back = 0, collections.defaultdict(collections.Counter)
        for x, c in votes.items():
            for y, n in c.items():
                back[y][x] += n
        for x, c in sorted(votes.items(), key=lambda kv: -max(kv[1].values())):
            (y, n), *rest = c.most_common(2)
            rest = rest[0][1] if rest else 0
            if y not in self.P or x not in self.S or n < 3 * rest or n < 3 * max((v for k, v in back[y].items() if k != x), default=0):
                continue
            like, marks = self.similar(x, y)
            who = len(callers[x, y])
            if marks is False or who < 2 and like < .75 or like < .35:
                continue
            added += self.take(x, y, f"calls: same place in {who} matched callers ({n} votes, next {rest}); bodies {like:.2f} alike")
        return added

    def similar(self, s, p):
        """(0 to 1: likeness of constants, field offsets, size; do the source lines agree: True, False or None when there are none)."""
        a, b = self.S[s], self.P[p]
        x, y = a["constants"] - collections.Counter(self.sl[s][1]), b["constants"] - collections.Counter(self.pl[p])
        union, both = sum((x | y).values()), sum((x & y).values())
        parts = [both / union] if union else []
        u, v = set(a["offsets"]), set(b["offsets"])
        if u | v:
            parts.append(len(u & v) / len(u | v))
        parts.append(min(a["n"], b["n"]) / max(a["n"], b["n"]))
        lines, other = self.sl[s][1], self.pl[p]
        marks = None
        if lines and other:
            votes = collections.Counter(i - j for i in lines for j in other if i >= j)
            marks = bool(votes) and votes.most_common(1)[0][1] >= (len(set(other)) + 1) // 2
        return sum(parts) / len(parts), None if self.blind else marks

    def by_callees(self):
        """A caller with the same matched callees as one public function and no other."""
        def sets(side):
            out = {}
            for f in self.S if side == "s" else self.P:
                if f not in (self.names if side == "s" else self.taken):
                    out[f] = collections.Counter(t for t, _x in self.tokens(f, side) if t)
            return out
        left, right = sets("s"), sets("p")
        index = collections.defaultdict(set)
        for p, c in right.items():
            for t in c:
                index[t].add(p)
        offers = collections.defaultdict(list)
        for s, c in left.items():
            near = collections.Counter(p for t in c if len(index[t]) <= 60 for p in index[t])
            for p, _n in near.most_common(6):
                both, either = sum((c & right[p]).values()), sum((c | right[p]).values())
                like, marks = self.similar(s, p)
                if both >= 2 and marks is not False:
                    offers[s].append((both / either + like, both, both / either, like, p))
        best = collections.defaultdict(list)
        for s, rows in offers.items():
            rows.sort(reverse=True)
            if len(rows) == 1 or rows[0][0] > rows[1][0] + .15:
                best[rows[0][4]].append((*rows[0][:4], s))
        added = 0
        for p, rows in best.items():
            rows.sort(reverse=True)
            total, both, share, like, s = rows[0]
            if (len(rows) == 1 or total > rows[1][0] + .15) and (both >= 3 and share >= .7 and like >= .5 or both >= 2 and share == 1 and like >= .7):
                added += self.take(s, p, f"callees: {both} matched callees are the same, {share:.2f} of all; bodies {like:.2f} alike")
        return added

    def by_place(self):
        """Functions that lie between named ones of a source file: the public functions of that file that are still free, by callers, callees and body."""
        order = sorted(self.S, key=lambda f: self.S[f]["at"])
        free = collections.defaultdict(list)
        for p, path in self.file.items():
            if p not in self.taken and p in self.P:
                free[path].append(p)
        if not self.callers:
            for side, X in (("s", self.S), ("p", self.P)):
                table = self.callers[side] = collections.defaultdict(set)
                for f, x in X.items():
                    for to, _a, _t in x["calls"]:
                        if to:
                            table[SUFFIX.sub("", to) if side == "p" else to].add(f)
        paths = [self.file.get(self.names[f]) if f in self.names else None for f in order]

        def reach(row):                                     # the file of the last named function, at most 40 functions away
            out, last, far = [], None, 0
            for path in row:
                last, far = (path, 0) if path else (last, far + 1)
                out.append(last if far <= 40 else None)
            return out
        before, after = reach(paths), reach(paths[::-1])[::-1]
        rows = []
        for i, s in enumerate(order):
            if s in self.names:
                continue
            up = collections.Counter(self.names[f] for f in self.callers["s"][s] if f in self.names)
            down = collections.Counter(t for t, _x in self.tokens(s, "s") if t)
            for p in {p for path in {before[i], after[i]} if path for p in free[path]}:
                if not .3 <= self.S[s]["n"] / self.P[p]["n"] <= 3.4 and min(self.S[s]["n"], self.P[p]["n"]) > 12:
                    continue
                like, marks = self.similar(s, p)
                if marks is False:
                    continue
                up2 = collections.Counter(SUFFIX.sub("", f) for f in self.callers["p"][SUFFIX.sub("", p)] if f in self.taken)
                down2 = collections.Counter(t for t, _x in self.tokens(p, "p") if t)
                share = [sum((a & b).values()) / sum((a | b).values()) if a or b else None for a, b in ((up, up2), (down, down2))]
                parts = [x for x in (*share, like, 1.0 if marks else None) if x is not None]
                rows.append((sum(parts) / len(parts), len(parts), sum(x >= .6 for x in parts), s, p, share, like, marks, len(up & up2), len(down & down2)))
        rows.sort(key=lambda r: -r[0])
        one, two = collections.defaultdict(list), collections.defaultdict(list)
        for r in rows:
            one[r[3]].append(r[0]), two[r[4]].append(r[0])
        added = 0
        for total, _n, good, s, p, share, like, marks, ups, downs in rows:
            second = max([x for x in one[s] if x < total] + [x for x in two[p] if x < total], default=0)
            same = one[s].count(total) + two[p].count(total)
            if total >= .6 and good >= 2 and total - second >= .15 and same == 2 and (ups or downs >= 2 or marks):
                show = lambda x: "none" if x is None else f"{x:.2f}"
                strong = marks or ups >= 1 and share[0] >= .6 and (like >= .6 or downs >= 2 and share[1] >= .6) or downs >= 3 and share[1] >= .8 and like >= .5
                added += self.take(s, p, f"place{'' if strong else ' only'}: between functions of {self.file[p]}; callers {show(share[0])} ({ups}), callees {show(share[1])} ({downs}), "
                                         f"bodies {like:.2f} alike, lines {marks}; next {second:.2f} against {total:.2f}")
        return added

    def neighbours(self):
        """{stock function: is another named function of the same public file near it}. The linker keeps the functions of one source file
        together and no rule above uses the place, so this is an independent check: a wrong name would be near by chance in 1 of 700 cases.
        None: its file has no other named function."""
        order = {f: i for i, f in enumerate(sorted(self.S, key=lambda f: self.S[f]["at"]))}
        places, out = collections.defaultdict(list), {}
        for s, p in self.names.items():
            places[self.file.get(p)].append(order[s])
        for s, p in self.names.items():
            others = [abs(x - order[s]) for x in places[self.file[p]] if x != order[s]] if p in self.file else []
            out[s] = min(others) <= 40 if others else None
        return out

    def grade(self):
        """{stock function: "proven" or "inferred"}. Proven: the driver file says it, or two marks that do not depend on each other agree."""
        near, out = self.neighbours(), {}
        for s, p in self.names.items():
            rule = self.how[s].split(":")[0]
            lines = p in self.P and self.similar(s, p)[1] and len(set(self.sl[s][1])) >= 2 and len(self.pl[p]) >= 2
            certain = rule in ("control", "class", "symbol", "place")
            out[s] = "proven" if certain or rule != "place only" and (near[s] or near[s] is None and rule != "file" and lines) else "inferred"
        return out

    def run(self, seeds=()):
        self.common = {n for f in self.S.values() for n, _a, _t in f["calls"] if n and not n.startswith("_nv")} - set(self.S)
        for name in set(self.S) & set(self.P):
            self.take(name, name, "symbol: both objects export it")
        for s, name, why in seeds:
            if s in self.S:
                self.take(s, name, why)
        print(f"named by the driver file itself: {len(self.names)}", flush=True)
        if not self.blind:
            self.by_gaps()
        print(f"same distances of source lines: {len(self.names)}", flush=True)
        for step in range(30):
            one, two, three = 0 if self.blind else self.by_file(), self.by_calls(), self.by_callees()
            print(f"  round {step}: {one} by file, {two} by calls, {three} by callees; {len(self.names)}", flush=True)
            if not one + two + three and not self.blind:
                four = self.by_place()
                print(f"    {four} by place", flush=True)
                three += four
            if not one + two + three:
                break
        return self.names


def certain(generated, index):
    """[(stock function, public name, why)] that the driver file states: the handler of a control number, the functions of a class id."""
    import sqlite3
    methods, out = collections.defaultdict(set), []
    for path in Path(generated).glob("g_*_nvoc.c"):
        for name, number in re.findall(r"&(\w+),\n#endif[^\n]*\n\s*/\*flags=\*/[^\n]*\n\s*/\*accessRight=\*/[^\n]*\n\s*/\*methodId=\*/\s*(0x[0-9a-f]+)", path.read_text(errors="replace")):
            methods[int(number, 16)].add(name)
    db = sqlite3.connect(f"file:{index}?mode=ro", uri=True)
    handlers = collections.defaultdict(set)
    for number, handler in db.execute("SELECT id, handler FROM control WHERE handler IS NOT NULL"):
        if len(methods.get(number, ())) == 1:
            handlers[handler].add((next(iter(methods[number])), number))
    uses = collections.Counter(n for v in handlers.values() for n in {n for n, _i in v})
    for handler, v in handlers.items():
        if len({n for n, _i in v}) == 1 and uses[next(iter(v))[0]] == 1:            # one body for several controls is no certain name
            out.append((handler, next(iter(v))[0], f"control: handler of {min(i for _n, i in v):#x} in both"))
    forms = {"create": "__nvoc_objCreateDynamic_%s", "create_direct": "__nvoc_objCreate_%s", "destroy": "__nvoc_dtor_%s"}
    rows = [r for r in db.execute("SELECT func, role, name FROM record") if r[1] in forms and not re.match(r"class_|\?", r[2])]
    uses = collections.Counter(f for f, _r, _n in rows)
    out += [(f, forms[role] % name, f"class: {role} function of {name}") for f, role, name in rows if uses[f] == 1]
    return out


def source_files(folder):
    """public function -> name of the object file that defines it (local copies in several files are left out)."""
    import subprocess
    out, twice = {}, set()
    for o in sorted(Path(folder).glob("*.o")):
        if o.name.startswith("nv-kernel"):
            continue
        for line in subprocess.run(["nm", str(o)], capture_output=True, text=True).stdout.splitlines():
            w = line.split()
            if len(w) == 3 and w[1] in "tT":
                twice |= {w[2]} & set(out)
                out[w[2]] = o.stem + ".c"
    return {k: v for k, v in out.items() if k not in twice}


def main():
    if os.environ.get("PYTHONHASHSEED") != "0":                                     # the order of sets decides ties: the same names in every run
        os.execve(sys.executable, [sys.executable, *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"})
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    e = sub.add_parser("extract")
    e.add_argument("object"), e.add_argument("out")
    m = sub.add_parser("match")
    m.add_argument("stock"), m.add_argument("public"), m.add_argument("--objects", required=True), m.add_argument("--out")
    m.add_argument("--index"), m.add_argument("--generated"), m.add_argument("--test", type=int, help="leave out this fifth (0 to 4) of the handlers and count how they come out")
    m.add_argument("--start", metavar="TSV", help="take the names of an earlier run of the same inputs")
    m.add_argument("--hide", type=int, metavar="SEED", help="a test: forget 400 names and find them again by place only")
    m.add_argument("--blind", action="store_true", help="a test: only the rules on calls, without the source lines; then count how often the lines agree")
    ns = ap.parse_args()
    if ns.what == "extract":
        found = extract(ns.object)
        Path(ns.out).write_bytes(pickle.dumps(found, protocol=5))
        print(f"{len(found)} functions, {sum(len(f['calls']) for f in found.values())} calls")
    else:
        matcher = Matcher(*(pickle.loads(Path(p).read_bytes()) for p in (ns.stock, ns.public)), source_files(ns.objects))
        seeds = certain(ns.generated, ns.index) if ns.index else []
        left_out = {}
        if ns.test is not None:
            left_out = {s: n for i, (s, n, w) in enumerate(sorted(seeds)) if w.startswith("control") and i % 5 == ns.test}
            seeds = [x for x in seeds if x[0] not in left_out]
        matcher.blind = ns.blind
        if ns.start:
            matcher.common = {n for f in matcher.S.values() for n, _a, _t in f["calls"] if n and not n.startswith("_nv")} - set(matcher.S)
            for line in Path(ns.start).read_text().splitlines()[1:]:
                s, p, _file, _grade, why = line.split("\t")
                matcher.take(s, p, why)
        names = matcher.names if ns.start else matcher.run(seeds)
        if ns.blind:
            matcher.blind, count, bad = False, collections.Counter(), []
            for s, p in names.items():
                rule = matcher.how[s].split(":")[0]
                if p in matcher.P and min(len(matcher.sl[s][1]), len(matcher.pl[p])) >= 3:
                    agree = matcher.similar(s, p)[1]
                    count[rule, agree] += 1
                    if not agree and rule in ("calls", "callees"):
                        bad.append((s, p, matcher.sl[s][1][:9], matcher.pl[p][:9], matcher.how[s]))
            print("blind test, pairs with 3 or more source lines on both sides:", dict(count))
            for row in bad[:25]:
                print("  ", *row)
        near, grade = matcher.neighbours(), matcher.grade()
        if ns.hide:
            import random
            known = [s for s in names if grade[s] == "proven" and names[s] in matcher.P and names[s] in matcher.file and matcher.how[s].split(":")[0] in ("calls", "callees", "file", "lines", "place")]
            hidden = {s: names[s] for s in random.Random(ns.hide).sample(known, 400)}
            for s, p in hidden.items():
                del names[s], matcher.taken[p]
            while matcher.by_place():
                pass
            count = collections.Counter((matcher.how[s].split(":")[0], names[s] == p) for s, p in hidden.items() if s in names)
            print("hidden 400, found again by place:", dict(count))
            for s, p in hidden.items():
                if s in names and names[s] != p:
                    print("  WRONG", s, "is", p, "not", names[s], "|", matcher.how[s])
            return
        print("neighbours in the file agree:", {str(k): v for k, v in sorted(collections.Counter((matcher.how[s].split(":")[0], str(near[s])) for s in names).items())})
        print("grades:", {str(k): v for k, v in sorted(collections.Counter((matcher.how[s].split(":")[0], grade[s]) for s in names).items())}, collections.Counter(grade.values()))
        if left_out:
            count = collections.Counter((matcher.how[s].split(":")[0], grade[s], names[s] == n) for s, n in left_out.items() if s in names)
            print("left out:", len(left_out), "of them with a body in public", sum(n in matcher.P for n in left_out.values()), dict(count))
            for s, n in left_out.items():
                if s in names and names[s] != n:
                    print("  WRONG", s, "is", n, "not", names[s], "|", matcher.how[s])
        if ns.out:
            Path(ns.out).write_text("function\tname\tfile\tgrade\tevidence\n" + "".join(f"{s}\t{p}\t{matcher.file.get(p, '')}\t{grade[s]}\t{matcher.how[s]}\n" for s, p in sorted(names.items())))


if __name__ == "__main__":
    main()
