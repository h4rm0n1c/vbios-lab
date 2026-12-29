#!/usr/bin/env python3
"""nvx_meaning.py RECEIVERS.sqlite INSTRUCTIONS.sqlite REGISTER-NAMES.tsv CHECKED.tsv OUT.tsv: what each stock function is for, with its evidence.

Columns: function, kind, purpose, confidence, evidence.
  confidence high    read from stock itself: a public control name in a method table, or the whole body decoded (every instruction accounted for)
             body    the whole body is decoded, but it only leads to functions whose own purpose is not known
             medium  one inference from facts: proposals, never counted as known
CHECKED.tsv (function, purpose, evidence): names checked by hand; they come first.
kinds: checked, control (handler of a public RM control), own name (the function passes its __FUNCTION__ string to a log or lock call), stub, thunk (virtual call), forwarder, accessor, wrapper, trap, register (touches only named registers),
       variant (another chip's function in the same HAL slot has a known purpose), serves (all its callers serve one control).
A body with a branch, or with one instruction that the reader does not know, gets no entry of the first group.
"""
import collections, csv, itertools, os, re, sqlite3, struct, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nvx_where import OBJECT, OGKM  # noqa: E402
SOURCE = OGKM / "src"

WIDE = {}
for r in ("ax", "bx", "cx", "dx"):
    WIDE |= {"r" + r: "r" + r, "e" + r: "r" + r, r: "r" + r, r[0] + "l": "r" + r}
for r in ("si", "di", "bp", "sp"):
    WIDE |= {"r" + r: "r" + r, "e" + r: "r" + r, r: "r" + r, r + "l": "r" + r}
for n in range(8, 16):
    WIDE |= {f"r{n}{s}": f"r{n}" for s in ("", "d", "w", "b")}
ARGS = {"rdi": "arg0", "rsi": "arg1", "rdx": "arg2", "rcx": "arg3", "r8": "arg4", "r9": "arg5"}
SCRATCH = ("rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11")
NUM = r"(?:0x[0-9a-f]+|\d+)"


class Unknown(Exception):
    pass


def plus(base, off):
    m = re.fullmatch(rf"(.*?)([+-]0x[0-9a-f]+)", base)
    if m:
        base, off = m[1], off + int(m[2], 16)
    if re.fullmatch(r"0x[0-9a-f]+", base):
        return hex(int(base, 16) + off)
    return base if off == 0 else f"{base}{'+' if off > 0 else '-'}{abs(off):#x}"


def address(text, reg):
    """[a + b*n + c] as text over the known register values."""
    total, off = [], 0
    for sign, part in re.findall(r"([+-]?)\s*([^+\-\s][^+\-]*)", text):
        part = part.strip()
        if re.fullmatch(NUM, part):
            off += int(part, 0) * (-1 if sign == "-" else 1)
        elif part in WIDE and sign != "-":
            total.append(reg[WIDE[part]])
        elif m := re.fullmatch(r"(\w+)\*(\d)", part):
            total.append(f"{reg[WIDE[m[1]]]}*{m[2]}")
        else:
            raise Unknown(text)
    return plus(total[0], off) if len(total) == 1 else plus("(" + "+".join(total) + ")", off) if total else hex(off)


def split(ops):
    ops, _, note = (ops or "").partition(";")
    return [o.strip() for o in re.split(r",(?![^\[]*\])", ops)] if ops.strip() else [], note.strip()


