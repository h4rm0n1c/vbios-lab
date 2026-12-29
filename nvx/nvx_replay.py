#!/usr/bin/env python3
"""nvx-replay: send every recorded program request to nvdriver's host node and to the stock 580.178.04 driver (executed offline),
rank the differences by the program that sends the request, and say what a change of nvdriver made worse or better.

  nvx-replay run --tree CLONE                    differences of that tree, ranked
  nvx-replay run --tree CLONE --base COMMIT      the same, plus what got worse, better or changed; exit status 1 for worse rows
  nvx-replay requests                            where the requests come from, and how many
"""
import argparse, collections, contextlib, fcntl, hashlib, json, os, re, shutil, subprocess, sys, time, typing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "replay")]
import collect
import nvx_ctldiff as cd

where = cd.nvx_where
CACHE = Path(os.environ.get("NVX_REPLAY_CACHE", Path.home() / ".cache/nvx/replay"))
TARGETS = Path(os.environ.get("NVX_TARGETS", Path.home() / ".cache/nvx/t"))
REQUESTS, NAMES = HERE / "replay/requests.tsv", HERE / "replay/names.json"
SENDERS = ["CUDA", "Vulkan", "nvidia-smi", "UVM", "OpenGL", "other"]
PART = 260  # requests for one job
# The boards: nvx-ctldiff's PMC_BOOT_0 and PCI id, the offline world, and the VBIOS that nvdriver's node gets.
P40_ROM, V100 = where.P40_ROM, where.V100
BOARDS = {
    "GM107": dict(cd="gm107", flags=[], rom=where.GM107_ROM),
    # The two fuses that the P40 trace lacks are set as in the other P40 work (floorsweeping of a real board reads 1).
    "GP102": dict(cd="gp102", rom=P40_ROM, flags=["--trace", str(where.P40_TRACE),
                                                  "--rom", str(P40_ROM), "--assume", "21c04=1", "--assume", "21434=1"]),
    # Registers of a V100-SXM2 (nvdriver's trace), and on both sides the VBIOS of another V100, because the
    # traced card's own is incomplete. A reply that comes from a VBIOS table is that other card's.
    "GV100": dict(cd="gv100", rom=V100 / "OTHER-CARD.rom", flags=[
        "--trace", str(V100 / "v100-b3.mmiotrace"), "--rom", str(V100 / "OTHER-CARD.rom"), "--patience", "128",
        *(x for a in ("d640=0x4000 502608=0x40007 50a608=0x40007 512608=0x40007 51a608=0x40006 522608=0x40007 52a608=0x40006 "
                      "10a0a4=0x200").split() for x in ("--assume", a))]),
}
# What the driver takes from registers after the first open, and only trees from a certain age have:
# (file under src/nvidia/src, text that must be in it, statement for the test).
# `board`: the BARs (base and size of 0, 1 and 3) and the memory size of the offline world, which stock's own replies name.
FACTS = [
    ("rmapi/gpu.rs", "pub vbios_boost_caps: Option", "if facts.is_pre_gsp() { let chip = [facts.arch()[0], facts.arch()[1]]; facts.vbios_boost_caps = super::nvml_ctrl::read_prom_boost_caps(chip, |at| rom.as_ref().map(|f| { let s = f.windows(2).position(|w| w == [0x55, 0xaa]).unwrap_or(0); let o = s + (at - 0x30_0000) as usize; u32::from_le_bytes([0, 1, 2, 3].map(|i| f.get(o + i).copied().unwrap_or(0))) })); }"),
    ("rmapi/gpu.rs", "pub vbios_no_pwr_limit: bool", "{ let prom = |at: u64| rom.as_ref().map(|f| { let s = f.windows(2).position(|w| w == [0x55, 0xaa]).unwrap_or(0); let o = s + (at - 0x30_0000) as usize; u32::from_le_bytes([0, 1, 2, 3].map(|i| f.get(o + i).copied().unwrap_or(0))) }); let none = super::nvml_ctrl::read_prom_vbios_pwr_limits(|at| prom(at).unwrap_or(0)).is_none(); facts.vbios_no_pwr_limit = matches!(facts.arch()[0], 0x110 | 0x120 | 0x130) && none && super::nvml_ctrl::try_read_prom_vbios_no_pwr_limit(prom) == Some(true); }"),
    ("rmapi/gpu.rs", "pub maxwell_thermal_limits: Option", "facts.maxwell_thermal_limits = super::maxwell_therm::MaxwellThermalLimits::read(facts.arch()[0], try_rd);"),
    ("rmapi/gpu.rs", "pub vbios_max_clocks: Option", "{ let prom = |at: u64| rom.as_ref().map(|f| { let s = f.windows(2).position(|w| w == [0x55, 0xaa]).unwrap_or(0); let o = s + (at - 0x30_0000) as usize; u32::from_le_bytes([0, 1, 2, 3].map(|i| f.get(o + i).copied().unwrap_or(0))) }); let chip = [facts.arch()[0], facts.arch()[1]]; facts.vbios_max_clocks = super::nvml_ctrl::read_prom_max_clocks(chip, prom); facts.vbios_no_customer_boost = super::nvml_ctrl::read_prom_no_customer_boost(chip, prom) == Some(true); }"),
    ("rmapi/gpu.rs", "pub struct PciBars", "facts.bars = Some(super::gpu::PciBars { bar0: board[0], bar0_size: board[1], bar1: board[2], "
     "bar1_size: board[3], bar2: board[4], bar2_size: board[5] });"),
    ("rmapi/gpu.rs", "pub video: Option<VideoRegion>", "facts.video = Some(super::memory::VideoRegion { base: 0x1000_0000, last: board[6] - 1 });"),
    ("rmapi/gpu.rs", "pub vram_total_bytes: u64", "facts.vram_total_bytes = board[6];"),
    ("rmapi/gpu.rs", "pub fn from_registers(boot0: u32, words: &[u32; Self::REGISTERS.len()]) -> Option<Self>",
     "facts.fb_geo = super::gpu::FbGeometry::from_registers(facts.boot0, &super::gpu::FbGeometry::REGISTERS.map(|at| rd(u64::from(at))));"),
    ("rmapi/l2_layout.rs", "pub fn read(architecture: u32", "facts.l2_layout = super::l2_layout::L2Layout::read(facts.arch()[0], try_rd);"),
    ("rmapi/nvml_ctrl.rs", "pub struct ThermalEventRegs", "facts.thermal_event_regs = if facts.arch()[0] == 0x130 { super::nvml_ctrl::ThermalEventRegs::read_with(try_rd) } else { None };"),
]
# The facts that the rest of nvdriver's start takes (kernel/rmapi_node.rs `read_vbios_facts` and `activate_legacy_runtime`),
# in the form of FACTS. They go in after ACTIVATE. `word` reads the VBIOS file, `known` a register that the world has.
def table_fact(name, kind, reader):
    return (f"let mut table = std::boxed::Box::new(super::nvml_ctrl::{kind}::EMPTY); if super::nvml_ctrl::{reader}(word, &mut table) "
            f"{{ facts.{name} = Some(super::nvml_ctrl::VbiosTableRef::Static(&*std::boxed::Box::leak(table))); }}")


