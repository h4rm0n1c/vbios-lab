"""PMU memory scripts ("SEQ", unit 0x02) of Maxwell and Pascal: read them from traces, listings and sources, compare them,
label their writes from a VBIOS, and run them on the stock interpreter offline.

    vbios-lab memseq list SOURCE                          the scripts in a source, with their size and checks
    vbios-lab memseq show SOURCE[#NAME] [--rom FILE --strap N --mhz M]
                                                          steps in order; with an image: derived words (memprog) and differences
    vbios-lab memseq state SOURCE#A [SOURCE#B ...]        every register change over scripts run one after another
    vbios-lab memseq diff SOURCE#A SOURCE#B [--values]    the order of the steps, aligned (Maxwell and Pascal names joined)
    vbios-lab memseq run SOURCE#NAME [--out BYTES] [--poll VALUE]
                                                          stock's GP10x interpreter, offline: accepted or refused, and why
All commands take --json.

SOURCE: an mmiotrace file (.txt, .gz) in which the CPU writes scripts to a memory window; `nvx-trace pmu --script` output;
a file with word arrays (`NAME: [u32; N] = [...]`); JSON {name: [[op, [args]], ...]} or {name: [words]}.

A step is a word (length << 16 | opcode) and its arguments; the length counts the first word."""
import argparse, difflib, functools, gzip, json, os, re, struct, sys

# opcode: (name, argument count or None). Names of 00, 01, 15, 20, 21, 2e, 34, 16 are read in the stock interpreter and agree with
# scripts; the rest of VALID is known to be accepted, without a name here.
OPS = {0x00: ("value", 1), 0x01: ("register", 1), 0x13: ("delay_ns", 1), 0x15: ("poll", 2), 0x16: ("end", 1),
       0x20: ("fb", 2), 0x21: ("write", None), 0x2e: ("delay_ns", 1), 0x34: ("timestamp", 1)}
VALID = {0, 1, 3, 5, 6, 7, 9, 0xa, 0xb, 0xc, 0xe, 0xf, *range(0x13, 0x1f), *range(0x20, 0x26), 0x28, 0x29, 0x2a, 0x2b, 0x2e,
         0x34, 0x35}
SLOT_OPS = {0x22, 0x23, 0x24, 0x25, 0x28, 0x29, 0x2a, 0x2b, 0x34, 0x35}      # use a slot of the result buffer
MIN_STEPS = 5


class Refused(ValueError):
    pass


# ---------------------------------------------------------------- words and steps

def decode(words):
    """[(op, [args])]; raises Refused at the first malformed step."""
    out, i = [], 0
    while i < len(words):
        n, op = words[i] >> 16, words[i] & 0xffff
        if not n or i + n > len(words):
            raise Refused("word %d (0x%08x): length %d does not fit" % (i, words[i], n))
        out.append((op, list(words[i + 1:i + n]))); i += n
        if op == 0x16:
            break
    return out

def encode(steps):
    w = []
    for op, args in steps:
        w += [(len(args) + 1) << 16 | op, *args]
    return w

def check(steps):
    """Problems that make stock's interpreter stop, found without running it."""
    out = []
    end = next((i for i, (op, _) in enumerate(steps) if op == 0x16), None)
    if end is None:
        out.append("no end step (0x16)")
    elif end != len(steps) - 1:
        out.append("%d steps after the end step %d: they do not run" % (len(steps) - 1 - end, end))
    for i, (op, a) in enumerate(steps):
        if op not in VALID:
            out.append("step %d: opcode 0x%02x is not accepted" % (i, op))
        want = OPS.get(op, (None, None))[1]
        if want is not None and len(a) != want:
            out.append("step %d: opcode 0x%02x has %d arguments, not %d" % (i, op, len(a), want))
        if op == 0x21 and (not a or len(a) % 2):
            out.append("step %d: a write step needs register and value pairs" % i)
    return out

def result_bytes(steps):
    """Smallest result buffer the slot steps need (stock refuses a script whose buffer is smaller)."""
    slots = [a[0] for op, a in steps if op in SLOT_OPS and a]
    return 4 * (max(slots) + 1) if slots else 0

