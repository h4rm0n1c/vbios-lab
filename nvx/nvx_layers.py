"""Scoreboard: what is still unknown in the stock driver 580.178.04, layer by layer, and which unknown blocks the most others.

    nvx-layers [--index FILE] [--sweep FILE ...] [--save NOTE]     the table; --save adds a line to the history
    nvx-layers --history
    nvx-layers --next [N]                                          the unknowns that block the most others

"Known" is counted only where a file shows the evidence: a class that the index propagates or a run observed, a public name,
a call target that ran, a function that ran. Executed code is [E], offline; it is not a claim about hardware.
"""
import argparse, collections, json, os, re, sqlite3, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nvx_where  # noqa: E402
STATE = nvx_where.DEPS
LAYERS = Path(os.environ.get("NVX_LAYERS") or STATE / "layers")   # the sweeps and tables; setup.sh unpacks them there
HISTORY = LAYERS / "scoreboard.tsv"


def places(name):
    """Files of that name, the newest round first: this round's folder, the rounds before it, then the common folder. A round keeps only what it changed."""
    rounds = sorted((d for d in LAYERS.parent.glob("r[0-9]*") if d.is_dir() and int(d.name[1:]) <= int(LAYERS.name[1:])), key=lambda d: -int(d.name[1:])) if re.fullmatch(r"r\d+", LAYERS.name) else [LAYERS]
    return [p for p in dict.fromkeys(d / name for d in (LAYERS, *rounds, LAYERS.parent)) if p.is_file()]


def rows_of(path, columns=()):
    head, *rows = [l.split("\t") for l in path.read_text().splitlines() if l and l[0] != "#"]
    return [{c: r[head.index(c)] if head.index(c) < len(r) else "" for c in columns or head} for r in rows]


def table(name, *columns):
    """A worker's checked result: rows of a TSV with a header, or None when that layer has no file yet. What was compared by hand adds up over the rounds;
    of the other tables the newest one counts. "readers" of a row is 2 when a second
    reader agreed (second-read.tsv) or the row was corrected after that reading; a row that is in dispute has no confidence and does not count."""
    paths = places(name)
    if not paths:
        return None
    if name not in ("checked.tsv", "checked-objects.tsv"):
        rows = rows_of(paths[0], columns)
        return rows + (table("checked.tsv") or [] if name == "meaning.tsv" else [])          # bodies compared by hand
    out, key = {}, "function" if name == "checked.tsv" else "at"
    for path in reversed(paths):
        out.update({r[key]: r for r in rows_of(path)})
    second = {r[key]: (r.get("result") or r.get("verdict", "")).lower() for path in reversed(places("second-read.tsv" if key == "function" else "second-read-objects.tsv"))
              for r in rows_of(path)}
    for f, r in out.items():
        good = second.get(f) in ("agree", "confirmed") or f in second and "corrected after the second read" in r["evidence"]
        out[f] = {**r, "readers": "2" if good else "1", **({} if good or f not in second else {"confidence": "not confirmed"})}
    return [{c: r.get(c, "") for c in columns} if columns else r for r in out.values()]