# A GV100 start reads no thermal policy or channel table.
PRE_VOLTA = "matches!(facts.arch()[0], 0x110 | 0x120 | 0x130)"
LATE = [
    # The ids of PCI configuration space, not those that the VBIOS file holds.
    ("rmapi/gpu.rs", "pub pci_subsystem_id", "if let Some(id) = known(0x8_802c) { facts.pci_subsystem_id = id; }"),
    ("rmapi/gpu.rs", "pub fn refresh_tesla_clocks",
     "facts.refresh_tesla_clocks(|at| Some(word(at)), std::boxed::Box::leak(std::boxed::Box::new(super::nvml_ctrl::VbiosTeslaClocks::EMPTY)));"),
    ("rmapi/nvml_ctrl.rs", "pub fn read_prom_vbios_thermal_policy_into",
     "if " + PRE_VOLTA + " { " + table_fact("vbios_thermal_policy", "VbiosThermalPolicy", "read_prom_vbios_thermal_policy_into") + " }"),
    # A P100 keeps the ACPI device table; on another Maxwell or Pascal a missing channel table is an empty one.
    ("rmapi/nvml_ctrl.rs", "pub fn read_prom_vbios_thermal_channel_into",
     "if " + PRE_VOLTA + " && facts.arch()[0..2] != [0x130, 0] { facts.vbios_thermal_channel = "
     "Some(super::nvml_ctrl::VbiosTableRef::Static(&super::nvml_ctrl::VbiosThermalChannel::EMPTY)); "
     + table_fact("vbios_thermal_channel", "VbiosThermalChannel", "read_prom_vbios_thermal_channel_into") + " }"),
    ("rmapi/nvml_ctrl.rs", "pub fn read_prom_vbios_pwr_policy",
     "facts.vbios_pwr_limits_not_tgp = super::nvml_ctrl::read_prom_vbios_pwr_policy(word).is_some_and(|policy| !policy.tgp);"),
    ("rmapi/nvml_ctrl.rs", "pub fn read_prom_perf_points",
     "facts.vbios_perf_points = super::nvml_ctrl::read_prom_perf_points([facts.arch()[0], facts.arch()[1]], |at| Some(word(at)));"),
    ("rmapi/nvml_ctrl.rs", "pub fn gm107_thermal_events",
     "facts.thermal_events = super::nvml_ctrl::gm107_thermal_events([facts.arch()[0], facts.arch()[1]], known);"),
    ("rmapi/gpu.rs", "pub fn read_vbios_nvenc_flags", "if facts.is_gv100() { facts.read_vbios_nvenc_flags(|at| Some(word(at))); }"),
    ("rmapi/gpu.rs", "pub fn pdi_fuse_offsets",
     "facts.gp100_pdi = super::gpu::pdi_fuse_offsets(facts).and_then(|(low, high)| known(u64::from(low)).zip(known(u64::from(high))))"
     ".and_then(|(low, high)| super::gpu::gp100_pdi_from_fuses(low, high));"),
    # The GPU's own PCI configuration space, which the trace shows in its registers from 0x88000 on. No trace has the root port.
    ("gpu/cpu_rm_info.rs", "pub struct PcieGenRegs",
     "if let (Some(gpu), Some(gpu_ctrl_status)) = (known(0x8_8084), known(0x8_8088)) { "
     "let family = crate::gpu::chip_arch::ArchFamily::from_boot42_arch(facts.arch()[0] >> 4); "
     "facts.pcie_link_caps = Some(crate::gpu::cpu_rm_info::LinkCaps { gpu, gpu_ctrl_status, "
     "gen_regs: crate::gpu::cpu_rm_info::PcieGenRegs::read_with(family, |at| Some(known(u64::from(at)).unwrap_or(0))), ..Default::default() }); }"),
]
ACTIVATE = "zz_activate_vbios(&mut node, rom);"
# Replies that name a board: they are compared, but their bytes are never printed.
# Items of NV2080_CTRL_CMD_FB_GET_INFO_V2 that count the memory and BAR1 space that the running driver has left: heap size, start,
# free, largest block, usable, BAR1 free and largest, and the like. The test has no running driver.
HOST_ITEMS = {0x20801303: {0x9, 0xa, 0x12, 0x13, 0x16, 0x17, 0x1d, 0x1f, 0x20}}
# Answers that one of the two sides cannot give here, each followed to its cause.
LACKING = {
    0x20801801: "the offline world has no PCI ids",
    0x20800403: "needs the live GPU timer of a running driver",  # nvdriver #2368: refused without an engine
}
PRIVATE = collect.PRIVATE  # their bytes are never printed


class Lack(typing.NamedTuple):
    """A fact of a card that the test node cannot have: only the card's recording holds it, or no trace does. A reply that
    differs from the card's only in it is the third result "node lacks the fact", not a difference of nvdriver."""
    fact: str
    controls: tuple
    data: object = None  # which part of an OK reply may differ: "all", byte offsets, or ("items", indexes of index, data pairs)
    refuses: tuple = ()  # statuses of nvdriver that the lack explains
    without: tuple = ()  # the lack holds only while the offline world has no value for one of these registers


