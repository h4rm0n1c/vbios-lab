#!/usr/bin/env python3
"""Stock's own code builds the three memory switches of the public Tesla P40 recording, and each must equal the recorded one.

    python3 nvx/check_memory_switch.py
    python3 nvx/check_memory_switch.py --chip GP104 --rom FILE --mhz 405 3003 [--show]

The second form takes the VBIOS of another Pascal board (GP102 to GP107). Stock builds the switch to each clock with the tables of that board, and
each word that `vbios-lab memprog` also gives must be equal. The strap is the one of the recorded P40 (0). --show prints the scripts.

It starts one offline P40 (about 5 minutes the first time, needs deps/p40 from README.md, Setup), runs `mclk` at the three
times, and compares every value, delay, poll and its order with regress/memseq-p40.json. Exit status 1 if one differs."""
import argparse, difflib, json, os, re, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORDED = json.loads((HERE.parent / "regress/memseq-p40.json").read_text())["scripts"]
SWITCHES = (("INIT", 175591.707, 405000, False), ("UP", 175591.755, 3615000, True), ("DOWN", 175633.0795, 405000, False))

RUN = """
import json, os
for name, at, khz, trained in json.loads(sys.argv[1]):
    child = os.fork()                       # a switch leaves the world changed: each gets its own copy
    if child:
        os.waitpid(child, 0)
        continue
    if at is not None: w.at(X.fw.nvx_where.P40_TRACE, at)
    steps, records = X.build_mclk(w, khz, trained)
    print("RESULT " + json.dumps([name, steps, X.summary(records[-1])]), flush=True)
    os._exit(0)
"""


def text(words):
    sys.path.insert(0, str(HERE))
    import nvx_exec
    return nvx_exec.script_steps([int(x, 16) for x in words])


def build(switches, *world):
    script = Path(os.environ.get("TMPDIR", "/tmp")) / f"memory-switch-{os.getpid()}.py"
    script.write_text("import sys\n" + RUN)
    try:
        run = subprocess.run([HERE / "nvx-exec", "py", *world, script, json.dumps(switches)], stdout=subprocess.PIPE, text=True)
    finally:
        script.unlink()
    return [json.loads(x[7:]) for x in run.stdout.splitlines() if x.startswith("RESULT ")], run.returncode


def board(chip, rom, clocks, show):
    sys.path.insert(0, str(HERE.parent / "vbioslab"))
    import memprog
    got, status = build([[str(m), None, m * 1000, m > 540] for m in clocks], "--chip", chip, "--rom", rom)
    bad = len(clocks) - len(got)
    for name, steps, why in got:
        if not steps:
            bad += 1; print(f"FAIL {name} MHz: no script; {why}"); continue
        last = {int(a, 16): int(v, 16) for a, v in re.findall(r"\[(0x\w+)\]=(0x\w+)", "\n".join(steps))}
        rows = [(int(r["address"], 16), int(r["mask"], 16), int(r["value"], 16), r["from"]) for r in memprog.build(rom, 0, int(name))["registers"]]
        both = [r for r in rows if r[0] in last]
        wrong = [r for r in both if (last[r[0]] ^ r[2]) & r[1]]
        bad += bool(wrong)
        print(f"{'FAIL' if wrong else 'PASS'} {name} MHz: {len(steps)} steps, {len(last)} registers; {len(both) - len(wrong)} words equal, {len(wrong)} differ")
        for a, m, v, source in wrong: print(f"  0x{a:06x} & 0x{m:08x}: ours 0x{v:08x}, stock 0x{last[a] & m:08x}  {source}")
        if show: print("\n".join("  " + x for x in steps))
    if status: print(f"the run ended with exit status {status}")
    return 1 if bad else 0


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--chip"); a.add_argument("--rom"); a.add_argument("--mhz", type=int, nargs="+"); a.add_argument("--show", action="store_true")
    o = a.parse_args()
    if o.rom:
        if not o.chip or not o.mhz: a.error("--rom needs --chip and --mhz")
        return board(o.chip, str(Path(o.rom).resolve()), o.mhz, o.show)
    got, status = build(SWITCHES, "--chip", "GP102")
    bad = len(SWITCHES) - len(got)
    for name, steps, why in got:
        want = text(RECORDED[name])
        same = steps == want
        bad += not same
        print(f"{'PASS' if same else 'FAIL'} {name}: {len(steps or [])} steps built, {len(want)} recorded" + ("" if steps else f"; {why}"))
        if steps and not same:
            print("\n".join("  " + x for x in list(difflib.unified_diff(want, steps, "recorded", "built", lineterm="", n=1))[:40]))
    if len(got) != len(SWITCHES):
        print(f"FAIL the run stopped: exit status {status}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
