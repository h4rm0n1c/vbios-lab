"""The files of offline runs and recordings, for stock_runs and stock_recorded. Not an importer."""
import json

from model import _stock as s


def paths(emit, path):
    """What the recorded requests reached when they ran offline: functions, registers and controls."""
    d = json.loads(path.read_text())
    for number in d["requests"]:
        emit.node(s.ctrl(int(number, 16)), reached=True)
    for func in d["functions"]:
        emit.node(s.fn(func), reached=True, **{f"ran_{d['chip']}": f"requests of {path.stem.removeprefix('requests-')}"})
    for r in d["registers"]:
        emit.node(s.reg(int(r, 16)), reached=True, images=["stock"])


def recording(emit, path):
    """The requests that programs sent."""
    lines = [l for l in path.read_text().splitlines() if l and not l.startswith("#")]
    head = lines[0].split("\t")
    for n, line in enumerate(lines[1:], 1):
        row = dict(zip(head, line.split("\t")))
        kind = {"control": "ctrl:0x%08x", "alloc": "cls:0x%x"}.get(row["kind"])
        if not kind or not row["number"].startswith("0x"):
            continue
        item = f"rec:{path.stem}:{n}"
        emit.node(item)
        emit.link(item, "recorded", kind % int(row["number"], 16), "O", f"{path.name} row {n}: {row.get('driver', '')}", chips=row.get("chip", ""))