def events(steps, strict=True):
    """Flat list of dicts: write, poll, delay, fb, timestamp, end, op. Stops at the end step.
    A malformed step is refused, or with strict=False shown by its opcode number."""
    value = reg = None
    for i, (op, a) in enumerate(steps):
        name = OPS.get(op, ("op%02x" % op, None))[0]
        want = OPS.get(op, (None, None))[1]
        if op == 0x21 and len(a) % 2 or want is not None and len(a) != want:
            if strict: raise Refused("step %d: opcode 0x%02x with %d arguments (see the list command)" % (i, op, len(a)))
            yield {"step": i, "do": "op%02x" % op, "args": a}; continue
        if op == 0x21:
            for r, v in zip(a[::2], a[1::2]):
                yield {"step": i, "do": "write", "register": r, "value": v}
        elif op == 0x00 and len(a) == 1: value = a[0]
        elif op == 0x01 and len(a) == 1: reg = a[0]
        elif op == 0x15 and len(a) == 2:
            yield {"step": i, "do": "poll", "register": reg, "mask": a[0], "value": value, "timeout_ns": a[1]}
        elif op in (0x13, 0x2e) and len(a) == 1:
            yield {"step": i, "do": "delay", "ns": a[0]}
        elif op == 0x20:
            yield {"step": i, "do": "fb_stop" if a and a[0] else "fb_start"}
        else:
            yield {"step": i, "do": name, "args": a}
        if op == 0x16: return

def writes(steps, strict=True):
    return [(e["register"], e["value"]) for e in events(steps, strict) if e["do"] == "write"]


# ---------------------------------------------------------------- sources

def _chains(mem, regs):
    """Scripts in a word image {address: word}: chains of accepted steps that end in 0x16, hold a write step to a register that
    `regs` accepts, and do not start inside another chain."""
    out, taken = [], -1
    for start in sorted(mem):
        if start < taken: continue
        w0 = mem[start]
        if (w0 & 0xffff) not in VALID or not 2 <= w0 >> 16 <= 0x200: continue
        steps, at = [], start
        while True:
            w = mem.get(at)
            if w is None: steps = None; break
            n, op = w >> 16, w & 0xffff
            if op not in VALID or not 1 <= n <= 0x200: steps = None; break
            a = [mem.get(at + 4 * k) for k in range(1, n)]
            if None in a: steps = None; break
            steps.append((op, a)); at += 4 * n
            if op == 0x16: break
        if steps and len(steps) >= MIN_STEPS and not check(steps) and any(regs(r) for r, _ in writes(steps)):
            out.append((start, steps)); taken = at
    return out

def _memory_register(r):
    return r >> 12 in (0x10f, 0x9a0, 0x132)

