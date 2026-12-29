"""What the recorded requests of a Tesla P40 and a Tesla V100 reached when they ran offline, the requests that programs sent to the V100
(replay/requests-gv100.tsv), and the PMU commands that stock sent in those runs."""
import collections
import json

from model import _runs, _stock as s

SETS = ("p40", "gm107-on-p40", "v100-traced", "v100", "gm107-on-v100")
REQUESTS = s.HERE / "replay/requests-gv100.tsv"
COMMANDS = {"GP102": s.RUNS / "commands-p40.json", "GV100": s.RUNS / "commands-v100.json"}


def SOURCES():
    return [s.HELPER, s.HERE / "model/_runs.py", *(s.RUNS / f"requests-{n}.json" for n in SETS), REQUESTS, *COMMANDS.values()]


def facts(emit):
    for name in SETS:
        _runs.paths(emit, s.RUNS / f"requests-{name}.json")
    _runs.recording(emit, REQUESTS)
    for chip, path in COMMANDS.items():
        sent = collections.defaultdict(list)            # the sender is the outermost function: the ones below it are the transport that all share
        for n, unit, function, sender in json.loads(path.read_text()):
            sent[sender, unit, function].append(n)
        for (func, unit, function), ns in sent.items():
            emit.node(s.fn(func), reached=True)
            emit.link(s.fn(func), "sends", f"cmd:pmu:0x{unit:02x}:0x{function:02x}", "E", f"{path.name}: command {ns[0]}" + (f" and {len(ns) - 1} more" if len(ns) > 1 else ""), chips=chip)