class Board:
    def __init__(self, index, sweeps):
        if not Path(index).is_file():
            sys.exit(f"no index {index}: README.md, \"The index\", says how to build it")
        self.db = sqlite3.connect(f"file:{index}?mode=ro", uri=True)
        self.have = {n for n, in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.sweeps = [json.loads(Path(p).read_text()) for p in sweeps]

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()[0]

    def set(self, sql):
        return {r[0] if len(r) == 1 else r for r in self.db.execute(sql)}

    def matched(self):
        """{function: name} of nvx_match.py whose name is proven."""
        return {r["function"]: r["name"] for t in ("slot-names.tsv", "stock-names.tsv") for r in table(t) or [] if r["grade"] == "proven"}

    def purposes(self, readers=2):
        """{function: why it counts as known} by the rules of the two function rows of the board: a public name, or the whole body decoded and
        read by a second reader too (readers=1: also bodies that only one has read; they never count)."""
        out = {r["function"]: "whole body decoded" for r in table("meaning.tsv") or [] if r["confidence"] == "high" and int(r.get("readers", 2)) >= readers}
        out.update({r["function"]: "record" for r in table("records.tsv") or [] if not re.search(r"class_[0-9a-f]{6}|RESERVED_|\?", r["name"])})
        out.update({r["function"]: r["kind"] for r in table("meaning.tsv") or [] if r["confidence"] == "high" and r["kind"] in ("checked", "own name") and int(r.get("readers", 2)) >= readers})
        out.update({f: "public source: " + n for f, n in self.matched().items()})
        out.update({n: "control handler" for n in self.set("SELECT DISTINCT handler FROM control WHERE name IS NOT NULL AND name != ''")})
        return out

    def rows(self):
        """(layer, total, unknown, inferred, note): unknown counts everything that is not proven; inferred is the part of it that an inference explains."""
        q, out = self.one, []
        instructions = sqlite3.connect(f"file:{STATE / 'nv-instructions.sqlite'}?mode=ro", uri=True)
        functions = {n for n, in instructions.execute("SELECT name FROM func")}
        ran = set().union(*(s["ran"] for s in self.sweeps)) if self.sweeps else set()
        ran |= self.set("SELECT func FROM ran") if "ran" in self.have else set()
        late = set().union(*(s.get("inferred", {}).get("ran", ()) for s in self.sweeps)) if self.sweeps else set()
        out.append(("functions never executed", len(functions), len(functions - ran), len((late - ran) & functions), f"inferred = ran only with an inferred class or a made-up block; ran on {', '.join(s['chip'] for s in self.sweeps) or 'none'}"))
        named = self.set("SELECT DISTINCT handler FROM control WHERE name IS NOT NULL AND name != ''")
        meaning = [r for r in table("meaning.tsv") or [] if r["function"] in functions and r.get("readers", "2") == "2"]
        role = {r["function"] for r in meaning if r["confidence"] == "high" and r["kind"] in ("checked", "own name")} | (named & functions)
        whole = {r["function"] for r in meaning if r["confidence"] == "high"} - role
        names = set(self.matched()) & functions                     # nvx_match.py: the same function in the public source
        names -= {r["function"] for r in table("meaning.tsv") or [] if r["kind"] in ("checked", "own name")} | named
        rows = [r for r in table("records.tsv") or [] if r["function"] in functions]          # what the class records and RPC headers of the file say
        public = {r["function"] for r in rows if not re.search(r"class_[0-9a-f]{6}|RESERVED_|\?", r["name"])} - role
        out.append(("functions without a named purpose", len(functions), len(functions - role - public - names), len({r["function"] for t in ("slot-names.tsv", "stock-names.tsv") for r in table(t) or [] if r["grade"] == "inferred"} & functions - role - public - names), f"{len(names - role - public)} by the public source; {len(named & functions)} by a public control name, {len(role - named)} by their own name string or a check by hand"
                    + (f", {len(public)} by class records and RPC numbers; {len({r['function'] for r in rows} - role - public)} more only with a class or message without a public name" if rows else "")))
        role, whole = role | public | names, whole - public - names
        out.append(("... and whose behaviour is not decoded", len(functions), len(functions - role - whole), len({r["function"] for r in meaning if r["confidence"] != "high"} - role - whole),
                    f"{len(whole)} with the whole body decoded (stubs, thunks, accessors, traps, wrappers of known functions); inferred = proposals"))
        seen = self.set("SELECT DISTINCT at FROM seen") if "seen" in self.have else set()
        total = q("SELECT count(*) FROM access")
        unknown = self.set("SELECT at FROM access WHERE class IS NULL")
        guess = self.set("SELECT at FROM guess_at") if "guess_at" in self.have else set()     # rests on an inferred class
        # sure = 0: some call sites pass an object of unknown class, or the class rests on an inferred one
        untyped = unknown | (self.set("SELECT at FROM access WHERE sure = 0") | guess & self.set("SELECT at FROM access"))
        out.append(("memory accesses on an unknown object", total, len(untyped - seen), len(untyped - unknown - seen), f"{len(untyped & seen)} proven only by execution"))
        not_guess = " AND sure = 1" + (" AND at NOT IN (SELECT at FROM guess_at)" if guess else "")
        classes = self.set(f"SELECT DISTINCT class FROM access WHERE class IS NOT NULL{not_guess}")
        classes |= self.set("SELECT DISTINCT class FROM seen") if seen else set()
        classes = {c.partition("@")[0].removeprefix("ctrl:") for c in classes if c and not c.startswith("static:")}
        blind = {c for c in classes if c.startswith(("class_", "block_")) or ">" in c}
        out.append(("classes without a public name", len(classes), len(blind), 0, f"{sum(c.startswith('class_') for c in blind)} with a class record, the rest are blocks that a field leads to"))
        fields = self.set(f"SELECT DISTINCT class, off FROM access WHERE class IS NOT NULL{not_guess}")
        fields |= self.set("SELECT DISTINCT class, off FROM seen") if seen else set()
        fields = {(c.removeprefix("ctrl:"), o) for c, o in fields if not c.startswith("static:")}
        known = {(r["object"], int(r["offset"], 16)) for r in json.loads((nvx_where.VBIOSLAB / "vbioslab/stock_fields.json").read_text())}
        known |= self.set("SELECT 'OBJGPU', off FROM child")
        known |= {(c, o) for c, o in self.set("SELECT DISTINCT class, slot FROM hal") if c}
        role = {(c, o) for c, o in self.set("SELECT class, off FROM member")} if "member" in self.have else set()
        out.append(("fields without a name", len(fields), len(fields - known), 0, f"{len((fields - known) & role)} of them: the class that they point to is known"))
        calls = {r for r in self.db.execute("SELECT at, class IS NOT NULL, sure FROM icall")}
        hit = self.set("SELECT DISTINCT at FROM target") if "target" in self.have else set()
        out.append(("indirect calls without a target", len(calls), sum(not (typed and sure and at not in guess) and at not in hit for at, typed, sure in calls),
                    sum(bool(typed) and (not sure or at in guess) and at not in hit for at, typed, sure in calls), f"{len(hit)} with a target that ran"))
        registers = self.set("SELECT DISTINCT addr FROM regref") | {int(r, 16) for s in self.sweeps for r in s["registers"]}
        names = self.set("SELECT DISTINCT addr FROM regname") & registers
        proposed = {int(r["register"], 16) for r in table("register-names.tsv") or [] if r.get("checked") == "yes"} & registers
        out.append(("registers without a name", len(registers), len(registers - names - proposed), 0, f"{len(names)} by public headers, {len(proposed - names)} by our evidence"))
        vb = table("vbios-tables.tsv")
        out.append(("VBIOS tables not fully decoded", len(vb), sum(r["state"] != "decoded" for r in vb), 0, "of three images") if vb else ("VBIOS tables not fully decoded", 0, None, 0, "not counted yet"))
        fw = table("firmware-handlers.tsv")
        out.append(("PMU commands without a handler", len(fw), sum(not r["handler"] and "fixed status" not in r["evidence"] for r in fw), 0, f"{sum(bool(r['handler']) for r in fw)} with a handler, the others get a fixed status; the P40 sends {sum(r['sent_by_p40'] != '0' for r in fw)} of them") if fw else ("PMU commands without a handler", 0, None, 0, "not counted yet"))
        return out

    def next(self, n):
        kinds, total = collections.Counter(), collections.Counter()
        for s in self.sweeps:
            stopped = set(s["stopped"])
            for why, entries in s["stops"].items():
                total[why] += len(set(entries) & stopped)
                if m := re.match(r"null: (.*?)(?: arg| \+| _nv| in |$| \S+\+[0-9a-f]+)", why):
                    kinds[m[1]] += len(set(entries) & stopped)
        print("where the null pointers came from: " + ", ".join(f"{k} {n}" for k, n in kinds.most_common()))
        print("\nobjects that stop the most entries (offline runs):")
        for why, count in total.most_common(n):
            print(f"  {count:6} {why}")
        print("\nparameters and returns of unknown class that hide the most accesses:")
        roots, spread = collections.Counter(), collections.defaultdict(set)
        for func, base in self.db.execute("SELECT func, base FROM access WHERE class IS NULL"):
            root = (base or "?").strip("[").split("+")[0].split("]")[0].split("-")[0]
            key = root if root.startswith("R:") else f"{func} {root}"
            roots[key] += 1
            spread[key].add(func)
        for key, count in roots.most_common(n):
            print(f"  {count:6} {key} in {len(spread[key])} functions")
        print("\nregisters without a name that the most functions use:")
        users = collections.defaultdict(set)
        for s in self.sweeps:
            for reg, rows in s["registers"].items():
                users[int(reg, 16)] |= {r.split()[1] for r in rows if not r.endswith("?")}
        names = self.set("SELECT DISTINCT addr FROM regname") | {int(r["register"], 16) for r in table("register-names.tsv") or [] if r.get("checked") == "yes"}
        for reg, who in sorted(((r, w) for r, w in users.items() if r not in names), key=lambda rw: -len(rw[1]))[:n]:
            print(f"  {len(who):6} {reg:#08x}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index", default=str(STATE / "nv-receivers.sqlite"))
    ap.add_argument("--sweep", action="append")
    ap.add_argument("--save", metavar="NOTE")
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--next", type=int, nargs="?", const=12)
    ns = ap.parse_args()
    if ns.history:
        print(HISTORY.read_text() if HISTORY.is_file() else "no history yet")
        return 0
    board = Board(ns.index, ns.sweep if ns.sweep is not None else sorted(map(str, LAYERS.glob("sweep-*.json"))))
    if ns.next:
        board.next(ns.next)
        return 0
    rows = board.rows()
    print(f"{'only proven results count as known':<40} {'unknown':>9}    {'total':>9} {'inferred':>9}")
    for layer, total, unknown, inferred, note in rows:
        print(f"{layer:<40} {'-' if unknown is None else f'{unknown:,}':>9} of {total:>9,} {inferred:>9,}   {note}")
    if ns.save:
        fresh = not HISTORY.is_file()
        with HISTORY.open("a") as f:
            if fresh:
                f.write("when\tnote\t" + "\t".join(r[0] for r in rows) + "\n")
            f.write(time.strftime("%Y-%m-%d %H:%M") + f"\t{ns.save}\t" + "\t".join("-" if r[2] is None else str(r[2]) for r in rows) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
