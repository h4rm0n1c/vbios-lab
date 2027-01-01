#!/usr/bin/env python3
"""Stock's own code builds the three memory switches of the public Tesla P40 recording, and each must equal the recorded one.

    python3 nvx/check_memory_switch.py

It starts one offline P40 (about 5 minutes the first time, needs deps/p40 from README.md, Setup), runs `mclk` at the three
times, and compares every value, delay, poll and its order with regress/memseq-p40.json. Exit status 1 if one differs."""
import difflib, json, os, subprocess, sys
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
    w.at(X.fw.nvx_where.P40_TRACE, at)
    steps, records = X.build_mclk(w, khz, trained)
    print("RESULT " + json.dumps([name, steps, X.summary(records[-1])]), flush=True)
    os._exit(0)
"""


def text(words):
    sys.path.insert(0, str(HERE))
    import nvx_exec
    return nvx_exec.script_steps([int(x, 16) for x in words])


def main():
    script = Path(os.environ.get("TMPDIR", "/tmp")) / f"memory-switch-{os.getpid()}.py"
    script.write_text("import sys\n" + RUN)
    try:
        run = subprocess.run([HERE / "nvx-exec", "py", "--chip", "GP102", script, json.dumps(SWITCHES)], stdout=subprocess.PIPE, text=True)
    finally:
        script.unlink()
    got = [json.loads(x[7:]) for x in run.stdout.splitlines() if x.startswith("RESULT ")]
    bad = len(SWITCHES) - len(got)
    for name, steps, why in got:
        want = text(RECORDED[name])
        same = steps == want
        bad += not same
        print(f"{'PASS' if same else 'FAIL'} {name}: {len(steps or [])} steps built, {len(want)} recorded" + ("" if steps else f"; {why}"))
        if steps and not same:
            print("\n".join("  " + x for x in list(difflib.unified_diff(want, steps, "recorded", "built", lineterm="", n=1))[:40]))
    if len(got) != len(SWITCHES):
        print(f"FAIL the run stopped: exit status {run.returncode}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