LACKS = [
    Lack("ECC setting of the card", (0x2080012f,), data="all"),
    Lack("ECC setting of the card", (0x20800133,), data=(0,)),
    Lack("ECC setting of the card", (0x20801303,), data=("items", {0x8})),
    Lack("InfoROM contents", (0x2080013f, 0x2080014b, 0x20800156, 0x20801322), refuses=(0x56,)),
    Lack("persistence setting of the card", (0x00800288,), data=(0,)),
    Lack("earlier call of the program", (0x00801909,), refuses=(0x3f,)),
    Lack("earlier call of the program", (0x20800146,), refuses=(0x63,)),
    Lack("root port of the computer", (0x20801802, 0x20801823), data=("items", {0x4, 0x6, 0x8, 0xa})),
    Lack("running driver: PCIe counters", (0x20801813, 0x20801819), refuses=(0x56,)),
    Lack("running driver: power reading", (0x2080a613,), refuses=(0x56,)),
    Lack("temperature sensor", (0x20800513,), data="all", without=(0x20400,)),
    Lack("NAFLL clock register", (0x20802068,), data=(0,), without=(0x132a58,)),
    Lack("copy engine registers", (0x20800170, 0x20802a02, 0x20802a0a), data="all", refuses=(0x56,), without=(0x104040, 0x104034)),
    # The geometry items of FB_GET_INFO: nvdriver takes them from GpuFacts::fb_geo, which it decodes only with the LTC
    # count; without it the reply holds the default geometry of a V100. The GM107 trace does not read 0x12006c.
    Lack("frame-buffer geometry registers", (0x20801303,),
         data=("items", {0x4, 0x6, 0xb, 0xd, 0x14, 0x19, 0x1a, 0x1b, 0x22, 0x23, 0x2b, 0x37, 0x38}), without=(0x12006c,)),
    Lack("vGPU fuse", (0x20801227,), data=(0x10,), without=(0x21510,)),
    Lack("PDI fuses", (0x20800102,), data=("items", {0x23, 0x24}), refuses=(0x56,), without=(0x21344, 0x21348)),
    Lack("thermal event registers", (0x20808546,), data="all", without=(0x20054, 0x2070c)),
]


def lacked(number, registers, card, nv, asked):
    """The fact whose lack explains this difference, or None. `card`, `nv`: (status, reply bytes). `asked`: the request
    bytes. `registers`: {hex offset: value} of the offline world."""
    words = lambda data: [data[o:o + 4] for o in range(0, len(data), 4)]
    size = max(len(card[1]), len(nv[1]))
    theirs, ours = card[1].ljust(size, b"\0"), nv[1].ljust(size, b"\0")
    wrong = [4 * i for i, (a, b) in enumerate(zip(words(theirs), words(ours))) if a != b]
    word = lambda data, o: int.from_bytes(data[o:o + 4], "little")
    for lack in LACKS:
        if number not in lack.controls or lack.without and all(f"{at:x}" in registers for at in lack.without):
            continue
        items = lack.data[1] if isinstance(lack.data, tuple) and lack.data[:1] == ("items",) else None
        if nv[0] != card[0]:
            count = (len(asked) - 4) // 8
            if nv[0] in lack.refuses and (items is None or any(word(asked, 4 + 8 * i) in items for i in range(count))):
                return lack.fact
        elif nv[0] == OK and wrong and lack.data is not None:
            if lack.data == "all" or (all(o >= 4 and word(theirs, o - 4) in items for o in wrong) if items
                                      else set(wrong) <= set(lack.data)):
                return lack.fact
    return None
OK, NOT_SUPPORTED = 0, 0x56


BLANK = "the recording lacks bytes of the card's answer, and the rest is the same"


class Error(Exception):
    pass


# Requests.
def key_of(row):
    lists = row.get("lists")
    return "|".join((row["kind"], row["number"], row["size"], row["input"], row["handles"], *([lists] if lists else [])))


def load_requests(path=REQUESTS):
    rows, notes, columns = [], [], None
    for line in Path(path).read_text().splitlines():
        if line.startswith("#"):
            notes.append(line[2:])
        elif columns is None:
            columns = line.split("\t")
            # `lists` and `sender_times` are read only where they are there.
            if missing := [c for c in collect.COLUMNS if c not in columns and c not in ("lists", "sender_times")]:
                raise Error(f"{path} is an old list: it lacks the column(s) {', '.join(missing)}. Build it again (`nvx-replay collect`) "
                            "or add the columns; an empty field means that no byte is unknown")
        elif line:
            row = dict(zip(columns, line.split("\t"), strict=True))
            row["key"] = key_of(row)
            row["id"] = int(row["number"], 16)
            rows.append(row)
    return rows, notes


def cmd_requests(_ns):
    rows, notes = load_requests()
    print("\n".join(n for n in notes if re.match(r"\S+: \d", n)))
    known = {"yes": "recorded with its bytes", "no": "recorded, number only (sent as zeros)", "cut": "recorded with a part of its bytes, which the record marks",
             "code": "input made up: each index of a control that a library holds"}
    for (kind, how), n in sorted(collections.Counter((r["kind"], known[r["bytes_known"]]) for r in rows).items()):
        print(f"{n:5} {kind:8} {how}")
    print(f"{sum(replayable(r) is None for r in rows)} of {len(rows)} can be replayed; the others are listed as not comparable")
    return 0


def replayable(row):
    """None, or why neither side can answer this request."""
    if row["kind"] != "control":
        return f"{row['kind']}: only controls are replayed"
    if row["bytes_known"] == "cut":
        return "the recorder marked a cut: the request lacks bytes"
    if row["pointers"]:
        return "the request holds a pointer to a list that the recording lacks"
    if row["input_unknown"]:
        return "the request names a board, and the list does not keep that name"
    if row["id"] >> 16 not in (0, 0x80, 0x2080):
        return "needs an object of another class"
    if any(int(p.split(":")[1], 16) not in (0x41, 0x80, 0x2080) for p in row["handles"].split(",") if p):
        return "needs a channel, memory or another object"
    listed = {cls for _at, _sent, handles in collect.parse_lists(row.get("lists")) for cls in handles.values()}
    if None in listed:
        return "a list names an object of a class that the recording does not show"
    if not listed <= {0x41, 0x80, 0x2080}:
        return "needs a channel, memory or another object"
    return None