def body(rows):
    """(events, result, tail) of a straight-line function, all over arg0..arg5; events are stores (address, value) and calls
    (what, arguments) in their order. A value is what memory held when it was read. Raises Unknown."""
    reg = {r: ARGS.get(r, "?" + r) for r in WIDE.values()}
    stack, events, calls, stored = [], [], 0, set()

    def value(op, note):
        if op in WIDE:
            v = reg[WIDE[op]]
            if WIDE[op] == "rsp":
                raise Unknown("stack address")
            return v
        if re.fullmatch(rf"-?{NUM}", op):
            return note or hex(int(op, 0))
        if m := re.fullmatch(r"(?:(byte|word|dword|qword) ptr )?(?:\w\w:)?\[(.*)\]", op):
            if "rsp" in m[2] or "rip" in m[2]:
                raise Unknown(op)
            place = note or address(m[2], reg)
            if place in stored:
                raise Unknown("reads what it wrote")
            return {"byte": "u8", "word": "u16", "dword": "u32"}.get(m[1], "") + f"[{place}]"
        raise Unknown(op)

    for at, (mn, ops) in enumerate(rows):
        o, note = split(ops)
        if mn in ("endbr64", "nop") or (mn == "xchg" and o == ["ax", "ax"]):
            continue
        if mn == "push" and o[0] in WIDE:
            stack.append(WIDE[o[0]])
        elif mn == "pop" and o[0] in WIDE:
            if not stack or stack.pop() != WIDE[o[0]]:
                raise Unknown("pop")
            reg[WIDE[o[0]]] = "?" + WIDE[o[0]]
        elif mn in ("sub", "add") and o[0] == "rsp":
            continue
        elif mn in ("mov", "movabs", "movzx", "movsx", "movsxd"):
            if o[0] in WIDE:
                if WIDE[o[0]] == "rsp":
                    raise Unknown("rsp")
                v = value(o[1], note)
                if mn in ("movzx", "movsx", "movsxd"):
                    bits = {"l": "8", "b": "8", "w": "16", "d": "32"}.get(o[1][-1], "32" if o[1].startswith("e") else "16") if o[1] in WIDE else ""
                    v = f"u{bits}({v})" if bits and mn == "movzx" else f"signed({v})" if mn != "movzx" else v
                reg[WIDE[o[0]]] = v
            elif m := re.fullmatch(r"(byte|word|dword|qword) ptr (?:\w\w:)?\[(.*)\]", o[0]):
                if "rsp" in m[2] or "rip" in m[2]:
                    raise Unknown(o[0])
                place = address(m[2], reg)
                events.append((place, value(o[1], note if re.fullmatch(NUM, o[1]) else "")))
                stored.add(place)
            else:
                raise Unknown(ops)
        elif mn == "lea" and o[0] in WIDE and "rsp" not in o[1] and "rip" not in o[1]:
            reg[WIDE[o[0]]] = address(re.search(r"\[(.*)\]", o[1])[1], reg)
        elif mn in ("xor", "sub") and len(o) == 2 and o[0] == o[1] and o[0] in WIDE:
            reg[WIDE[o[0]]] = "0x0"
        elif mn == "add" and o[0] in WIDE and re.fullmatch(NUM, o[1]):
            reg[WIDE[o[0]]] = plus(reg[WIDE[o[0]]], int(o[1], 0))
        elif mn in ("call", "jmp"):
            target = o[0]
            thunk = re.fullmatch(r"__x86_indirect_thunk_(\w+)", target)
            what = reg[WIDE[thunk[1]]] if thunk else target
            if not thunk and not re.fullmatch(r"[A-Za-z_]\w*(?:\.cold)?", target):
                raise Unknown(target)
            shown = {a: reg[r] for r, a in ARGS.items() if reg[r] != a and not reg[r].startswith("?")}
            if mn == "jmp":
                if at != len(rows) - 1 or stack:
                    raise Unknown("jump inside")
                return events, None, (what, shown)
            events.append((what, shown))
            calls += 1
            for r in SCRATCH:
                reg[r] = "?" + r
            reg["rax"] = f"result of call {calls}"
        elif mn == "ret":
            if at != len(rows) - 1:
                raise Unknown("ret inside")
            return events, reg["rax"], None
        else:
            raise Unknown(mn)
    raise Unknown("no end")


def arguments(shown):
    return ", ".join(f"{a}={v}" for a, v in sorted(shown.items()))


