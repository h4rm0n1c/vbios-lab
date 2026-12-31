#!/usr/bin/env python3
"""Do vbios-lab's tables of a Pascal VBIOS agree with what stock 580.178.04 answers from it?

usage: nvx-pascal ROM [ROM ...] [--jobs N]

For each file: the world of `nvx-exec --chip GP10x --rom FILE` (the public Tesla P40 recording; README.md, "Pascal"), four
RM controls of it, and the same tables as vbios-lab decodes them. One line for each table and image: equal, different, or
no answer. Every expected value is stock's reply. vbios-lab's decode is what is tested, never the source of a value.
The first run for an image builds its world (minutes); at most 3 are built at a time.

GP107 (GTX 1050, 1050 Ti) does not work yet: its tables are never called equal.

Exit status: 0 all equal, 1 a table differs, stock gave no answer or the chip does not work yet, 2 an image could not be run.
"""
import argparse, concurrent.futures, json, os, struct, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = 3  # a world takes 1 GB and one core while it is built

THERMAL_POLICY, THERMAL_CHANNEL, POWER_SENSORS, POWER_POLICY = 0x2080852a, 0x2080853a, 0x2080a610, 0x2080a618
CONTROLS = (THERMAL_POLICY, THERMAL_CHANNEL, POWER_SENSORS, POWER_POLICY)
INA3221 = 0x4e  # the device type of a sensor, in stock's record and in the VBIOS table


# ---- inside the world: `nvx-exec py` runs this file with the world as `w` --------------------------------------------

def dump(world, x, out):
    """Stock's replies to CONTROLS, and what the reader must know about the world."""
    controls, replies = world.controls(), {}
    for number in CONTROLS:
        size, _handler = controls[number]
        world.checkpoint()
        rec = x.send_watched(world, f"{number:#x}", [f"buf:{size:#x}"], 20.0)
        status = rec.get("return", 0xffffffff) & 0xffffffff
        replies[f"{number:#x}"] = dict(data=rec["buffers"][0][1].hex() if rec["ok"] and not status and rec["buffers"] else None,
                                       why=rec["stop"] if not rec["ok"] else f"status {status:#x}" if status else "",
                                       doubt=x.start_doubt(world, rec))
        world.rewind()
    about = dict(chip=world.chip, not_working=world.pascal_warning(), label=world.pascal_label() if world.pascal else world.trace)
    Path(out).write_text(json.dumps(dict(about=about, replies=replies)))


# ---- the comparison: stock's reply bytes against vbios-lab's profile of the same file -------------------------------

def u16(b, at):
    return struct.unpack_from("<H", b, at)[0]


def u32(b, at):
    return struct.unpack_from("<I", b, at)[0]


def bits(mask):
    return [i for i in range(32) if mask >> i & 1]


def entries(profile, section):
    """{index: entry} of the entries of a table that stock builds objects from, as vbios-lab says it."""
    rows = (profile.get(section) or {}).get("entries") or []
    return {e.get("index", i): e for i, e in enumerate(rows) if not e.get("skipped_by_stock")}


def power_policy(data, profile):
    """(stock's values, vbios-lab's values). Reply: mask at 4, record i at 0x58 + i * 0xe4: min, rated, max at 8, 12, 16 (mW or mA)."""
    stock = {i: tuple(u32(data, 0x58 + i * 0xe4 + at) for at in (8, 12, 16)) for i in bits(u32(data, 4))}
    ours = {i: (e["min"], e["rated"], e["max"]) for i, e in entries(profile, "power").items()}
    return stock, ours


def thermal_policy(data, profile):
    """Reply: mask at 4, policy i at 0x38 + i * 0x6c: min, default, max at 8, 12, 16 in 1/256 degrees C."""
    stock = {i: tuple(struct.unpack_from("<i", data, 0x38 + i * 0x6c + at)[0] for at in (8, 12, 16)) for i in bits(u32(data, 4))}
    ours = {i: tuple(round(e[k] * 256) for k in ("limit_min_c", "limit_rated_c", "limit_max_c"))
            for i, e in entries(profile, "thermal_policy").items()}
    return stock, ours


def channel_mask(data, profile):
    """Reply: the mask of thermal channels at 4."""
    return {i: True for i in bits(u32(data, 4))}, {i: True for i in entries(profile, "thermal_channel")}


def ina3221(data, profile):
    """Reply: mask at 8, device i at 0x10 + i * 0x3dc: type at 0; of an INA3221 also the three shunts in 1/256 mOhm at 0x12
    and its configuration word at 0x18. Every device is in the mask; those of another type are compared by that alone."""
    stock, ours = {}, {}
    for i in bits(u32(data, 8)):
        at = 0x10 + i * 0x3dc
        stock[i] = ((u32(data, at), tuple(u16(data, at + o) for o in (0x12, 0x14, 0x16)), u16(data, at + 0x18))
                    if u32(data, at) == INA3221 else "another type")
    for i, e in entries(profile, "power_sensors").items():
        device = (e.get("device") or {}).get("type")
        ours[i] = (device, tuple(e.get("shunt_raw") or ()), e.get("config")) if device == INA3221 else "another type"
    return stock, ours