# Queues, files.
def queue(command, log, **kw):
    """Run a command."""
    env = dict(kw.pop("env", os.environ))
    cd.execute([str(c) for c in command], log, env=env, **kw)


def write(path, text):
    """Write a file in one step, so that a run that is stopped leaves no half file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    temporary.write_text(text)
    temporary.rename(path)


@contextlib.contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


# Stock.
def world_name(chip):
    """The name of nvx-exec's world file: it depends on the stock driver, the trace, the VBIOS and the code that builds the world."""
    import nvx_exec
    flags = BOARDS[chip]["flags"]
    value = lambda flag: next((flags[i + 1] for i, f in enumerate(flags) if f == flag), None)
    assume = nvx_exec.pairs([flags[i + 1] for i, f in enumerate(flags) if f == "--assume"])
    # Without --chip, nvx-exec names the world of a trace after its default chip.
    path = nvx_exec.cache_path("GM107" if value("--trace") else chip, "load", value("--trace"), value("--rom"), float(value("--patience") or 8), assume)
    if path is None:
        raise Error(f"the offline world of {chip} has no identity: an input file is missing (see nvx-exec --help)")
    return path.stem


def stock_answers(chip, rows, retry=False):
    """({key: [status or reason, reply, invented registers]}, registers) from the cache; what is missing is run once."""
    path = CACHE / f"stock/{world_name(chip)}-{hashlib.sha256((HERE / 'replay/stock.py').read_bytes()).hexdigest()[:8]}.json"
    with lock(path.with_suffix(".lock")):
        have = json.loads(path.read_text()) if path.is_file() else {"answers": {}, "registers": {}}
        missing = [r for r in rows if not r.get("lists") and r["key"] not in have["answers"] or retry and str(have["answers"].get(r["key"], [""])[0]).startswith("did not finish")]
        parts = [missing[i:i + PART] for i in range(0, len(missing), PART)]
        while parts:
            part = parts.pop(0)
            print(f"stock {chip}: {len(part)} requests to run, {sum(map(len, parts))} after them", file=sys.stderr, flush=True)
            work = path.with_suffix(".work")
            write(work, json.dumps([[r["key"], r["id"], int(r["size"]), r["input"], r["handles"]] for r in part]))
            out = path.with_suffix(".out")
            out.unlink(missing_ok=True)
            queue([HERE / "nvx-exec", "py", HERE / "replay/stock.py", work, out, *BOARDS[chip]["flags"]], path.with_suffix(".log"))
            got = json.loads(out.read_text())
            if got["chip"] != chip:
                raise Error(f"the stock world is {got['chip']}, not {chip}")
            if not got["answers"]:
                raise Error(f"stock {chip} answered nothing; see {path.with_suffix('.log')}")
            have["answers"].update(got["answers"])
            have["registers"] = got["registers"]
            write(path, json.dumps(have))
            rest = [r for r in part if r["key"] not in got["answers"]]
            if rest:
                parts.insert(0, rest)
    return have["answers"], have["registers"]


def left_by_stock(chip):
    """{hex offset: value} of the registers that stock wrote before it first read them: the value of that first read in
    the board's mmiotrace. The stock world's registers lack them (no value before stock's write), but a node that is
    asked next to a running stock driver reads what stock left. Nothing for a board without a `--trace` mmiotrace."""
    import nvx_exec
    flags = BOARDS[chip]["flags"]
    if "--trace" not in flags:
        return {}
    _card, first, _state, later = nvx_exec.read_mmiotrace(flags[flags.index("--trace") + 1])
    return {f"{at:x}": values[0] for at, values in later.items() if at not in first and at < 0x1000000}


def node_registers(chip, registers, rows, stock):
    """What the node of `chip` gets: the registers of the stock world, those that stock left, and the board facts."""
    return {**left_by_stock(chip), **registers, "board": board(rows, stock)}


def board(rows, stock):
    """[BAR0, size, BAR1, size, BAR3, size, bytes of memory] of the offline world, from NV2080_CTRL_CMD_BUS_GET_PCI_BAR_INFO and FB_GET_INFO_V2."""
    reply = lambda number, item: next(bytes.fromhex(stock[r["key"]][1]) for r in rows if r["id"] == number and r["input"] == item and r["bytes_known"] != "no")
    bars, memory = reply(0x20801803, ""), reply(0x20801303, "0100000008")
    entry = lambda i: [int.from_bytes(bars[8 + 24 * i + at:][:8], "little") for at in (16, 8)]
    return [*entry(0), *entry(1), *entry(2), int.from_bytes(memory[8:12], "little") << 10]


# nvdriver.
ADDED = [(HERE / name).read_text() for name in ("replay/nv.rs", "ctldiff/vbios.rs")]  # read once: an edit during a run must not count
WANTED = ("src/", "tests/", "captures/", "tools/", "kernel-open/", "abi/", ".cargo/", "Cargo.", "rust-toolchain")


def git(tree, *args, **kw):
    done = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, **kw)
    if done.returncode:
        raise Error(f"git {args[0]} in {tree}: {done.stderr.decode(errors='replace').strip()[:300]}")
    return done.stdout


def source_of(tree, commit=None):
    """({path: (mode, blob id or None)}, name) of a commit, or of a tree with its changes that are not committed."""
    head = git(tree, "rev-parse", "--verify", f"{commit or 'HEAD'}^{{commit}}").decode().strip()
    files = {}
    for line in git(tree, "ls-tree", "-r", "-z", head).decode().split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            mode, kind, blob = meta.split()
            if kind == "blob" and path.startswith(WANTED):
                files[path] = (mode, blob)
    name = head[:12]
    if commit is None:
        changed = [p for p in git(tree, "diff", "--name-only", "-z", "HEAD").decode().split("\0")
                   + git(tree, "ls-files", "-o", "--exclude-standard", "-z").decode().split("\0") if p.startswith(WANTED)]
        for path in sorted(set(changed)):
            full = Path(tree) / path
            if full.is_file():
                files[path] = ("100755" if os.access(full, os.X_OK) else "100644", "file:" + hashlib.sha256(full.read_bytes()).hexdigest())
            else:
                files.pop(path, None)
        name += f" with {len(set(changed))} changed files" if changed else ""
    return files, name