def describe(rows, status):
    """(kind, purpose) of a whole body, or None."""
    real = [(m, o) for m, o in rows if m not in ("endbr64", "nop")]
    if len(real) % 2 == 0 and real and all(m == "ud2" for m, _o in real[1::2]) and all(
            re.fullmatch(r"\w+, (?:byte|word|dword|qword) ptr \[(?:0x)?[0-9a-f]+\]", o or "") for _m, o in real[::2]):
        return "trap", f"compiler trap: {len(real) // 2} path(s) that read through a null pointer", []
    events, result, tail = body(rows)
    if len(events) > 6:
        return None
    text = [f"[{a}] = {v}" if isinstance(v, str) else f"calls {a}({arguments(v)})" for a, v in events]
    leads = [a for a, v in events if not isinstance(v, str)]

    def answer(v):
        if v.startswith("?"):
            return "returns nothing"
        n = int(v, 16) if re.fullmatch(r"0x[0-9a-f]+", v) else 0
        return f"returns {v}" + (f" ({status[n]}, if it is a status)" if n > 0xf and n in status else "")
    if tail:
        what, shown = tail
        if not events and (m := re.fullmatch(r"\[\[(arg\d)(?:([+-]0x[0-9a-f]+))?\](?:\+(0x[0-9a-f]+))?\]", what)):
            return "thunk", f"calls virtual slot {m[3] or '0x0'} of the object at {m[1]}{m[2] or ''}" + (f" with {arguments(shown)}" if shown else ""), []
        return "forwarder" if not events else "wrapper", "; ".join(text + [f"then {what}({arguments(shown)})"]), leads + [what]
    if not events:
        kind = "stub" if result == "?rax" or re.fullmatch(r"0x[0-9a-f]+", result) else "accessor"
        return kind, "does nothing" if result == "?rax" else answer(result), []
    return "wrapper" if leads else "accessor", "; ".join(text + [answer(result)]), leads


def own_names(d):
    """{function: names} for functions that use a string which is a function name: one with an implementation suffix (_IMPL, _GM107), or
    one that the open source of the same release defines."""
    data = OBJECT.read_bytes()
    shoff, (count, strings) = struct.unpack_from("<Q", data, 0x28)[0], struct.unpack_from("<HH", data, 0x3C)
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + 64 * i) for i in range(count)]
    table = sections[strings][4]
    where = {data[table + s[0]:data.index(b"\0", table + s[0])].decode(): s[4] for s in sections}
    defined = set()
    for root, _dirs, files in os.walk(SOURCE):
        for f in files:
            if f.endswith((".c", ".h")):
                text = Path(root, f).read_text(errors="replace")
                defined |= set(re.findall(r"^(?:[A-Za-z_][\w \t*]*[ \t*])?([a-z]\w+)\s*\(", text, re.M))
    found = collections.defaultdict(set)
    for func, ops in d.execute("SELECT f.name, t.ops FROM text t JOIN insn i ON i.text = t.id JOIN func f ON f.id = i.func WHERE t.ops LIKE '%; .rodata%'"):
        m = re.fullmatch(r"(\.rodata[\w.]*)\+(0x[0-9a-f]+)", ops.split(";")[1].strip())
        if m and m[1] in where:
            at = where[m[1]] + int(m[2], 16)
            word = data[at:data.index(b"\0", at)]
            if re.fullmatch(rb"[a-z]+[A-Z]\w{3,90}", word) and (re.search(rb"_(IMPL|KERNEL|G[A-Z]\d\w+)$", word) or word.decode() in defined):
                found[func].add(word.decode())
    return found


