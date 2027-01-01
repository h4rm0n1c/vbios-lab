#!/usr/bin/env python3
"""Do vbios-lab's tables of a Pascal VBIOS agree with what stock 580.178.04 answers from it?

usage: nvx-pascal ROM [ROM ...] [--jobs N]

For each file: the world of `nvx-exec --chip GP10x --rom FILE` (the public Tesla P40 recording; README.md, "Pascal"), five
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

THERMAL_POLICY, THERMAL_CHANNEL, POWER_SENSORS, POWER_MONITOR, POWER_POLICY = 0x2080852a, 0x2080853a, 0x2080a610, 0x2080a612, 0x2080a618
CONTROLS = (THERMAL_POLICY, THERMAL_CHANNEL, POWER_SENSORS, POWER_MONITOR, POWER_POLICY)
PMGR, MONITOR_ON = 0x22e8, 0x5a1  # OBJGPU: pointer to Pmgr; Pmgr: the monitor runs. Without it stock's reply to POWER_MONITOR is empty
INA3221 = 0x4e  # the device type of a sensor, in stock's record and in the VBIOS table


# ---- inside the world: `nvx-exec py` runs this file with the world as `w` --------------------------------------------

def dump(world, x, out):
    """Stock's replies to CONTROLS, and what the reader must know about the world."""
    controls, replies = world.controls(), {}
    for number in CONTROLS:
        size, _handler = controls[number]
        world.checkpoint()
        if number == POWER_MONITOR:  # the start leaves it off without a PMU that runs; the channels are there from the VBIOS
            world.E.cpu.mem_write(world.E.q(world.gpu + PMGR) + MONITOR_ON, b"\1")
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
    table = profile.get(section) or {}
    used = {e.get("index", i): e for i, e in enumerate(table.get("entries") or []) if not e.get("skipped_by_stock")}
    added = table.get("added_by_stock")  # a policy that stock makes itself on a few boards
    return used | {added["policy"]: used[added["copy_of"]]} if added else used


def power_policy(data, profile):
    """(stock's values, vbios-lab's values). Reply: mask at 4, record i at 0x58 + i * 0xe4: min, rated, max at 8, 12, 16 (mW or mA)."""
    stock = {i: tuple(u32(data, 0x58 + i * 0xe4 + at) for at in (8, 12, 16)) for i in bits(u32(data, 4))}
    ours = {i: (e["min"], e["rated"], e["max"]) for i, e in entries(profile, "power").items()}
    return stock, ours