def digest_of(files):
    """The identity of the nvdriver side: the source files and the code that is added to them."""
    h = hashlib.sha256(json.dumps(sorted(files.items())).encode())
    for text in ADDED:
        h.update(text.encode())
    h.update(json.dumps([FACTS, LATE]).encode())
    return h.hexdigest()[:16]


def materialise(tree, files, copy):
    """Make `copy` hold exactly these files. Only files that differ are written, with the time of now, so cargo sees each change."""
    stamp = copy.with_suffix(".files")
    have = json.loads(stamp.read_text()) if stamp.is_file() and copy.is_dir() else {}
    stamp.unlink(missing_ok=True)
    if not have:
        shutil.rmtree(copy, ignore_errors=True)
    for path in set(have) - set(files):
        (copy / path).unlink(missing_ok=True)
    changed = [p for p, what in files.items() if have.get(p) != list(what)]
    blobs = [p for p in changed if not files[p][1].startswith("file:")]
    data = {}
    if blobs:
        raw, at = git(tree, "cat-file", "--batch", input="".join(files[p][1] + "\n" for p in blobs).encode()), 0
        for path in blobs:
            end = raw.index(b"\n", at)
            size = int(raw[at:end].split()[2])
            data[path] = raw[end + 1:end + 1 + size]
            at = end + 2 + size
    for path in changed:
        full = copy / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.unlink(missing_ok=True)
        body = data[path] if path in data else (Path(tree) / path).read_bytes()
        if files[path][0] == "120000":
            os.symlink(body.decode(), full)
        else:
            full.write_bytes(body)
            full.chmod(0o755 if files[path][0] == "100755" else 0o644)
    write(stamp, json.dumps(files))


def prepare(copy, digest, with_vbios):
    """Add the test to the copy."""
    source = copy / "src/nvidia/src"
    test, vbios = ADDED
    present = lambda table: "\n".join(line for file, needle, line in table if (source / file).is_file() and needle in (source / file).read_text())
    test = test.replace("/*FACTS*/", present(FACTS))
    if with_vbios:
        test = vbios + test.replace("/*ACTIVATE*/", ACTIVATE).replace("/*LATE*/", present(LATE))
    tests = source / "rmapi/gpu_tests.rs"
    text = tests.read_text()
    mark = "\n// nvx-replay\n"
    wanted = text.split(mark)[0] + mark + test
    if wanted != text:
        tests.write_text(wanted)
    stamp = source / "rmapi/zz_replay_source.txt"
    if not stamp.is_file() or stamp.read_text() != digest:
        stamp.write_text(digest)


def nv_answers(tree, commit, chips, rows, registers):
    """({chip: {key: [status, reply]}}, name of the source, whether the VBIOS was used)."""
    files, name = source_of(tree, commit)
    digest = digest_of(files)
    asked = hashlib.sha256(json.dumps([[r["key"] for r in rows], registers, chips, [str(BOARDS[c]["rom"]) for c in chips]], sort_keys=True).encode()).hexdigest()[:12]
    path = CACHE / f"nv/{digest}-{asked}.json"
    if path.is_file():
        got = json.loads(path.read_text())
        return got["answers"], name, got["vbios"]
    # Each clone has its own copy and cargo folder, and so has the base of a clone: cargo mixes up the binaries of two trees that share one.
    clone = Path(git(tree, "rev-parse", "--show-toplevel").decode().strip())
    folder = TARGETS / f"replay-{clone.name}{'-base' if commit else ''}"
    with lock(folder / "lock"):
        owner = folder / "OWNER"
        if owner.is_file() and owner.read_text().strip() != str(clone):
            raise Error(f"{folder} belongs to {owner.read_text().strip()}")
        owner.write_text(f"{clone}\n")
        copy, work, log = folder / "tree", folder / "work", folder / "build.log"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir()
        write(work / "requests.txt", "".join(f"{i}\t{r['id']:x}\t{r['size']}\t{r['input']}\t{r['handles']}\t{r.get('lists') or ''}\n" for i, r in enumerate(rows)))
        write(work / "chips.txt", "".join(f"{c}\t{cd.CHIPS[BOARDS[c]['cd']][0]:x}\t{cd.CHIPS[BOARDS[c]['cd']][1]:x}\t{BOARDS[c]['rom'] or '-'}\n" for c in chips))
        for c in chips:
            write(work / f"registers-{c}.txt", "".join(f"{o} {v:x}\n" for o, v in registers[c].items() if o != "board"))
            write(work / f"board-{c}.txt", " ".join(f"{v:x}" for v in registers[c]["board"]))
        env = dict(os.environ, CARGO_TARGET_DIR=str(folder / "target"), REPLAY_DIR=str(work), CARGO_INCREMENTAL="0",
                   CARGO_PROFILE_DEV_DEBUG="none", CARGO_PROFILE_TEST_DEBUG="none")
        env.setdefault("CARGO_BUILD_JOBS", "4")
        toolchain = Path.home() / ".rustup/toolchains/1.100.0-x86_64-unknown-linux-gnu/bin"
        env["PATH"] = f"{toolchain}:{env['PATH']}"
        materialise(clone, files, copy)
        # prepare() changes one file of the copy; the list of files must not claim that it is the original.
        for vbios in (True, False):
            prepare(copy, digest, vbios)
            stamp = copy.with_suffix(".files")
            listed = json.loads(stamp.read_text())
            listed.pop("src/nvidia/src/rmapi/gpu_tests.rs", None)
            write(stamp, json.dumps(listed))
            print(f"nvdriver {name}: build and run, log {log}", file=sys.stderr, flush=True)
            try:
                queue(["cargo", "test", "--offline", "-p", "nv-rs-core", "--lib", "zz_replay_requests"], log, cwd=copy, env=env)
                break
            except cd.Error:
                text = log.read_text()
                if not vbios or "zz_activate_vbios" not in text and "nvml_ctrl" not in text or "could not compile" not in text:
                    raise Error(f"the replay test of {name} failed; see {log}") from None
                # An old tree can lack a VBIOS reader; its restored test file is built again without that part.
                tests = "src/nvidia/src/rmapi/gpu_tests.rs"
                (copy / tests).write_text((copy / tests).read_text().split("\n// nvx-replay\n")[0])
        if (work / "source.txt").read_text() != digest:
            raise Error(f"the test binary was made from another source than {name}; see {log}")
        answers = {}
        for c in chips:
            answers[c] = {}
            for line in (work / f"answers-{c}.txt").read_text().splitlines():
                number, status, reply = line.split("\t")
                status = int(status, 16) if re.fullmatch("[0-9a-f]+", status) else status
                answers[c][rows[int(number)]["key"]] = [status, reply]
    write(path, json.dumps({"source": name, "vbios": vbios, "answers": answers}))
    return answers, name, vbios


