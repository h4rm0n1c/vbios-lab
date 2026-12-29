#!/usr/bin/env python3
"""nvx-ctldiff: compare the replies to the RM controls (0x0080...., 0x2080....) of the stock 580.178.04 driver, executed
offline, with those of nvdriver's host node, and remember what was decided about each difference."""
import argparse, collections, concurrent.futures, hashlib, json, os, re, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nvx_where  # noqa: E402
RECORD = HERE / "ctldiff/record.tsv"
CONTROL_GROUP = "gv100"
FORMS = ("zero", "ones")
# PMC_BOOT_0 and PCI id for nvdriver's node, and the stock world of nvx-exec (no flags: the GM107 world).
CHIPS = {
    "gm107": (0x117000a2, 0x138010de, []),
    "gp102": (0x132000a1, 0x1b3810de, [
        "--trace", str(nvx_where.P40_TRACE),
        "--rom", str(nvx_where.P40_ROM)]),
    "gv100": (0x140000a1, 0x1db510de, ["--chip", "GV100"]),
}
if (nvx_where.V100 / "OTHER-CARD.rom").is_file():  # the world of `nvx-v100 --other-rom`: all start code runs, and it builds sooner
    CHIPS["gv100"] = (*CHIPS["gv100"][:2], ["--trace", str(nvx_where.V100 / "v100-b3.mmiotrace"), "--rom", str(nvx_where.V100 / "OTHER-CARD.rom"), "--patience", "128",
                      *(x for a in ("d640=0x4000 502608=0x40007 50a608=0x40007 512608=0x40007 51a608=0x40006 522608=0x40007 52a608=0x40006 "
                                    "10a0a4=0x200").split() for x in ("--assume", a))])
COLUMNS = ["control", "chip", "verdict", "evidence", "judged_by", "source", "reason", "stock", "nvdriver"]
VERDICTS = ("REAL", "STATE", "ARTEFACT", "FIXED", "OWNED")
PRESUMED = "PRESUMED"  # a negative by a rule or a pattern; the production path of this control was not checked
VERDICTS = (*VERDICTS, PRESUMED)
STATUS = {0: "OK", 0x1b: "INSUFFICIENT_PERMISSIONS", 0x1f: "INVALID_ARGUMENT", 0x3d: "INVALID_POINTER",
          0x40: "INVALID_STATE", 0x56: "NOT_SUPPORTED", 0x57: "OBJECT_NOT_FOUND"}
LIMITS = """
A listed difference is a question, not a fault. It does not prove that nvdriver is wrong:
  - missing state in the host node: nvdriver's node has no VBIOS (without --rom), VRAM, InfoROM, engine or clock state,
    and its floorsweeping masks are the same made-up ones for every chip;
  - objects not initialised in the offline world: some stock engine initialisers fail or are not run, so a stock reply
    can come from a zero field (`nvx-exec check --world` names them);
  - INVENTED reads: a register without a value in the trace read 0; the reply can depend on it (marked in the report).
  - the control group: what nvdriver reads from a VBIOS differs on GV100 too (its node has no image, also with --rom)
    and is left out, the power limits among it.
The committed record was filled without --rom. A run with --rom changes nvdriver's replies, and the report says so.
No listed difference does not prove parity: only two inputs are sent (all zero; the first four dwords 1), data is compared
only when both sides answer OK, side effects are not compared, a control that differs on GV100 too is left out, and a
change that needs another board state is not seen. The stock world comes from nvx-exec's nvdriver checkout
(NVX_NVDRIVER), not from --tree. All of it is offline execution [E] or a host test, never hardware.
"""


class Error(Exception):
    pass


# Comparison.
def stock_answer(entry):
    """(status, data) of a stock form, or None when the run did not finish. Data counts only with status OK."""
    if not entry["ok"]:
        return None
    return entry["status"], (entry["reply"] or "") if entry["status"] == 0 else ""