def power_policy_fields(data, profile):
    """Everything else that the power policy reply repeats from the VBIOS: header, each policy by class, relationship and violation rows.
    Keys "header", "policy I", "relationship I", "violation I". Layout: stock _nv051701rm and the record writers it calls."""
    u8, table = lambda b, at: b[at], profile.get("power") or {}
    if not u32(data, 4):                               # no policy at all: a start that failed, not agreement
        return {}, {}
    header, new, one = table.get("header") or {}, (table.get("version") or 0) >= 0x30, 4096
    names = ("rtp_index", "tgp_index", "mxm_index", "d_notifier_index", "power_target_index", "power_target_floor_index", "smbus_index")
    stock = {"header": {n: u8(data, 0x44 + i) for i, n in enumerate(names) if n in header}}
    stock["header"].update({f"D{k + 2}": u32(data, 0x2160 + 8 * k) for k in range(4) if "external_power_limits" in header})
    ours = {"header": {n: header[n] for n in stock["header"] if n in header} | dict(header.get("external_power_limits") or {})}
    if "added_by_stock" in table:
        ours["header"]["power_target_index"] = table["added_by_stock"]["policy"]
    if new:
        more = {"base_sample_period": u16(data, 0x30), "min_client_sample_period": u16(data, 0x32), "low_sampling_multiplier": u8(data, 0x34)}
        stock["header"].update(more)
        ours["header"].update({n: header.get(n) for n in more})
    for i, e in entries(profile, "power").items():
        r, cls = data[0x58 + i * 0xe4:0x58 + (i + 1) * 0xe4], e["class"]
        # stock numbers the classes anew; classes 6 and 8 are in no image that was run, so their number is not known
        s = {"version": r[0], "class": {0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 0xb: 10}.get(r[4], cls if cls in (6, 8) else "?"), "channel_index": r[5], "limit_unit": ("mW", "mA")[r[6]] if r[6] < 2 else r[6], "battery_limit": u32(r, 0x18)}
        w = {"version": table["version"] & 0xf0, "class": cls, "channel_index": e["channel_index"], "limit_unit": e["limit_unit"], "battery_limit": e.get("battery_limit", 0xffffffff)}
        part = e.get("integral") or {}
        s["integral"] = [r[0x20], r[0x21], u16(r, 0x22) / one, u16(r, 0x24) / one]
        w["integral"] = [part.get(n, 0) for n in ("past_samples", "next_samples", "ratio_min", "ratio_max")]
        if new:
            s["sample_multiplier"], w["sample_multiplier"] = r[0xd8], e["sample_multiplier"]
            s["filter"] = {0: None, 1: "block", 2: "moving_average", 3: "iir"}.get(r[0xd9], r[0xd9])
            w["filter"] = (e.get("filter") or {}).get("type")
        if cls == 1:
            s.update(relationships=[r[0x65], r[0x66]], static=[r[0x67], u32(r, 0x84)], second=[u16(r, 0x6a), u16(r, 0x6c)] if r[0x68] else None,
                     step_limits=[x for x in (u32(r, 0x88 + 4 * k) for k in range(5)) if x])
            by_channel = "static_channel_index" in e
            w.update(relationships=e["relationships"], static=[int(by_channel), e["static_channel_index" if by_channel else "static_power"]],
                     second=e.get("second_relationship_range"), step_limits=e.get("step_limits", []))
        elif cls in (4, 8):
            s["relationship_range"], w["relationship_range"] = [r[0x28], r[0x29]], e["relationship_range"]
        elif cls == 5:
            s.update(threshold_index=r[0x28], low=[r[0x29], u16(r, 0x2c)] if r[0x2a] else None)
            w.update(threshold_index=e["threshold_index"], low=[e["low_threshold_index"], e["low_threshold_value"]] if "low_threshold_index" in e else None)
        elif cls in (2, 3, 6, 10):
            s.update(step_limits=[u32(r, 0x2c)] if u32(r, 0x2c) else [], full_deflection_limit=bool(r[0x30]))
            w.update(step_limits=e.get("step_limits", []), full_deflection_limit=e.get("full_deflection_limit", False))
            if cls == 2:
                s["leakage_index"], w["leakage_index"] = r[0x34], e["leakage_index"]
            elif cls == 3:
                s["scale"], w["scale"] = u16(r, 0x34) / one, e["scale"]
            elif cls == 10:
                s["rails"] = [[r[0x36 + k], r[0x37 + k]] for k in (0, 2) if r[0x36 + k] != 0xff]
                w["rails"] = [[x["channel_index"], x["leakage_index"]] for x in e["rails"]]
        stock[f"policy {i}"], ours[f"policy {i}"] = s, w
    for i in bits(u32(data, 0x1cd8)):
        r = data[0x1cdc + i * 0x24:0x1cdc + (i + 1) * 0x24]
        stock[f"relationship {i}"] = {"policy_index": r[1], "weight": u16(r, 6) / one} if r[0] == 0 else \
            {"policy_index": r[1], "byte2": r[5], "gpio_function": u32(r, 8), "pwm_frequency_hz": u32(r, 0x10), "byte9": r[0x20]}
    for row in table.get("relationships") or []:
        ours[f"relationship {row['index']}"] = {k: v for k, v in row.items() if k not in ("index", "type", "flag", "percent_1", "percent_2")}
    for i in bits(u32(data, 0x2180)):
        stock[f"violation {i}"] = {"bytes": list(data[0x2185 + 6 * i:0x218a + 6 * i])}
    for row in table.get("violations") or []:
        ours[f"violation {row['index']}"] = {"bytes": [row["flag_bit3"], row["byte1"], row["byte2"], row["word9"] & 0xff, row["word9"] >> 8]}
    return stock, ours


