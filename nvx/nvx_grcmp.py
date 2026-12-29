#!/usr/bin/env python3
"""nvx-grcmp: run the graphics setup code of a nvdriver branch on this computer and compare its register writes with stock.

  nvx-grcmp REPO REF HARNESS [--fw FILE] [--set REG=VALUE] [--stock N-M] [--all] [--json FILE]

The code of the branch runs unchanged: a harness (data/grcmp/NAME.rs) says what to call. Its first lines are directives:
  //! chip: GM107              the stock sequence (data/CHIP-graphics-writes.tsv) and the trace to compare with
  //! item: FILE NAME ...      kernel code to copy from the branch, word for word: functions, types, constants
  //! reply: REG V V ...       what the register answers after each write to it (hex): the graphics firmware does not run
  //! set: REG VALUE           a register value that the trace does not have
  //! list: N-M                give the harness these rows of the stock sequence as Card::list (stock's register list)
  /*FILE path*/ , /*FROM path NAME ...*/   in the text: a whole file of the branch, or items of it, at this place
  //! rows: N-M                the part of the stock sequence that this code should make (default: all)
A register read gets the value that the card had just before stock started this setup, then what the code wrote, with the
bits that hold and the answers that the trace shows. A read without a value stops nothing, but the report names it.

Proof that it sees differences: #2482 gives the 336 of 400 registers that were counted by hand; in #645 one changed value and one
dropped write show up as exactly these two.
A value `*` in the stock sequence is a word of NVIDIA's graphics microcode that was taken out of this list: such a write counts as equal.
Example: nvx-grcmp REPO COMMIT gm107-golden --fw gm20x.fw (README.md says how nvdriver makes that file)
         nvx-grcmp REPO COMMIT gp106 (needs the Tesla P40 trace)
"""
import argparse, bisect, collections, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nvx_exec  # noqa: E402

TRACES = {"GM107": nvx_exec.fw.nvx_where.GM107, "GP102": nvx_exec.fw.nvx_where.P40_TRACE}
GRAPHICS = range(0x400000, 0x600000)
PRELUDE = """
use std::{cell::RefCell, collections::BTreeMap};
#[derive(Default)]
pub struct Card { value: BTreeMap<u32, u32>, holds: BTreeMap<u32, u32>, answer: BTreeMap<(u32, u32), u32>, reply: BTreeMap<u32, Vec<u32>>, now: BTreeMap<u32, u32>, pub list: Vec<u8> }
impl Card {
    pub fn load() -> Self {
        let mut c = Card::default();
        for line in std::fs::read_to_string(std::env::args().nth(1).unwrap()).unwrap().lines() {
            let mut w = line.split(' '); let kind = w.next().unwrap();
            let n: Vec<u32> = w.map(|x| u32::from_str_radix(x, 16).unwrap()).collect();
            match kind { "v" => { c.value.insert(n[0], n[1]); } "h" => { c.holds.insert(n[0], n[1]); }
                "a" => { c.answer.insert((n[0], n[1]), n[2]); } "l" => for x in n { c.list.extend(x.to_le_bytes()); }, _ => { c.reply.insert(n[0], n[1..].iter().rev().copied().collect()); } }
        }
        c
    }
    pub fn get(&mut self, reg: u32) -> u32 {
        if let Some(v) = self.now.get(&reg).or(self.value.get(&reg)) { return *v; }
        println!("N {reg:x} 0"); 0
    }
    pub fn put(&mut self, reg: u32, value: u32) {
        println!("W {reg:x} {value:x}");
        if let Some(list) = self.reply.get_mut(&reg) { let v = list.pop().unwrap_or(0); println!("F {reg:x} {v:x}"); self.now.insert(reg, v); return; }
        let holds = self.holds.get(&reg).copied().unwrap_or(u32::MAX);
        let v = self.answer.get(&(reg, value)).copied().unwrap_or(value & holds | self.value.get(&reg).copied().unwrap_or(0) & !holds);
        self.value.insert(reg, v);
    }
}
"""


class Problem(Exception):
    pass


def git(repo, *args, **kw):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, **kw)
    if r.returncode:
        raise Problem(r.stderr.decode(errors="replace").strip())
    return r.stdout


