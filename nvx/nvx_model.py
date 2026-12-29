#!/usr/bin/env python3
"""One model of stock's driver, its firmware, the registers, the VBIOS and nvdriver, with the evidence of every link.

    nvx-model build [IMPORTER ...]       make the model again, in deps/model-built: the importers whose sources changed (with a name: that one, always)
    nvx-model measure [--save NOTE]      what is reached, proven and unknown, for each image and kind of item; --save adds it to the history
    nvx-model joined                     which pieces are joined, and by how many links
    nvx-model show ITEM                  one item with all of its links
    nvx-model effects|causes ITEM [--depth N] [--rel REL,...] [--chip CHIP] [--proven]
    nvx-model path ITEM ITEM             the shortest chain of links between two items (--proven, --chip); it says when the chain is no cause and effect

NVX_MODEL=FOLDER reads another model than deps/model, for example the one that `build` made.
ITEM is an id (reg:0x002140, fn:stock:_nv028265rm) or a part of one. The format, the grades and the kinds of items: model/FORMAT.md.
An importer (model/*.py) translates one source into items and links and works nothing out. A link without a proof is refused.
"I" links are inference: they are shown as such and never make an item known.
"""
import argparse
import collections
import fcntl
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nvx_where  # noqa: E402
HOME = Path(os.environ.get("NVX_MODEL", nvx_where.DEPS / "model"))
BUILT = Path(os.environ.get("NVX_MODEL", nvx_where.DEPS / "model-built"))
GRADES = "DEOPI"
RANK = {g: i for i, g in enumerate("DPEOTBXI")}   # T, B and X come with the VBIOS map (nvx-vbios)
KINDS = {"fn", "img", "obj", "field", "dmem", "reg", "io", "bits", "vb", "irq", "ctrl", "cls", "mthd", "ioctl", "cmd", "msg", "slot", "icall", "rec"}
RELS = {"calls", "may_call", "reads", "writes", "polls", "sends", "handles", "raises", "fills", "slot_of", "points_to", "part_of", "starts", "logs", "same_as", "recorded"}
BACK = {"reads", "polls"}               # the value goes from dst to src
BOTH = {"same_as"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS node(id TEXT, kind TEXT, name TEXT, grade TEXT, attrs TEXT, importer TEXT, PRIMARY KEY(id, importer)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS link(src TEXT, rel TEXT, dst TEXT, grade TEXT, proof TEXT, chips TEXT, importer TEXT);
CREATE TABLE IF NOT EXISTS source(importer TEXT, file TEXT, sha TEXT, PRIMARY KEY(importer, file));
CREATE TABLE IF NOT EXISTS built(importer TEXT PRIMARY KEY, code TEXT, at TEXT, nodes INT, links INT, seconds REAL);
"""


class Emit:
    """What an importer gets. Every item needs a kind that the format knows; every link needs a grade and a proof."""
    def __init__(self, db, importer):
        self.db, self.importer, self.nodes, self.links, self.total = db, importer, {}, [], 0

    def node(self, id, name=None, grade=None, **attrs):
        kind = id.partition(":")[0]
        if kind not in KINDS or not id.partition(":")[2]:
            raise ValueError(f"{self.importer}: no such kind of item: {id!r}")
        if (name is None) != (grade is None) or grade and grade not in GRADES:
            raise ValueError(f"{self.importer}: {id}: a name needs a grade ({GRADES}) and a grade needs a name")
        old = self.nodes.get(id)
        if old:                             # said twice: the attributes add up, the first name stays
            name, grade = (old[2], old[3]) if old[2] else (name, grade)
            attrs = {**json.loads(old[4]), **attrs}
        self.nodes[id] = (id, kind, name, grade, json.dumps(attrs, sort_keys=True), self.importer)

    def link(self, src, rel, dst, grade, proof, chips=""):
        if rel not in RELS or grade not in GRADES or not proof:
            raise ValueError(f"{self.importer}: refused: {src} {rel} {dst} grade={grade!r} proof={proof!r}")
        for end in (src, dst):
            if end not in self.nodes:
                self.node(end)
        self.links.append((src, rel, dst, grade, proof, chips, self.importer))
        self.total += 1
        if len(self.links) >= 50000:
            self.flush()

    def flush(self):
        self.db.executemany("INSERT INTO link VALUES(?,?,?,?,?,?,?)", self.links)
        self.links.clear()

    def done(self):
        self.flush()
        self.db.executemany("INSERT INTO node VALUES(?,?,?,?,?,?)", self.nodes.values())


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def importers():
    out = {}
    for path in sorted((HERE / "model").glob("[a-z]*.py")):
        spec = importlib.util.spec_from_file_location("model_" + path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out[path.stem] = (path, module)
    return out


def open_db():
    path = HOME / "model.sqlite"
    if not path.is_file():
        sys.exit("no model yet: nvx-model build")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def open_copy():
    """(database, its file, the lock) for a build; the lock goes when the process ends."""
    BUILT.mkdir(parents=True, exist_ok=True)
    lock = os.open(BUILT / "lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX)
    new = BUILT / "model.new"
    new.unlink(missing_ok=True)
    os.close(os.open(new, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    if (BUILT / "model.sqlite").is_file():
        shutil.copyfile(BUILT / "model.sqlite", new)
    db = sqlite3.connect(new)
    db.executescript("PRAGMA journal_mode=MEMORY; PRAGMA synchronous=OFF;" + SCHEMA)
    return db, new, lock


def build(names):
    """Into a copy that takes the model's place at the end: a reader never sees half a model, and a failed importer leaves the old one."""
    all_ = importers()
    if wrong := set(names) - set(all_):
        sys.exit(f"no such importer: {', '.join(sorted(wrong))}; there are {', '.join(all_)}")
    (db, new, lock), bad = open_copy(), 0
    db.execute("DROP INDEX IF EXISTS link_src"), db.execute("DROP INDEX IF EXISTS link_dst")
    for gone in {n for n, in db.execute("SELECT importer FROM built")} - set(all_):
        for t in ("node", "link", "source", "built"):
            db.execute(f"DELETE FROM {t} WHERE importer=?", (gone,))
    for name, (path, module) in all_.items():
        files = [Path(p) for p in (module.SOURCES() if callable(module.SOURCES) else module.SOURCES)]
        if missing := [str(p) for p in files if not p.is_file()]:
            print(f"{name:<18} NOT BUILT: no file {', '.join(missing)}")
            bad = 1
            continue
        code, now = digest(path), {str(p): digest(p) for p in files}
        was = dict(db.execute("SELECT file, sha FROM source WHERE importer=?", (name,)))
        if name not in names and now == was and (code,) == db.execute("SELECT code FROM built WHERE importer=?", (name,)).fetchone():
            print(f"{name:<18} unchanged")
            continue
        start = time.time()
        db.commit()
        db.execute("SAVEPOINT one")
        try:
            for t in ("node", "link", "source", "built"):
                db.execute(f"DELETE FROM {t} WHERE importer=?", (name,))
            emit = Emit(db, name)
            module.facts(emit)
            emit.done()
            db.executemany("INSERT INTO source VALUES(?,?,?)", ((name, f, s) for f, s in now.items()))
            db.execute("INSERT INTO built VALUES(?,?,?,?,?,?)", (name, code, time.strftime("%Y-%m-%d %H:%M"), len(emit.nodes), emit.total, time.time() - start))
        except Exception as e:
            db.execute("ROLLBACK TO one")
            print(f"{name:<18} FAILED: {type(e).__name__}: {e}")
            bad = 1
        else:
            print(f"{name:<18} {len(emit.nodes):>9,} items {emit.total:>10,} links  {time.time() - start:.1f} s")
        db.execute("RELEASE one")
    db.execute("CREATE INDEX link_src ON link(src, rel)"), db.execute("CREATE INDEX link_dst ON link(dst, rel)")
    db.commit()
    db.execute("ANALYZE")
    db.commit()
    db.close()
    os.replace(new, BUILT / "model.sqlite")
    os.close(lock)
    print(f"made {BUILT}/model.sqlite; NVX_MODEL={BUILT} reads it")
    return bad


def find(db, text):
    if db.execute("SELECT 1 FROM node WHERE id=? LIMIT 1", (text,)).fetchone():
        return text
    hits = [i for i, in db.execute("SELECT DISTINCT id FROM node WHERE instr(id, ?) OR instr(name, ?) LIMIT 21", (text, text))]
    if len(hits) == 1:
        return hits[0]
    sys.exit(f"{'more than one item' if hits else 'no item'} for {text!r}" + "".join("\n  " + h for h in hits[:20]))


def label(db, id):
    names = [(n, g) for n, g in db.execute("SELECT name, grade FROM node WHERE id=? AND name IS NOT NULL", (id,))]
    names.sort(key=lambda ng: RANK.get(ng[1], 9))
    return id + (f"  ({names[0][0]} [{names[0][1]}])" if names else "")


def steps(db, id, way, rels=None, chip=None, proven=False):
    """(relation as it is stored, other item, grade, proof, chips) of every link that goes on from the item in that direction of effect."""
    for mine, other, stored in (("src", "dst", way == "effects"), ("dst", "src", way == "causes")):
        for rel, end, grade, proof, chips in db.execute(f"SELECT rel, {other}, grade, proof, chips FROM link WHERE {mine}=?", (id,)):
            if rels and rel not in rels or proven and grade == "I" or chip and chips and chip not in chips.split(","):
                continue
            if rel in BOTH or (rel not in BACK) == stored:
                yield rel if mine == "src" else "<-" + rel, end, grade, proof, chips


def walk(db, start, way, depth, limit=400, **how):
    seen, shown = {start}, 0
    print(label(db, start))
    stack = [(start, 0)]
    while stack:
        id, d = stack.pop()
        if d >= depth:
            continue
        for rel, end, grade, proof, chips in sorted(steps(db, id, way, **how)):
            shown += 1
            if shown > limit:
                print(f"... more than {limit} links: use --rel, --chip or a smaller --depth")
                return
            again = end in seen
            print("  " * (d + 1) + f"{rel} {label(db, end)}  {grade}{' ' + chips if chips else ''}: {proof}" + ("  (above)" if again else ""))
            if not again:
                seen.add(end)
                stack.append((end, d + 1))


HUB = 200


def is_hub(db, id):
    """A log, assert or lock function (or a word that hundreds of functions use) joins everything to everything: no chain goes on through it."""
    return db.execute("SELECT count(*) FROM (SELECT DISTINCT src FROM link WHERE dst=? LIMIT ?)", (id, HUB + 1)).fetchone()[0] > HUB


def path(db, a, b, most=200000, proven=False, **how):
    """One direction first (the item acts on the other one, or the other way round); a chain that turns round only when there is none."""
    for ways in (("effects",), ("causes",), ("effects", "causes")):
        came = search(db, a, b, ways, most, proven=proven, **how)
        if b in came:
            break
    else:
        print(f"no chain found (functions and registers that more than {HUB} others use are not passed through)")
        return 1
    print({"effects": "acts on it:", "causes": "is acted on by it:"}[ways[0]] if len(ways) == 1 else "no chain in one direction; this one turns round, so it shows a neighbourhood, not a cause:")
    chain, id = [], b
    while came[id]:
        chain.append((id, *came[id][1:]))
        id = came[id][0]
    if any(id.startswith("field:") for id, *_ in chain[1:]):
        print("(a field is one of a class: a chain through it can go from one object to another one of that class)")
    print(label(db, a))
    for id, rel, grade, proof in reversed(chain):
        print(f"  {rel} {label(db, id)}  {grade}: {proof}")
    return 0


def search(db, a, b, ways, most, **how):
    came, queue = {a: None}, collections.deque([a])
    # Forward, a chain may end with a read of b: "this request leads to a function that reads the register".
    readers = {src: (rel, grade, proof) for src, rel, grade, proof, chips in db.execute("SELECT src, rel, grade, proof, chips FROM link WHERE dst=? AND rel IN ('reads', 'polls')", (b,))
               if not (how.get("proven") and grade == "I" or how.get("chip") and chips and how["chip"] not in chips.split(","))} if ways == ("effects",) else {}
    while queue and b not in came and len(came) < most:
        id = queue.popleft()
        if id in readers:
            came[b] = (id, *readers[id])
            break
        if id != a and is_hub(db, id):
            continue
        for way in ways:
            for rel, end, grade, proof, chips in steps(db, id, way, **how):
                if end not in came:
                    came[end] = (id, rel, grade, proof)
                    queue.append(end)
    return came


def joined(db):
    """Links whose two ends belong to different pieces: a function of one image with a register, a command, a function of another image, ..."""
    def piece(id):
        kind, _, rest = id.partition(":")
        return f"{kind}:{rest.partition(':')[0].partition('.')[0]}" if kind in ("fn", "obj", "field", "dmem", "icall", "io", "cmd", "msg", "img") else kind
    table = collections.defaultdict(lambda: collections.Counter())
    for src, rel, dst, grade, n in db.execute("SELECT src, rel, dst, grade, count(*) FROM link GROUP BY src, rel, dst, grade"):
        table[piece(src), rel, piece(dst)][grade] += n
    for (a, rel, b), grades in sorted(table.items()):
        print(f"{a:<14} {rel:<10} {b:<14} {sum(grades.values()):>10,}  " + " ".join(f"{g}={grades[g]:,}" for g in RANK if grades[g]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["build", "measure", "joined", "show", "effects", "causes", "path"])
    ap.add_argument("item", nargs="*")
    ap.add_argument("--depth", type=int, default=2)
    ap.add_argument("--rel")
    ap.add_argument("--chip")
    ap.add_argument("--proven", action="store_true")
    ap.add_argument("--save", metavar="NOTE")
    ns = ap.parse_args()
    if ns.what == "build":
        return build(ns.item)
    db = open_db()
    if ns.what == "joined":
        return joined(db)
    if ns.what == "measure":
        import nvx_model_measure
        return nvx_model_measure.main(db, ns)
    if len(ns.item) != (2 if ns.what == "path" else 1):
        ap.error(f"{ns.what} needs {'two items' if ns.what == 'path' else 'one item'}")
    items = [find(db, i) for i in ns.item]
    how = {"rels": set(ns.rel.split(",")) if ns.rel else None, "chip": ns.chip, "proven": ns.proven}
    if ns.what == "path":
        return path(db, *items, **how)
    if ns.what == "show":
        for id, kind, name, grade, attrs, importer in db.execute("SELECT * FROM node WHERE id=?", items):
            print(f"{id}  {name or '-'} [{grade or '-'}]  {attrs}  from {importer}")
        for way in ("causes", "effects"):
            print(way + ":")
            walk(db, items[0], way, 1, **how)
        return 0
    return walk(db, items[0], ns.what, ns.depth, **how)


if __name__ == "__main__":
    sys.exit(main())