def power_topology(data, profile):
    """The power monitor reply: header, channel i at 0x1c + i * 0x13c, relationship i at 0x27a0 + i * 0x30 with its mask at 0x279c. Layout: stock _nv058589rm and
    the record writers it calls."""
    table = profile.get("power_topology") or {}
    new, s32 = (table.get("version") or 0) >= 0x20, lambda b, at: struct.unpack_from("<i", b, at)[0]
    if not data[0]:
        return {}, {}
    header, one = table.get("header") or {}, 4096
    total, period = header.get("total_board_channel_index"), header.get("sampling_period_ms", 100)
    stock = {"header": {"total": data[0x10] if u32(data, 0xc) else None, **({"period": u16(data, 0x18)} if new else {})}}
    ours = {"header": {"total": total, **({"period": period} if new else {})}}
    for i in bits(u32(data, 8)):
        r = data[0x1c + i * 0x13c:0x1c + (i + 1) * 0x13c]
        kind = {0: "default", 1: "summation", 2: "estimation", 3: "sensor", 4: "pstate_estimation_lut", 5: "sensor_client_aligned"}.get(r[0], r[0])
        s = {"kind": kind, "rail": r[1], "voltage": u32(r, 4), "power": [u32(r, 0xc) / one, s32(r, 0x10)], "current": [u32(r, 0x18) / one, s32(r, 0x1c)]}
        if kind in ("summation", "sensor", "sensor_client_aligned"):
            s["pair"] = [r[0x21], r[0x22]]
        elif kind == "pstate_estimation_lut":
            s["pstates"] = [[u32(r, at), u32(r, at + 4)] for at in (0x24, 0x34)]          # mask of the P-state: bit 8 = P8
        stock[f"channel {i}"] = s
    for i, e in ((i, e) for i, e in enumerate(table.get("channels") or []) if not e.get("skipped_by_stock")):
        w = {"kind": e["kind"] or {6: 7, 7: 8}.get(e["type"]), "rail": e["rail"], "voltage": e.get("fixed_voltage_uv", 0),
             "power": [e.get("power_slope", 1.0), e.get("power_offset_mw", 0)], "current": [e.get("current_slope", 1.0), e.get("current_offset_ma", 0)]}
        if "sensor_index" in e:
            w["pair"] = [e["sensor_index"], e["provider_index"]]
        elif "relationship_range" in e:
            w["pair"] = e["relationship_range"]
        elif "pstates" in e:
            w["pstates"] = [[1 << 15 - x["pstate_id"] if x["pstate_id"] < 16 else None, x.get("power_mw", x.get("index"))] for x in e["pstates"]]
        ours[f"channel {i}"] = w
    for i in bits(u32(data, 0x279c)):
        r = data[0x27a0 + i * 0x30:0x27a0 + (i + 1) * 0x30]
        values = {0: lambda: [s32(r, 8) / one], 1: lambda: list(r[5:9]), 2: lambda: list(r[5:7]), 3: lambda: [r[5]] + [s32(r, 8 + 4 * k) for k in range(6)],
                  5: lambda: list(r[5:8]) + [u32(r, 8 + 4 * k) for k in range(10)], 6: lambda: [r[0xc], u16(r, 0xe)]}.get(r[0], list)
        stock[f"relationship {i}"] = {"channel": r[1], "kind": r[0], "values": values()}
    for i, e in ((i, e) for i, e in enumerate(table.get("relationships") or []) if not e.get("skipped_by_stock")):
        kind = {1: 0, 2: 1, 3: 2, 4: 3, 6: 5, 7: 6}[e["type"]]
        values = {0: lambda: [e["weight"]], 1: lambda: [e["total_phases"], e["static_phases"], *e["balance_policy_relationships"]],
                  2: lambda: [e["balance_policy_relationship"], int(e["primary"])], 3: lambda: [e["regulator_type"], *e["coefficients"]],
                  5: lambda: [e["byte_d2"], e["d2_bits8_9"] & 1, e["d2_bits8_9"] >> 1, *e["dwords"]], 6: lambda: [e["byte_d2"], e["d2_high"] & 0xffff]}[kind]
        ours[f"relationship {i}"] = {"channel": e["channel_index"], "kind": kind, "values": values()}
    return stock, ours


def thermal_policy(data, profile):
    """Reply: mask at 4, policy i at 0x38 + i * 0x6c: min, default, max at 8, 12, 16 in 1/256 degrees C."""
    stock = {i: tuple(struct.unpack_from("<i", data, 0x38 + i * 0x6c + at)[0] for at in (8, 12, 16)) for i in bits(u32(data, 4))}
    ours = {i: tuple(round(e[k] * 256) for k in ("limit_min_c", "limit_rated_c", "limit_max_c"))
            for i, e in entries(profile, "thermal_policy").items()}
    return stock, ours