def item(source, name):
    """The top-level Rust items with this name (function, type, constant, and every impl of the type), with their attributes."""
    lines, found = source.splitlines(), []
    head = re.compile(rf"(pub(\([a-z]+\))? )?((const |unsafe )*fn|const|static|struct|enum|impl(<[^>{{]*>)?( [\w:]+ for)?) {re.escape(name)}\b")
    for i, line in enumerate(lines):
        if head.match(line):
            first = i
            while first and lines[first - 1].startswith(("#[", "///")):
                first -= 1
            # the item ends at its first line that closes it at column 0, or on the line itself
            last = i if line.rstrip().endswith((";", "}")) else next(
                (j for j in range(i + 1, len(lines)) if lines[j].startswith(("}", "];", ");"))), None)
            if last is None:
                raise Problem(f"no end of {name}")
            found.append("\n".join(lines[first:last + 1]))
    if not found:
        raise Problem(f"the branch has no top-level item {name}")
    return "\n".join(found)


def directives(text):
    out = collections.defaultdict(list)
    for line in text.splitlines():
        if m := re.match(r"//! (chip|item|reply|set|list|rows): (.*)", line):
            out[m[1]].append(m[2].split())
    return out


def program(repo, sha, harness, wanted):
    """The built harness with the code of this commit. Kept by content; the source tree and the build are deleted."""
    text = harness.read_text()
    key = hashlib.sha256("\0".join([sha, text, PRELUDE]).encode()).hexdigest()[:24]
    store = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "nvx/grcmp"
    path = store / key
    if path.is_file():
        return path
    items = "\n".join(item(git(repo, "show", f"{sha}:{file}").decode(), name) for file, *names in wanted["item"] for name in names)
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store) as d:
        subprocess.run(["tar", "-x", "-C", d], input=git(repo, "archive", sha), check=True)
        example = Path(d, "src/nvidia/examples/nvx_grcmp_host.rs")
        example.parent.mkdir(exist_ok=True)
        show = lambda file: git(repo, "show", f"{sha}:{file}").decode()
        text = re.sub(r"/\*FILE (\S+)\*/", lambda m: show(m[1]), text.replace("/*ITEMS*/", items))
        text = re.sub(r"/\*FROM (\S+) ([\w ]+)\*/", lambda m: "\n".join(item(show(m[1]), name) for name in m[2].split()), text)
        example.write_text("#![allow(unused, unsafe_op_in_unsafe_fn, clippy::all)]\n" + text + PRELUDE)
        r = subprocess.run(["cargo", "build", "-q", "-p", "nv-rs-core", "--example", "nvx_grcmp_host"], cwd=d, capture_output=True, text=True,
                           env={**os.environ, "CARGO_TARGET_DIR": d + "/target", "CARGO_PROFILE_DEV_DEBUG": "none"})
        if r.returncode:
            raise Problem("the code of the branch does not build in this harness, so nothing was compared:\n" + r.stderr[-3000:])
        shutil.copy(Path(d, "target/debug/examples/nvx_grcmp_host"), path)
    return path


def stock_rows(chip):
    path = HERE / f"data/{chip.lower()}-graphics-writes.tsv"
    if not path.is_file():
        raise Problem(f"no stock sequence of {chip}")
    return [(int(r[2], 16), None if r[3] == "*" else int(r[3], 16), r[4]) for r in (l.split("\t") for l in path.read_text().splitlines()) if r[0][0] != "#"]


def card_before(rows, first):
    """({register: value before the setup}, holds, answers) of the trace; `first` is the start of stock's graphics writes."""
    rows, seen, start = list(rows), [], None
    for i, (write, off, value) in enumerate(rows):
        if write and off in GRAPHICS:
            seen = (seen + [(off, value, i)])[-len(first):]
            if [x[:2] for x in seen] == first:
                start = seen[0][2]
                break
    if start is None:
        raise Problem("the trace does not have the start of the stock sequence")
    holds, answers, _later, _start = nvx_exec.register_behaviour(rows)
    value, later = {}, {}
    for i, (write, off, v) in enumerate(rows):
        if i < start:
            value[off] = (answers.get(off, {}).get(v) or [[0, v & holds.get(off, 0xffffffff) | value.get(off, 0) & ~holds.get(off, 0xffffffff)]])[0][1] if write else v
        elif off not in value and off not in later:
            later[off] = None if write else v  # written before it was read: unknown before the setup
    return value, {o: v for o, v in later.items() if v is not None}, holds, answers