def nv_answer(entry):
    """(status, data) of a nvdriver form `[status, hex]`, or None for a panic."""
    if entry is None:
        return None
    return entry[0], entry[1] if entry[0] == 0 else ""


def classify(stock, nv, key):
    """'same', 'STATUS', 'DATA', 'PANIC' or 'unknown' for one form; `key` is "control/form" in the nvdriver dump."""
    if key not in nv:
        return "unknown"
    s, n = stock_answer(stock), nv_answer(nv[key])
    if n is None:
        return "PANIC"
    if s is None:
        return "unknown"
    return "STATUS" if s[0] != n[0] else "DATA" if s[1] != n[1] else "same"


def digest(answers):
    return hashlib.sha256(json.dumps(answers, sort_keys=True).encode()).hexdigest()[:12]


def digests(control, entry, nv):
    """What the record stores to notice a change: one digest for the stock replies and one for nvdriver's, over all forms."""
    forms = [f for f in FORMS if f in entry]
    return (digest({f: stock_answer(entry[f]) for f in forms}),
            digest({f: nv_answer(nv.get(f"{control}/{f}")) if f"{control}/{f}" in nv else "absent" for f in forms}))


def words(stock, nv, limit=6):
    a, b = bytes.fromhex(stock), bytes.fromhex(nv)
    at = sorted({i & ~3 for i in range(max(len(a), len(b))) if a[i:i + 1] != b[i:i + 1]})
    return " ".join(f"+{i:#x}:{int.from_bytes(a[i:i + 4], 'little'):#x}/{int.from_bytes(b[i:i + 4], 'little'):#x}"
                    for i in at[:limit]) + (" ..." if len(at) > limit else "")


def compare(stock, nv, control_stock, control_nv):
    """(differences, excluded). A form is a difference when it differs on the chip and agrees on the control group.
    `excluded` holds, by the reason, the controls that are not the same on the chip but cannot be listed, with the
    digests that show whether a judged one changed."""
    found, excluded = {}, collections.defaultdict(dict)

    def leave_out(reason, control):
        d = {"handler": stock[control].get("handler", "?"), "lines": [f"left out: {reason}"]}
        d["stock"], d["nvdriver"] = digests(control, stock[control], nv)
        excluded[reason][control] = d
    for control, entry in sorted(stock.items()):
        if control[:4] not in ("0080", "2080"):
            continue
        for form in FORMS:
            if form not in entry:
                continue
            key = f"{control}/{form}"
            kind = classify(entry[form], nv, key)
            if kind == "same":
                continue
            if kind == "unknown":
                leave_out("not compared (stock did not finish, or nvdriver has no such control)", control)
                continue
            other = control_stock.get(control, {}).get(form)
            gv = classify(other, control_nv, key) if other else "unknown"
            if gv != "same":
                leave_out("differs on GV100 too" if gv != "unknown" else "no GV100 reply to compare with", control)
                continue
            line = f"{form} {kind}"
            if nv[key] is not None:
                s, n = entry[form]["status"], nv[key][0]
                line += f" stock={STATUS.get(s, hex(s) if isinstance(s, int) else s)} nvdriver={STATUS.get(n, hex(n))}"
                if kind == "DATA":
                    line += " " + words(stock_answer(entry[form])[1], nv[key][1])
            if entry[form]["invented"] or other["invented"]:
                line += " (INVENTED read)"
            d = found.setdefault(control, {"lines": [], "handler": entry.get("handler", "?")})
            d["lines"].append(line)
    for control, d in found.items():
        d["stock"], d["nvdriver"] = digests(control, stock[control], nv)
    return found, excluded