# Judgement.
def without_host_items(row, reply):
    """The reply without the items that depend on a running driver, or None when nothing else is in it."""
    items = HOST_ITEMS.get(row["id"])
    asked = bytes.fromhex(row["input"]).ljust(int(row["size"]) or 4, b"\0")
    count = int.from_bytes(asked[:4], "little")
    if not items or not 0 < count <= (len(asked) - 4) // 8:
        return reply
    index = [int.from_bytes(asked[4 + 8 * i:8 + 8 * i], "little") for i in range(count)]
    if set(index) <= items:
        return None
    data = bytearray(bytes.fromhex(reply))
    for i, item in enumerate(index):
        if item in items:
            data[8 + 8 * i:12 + 8 * i] = bytes(len(data[8 + 8 * i:12 + 8 * i]))
    return data.hex()


def known_bytes(row, *replies):
    """The replies (hex), of one length and with zeros where the recording of the card lacks the bytes, and whether it lacks any."""
    data = [bytes.fromhex(r) for r in replies]
    size = max(map(len, data), default=0)
    data = [bytearray(d.ljust(size, b"\0")) for d in data]
    text = row["output_unknown"]
    spans = [(0, size)] if text == "all" else [(int(a, 16), int(n)) for a, n in (part.split(":") for part in text.split(",") if part)]
    for at, n in spans:
        for d in data:
            d[at:at + n] = bytes(len(d[at:at + n]))
    return [bytes(d).hex() for d in data], bool(spans)


def with_handles_of(row, reply, answer):
    """`answer` with the object handles of `reply` where both have one: a reply gives back the handles of the request, and each
    side has its own."""
    answer, reply = bytearray(bytes.fromhex(answer)), bytes.fromhex(reply)
    for at in (int(part.split(":")[0], 16) for part in row["handles"].split(",") if part):
        if any(answer[at:at + 4]) and any(reply[at:at + 4]):
            answer[at:at + 4] = reply[at:at + 4]
    return answer.hex()


def world_faults(rows, stock):
    """Controls that the card answered while the offline world of the same chip refuses them, and those with other data."""
    refused, data = set(), set()
    for row in rows:
        world = stock.get(row["chip"], {}).get(row["key"])
        if row["kind"] == "control" and row["driver"].startswith("stock") and row["status"] == "0x0" and world and not isinstance(world[0], str):
            if world[0] != OK:
                refused.add(row["id"])
            elif row["output_varies"] != "yes" and len(set(known_bytes(row, row["output"], world[1])[0])) > 1:
                data.add(row["id"])
    return refused, data


def judge_lists(row, chip, nv, registers=None):
    """A request with lists behind pointers: stock.py cannot send it, so only the card's recorded answer counts."""
    if row["chip"] != chip or not row["driver"].startswith("stock") or not row["status"]:
        return "not comparable", "lists behind pointers: only the recorded card has an answer", ""
    if nv is None or nv[0] in ("CLASS", "HANDLE", "ABSENT", "PANIC"):
        return ("different", "panic", "nvdriver's code panics in the test") if nv and nv[0] == "PANIC" else ("not comparable", "nvdriver was not asked", "")
    status = int(row["status"], 16)
    if nv[0] != status:
        name = lambda s: cd.STATUS.get(s, f"{s:#x}")
        if fact := of_card(row, registers, (status, row["output"]), nv):
            return "lacks fact", fact, ""
        return "different", "refused" if status == OK else "other error", f"card {name(status)}, nvdriver {name(nv[0])}"
    if status != OK:
        return "equal", "same refusal", ""
    if row["id"] == 0x101:
        return "not comparable", "nvdriver writes these strings outside the reply that the test keeps", ""
    (mine, cards), lacks = known_bytes(row, nv[1], row["output"])
    if mine == cards:
        return ("not comparable", BLANK, "") if lacks else ("equal", "the recorded answer of the card", "")
    if fact := of_card(row, registers, (status, row["output"]), nv):
        return "lacks fact", fact, ""
    return "different", "data", "lists differ from the card's"


def of_card(row, registers, card, nv):
    """`lacked` for a row with the card's recorded answer. `card`, `nv`: (status, reply hex). The bytes that the recording
    lacks are not looked at. `registers` None: no lack is looked for."""
    if registers is None:
        return None
    reply = card[1]
    if card[0] == OK == nv[0]:  # both without the items that only a running driver has
        reply, answer = without_host_items(row, reply), without_host_items(row, nv[1])
        if reply is None:
            return None
        nv = (nv[0], answer)
    (mine, theirs), _ = known_bytes(row, nv[1], reply)
    return lacked(row["id"], registers, (card[0], bytes.fromhex(theirs)), (nv[0], bytes.fromhex(mine)),
                  bytes.fromhex(row["input"]).ljust(int(row["size"]) or 4, b"\0"))


