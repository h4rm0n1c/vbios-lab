"""The saved results of offline runs (deps/runs: sweeps of GM107, GP102 and GV100, the recorded requests of GM107), and the requests that
programs were recorded to send (replay/requests.tsv)."""
import json

from model import _runs, _stock as s

REQUESTS = s.HERE / "replay/requests.tsv"
CHIPS = ("gm107", "gp102", "gv100")


def sweeps():
    return [p for c in CHIPS if (p := s.RUNS / f"sweep-{c}.json").is_file()]


def paths():
    return [p for p in (s.RUNS / "requests-gm107.json",) if p.is_file()]


def reads():
    return [p for c in CHIPS if (p := s.RUNS / f"vbios-reads-{c}.tsv").is_file()]


def SOURCES():
    return [s.HELPER, s.HERE / "model/_runs.py", *sweeps(), *paths(), *reads(), *([REQUESTS] if REQUESTS.is_file() else [])]


def facts(emit):
    ran, uses = {}, {}                    # function -> chips; (function, rw, register, grade) -> [chips, first row]
    for path in sweeps():
        d = json.loads(path.read_text())
        chip = d["chip"]
        for entry in (*d["complete"], *d["stopped"]):       # an entry is a function or the number of a control
            if entry.startswith("0x"):
                emit.node(s.ctrl(int(entry, 16)), reached=True)
        for func in d["ran"]:
            ran.setdefault(func, set()).add(chip)
        for reg, rows in d["registers"].items():
            for row in rows:
                rw, func, entry = row.split()[:3]
                grade = "I" if row.endswith("?") else "E"
                use = uses.setdefault((func, rw, int(reg, 16), grade), [set(), f"{path.name} entry {entry}"])
                use[0].add(chip)
    for func, chips in ran.items():
        emit.node(s.fn(func), reached=True, **{f"ran_{c}": "sweep" for c in chips})
    for (func, rw, reg, grade), (chips, proof) in uses.items():
        emit.link(s.fn(func), "writes" if rw == "W" else "reads", s.reg(reg), grade, proof, chips=",".join(sorted(chips)))
    offsets = {}                          # (function, start, end) -> chips
    for path in reads():
        chip = path.stem.rsplit("-", 1)[1].upper()
        rows = [l.split("\t") for l in path.read_text().splitlines() if l and l[0] != "#"]
        for r in rows[1:]:
            for func in r[rows[0].index("functions")].replace(",", " ").split():
                offsets.setdefault((func, int(r[0], 16), int(r[1], 16)), {})[chip] = path.name
    for (func, start, end), chips in offsets.items():
        item = f"vb:ROM.0x{start:x}"
        emit.node(item, count=False)
        emit.link(s.fn(func), "reads", item, "E", f"{', '.join(sorted(set(chips.values())))}: bytes {start:#x} to {end:#x}", chips=",".join(sorted(chips)))
    for path in paths():
        _runs.paths(emit, path)
    if REQUESTS.is_file():
        _runs.recording(emit, REQUESTS)