# Record.
def read_record(path):
    """{(control, chip): row} of the record TSV. Every rule of the format is checked."""
    rows, header = {}, False
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        cells = line.split("\t")

        def bad(what):
            raise Error(f"{path}:{number}: {what}")
        if not header:
            if cells != COLUMNS:
                bad(f"the header must be {' '.join(COLUMNS)}, separated by tabs")
            header = True
            continue
        if len(cells) != len(COLUMNS):
            bad(f"{len(cells)} cells instead of {len(COLUMNS)}")
        row = dict(zip(COLUMNS, cells))
        if not re.fullmatch(r"0x[0-9a-f]{8}", row["control"]):
            bad("control must be 0x and 8 lowercase hexadecimal digits")
        if not re.fullmatch(r"g[a-z][0-9]{3}", row["chip"]):
            bad("chip must be a name such as gm107")
        if row["verdict"] not in VERDICTS:
            bad(f"verdict must be one of {' '.join(VERDICTS)}")
        if not re.fullmatch(r"(\[[ODEI]\])+", row["evidence"]):
            bad("evidence must be labels such as [D][E]")
        if not all(row[c].strip() not in ("", "?") for c in ("judged_by", "source", "reason")):
            bad("judged_by, source and reason must be filled in")
        if not all(re.fullmatch(r"-|[0-9a-f]{12}", row[c]) for c in ("stock", "nvdriver")):
            bad("stock and nvdriver must be a 12 digit digest from the report, or -")
        key = (row["control"], row["chip"])
        if key in rows:
            bad(f"second row for {key[0]} {key[1]}")
        rows[key] = row
    if not header:
        raise Error(f"{path}: no header")
    return rows


def judge(difference, row):
    """Why a difference has to be looked at, or None when the judgement still stands."""
    if row is None:
        return "NEW"
    if "-" in (row["stock"], row["nvdriver"]):
        return "NO RECORDED REPLY"
    changed = [side for side in ("stock", "nvdriver") if row[side] != difference[side]]
    return f"CHANGED ({' and '.join(changed)} since judged {row['verdict']})" if changed else None


def report_chip(chip, found, excluded, record):
    """(lines, number of differences to look at)."""
    out, silent, open_count = [], collections.defaultdict(list), 0
    # A judged control that the GV100 filter drops is still looked at when its reply changed: a change in nvdriver that
    # also breaks GV100 must not make the row disappear.
    changed = {c: d for controls in excluded.values() for c, d in controls.items()
               if c not in found and (row := record.get((f"0x{c}", chip)))
               and (judge(d, row) or "").startswith("CHANGED")}
    for control, d in sorted([*found.items(), *changed.items()]):
        name = f"0x{control}"
        row = record.get((name, chip))
        why = judge(d, row)
        if why is None:
            silent[row["verdict"]].append(name)
            continue
        open_count += 1
        out.append(f"{chip} {name} {why}  handler {d['handler']}")
        out += [f"    {line}" for line in d["lines"]]
        if row:
            out.append(f"    was {row['verdict']} {row['evidence']}: {row['reason']} ({row['source']})")
        old = [row[c] for c in COLUMNS[2:7]] if row else ["?"] * 5
        out.append("    row: " + "\t".join([name, chip, *old, d["stock"], d["nvdriver"]]))
    out.append(f"{chip}: {open_count} to look at, {sum(map(len, silent.values()))} judged and unchanged ("
               + ", ".join(f"{v} {len(silent[v])}" for v in VERDICTS if v in silent) + ")")
    # Judged rows that must stay visible, also when the GV100 filter drops the control.
    dropped = {f"0x{c}" for controls in excluded.values() for c in controls} - {f"0x{c}" for c in {*found, *changed}}
    for verdict, text in (("REAL", "judged REAL and open"),
                          (PRESUMED, "PRESUMED harmless by a rule, NOT checked one by one (candidates)")):
        names = sorted({*silent.get(verdict, []), *(c for c in dropped if record.get((c, chip), {}).get("verdict") == verdict)})
        if names:
            out.append(f"{chip}: {text}: {' '.join(names)}")
    if "FIXED" in silent:
        out.append(f"{chip}: judged FIXED but still different on this tree: {' '.join(silent['FIXED'])}")
    for reason, controls in sorted(excluded.items()):
        never = sum((f"0x{c}", chip) not in record for c in controls)
        out.append(f"{chip}: left out, {reason}: {len(controls)}, {never} of them never judged")
    present = set(found).union(*excluded.values())
    gone = sorted(c for c, ch in record if ch == chip and c[2:] not in present)
    if gone:
        out.append(f"{chip}: recorded, no difference in this run: {' '.join(gone)}")
    return out, open_count