def main(receivers, instructions, registers, checked, out):
    r = sqlite3.connect(f"file:{receivers}?mode=ro", uri=True)
    d = sqlite3.connect(f"file:{instructions}?mode=ro", uri=True)
    status = dict(r.execute("SELECT code, name FROM status"))
    known, tried, leads = {}, collections.Counter(), {}
    for row in csv.DictReader(open(checked), delimiter="\t"):
        known[row["function"]] = ("checked", row["purpose"], "high", row["evidence"])
    hand = set(known)
    for ident, handler, name in r.execute("SELECT id, handler, name FROM control WHERE name IS NOT NULL AND name != '' ORDER BY id"):
        if handler in hand:
            continue
        old = known.get(handler)
        known[handler] = ("control", (old[1] + "; " if old else "handles ") + f"{name} ({ident:#x})", "high", "method table [D]")
    own = own_names(d)
    users = collections.Counter(n for names in own.values() for n in names)
    agree = collections.Counter()
    for func, names in own.items():
        if func in known and known[func][0] == "control":
            # NV2080_CTRL_CMD_FB_GET_INFO <-> subdeviceCtrlCmdFbGetInfo_IMPL: an independent test of this rule.
            flat = {re.sub(r"_(IMPL|KERNEL|G[A-Z]\d\w+)$", "", n).partition("CtrlCmd")[2].lower() for n in names} - {""}
            public = {w.partition("_CTRL_CMD_")[2].partition(" ")[0].replace("_", "").lower() for w in known[func][1].split("; ")}
            agree["same" if flat & public else f"other: {func} {sorted(names)} {sorted(public)}" if flat else "no control name"] += 1
        elif func not in known:
            sure = len(names) == 1 and users[next(iter(names))] == 1
            known[func] = ("own name", " / ".join(sorted(names)), "high" if sure else "medium", "its own __FUNCTION__ string [D]" if sure else
                           "function name strings [D]; one of them may belong to an inlined function")
    print("own names against public control names:", dict(agree))
    names = dict(d.execute("SELECT id, name FROM func"))
    rows = d.execute("SELECT i.func, t.mnem, t.ops FROM insn i JOIN text t ON t.id = i.text ORDER BY i.func, i.at")
    sizes = {}
    for ident, group in itertools.groupby(rows, key=lambda x: x[0]):
        group = [(m, o) for _f, m, o in group]
        name = names[ident]
        sizes[name] = len(group)
        if name in known or len(group) > 40 or any(m.startswith("j") and m != "jmp" for m, _o in group):
            continue
        try:
            found = describe(group, status)
        except (Unknown, KeyError, IndexError, TypeError) as e:
            tried[type(e).__name__ + " " + str(e)[:20]] += 1
            continue
        if found:
            known[name] = (*found[:2], "body" if found[2] else "high", f"whole body, {len(group)} instructions [D]")
            leads[name] = found[2]
    while up := [f for f, to in leads.items() if known[f][2] == "body" and all(known.get(t, "   ")[2] == "high" for t in to)]:
        for f in up:
            known[f] = (*known[f][:2], "high", known[f][3] + ", and so are the functions it calls")
    # From here on: proposals.
    regs = {}
    for row in csv.DictReader(open(registers), delimiter="\t"):
        if row.get("checked") == "yes":
            regs.setdefault(int(row["register"], 16), row["name"])
    touched = collections.defaultdict(set)
    for func, addr, rw in r.execute("SELECT func, addr, rw FROM regref"):
        touched[func].add((addr, rw))
    for func, used in touched.items():
        if func not in known and len(used) <= 6 and all(a in regs for a, _rw in used):
            known[func] = ("register", "uses " + ", ".join(f"{regs[a]} ({a:#x}, {rw})" for a, rw in sorted(used)), "medium", "direct register accesses [D]")
    slots = collections.defaultdict(set)
    for cls, slot, func in r.execute("SELECT DISTINCT class, slot, func FROM hal"):
        slots[(cls, slot)].add(func)
    control = {f: v[1].removeprefix("handles ") for f, v in known.items() if v[0] == "control"}
    callers = collections.defaultdict(set)
    for func, cls, slot in r.execute("SELECT DISTINCT func, class, slot FROM icall WHERE class IS NOT NULL AND sure = 1"):
        callers[(cls, slot)].add(func)
    for key, users in callers.items():
        jobs = {control.get(u) for u in users}
        if len(jobs) == 1 and None not in jobs:
            for func in slots.get(key, ()):
                known.setdefault(func, ("serves", f"does the work of {next(iter(jobs))} for {key[0]}", "medium", f"only caller of slot {key[0]}+{key[1]:#x} [D], role [I]"))
    with open(out, "w") as f:
        print("function\tkind\tpurpose\tconfidence\tevidence", file=f)
        for func in sorted(known):
            print(func, *known[func], sep="\t", file=f)
    print({c: dict(collections.Counter(v[0] for v in known.values() if v[2] == c)) for c in ("high", "body", "medium")})
    print("bodies without a branch that were not read:", sum(tried.values()), tried.most_common(12))


if __name__ == "__main__":
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    main(*sys.argv[1:])
