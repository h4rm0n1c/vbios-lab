"""The command line."""
import argparse
import sys
from pathlib import Path

from . import check, explain, follow, links, record
from .common import Bad, DEPS, HERE, Inputs, environment


def main():
    p = argparse.ArgumentParser(prog="nvx-vbios", description="What each byte of a GM107 VBIOS is, and what the stock driver does with it.")
    p.add_argument("--inputs", help="the input folder (or NVX_VBIOS_INPUTS; without both: deps/vbios)")
    s = p.add_subparsers(dest="step", required=True)

    def step(name, about, *more):
        q = s.add_parser(name, help=about, description=about)
        if name != "record": q.add_argument("--work", default=DEPS / "vbios/results", type=Path, help="folder of the results (without it: deps/vbios/results)")
        for names, how in more: q.add_argument(*names, **how)
    step("record", "run the stock driver in the emulator and write a recording", (["--out"], dict(default=DEPS / "vbios/recording", type=Path)), (["--blocks"], dict(type=int, help="stop after so many blocks")))
    step("follow", "recording -> ran.sqlite and classes.tsv: where each ROM byte went")
    step("map", "names, layouts and ran.sqlite -> map.tsv, dictionary.tsv, links.tsv, layout-links.tsv, nodes.tsv, model.sqlite")
    step("load", "the results of an earlier `map` -> model.sqlite, for explain and check without a recording")
    step("check", "check the results, or the map on other images", (["image"], dict(nargs="*", type=Path)))
    step("explain", "print the chain of a ROM byte, field, register or function both ways", (["--json"], dict(action="store_true")), (["what"], dict(help="0x9.., rom:0x.., reg:0x.., or a name")))
    a = p.parse_args()
    try:
        if a.step == "record":
            return record.main(environment("NVX_TOOLS", None) or HERE.parent, a.out.resolve(), a.blocks)
        inputs = Inputs(environment("NVX_VBIOS_INPUTS", a.inputs))
        a.work.mkdir(parents=True, exist_ok=True); work = a.work.resolve()
        if a.step == "follow": follow.main(inputs, work)
        if a.step == "map": links.main(inputs, work)
        if a.step == "load": links.load(inputs, work)
        if a.step == "check": return check.main(inputs, work, a.image)
        if a.step == "explain": return explain.main(inputs, work, a.what, a.json)
    except Bad as e:
        print(f"nvx-vbios: {e}", file=sys.stderr)
        return 2
    return 0