# Runs.
def load(path):
    return json.loads(Path(path).read_text())


def load_chip(directory):
    """compare() of the four files that `run` left for a chip."""
    d = Path(directory)
    return compare(load(d / "stock.json")["controls"], load(d / "nv.json"),
                   load(d / "gv100-stock.json")["controls"], load(d / "gv100-nv.json"))


def execute(command, log, **kw):
    with open(log, "w") as f:
        code = subprocess.run(command, stdout=f, stderr=subprocess.STDOUT, **kw).returncode
    if code:
        raise Error(f"{command[0]} failed with status {code}; see {log}")


def stock_side(chip, flags, out, log):
    execute([str(HERE / "nvx-exec"), "py", str(HERE / "ctldiff/stock_dump.py"), str(out), *flags], log)
    got = load(out)["chip"]
    if got.lower() != chip:
        raise Error(f"the stock world is {got}, not {chip}: give --trace of a {chip.upper()} board")


def scratch_tree(tree, directory, with_rom):
    """A copy of the nvdriver tree with the dump test appended; the original is not written."""
    tests = "src/nvidia/src/rmapi/gpu_tests.rs"
    if not (Path(tree) / tests).is_file():
        raise Error(f"--tree {tree}: not an nvdriver checkout, {tests} is missing")
    copy = Path(directory) / "tree"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(tree, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "target"))
    dump = (HERE / "ctldiff/dump.rs").read_text()
    if with_rom:
        dump = dump.replace("/*ACTIVATE*/", 'zz_activate_vbios(&mut node, &std::fs::read(std::env::var("CTL_ROM").unwrap()).unwrap());')
        dump = (HERE / "ctldiff/vbios.rs").read_text() + dump
    with open(copy / tests, "a") as f:
        f.write("\n" + dump)
    return copy


def nv_side(copy, target, boot0, pci, rom, out, log):
    env = dict(os.environ, CARGO_TARGET_DIR=str(target), CTL_DUMP=str(out), CTL_BOOT0=f"{boot0:x}", CTL_PCI=f"{pci:x}",
               CARGO_INCREMENTAL="0")
    env.pop("CTL_ROM", None)
    if rom:
        env["CTL_ROM"] = str(rom)
    execute(["cargo", "test", "-p", "nv-rs-core", "--lib", "zz_dump_controls"], log, cwd=copy, env=env)
    if not Path(out).is_file():
        raise Error(f"the dump test did not run; see {log}")