def thermal_channel(data, profile):
    """Reply: mask at 4, primary channels at 0x24, channel i at 0x30 + i * 0x2c: class, type, location, GPU; scale and offset in 1/256 at 0x14 and
    0x18 (from the Thermal Adjustment table), flags at 0x22, device and its provider at 0x24."""
    table, s32 = profile.get("thermal_channel") or {}, lambda b, at: struct.unpack_from("<i", b, at)[0]
    adjust = {e.get("channel_index"): e for e in (profile.get("thermal_adjustment") or {}).get("entries") or []}
    if not u32(data, 4):
        return {}, {}
    types = ("GPU_AVG", "GPU_MAX", "BOARD", "MEMORY", "PWR_SUPPLY")
    stock = {"header": {t: None if data[0x24 + k] == 0xff else data[0x24 + k] for k, t in enumerate(types)}}
    ours = {"header": (table.get("header") or {}).get("primary_channels")}
    for i in bits(u32(data, 4)):
        r = data[0x30 + i * 0x2c:0x30 + (i + 1) * 0x2c]
        stock[f"channel {i}"] = {"type": types[r[1]], "location": ("internal", "external")[r[2]], "gpu": r[3], "scale": s32(r, 0x14) / 256, "offset_c": s32(r, 0x18) / 256,
                                 "device": [r[0x24], r[0x25]], "flags": r[0x22]}
    for i, e in entries(profile, "thermal_channel").items():
        a = adjust.get(i, {})
        ours[f"channel {i}"] = {"type": e["channel_type"], "location": e["location"], "gpu": e["target_gpu"], "scale": a.get("scale", 1.0), "offset_c": a.get("offset_c", 0),
                                "device": [e["device_index"], e["provider_index"]], "flags": e["flags"]}
    return stock, ours


def ina3221(data, profile):
    """Reply: mask at 8, device i at 0x10 + i * 0x3dc: type at 0; of an INA3221 also the three shunts in 1/256 mOhm at 0x12,
    its configuration word at 0x18, Mask/Enable word, GPIO function, and slope and offset of the current. Every device is in the mask; those of another type are compared by that alone."""
    stock, ours = {}, {}
    for i in bits(u32(data, 8)):
        at = 0x10 + i * 0x3dc
        stock[i] = ((u32(data, at), tuple(u16(data, at + o) for o in (0x12, 0x14, 0x16)), u16(data, at + 0x18),
                     u16(data, at + 0x1a), data[at + 0x1c], u16(data, at + 0x1e) / 4096, u16(data, at + 0x20))
                    if u32(data, at) == INA3221 else "another type")
    for i, e in entries(profile, "power_sensors").items():
        device = (e.get("device") or {}).get("type")
        ours[i] = (device, tuple(e.get("shunt_raw") or ()), e.get("config"), e.get("mask_enable", 0), e.get("gpio_function", 0),
                   e.get("current_slope", 1.0), e.get("current_offset_raw", 0)) if device == INA3221 else "another type"
    return stock, ours


TABLES = (("power policy", POWER_POLICY, power_policy), ("power policy fields", POWER_POLICY, power_policy_fields), ("power topology", POWER_MONITOR, power_topology),
          ("temperature policy", THERMAL_POLICY, thermal_policy), ("thermal channels", THERMAL_CHANNEL, thermal_channel), ("INA3221 sensors", POWER_SENSORS, ina3221))


def differences(stock, ours):
    """{entry: (stock, vbios-lab)} of the entries that are not equal; of an entry with names only the names that are not equal."""
    out = {}
    for k in sorted({*stock, *ours}, key=str):
        s, o = stock.get(k, "none"), ours.get(k, "none")
        if s != o:
            if isinstance(s, dict) and isinstance(o, dict):
                names = [n for n in {**s, **o} if s.get(n, "none") != o.get(n, "none")]
                s, o = ({n: x.get(n, "none") for n in names} for x in (s, o))
            out[k] = s, o
    return out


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
        differ = [f"{i if isinstance(i, str) else f'entry {i}'}: stock {s}, vbios-lab {o}" for i, (s, o) in differences(stock, ours).items()]
        detail = "; ".join(differ) if differ else f"{len(stock)} entries" + (
            "" if any(isinstance(i, str) for i in stock) else f", mask {sum(1 << i for i in stock):#x}")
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
