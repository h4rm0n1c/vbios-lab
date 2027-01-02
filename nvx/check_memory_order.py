#!/usr/bin/env python3
"""Stock's own code builds memory switch scripts, vbioslab/memorder.py builds the same switch, and each step must be equal.

    python3 nvx/check_memory_order.py --roms DIR [--board NAME ...] [--show N] [--json OUT]

For each board and case, an offline stock world is put in a register state, stock's builder runs, and the model gets only
the VBIOS, the strap (STRAP below, else 0), the target clock, the register values that the builder read before the switch and the driver state
named below. Equal means: same count, same order, same address, same value, same delay, same poll.

Boards: BOARDS below. p40 and gm107 need no --roms. DIR holds the ROM
files named in BOARDS; they are read only. Default: all boards for which the file is present. Needs deps (nvx/README.md,
Setup). A world takes minutes to start the first time.

Register states: `low` and `high` are two times of the public P40 recording; `after X` are the register writes of stock's
own switch to X, applied to the world. Training: `loaded` = patterns were just loaded (MemorySystem+0x8cd3 = 1, and
+0x8cd4 = 1 on GM107, GM200, GM206), `old` = loaded before and used (0). Driver state given to the model: the flag above,
fbp_mask (gpu HAL +0x3a0), last_train_khz (ClockManager+0x151c), retrain_once (MemorySystem+0x8cd6), display (OBJGPU+0x1f70).

It also builds the three recorded P40 switches and compares them with regress/memseq-p40.json. Exit status 1 if a step
differs."""
import argparse, difflib, json, os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "vbioslab"))
sys.path.insert(0, str(HERE))

LOW_AT, HIGH_AT, INIT_AT = 175591.755, 175633.0795, 175591.707
# name -> (chip, ROM file, second DRAM PLL clock, top clock)
BOARDS = {
    "p40": ("GP102", None, 3003, 3615),
    "p4": ("GP104", "nvidia-tesla-p4-8192-1737768503.rom", 2505, 3003),
    "g1050ti": ("GP107", "asus-gtx-1050-ti-4096-1737770449.rom", 2505, 3504),
    "g1060": ("GP106", "asus-gtx-1060-6144-1737770459.rom", 3802, 4004),
    "g1070": ("GP104", "asus-gtx-1070-8192-1737770448.rom", 3802, 4004),
    "g1070ti": ("GP104", "asus-gtx-1070-ti-8192-1737770527.rom", 3802, 4004),
    "g1080": ("GP104", "gainward-gtx-1080-8192-1737770773.rom", 4513, 5005),
    "g1080ti": ("GP102", "asus-gtx-1080-ti-11264-1737770527.rom", 5005, 5505),
    "gm107": ("GM107", None, 2505, 2700),
    "asus750ti": ("GM107", "asus-gtx-750-ti-2048-1737770462.rom", 2505, 2700),       # on the recorded card, so with its strap
    # other memory straps, so other memory vendors: Micron (m) and Hynix (h). A strap needs its own world
    "p40m": ("GP102", "dell-tesla-p40-23552-1737768504.rom", 3003, 3615),
    "p40h": ("GP102", "dell-tesla-p40-23552-1737768504.rom", 3003, 3615),
    "p4m": ("GP104", "nvidia-tesla-p4-8192-1737768503.rom", 2505, 3003),
    "g1050m": ("GP107", "asus-gtx-1050-2048-1737770645.rom", 2505, 3504),
    "g1050h": ("GP107", "asus-gtx-1050-2048-1737770645.rom", 2505, 3504),
    "g1050ti7": ("GP107", "asus-gtx-1050-ti-4096-1737770449.rom", 2505, 3504),
    "g1060m": ("GP106", "asus-gtx-1060-3072-1737770782.rom", 3802, 4004),
    "g1060h2": ("GP106", "asus-gtx-1060-3072-1737770782.rom", 3802, 4004),
    "g1060h6": ("GP106", "asus-gtx-1060-3072-1737770782.rom", 3802, 4004),
    "g1060-6h": ("GP106", "asus-gtx-1060-6144-1737770459.rom", 3802, 4004),
    "msi1060h": ("GP106", "msi-gtx-1060-3072-1737770724.rom", 3802, 4004),
    "msi1060h-gp104": ("GP104", "msi-gtx-1060-6144-1737770407.rom", 3802, 4004),
    "g1070m": ("GP104", "asus-gtx-1070-8192-1737770448.rom", 3802, 4004),
    "g1070h-mobile": ("GP104", "asus-gtx-1070-mobile-8192-1737771006-1.rom", 3802, 4004),
    "g1080-asus": ("GP104", "asus-gtx-1080-8192-1737770539.rom", 4513, 5005),
}
# the two recorded cards: their images and, for the GTX 750 Ti, its strap
OWN_ROM = {"p40": HERE / "deps/p40/vbios.rom", "gm107": HERE / "deps/gm107/vbios.rom"}
STRAP = {"gm107": 6, "asus750ti": 6, "p40m": 1, "p40h": 2, "p4m": 1, "g1050m": 1, "g1050h": 6, "g1050ti7": 7, "g1060m": 1, "g1060h2": 2, "g1060h6": 6,
         "g1060-6h": 2, "msi1060h": 6, "msi1060h-gp104": 6, "g1070m": 1, "g1070h-mobile": 2}