def cmd_run(ns):
    chip = ns.chip.lower()
    if chip == CONTROL_GROUP:
        raise Error("gv100 is the control group; it is run with every chip")
    boot0, pci, flags = CHIPS.get(chip, (None, None, []))
    boot0, pci = ns.boot0 or boot0, ns.pci or pci
    if not (boot0 and pci) or (chip not in CHIPS and not ns.trace):
        raise Error(f"{chip} has no built-in world: give --trace, --boot0 and --pci")
    flags = list(flags)
    for flag, value in (("--trace", ns.trace), ("--rom", ns.rom)):
        if value:
            if flag in flags:
                flags[flags.index(flag) + 1] = str(Path(value).resolve())
            else:
                flags += [flag, str(Path(value).resolve())]
    if ns.rom and "--trace" not in flags:
        raise Error("--rom needs --trace: nvx-exec takes another VBIOS only in the world of an mmiotrace")
    out = Path(ns.out).resolve()
    directory = out / chip
    shutil.rmtree(directory, ignore_errors=True)  # a failed run must not leave an older result behind
    directory.mkdir(parents=True)
    # The nvdriver side first: a tree that does not build is found in a minute. The control group has its own board,
    # so it never gets the image of --rom.
    gv_boot0, gv_pci, gv_flags = CHIPS[CONTROL_GROUP]
    copy = scratch_tree(ns.tree, out, False)
    nv_side(copy, out / "target", gv_boot0, gv_pci, None, directory / "gv100-nv.json", directory / "gv100-nv.log")
    if ns.rom:
        copy = scratch_tree(ns.tree, out, True)
    nv_side(copy, out / "target", boot0, pci, ns.rom and Path(ns.rom).resolve(), directory / "nv.json", directory / "nv.log")
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(stock_side, chip, flags, directory / "stock.json", directory / "stock.log"),
                pool.submit(stock_side, CONTROL_GROUP, gv_flags, directory / "gv100-stock.json", directory / "gv100-stock.log")]
        for job in jobs:
            job.result()
    (directory / "run.json").write_text(json.dumps({"tree": str(Path(ns.tree).resolve()), "stock_flags": flags,
                                                    "rom": ns.rom, "boot0": boot0, "pci": pci}) + "\n")
    found, _ = load_chip(directory)
    (directory / "diff.tsv").write_text("control\tchip\thandler\tstock\tnvdriver\tforms\n" + "".join(
        f"0x{c}\t{chip}\t{d['handler']}\t{d['stock']}\t{d['nvdriver']}\t{'; '.join(d['lines'])}\n" for c, d in found.items()))
    print(f"{chip}: {len(found)} controls differ where GV100 agrees; {directory / 'diff.tsv'}")
    return 0


def cmd_report(ns):
    record = read_record(ns.record)
    present = sorted(p.parent.name for p in Path(ns.out).glob("*/run.json"))
    chips = [c.lower() for c in ns.chip] or present
    if not chips or set(chips) - set(present):
        raise Error(f"--out {ns.out}: no finished run for {', '.join(set(chips) - set(present)) or 'any chip'}")
    total = 0
    for chip in chips:
        lines, count = report_chip(chip, *load_chip(Path(ns.out) / chip), record)
        print("\n".join(lines))
        total += count
    return 1 if total else 0


def main(argv=None):
    number = lambda text: int(text, 16)
    top = argparse.ArgumentParser(prog="nvx-ctldiff", description=__doc__, epilog=LIMITS,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = top.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="produce both sides for a chip and for GV100 (9 minutes with the V100 VBIOS, else more than 30)", epilog=LIMITS,
                         formatter_class=argparse.RawDescriptionHelpFormatter)
    run.add_argument("chip", help=f"{', '.join(c for c in CHIPS if c != CONTROL_GROUP)}, or another with --trace --boot0 --pci")
    run.add_argument("--tree", required=True, help="nvdriver tree; it is copied, not written")
    run.add_argument("--out", required=True, help="folder for the results and the build")
    run.add_argument("--trace", help="stock: mmiotrace of the board (see nvx-exec --trace)")
    run.add_argument("--rom", help="VBIOS of the board, given to both sides")
    run.add_argument("--boot0", type=number, help="nvdriver: PMC_BOOT_0, hexadecimal")
    run.add_argument("--pci", type=number, help="nvdriver: device and vendor id, for example 138010de")
    run.set_defaults(function=cmd_run)
    report = sub.add_parser("report", help="differences without a judgement, or with a reply that changed since it",
                            epilog=LIMITS + "\nExit status: 0 nothing to look at, 1 something, 2 error. To record a judgement, "
                            "copy the `row:` line into the record and fill in the ? cells.",
                            formatter_class=argparse.RawDescriptionHelpFormatter)
    report.add_argument("--out", required=True, help="the folder that `run` wrote")
    report.add_argument("--chip", action="append", default=[], help="default: every chip in --out")
    report.add_argument("--record", default=str(RECORD))
    report.set_defaults(function=cmd_report)
    ns = top.parse_args(argv)
    try:
        return ns.function(ns)
    except (Error, OSError, ValueError, KeyError) as e:
        print(f"nvx-ctldiff: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