TABLES = (("power policy", POWER_POLICY, power_policy), ("temperature policy", THERMAL_POLICY, thermal_policy),
          ("channel mask", THERMAL_CHANNEL, channel_mask), ("INA3221 sensors", POWER_SENSORS, ina3221))


def compare(replies, profile, not_working=""):
    """[(table, "equal" | "different" | "no answer" | "not usable", detail)]. not_working: this chip's start is not good enough, so no
    table of it counts as equal. A reply that stock's start makes doubtful (start_doubt) says so. A reply without one entry answers nothing: a world whose start
    failed gives such replies, and they must not count as agreement."""
    out = []
    for name, number, read in TABLES:
        reply = replies[f"{number:#x}"]
        stock, ours = read(bytes.fromhex(reply["data"]), profile) if reply["data"] else ({}, {})
        if not stock:
            out.append((name, "no answer", reply["why"] or "stock's reply holds no entry"))
            continue
        differ = [f"entry {i}: stock {stock.get(i, 'none')}, vbios-lab {ours.get(i, 'none')}"
                  for i in sorted({*stock, *ours}) if stock.get(i) != ours.get(i)]
        detail = "; ".join(differ) if differ else f"{len(stock)} entries, mask {sum(1 << i for i in stock):#x}"
        if reply.get("doubt"):
            detail += "\n      " + reply["doubt"]
        out.append((name, "different" if differ else "not usable" if not_working else "equal", detail))
    return out


# ---- the command -----------------------------------------------------------------------------------------------------

def lab_root():
    return Path(os.environ.get("NVX_VBIOSLAB") or HERE.parent)


def chip_of(rom):
    """The chip of a VBIOS file, by the PCI device id of its first expansion ROM."""
    sys.path.insert(0, str(lab_root() / "vbioslab"))
    try:
        import catalogue, inventory
        record = inventory.describe_bytes(Path(rom).read_bytes())
        return catalogue.lookup(int(record["device"].split(":")[1], 16))["chip"] if record.get("device") else "unknown"
    finally:
        sys.path.pop(0)


def run(rom, chip, folder, number):
    """(about, [(table, verdict, detail)]) of one image, or an error text."""
    replies, profile = folder / f"{number}.replies.json", folder / f"{number}.profile.json"
    world = [str(HERE / "nvx-exec"), "py", str(Path(__file__).resolve()), str(replies), "--chip", chip, "--rom", str(rom)]
    decode = [sys.executable, "-B", "-m", "vbioslab", "profile", str(rom), "--json", str(profile)]
    for command, cwd, made in ((world, None, replies), (decode, lab_root(), profile)):
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
        if done.returncode or not made.is_file():
            return (done.stderr.strip() or done.stdout.strip() or f"exit status {done.returncode}").splitlines()[-1]
    got = json.loads(replies.read_text())
    return got["about"], compare(got["replies"], json.loads(profile.read_text()), got["about"]["not_working"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", nargs="+", help="VBIOS files of GP102, GP104 or GP106 boards (GP107 does not work yet)")
    ap.add_argument("--jobs", type=int, default=JOBS, choices=range(1, JOBS + 1))
    ns = ap.parse_args(argv)
    worst = 0
    with tempfile.TemporaryDirectory(dir=os.environ.get("CSA_SCRATCH")) as scratch:
        with concurrent.futures.ThreadPoolExecutor(ns.jobs) as pool:
            def one(job):
                number, rom = job
                path = Path(rom).resolve()
                if not path.is_file():
                    return "no such file"
                chip = chip_of(path)
                return run(path, chip, Path(scratch), number)
            for rom, result in zip(ns.rom, pool.map(one, enumerate(ns.rom))):
                if isinstance(result, str):
                    print(f"{Path(rom).name}: NOT RUN: {result}", flush=True)
                    worst = 2
                    continue
                about, rows = result
                label = about["label"].replace("\n", "\n  ")
                print(f"{Path(rom).name} ({about['chip']})\n  {label}")
                for name, verdict, detail in rows:
                    print(f"  {name:<19} {verdict:<10} {detail}")
                    worst = max(worst, 0 if verdict == "equal" else 1)
                sys.stdout.flush()
    return worst


if __name__ == "__main__":
    if "w" in globals():        # run by `nvx-exec py`
        dump(w, X, sys.argv[1])  # noqa: F821
    else:
        raise SystemExit(main())
