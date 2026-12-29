"""Which functions of the firmware ran offline, from the saved results in deps/runs."""
import bisect
import json

from model import _fw

SOURCES = lambda: [*_fw.sources()(), _fw.RUNS]


def facts(emit):
    images = {i["id"]: i for i in _fw.read(_fw.CENSUS)["images"] if "census" in i}
    for run in json.loads(_fw.RUNS.read_text())["runs"]:
        image = images.get(run["image"])
        if image is None:
            continue
        heads = sorted((int(a, 16), row["size"]) for a, row in image["census"]["functions"].items())
        starts = [h for h, _ in heads]
        ran = set()
        for pc in run["pcs"]:
            i = bisect.bisect_right(starts, pc) - 1
            if i >= 0 and pc < starts[i] + heads[i][1]:
                ran.add(starts[i])
        for a in ran:
            emit.node(_fw.fn(image["id"], a), reached=True, **{f"ran: {run['run']}": True})
        for unit, function, handler, _dispatcher, _how in image.get("commands", ()):
            if handler in ran:
                emit.node(f"cmd:pmu:0x{unit:02x}:0x{function:02x}", reached=True)