# runs inside `nvx-exec py`: w is the world, X the module nvx_exec
RUN = r"""
import json, os, sys
from unicorn.x86_const import UC_X86_REG_RSI
E = w.E
clk, fb = w.objects["ClockManager"], w.objects["MemorySystem"]
u = lambda a, n=4: int.from_bytes(E.read(a, n), "little")
job = json.loads(open(sys.argv[1]).read())
control, seen = {}, {}
if job["strap"]:
    w.supplied[0x10ebb0] = job["strap"]       # also after w.at(), which takes the registers of the recorded P40


def at_builder():
    if control.get("trained") is not None:
        # The load sets both bytes, and the builder loads when the second is 1, then clears it. _nv044393rm sets it again for
        # a higher clock. Chips with the empty _nv044392rm in its place keep the byte of the load.
        once = u(fb + 0x798, 8) == E.address_of("_nv044392rm")
        E.cpu.mem_write(fb + 0x8cd3, bytes([control["trained"], control["trained"] if once else 0]))
        E.cpu.mem_write(fb + 0x8aa8, (3).to_bytes(4, "little"))       # the patterns are loaded
    if control.get("last_train") is not None:
        E.cpu.mem_write(clk + 0x151c, control["last_train"].to_bytes(4, "little"))
    seen.update(last_train_khz=u(clk + 0x151c), retrain_once=u(fb + 0x8cd6, 1),
                boundary_khz=1200000 if u(clk + 0x7e0, 1) else 750000)


def has_display():
    # OBJGPU+0x1f70, and the same test of the object as _nv056276rm
    d = u(w.gpu + 0x1f70, 8)
    return bool(d) and not u(d + 0x190a, 1)


hooked = []


def build(khz):
    # (steps, words, first value that the builder read from each register, summary)
    words, reads = [], {}
    # asked before the build: a call into the driver from inside a hook aborts the emulator
    seen["fbp_mask"] = E.call(E.function_at(u(w.gpu + 0x3a0, 8)), w.gpu) & 0xffff
    if not hooked:
        hooked.append(w.at_entry("_nv020814rm", at_builder))
        # _nv045445rm fills the script slots; its first row lookup (_nv045096rm) is given the present clock
        filling = []
        w.at_entry("_nv045445rm", lambda: filling.append(True))
        w.at_entry("_nv045096rm", lambda: filling and seen.setdefault("load_khz", E.cpu.reg_read(UC_X86_REG_RSI) & 0xffffffff))
        E.cpu.ctl_flush_tb()
    real_steps, real_access = X.script_steps, w.access

    def access(kind, off, value, size):
        r = real_access(kind, off, value, size)
        if w.rec is not None and kind == "R":
            reads.setdefault(off, r)
        return r

    def keep(ws):
        words.extend(ws)
        return real_steps(ws)
    w.access, X.script_steps = access, keep
    steps, records = X.build_mclk(w, khz, False)
    w.access, X.script_steps = real_access, real_steps
    return steps, words, reads, X.summary(records[-1])[:300]


def forked(action):
    # a switch leaves the world changed: each one gets its own copy
    r, p = os.pipe()
    child = os.fork()
    if not child:
        os.close(r)
        with os.fdopen(p, "w") as f:
            try:
                json.dump(action(), f)
            except BaseException as e:
                import traceback
                traceback.print_exc()
        os._exit(0)
    os.close(p)
    with os.fdopen(r) as f:
        text = f.read()
    os.waitpid(child, 0)
    return json.loads(text) if text else None


def writes(khz):
    control.update(trained=1, last_train=None)
    return build(khz)[1]


def apply(words):
    i = 0
    while i < len(words):
        op, n = words[i] & 0xffff, words[i] >> 16
        if op == 0x21:
            for a, v in zip(words[i + 1:i + n:2], words[i + 2:i + n:2]):
                w.supplied[a] = v
        i += n


scripts = {mhz: forked(lambda: writes(mhz * 1000)) for mhz in job["after"]}
for case in job["cases"]:
    def one():
        if case["at"] is not None:
            w.at(X.fw.nvx_where.P40_TRACE, case["at"])
            w.first.update(w.identity)
            if w.pascal:
                w.first.update(w.pascal["words"])
        if case["after"] is not None:
            apply(scripts[case["after"]])
        control.update(trained=case["trained"], last_train=case["last_train"])
        seen.clear()
        seen["display"] = int(has_display())
        steps, words, reads, why = build(case["khz"])
        return {"steps": steps, "regs": {"0x%06x" % a: v for a, v in sorted(reads.items())}, "state": seen, "why": why}
    print("RESULT " + json.dumps([case["name"], forked(one)]), flush=True)
"""