def judge(row, chip, stock, nv, faults=((), ()), registers=None):
    """(verdict, kind, detail). verdict: 'equal', 'different', 'lacks fact' (only against a card's answer, with the registers
    of the offline world) or 'not comparable'."""
    why = replayable(row)
    if why:
        return "not comparable", why, ""
    if row.get("lists"):
        return judge_lists(row, chip, nv, registers)
    if stock is None or isinstance(stock[0], str):
        return "not comparable", (stock[0] if stock else "no stock answer").split(":")[0] + " (stock)", ""
    if nv is None or nv[0] in ("CLASS", "HANDLE", "ABSENT"):
        return "not comparable", "nvdriver has no such control in its table" if nv and nv[0] == "ABSENT" else "nvdriver was not asked", ""
    if row["id"] in LACKING:
        return "not comparable", LACKING[row["id"]], ""
    status, reply, invented = stock
    if status == OK == nv[0]:
        reply, answer = without_host_items(row, reply), without_host_items(row, nv[1])
        if reply is None:
            return "not comparable", "depends on the memory that a running driver has left", ""
        nv = [nv[0], with_handles_of(row, reply, answer)]
    card = None
    if row["chip"] == chip and row["driver"].startswith("stock") and row["status"]:
        card = (int(row["status"], 16), row["output"], row["output_varies"] == "yes")
    if nv[0] == "PANIC":
        return "different", "panic", "nvdriver's code panics in the test"
    trim = lambda r: bytes.fromhex(r).rstrip(b"\0")
    if nv[0] == status and (status != OK or trim(nv[1]) == trim(reply)):
        return "equal", "same refusal" if status else "same reply", ""
    if card and card[2]:
        return "not comparable", "the card itself gave several answers", ""
    if card:  # the card's own answer outranks the offline world, in the bytes that the recording has
        if nv[0] == card[0] != OK:
            return "equal", "the recorded answer of the card", ""
        if card[0] == OK == nv[0]:
            (mine, cards, worlds), lacks = known_bytes(row, nv[1], card[1], reply if status == OK else "")
            if status != OK or worlds != cards:
                if mine == cards:
                    return ("not comparable", BLANK, "") if lacks else ("equal", "the recorded answer of the card", "")
                if status == OK:
                    return "not comparable", "the card and the offline world give different data", ""
                nv = [OK, mine]  # what the recording lacks is not a difference
        if card[0] != status:
            status, reply = card[0], card[1]
    if status != OK and not card and row["id"] in faults[0]:
        return "not comparable", "the offline world refuses a control that the card answered", ""
    note = f" (stock read {len(invented)} registers without a value)" if invented else ""
    name = lambda s: cd.STATUS.get(s, f"{s:#x}")
    if card and card[0] == status and (fact := of_card(row, registers, (status, card[1]), nv)):
        return "lacks fact", fact, ""
    if nv[0] != status:
        kind = "refused" if status == OK else "answered" if nv[0] == OK else "other error"
        return "different", kind, f"stock {name(status)}, nvdriver {name(nv[0])}{note}"
    if row["id"] in PRIVATE:
        return "different", "data", "the reply names the board; bytes not shown" + note
    return "different", "data", cd.words(reply, nv[1], 4) + note


KINDS = ["refused", "panic", "data", "answered", "other error"]
MEANING = {"refused": "stock answers, nvdriver refuses", "panic": "nvdriver panics", "data": "both answer, with other data (stock/nvdriver)",
           "answered": "nvdriver answers, stock refuses", "other error": "both refuse, with another status"}


def divergences(tree, commit):
    """{control: [SD entries that name it]}."""
    found = collections.defaultdict(list)
    try:
        text = git(tree, "show", f"{commit}:docs/STOCK_DIVERGENCES.md").decode() if commit else (Path(tree) / "docs/STOCK_DIVERGENCES.md").read_text()
    except (Error, OSError):
        return found
    for section in re.split(r"^### ", text, flags=re.M)[1:]:
        if m := re.match(r"SD-\d+", section):
            for number in {int(x.replace("_", ""), 16) for x in re.findall(r"0x[0-9a-f_]{6,10}\b", section)}:
                if number >> 16 in (0x80, 0x2080):
                    found[number].append(m[0])
    return found


def groups(rows, chips, verdicts, known, record, names, faults=((), ())):
    """Differences by control, ranked by the first sender and the effect."""
    out = {}
    for row in rows:
        for chip in chips:
            verdict, kind, detail = verdicts[chip][row["key"]]
            if verdict != "different":
                continue
            g = out.setdefault((row["id"], kind), dict(senders=set(), chips=collections.defaultdict(list), times=0, zeros=True))
            g["senders"] |= set(row["senders"].split(","))
            g["times"] += int(row["times"])
            g["zeros"] &= row["bytes_known"] == "no"
            g["chips"][chip].append((row, detail))
    order = lambda item: (min(SENDERS.index(s) for s in item[1]["senders"]), KINDS.index(item[0][1]), item[1]["zeros"], -item[1]["times"], item[0][0])
    lines, last = [], None
    for (number, kind), g in sorted(out.items(), key=order):
        sender = min(g["senders"], key=SENDERS.index)
        if (sender, kind) != last:
            lines.append(f"\n{sender}: {MEANING[kind]}")
            last = (sender, kind)
        marks = [*known.get(number, [])] + (["the card's own data differs from the offline world"] if number in faults[1] else [])
        judged = {record[key]["verdict"] for c in g["chips"] if (key := (f"{number:#010x}", BOARDS[c]["cd"])) in record}
        marks += [f"judged {v}" for v in sorted(judged)]
        others = sorted(g["senders"] - {sender}, key=SENDERS.index)
        lines.append(f"  {number:#010x} {names.get(f'{number:08x}', '').replace('_CTRL_CMD', '')}"
                     + (f"  also {', '.join(others)}" if others else "") + ("  [input unknown, zeros sent]" if g["zeros"] else "")
                     + (f"  [{', '.join(marks)}]" if marks else ""))
        for chip, found in g["chips"].items():
            row, detail = found[0]
            tag = f" input {row['input'][:32]}{'..' if len(row['input']) > 32 else ''}" if len(found) > 1 or row["bytes_known"] == "code" else ""
            lines.append(f"      {chip}: {detail}{tag}" + (f"; {len(found) - 1} more inputs" if len(found) > 1 else ""))
    return lines