def longest_rising(numbers):
    """Indexes of a longest rising subsequence."""
    tails, at, back = [], [], []
    for i, n in enumerate(numbers):
        k = bisect.bisect_left(tails, n)
        back.append(at[k - 1] if k else None)
        tails[k:k + 1], at[k:k + 1] = [n], [i]
    keep, i = set(), at[-1] if at else None
    while i is not None:
        keep.add(i)
        i = back[i]
    return keep


def compare(mine, stock):
    """mine: [(register, value)], stock: [(register, value, function)] -> the differences by register."""
    a, b, function = collections.OrderedDict(), collections.OrderedDict(), {}
    for reg, value in mine:
        a.setdefault(reg, []).append(value)
    for reg, value, who in stock:
        b.setdefault(reg, []).append(value)
        function[reg] = who
    for reg, row in b.items():                      # `*`: what the branch wrote there, or 0
        mine_there = a.get(reg, [])
        b[reg] = [v if v is not None else mine_there[i] if i < len(mine_there) else 0 for i, v in enumerate(row)]
    common = [r for r in a if r in b]
    last_mine, last_stock = ({r: i for i, (r, *_x) in enumerate(rows)} for rows in (mine, stock))
    order = sorted(common, key=last_mine.get)
    kept = longest_rising([last_stock[r] for r in order])
    return {"registers": len(a), "same": [r for r in common if a[r] == b[r]],
            "same_end": [r for r in common if a[r] != b[r] and a[r][-1] == b[r][-1]],
            "other": [r for r in common if a[r][-1] != b[r][-1]], "extra": [r for r in a if r not in b],
            "missing": [r for r in b if r not in a], "order": [r for i, r in enumerate(order) if i not in kept],
            "mine": a, "stock": b, "function": function}


def place(reg):
    if 0x500000 <= reg < 0x540000:
        at = reg & 0x7fff
        return f"GPC+{at:04x}" if at < 0x4000 else f"TPC+{at % 0x800:03x}"
    return f"{reg:06x}"


def groups(registers, words):
    """Registers with the same place in their unit and the same words, on one line."""
    out = collections.OrderedDict()
    for reg in registers:
        out.setdefault((place(reg), words(reg)), []).append(reg)
    return [f"{where}{f' (x{len(regs)})' if len(regs) > 1 else ''}  {text}".rstrip() for (where, text), regs in out.items()]


def values(seq):
    text = " ".join(f"{v:x}" for v in seq[:4])
    return text if len(seq) <= 4 else f"{text} ... {seq[-1]:x} ({len(seq)} writes)"


def report(result, limit):
    a, b, who = result["mine"], result["stock"], result["function"]
    n = result["registers"]
    print(f"{n} registers written by the branch: {len(result['same'])} with stock's values in stock's order of values, "
          f"{len(result['same_end'])} more end with stock's value, {len(result['other'])} end with another value, {len(result['extra'])} not written by stock")

    def show(title, lines):
        if lines:
            print(f"\n{title}")
            print("\n".join("  " + x for x in lines[:limit]))
            if lines[limit:]:
                print(f"  {len(lines) - limit} more lines (--all)")
    show("Other last value:", groups(result["other"], lambda r: f"branch {values(a[r])} | stock {values(b[r])}  {who[r]}"))
    show("Same last value, other writes before it:", groups(result["same_end"], lambda r: f"branch {values(a[r])} | stock {values(b[r])}  {who[r]}"))
    show("Written by the branch, not by stock:", groups(result["extra"], lambda r: values(a[r])))
    by = collections.OrderedDict()
    for r in result["missing"]:
        by.setdefault(who[r], []).append(r)
    show(f"Written by stock, not by the branch ({len(result['missing'])} registers), by stock function:", [
        f"{f}: {len(rs)} registers, {sum(len(b[r]) for r in rs)} writes: " + ", ".join(f"{place(r)}={values(b[r])}" for r in rs[:None if limit > 1000 else 6])
        + ("" if limit > 1000 or len(rs) <= 6 else ", ...") for f, rs in by.items()])
    show("Written at another place in the order (compared with the longest common order of last writes):", groups(result["order"], lambda r: who[r]))