def cases(board):
    chip, _, second, top = BOARDS.get(board, ("GM107", None, 2505, 2700))
    gm = chip.startswith("GM")
    states = [("boot", None, None)] if gm else [("low", LOW_AT, None), ("high", HIGH_AT, None)]
    after = [405, 810, second, top]
    states += [("after %d" % m, None, m) for m in after]
    out = []
    for mhz in (405, 810, second, top):
        for state, at, source in states:
            for trained in (0, 1):
                out.append({"name": "%d from %s, patterns %s" % (mhz, state, "loaded" if trained else "old"), "mhz": mhz,
                            "khz": mhz * 1000, "at": at, "after": source, "trained": trained, "last_train": None})
    # a later load of patterns than this clock: no extra training
    out.append({"name": "%d, patterns loaded, last load at a higher clock" % top, "mhz": top, "khz": top * 1000,
                "at": None if gm else LOW_AT, "after": None, "trained": 1, "last_train": 9999999})
    if board == "p40":
        for name, at, mhz in (("INIT", INIT_AT, 405), ("UP", LOW_AT, 3615), ("DOWN", HIGH_AT, 405)):
            out.append({"name": "recorded " + name, "mhz": mhz, "khz": mhz * 1000, "at": at, "after": None,
                        "trained": None, "last_train": None, "recorded": name})
    return out, after


def stock(board, rom):
    """The results of stock's builder for each case: [(case, result)]."""
    chip = BOARDS.get(board, ("GM107",))[0]
    todo, after = cases(board)
    world = ["--chip", chip] + (["--rom", str(rom)] if rom and board not in OWN_ROM else [])
    strap = STRAP.get(board, 0) if chip.startswith("GP") else 0
    if strap:
        world += ["--assume", "0x10ebb0=%d" % strap]
    with tempfile.TemporaryDirectory() as d:
        script, job = Path(d) / "run.py", Path(d) / "job.json"
        script.write_text(RUN)
        job.write_text(json.dumps({"cases": todo, "after": after, "strap": strap}))
        run = subprocess.run([HERE / "nvx-exec", "py", *world, script, job], stdout=subprocess.PIPE, text=True)
    got = dict(json.loads(x[7:]) for x in run.stdout.splitlines() if x.startswith("RESULT "))
    return [(c, got.get(c["name"])) for c in todo]


def compare(case, got, rom, strap):
    """(stock step count, model step count, differing steps, unified diff)"""
    import memorder
    want = got["steps"]
    if "recorded" in case:
        import nvx_exec
        words = json.loads((HERE.parent / "regress/memseq-p40.json").read_text())["scripts"][case["recorded"]]
        want = nvx_exec.script_steps([int(x, 16) for x in words])
        if want != got["steps"]:
            return len(want), 0, len(want), ["stock's offline builder differs from the recording"]
    state = dict(got["state"])
    trained = case["trained"] != 0            # recorded: the first builds after driver load load the patterns themselves
    regs = {int(a, 16): v for a, v in got["regs"].items()}
    # the offline driver fills its script slots during this build: from the slot that 0x65c shows, at the clock it reads
    state["slot_at_load"] = regs.get(0x10f65c, regs.get(0x9a065c, 0)) >> 4 & 0xf
    if "load_khz" in state:
        state["load_mhz"] = state.pop("load_khz") // 1000
    model = memorder.build(str(rom), strap, case["mhz"], None, regs, state, trained)
    steps = [s["step"] for s in model["steps"]]
    ops = difflib.SequenceMatcher(a=want, b=steps, autojunk=False).get_opcodes()
    n = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")
    diff = list(difflib.unified_diff(want, steps, "stock", "model", lineterm="", n=1)) if n else []
    return len(want), len(steps), n, diff


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--roms"); a.add_argument("--board", nargs="+"); a.add_argument("--show", type=int, default=20)
    a.add_argument("--json")
    o = a.parse_args()
    import memorder
    bad, results = 0, []
    for board in o.board or [b for b in BOARDS if b in OWN_ROM or o.roms]:
        rom = OWN_ROM.get(board) or Path(o.roms or ".") / BOARDS[board][1]
        if not rom.is_file():
            print("%s: not checked, %s is not there" % (board, rom.name)); bad += 1
            continue
        for case, got in stock(board, rom):
            name = "%s: %s" % (board, case["name"])
            if got is None:
                print("FAIL %s: the run of stock stopped" % name); bad += 1
                continue
            if got["steps"] is None:
                print("---- %s: stock builds no script (%s)" % (name, got["why"][:80]))
                continue
            try:
                want, have, n, diff = compare(case, got, rom, STRAP.get(board, 0))
            except memorder.Refused as x:
                print("FAIL %s: refused: %s" % (name, x)); bad += 1
                continue
            bad += bool(n)
            results.append({"board": board, "case": case["name"], "stock": want, "model": have, "differences": n})
            print("%s %s: %d steps, model %d, %d differ" % ("FAIL" if n else "PASS", name, want, have, n), flush=True)
            if n and o.show:
                print("\n".join("    " + x for x in diff[:o.show]))
    if o.json:
        Path(o.json).write_text(json.dumps(results, indent=1))
    print("%d switches compared, %d with differences or failures" % (len(results), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