def compare(rows, chips, stock, before, after, old, new):
    """{'worse': [...], 'better': [...], 'changed': [...]} of (chip, row, text)."""
    found = {"worse": [], "better": [], "changed": []}
    for chip in chips:
        for row in rows:
            key = row["key"]
            a, b = before[chip].get(key), after[chip].get(key)
            if a == b:
                continue
            was, now = old[chip][key], new[chip][key]
            text = lambda v: v[0] if v[0] != "different" else f"{v[1]}: {v[2]}"
            if now[0] == "different" and (was[0] == "equal" or now[1] in ("refused", "panic") and was[1] not in ("refused", "panic")):
                name = "worse"
            elif was[0] == "different" and (now[0] == "equal" or was[1] in ("refused", "panic") and now[1] not in ("refused", "panic")):
                name = "better"
            else:
                name = "changed"
            found[name].append((chip, row, f"{text(was)} -> {text(now)}"))
    return found


def cmd_run(ns):
    started = time.time()
    chips = [c.upper() for c in ns.chip] or list(BOARDS)
    if set(chips) - set(BOARDS):
        raise Error(f"no offline world for {', '.join(set(chips) - set(BOARDS))}; there is one for {', '.join(BOARDS)}")
    rows, _ = load_requests(ns.requests)
    asked = [r for r in rows if replayable(r) is None]
    stock, registers = {}, {}
    for chip in chips:
        stock[chip], registers[chip] = stock_answers(chip, asked, ns.retry)
    registers = {c: node_registers(c, registers[c], asked, stock[c]) for c in chips}
    faults = world_faults(asked, stock)
    tree = Path(ns.tree).resolve()
    after, name, vbios = nv_answers(tree, ns.commit, chips, asked, registers)
    verdicts = {c: {r["key"]: judge(r, c, stock[c].get(r["key"]), after[c].get(r["key"]), faults, registers[c]) for r in rows} for c in chips}
    names, record = json.loads(NAMES.read_text()), cd.read_record(cd.RECORD)
    print(f"nvdriver {name} against stock 580.178.04, offline; nothing here ran on hardware")
    if not vbios:
        print("this tree lacks a VBIOS reader that the test needs: answers that come from the VBIOS are not the driver's")
    if "GV100" in chips:
        print("GV100: values from a VBIOS table are another V100's on both sides, and stock's PMU answers are modelled")
    print("\n".join(groups(rows, chips, verdicts, divergences(tree, ns.commit), record, names, faults)))
    missing = collections.Counter((c, v[1], f"{r['id']:#010x}") for c in chips for r in rows if (v := verdicts[c][r["key"]])[0] == "lacks fact")
    if missing:
        print("\nnode lacks the fact (the card's answer rests on it; not a difference of nvdriver):")
        for (c, fact, number), n in sorted(missing.items()):
            print(f"  {c} {number} {fact}" + (f"; {n} inputs" if n > 1 else ""))
    print("\nchip   equal  (same refusal)  different  (input unknown)  node lacks  not comparable")
    for c in chips:
        n = collections.Counter(v[0] for v in verdicts[c].values())
        print(f"{c}  {n['equal']:5}  {sum(v[1] == 'same refusal' for v in verdicts[c].values()):14}  {n['different']:9}  "
              f"{sum(verdicts[c][r['key']][0] == 'different' and r['bytes_known'] == 'no' for r in rows):15}  {n['lacks fact']:10}  {n['not comparable']:14}")
    if ns.reasons:
        for c in chips:
            for why, n in collections.Counter(v[1] for v in verdicts[c].values() if v[0] == "not comparable").most_common():
                print(f"  {c} not comparable: {n:4} {why}")
    code = 0
    if ns.base:
        # A path is another tree with its files as they are; everything else is a commit of the same clone.
        base = (Path(ns.base).resolve(), None) if os.sep in ns.base and Path(ns.base).is_dir() else (tree, ns.base)
        before, base_name, base_vbios = nv_answers(*base, chips, asked, registers)
        old = {c: {r["key"]: judge(r, c, stock[c].get(r["key"]), before[c].get(r["key"]), faults, registers[c]) for r in rows} for c in chips}
        found = compare(rows, chips, stock, before, after, old, verdicts)
        print(f"\nagainst {base_name}:" + ("" if vbios == base_vbios else " (only one of the two trees could read the VBIOS: rows can change for that reason)"))
        known = divergences(tree, ns.commit)
        for what in ("worse", "better", "changed"):
            print(f"{what}: {len(found[what])}")
            by = collections.defaultdict(list)
            for chip, row, text in found[what]:
                by[row["id"], chip].append((row, text))
            for (number, chip), items in sorted(by.items(), key=lambda kv: (min(SENDERS.index(s) for s in kv[1][0][0]["senders"].split(",")), kv[0])):
                row, text = items[0]
                print(f"  {number:#010x} {names.get(f'{number:08x}', '').replace('_CTRL_CMD', '')} {chip} {row['senders']}: {text}"
                      + (f"; {len(items) - 1} more inputs" if len(items) > 1 else "") + (f" [{', '.join(known[number])}]" if number in known else ""))
        code = 1 if found["worse"] else 0
    print(f"\n{time.time() - started:.0f} s", file=sys.stderr)
    return code


def main(argv=None):
    top = argparse.ArgumentParser(prog="nvx-replay", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = top.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="compare a tree with stock, and with an older commit", epilog="Exit status: 0, 1 when --base shows worse rows, 2 error. "
                         "Limits: a host node without a running engine; no side effects; controls only, on the client, device and subdevice. "
                         "A difference is a question, not a fault: see `nvx-ctldiff run --help`.")
    run.add_argument("--tree", required=True, help="nvdriver clone; changes that are not committed count. It is not written")
    run.add_argument("--commit", help="take this commit of the clone instead of its files")
    run.add_argument("--base", help="what to compare with: a commit of the clone, for example the merge base with master, or the path of another clone")
    run.add_argument("--chip", action="append", default=[], help=f"default: {', '.join(BOARDS)}")
    run.add_argument("--requests", default=str(REQUESTS))
    run.add_argument("--reasons", action="store_true", help="say why rows are not comparable")
    run.add_argument("--retry", action="store_true", help="run the stock requests again that did not finish")
    run.set_defaults(function=cmd_run)
    sub.add_parser("requests", help="the recordings and the counts").set_defaults(function=cmd_requests)
    ns = top.parse_args(argv)
    try:
        return ns.function(ns)
    except (Error, cd.Error, OSError, ValueError, KeyError) as e:
        print(f"nvx-replay: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