def main(argv=None):
    p = argparse.ArgumentParser(prog="nvx-grcmp", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("repo"), p.add_argument("ref"), p.add_argument("harness", help="name in data/grcmp, or a file")
    p.add_argument("--fw", default="", help="firmware file for the code, for example gm20x.fw made by the branch")
    p.add_argument("--set", action="append", default=[], metavar="REG=VALUE", help="hexadecimal")
    p.add_argument("--stock", metavar="N-M", help="only these rows of the stock sequence")
    p.add_argument("--all", action="store_true"), p.add_argument("--json", metavar="FILE")
    ns = p.parse_args(argv)
    harness = Path(ns.harness) if ns.harness.endswith(".rs") else HERE / f"data/grcmp/{ns.harness}.rs"
    try:
        wanted = directives(harness.read_text())
        chip, sha = wanted["chip"][0][0], git(ns.repo, "rev-parse", "--verify", ns.ref + "^{commit}").decode().strip()
        stock = stock_rows(chip)
        setup = tuple(map(int, wanted["rows"][0][0].split("-"))) if wanted["rows"] else (1, len(stock))
        value, later, holds, answers = card_before(nvx_exec.trace_accesses(TRACES[chip]), [x[:2] for x in stock[setup[0] - 1:setup[0] + 3]])
        by_hand = {int(r, 16): int(v, 16) for r, v in [*wanted["set"], *(x.split("=") for x in ns.set)]}
        exe = program(ns.repo, sha, harness, wanted)
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as f:
            f.writelines(f"v {o:x} {v:x}\n" for o, v in {**later, **value, **by_hand}.items())
            f.writelines(f"h {o:x} {v:x}\n" for o, v in holds.items())
            f.writelines(f"a {o:x} {w:x} {rows[0][1]:x}\n" for o, table in answers.items() for w, rows in table.items())
            for low, high in (x[0].split("-") for x in wanted["list"]):
                f.writelines(f"l {r:x} {v or 0:x}\n" for r, v, _who in stock[int(low) - 1:int(high)])
            f.writelines("r " + " ".join(r) + "\n" for r in wanted["reply"])
            f.flush()
            run = subprocess.run([str(exe), f.name], capture_output=True, text=True, timeout=120, env={**os.environ, "NVX_FW": str(ns.fw)})
    except (Problem, OSError, IndexError, KeyError, subprocess.SubprocessError) as error:
        print(f"nvx-grcmp: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    if run.returncode:
        print(f"nvx-grcmp: the code stopped, so nothing was compared: {run.stderr.strip()[-600:]}", file=sys.stderr)
        return 2
    lines = [(k, int(a, 16), int(b, 16)) for k, a, b in (l.split() for l in run.stdout.splitlines())]
    writes = [(r, v) for k, r, v in lines if k == "W" and r in GRAPHICS]
    print(f"[E] code of {sha[:12]} run on this computer, not on hardware; registers from {TRACES[chip].name} ({chip}, one card).")
    print(f"Its result: {run.stderr.strip()[-300:] or 'none printed'}")
    if by_hand:
        print("set by hand: " + ", ".join(f"{r:06x}={v:x}" for r, v in by_hand.items()))
    if wanted["reply"]:
        print("firmware answers supplied by the harness: " + "; ".join(f"{r[0]}: {' '.join(r[1:])}" for r in wanted["reply"]))
    if wanted["list"]:
        print(f"register list given to the code: stock's rows {wanted['list'][0][0]}, not the list of the branch")
    if nothing := sorted({r for k, r, _v in lines if k == "N"}):
        print("READ WITHOUT A VALUE (0 given, results that use it are not evidence): " + ", ".join(f"{r:06x}" for r in nothing))
    low, high = map(int, ns.stock.split("-")) if ns.stock else setup
    print(f"{len(writes)} graphics writes; stock: rows {low}-{high} of its sequence. A missing write is a difference, not proof of a fault.")
    result = compare(writes, stock[low - 1:high])
    report(result, 10 ** 6 if ns.all else 40)
    if ns.json:
        Path(ns.json).write_text(json.dumps({"commit": sha, "chip": chip, "writes": writes, "without_value": nothing,
                                            **{k: result[k] for k in ("same", "same_end", "other", "extra", "missing", "order")}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