def from_trace(lines, gap=0.001, settle=0.02):
    """Scripts that the CPU writes to a mapped window (write-combined order does not matter). Writes are grouped by pauses longer than
    `gap` seconds; a group is added to the memory seen before, and the chains it writes or changes are reported. Within `settle`
    seconds a later chain replaces a half-written one: one that is the unchanged tail of the later chain (stock can write the tail
    first), or that older words complete. A script that one group writes whole is else always reported. One that older words complete
    is reported with a mark: its name ends in `+oldN`, N = words older than `settle`: the CPU rewrote only a part, or the trace
    lost writes."""
    out, mem, when, fresh, changed, last, first = [], {}, {}, set(), set(), None, None
    def flush():
        if not fresh: return
        lo, hi = min(fresh), max(fresh)
        # a script lies in one run of addresses near the fresh words; older words complete it
        near = {a: v for a, v in mem.items() if lo - 0x1000 <= a <= hi + 0x1000}
        for at, steps in _chains(near, _memory_register):
            size = 4 * len(encode(steps)); words = range(at, at + size, 4)
            whole = fresh.issuperset(words)
            if whole or not changed.isdisjoint(words):
                out.append((first, at, size, steps, whole, sum(when[a] < first - settle for a in words)))
    for line in lines:
        f = line.split()
        if len(f) < 6 or f[0] != "W" or not f[1].isdigit(): continue
        width, t, addr, val = int(f[1]), float(f[2]), int(f[4], 16), int(f[5], 16)
        if width not in (4, 8): continue
        if last is not None and t - last > gap:
            flush(); fresh.clear(); changed.clear(); first = None
        first = t if first is None else first; last = t
        for k in range(width // 4):
            a, v = addr + 4 * k, val >> 32 * k & 0xffffffff
            if mem.get(a) != v: changed.add(a)
            mem[a] = v; when[a] = t; fresh.add(a)
    flush()
    def half(at, size, steps, whole, b, n, later):
        if whole: return b < at and at + size == b + n and later[-len(steps):] == steps
        return b < at + size and at < b + n
    return [("t%.6f@0x%x%s" % (t, at, "+old%d" % old if old else ""), steps) for i, (t, at, size, steps, whole, old) in enumerate(out)
            if not any(u - t < settle and half(at, size, steps, whole, b, n, later) for u, b, n, later, *_ in out[i + 1:])]

def from_listing(text):
    """`nvx-trace pmu --script` output."""
    out, cur = [], None
    def close():
        if cur and len(cur[1]) >= MIN_STEPS: out.append((cur[0], cur[1]))
    for line in text.splitlines():
        m = re.search(r"@(\d+) cmd q\d+ unit 0x02", line)
        if m: close(); cur = ("@" + m[1], []); continue
        if cur is None: continue
        m = re.match(r"\s+\[0x([0-9a-f]+)\]=0x([0-9a-f]+)$", line)
        if m: cur[1].append((0x21, [int(m[1], 16), int(m[2], 16)])); continue
        m = re.match(r"\s+delay\((\d+)\)$", line)
        if m: cur[1].append((0x2e, [int(m[1])])); continue
        m = re.match(r"\s+op([0-9a-f]{2})\((.*)\)$", line)
        if m: cur[1].append((int(m[1], 16), [int(x, 0) for x in m[2].split(",") if x.strip()]))
    close()
    return out

def from_source(text):
    """Word arrays `NAME: [u32; N] = [ ... ]` that decode as scripts."""
    out = []
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    for m in re.finditer(r"(\w+)\s*:\s*&?(?:'static\s+)?\[u32(?:;[^\]]*)?\]\s*=\s*&?\[(.*?)\]\s*;", text, re.S):
        w = [int(x.replace("_", ""), 0) for x in re.findall(r"\b0x[0-9a-fA-F_]+|\b\d[\d_]*\b", m[2])]
        try: s = decode(w)
        except Refused: continue
        if len(s) >= MIN_STEPS and s[-1][0] == 0x16: out.append((m[1], s))
    return out

def from_json(d):
    out, d = [], d.get("scripts", d)
    for name, s in d.items():
        if not isinstance(s, list): continue            # a note beside the scripts
        if s and all(isinstance(x, (int, str)) for x in s):
            out.append((name, decode([x if isinstance(x, int) else int(x, 16) for x in s])))
        else:
            out.append((name, [(op if isinstance(op, int) else int(op, 16), list(a)) for op, a in s]))
    return out

def read(path):
    """[(name, steps)] of one source file."""
    with (gzip.open if path.endswith(".gz") else open)(path, "rt", errors="replace") as f:
        text = f.read()
    if text.lstrip().startswith("{"):
        try: out = from_json(json.loads(text))
        except (ValueError, TypeError, AttributeError) as x: raise Refused("%s: not the JSON form of a script list: %s" % (path, x))
    elif re.search(r"^[RW] [1248] \d+\.\d+ \d+ 0x", text, re.M):
        out = from_trace(text.splitlines())
    elif re.search(r"cmd q\d+ unit 0x02", text):
        out = from_listing(text)
    else:
        out = from_source(text)
    if not out:
        raise Refused("%s: no memory script found (see the list of sources in --help)" % path)
    return out

def pick(ref):
    path, _, name = ref.partition("#")
    rows = read(path)
    if name:
        hits = [r for r in rows if r[0] == name] or ([rows[int(name)]] if name.isdigit() and int(name) < len(rows) else [])
    else:
        hits = rows if len(rows) == 1 else []
    if len(hits) != 1:
        raise Refused("%s: name one script with #NAME or #INDEX: %s" % (ref, ", ".join(r[0] for r in rows)))
    return hits[0]


# ---------------------------------------------------------------- comparison

def joined(reg):
    """One name for the Maxwell broadcast block 0x10fxxx and the Pascal block 0x9a0xxx."""
    return "fb+%03x" % (reg & 0xfff) if reg is not None and reg >> 12 in (0x10f, 0x9a0) else "none" if reg is None else "%06x" % reg

def key(e):
    if e["do"] in ("write", "poll"): return e["do"], joined(e["register"])
    return e["do"], ""

def align(a, b):
    """Rows (mark, event of a, event of b): '=' in both in this order, '-' only in a, '+' only in b."""
    A, B = list(events(a)), list(events(b))
    out = []
    for tag, i, j, k, l in difflib.SequenceMatcher(None, [key(e) for e in A], [key(e) for e in B], autojunk=False).get_opcodes():
        if tag == "equal": out += [("=", x, y) for x, y in zip(A[i:j], B[k:l])]
        else: out += [("-", x, None) for x in A[i:j]] + [("+", None, y) for y in B[k:l]]
    return out

def states(scripts):
    """Register changes over scripts in order. `before` is None until a script of the list wrote the register."""
    now, out = {}, []
    for name, steps in scripts:
        for r, v in writes(steps):
            old = now.get(r); now[r] = v
            out.append({"script": name, "register": r, "before": old, "after": v, "changed": None if old is None else old ^ v})
    return out

def label(steps, rom, strap, mhz):
    """(events, summary) with `derived` per write: equal, differs, transient (a later write of the script is compared) or
    None (memprog gives no word)."""
    import memprog
    p = memprog.build(rom, strap, mhz)
    rows = {int(x["address"], 16): (int(x["mask"], 16), int(x["value"], 16), x["from"]) for x in p["registers"]}
    ev = list(events(steps)); last = {}
    for e in ev:
        if e["do"] == "write": last[e["register"]] = e
    count = {"equal": 0, "differs": 0, "not_derived": 0}
    for r, e in last.items():
        if r not in rows: count["not_derived"] += 1; continue
        m, v, why = rows[r]
        e["derived"] = "equal" if e["value"] & m == v else "differs"
        e["mask"], e["expected"], e["from"] = m, v, why
        count[e["derived"]] += 1
    for e in ev:
        if e["do"] == "write" and e["register"] in rows and "derived" not in e: e["derived"] = "transient"
    count["derived_but_absent"] = ["0x%06x" % r for r in rows if r not in last]
    return ev, count


# ---------------------------------------------------------------- stock interpreter, offline

# GP10x PMU image 0x114f698. IMEM and DMEM addresses read in that image only; another image is refused.
PMU = {"chip": "GP104", "image": "0x114f698", "sha256": "2980c0ee", "handler": 0x129da, "script": 0x9c00, "trap": (0x22a8, 0x10a250),
       "stubs": {0x1e5f: 0, 0x1e51: 0, 0xeb1: 0, 0x28c4: None}, "limit": 0x700,
       "exits": {0x1290d: "a step has too few words", 0x12a6a: "function number", 0x129b1: "script or result copy",
                 0x12982: "script refused: no end step, bad length, unknown opcode, jump target, or a result slot outside the buffer",
                 0x26c3: "write to the trapped register 0x10a250"}}

@functools.lru_cache(maxsize=1)
def _pmu():
    import falcon_call
    loaded = falcon_call.load(PMU["chip"], PMU["image"])
    if not loaded["identity"]["sha256"].startswith(PMU["sha256"]):
        raise Refused("the PMU image is not the one whose addresses are known")
    return loaded

def execute(steps, out_bytes=None, poll=None, budget=2000000):
    """Run a script on the handler of the stock GP10x PMU image. Register reads are answered from the script's own polls unless
    `poll` gives one value. Writes are listed, not modelled."""
    import falcon_call as fc
    loaded = _pmu()
    words = encode(steps); size = 4 * len(words)
    if size > PMU["limit"]:
        raise Refused("script of %d bytes; the buffer holds %d" % (size, PMU["limit"]))
    out_bytes = result_bytes(steps) if out_bytes is None else out_bytes
    log = []

    class Forever(list):
        def __init__(self, f): super().__init__(); self.f = f
        def pop(self, _=0): return self.f()
        def __len__(self): return 1
        def __iter__(self): return iter(())

    class Pmu(fc.CallFalcon):
        clock, stopped = 0, False
        def tick(self): self.clock += 1000; return self.clock
        def read(self, addr, width, pc):
            if addr >> 24 != 0x14 or width != 32: return super().read(addr, width, pc)
            reg = addr & 0xffffff
            v = 0x132000a1 if reg == 0 else poll if poll is not None else 0
            if poll is None and reg in answers:         # the script's polls of this register, one after another
                v = answers[reg].pop(0) if len(answers[reg]) > 1 else answers[reg][0]
            log.append(("read", reg, v)); return v
        def write(self, addr, width, value, pc):
            if addr >> 24 != 0x14 or width != 32: return super().write(addr, width, value, pc)
            log.append(("write", addr & 0xffffff, value & 0xffffffff))
            if addr & 0xffffff == 0x10a7e4: self.stopped = False
        def _step(self, pc, asm):
            if asm.startswith(("iowr ", "iowrs ")):
                r = [int(x) for x in re.findall(r"\$r(\d+)", asm)]
                if len(r) == 2 and self.regs[r[0]] == 0x7e0: self.stopped = True
            super()._step(pc, asm)

    answers = {}
    for e in events(steps, False):
        if e["do"] == "poll" and e["register"] is not None: answers.setdefault(e["register"], []).append((e["value"] or 0) & e["mask"])
    polled = set(answers)
    cpu = Pmu(loaded["rows"], loaded["dmem"], stubs=PMU["stubs"])
    for port, f in ((0x2c, cpu.tick), (0x30, lambda: 0), (0x7c4, lambda: 4 if cpu.stopped else 0)): cpu.io[port] = Forever(f)
    msg, queue, rpc_at = 0x20000, 0x21000, 0x30000
    rpc = bytearray(0x20); rpc[0], rpc[1] = 1, 2; struct.pack_into("<II", rpc, 0x18, size, out_bytes)
    le = lambda v: struct.pack("<I", v)
    for at, data in ((msg, bytes(16)), (msg + 4, le(queue)), (queue - 8, le(0) + le(0x40)), (queue + 8, le(rpc_at - 0x500)), (rpc_at, rpc),
                     (PMU["script"], b"".join(map(le, words))), (PMU["trap"][0], le(PMU["trap"][1]))): cpu.supply(at, bytes(data))
    cpu.undefined = set(range(16)) - {10}; cpu.regs[10] = msg; cpu.sp = fc.STACK_TOP - 4
    fc.Falcon.write(cpu, cpu.sp, 32, fc.RETURN_TO, PMU["handler"])
    done = cpu.run(start=PMU["handler"], budget=budget)
    pc = cpu.trace["pcs"][-1] if cpu.trace["pcs"] else None
    ok = cpu.pc == fc.RETURN_TO
    want = writes(steps, False); got = [(r, v) for k, r, v in log if k == "write" and r != 0x10a7e4]
    pos = 0                                     # the script's writes, in order, among the writes of the handler
    for x in got:
        if pos < len(want) and x == want[pos]: pos += 1
    return {"evidence": "[E] offline execution of the stock GP10x handler; register, timer and ready values are invented, and nothing "
                        "is said about training or the memory clock",
            "image": loaded["identity"], "script_bytes": size, "result_bytes": out_bytes, "accepted": ok,
            "outcome": "returned" if ok else cpu.outcome or done["reason"], "pc": None if pc is None else "0x%x" % pc,
            "reason": None if ok else PMU["exits"].get(pc, done["reason"]),
            "script_writes": len(want), "script_writes_done_in_order": pos, "register_reads": sum(k == "read" for k, *_ in log),
            "polls": sum(e["do"] == "poll" for e in events(steps, False)), "poll_reads": sum(k == "read" and r in polled for k, r, _ in log),
            "steps": len(cpu.trace["pcs"])}


# ---------------------------------------------------------------- command

def line(e):
    if e is None: return ""
    if e["do"] == "write": return "[%06x] = %08x" % (e["register"], e["value"])
    if e["do"] == "poll": return "poll %s & %08x == %08x, %d ns" % ("?" if e["register"] is None else "[%06x]" % e["register"], e["mask"], e["value"] or 0, e["timeout_ns"])
    if e["do"] == "delay": return "delay %d ns" % e["ns"]
    return e["do"] + ("" if "args" not in e else " " + " ".join("%x" % x for x in e["args"]))

def main(argv=None):
    ap = argparse.ArgumentParser(prog="vbios-lab memseq", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("list", "show", "state", "diff", "run")); ap.add_argument("source", nargs="+")
    ap.add_argument("--json", action="store_true"); ap.add_argument("--values", action="store_true")
    ap.add_argument("--rom"); ap.add_argument("--strap", type=lambda x: int(x, 0)); ap.add_argument("--mhz", type=lambda x: int(x, 0))
    ap.add_argument("--out", type=lambda x: int(x, 0)); ap.add_argument("--poll", type=lambda x: int(x, 0))
    a = ap.parse_args(argv)
    say = lambda data, text: print(json.dumps(data, indent=1)) if a.json else print("\n".join(text))
    try:
        if a.command != "state" and len(a.source) != (2 if a.command == "diff" else 1):
            raise Refused("%s takes %d source(s)" % (a.command, 2 if a.command == "diff" else 1))
        if a.command == "list":
            rows = [{"index": i, "name": n, "steps": len(s), "writes": len(writes(s, False)), "script_bytes": 4 * len(encode(s)),
                     "result_bytes": result_bytes(s), "problems": check(s)} for i, (n, s) in enumerate(read(a.source[0]))]
            say(rows, ["%(index)3d  %(name)-34s %(steps)3d steps %(writes)3d writes %(script_bytes)4d bytes, result buffer %(result_bytes)d" % r
                       + "".join("\n       " + p for p in r["problems"]) for r in rows])
        elif a.command == "show":
            name, s = pick(a.source[0]); count = None
            if a.rom:
                if a.strap is None or a.mhz is None: raise Refused("--rom needs --strap and --mhz")
                ev, count = label(s, a.rom, a.strap, a.mhz)
            else: ev = list(events(s))
            text = [name] + ["%3d  %-42s%s" % (e["step"], line(e), {"equal": "derived: %s" % e.get("from"), "transient": "derived register, value replaced later"}.get(e.get("derived"),
                    "DIFFERS: expected %08x & %08x" % (e.get("expected", 0), e.get("mask", 0)) if e.get("derived") else "")) for e in ev]
            say({"name": name, "events": ev, "summary": count}, text + ([str(count)] if count else []))
        elif a.command == "state":
            rows = states([pick(x) for x in a.source])
            say(rows, ["%-12s [%06x] %s -> %08x%s" % (r["script"][:12], r["register"], "????????" if r["before"] is None else "%08x" % r["before"],
                       r["after"], "" if not r["changed"] else "  changed bits %08x" % r["changed"]) for r in rows])
        elif a.command == "diff":
            (n1, s1), (n2, s2) = map(pick, a.source); rows = align(s1, s2)
            same = sum(m == "=" for m, *_ in rows)
            text = ["- %s\n+ %s" % (n1, n2)]
            for m, x, y in rows:
                e = x or y; d, k = key(e)
                text.append("%s %-14s %s" % (m, d + " " + k if k else line(e) if m != "=" or d != "delay" else "delay %s / %s ns" % (x["ns"], y["ns"]),
                            "" if not a.values or d not in ("write", "poll") else " / ".join(line(z).split("] ", 1)[-1] if z else "none" for z in (x, y))))
            say({"a": n1, "b": n2, "same_order": same, "rows": [{"mark": m, "a": x, "b": y} for m, x, y in rows]},
                text + ["%d steps in the same order, %d only in the first, %d only in the second" % (same, sum(m == "-" for m, *_ in rows), sum(m == "+" for m, *_ in rows))])
        else:
            name, s = pick(a.source[0]); r = execute(s, a.out, a.poll)
            say(dict(r, name=name), ["%s: %s" % (k, v) for k, v in dict(r, name=name).items()])
            return 0 if r["accepted"] else 3
    except (Refused, OSError) as x:
        print("refused: %s" % x, file=sys.stderr); return 1
    return 0

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
