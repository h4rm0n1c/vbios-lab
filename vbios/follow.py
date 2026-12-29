"""follow: from the recording to ran.sqlite (where each ROM byte went) and classes.tsv (what became of it)."""
import collections, sqlite3, subprocess, sys
from pathlib import Path

from .common import Bad, HERE, data, write

ACTS = ("branch", "register write", "chooses", "computation")
MIX = 8   # a value made of more bytes than this says little about one of them


def build(work, words):
    """Compile the C part. The Capstone header is in the Python package, the library next to it or in the system."""
    import capstone
    root = Path(capstone.__file__).resolve().parent
    library = next((p for p in [*(root / "lib").glob("libcapstone.so*"), *Path("/usr/lib").glob("*/libcapstone.so*")] if p.exists()), None)
    if not library: raise Bad("libcapstone is missing")
    program = work / f"follow-{words}"
    subprocess.run(["gcc", "-O3", "-march=native", f"-DSETWORDS={words}", "-I", root / "include", "-o", program, HERE / "follow.c", library, "-lz",
                    f"-Wl,-rpath,{library.parent}"], check=True)
    return program


def configuration(inputs, path, labels=()):
    helpers = {r["function"] for r in data("helpers")}
    index, functions = inputs.index, inputs.functions
    with open(path, "w") as f:
        f.write(f"C {min(functions):x}\n")
        for a, b in index["images"]: f.write(f"I {a:x} {b:x}\n")
        for name, at in index["objects"].items():   # an object ends where the allocation around it ends
            f.writelines(f"A {at:x} {a + n:x} {name}\n" for a, n in index["allocs"] if a <= at < a + n)
        for a, n in index["allocs"]: f.write(f"A {a:x} {a + n:x} alloc_{a:x}\n")
        for a, name in functions.items(): f.write(f"F {a:x} {int(name in helpers)} {name}\n")
        for x in labels: f.write(f"L {x:x}\n")
    return path


def lines(path):
    with open(path) as f:
        for line in f: yield line.rstrip("\n").split("\t")


def load(base, target, shift, memory):
    target.unlink(missing_ok=True)
    d = sqlite3.connect(target)
    d.executescript("""pragma journal_mode=off; pragma synchronous=off;
        create table end(rom int,size int,kind text,func text,pc int,op text,dest text,n int,lo text,hi text,copied int,mixed int);
        create table use(rom int,pc int,func text,op text,use text,n int);
        create table byte(rom int primary key,copies int,reads int,unread int); create table lead(rom int,target int); create table ran(func text primary key); create table memory(start int,end int);""")

    def ends():
        for r in lines(f"{base}.ends"):
            r[4] = int(r[4]) - shift
            if r[2] == "branch": r[6] = hex(int(r[6], 16) - shift)
            yield r
    d.executemany("insert into end values(?,?,?,?,?,?,?,?,?,?,?,?)", ends())
    d.executemany("insert into use values(?,?,?,?,?,?)", ((r[0], int(r[1]) - shift, *r[2:]) for r in lines(f"{base}.uses")))
    d.executemany("insert into byte values(?,?,?,?)", lines(f"{base}.bytes"))
    d.executemany("insert into lead values(?,?)", lines(f"{base}.leads"))
    d.executemany("insert into ran values(?)", lines(f"{base}.ran"))
    d.executemany("insert into memory values(?,?)", ((a, a + n) for a, n in memory))
    d.executescript("create index use_rom on use(rom); create index use_pc on use(pc); create index end_rom on end(rom);")
    d.commit()
    return d


def classify(d):
    """One class for each byte that was read. The strongest thing that happened to it counts; helpers that only fetch or unpack do not."""
    helpers = {r["function"] for r in data("helpers")}
    kinds, used = collections.defaultdict(dict), collections.defaultdict(set)
    for x, kind, f, mixed in d.execute("select rom,kind,func,min(mixed) from end group by rom,kind,func"):
        if f not in helpers: kinds[x][kind] = min(mixed, kinds[x].get(kind, mixed))
    for x, f, how in d.execute("select distinct rom,func,use from use"):
        if f not in helpers and how not in ("move", "store"): used[x].add(how)
    leads = {x for x, in d.execute("select rom from lead")}
    for x, copies, reads, unread in d.execute("select * from byte order by rom"):
        k = kinds[x]
        if any(k.get(a, MIX + 1) <= MIX for a in ACTS): c = "acts"
        elif x in leads: c = "leads to table"
        elif "computation" in k: c = "feeds a computation"
        elif k: c = "acts"
        elif used[x]: c = "feeds a computation"   # arithmetic whose result is in memory has no end of its own
        elif not copies: c = "not known"
        elif unread: c = "stored, no reader"
        elif reads: c = "read and dropped"
        else: c = "unpacked, never used"
        yield {"offset": hex(x), "class": c}


def main(inputs, work):
    config, base = configuration(inputs, work / "follow.cfg"), work / "follow"
    scan = subprocess.run([build(work, 1), "scan", inputs.recording, inputs.rom_path, config], check=True, capture_output=True, text=True)
    labels = [int(x) for x in scan.stdout.split()]
    if not labels: raise Bad("the recording has no read of the VBIOS")
    configuration(inputs, config, labels)
    program = build(work, len(labels) // 64 + 1)
    subprocess.run([program, "run", inputs.recording, inputs.rom_path, inputs.recording / "code.bin", config, base], check=True)
    d = load(base, work / "ran.sqlite", inputs.shift, inputs.index["allocs"])
    rows = list(classify(d)); write(work / "classes.tsv", rows)
    for p in work.glob("follow[.-]*"): p.unlink()
    for c, n in collections.Counter(r["class"] for r in rows).most_common(): print(f"{n}\t{c}", file=sys.stderr)
