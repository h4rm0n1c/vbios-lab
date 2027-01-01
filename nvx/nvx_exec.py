#!/usr/bin/env python3
"""nvx-exec: run a function of the stock 580.178.04 driver offline and see what it does to the hardware.

  run 0xCONTROL [BUFFER]  the same for an RM control (0x2080....), sent through the driver's ioctl entry
  run SYMBOL [ARG...]   return value, BAR0 reads and writes in order with the stock function that made each one,
                        object fields written, and which reads had no recorded value
  vector SYMBOL [ARG...] a register-value vector for a test: the read order of the first run, then a second run
                        with a fixed different value for each register; a register whose value steers the code
                        keeps its trace value and is reported. --rust prints the constants of a test
  who REG[-REG]...      stock functions that touched a register when they were executed in a sweep
  objects               the GPU child objects of this world (names for ARG)
  mclk KHZ              build the stock memory-clock switch script for this clock, as the PMU would get it
  py FILE [ARG...]      run a Python file in the world (`w` World, `X` this module), for an experiment of several calls.
                        w.answer(SYMBOL, VALUE, WHY): do not run that stock function, it returns VALUE; replies name it
  serve NAME            keep the world ready; then `--on NAME` with run, mclk or py answers in under a second. Each
                        request gets its own copy of the world. It stops after 30 idle minutes, or `serve NAME --stop`
  check                 the interpreter, driver object, world and trace that are used, or what is missing, and whether a
                        stored world is there; with --world, whether the world was loaded or built

ARG is `gpu`, a child object (`ClockManager`, `Pmu`, `OBJCE.1`; see `objects`), a number, `buf` or `buf:SIZE` (a zeroed
buffer, for an output pointer), `buf=1,0x20,0x3c:8` (a buffer with these dwords; OFFSET:VALUE sets one), `NAME+0x68` (that address) or `*NAME+0x68`
(the pointer stored there). ARG 7 and later go on the stack. Without ARG the call is (gpu, OBJECT), where OBJECT is the
child whose method table holds the function; the reply shows the call that was made.

  --before 'SYM ARG...'   run a stock function first in the same world, for example the stock initialiser of an object
  --perturb REG=VALUE     give a register another value; with --diff run without and with it and show what changed
  --latch                 a register that was written in this run reads back what was written, not the trace value
  --blame                 name the first callee that returned the failing status, or the last calls before a fault
  --chip GV100            the V100 world of upstream instead of GM107 (the card's PCI place and BARs: make_v100_inputs.py)
  --chip GP102|GP104|GP106  Pascal: the public Tesla P40 recording (deps/p40/trace.txt.gz) with the VBIOS of --rom.
                          GP107 (GTX 1050, 1050 Ti) DOES NOT WORK YET: it runs, and each reply says so.
                          For another board than the P40 the chip and PCI ids are written into the recording; each reply says
                          MIXED and what comes from where (README.md, "Pascal")
  --trace FILE            any other board: a stock mmiotrace that starts at driver load, or the compact form of our recordings (.gz, .xz)
  --rom FILE              its VBIOS; not needed when the trace has the driver's reads of the PROM. Without --trace: the VBIOS of another
                          GM107 card on the registers of the recorded one; each reply says MIXED
  --assume REG=VALUE      with --trace: a register that this trace does not have, for example a fuse that was removed before
                          publication, has this value from the attach on. Each reply names it as set by hand
  --card DEVICE[:SUBSYSTEM]  (hexadecimal) the traced card's registers and VBIOS with another PCI device id, and with a
                          subsystem id if one is given: what stock decides by its id lists. Each reply names it
  --at SECONDS            after the preparation, registers have their last value before this time in --trace

How to read a reply. The label is [E]: stock instructions executed offline in Unicorn, not a hardware observation.
Before the call the world runs stock's own GPU start: PreInit, StateInit and StateLoad (_nv031503rm, _nv031501rm,
_nv031502rm), or less with --stage. The reply says which steps completed; one that fails is undone and its engine calls run
one by one. The model behind it:
- A register read returns the value that the trace shows when PreInit started, after the VBIOS power-on script; for a
  register that was not used before, the first value read later. (Without a recognised start: the first value of the trace.)
  After stock wrote the register, it returns what the trace shows for that write: the settled value if the trace has the same
  write (the n-th answer for the n-th write of that value), else the written bits that hold in this trace and the first value
  for the others (`as written`). A register without that evidence keeps its trace
  value; --latch makes each register read back what was written.
- `INVENTED` marks a read without a recorded value: it returned 0, and every branch and value after it can be wrong.
- Video memory is real memory behind the BAR0 window (0x700000) and BAR2, which goes through the page tables that stock
  built (formats of GF100 to GV100). It is empty at the start; a read of a word that nothing wrote returns 0.
- PTIMER (009400) counts up 1 ms for each read. Falcons, DMA and interrupts do not run, except with --falcon (nvx_live.py).
A field that nothing set holds zero, so "returned early" or "did nothing" is not evidence that the driver does nothing.

The first command for a world builds it (minutes) and stores it; later commands load it (seconds). The reply says `world
built` or `world loaded`. The folder is ~/.cache/nvx/worlds, or NVX_WORLD_CACHE (set and empty: no cache); a folder that
cannot be written is still read. A change of the driver object, of the code here that makes a world, of upstream's or
vbios-lab's Python files, the chip, the stage, the trace, the ROM, --patience or the Unicorn version gives another file. A
change of a command or a reply does not. The limit of a single initialiser is counted in blocks, so the load of the machine
does not change a world.
The file is data, not code, but whoever can write the folder can falsify replies.

More on what a reply does and does not show:
- `mclk`: [E] against [O], all six captured switch scripts (750 Ti 405/2700/405 MHz, P40 405/3615/405 MHz; 627 steps) are equal word
  for word (checked again on 1 January 2027). For the P40: --chip GP102 --at 175591.755 --trained, 3615000. `--trained`
  sets two flags that stock sets when it loads the training patterns. check_memory_switch.py repeats the three P40 switches. Not
  covered: a board without its own trace, and what the PMU and the memory then do.
- The whole start of stock runs for a GTX 750 Ti (GM107) and a Tesla P40 (GP102; --chip GP102). With --chip GP104 or GP106
  it also runs for boards without a fan; GP107 does not work yet; on a board with a fan stock's Fan initialiser fails (the P40 has none). Without --falcon pmu, the PMU firmware does not run: on GP10x each request of stock gets a modelled "done, no error" (the form of the
  reply bytes is from a real P40, nvdriver #1186), and each reply says `PMU REPLIES ARE MODELLED`. The 52 commands that stock sends up
  to StateLoad equal those of the real card; not sent offline: 11/02. With --rom stock also sends
  0c/00, 0c/01 and the card's 83 InfoROM reads (0c/02), which the modelled PMU answers from that file.
- `vector`: a register whose value steers the code (a poll, a count, a presence bit, a changed read list) keeps its trace value and is
  reported. Other registers get 4 distinct bytes and 2 distinct half words, never 0xbad.... or all ones (--seed N: another set;
  --keep REG, --set REG=VALUE decide one). It prints the sha256 of the object, trace and ROM and the registers whose zero value changes
  the reply; no other chip than the named ones is covered (--chip may be repeated). A non-zero return is not offered as a vector
  without --allow-error. Example: nvx-exec vector 0x20801813 buf=0:0xffffffff --chip GM107 --chip GV100
- `who`: a register that it does not list was not touched in that sweep, which proves nothing. The index nvx_exec_who_CHIP.json is
  generated: run `nvx-exec sweep [--chip GV100]` after a change of the driver object, trace, upstream world or this tool.
- `--blame`: try it on several failing functions; a callee that they share is the cause to fix.
"""
import argparse, bisect, collections, contextlib, copy, gzip, hashlib, itertools, json, lzma, multiprocessing, os, re, socket, struct, subprocess, sys, tempfile, threading, time, traceback, zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nvx_fieldwatch as fw
import nvx_profile
import nvx_worldcache as cache
os.environ["HOME"] = str(fw.HOME)  # ~ in configurations

UPSTREAM, VBIOSLAB = fw.ROOT, fw.VBIOS_LAB
CONFIG = Path(os.environ["VBIOSLAB_CONFIG"])  # nvx_where.py sets it
OBJECT = fw.nvx_where.OBJECT
PYTHON = fw.nvx_where.DEPS / "venv/bin/python3"
sys.path += map(str, sorted(PYTHON.parent.parent.glob("lib/python3*/site-packages")))
GV100_TRACE = "reports/original-mmiotrace-b3-first/b3-bar0.txt"
def use_driver(version):
    """Make the row of nvx_profile.py for this driver version the names that the code below uses."""
    globals().update(nvx_profile.names(version))


use_driver(nvx_profile.DEFAULT)
BAR0, BAR0_SIZE, HEAP, PLACEHOLDER = 0x7000000000, 0x1000000, 0x40000000, 0x3F001000
# BAR0 window into video memory (PRAMIN) and the register with its base. Stock clears and checks memory through it.
WINDOW, WINDOW_SIZE, WINDOW_BASE = 0x700000, 0x100000, 0x1700
BAR2, BAR2_SIZE = 0x7100000000, 0x2000000  # the CPU mapping of BAR2; each access goes through the page tables that stock built
BAR2_BLOCK = 0x1714  # the instance block of BAR2: bits 27:0 address >> 12, bit 31: virtual
BLOCKS_PER_SECOND = 60000  # of stock code with the instruments: the limit of an initialiser is counted, so load cannot change a world
POLL_LIMIT = 2000
LOOP_LIMIT = 10000  # reads in a row that this call already made with the same value, with no write between them
POLL_PATIENCE = 100  # reads of one register in one call before it gets the next different value that the trace recorded for it
POLL_GAP = 200
# The PMU: interrupt status, start, memory ports (control, data), command queue heads and tails, message queue head and tail.
PMU_STATUS, PMU_START, PMU_MESSAGE_HEAD, PMU_MESSAGE_TAIL = 0x10a008, 0x10a100, 0x10a4c8, 0x10a4cc
# Volta has eight command queues at other addresses; the tail of a queue is 0x10 (0x20 on Volta) above its head.
PMU_PORTS, PMU_COMMAND_HEADS = range(0x10a1c4, 0x10a204, 8), [*range(0x10a4a0, 0x10a4b0, 4), *range(0x10a800, 0x10a820, 4)]
PMU_TAILS = {h + (0x20 if h >= 0x10a800 else 0x10): h for h in PMU_COMMAND_HEADS}
PMU_REGISTERS = {PMU_STATUS, PMU_MESSAGE_HEAD, PMU_MESSAGE_TAIL, *range(0x10a1c0, 0x10a200, 4), *PMU_COMMAND_HEADS, *PMU_TAILS}
# PCIe link: a write with bit 0 starts a training to the speed in bits 19:18; bits 19:16 of 0x088088 then show the speed.
LINK_CONFIG, LINK_STATUS, LINK_SPEED = 0x8c040, 0x88088, {2: 1, 1: 2, 0: 3}
LINK = "PCIe link model: the speed that stock trained"
LINK_MEASURED = "PCIe link speed as this card reports it after the same request"
# {PCI device id: link status speeds that a stock mmiotrace of the card shows after stock's request for that speed}
LINK_SEEN = {0x1380: (1, 2)}
SEEN_CALLS = 6  # argument registers are kept for the first calls of a function, one for each place that calls it
PMU_ANSWER = "PMU answer from the trace"
PMU_REQUESTS, PMU_MESSAGES = (0x200, 0x800), (0x10200, 0x40)  # (first, size) of the elements
# On GP10x and GV100 the PMU's queues are in video memory, which a register trace does not show. The replies are MODELLED then: the
# first message is what the firmware's own code writes in a Falcon model, and the others
# have the header that the firmware makes from the request (GP102 code 0x2b18). What a command answers as data is NOT known:
# the request stays as stock wrote it, which reads as "done, no error" and zeros.
PMU_MODELLED = "MODELLED PMU reply, not from a card"
PMU_FIRST_MESSAGE = {"GP102": "0f3c00000" "00f00000000380000" "00ad8ce8030000" + "00" * 12 + "00000008241c0000",
                     # GV100: read from the card of the V100 trace, but in another run, of nvidia_rs with this firmware
                     # (reports/hardware-first-open-b3-20261120T074603Z.json, notes 504d0100 to 504d010e; its sum is 0).
                     "GV100": "0f3c0000000f0000000038000000510f009ef3df" + "00" * 12 + "00000008741d000001020000"}
# 0c/02 reads the SPI flash (stock _nv057344rm): device at 0x24, length at 0x28, offset at 0x2c of the request. Stock takes the
# bytes from this place of the surface, at most 0x1000 for one request. The offset counts from the start of the range that 0c/01
# gave before (device at 0x24, first and end flash offset at 0x28): on the P40 the file has the InfoROM objects OBD, OEM and ECC
# at 0x3a000 plus the offsets that stock asks for. That the firmware adds the two is INFERRED from that; it was not run.
PMU_FLASH_DATA, PMU_FLASH_MOST = 0x43e70, 0x1000
LATER = "a later value of the trace, after many reads"
AFTER_PMU = "trace, after the PMU command"
# The protected region of the ACR firmware: register, stock's check after the run, OBJACR's table of regions (64-bit pointer, 0x38
# bytes each, memory descriptor at 0x18). On the traced V100 the firmware locked exactly the region that stock had asked for.
ACR_REGION, ACR_CHECK, ACR_TABLE = 0x100cd4, "_nv016974rm", 0x3a0
ACR_MODELLED = "MODELLED ACR answer: the region that stock asked for"
# Kernel services that upstream's world does not model, with the answer of a usual x86-64 Linux host. Replies name them.
KERNEL_ANSWERS = {"os_pat_supported": 1, "os_flush_cpu_write_combine_buffer": 0, "nv_get_device_memory_config": 0x56,  # 0x56: not supported, as nv.c on x86-64
                  }
# The handle of the kernel's PCI device: Linux always sets it in nv_state_t. Without it stock takes the GPU for lost.
PCI_DEVICE = 0x5043490000000000
CONFIG_MIRROR = 0x88000  # the GPU shows its PCI configuration space in its registers from here on
# Variables of the kernel module that stock reads directly. Upstream leaves them 0, and with a page size of 0 every memory
# descriptor is refused, which stops the video-memory heap and most engines.
KERNEL_VARIABLES = {"os_page_size": 0x1000, "os_page_mask": 0xfffffffffffff000, "os_page_shift": 12, "os_max_page_size": 0x400000}
# Stubs of upstream's harness that only supply memory, locks or logging; every other one is named in the reply.
QUIET = re.compile(r"os_(alloc|free|mem|acquire|release|cond_acquire|semaphore|is_isr|get_current|dbg)|nv_printf|"
                   r"_nv(04786[789]|04674[4-7]|05425|05424|05411|05272|05273|031447)")
STAGE_SECONDS = 1800  # StateInit takes minutes: the heap of a 24 GB board has 370,000 checks of its bitmaps
CHIPS = {0x106: "GK208B", 0x108: "GK208", 0x117: "GM107", 0x118: "GM108", 0x120: "GM200", 0x124: "GM204", 0x126: "GM206", 0x130: "GP100", 0x132: "GP102",
         0x134: "GP104", 0x136: "GP106", 0x137: "GP107", 0x138: "GP108", 0x140: "GV100"}
# The Pascal chips that start from the public recording of a Tesla P40 (a GP102, nvdriver issue 530; README.md, "Setup"),
# with the PMC_BOOT_0 that stock reads for each. The recording is of one card: for another one only the id words change.
PASCAL = {"GP102": 0x132000a1, "GP104": 0x134000a1, "GP106": 0x136000a1, "GP107": 0x137000a1}
# Chips whose start on the P40's registers is not good enough yet. Their replies are for work on the tool, not evidence.
PASCAL_NOT_WORKING = {"GP107": "many initialisers of stock's start fail on the P40's registers (13 with a GTX 1050 Ti VBIOS), the cause is not known"}
P40_SHA256 = "93b2a9dcb365dcaf9ed91b310ed39d2eec70fbe25c57186946413b933fc9ed67"
P40_DEVICE = 0x1b38
P40_ASSUME = {0x21c04: 1, 0x21434: 1}  # two fuses that stock's start reads and the recording lacks
# Also set when the card is not the recorded one. PDAEMON.ENG_CONTROL bit 9: after a reset of the PMU stock waits for this
# bit and tests no other (make_v100_inputs.py); the start of the recorded card does not read the register.
P40_OTHER_ASSUME = {0x10a0a4: 0x200}
# The --patience of a start: 8 s for each initialiser that runs alone. A board with a fan fails StateInit on the P40's
# registers (the P40 has no fan), then its long initialisers run alone and need more, as those of a V100.
PATIENCE, PASCAL_PATIENCE = 8.0, 128.0
TIMER = (0x9400, 0x9410)
PROM, PROM_SIZE = 0x300000, 0x100000
MEMORY_STRAP = 0x10ebb0  # GP10x: the strap of the memory; another value picks other rows of the same image
FROM_ROM = "the ROM file (--rom)"
CHILD_CLASSES = {0x2081: 4}  # {class that World.control allocates when first used: size of its allocation parameters}

class Missing(Exception):
    pass


def config():
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {}


def stock_object():
    for var in OBJECT_VARIABLES:
        if os.environ.get(var):
            return Path(os.environ[var]).expanduser()
    if DRIVER != nvx_profile.DEFAULT:
        return fw.nvx_where.DEPS / DRIVER / "nv-kernel.o_binary"
    configured = config().get("stock_object")
    return Path(configured.replace("~", str(fw.HOME), 1)) if configured and not OBJECT.is_file() else OBJECT


def find_python():
    """An interpreter with unicorn. Raises Missing with what was tried."""
    tried = []
    for p in (os.environ.get("NVX_EXEC_PYTHON"), sys.executable, config().get("unicorn_python"), str(PYTHON)):
        if not p or (p := p.replace("~", str(fw.HOME), 1) if p[0] == "~" else p) in tried:
            continue
        tried.append(p)
        try:
            probe = f"import sys; sys.path += {sys.path!r}; import unicorn"
            if not subprocess.run([p, "-I", "-c", probe], capture_output=True, timeout=60).returncode:
                return p
        except (OSError, subprocess.TimeoutExpired):
            pass
        if os.path.islink(p) and not os.path.exists(p):
            tried[-1] += f" (a link to {os.path.realpath(p)}, which is absent: in a sandbox, grant that Python's folder)"
    raise Missing(f"no Python with the `unicorn` module; tried {', '.join(tried)}. Set NVX_EXEC_PYTHON, or "
                  f"`unicorn_python` in {CONFIG}")


def check_files(chip):
    obj = stock_object()
    rows = [("driver object", obj, f"set {OBJECT_VARIABLES[0]} to nv-kernel.o_binary of {DRIVER}"),
            ("upstream world", UPSTREAM / "tools/rmapi_binary_emulator.py" if START == "entries" else
             UPSTREAM / "tools/oracle_rm_multistate.py", "set NVX_NVDRIVER to an nvdriver checkout"),
            ("vbios-lab", VBIOSLAB / "vbioslab/registers.py", "set NVX_VBIOSLAB to a vbios-lab checkout")]
    if START == "entries":
        pass  # the recording and the VBIOS come with --trace and --rom
    elif chip in PASCAL:
        rows.append(("P40 recording", fw.nvx_where.P40_TRACE, "put the public Tesla P40 recording there (README.md, Setup)"))
    elif chip == "GV100":
        rows.append(("GV100 trace", UPSTREAM / GV100_TRACE, "it is part of the nvdriver checkout"))
        rows.append(("V100 card description", v100_description(), "run make_v100_inputs.py"))
    else:
        trace = next((t.get("path") for t in config().get("traces", []) if t.get("name") == fw.TRACE_ID), None)
        rows.append((f"GM107 trace {fw.TRACE_ID}", Path(trace or CONFIG), "" if trace else f"{CONFIG} has no trace with this name"))
        if not trace:
            raise Missing(f"GM107 trace {fw.TRACE_ID}: {rows[-1][2]}")
    for what, path, hint in rows:
        if not path.is_file() or not os.access(path, os.R_OK):
            raise Missing(f"{what}: {path} is not a readable file; {hint}")
    return rows


def revision():
    out = subprocess.run(["git", "-C", str(UPSTREAM), "rev-parse", "--short=9", "HEAD"], capture_output=True, text=True)
    return out.stdout.strip() or "unknown"


@contextlib.contextmanager
def open_trace(path):
    """A trace as text: plain, .gz or .xz."""
    try:
        with (gzip.open if str(path).endswith(".gz") else lzma.open if str(path).endswith(".xz") else open)(path, "rt", errors="replace") as f:
            yield f
    except (OSError, EOFError, lzma.LZMAError, zlib.error) as error:  # a trace that is cut off must not pass as a short one
        raise Missing(f"--trace {path}: cannot be read to its end: {error}") from None


def is_card(words):
    """Is this the PCIDEV line of an NVIDIA GPU?"""
    if words[:1] != ["PCIDEV"] or words[2:] and words[2][:4] != "10de":
        return False
    try:
        return [int(w, 16) for w in words[1:18]][10] == BAR0_SIZE
    except (ValueError, IndexError):
        raise Missing(f"this PCIDEV line is not complete: {' '.join(words)[:200]!r}. It is PCIDEV BUSDEVFN 10deDEVICE IRQ, BAR0 to BAR5 and ROM, "
                      "then their 7 sizes, all hexadecimal") from None


def first_rom(data):
    """Where the first expansion ROM starts in a VBIOS file: 55 AA, and the PCIR header that it points to. None without one."""
    at = data.find(b"\x55\xaa")
    while at >= 0:
        if len(data) >= at + 0x1a:
            pcir = at + struct.unpack_from("<H", data, at + 0x18)[0]
            if data[pcir:pcir + 4] == b"PCIR" and len(data) >= pcir + 0x18:
                return at
        at = data.find(b"\x55\xaa", at + 1)
    return None


def rom_ends(data, start):
    """(where the first image ends, where the last image of the chain ends or None when the chain leaves the file). The NPDE header after
    PCIR has NVIDIA's own size and last-image mark; without it PCIR has them."""
    at, first = start, None
    while at + 0x1a <= len(data):
        pcir = at + struct.unpack_from("<H", data, at + 0x18)[0]
        if len(data) < pcir + 0x18 or data[pcir:pcir + 4] not in (b"PCIR", b"NPDS", b"RGIS"):
            break
        npde = pcir + struct.unpack_from("<H", data, pcir + 0xa)[0] + 15 & ~15
        size, last = (struct.unpack_from("<H", data, npde + 8)[0], data[npde + 10]) if data[npde:npde + 4] == b"NPDE" and len(data) > npde + 10 else (
            struct.unpack_from("<H", data, pcir + 0x10)[0], data[pcir + 0x15])
        at += size * 512
        first = at if first is None else first
        if last & 0x80 or not size:
            return first, at if at <= len(data) and size else None
    return first, None


def compact(words):
    """Is this an access in the compact form of our recordings: `r OFFSET VALUE` or `w OFFSET VALUE`, hexadecimal? A mark in
    the place of a value (PROM, FW, KEY: what the recording leaves out) is no value."""
    return len(words) == 3 and words[0] in ("r", "w") and all(re.fullmatch("[0-9a-fA-F]+", w) for w in words[1:])


def read_mmiotrace(path, at=None):
    """(PCI ids and BAR0 of the NVIDIA GPU, first value read from each register, last value before time `at`, the different
    values that successive reads of a register returned)."""
    card, first, state = None, {}, None
    last, later = {}, {}
    with open_trace(path) as f:
        for line in f:
            w = line.split()
            if is_card(w):
                card = card or (int(w[2][4:], 16), int(w[4], 16) & ~0xf)
            elif compact(w) and card:
                off, value = int(w[1], 16), int(w[2], 16)
                if 0 <= off < BAR0_SIZE:
                    first.setdefault(off, value if w[0] == "r" else None)
                    last[off] = value
                    if w[0] == "r" and (off not in later or later[off][-1] != value):
                        later.setdefault(off, []).append(value)
            elif len(w) > 5 and w[0] in "RW" and w[1] == "4" and card:
                off = int(w[4], 16) - card[1]
                if 0 <= off < BAR0_SIZE:
                    if at is not None and state is None and float(w[2]) >= at:
                        state = dict(last)
                    value = int(w[5], 16)
                    first.setdefault(off, value if w[0] == "R" else None)  # None: written before it was read
                    last[off] = value
                    if w[0] == "R" and (at is None or state is not None) and (off not in later or later[off][-1] != value):
                        later.setdefault(off, []).append(value)
    if not card or not first:
        raise Missing(f"--trace {path}: " + ("no PCIDEV line of an NVIDIA GPU: it must be there before the accesses, also in the compact form "
                      "(PCIDEV BUSDEVFN 10deDEVICE IRQ BAR0 .. BAR5 ROM, then the 7 sizes, all hexadecimal)" if not card else
                      "no 32-bit BAR0 accesses, neither as an mmiotrace (R 4 TIME MAP ADDRESS VALUE ..) nor in the compact form (r OFFSET VALUE)"))
    if at is not None and state is None:
        raise Missing(f"--at {at}: the trace has no access after that time (the compact form has no times)")
    return card, {o: v for o, v in first.items() if v is not None}, state, later


def prom_image(first):
    """The VBIOS as the driver read it from the PROM in this trace, from its first expansion ROM, or None."""
    data = bytearray()
    while 0x300000 + len(data) in first and len(data) < 0x100000:
        data += first[0x300000 + len(data)].to_bytes(4, "little")
    at = next((i for i in range(0, len(data), 0x200) if data[i:i + 2] == b"\x55\xaa"), None)
    return None if at is None or len(data) - at < data[at + 2] * 512 else bytes(data[at:])  # a trace with gaps: no image


def mmiotrace_card(path):
    """The NVIDIA GPU in the PCIDEV line of an mmiotrace: where it is, its device id, interrupt and BARs."""
    with open_trace(path) as f:
        w = next((w for w in map(str.split, f) if is_card(w)), None)
    if not w:
        raise Missing(f"--trace {path}: no PCIDEV line of an NVIDIA GPU")
    place = int(w[1], 16)  # bus and devfn; mmiotrace does not write the domain
    return dict(domain=0, bus=place >> 8, slot=place >> 3 & 0x1f, function=place & 7, device=int(w[2][4:], 16), irq=int(w[3], 16),
                bars=[(int(w[4 + i], 16) & ~0xf, int(w[11 + i], 16)) for i in (0, 1, 3)], where=f"the PCIDEV line of {path}")


def vfio_files(path):
    """The files beside a QEMU trace that describe its card: the kernel log of the guest."""
    return [Path(path).parent / "serial.log"]


def vfio_card(path):
    """The GPU of a QEMU VFIO trace: its place from the trace, its BARs from the kernel log of the guest beside it. The guest
    gave the card another bus number and its own BAR addresses; the bus is that of the card in the host, as in our recordings."""
    with open_trace(path) as f:
        place = next((m for m in map(re.compile(r"\((\w{4}):(\w\w):(\w\w)\.(\w):region0\+").search, f) if m), None)
    log, = vfio_files(path)  # neither names the interrupt: 0, as the interrupt line in the mirror of our one VFIO trace (0x8803c = 0x100)
    text = log.read_text(errors="replace") if log.is_file() else ""
    guest = set(re.findall(r"\] nvidia (\w{4}:\w\w:\w\w\.\w): ", text))
    if not place or len(guest) != 1:
        raise Missing(f"{path}: the BARs of the traced card are not known: the kernel log {log} must name one GPU of the nvidia driver")
    bars = {int(n): (int(a, 16), int(b, 16) - int(a, 16) + 1) for n, a, b in
            re.findall(rf"pci {re.escape(guest.pop())}: BAR (\d) \[mem 0x(\w+)-0x(\w+)", text)}
    return dict(zip(("domain", "bus", "slot", "function"), (int(x, 16) for x in place.groups())), device=None, irq=0,
                bars=[bars.get(i, (0, 0)) for i in (0, 1, 3)], where=str(log))


def pci_identity(first, image, card):
    """(the PCI identity of the traced card for upstream's attach, {mirror register that the trace lacks: its value}).
    Each part comes from the mirror of the configuration space in the trace, else from the trace's description of the card,
    else from the card's VBIOS. A part that none of them has is an error: there is no default, which would be another card's."""
    start = max((image or b"").find(b"\x55\xaa"), 0)
    pcir = start + struct.unpack_from("<H", image, start + 0x18)[0] if image and len(image) >= start + 0x1a else 0
    has = pcir and image[pcir:pcir + 4] == b"PCIR" and len(image) >= pcir + 16
    in_image = struct.unpack_from("<H", image, pcir + 6)[0] if has else None

    missing = []

    def need(value, what):
        if value is None:
            missing.append(f"the {what} of the traced card is not known: not in the PCI mirror of the trace, not in {card['where']}"
                           + (f", and the VBIOS is of another device ({in_image:04x})" if has and in_image != device else ", not in the VBIOS"))
        return value
    ids = first.get(0x88000) or None
    device = ids >> 16 if ids else card["device"] or in_image
    if need(device, "device id") is None:
        raise Missing(missing[0])
    if card["device"] not in (None, device):
        raise Missing(f"two device ids for the traced card: {device:04x} in the PCI mirror, {card['device']:04x} in {card['where']}")
    own = has and in_image == device  # --rom may be the image of another card
    subsystem = image[start + 0x54:start + 0x58] if own else b""
    # 0x88040 is the copy of the subsystem ids that the driver may write; on all our traced cards it is the same word.
    subsystem = need(first.get(0x8802c) or first.get(0x88040) or (int.from_bytes(subsystem, "little") if subsystem not in (b"", b"PMID") else 0)
                     or None, "PCI subsystem")
    kind = need(first.get(0x88008) or (int.from_bytes(image[pcir + 13:pcir + 16], "little") << 8 | first[0] & 0xff if own and 0 in first else None),
                "PCI class")  # the revision is the low byte of PMC_BOOT_0
    for number, (address, size) in zip((0, 1, 3), card["bars"]):
        if not address or not size:
            missing.append(f"BAR{number} of the traced card is not known: {card['where']} has address {address:#x} and size {size:#x}")
    if missing:  # all of them, not one for each run
        raise Missing("\n  ".join(missing))
    pci = dict({k: card[k] for k in ("domain", "bus", "slot", "function", "irq")}, vendor=0x10de, device=device,
               subsystem_vendor=subsystem & 0xffff, subsystem=subsystem >> 16, bars=[tuple(b) for b in card["bars"]])
    return pci, {o: v for o, v in ((0x88000, device << 16 | 0x10de), (0x88008, kind), (0x8802c, subsystem)) if not first.get(o)}


def v100_description():
    """The description of the traced V100 in deps/v100: the PCIDEV line of v100-b3.mmiotrace (NVX_V100 names
    another folder). make_v100_inputs.py made that line from upstream's record of the same boot."""
    folder = os.environ.get("NVX_V100") or fw.nvx_where.V100
    path = Path(folder) / "v100-b3.mmiotrace"
    if not path.is_file():
        raise Missing(f"--chip GV100: {path} is not there; it names the PCI place and BARs of the traced card. Set NVX_V100")
    return path


def card_ids(text):
    """(device, subsystem or None) of --card."""
    device, _, subsystem = text.partition(":")
    try:
        ids = int(device, 16), int(subsystem, 16) if subsystem else None
    except ValueError:
        raise Missing(f"--card {text}: not DEVICE[:SUBSYSTEM] in hexadecimal") from None
    if not all(0 <= i <= 0xffff for i in ids if i is not None):
        raise Missing(f"--card {text}: an id has 16 bits")
    return ids


def lab(name):
    """A module of vbios-lab that the start itself asks (catalogue, inventory)."""
    sys.path.insert(0, str(VBIOSLAB / "vbioslab"))
    try:
        return __import__(name)
    finally:
        sys.path.remove(str(VBIOSLAB / "vbioslab"))


def read_rom(rom, chip):
    """(what a label says of this VBIOS, the file, where its first expansion ROM starts, its PCI device id) for a world of
    `chip`. A file that cannot be one of such a card is refused: the reply would look like any other."""
    try:
        data = Path(rom).read_bytes()
    except OSError as error:
        raise Missing(f"--rom {rom}: {error.strerror}") from None
    start = first_rom(data)
    if start is None:
        raise Missing(f"--rom {rom}: no expansion ROM (55 AA with its PCIR header) in this file")
    if len(data) > PROM_SIZE:
        raise Missing(f"--rom {rom}: {len(data):#x} bytes, and the PROM window has {PROM_SIZE:#x}. Give the VBIOS part alone")
    pcir = start + struct.unpack_from("<H", data, start + 0x18)[0]
    first, last = rom_ends(data, start)
    if first is None or first > len(data):
        raise Missing(f"--rom {rom}: cut off inside its first image: the file has {len(data):#x} bytes")
    vendor, device = struct.unpack_from("<2H", data, pcir + 4)
    known = lab("catalogue").lookup(device) if vendor == 0x10de else {}
    found = known.get("chip", "").replace("unknown", "")
    if vendor != 0x10de or found and not found.startswith(chip):
        why = ("and the registers are those of a GM107 card. Give a trace of such a card with --trace" if chip == "GM107"
               else f"and --chip is {chip}")
        raise Missing(f"--rom {rom}: the VBIOS of a {found or 'card of another maker'} ({vendor:04x}:{device:04x}), {why}")
    name = f"{Path(rom).name} ({vendor:04x}:{device:04x}{'' if found else ', CHIP NOT KNOWN'}{'' if last else ', INCOMPLETE: its chain of images goes past the end of the file'})"
    return name, data, start, device


def pascal_start(chip, rom):
    """The inputs of a Pascal start from the P40 recording: (trace, rom, plan). The plan says which words of the recording
    change for this card: none for a P40 VBIOS on GP102; else the chip id in PMC_BOOT_0 and _42 and the PCI ids of the VBIOS
    in the mirror of the configuration space. Every other value stays that of the P40."""
    trace = fw.nvx_where.P40_TRACE
    try:
        digest = hashlib.sha256(trace.read_bytes()).hexdigest()
    except OSError as error:
        raise Missing(f"--chip {chip}: {trace}: {error.strerror}. It is the public Tesla P40 recording (README.md, Setup)") from None
    if digest != P40_SHA256:
        raise Missing(f"--chip {chip}: {trace} is not the public Tesla P40 recording (SHA-256 {P40_SHA256}); give another trace with --trace")
    if not rom:
        if chip != "GP102" or not fw.nvx_where.P40_ROM.is_file():
            raise Missing(f"--chip {chip} needs --rom: the VBIOS of a {chip} board (the P40 recording holds no VBIOS)")
        rom = str(fw.nvx_where.P40_ROM)
    name, data, start, device = read_rom(rom, chip)
    words, subsystem = {}, None
    if PASCAL[chip] != PASCAL["GP102"]:
        words.update({0: PASCAL[chip], 0xa00: PASCAL[chip] & 0x1ff00000 | 0x000a1000})
    if device != P40_DEVICE:
        pcir = start + struct.unpack_from("<H", data, start + 0x18)[0]
        words[CONFIG_MIRROR] = device << 16 | 0x10de
        words[CONFIG_MIRROR + 8] = int.from_bytes(data[pcir + 13:pcir + 16], "little") << 8 | PASCAL[chip] & 0xff
        subsystem = (lab("inventory").describe_bytes(data).get("subsystem") or {}).get("value")
        if subsystem:
            vendor, board = (int(x, 16) for x in subsystem.split(":"))
            words[CONFIG_MIRROR + 0x2c] = words[CONFIG_MIRROR + 0x40] = board << 16 | vendor
    return str(trace), rom, {"chip": chip, "device": device, "words": words, "rom": name, "subsystem": subsystem}


def pascal_assume(plan, assume):
    """The registers set by hand in a Pascal start: those of the recording, and what --assume gives."""
    return {**P40_ASSUME, **(P40_OTHER_ASSUME if plan["words"] else {}), **(assume or {})}


def other_card(card, pci, identity, first):
    """pci, identity and first registers of the traced card with the ids of --card, in the PCI record and in the mirror that
    stock reads them from."""
    device, subsystem = card
    words = {CONFIG_MIRROR: device << 16 | pci["vendor"]}
    pci = dict(pci, device=device)
    if subsystem is not None:
        pci["subsystem"] = subsystem
        word = subsystem << 16 | pci["subsystem_vendor"]
        words.update({o: word for o in (CONFIG_MIRROR + 0x2c, CONFIG_MIRROR + 0x40) if o == CONFIG_MIRROR + 0x2c or o in first})
    first.update(words)
    return pci, {**identity, **words}


def gv100_identity(first):
    """pci_identity() of the V100 of upstream's trace, from recorded data only: device id, subsystem and class from the PCI
    mirror in the trace; place, BARs and interrupt from v100_description()."""
    return pci_identity(first, prom_image(first), mmiotrace_card(v100_description()))


def use_identity(crb, pci):
    """Upstream's attach takes this card. gpu_world() bound its own Tesla V100 as the default of `pci` at import, so a new
    crb.V100_PCI alone does not reach it. The harness also answers 1 for every card in _nv030607rm, a property of the virtual
    workstation licence that stock itself derives from the device id (_nv022633rm, _nv038618rm): stock's own function runs."""
    crb.V100_PCI = pci
    crb.gpu_world.__defaults__ = (None, pci)
    if "_nv030607rm" in crb.HOOKS:
        crb.E.cpu.hook_del(crb.HOOKS.pop("_nv030607rm"))
        crb.E.handlers.pop("_nv030607rm", None)


def trace_accesses(path):
    """Each 32-bit BAR0 access of a trace as (is a write, register, value), without the memory window and the timer, which
    have their own models."""
    with open_trace(path) as f:
        base = None
        for line in f:
            if line[:12] == "vfio_region_":  # vfio_region_write  (0000:0a:00.0:region0+0xe4fc, 0xc80, 4)
                if ":region0+" not in line or "4)" not in line:
                    continue
                words = line.split(":region0+", 1)[1].replace(",", " ").replace(")", " ").split()
                off, write = int(words[0], 16), line[12] == "w"
                if len(words) < (3 if write else 4) or words[2 if write else 1] != "4":
                    continue
                value = int(words[1 if write else 3], 16)
            else:
                w = line.split()
                if is_card(w):
                    base = base or int(w[4], 16) & ~0xf
                if compact(w):
                    off, write, value = int(w[1], 16), w[0] == "w", int(w[2], 16)
                elif len(w) < 6 or w[0] not in ("R", "W") or w[1] != "4" or base is None:
                    continue
                else:
                    off, write, value = int(w[4], 16) - base, w[0] == "W", int(w[5], 16)
            if 0 <= off < BAR0_SIZE and not WINDOW <= off < WINDOW + WINDOW_SIZE and off not in TIMER:
                yield write, off, value


def register_behaviour(rows):
    """What the accesses of a trace show about each register: ({register: bits that hold}, {register: {written value:
    [[n, value], ...]}} where some bit does not hold: up to the n-th write of it after the start the register settles at value, {register: its different successive reads},
    {register: value when PreInit started} or None when the trace has no such start).
    A bit holds when the value that settles after a write always has the bit that was written; a trigger or status bit
    does not. The settled value is that of the first read after the write, or of the last one of a wait loop: reads that
    follow each other within POLL_GAP accesses. A later change is not an answer to the write (firmware made it)."""
    last, settled, holds, answers, later, count, read_at = {}, {}, {}, {}, {}, 0, {}
    value_read, reads, start, writes, before = {}, [], None, collections.Counter(), {}

    def settle(off, value):
        rows = answers.setdefault(off, {}).setdefault(last[off], [])
        if rows and rows[-1][1] == value:
            rows.pop()
        rows.append([writes[off, last[off]], value])
        holds[off] = holds.get(off, 0xffffffff) & ~(last[off] ^ value)
    for write, off, value in rows:
        count += 1
        if start is None:
            reads = (reads + [None if write else off])[-3:]
            if reads in PREINIT_READS:
                start, later = (dict(last), dict(value_read)), {}
                for old in list(settled):
                    settle(old, settled.pop(old))
                    del last[old]
                before, answers = answers, {}
                writes.clear()
        if write:
            read_at.pop(off, None)
            if off in settled:
                settle(off, settled.pop(off))
            last[off] = value
            writes[off, value] += 1
        else:
            if off in last and (off not in settled or count - read_at[off] <= POLL_GAP):
                settled[off], read_at[off] = value, count
            value_read[off] = value
            if off not in later or later[off][-1] != value:
                later.setdefault(off, []).append(value)
    for off, value in settled.items():
        settle(off, value)
    for off, values in before.items():  # a write that the trace has only before the start
        for value, rows in values.items():
            answers.setdefault(off, {}).setdefault(value, rows[-1:])
    if start:
        written, read = start
        start = {o: written.get(o, 0) & holds.get(o, 0xffffffff) | read.get(o, 0) & ~holds.get(o, 0xffffffff) & 0xffffffff
                 if o in written else v for o, v in {**read, **written}.items()}
    return ({o: b & 0xffffffff for o, b in holds.items()}, {o: a for o, a in answers.items() if ~holds[o] & 0xffffffff},
            {o: v for o, v in later.items() if v[1:]}, start)


def pmu_exchange(rows):
    """What the PMU firmware did in a trace, from the PreInit start to the next one. The host sends a command when it moves a
    command queue head, so every answer belongs to the number of commands before it. Returns {"first": values before a
    write, "heads": [(commands, message queue head)], "reads": {(commands, address): [memory words that the host read]},
    "commands": [{address: word written before command n}], "after": [{register: value that the trace reads
    first after n commands, if it is not the last one read or written}]}: also what the firmware's register scripts did."""
    first, heads, reads, commands, ports, seen = {}, [], {}, [{}], {}, []
    after, known = [{}], {}
    started = not PREINIT_READS  # a driver that starts the PMU from the first access of the trace on
    for write, off, value in rows:
        seen = (seen + [None if write else off])[-3:]
        if seen in PREINIT_READS:
            if started:
                break
            started = True
        if off not in PMU_REGISTERS:
            if started and not write and known.get(off, value) != value and len(after) > 1:
                after[-1].setdefault(off, value)
            known[off] = value
            continue
        if not started:
            continue
        if off in PMU_PORTS:
            address = ports.get(off - 4, 0)
            if write:
                commands[-1][address & 0xffffff] = value
            else:
                reads.setdefault((len(commands) - 1, address & 0xffffff), []).append(value)
            ports[off - 4] = address + (4 if address >> (24 if write else 25) & 1 else 0)
        elif write:
            ports[off] = value
            if off in PMU_COMMAND_HEADS:
                commands.append({})
                after.append({})
        else:
            if off not in ports:
                first.setdefault(off, value)
            if off == PMU_MESSAGE_HEAD and (not heads or heads[-1][1] != value):
                heads.append((len(commands) - 1, value))
    return {"first": first, "heads": heads, "reads": reads, "commands": commands[:-1], "after": after} if heads else None


class BlockLimit(Exception):
    """An initialiser ran more basic blocks than its limit."""


class PollStuck(Exception):
    pass


def upstream_paths():
    for folder in (str(VBIOSLAB / "vbioslab"), str(UPSTREAM / "tools")):
        if folder not in sys.path:
            sys.path.insert(0, folder)


def world_code(text):
    """The code of this file that can change a world: class World and every top-level name that it reaches, without comments
    and docstrings. An edit of a command or of a reply does not change it, so it does not force a new build."""
    import ast
    names = {}
    for node in ast.parse(text).body:
        targets = [node.name] if hasattr(node, "name") else [
            n.id for t in getattr(node, "targets", [getattr(node, "target", None)]) if t for n in ast.walk(t) if isinstance(n, ast.Name)]
        for name in targets:
            names.setdefault(name, []).append(node)
    todo, seen = ["World"], {"Progress": []}  # what it prints is not part of a world
    while todo:
        name = todo.pop()
        if name in seen or name not in names:
            continue
        for node in names[name]:
            for inner in ast.walk(node):
                body = getattr(inner, "body", None)
                if isinstance(body, list) and body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                        and isinstance(body[0].value.value, str):
                    body[0].value.value = ""
                if isinstance(inner, ast.Name):
                    todo.append(inner.id)
        seen[name] = [ast.dump(node) for node in names[name]]
    return seen


def lab_modules(first):
    """The files of vbios-lab that this module of it imports, and that they import: the only ones that a world depends on."""
    import ast
    todo, seen = [first], {}
    while todo:
        name = todo.pop()
        path = VBIOSLAB / "vbioslab" / f"{name}.py"
        if name in seen or not path.is_file():
            continue
        seen[name] = path
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                todo += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                todo.append(node.module)
    return [seen[n] for n in sorted(seen)]


def cache_path(chip, stage, trace, rom, patience, assume=None, card=None, pascal=None):
    """The file of the world with these inputs, or None: the cache is off or an input is not a readable file."""
    folder = cache.folder(fw.HOME)
    if not folder:
        return None
    upstream_paths()
    import unicorn
    files = [stock_object(), Path(fw.__file__), Path(cache.__file__),
             *sorted((UPSTREAM / "tools").glob("*.py")), *lab_modules("registers"),
             VBIOSLAB / "vbioslab/nvoc_classes.json", UPSTREAM / "analysis/closed-driver-580/rmapi-userspace.json",
             *([HERE / "nvx_entry.py"] if START == "entries" else [])]
    values = dict(driver=(DRIVER, sorted((k, repr(v)) for k, v in nvx_profile.names(DRIVER).items() if not isinstance(v, set))),
                  chip=chip, stage=stage, patience=float(patience), unicorn=unicorn.__version__, code=sorted(world_code(Path(__file__).read_text()).items()), python=sys.version_info[:2])
    if trace:
        values["trace"] = Path(trace).name
        files += [Path(trace), *([Path(rom)] if rom else [])]  # the PCI identity comes from these two
        values["rom"], values["assume"] = bool(rom), sorted((assume or {}).items())
    elif chip == "GV100":
        files += [UPSTREAM / GV100_TRACE, v100_description()]
    else:
        import registers
        entries = [t for t in registers.TRACES if t["name"] == fw.TRACE_ID]
        values["trace"] = entries
        paths = [Path(t["path"]).expanduser() for t in entries if t.get("path")]
        files += [*paths, *(f for p in paths for f in vfio_files(p))]
        if not entries or not all(t.get("path") for t in entries):
            return None
        if assume:
            values["assume"] = sorted(assume.items())
        if rom:
            values["rom"], files = True, [*files, Path(rom)]
    if card:
        values["card"] = card
    if pascal:
        values["pascal"] = sorted(pascal["words"].items()), pascal["rom"]
    try:
        return folder / f"{chip.lower()}-{cache.key(values, files)[:32]}.world"
    except OSError:  # a missing input: the build reports it
        return None


def _plain(container):
    """A container without its entries that are objects and code; a load keeps the ones that it made itself."""
    if isinstance(container, list):
        return list(container)
    out = {}
    for k, v in container.items():
        try:
            cache.encode(v)
        except TypeError:
            continue
        out[k] = v
    return out


class Progress:
    """Tells on stderr, every 15 seconds, what a long start of stock is doing; a quick one prints nothing."""
    def __init__(self, every=15):
        self.every, self.started, self.what, self.end = every, time.time(), "", threading.Event()
        self.first = " (a whole start takes about 5 minutes; the next run with the same inputs loads it in seconds)"

    def __enter__(self):
        threading.Thread(target=self.watch, daemon=True).start()
        return self

    def __exit__(self, *_error):
        self.end.set()

    def now(self, what):
        self.what = what

    def say(self, text):
        print(f"nvx-exec: [{time.time() - self.started:.0f} s] {text}", file=sys.stderr, flush=True)

    def watch(self):
        while not self.end.wait(self.every):
            self.say(f"building the world: {self.what}{self.first}")
            self.first = ""


class World:
    """Upstream's stock world with the instruments of this tool."""
    thread = 0  # the thread record for calls into stock code
    answered, assumed, pmu_trace, pmu, trace_time, link, channels = {}, {}, None, {"after": {}}, None, 0, {}  # defaults, replaced and never changed
    card = None  # --card: (device, subsystem or None)
    pci, identity = None, {}  # the PCI identity of the traced card, and the mirror registers that it fills
    pascal, attach_invented = None, ()  # pascal_start()'s plan; registers that the attach read without a recorded value

    def __init__(self, chip="GM107", light=False, stage="load", trace=None, rom=None, patience=None, assume=None, card=None):
        """Build the world, or load the one that an earlier build with the same inputs stored (nvx_worldcache.py)."""
        started, path, saved, note = time.time(), None, None, ""
        os.environ["NV_KERNEL_O_BINARY"] = str(stock_object())
        upstream_paths()
        if chip in PASCAL and not trace:
            trace, rom, self.pascal = pascal_start(chip, rom)
            assume = pascal_assume(self.pascal, assume)
        if START == "entries":
            chip = f"R{DRIVER.split('.')[0]}"  # until the trace names it
        patience = patience or (PASCAL_PATIENCE if self.pascal else PATIENCE)
        if not light:  # a light world (sweep) has other hooks and is not stored
            path = cache_path(chip, stage, trace, rom, patience, assume, card, self.pascal)
        if path:
            try:
                saved = cache.read(path)
            except (OSError, ValueError, KeyError, TypeError, RecursionError, struct.error, zlib.error) as error:
                note = f"; {path.name} was damaged ({error})"
        self.assumed, self.card = dict(assume or {}), card
        if START == "entries" and not trace:
            raise Missing(f"--driver {DRIVER} has no default world: give the --trace of the board")
        if card and not trace and chip != "GV100":
            raise Missing("--card needs --trace or --chip GV100")
        if self.assumed and not trace and chip != "GM107":
            raise Missing("--assume needs --trace")
        if rom and not trace and chip != "GM107":
            raise Missing(f"--rom needs --trace, or --chip GM107: the {chip} recording has no mode for the VBIOS of another card")
        self.other_rom = "" if trace or not rom else self.describe_rom(rom)
        tape = cache.Tape(saved[0]["tape"] if saved else None)
        import rmapi_binary_emulator as rbe
        originals = {n: getattr(rbe.Emulator, n) for n in ("call", "allocate", "read", "q", "d")}
        for n, function in originals.items():
            setattr(rbe.Emulator, n, tape.through(n, function))
        try:
            if saved or light:
                self.construct(chip, light, stage, trace, rom, patience, tape, saved)
            else:
                with Progress() as self.progress:
                    self.progress.now("reading the trace")
                    self.construct(chip, light, stage, trace, rom, patience, tape, saved)
        finally:
            self.progress = None
            tape.on = False
            for n, function in originals.items():
                setattr(rbe.Emulator, n, function)
        self.how = "loaded" if saved else "built"
        if saved:
            self.origin = f"loaded in {time.time() - started:.1f} s from {path}, {saved[0]['built']}"
            return
        self.origin = f"built in {time.time() - started:.0f} s{note}"
        if path:
            try:
                self.store(path, tape)
                self.origin += f", stored in {path}"
            except OSError as error:
                self.origin += f", not stored ({path.parent}: {error.strerror})"
        if note or "not stored" in self.origin:
            print(f"nvx-exec: world {self.origin}", file=sys.stderr)

    def describe_rom(self, rom):
        """What the label says of a VBIOS that is not the one of the recorded GM107."""
        return read_rom(rom, "GM107")[0]

    def swap_rom(self, rom):
        """The recorded card with the VBIOS of another card: no word of the recorded PROM stays, and e208, which holds the place of
        the first expansion ROM in the flash, gets the place of it in this file (bit 0: the window starts there)."""
        start = first_rom(Path(rom).read_bytes())
        self.first = {o: v for o, v in self.first.items() if not PROM <= o < PROM + PROM_SIZE}
        if 0xe208 not in self.assumed:
            self.first[0xe208] = start and start | 1
        self.first.update(self.assumed)  # also one in the PROM window
        self.holds[0xe208] = 0xffffffff  # stock clears bit 0 to see the whole flash; the trace of the recorded card has no write of it

    def construct(self, chip, light, stage, trace, rom, patience, tape, saved):
        import rmapi_binary_emulator as rbe
        rbe.DIGEST = OBJECT_SHA256 or rbe.DIGEST
        if not rbe._matches_digest(stock_object()):
            raise Missing(f"driver object: {stock_object()} is not the {DRIVER} file that this tool expects "
                          f"(SHA-256 {rbe.DIGEST})")
        if START == "entries":
            import nvx_entry
            rbe.ORIGINAL = stock_object()
            crb = nvx_entry.emulator(rbe)  # in the place of upstream's harness, which names functions of 580
        else:
            import check_rmapi_binary as crb
        self.patience = patience
        self.chip, self.E, self.crb, self.allocs = chip, crb.E, crb, []
        allocate = self.E.allocate

        def tracked_allocate(size, fill=0):
            self.quiet = True
            address = allocate(size, fill)
            self.quiet = False
            self.allocs.append((address, size))
            top = next((f for f in reversed(self.shadow[-3:]) if f[1] == ALLOCATOR), None) if getattr(self, "running", False) else None
            if top:  # for nvx_graph.py: which call made this block
                self.sites[address] = self.E.q(top[0])
            return address
        self.E.allocate, self.quiet, self.undo, self.rec = tracked_allocate, False, None, None
        self.seen, self.pairs, self.sites = {}, set(), {}
        self.blaming, self.calls, self.trace_time, self.later, self.polls = False, [], None, {}, {}
        self.memory, self.window, self.touched, self.blocks, self.block_limit = {}, None, set(), 0, None
        self.baseline = None if light else cache.snapshot(self.E.cpu)  # memory before the builder
        tape.on = True
        if trace:
            world = self.board_world(crb, trace, rom, tape)
        elif chip == "GV100":
            import oracle_rm_multistate as om
            crb.TRANSCRIPT = UPSTREAM / GV100_TRACE
            first = dict(crb.first_reads())
            self.pci, self.identity = gv100_identity(first)
            if self.card:
                self.pci, self.identity = other_card(self.card, self.pci, self.identity, first)
            use_identity(crb, self.pci)  # not upstream's default card, whose BARs are of another boot
            world = om.build_unicorn_world()
            self.first = {**first, **self.identity}
            self.trace, self.narrow = GV100_TRACE, set()
        else:
            import registers
            registers.trace_first_reads = tape.through("trace_first_reads", registers.trace_first_reads)
            world = fw.build_world(trace_calls=False)
            self.pci, self.identity = world["pci"], world["identity"]
            self.first = {**world["trace_first_reads"], **self.identity}

            def narrow_reads():
                index = registers._trace_index(next(t for t in registers.TRACES if t["name"] == fw.TRACE_ID))[0]
                return {o for o, r in index.items() if r["first_read"] and r["first_read"].get("width", 4) < 4}
            self.narrow = tape.through("narrow_reads", narrow_reads)()
            self.trace = fw.TRACE_ID
        self.holds, self.answers, self.stored, self.asked = {}, {}, {}, {}
        self.pmu_trace, self.pmu = None, {"started": False, "commands": 0, "message": 0, "set": {}, "memory": {}, "count": {}, "new": {}, "other": [], "after": {}, "sent": 0, "surface": 0}
        if not saved:
            import registers
            source = trace or (UPSTREAM / GV100_TRACE if chip == "GV100" else
                               next((t.get("path") for t in registers.TRACES if t["name"] == fw.TRACE_ID), None))
            if source:
                rows = list(trace_accesses(Path(source).expanduser()))
                self.holds, self.answers, later, start = register_behaviour(rows)
                self.pmu_trace = pmu_exchange(rows)
                self.first.update(start or {})
                self.narrow -= set(start or ())
                self.later = self.later or later
            if self.assumed and not trace:  # the GM107 world of the configured trace (board_world does this for --trace)
                if known := sorted(set(self.assumed) & set(self.first) - {MEMORY_STRAP}):
                    raise Missing("--assume is for a register that the trace does not have; it has " + ", ".join(f"{o:06x}" for o in known))
                self.first.update(self.assumed)
        if self.other_rom:
            self.swap_rom(rom)
        if self.card or self.pascal:  # the trace's values at PreInit must not bring the traced ids back
            self.first.update(self.identity)
        if self.pascal:
            self.later = {o: v for o, v in self.later.items() if o not in self.pascal["words"]}
        tape.finish()
        self.E.cpu.__dict__.pop("emu_start", None)  # upstream limits a call to 200 ms and 200,000 instructions
        self.allocs.sort()
        self.world = world
        self.host_pages()  # before the answers: it installs handlers, and a second one for a name would return twice
        for name, answer in KERNEL_ANSWERS.items():
            if name not in self.E.handlers and name in self.E.externals:
                crb.HOOKS[name] = self.E.install(name, lambda _a, answer=answer: answer)
        self.config_space()
        for name, value in KERNEL_VARIABLES.items():
            if name not in self.E.externals:
                continue
            self.E.wq(self.E.externals[name], value)
        self.gpu, self.supplied, self.shadow = world["seq"].gpu, {}, []
        if saved:
            state, pages = saved
            self.objects, self.allocs[:] = state["world_attributes"]["objects"], state["world_attributes"]["allocs"]
            self.instrument(light)
            self.restore(state, pages)
            return
        self.children()
        self.attached = tuple(self.objects)
        self.E.wq(self.card_state() + PCI_HANDLE, PCI_DEVICE)
        self.instrument(light)
        self.thread = self.E.allocate(0x400)
        if ADAPTER_START:
            self.adapter_defaults()
        if rom:
            data = Path(rom).read_bytes()
            self.rom_flash = data, first_rom(data) or 0
        self.vbios(Path(rom).read_bytes() if rom else prom_image(self.first), required=bool(trace or rom))
        self.context = self.E.cpu.context_save()
        self.ran, self.not_ran, self.prepare_invented, self.prepare_records, self.prepare_pmu = [], [], set(self.attach_invented), [], 0
        if stage != "attach":
            self.prepare(stage)

    prepare_pmu = 0  # requests to the PMU that got a modelled reply before the first call of the user
    attached = ()  # the names of the objects at attach; stock deletes some of them during its start
    other_rom = ""  # the VBIOS of another card on the recorded card's registers
    rom_flash = None  # (bytes of the --rom file, where its first expansion ROM starts)

    # The state that a stored world holds, beside memory and registers.
    ATTRIBUTES = ("allocs", "objects", "lower", "named", "gpu", "chip", "trace", "first", "narrow", "later", "polls",
                  "trace_time", "has_vbios", "ran", "not_ran", "prepare_invented", "prepare_pmu", "shadow", "supplied",
                  "quiet", "blaming", "calls", "timer", "latch", "latched", "fault", "running", "previous",
                  "pci", "identity", "rom_flash", "attached", "other_rom", "pascal", "attach_invented", "buffers", "saved", "undo", "memory", "window", "touched", "holds", "answers", "stored", "asked", "pmu_trace", "pmu", "link", "channels", "thread", "seen", "pairs", "sites")

    @property
    def prepare_records(self):
        """The record of each initialiser call. A loaded world decodes it on first use: it is most of the file's data."""
        if isinstance(self._records, str):
            self._records = cache.loads(self._records)
        return self._records

    @prepare_records.setter
    def prepare_records(self, value):
        self._records = value

    def containers(self):
        """{name: a dict or list of upstream's modules and world}. Hooks hold references to these, so a load fills them."""
        seq = self.world["seq"]
        out = {"state": self.crb.state, "gpu_state": self.crb.gpu_state, "first_reads": self.crb._first_reads,
               "os_state": self.pages, "seq": seq.__dict__, "calls": self.E.calls, "continuations": self.E.continuations}
        out.update({f"world.{k}": v for k, v in self.world.items()
                    if isinstance(v, (dict, list)) and k not in ("crb", "seq", "E")})
        return out

    def store(self, path, tape):
        cpu = self.E.cpu
        values = {k: v for k, v in self.world.items() if isinstance(v, (int, bytes))}
        contexts = {k: cache.get_registers(cpu, v) for k, v in self.world.items() if k == "saved_ctx"}
        containers = self.containers()
        # A dict inside one of these that a hook holds is filled in place too.
        containers["gpu_state.registers"] = self.crb.gpu_state["registers"]
        state = dict(tape=tape.rows, built=f"built {time.strftime('%Y-%m-%d %H:%M')}", heap=self.E.heap,
                     world_attributes={n: getattr(self, n) for n in self.ATTRIBUTES if hasattr(self, n)},
                     records=cache.dumps(self.prepare_records), world_values=values, world_contexts=contexts, containers={k: _plain(v) for k, v in containers.items()},
                     context=cache.get_registers(cpu, self.context), registers=cache.get_registers(cpu),
                     regions=[(a, b) for a, b, _p in cpu.mem_regions()])
        cache.write(path, state, cache.changed_pages(cpu, self.baseline))

    def restore(self, state, pages):
        cpu = self.E.cpu
        if [(a, b) for a, b, _p in cpu.mem_regions()] != [tuple(r) for r in state["regions"]]:
            raise AssertionError("world cache: the mapped regions differ from those of the built world")
        cache.restore_pages(cpu, self.baseline, pages)
        containers = self.containers()
        for name, value in state["containers"].items():
            target = containers[name] if name != "gpu_state.registers" else self.crb.gpu_state["registers"]
            if isinstance(target, list):
                target[:] = value
                continue
            if name == "gpu_state":
                value = {**value, "registers": target["registers"]}
            elif name == "seq":
                value = {**target, **value}
            target.clear()
            target.update(value)
        self.prepare_records = state["records"]
        self.world.update(state["world_values"])
        for name, values in state["world_contexts"].items():
            self.world[name] = cache.make_context(cpu, values)
        for name, value in state["world_attributes"].items():
            if name in ("shadow", "previous", "allocs"):  # hooks hold these lists
                getattr(self, name)[:] = value
            elif name in ("seen", "pairs"):
                getattr(self, name).clear()
                getattr(self, name).update(value)
            else:
                setattr(self, name, value)
        self.lower = {k.lower(): v for k, v in self.objects.items()}
        self.E.heap = state["heap"]
        self.context = cache.make_context(cpu, state["context"])
        cache.set_registers(cpu, state["registers"])

    def config_space(self):
        """The kernel's PCI configuration reads answer with the card's space as the trace has it in the mirror; a word that it
        does not have is an invented read, as every register."""
        card = self.pci or self.crb.V100_PCI
        place = [card[k] for k in ("domain", "bus", "slot", "function")]

        def handle(a):
            if [a[0] & 0xffffffff, a[1] & 0xff, a[2] & 0xff, a[3] & 0xff] != place:
                return 0  # stock looks for host bridges, too: no other device answers
            for pointer, value in ((a[4], card["vendor"]), (a[5], card["device"])):
                if pointer:
                    self.E.write(pointer, value.to_bytes(2, "little"))
            return PCI_DEVICE

        def read(size):
            def answer(a):
                known = a[0] == PCI_DEVICE
                self.E.write(a[2], (self.access("R", CONFIG_MIRROR + (a[1] & 0xfff), None, size) if known else (1 << 8 * size) - 1).to_bytes(size, "little"))
                return 0 if known else 0x56
            return answer
        for name, handler in {"os_pci_init_handle": handle, **{f"os_pci_read_{n}": read(s) for n, s in (("byte", 1), ("word", 2), ("dword", 4))}}.items():
            if name in self.crb.HOOKS:  # a second handler for a name would return twice
                self.E.cpu.hook_del(self.crb.HOOKS.pop(name))
                self.E.handlers.pop(name, None)
            self.crb.HOOKS[name] = self.E.install(name, handler)

    def host_pages(self):
        """Host memory of the kernel module: upstream's model of page allocation, kernel mapping and user pages."""
        if "os_state" in self.world:
            self.pages = self.world["os_state"]
            return
        import check_rmapi_memory_binary as pages
        self.pages = pages.os_state

    def board_world(self, crb, trace, rom, tape):
        """Upstream's world (or nvx_entry's) with the PCI identity and the registers of the board in an mmiotrace."""
        _card, first, _state, self.later = tape.through("read_mmiotrace", read_mmiotrace)(trace)
        first = dict(first)
        for off, value in zip(TIMER, (0x1000, 0)):  # the timer model starts from a value
            first.setdefault(off, value)
        if known := sorted(set(self.assumed) & set(first) - {MEMORY_STRAP}):
            raise Missing("--assume is for a register that the trace does not have; it has " + ", ".join(f"{o:06x}" for o in known))
        first.update(self.assumed)
        image = Path(rom).read_bytes() if rom else prom_image(first)
        if not image:
            raise Missing(f"--trace {trace} has no reads of the PROM: give the VBIOS of this board with --rom")
        card, words = mmiotrace_card(trace), {}
        if self.pascal:  # the card is that of the VBIOS
            card["device"], words = self.pascal["device"], self.pascal["words"]
            first.update(words)
        self.pci, self.identity = pci_identity(first, image, card)
        first.update(self.identity)
        self.identity = {**self.identity, **words}
        if self.card:
            self.pci, self.identity = other_card(self.card, self.pci, self.identity, first)
        chip = first.get(0, 0) >> 20 & 0x1ff
        label = CHIPS.get(chip, f"{chip:#x}")
        if START == "entries":
            import nvx_entry
            self.chip, self.trace, self.narrow, self.first = label, Path(trace).name, set(), first
            return nvx_entry.build(crb, LAYOUT, self.pci, BAR0, PCI_DEVICE)
        import oracle_rm_multistate as om
        use_identity(crb, self.pci)
        registers = dict(first)
        for off in [*crb.UNTRACED_REGISTERS, *crb.ATTACH_REGISTERS, 0x610018]:
            registers.setdefault(off, 0)
        crb.first_reads, crb.transcript_registers = (lambda: dict(first)), (lambda overrides=None: dict(registers))
        self.chip, self.trace, self.narrow, self.first = label, Path(trace).name, set(), first
        if not self.pascal:
            return om.build_unicorn_world()
        self.trace = "of a Tesla P40 (public)"
        # Another chip's attach can read a register that the P40's driver never read. As every read without a recorded
        # value, it returns 0 and the reply names it. (After the attach, access() answers the reads and does the same.)
        recorded, missing = crb.GPU_FIXTURES[READ32], set()

        def attach_read(a):
            off = a[2] & 0xffffffff
            if off not in crb.gpu_state["registers"]:
                missing.add(off)
                crb.gpu_state["registers"][off] = 0
            return recorded(a)
        crb.GPU_FIXTURES[READ32] = attach_read
        try:
            return om.build_unicorn_world()
        finally:
            crb.GPU_FIXTURES[READ32] = recorded
            self.attach_invented = tuple(sorted(missing))

    def vbios(self, image, required):
        """Give stock the image through its own path for an image from the platform. The parse is part of prepare()."""
        self.has_vbios = bool(image) and (VBIOS_IMAGE is None or "OBJVBIOS" in self.objects)
        if not self.has_vbios or VBIOS_IMAGE is None:  # without it the driver reads the image from the card itself
            return
        obj, start = self.objects["OBJVBIOS"], first_rom(image) or max(image.find(b"\x55\xaa"), 0)
        address = self.E.allocate(len(image) + 0x1000)
        self.E.cpu.mem_write(address, image[start:])
        self.E.cpu.mem_write(obj + 0x2e7, b"\0")  # upstream marks the image as loaded, without an image
        rec = self.call(VBIOS_IMAGE, ["gpu", "OBJVBIOS", hex(address), hex(len(image) - start)])
        self.has_vbios = rec["ok"] and not rec["return"] & 0xffffffff
        if not self.has_vbios and required:
            raise Missing(f"stock did not accept the VBIOS image: {rec['stop'] or hex(rec['return'])}")

    def at(self, trace, seconds):
        """Registers get their last value before this time in the trace, also those that the world wrote; the timer model stays."""
        _card, _first, state, self.later = read_mmiotrace(trace, seconds)
        self.stored = {o: v for o, v in self.stored.items() if o not in state}
        self.pmu["after"] = {o: v for o, v in self.pmu["after"].items() if o not in state}
        self.link = 0  # the trace has the link status of that time
        self.first.update((o, v) for o, v in state.items() if o not in TIMER)
        self.trace_time = seconds

    # Objects.
    def children(self):
        if START == "entries":  # no table of child objects for this version: the objects that the start made
            self.objects, self.named = dict(self.world["objects"]), {}
            self.lower = {k.lower(): v for k, v in self.objects.items()}
            return
        rows = json.loads((VBIOSLAB / "vbioslab/nvoc_classes.json").read_text())
        offsets = sorted({r["gpu_offset"] for r in rows if r["gpu_offset"] is not None} | {0x2438 + 8})
        names = {r["gpu_offset"]: r["name"] or f"child_{r['gpu_offset']:x}" for r in rows}
        self.objects = {"gpu": self.gpu}
        for off, after in zip(offsets, offsets[1:]):
            for i in range(min((after - off) // 8, 32)):
                if p := self.E.q(self.gpu + off + 8 * i):
                    self.objects[names[off] + (f".{i}" if i else "")] = p
        self.lower = {k.lower(): v for k, v in self.objects.items()}
        bases = [a for a, _ in self.allocs]
        self.named = {bases[bisect.bisect_right(bases, p) - 1]: (n, p) for n, p in self.objects.items() if p >= HEAP}

    def extent(self, address):
        i = bisect.bisect_right(self.allocs, (address, 1 << 62)) - 1
        if i >= 0 and self.allocs[i][0] <= address < self.allocs[i][0] + self.allocs[i][1]:
            return self.allocs[i]
        return None

    def place(self, address):
        """(object, offset) of a heap address."""
        e = self.extent(address)
        if not e:
            return "heap", address - HEAP
        if e[0] in self.named:
            name, start = self.named[e[0]]
            return name, address - start
        return f"alloc_{e[0] - HEAP:x}", address - e[0]

    def pointer_to(self, base):
        """The first named object with a field that holds this allocation."""
        want = struct.pack("<Q", base)
        for name, start in self.objects.items():
            if e := self.extent(start):
                blob = self.E.read(start, e[0] + e[1] - start)
                at = blob.find(want)
                if at >= 0 and at % 8 == 0:
                    return f"*{name}+{at:#x}"
        return None

    def owner_of(self, symbol):
        """(object, slot) of the child objects whose method table holds the function."""
        want, out = struct.pack("<Q", self.E.by_name[symbol]), []
        for name, start in self.objects.items():
            e = self.extent(start)
            blob = self.E.read(start, e[0] + e[1] - start) if e else b""
            at = blob.find(want)
            if at >= 0 and at % 8 == 0:
                out.append((name, at))
        return out

    def argument(self, text):
        t = text.strip()
        try:
            return int(t, 0)
        except ValueError:
            pass
        if t == "buf" or t.startswith(("buf:", "buf=")):
            size = int(t[4:], 0) if t[3:4] == ":" else 0x1000
            address, at = self.E.allocate(size), 0
            self.buffers.append((address, size))
            for word in t[4:].split(",") if t[3:4] == "=" else ():
                off, colon, val = word.rpartition(":")
                at = int(off, 0) if colon else at
                if at + 4 > size:
                    raise Missing(f"argument {text!r}: offset {at:#x} is outside the buffer of {size:#x} bytes")
                self.E.wd(address + at, int(val, 0))
                at += 4
            return address
        m = re.fullmatch(r"(\*?)([\w.]+)([+-]\w+)?", t)
        if not m or m[2].lower() not in self.lower:
            if gone := next((n for n in self.attached if n.lower() == t.lstrip("*").split("+")[0].lower() and n not in self.objects), None):
                raise Missing(f"argument {text!r}: stock deleted {gone} during its start (it does so when the engine's PreInit does not succeed); "
                              "--stage attach still has it")
            raise Missing(f"argument {text!r}: not a number, a buffer or an object of this world (see `nvx-exec objects`)")
        address = self.lower[m[2].lower()] + int(m[3] or "0", 0)
        if m[1] and not (value := self.E.q(address)):
            raise Missing(f"argument {text!r}: that field is 0; no code that ran in this world has set it")
        return value if m[1] else address

    # Instruments.
    def instrument(self, light):
        from unicorn import (UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_MEM_INVALID, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE,
                             UC_MEM_WRITE)
        from unicorn import x86_const as x86
        from unicorn.x86_const import UC_X86_REG_RIP, UC_X86_REG_RSP
        E, cpu, crb = self.E, self.E.cpu, self.crb
        names, shadow, ext = E.entry_names, self.shadow, {a: n for n, a in E.externals.items()}
        stubbed = {n for n in E.handlers if n in E.by_name} - {READ32, WRITE32}
        self.pc, self.rsp = (lambda: cpu.reg_read(UC_X86_REG_RIP)), (lambda: cpu.reg_read(UC_X86_REG_RSP))
        previous, pointers = self.previous, self.pointers = [0], collections.deque(maxlen=4096)
        arguments, seen, pairs = [getattr(x86, "UC_X86_REG_" + n) for n in ("RDI", "RSI", "RDX", "RCX", "R8", "R9")], self.seen, self.pairs

        def block(_uc, address, size, _user):
            self.blocks += 1
            if self.block_limit and self.blocks > self.block_limit:
                raise BlockLimit
            name = names.get(address)
            if name:
                rsp = self.rsp()
                ret = E.q(rsp)
                caller = (E.function_at(previous[0] - 1) or "").removesuffix(".cold")
                called = ret == previous[0]  # otherwise a tail jump: the caller keeps its frame, at the same address
                while shadow and (shadow[-1][0] < rsp or called and shadow[-1][0] == rsp):
                    shadow.pop()
                if any(f[1] == caller for f in shadow):
                    while shadow[-1][1] != caller:
                        shadow.pop()
                shadow.append((rsp, name.removesuffix(".cold")))
                if (called and ret, name) not in pairs:  # for nvx_graph.py: who is called from where, and with what
                    pairs.add((called and ret, name))
                    rows = seen.setdefault(name, [])
                    if len(rows) < SEEN_CALLS:
                        rows.append([cpu.reg_read(r) for r in arguments])
                if self.rec and name in stubbed:
                    self.rec["stubs"][name] += 1
            previous[0] = address + size

        def external(_uc, address, _size, _user):
            name = ext.get(address)
            if self.rec and name and not name.startswith("__x86"):
                self.rec["stubs"][name] += 1

        def write(_uc, _access, address, size, value, _user):
            if self.undo is not None:
                self.undo.append((address, bytes(cpu.mem_read(address, size))))
            if self.rec and not light and address < BAR0:
                self.rec["fields"].append((address, size, value & ((1 << 8 * size) - 1), self.pc()))

        def heap_read(_uc, _access, address, size, _value, _user):
            if self.rec:  # one address for each 4 KiB is enough to name the object
                self.rec["object_reads"].setdefault(address >> 12, address)
            if size == 8:  # millions of calls: which of them was null is looked up only for a fault
                pointers.append((address, previous[0]))

        def invalid(_uc, access, address, size, _value, _user):
            self.fault = (access, address, size, self.pc())
            return False

        def bar0_direct(_uc, access, address, size, value, _user):
            off = address - BAR0
            if access == UC_MEM_WRITE:
                self.access("W", off, value & ((1 << 8 * size) - 1), size)
            else:
                cpu_write(address, self.access("R", off, None, size).to_bytes(size, "little"))

        cpu_write = cpu.mem_write

        def aperture(kind, address, size, data=None):
            """A copy or fill that a stub does for stock, on the BAR2 mapping or the window: memory hooks do not see it."""
            out = b""
            for at in range(0, size, 4):
                n = min(4, size - at)
                value = int.from_bytes(data[at:at + n], "little") if data is not None else None
                value = (self.bar2_access(kind, address + at - BAR2, value, n) if address >= BAR2 else
                         self.access(kind, address + at - BAR0, value, n))
                out += value.to_bytes(n, "little") if kind == "R" else b""
            return out

        def mapped(address):
            return self.running and (BAR2 <= address < BAR2 + BAR2_SIZE or
                                     BAR0 + WINDOW <= address < BAR0 + WINDOW + WINDOW_SIZE)
        cpu_read = cpu.mem_read
        cpu.mem_read = lambda address, size: (bytearray(aperture("R", address, size)) if address >= BAR0 and mapped(address)
                                              else cpu_read(address, size))

        def undoable_write(address, data):
            if address >= BAR0 and mapped(address):
                aperture("W", address, len(data), bytes(data))
                return
            if self.undo is not None:
                self.undo.append((address, bytes(cpu.mem_read(address, len(data)))))
            if self.rec and not light and not self.quiet and address >= HEAP and address < HEAP + 0xb000000 and self.running:
                self.rec["fields"].append((address, len(data), None, 0))
            cpu_write(address, data)
        cpu.mem_write = undoable_write
        self.running, self.fault, self.timer = False, None, 0
        self.latch, self.latched = False, {}
        text = (0x10000000, 0x10000000 + E._text_size - 1)
        self.heavy_hooks = [(UC_HOOK_BLOCK, block, *text)]
        cpu.hook_add(UC_HOOK_CODE, external, begin=0x08000000, end=0x0800ffff)
        for begin, end in ((0x20000000, 0x20000000 + len(E.pristine[".data"])), (0x38000000, 0x381fffff),
                           (HEAP, HEAP + 0xb000000)):
            self.heavy_hooks.append((UC_HOOK_MEM_WRITE, write, begin, end))
        # Upstream's world writes pointers to dummy objects into empty ClockManager fields, some of which are masks.
        # Stock did not build them, so they are cleared: a function that needs one then stops and names the field.
        clk = self.objects.get("ClockManager")
        for off in range(0x1490, 0x1560, 8) if clk else ():
            p = E.q(clk + off)
            if (e := self.extent(p)) and e[1] == 0x1000 and E.q(E.q(p)) == PLACEHOLDER:
                E.wq(clk + off, 0)
        if not light:
            self.heavy_hooks.append((UC_HOOK_MEM_READ, heap_read, HEAP, HEAP + 0xb000000))
        self.instrument_heavy()
        cpu.hook_add(UC_HOOK_MEM_INVALID, invalid)
        cpu.mem_map(BAR0 + 0x1000, BAR0_SIZE - 0x1000)
        cpu.mem_map(BAR2, BAR2_SIZE)

        def bar2_direct(_uc, access, address, size, value, _user):
            if access == UC_MEM_WRITE:
                self.bar2_access("W", address - BAR2, value & ((1 << 8 * size) - 1), size)
            else:
                cpu_write(address, self.bar2_access("R", address - BAR2, None, size).to_bytes(size, "little"))
        cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, bar2_direct, begin=BAR2, end=BAR2 + BAR2_SIZE - 1)

        def map_kernel_space(a):
            card = self.card_state()  # nv_state_t: the bus addresses of BAR0 and BAR2 of this card
            registers, bar2 = (E.q(card + at) for at in CARD_BARS)
            if bar2 <= a[0] < bar2 + BAR2_SIZE:
                return BAR2 + a[0] - bar2
            if registers <= a[0] < registers + BAR0_SIZE:
                return BAR0 + a[0] - registers
            # Memory of the PC or of the card that has no model, for example the BIOS area where stock looks for tables: zeros.
            # The channel control area of Pascal, in BAR1, is 2 MiB.
            return E.allocate(a[1]) if a[1] <= 0x200000 else 0
        cpu.hook_del(crb.HOOKS.pop("os_map_kernel_space"))
        crb.HOOKS["os_map_kernel_space"] = E.install("os_map_kernel_space", map_kernel_space)
        cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, bar0_direct, begin=BAR0, end=BAR0 + BAR0_SIZE - 1)
        for name, handler in ((READ32, lambda a: self.access("R", a[2] & 0xffffffff, None, 4)),
                              (WRITE32, lambda a: self.access("W", a[2] & 0xffffffff, a[3] & 0xffffffff, 4) and 0)):
            if not name:  # this version's accesses reach bar0_direct
                continue
            cpu.hook_del(crb.HOOKS.pop(name))
            crb.HOOKS[name] = E.install(name, handler)
        # A window access is data, not a register: it goes to the memory model without the lock and log calls around it.
        for name, kind in ((READ_ACCESS, "R"), (WRITE_ACCESS, "W")):
            if not name:
                continue
            E.install(E.by_name[name], lambda a, kind=kind: self.memory_access(kind, a[3] & 0xffffffff, a[4] & 0xffffffff, 4, 2)
                      if WINDOW <= a[3] & 0xffffffff < WINDOW + WINDOW_SIZE else None)
        for name, action in ((CHANNEL_WAIT, self.finish_channel_work), (PMU_SURFACE, self.pmu_surface)):
            if name:
                self.at_entry(name, action)
        cpu.ctl_flush_tb()  # code that was translated before this point does not call the new hooks

    def answer(self, symbol, value, why):
        """Do not run this stock function: it returns value. For work of firmware that this world does not have; each
        reply names it as answered by hand."""
        name, self.answered = symbol, {**self.answered, symbol: (value, why)}

        def reply(_args):
            if self.rec:
                self.rec["stubs"][name] += 1
            return value
        self.E.install(self.E.by_name[symbol], reply)
        self.E.cpu.ctl_flush_tb()

    def instrument_heavy(self):
        """Hooks for callers, written fields and rewind()."""
        self.heavy = [self.E.cpu.hook_add(kind, hook, begin=begin, end=end) for kind, hook, begin, end in self.heavy_hooks]
        self.E.cpu.ctl_flush_tb()

    def lighten(self):
        """Remove the instruments for callers, fields and rewind(), for a search with many calls. Register accesses stay."""
        while self.heavy:
            self.E.cpu.hook_del(self.heavy.pop())
        self.E.cpu.ctl_flush_tb()

    def card_state(self):
        """The nv_state_t of the card."""
        where, offset = CARD_STATE
        return self.E.q(self.gpu + offset) if where == "gpu" else self.world["nv"] + offset

    def adapter_defaults(self):
        """Run the part of stock's adapter start that fills in the GPU object after the attach."""
        from unicorn import x86_const as x86
        symbol, begin, end, registers = ADAPTER_START
        cpu, start, values = self.E.cpu, self.E.by_name[symbol], {"gpu": self.gpu, "os": self.card_state()}
        context, self.buffers = cpu.context_save(), []

        def part():
            stack = (self.rsp() & ~0xf) - 0x1000
            cpu.reg_write(x86.UC_X86_REG_RSP, stack)
            cpu.reg_write(x86.UC_X86_REG_RBP, stack + 0x200)  # locals are at [rbp + 0x10 to 0x58] in this function
            for name, value in registers.items():
                cpu.reg_write(getattr(x86, "UC_X86_REG_" + name.upper()), values[value])
            cpu.emu_start(start + begin, start + end)
            return 0
        rec = self.observe(symbol, [f"+{begin:#x}..+{end:#x}"], None, part, 20.0)
        cpu.context_restore(context)
        if not rec["ok"]:
            raise RuntimeError(f"stock's adapter defaults stopped: {rec['stop']}")

    def finish_channel_work(self):
        """Stock waits here until the copy engine reached a number (tracker, number). This runs the commands that stock put in
        the channel: clears and copies of memory, and the releases that move the progress to the number. What this model
        does not know is not done: the wait still ends, and the record says which work is missing."""
        from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI
        E = self.E
        tracker, number = E.cpu.reg_read(UC_X86_REG_RDI), E.cpu.reg_read(UC_X86_REG_RSI) & 0xffffffff
        page = E.q(tracker + 0xe8) if tracker else 0  # the memory of the channel: commands, command queue, progress
        if not page:
            return
        queue, progress = E.d(tracker + 0x40), E.d(tracker + 0x50)
        entry, base, note = self.channels.get(tracker, 0), None, None
        try:
            while E.d(page + progress) != number:
                low, high = struct.unpack("<II", E.read(page + queue + 8 * entry, 8))
                count = high >> 10 & 0x1fffff
                if not count:
                    raise Missing("the queue has no command for it")
                at = (high & 0xff) << 32 | low & ~3
                base = at & ~0xffffffff
                if at - base + 4 * count > queue:
                    raise Missing(f"commands at {at:#x} are outside the memory of the channel")
                self.copy_commands(struct.unpack(f"<{count}I", E.read(page + at - base, 4 * count)), page, base, queue, progress)
                entry += 1
        except Missing as error:
            note = str(error)
            E.cpu.mem_write(page + progress, number.to_bytes(4, "little"))
        self.channels[tracker] = entry
        if self.rec is not None:
            key = "channel_missing" if note else "channel_work"
            self.rec[key] = [*self.rec.get(key, []), note] if note else self.rec.get(key, 0) + 1

    def copy_commands(self, words, page, base, queue, progress):
        """Run one block of copy-engine commands (classes A0B5 to C3B5 have the same methods here; clb0b5.h, cla16f.h)."""
        state, i = {}, 0

        def release(address, payload):
            if not queue < address - base <= progress + 0x1000:
                raise Missing(f"a release at {address:#x}, outside the memory of the channel")
            self.E.cpu.mem_write(page + address - base, payload.to_bytes(4, "little"))
        while i < len(words):
            head, i = words[i], i + 1
            kind, count, method = head >> 29, head >> 16 & 0x1fff, (head & 0xfff) * 4
            if kind == 4:  # the count is the value
                data = [count]
            elif kind in (1, 3):  # increasing, or all to one method
                data, i = words[i:i + count], i + count
            elif not head:
                continue
            else:
                raise Missing(f"command header {head:#x}")
            for n, value in enumerate(data):
                state[method + (4 * n if kind == 1 else 0)] = value
            if 0x300 in state:
                self.copy(state, state.pop(0x300), release)
            if 0x1c in state:
                what = state.pop(0x1c)
                if what & 0x1f != 2:
                    raise Missing(f"semaphore operation {what:#x}")
                release((state[0x10] & 0xff) << 32 | state[0x14], state[0x18])

    def copy(self, state, launch, release):
        """One launch of the copy engine: linear memory with physical addresses, in video memory or in host pages of stock."""
        get = lambda method: state.get(method, 0)

        def memory(kind, target, address, data, size):
            if not target:
                return self.memory_at(kind, address, data, size)
            page = next((x for x in self.pages["pages"].values() if x["base"] <= address and address + size <= x["base"] + x["bytes"]), None)
            if not page or not page["backing"]:
                raise Missing(f"host memory at {address:#x}, which stock did not allocate and map")
            at = page["backing"] + address - page["base"]
            if kind == "R":
                return int.from_bytes(self.E.read(at, size), "little")
            self.E.cpu.mem_write(at, data.to_bytes(size, "little"))
        if launch & 3:
            remap, size = get(0x708), get(0x418)
            lines = get(0x41c) if launch >> 9 & 1 else 1
            target = get(0x408) << 32 | get(0x40c)
            source = get(0x400) << 32 | get(0x404)
            constant = None
            if launch >> 10 & 1:
                width, parts = (remap >> 16 & 3) + 1, (remap >> 24 & 3) + 1
                select = [remap >> 4 * n & 7 for n in range(parts)]
                if any(x not in (4, 5) for x in select):
                    raise Missing(f"component selection {remap:#x}")
                constant = b"".join((get(0x700 if x == 4 else 0x704) & (1 << 8 * width) - 1).to_bytes(width, "little") for x in select)
                size *= len(constant)
            if not launch >> 13 & 1 or not launch >> 8 & 1:
                raise Missing(f"a target that is not linear physical memory (launch {launch:#x})")
            if constant is None and (not launch >> 12 & 1 or not launch >> 7 & 1):
                raise Missing(f"a source that is not linear physical memory (launch {launch:#x})")
            if size * lines > 1 << 26:
                raise Missing(f"{size * lines:#x} bytes in one launch, more than this model does")
            for line in range(lines):
                done = 0
                while done < size:
                    to, frm = target + line * get(0x414) + done, source + line * get(0x410) + done
                    n = min(size - done, 0x1000 - to % 0x1000, 0x1000 if constant else 0x1000 - frm % 0x1000)
                    if constant:
                        at = done % len(constant)
                        data = (constant * (n // len(constant) + 2))[at:at + n]
                    else:
                        data = memory("R", get(0x260) & 3, frm, None, n).to_bytes(n, "little")
                    memory("W", get(0x264) & 3, to, int.from_bytes(data, "little"), n)
                    done += n
        if launch >> 19 & 1:
            raise Missing(f"a semaphore reduction (launch {launch:#x})")
        if launch >> 3 & 3:
            release((get(0x240) & 0xff) << 32 | get(0x244), get(0x248))

    def at_entry(self, symbol, action):
        """Call action() each time that this stock function starts."""
        from unicorn import UC_HOOK_CODE
        address = self.E.by_name[symbol]
        self.E.cpu.hook_add(UC_HOOK_CODE, lambda *_: action(), begin=address, end=address)
        self.E.cpu.ctl_flush_tb()

    def log_calls(self):
        """Record each call as [depth, name, return value, return address]; returns (list, hook)."""
        from unicorn import UC_HOOK_BLOCK
        from unicorn.x86_const import UC_X86_REG_RAX
        E, stack, log = self.E, [], []
        names = {**{a: n for n, a in E.externals.items() if not n.startswith("__x86")}, **E.entry_names}

        def block(_uc, address, _size, _user):
            rsp = self.rsp()
            while stack and rsp > stack[-1][0]:
                _rsp, back, i = stack.pop()
                if address == back:
                    log[i][2] = E.cpu.reg_read(UC_X86_REG_RAX)
            if address in names:
                back = E.q(rsp)
                log.append([len(stack), names[address], None, back])
                stack.append((rsp, back, len(log) - 1))
        hook = E.cpu.hook_add(UC_HOOK_BLOCK, block)
        E.cpu.ctl_flush_tb()  # blocks that were translated before do not call the hook
        return log, hook

    def value(self, off, size):
        """(value, source) of a register read."""
        if self.link and off & ~3 == LINK_STATUS and off not in self.supplied:
            value = self.register(LINK_STATUS, 4)[0] & ~0xf0000 | self.link << 16
            seen = LINK_SEEN.get((getattr(self, "pci", None) or {}).get("device"), ())
            return value >> 8 * (off & 3) & (1 << 8 * size) - 1, LINK_MEASURED if self.link in seen else LINK
        return self.register(off, size)

    def register(self, off, size):
        """(value, source) of a register by the trace and the writes of this run."""
        mask = (1 << 8 * size) - 1
        if off in self.stored and off not in self.supplied:
            bits, written = self.holds.get(off, 0xffffffff), self.stored[off]
            rows = self.answers.get(off, {}).get(written)
            nth = self.asked.get(off << 32 | written, 1) if self.trace_time is None else 1 << 62  # --at: the last answer
            other = self.pmu["after"].get(off, self.first.get(off, 0))
            answer = rows and next((value for upto, value in rows if nth <= upto), rows[-1][1])
            return (written & bits | other & ~bits if answer is None else answer) & mask, "as written"
        by_hand = off in self.supplied or off in self.assumed or size < 4 and (off & ~3 in self.supplied or off & ~3 in self.assumed)
        if self.rom_flash and not by_hand and PROM <= off < PROM + PROM_SIZE and (found := self.prom(off, size)) is not None:
            return found, FROM_ROM
        if self.latch and off in self.latched:
            return self.latched[off] & mask, "written in this run"
        for table, source in ((self.supplied, "supplied"), (self.pmu["after"], AFTER_PMU), (self.first, "trace")):
            if off in table and (size < 4 or source == "supplied" or off not in self.narrow):
                return table[off] & mask, source if source != "trace" else self.first_source(off)
            if size < 4 and off & ~3 in table and off & ~3 not in self.narrow:
                return table[off & ~3] >> 8 * (off & 3) & mask, source if source != "trace" else self.first_source(off & ~3)
        return 0, "INVENTED"

    def prom(self, off, size):
        """A read of the PROM window that the --rom file answers, or None past its end. Stock parses that file as the VBIOS, so
        the window shows it too (without it stock finds no InfoROM and destroys OBJINFOROM at PreInit). Register e208 holds the
        offset of the first expansion ROM in the flash (0xa00 on the P40, where its file has the first 55 AA). With bit 0 set
        the window starts there; stock clears the bit to read the flash from its start (_nv051775rm, also in the P40 trace)."""
        data, start = self.rom_flash
        e208 = self.register(0xe208, 4)[0]
        at = off - PROM + start - (0 if e208 & 1 else e208 & 0xfffffc)
        return int.from_bytes(data[at:at + size], "little") if 0 <= at <= len(data) - size else None

    def first_source(self, off):
        if self.other_rom and off == 0xe208 and off not in self.assumed:
            return "the place of the image in the --rom file"
        return "set by hand (--assume)" if off in self.assumed else "PCI id of the traced card" if off in self.identity else "trace"

    def memory_access(self, kind, off, value, size, up=1):
        """An access through the BAR0 window, on the memory model: {4 KiB page: (data, written flag of each byte)}."""
        window = self.window if self.window is not None else self.value(WINDOW_BASE, 4)[0]
        # Bits 25:24 are the target, so they separate the apertures.
        return self.memory_at(kind, ((window & 0x3ffffff) << 16) + off - WINDOW, value, size, up)

    def memory_word(self, address):
        data, _known = self.memory.get(address & ~0xfff) or (None, None)
        return int.from_bytes(data[address & 0xff8:(address & 0xff8) + 8], "little") if data else 0

    def bar2_address(self, offset):
        """Video memory address of a BAR2 offset by the page tables in memory (formats of GF100 to GV100), or None."""
        block = self.value(BAR2_BLOCK, 4)[0]
        if not block >> 31:
            return offset
        directory = self.memory_word(((block & 0xfffffff) << 12) + 0x200)
        if directory & 0x400:  # the instance block selects version 2 of the format (GP100 and later)
            return self.version2_address(directory, offset)
        directory &= 0xfffffff000
        big = 16 if self.value(0x100c80, 4)[0] & 1 else 17  # 64 or 128 KiB big pages
        entry = self.memory_word(directory + 8 * (offset >> big + 10))
        for table, shift in ((entry >> 32, 12), (entry & 0xffffffff, big)):  # 4 KiB pages, then big pages
            if table & 3:
                page = self.memory_word(((table & ~0xf) << 8) + 8 * ((offset & (1 << big + 10) - 1) >> shift))
                if page & 1:
                    return ((page & 0xfffffff0) << 8) + (offset & (1 << shift) - 1)
        return None

    def version2_address(self, directory, offset):
        """Version 2: three directories, then one with a pair of 8-byte entries, the big table (64 KiB) and the small one."""
        entry = directory >> 12 << 8 | 2
        for shift in (47, 38, 29):  # aperture in bits 2:1 (1: video memory), address >> 12 from bit 8
            if entry & 6 != 2:
                return None
            entry = self.memory_word((entry >> 8 << 12) + 8 * (offset >> shift & (3 if shift == 47 else 0x1ff)))
        if entry & 6 != 2:
            return None
        pair = (entry >> 8 << 12) + 16 * (offset >> 21 & 0xff)
        big, small = self.memory_word(pair), self.memory_word(pair + 8)
        page = lambda pte, shift: ((pte >> 8 & 0x1ffffff) << 12) + (offset & (1 << shift) - 1) if pte & 7 == 1 else None
        if big & 1:  # not a pair but a page of 2 MiB
            return page(big, 21)
        for table, shift, count in ((small, 12, 0x1ff), (big, 16, 0x1f)):
            if table & 6 == 2:
                found = page(self.memory_word((table >> 4 << 8) + 8 * (offset >> shift & count)), shift)
                if found is not None:
                    return found
        return None

    def bar2_access(self, kind, offset, value, size):
        address = self.bar2_address(offset)
        if address is None:
            self.rec["access"].append((kind, BAR0_SIZE + offset, value or 0, "BAR2 address without a page", size, ("?",)))
            return 0
        return self.memory_at(kind, address, value, size)

    def memory_at(self, kind, address, value, size, up=1):
        page, at, source = address & ~0xfff, address & 0xfff, "video memory"
        data, known = self.memory.get(page) or (None, None)
        if kind == "W":
            if self.undo is not None and page not in self.touched:
                self.touched.add(page)
                self.undo.append((page, data and bytes(data), known and bytes(known)))
            if data is None:
                data, known = self.memory[page] = bytearray(0x1000), bytearray(0x1000)
            data[at:at + size], known[at:at + size] = value.to_bytes(size, "little"), b"\1" * size
        elif known and all(known[at:at + size]):
            value = int.from_bytes(data[at:at + size], "little")
        else:
            value, source = 0, "never written"
        if self.rec is not None:
            who = next((n for _r, n in reversed(self.shadow[:-1] if up == 2 else self.shadow) if n not in HELPERS), "?")
            runs = self.rec["memory"]
            last = runs[-1] if runs else None
            if last and last[0] == kind and last[1] + last[2] == address and last[4:] == [source, who]:
                last[2] += size
                last[3] = last[3] if last[3] == value else None
            else:
                runs.append([kind, address, size, value if size <= 8 else None, source, who])  # a copy is not a value
        return value

    def pmu_place(self, element):
        """Put a modelled message in the queue in video memory: number and 16-bit checksum as the firmware makes them."""
        pmu, e = self.pmu, bytearray(element.ljust(PMU_MESSAGES[1] - 4, b"\0"))
        number, size = pmu["sent"], (int.from_bytes(e[10:12], "little") + 7) & ~3
        e[12:16] = struct.pack("<HH", number & 0xffff, 0)
        e[14:16] = struct.pack("<H", -sum(struct.unpack_from(f"<{size // 2}H", e)) & 0xffff)
        rec, self.rec = self.rec, None
        try:
            self.memory_at("W", pmu["surface"] + PMU_MESSAGES[0] + PMU_MESSAGES[1] * (number % 16), int.from_bytes(e, "little"), len(e))
        finally:
            self.rec = rec
        pmu["sent"] = number + 1

    def pmu_surface(self):
        """Stock reads the PMU's memory (gpu, surface object with the memory descriptor at 0x38, offset, size): the first message is there at that time."""
        from unicorn.x86_const import UC_X86_REG_RDX, UC_X86_REG_RSI
        cpu, pmu = self.E.cpu, self.pmu
        if self.pmu_modelled() and not pmu["sent"] and pmu["started"] and cpu.reg_read(UC_X86_REG_RDX) == PMU_MESSAGES[0]:
            memory = self.E.q(cpu.reg_read(UC_X86_REG_RSI) + 0x38)
            pmu["surface"] = self.E.q(memory + 0x178) + self.E.d(memory + 0x68)
            self.pmu_place(bytes.fromhex(PMU_FIRST_MESSAGE[self.pmu_card()]))

    def pmu_card(self):
        """The chip whose PMU answers are modelled: a Pascal start has the recording, and with it the PMU, of the P40."""
        return "GP102" if self.pascal else self.chip

    def pmu_modelled(self):
        return bool(self.pmu_trace) and not self.pmu_trace["reads"] and self.pmu_card() in PMU_FIRST_MESSAGE

    def pmu_request(self, queue, head):
        """The request that stock just gave to the PMU gets its modelled reply."""
        pmu, (first, size) = self.pmu, PMU_REQUESTS
        at, rec = pmu["surface"] + first + size * (16 * queue + (head - 1) % 16), self.rec
        self.rec = None
        try:
            request = b"".join(self.memory_at("R", at + i, None, 4).to_bytes(4, "little") for i in range(0, 0x40, 4))
        finally:
            self.rec = rec
        if rec is not None:
            rec.setdefault("pmu_requests", []).append(request.hex())
        # A real P40 (nvdriver #1186, comment 8025583264): the PMU changes byte 4 of the request to 0x10, byte 5 stays 0 (status).
        # Its messages are equal to these, except for the time in bytes 0x10 to 0x13, which is 0 here.
        self.rec = None
        try:
            self.memory_at("W", at + 0x18, 0x10, 1)
        finally:
            self.rec = rec
        if request[0x15:0x17] == b"\x0c\x01" and not request[0x24]:
            pmu["flash range"] = struct.unpack_from("<II", request, 0x28)
        elif request[0x15:0x17] == b"\x0c\x02":
            self.pmu_flash_read(request)
        self.pmu_place(bytes([0x0f, 0x18, 0, 0, 0, 0x0f, 4, 0, 0, 0, 0x14, 0, 0, 0, 0, 0, 0, 0, 0, 0, request[0xb], request[0xd]]))

    def pmu_flash_read(self, request):
        """The modelled PMU gives the bytes of the --rom file for a flash read of device 0. Without a --rom file, without a
        range from 0c/01, or where the read leaves the range or the file, it gives no data, as before."""
        length, offset = struct.unpack_from("<II", request, 0x28)
        first, end = self.pmu.get("flash range", (0, 0))
        if not self.rom_flash or request[0x24] or not 0 < length <= PMU_FLASH_MOST or offset + length > end - first:
            return
        e208 = self.register(0xe208, 4)[0]
        data, at = self.rom_flash[0], first + offset + self.rom_flash[1] - (e208 & 0xfffffc)
        if not 0 <= at <= len(data) - length:
            return
        rec, self.rec = self.rec, None
        try:
            self.memory_at("W", self.pmu["surface"] + PMU_FLASH_DATA, int.from_bytes(data[at:at + length], "little"), length)
        finally:
            self.rec = rec
        self.pmu["flash"] = self.pmu.get("flash", 0) + 1
        if rec is not None:
            rec["pmu_flash"] = rec.get("pmu_flash", 0) + 1

    def acr_region(self):
        """Index 2n and 2n + 1 of the region register: first and last address of region n >> 12, with the index in the low bits.
        The heap of this world can place the region at another address than the traced run did."""
        index, names = self.stored[ACR_REGION], [n for _, n in self.shadow]
        if ACR_CHECK not in names or index not in (2, 3) or "OBJACR" not in self.objects:
            return None
        memory = self.E.q(self.E.q(self.objects["OBJACR"] + ACR_TABLE) + 0x38 * (index >> 1) + 0x18)
        if not memory:
            return None
        start = self.E.q(memory + 0x178) + self.E.d(memory + 0x68)
        address = start + self.E.q(memory + 0x30) - 1 & ~0x1ffff if index & 1 else start
        return address >> 8 | index

    def pmu_message_head(self):
        """The message queue head: the next recorded one when the last message was read and its command was sent."""
        pmu, heads = self.pmu, self.pmu_trace["heads"]
        if pmu["sent"]:
            return pmu["sent"] % 16, pmu["set"].get(PMU_MESSAGE_TAIL, 0)
        tail = pmu["set"].get(PMU_MESSAGE_TAIL, self.pmu_trace["first"].get(PMU_MESSAGE_TAIL, 0))
        current = heads[pmu["message"] - 1][1] if pmu["message"] else tail
        if current == tail and pmu["message"] < len(heads):
            # A driver that only polls here sends nothing more: the traced PMU's next message is what it waits for.
            pmu["waits"] = pmu.get("waits", 0) + 1
            if heads[pmu["message"]][0] <= pmu["commands"] or PMU_OUT_OF_STEP and pmu["waits"] > POLL_PATIENCE:
                current = heads[pmu["message"]][1]
                pmu["message"] += 1
                pmu["waits"] = 0
        return current, tail

    def pmu_access(self, kind, off, value):
        """The PMU as the trace shows it: (value, source). Its firmware does not run here. It answers command n with what it
        answered to command n in the trace; pmu["other"] lists the words of a command that differ from the trace."""
        pmu, trace = self.pmu, self.pmu_trace
        if off in PMU_PORTS:
            control = pmu["set"].get(off - 4, 0)
            address = control & 0xffffff
            pmu["set"][off - 4] = control + (4 if control >> (24 if kind == "W" else 25) & 1 else 0)
            if kind == "W":
                pmu["memory"][address] = pmu["new"][address] = value
                return value, ""
            at = pmu["commands"]
            heads = trace["heads"]
            if PMU_OUT_OF_STEP and pmu["message"] and min(h for _n, h in heads) - 0x40 <= address < max(h for _n, h in heads) + 0x40:
                # A word of the message queue: the word of the current message, which the trace read after its own count of commands.
                since = heads[pmu["message"] - 1][0]
                at = next((n for n in range(since, len(trace["commands"]) + 1) if (n, address) in trace["reads"]), at)
            words = trace["reads"].get((at, address))
            if words:
                key = f"{at}/{address:x}"
                count = pmu["count"][key] = pmu["count"].get(key, 0) + 1
                return words[min(count, len(words)) - 1], PMU_ANSWER
            return (pmu["memory"][address], "written in this world") if address in pmu["memory"] else (0, "INVENTED")
        if kind == "W":
            if off == PMU_STATUS:
                return value, ""
            pmu["set"][off] = value
            if off in PMU_COMMAND_HEADS:
                n, recorded = pmu["commands"], trace["commands"]
                want = recorded[n] if n < len(recorded) else {}
                pmu["other"] += [(n, a, pmu["new"].get(a), want.get(a)) for a in sorted({*want, *pmu["new"]}) if pmu["new"].get(a) != want.get(a)]
                pmu["commands"], pmu["new"], pmu["waits"] = n + 1, {}, 0
                changed = trace["after"][n + 1] if n + 1 < len(trace["after"]) else {}
                pmu["after"].update(changed)
                self.stored = {o: v for o, v in self.stored.items() if o not in changed}
                if pmu.get("sent"):
                    self.pmu_request((off - (0x10a800 if off >= 0x10a800 else 0x10a4a0)) // 4, value)
            return value, ""
        if off == PMU_MESSAGE_HEAD:
            return self.pmu_message_head()[0], PMU_MODELLED if pmu.get("sent") else PMU_ANSWER
        if off == PMU_STATUS:  # bit 6: a message waits; the first one comes when the firmware has started
            head, tail = self.pmu_message_head()
            first = pmu["started"] and PMU_MESSAGE_TAIL not in pmu["set"]
            return self.first.get(off, 0) & ~0x40 | (0x40 if first or head != tail else 0), PMU_MODELLED if pmu.get("sent") else PMU_ANSWER
        off = PMU_TAILS.get(off, off)  # the firmware took every command
        return pmu["set"].get(off, trace["first"].get(off, 0)), PMU_ANSWER if off not in pmu["set"] else "as written"

    def access(self, kind, off, value, size):
        if WINDOW <= off < WINDOW + WINDOW_SIZE:
            return self.memory_access(kind, off, value, size)
        source = ""
        if off == WINDOW_BASE and kind == "W":
            self.window = value
        if off == WINDOW_BASE and kind == "R" and self.window is not None:
            value, source = self.window, "written in this world"
        elif self.pmu_trace and off in PMU_REGISTERS and size == 4 and off not in self.supplied:
            value, source = self.pmu_access(kind, off, value)
        elif kind == "R":
            value, source = self.value(off, size)
            if off == ACR_REGION and source == "as written" and (region := self.acr_region()) not in (None, value):
                value, source = region, ACR_MODELLED
            if off == 0x9400 and source == "trace":  # PTIMER: a fixed value would make every timed wait endless
                self.timer += 0x100000
                value, source = (value + self.timer) & 0xffffffff, "timer model: +1 ms for each read"
            elif source in ("trace", "as written", AFTER_PMU) and off in self.later:  # a wait loop: hardware changed the value later
                count = self.polls[off] = self.polls.get(off, 0) + 1
                # The trace's own order from the first different value on, with each return to this value: a short busy state must
                # not stay for ever (100c80 of the V100: 235 of 240 reads give the idle value).
                following = list(itertools.dropwhile(lambda v: v & ((1 << 8 * size) - 1) == value, self.later[off])) if count > POLL_PATIENCE else ()
                if following:
                    value, source = following[min((count - 1) // POLL_PATIENCE, len(following)) - 1] & ((1 << 8 * size) - 1), LATER
        if kind == "W" and off == LINK_CONFIG and value & 1:
            self.link = LINK_SPEED.get(value >> 18 & 3, self.link)
        if kind == "W" and off == PMU_START and value & 2:
            self.pmu["started"] = True
        # The page tables need the BAR2 block also in a trace that never reads it back.
        if kind == "W" and size == 4 and (off in self.holds or off == BAR2_BLOCK):
            self.stored[off] = value
            self.asked[off << 32 | value] = self.asked.get(off << 32 | value, 0) + 1
            self.polls.pop(off, None)  # a new request: what it answers next is not a later value of the last one
        rec = self.rec
        if rec is None:
            return value
        rsp = self.rsp()
        chain = [n for r, n in reversed(self.shadow) if r >= rsp]
        # A register filter (ClockManager has one for its PLLs) runs below the access call; the caller is above that call.
        at = next((i for i, n in enumerate(chain) if n in ("_nv053907rm", "_nv053912rm")), 0)
        chain = [n for n in chain[at:] if n not in HELPERS] or chain[-1:]
        if kind == "R" and off in rec["written"] and source in ("trace", "supplied"):
            source += ", written before"
        elif kind == "W":
            rec["written"].add(off)
            self.latched[off] = value
        rec["access"].append((kind, off, value, source, size, tuple(chain)))
        rec["poll"] = rec["poll"] + 1 if rec["last"] == (kind, off) else 0
        rec["last"] = (kind, off)
        if rec["poll"] >= POLL_LIMIT:
            raise PollStuck(f"polls register {off:06x} without end: it always reads {value:#x} ({source})")
        if kind == "W" or (off, value) not in rec["reads"] and off != 0x9400:
            rec["repeat"] = 0
            rec["reads"].add((off, value))
        elif off != 0x9400 and not PROM <= off < PROM + PROM_SIZE:  # a second pass over the ROM is not a wait loop
            rec["repeat"] += 1
        if rec["repeat"] >= LOOP_LIMIT:
            around = ", ".join(sorted({f"{a[1]:06x}={a[2]:#x}" for a in rec["access"][-50:] if a[1] != 0x9400}))
            raise PollStuck(f"repeats the same reads without end: {around}")
        return value

    # Execution.
    def thread_record(self, symbol, flags):
        """Stock's own code registers or removes the thread of the next call. This is not part of the record of that call."""
        limit, self.block_limit, self.rec = self.block_limit, None, None
        shadow, polls = list(self.shadow), self.polls
        try:
            self.E.call(symbol, self.thread, flags)
        finally:
            self.block_limit, self.polls = limit, polls
            self.shadow[:] = shadow

    def call(self, symbol, arg_texts=None, timeout=20.0):
        """Run one stock function; returns the record. State stays changed until rewind()."""
        E = self.E
        if symbol not in E.by_name or symbol not in {n for _, _, n in E.functions}:
            raise Missing(f"{symbol} is not a function of the stock object (names look like _nv020176rm)")
        self.buffers, note = [], None
        if arg_texts is None:
            owners = self.owner_of(symbol)
            arg_texts = ["gpu"] + ([owners[0][0]] if owners else [])
            note = (f"{owners[0][0]}+{owners[0][1]:#x} holds the function" if owners else
                    "no child object holds this function: only gpu was passed; check the arguments in a decompile")
            if len(owners) > 1:
                note += f"; also in {', '.join(o[0] for o in owners[1:4])}"
        args = [self.argument(a) for a in arg_texts]
        if not THREAD_START or symbol in (THREAD_START, THREAD_END) or symbol.startswith("rm_"):  # an entry of the driver registers its thread itself
            return self.observe(symbol, arg_texts, note, lambda: E.call(symbol, *args[:6], stack=args[6:]), timeout)
        self.thread_record(THREAD_START, THREAD_FLAGS)
        try:
            return self.observe(symbol, arg_texts, note, lambda: E.call(symbol, *args[:6], stack=args[6:]), timeout)
        finally:
            self.thread_record(THREAD_END, 0)

    def allocate_class(self, cls):
        """An object of a class that upstream's world does not allocate, under its subdevice, through the ioctl entry. 0x2081
        (NV2081_BINAPI) has the controls that the X driver uses."""
        handles = self.world["rm_handles"]
        if cls not in CHILD_CLASSES or cls in handles:
            return
        status, handle = self.world["seq"].alloc(self.world["hc"], handles[0x2080], 0x3000 + cls, cls, params=bytes(CHILD_CLASSES[cls]))
        if status:
            raise Missing(f"stock refused to allocate class {cls:#06x}: status {status:#x}")
        handles[cls] = handle

    def controls(self):
        """{control number: (parameter size, handler)} of the RM controls whose object class this world has allocated."""
        have = self.world["rm_handles"]
        if START == "entries":
            import nvx_entry
            return {c: row for c, row in nvx_entry.controls(self.E).items() if c >> 16 in have}
        import oracle_rm_multistate as om
        return {c: (size, symbol) for c, (_cls, _flags, size, symbol) in om.load_all_580_controls().items() if c >> 16 in have}

    def control(self, number, arg_texts=(), timeout=20.0):
        """Send one RM control through the driver's ioctl entry, on the client, device and subdevice of this world."""
        if START == "entries" and not self.world["rm_handles"]:
            self.world["hc"] = self.world["seq"].open(self.world["rm_handles"])
        self.allocate_class(number >> 16)
        known, client = self.controls(), self.world["hc"]
        if number not in known:
            raise Missing(f"{number:#x} is not an RM control of a class that this world has (classes "
                          f"{', '.join(f'{c:#06x}' for c in sorted(self.world['rm_handles']))})")
        size, handler = known[number]
        self.buffers = []
        params = self.E.read(self.argument(arg_texts[0]), size) if arg_texts else bytes(size)
        reply = []

        def send():
            status, data = self.world["seq"].control(client, self.world["rm_handles"][number >> 16], number,
                                                     params=params if size else None, size=size)
            reply.append(data or b"")
            return status
        rec = self.observe(f"{number:#010x}", list(arg_texts), f"RM control, handler {handler}, {size} parameter bytes", send, timeout)
        rec["buffers"], rec["given"] = [(0, reply[0])] if reply else [], [params]
        return rec

    def observe(self, symbol, arg_texts, note, action, timeout):
        E = self.E
        self.shadow.clear()
        self.polls, self.blocks = {}, 0
        self.crb.state["diag"].clear()
        self.fault = None
        self.pointers.clear()
        rec = self.rec = dict(symbol=symbol, args=list(arg_texts), note=note, access=[], fields=[], memory=[],
                              stubs=collections.Counter(), written=set(), object_reads={}, poll=0, last=None, reads=set(), repeat=0, ok=True, stop=None)
        cpu, mark = E.cpu, time.time()
        rec["given"] = [bytes(cpu.mem_read(a, n)) for a, n in self.buffers if a]
        cpu.emu_start = lambda b, u, **k: type(cpu).emu_start(cpu, b, u, timeout=int(timeout * 1e6))
        self.running = True
        calls, hook = self.log_calls() if self.blaming else ([], None)
        try:
            rec["return"] = action()
        except (Exception, KeyboardInterrupt) as error:
            rec.update(ok=False, stop=self.why(error, time.time() - mark >= timeout * 0.98))
        finally:
            self.running, self.rec = False, None
            del cpu.emu_start
            if hook is not None:
                cpu.hook_del(hook)
                self.calls = calls
        rec["seconds"] = round(time.time() - mark, 2)
        rec["diag"] = list(self.crb.state["diag"])
        rec["buffers"] = [(a, bytes(cpu.mem_read(a, n))) for a, n in self.buffers if a]
        if not rec["ok"]:
            rec["stack"] = [n for r, n in reversed(self.shadow) if r >= self.rsp()][:8] or self.machine_stack()
        return rec

    def machine_stack(self, limit=8):
        """Return addresses on the machine stack that follow a call: an approximation when no hook kept the callers."""
        E, rsp, out = self.E, self.rsp(), []
        for at in range(rsp, rsp + 0x3000, 8):
            try:
                value = E.q(at)
                code = E.read(value - 8, 8) if 0x10000000 <= value < 0x10000000 + E._text_size else b""
            except Exception:
                break
            if code and (code[3] == 0xe8 or 0xff in (code[1], code[2], code[5], code[6])):
                out.append(self.where(value))
                if len(out) == limit:
                    break
        return out

    def where(self, pc):
        name = self.E.function_at(pc)
        return f"{name}+{pc - self.E.by_name[name]:#x}" if name else f"{pc:#x}"

    def why(self, error, timed_out):
        if isinstance(error, KeyboardInterrupt):
            raise error
        if isinstance(error, PollStuck):
            return str(error)
        if isinstance(error, BlockLimit):
            return f"limit of {self.block_limit} blocks reached in {self.where(self.pc())} (--patience)"
        if isinstance(error, AssertionError) and "unexpected external" in str(error):
            return f"calls the kernel service {str(error).split()[2]}, which the world does not model"
        if self.fault:
            _access, address, _size, pc = self.fault
            text = f"memory fault at address {address:#x} in {self.where(pc)}"
            try:
                import capstone
                i = next(capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64).disasm(self.E.read(pc, 15), pc))
                text += f" ({i.mnemonic} {i.op_str})"
            except Exception:
                pass
            null = next((p for p in reversed(self.pointers) if not self.E.q(p[0])), None) if address < 0x100000 else None
            if null:
                obj, off = self.place(null[0])
                text += (f"; the last null pointer it loaded was {obj}+{off:#x} (in {self.E.function_at(null[1] - 1)}): "
                         "probably an object or table that stock builds first")
            return text
        if timed_out:
            return f"time limit reached in {self.where(self.pc())} (--timeout)"
        return f"{type(error).__name__}: {str(error)[:200]}"

    def stage_calls(self, stages):
        rows = json.loads((VBIOSLAB / "vbioslab/nvoc_classes.json").read_text())
        return [f"{r['stage'][k]['body']} gpu {r['name']}{self.stage_base(r['stage'][k])}" + (" 0" if "Load" in k else "")
                for k in stages for r in rows if r["name"] in self.objects and r["stage"].get(k, {}).get("body") in self.E.by_name]

    def stage_base(self, row):
        """What a stage body takes for the object. Stock calls the wrapper with the engine-state base, 8 bytes after the object's
        start. The wrapper passes this base less the constant in its `lea r8, [rsi - N]`: 8 for most classes (the object
        itself), 0x10 for the start, load and post-load of Pmu. A body that is its own wrapper takes the base."""
        base = 8
        if row["wrapper"] != row["body"] and row["wrapper"] in self.E.by_name:
            code = bytes(self.E.cpu.mem_read(self.E.by_name[row["wrapper"]], 16))
            if (at := code.find(b"\x4c\x8d\x46")) >= 0:  # lea r8, [rsi + signed byte]
                base += int.from_bytes(code[at + 3:at + 4], "little", signed=True)
        return f"{'-' if base < 0 else '+'}{abs(base):#x}" if base and (row["wrapper"] == row["body"] or base != 8) else ""

    def slot(self, text):
        """`OBJECT@SLOT` as a call of the function in that field."""
        name, at, slot = text.partition("@")
        symbol = at and name in self.objects and self.E.entry_names.get(self.E.q(self.objects[name] + int(slot, 16)))
        return f"{symbol} gpu {name}" if symbol else None

    def prepare(self, until):
        """Run stock's own initialisation up to this stage."""
        self.ran, self.not_ran, self.prepare_invented, self.prepare_pmu = [], [], set(self.attach_invented), 0
        self.prepare_stages(until)

    progress = None

    def prepare_stages(self, until):
        if self.has_vbios:
            self.prepare_calls([("", text) for text in VBIOS_STEPS])
        for stage, text in STAGES:
            symbol, *args = text.split()
            self.checkpoint()
            if self.progress:
                self.progress.now(f"stock {stage}")
            light = stage in LIGHT_STAGES
            if light:  # too long with the heavy instruments: its record names no callers, and it cannot be undone
                self.lighten()
                self.undo = None
            try:
                rec = self.call(symbol, args, STAGE_SECONDS)
            finally:
                if light:
                    self.instrument_heavy()
            self.prepare_records.append(rec)
            # An entry of the driver returns NvBool, a state function NV_STATUS.
            if rec["ok"] and (rec["return"] & 0xff if STAGE_BOOL else not rec["return"] & 0xffffffff):
                self.ran.append(text)
                self.prepare_invented |= {a[1] for a in rec["access"] if a[3] == "INVENTED"}
                self.prepare_pmu += len(rec.get("pmu_requests", []))
            elif not STAGE_CALLS.get(stage):  # no smaller steps: the state stays as the failure left it
                self.not_ran.append(f"{text} (all of {stage}): {rec['stop'] or 'returned ' + hex(rec['return'] & 0xffffffff)}"
                                    + (" [" + " < ".join(rec.get("stack", [])) + "]" if rec.get("stack") else "")
                                    + "".join(f"; {line}" for line in rec["diag"][-6:]))
                for release in AFTER_FAILED_START:  # its locks only: what the start built stays as it is
                    symbol, *args = release.split()
                    self.call(symbol, args, STAGE_SECONDS)
                self.children()
                break
            else:
                self.rewind()
                self.not_ran.append(f"{text} (all of {stage}): {rec['stop'] or 'returned ' + hex(rec['return'] & 0xffffffff)}")
                if self.progress:
                    self.progress.say(f"stock {stage} failed ({rec['stop'] or 'returned ' + hex(rec['return'] & 0xffffffff)}); its initialisers run one by one, "
                                      f"each for at most {self.patience:g} s (--patience)")
                self.prepare_calls(STAGE_CALLS[stage])
            self.children()  # PreInit deletes the engines that this board does not have
            if stage == until:
                break
        self.undo = None

    def prepare_calls(self, steps):
        """Run stock initialisers one by one. One that faults or returns an error is undone and listed."""
        todo = {}
        for lock, text in steps:
            for call in ([self.slot(text)] if "@" in text else [text] if " " in text else self.stage_calls([text])):
                if call:
                    todo.setdefault(call, lock)
        void = {self.slot(t) for _, t in steps if "@" in t} | set(VOID_CALLS)
        # Stock starts some engines on demand from another engine, so one that failed can pass after the others ran.
        failed = {}
        for _pass in range(4):
            result = self.prepare_pass(todo, void)
            failed = {**{t: w for t, w in failed.items() if t not in todo}, **result}
            if not result or len(result) == len(todo):
                break
            todo = {text: todo[text] for text, why in failed.items() if " limit " not in why}
            if not todo:
                break
        self.not_ran += [f"{text}: {why}" for text, why in failed.items()]

    def prepare_pass(self, todo, void):
        """Run each call once with or without the GPU lock; returns {call: why it failed}."""
        failed, held = {}, ""
        for text, lock in [*todo.items(), (None, "")]:
            if lock != held:
                self.undo = None
                symbol, *args = (LOCK if lock else UNLOCK).split()
                self.call(symbol, args, 8.0)
                held = lock
            if text is None:
                return failed
            symbol, *args = text.split()
            self.checkpoint()
            if self.progress:
                self.progress.now(text)
            self.block_limit = int(self.patience * BLOCKS_PER_SECOND)
            rec = self.call(symbol, args, 20 * self.patience)
            self.block_limit = None
            self.prepare_records.append(rec)
            status = rec.get("return", 1) & 0xffffffff
            # 0x56: not supported, the normal answer for an absent feature. Above 0xffff: no NV_STATUS, a void function.
            if rec["ok"] and (status in (0, 0x56) or status > 0xffff or text in void):
                self.ran.append(text)
                self.prepare_invented |= {a[1] for a in rec["access"] if a[3] == "INVENTED"}
                self.prepare_pmu += len(rec.get("pmu_requests", []))
            else:
                self.rewind()
                failed[text] = rec["stop"] or f"returned {status:#x}"

    def prepared(self):
        """The full description of the world, for `check --world`, --verbose and the record."""
        if not self.ran and not self.not_ran:
            return "world: attach only (--stage attach), no engine initialiser ran"
        text = "" if self.has_vbios else "NO VBIOS: stock has no image, every field from VBIOS tables is 0. "
        text += "world: attach, then " + ", ".join(f"stock {n}" for n, t in STAGES if t in self.ran) + f" ({len(self.ran)} calls)"
        if self.not_ran:
            text += (f"; {len(self.not_ran)} more failed and were undone (objects " + ", ".join(sorted(self.failed_objects())) + ")")
        if self.prepare_invented:
            text += "; they read without a trace value: " + ", ".join(f"{o:06x}" for o in sorted(self.prepare_invented))
        return text

    def time(self):
        return "first values" if self.trace_time is None else f"values just before {self.trace_time}"

    def failed_objects(self):
        """{object: [initialiser and why it failed]}"""
        out = {}
        for text in self.not_ran:
            words = text.split(":")[0].split(" (all of ")[0].split()
            out.setdefault(re.split("[+-]", words[2] if len(words) > 2 else words[1])[0], []).append(text)
        return out

    def short(self, stages):
        """One line; a failed initialiser is named when a called function got or touched its object."""
        line = f"[E] executed offline, not hardware: {self.chip}, trace {self.trace} ({self.time()}), {'+'.join(n for n, t in STAGES if t in self.ran) or 'no stage'} of stock complete, {len(self.not_ran)} calls failed"
        if self.other_rom:
            line += f", MIXED: the registers of the recorded card with the VBIOS {self.other_rom}"
        if not self.has_vbios:
            line += ", NO VBIOS (stock has no image: every field from its tables is 0)"
        if self.assumed:
            line += ", registers set by hand: " + ", ".join(f"{o:06x}={v:#x}" for o, v in sorted(self.assumed.items()))
        if self.answered:
            line += ", stock functions answered by hand: " + ", ".join(f"{n}={v:#x} ({why})" for n, (v, why) in self.answered.items())
        if self.card:
            line += ", PCI ids set by hand: " + ":".join(f"{i:04x}" for i in self.card if i is not None)
        if self.prepare_invented:
            line += f" ({len(self.prepare_invented)} invented reads)"
        if self.prepare_pmu:
            line += f", {self.prepare_pmu} PMU REPLIES ARE MODELLED"
        line += f"; world {self.how}"
        if self.pascal:
            line += "\n" + self.pascal_label()
        used = {re.split(r"[-+*]", a.lstrip("*"))[0].lower() for r in stages for a in r["args"]}
        used |= {self.place(address)[0].lower() for r in stages for address in r["object_reads"].values()}
        failed = [f"{obj} ({why[0][:80]}" + (f"; +{len(why) - 1} more)" if why[1:] else ")")
                  for obj, why in self.failed_objects().items() if obj.lower() in used]
        if failed:
            line += "\nNOT FULLY INITIALISED, used here: " + ", ".join(failed[:3]) + \
                    (f", +{len(failed) - 3} more" if failed[3:] else "") + "; all reasons: check --world"
        return line

    def pascal_label(self):
        """What in a Pascal reply comes from the P40 recording and what from the VBIOS."""
        warning = self.pascal_warning()
        return (warning + "\n" if warning else "") + self.pascal_sources()

    def pascal_warning(self):
        why = self.pascal and PASCAL_NOT_WORKING.get(self.pascal["chip"])
        return f"{self.pascal['chip']} DOES NOT WORK YET: {why}. Do not use this reply as evidence" if why else ""

    def pascal_sources(self):
        rom, words = self.pascal["rom"], self.pascal["words"]
        failed = [text for text in self.not_ran if " (all of " not in text]
        broken = sorted(broken_objects(self))
        invented = sorted(self.prepare_invented)
        rest = (f"Failed initialisers: {len(failed)}" + (f" ({', '.join(broken)})" if broken else "")
                + f". Reads of the start without a recorded value, answered with 0: {len(invented)}"
                + (": " + ", ".join(f"{o:06x}" for o in invented[:12]) + (", ..." if invented[12:] else "") if invented else ""))
        if not words:
            return f"Tesla P40: the recorded registers and PCI ids, and the VBIOS {rom}. {rest}"
        ids = ["the PCI ids of the VBIOS" + ("" if self.pascal["subsystem"] else " (the subsystem id stays the P40's)")] if CONFIG_MIRROR in words else []
        written = " and ".join(([f"the chip id of a {self.pascal['chip']}"] if 0 in words else []) + ids)
        return (f"MIXED: the registers of a Tesla P40 (GP102) with {written} written in, and the VBIOS {rom}. From the P40: every other "
                f"register and fuse (also its counts of GPCs and memory partitions), PCI place and BARs, the model of the PMU's replies. "
                f"From the VBIOS: its tables. {rest}")

    def checkpoint(self):
        self.undo, self.saved, self.touched = [], (self.E.heap, list(self.allocs), self.window, dict(self.stored), copy.deepcopy(self.pmu), dict(self.asked), self.link, dict(self.channels)), set()

    def rewind(self):
        """Undo every memory write since checkpoint()."""
        log, self.undo = self.undo, None
        self.quiet = True
        for address, old, *known in reversed(log):
            if not known:
                self.E.cpu.mem_write(address, old)
            elif old is None:
                self.memory.pop(address, None)
            else:
                self.memory[address] = bytearray(old), bytearray(known[0])
        self.quiet = False
        self.E.heap, self.allocs[:], self.window = self.saved[:3]
        self.stored, self.pmu, self.asked = dict(self.saved[3]), copy.deepcopy(self.saved[4]), dict(self.saved[5])
        self.link, self.channels = self.saved[6], dict(self.saved[7])
        self.touched = set()
        self.E.cpu.context_restore(self.context)
        self.timer, self.latched = 0, {}
        self.undo = []


# Replies.
def access_lines(rec):
    """One line for each access; repeated groups of up to four accesses are collapsed."""
    rows, out, i, above = rec["access"], [], 0, None
    while i < len(rows):
        best = (1, 1)
        for n in (1, 2, 3, 4):
            k = 1
            while rows[i + k * n:i + (k + 1) * n] == rows[i:i + n]:
                k += 1
            if k > 1 and n * k > best[0] * best[1]:
                best = (n, k)
        n, k = best
        for j, (kind, off, value, source, size, chain) in enumerate(rows[i:i + n]):
            who = chain[0] if chain else "?"
            up = list(chain[1:]) if who != rec["symbol"] else []
            line = f"  {kind} {off:06x} {'=' if kind == 'R' else '<-'} {value:0{2 * size}x}  {who}"
            if up:
                line += " < " + ("(same callers)" if above == (who, up) and len(up) > 1 else
                                 " < ".join(up[:4]) + (" < ..." if len(up) > 4 else ""))
            above = (who, up)
            if source not in ("", "trace", "as written"):
                line += f"  [{source}]"
            out.append(line + (f"  x{k}" + (f" (group of {n})" if n > 1 else "") if k > 1 and j == n - 1 else ""))
        i += n * k
    return out


def field_lines(world, rec):
    """Object fields with their last value, one line for each field and writer. New objects and globals get one line."""
    rows, groups, book, pointed = collections.OrderedDict(), collections.OrderedDict(), 0, {}
    for address, size, value, pc in rec["fields"]:
        who = (world.E.function_at(pc) or "?").removesuffix(".cold") if pc else "bulk copy or fill"
        if any(a <= address < a + len(b) for a, b in rec["buffers"]):
            continue
        if who in BOOKKEEPING:
            book += 1
            continue
        obj, off = world.place(address) if address >= HEAP else ("driver globals", address)
        if obj.startswith("alloc_"):
            base = int(obj[6:], 16) + HEAP
            if base not in pointed:
                pointed[base] = world.pointer_to(base)
            obj = pointed[base] or obj
        if obj.startswith(("alloc_", "driver")):
            group = groups.setdefault(obj, (set(), collections.Counter()))
            group[0].add(off)
            group[1][who] += 1
        else:
            rows.setdefault((obj, off, size, who), []).append(value)
    out = []
    for (obj, off, size, who), values in rows.items():
        shown = f"{size} bytes" if values[-1] is None else f"{values[-1]:#x}"
        out.append(f"  {obj}+{off:#x} <- {shown}  {who}" + (f"  ({len(values)} writes)" if len(values) > 1 else ""))
    for title, named in (("driver globals", True), ("objects that no child object points to", False)):
        some = [g for obj, g in groups.items() if (obj == "driver globals") == named]
        who = sum((g[1] for g in some), collections.Counter())
        if some:
            out.append(f"  {title}: {sum(len(g[0]) for g in some)} fields, by " + ", ".join(n for n, _ in who.most_common(4)) +
                       (", ..." if len(who) > 4 else "") + " (in the record)")
    if book and out:
        out.append(f"  ({book} writes of access counters, lock state and allocator are left out)")
    return out


def trust(stages):
    """What the reply rests on: the reads and objects that no stock execution or trace supplied."""
    invented, stale, stubs, asserts = {}, set(), collections.Counter(), []
    for rec in stages:
        for kind, off, _v, source, _s, chain in rec["access"]:
            if source == "INVENTED":
                invented.setdefault(off, chain[0] if chain else "?")
            elif "written before" in source:
                stale.add(off)
        stubs.update({n: c for n, c in rec["stubs"].items() if not QUIET.match(n)})
        asserts += rec["diag"]
    out = []
    if invented:
        out.append(f"INVENTED READS: {len(invented)} registers have no value in the trace and read 0: " + ", ".join(
            f"{o:06x} ({w})" for o, w in list(invented.items())[:12]) + (", ..." if len(invented) > 12 else "") +
            ". What follows such a read is not reliable")
    waits = sorted({a[1] for rec in stages for a in rec["access"] if a[3].startswith(LATER)})
    if waits:
        out.append("polled registers that got a later value of the trace: " + ", ".join(f"{o:06x}" for o in waits[:12]))
    if work := sum(rec.get("channel_work", 0) for rec in stages):
        out.append(f"copy engine model: {work} wait(s), the commands of stock ran on the memory of this world")
    if missing := [x for rec in stages for x in rec.get("channel_missing", [])]:
        out.append(f"COPY ENGINE WORK NOT DONE, {len(missing)} wait(s) got the answer that it is: " + "; ".join(sorted(set(missing))[:4]))
    if any(a[3] in (LINK, LINK_MEASURED) for rec in stages for a in rec["access"]):
        out.append(LINK + ", as in two traces")
    pmu = sum(a[3] == PMU_ANSWER for rec in stages for a in rec["access"])
    if pmu:
        out.append(f"PMU: its firmware does not run; {pmu} reads got what it answered in the trace")
    if requests := [q for rec in stages for q in rec.get("pmu_requests", [])]:
        units = collections.Counter(int(q[16:18], 16) for q in requests)
        out.append(f"PMU REPLIES ARE MODELLED: {len(requests)} requests (unit x count: " + ", ".join(f"{u:02x} x{n}" for u, n in sorted(units.items())) +
                   ") got 'done, no error' and no data. The firmware does not run and no card gave these replies: nothing here about "
                   "clocks, voltage, power or temperature is an answer")
    if stale:
        out.append("read after a write in this run, but returned the trace value: " +
                   ", ".join(f"{o:06x}" for o in sorted(stale)[:12]))
    rest = [f"{n} x{c}" for n, c in stubs.items()]
    if rest:
        out.append("stubbed, with fixed answers: " + ", ".join(rest[:10]) + (", ..." if len(rest) > 10 else "") +
                   ("; PCI config reads returned 0" if any("pci_read" in r for r in rest) else ""))
    if asserts:
        shown = [f"assertion at source line {int(a[1:], 16)}" if a[0] == "A" else
                 "status 0x{} at source line {}".format(a[1:].split(".")[0], int(a.split(".")[1], 16)) for a in asserts[:6]]
        out.append(f"stock reported {len(asserts)} problem(s), it met a state that it does not expect: " + ", ".join(shown))
    return out


def label(world):
    return (f"[E] stock {DRIVER} executed offline in Unicorn, chip {world.chip}, trace {world.trace} ({world.time()}), "
            f"upstream world {revision()}; not a hardware observation")


def clip(lines, limit, what):
    return lines if len(lines) <= limit else lines[:limit] + [f"  ... {len(lines) - limit} more {what} in the record"]


def record(path, world, stages, extra=None):
    def plain(rec):
        r = {k: v for k, v in rec.items() if k not in ("written", "poll", "last", "reads", "repeat", "object_reads", "given")}
        r["access"] = [dict(kind=k, register=f"{o:#x}", value=f"{v:#x}", source=s, size=n, functions=c)
                       for k, o, v, s, n, c in rec["access"]]
        r["fields"] = [dict(zip(("object", "offset"), world.place(a) if a >= HEAP else ("globals", a)), size=n,
                            value=None if v is None else f"{v:#x}", pc=world.where(pc) if pc else None)
                       for a, n, v, pc in rec["fields"]]
        r["buffers"] = [b.hex() for _a, b in rec["buffers"]]
        return r
    data = dict(label=label(world), world_ran=world.ran, world_not_ran=world.not_ran, stages=[plain(r) for r in stages], **(extra or {}))
    path.write_text(json.dumps(data, indent=1))


def out_path(ns):
    if ns.record:
        return Path(ns.record)
    folder = Path(os.environ.get("CSA_SCRATCH") or tempfile.gettempdir())
    return Path(tempfile.mkstemp(prefix=f"nvx-exec-{ns.symbol}-", suffix=".json", dir=folder)[1])


def summary(rec):
    kinds = collections.Counter(a[0] for a in rec["access"])
    end = f"returned {rec['return']:#x}" if rec["ok"] else "STOPPED: " + rec["stop"]
    return f"{rec['symbol']}({', '.join(rec['args'])}) {end}; {kinds['R']} register reads, {kinds['W']} writes"


def send(world, name, args, timeout):
    """Call a stock function, or send an RM control when the name is a number."""
    if name.lower().startswith("0x"):
        return world.control(int(name, 16), args, timeout)
    return world.call(name, args or None, timeout)


def execute(world, ns):
    stages = []
    for text in ns.before:
        name, *args = text.split()
        stages.append(send(world, name, args, ns.timeout))
        if not stages[-1]["ok"]:
            return stages, False
    stages.append(send_watched(world, ns.symbol, ns.args, ns.timeout))
    return stages, True


def pairs(values):
    """REG=VALUE. REG is hexadecimal, so a value without 0x can be meant in both ways: one digit passes, a longer one is refused."""
    out = {}
    for v in values:
        left, _eq, right = (x.strip().lower() for x in v.partition("="))
        if not re.fullmatch("(0x)?[0-9a-f]+", left) or not re.fullmatch("0x[0-9a-f]+|0b[01]+|0o[0-7]+|[0-9a-f]+", right):
            raise Missing(f"{v!r}: write REG=VALUE, REG in hexadecimal and VALUE as 0x..")
        if len(right) > 1 and right[:2] not in ("0x", "0b", "0o"):
            raise Missing(f"{v!r}: is the value hexadecimal? Write {left}=0x{right}" + (f" or {left}={int(right):#x}" if right.isdecimal() else ""))
        value = int(right, 16) if len(right) == 1 else int(right, 0)
        if value > 0xffffffff:
            raise Missing(f"{v!r}: the value has more than 32 bits")
        out[int(left, 16)] = value
    return out


UNSET = 0xcccccccc  # upstream's model of the kernel's allocator fills new memory with it


def buffer_text(data, most, given=b""):
    """The words of a buffer that are not zero, and the 1 to 3 bytes after the last whole word. Memory that stock allocated and never wrote is
    marked: it is no value of stock. `given`: what the caller put there."""
    used, unset = [], False
    for at in range(0, len(data), 4):
        part = data[at:at + 4]
        if not any(part):
            continue
        text = f"[{at:#x}]="
        if part == given[at:at + 4]:
            text += f"{int.from_bytes(part, 'little'):#x}"
        elif set(part) == {0xcc} and (len(part) == 4 or unset):
            text, unset = text + "NEVER WRITTEN", True
        else:
            text += f"{int.from_bytes(part, 'little'):#x}" + (" (its cc bytes: perhaps NEVER WRITTEN)" if b"\xcc\xcc" in part else "")
        used.append(text + (f" ({len(part)} byte{'s' * (len(part) > 1)})" if len(part) < 4 else ""))
    return ((", ".join(used[:most]) or "all zero") + (f" ... {len(used) - most} MORE WORDS ARE NOT ZERO (--max, or the record)" if len(used) > most else "")
            + (f"\n  NEVER WRITTEN: stock copied new memory ({UNSET:#x}, the model's fill) that it did not write; a real driver returns old data there" if unset else ""))


def buffer_lines(rec, most, which=""):
    return [f"buffer {i} after the call{which and f' {which} --perturb'}: " + buffer_text(data, max(24, most), rec["given"][i] if i < len(rec["given"]) else b"")
            for i, (_a, data) in enumerate(rec["buffers"])]


def refusal_doubt(world, rec):
    """A refusal of a world whose start had failures, or whose VBIOS is absent or cut off, says nothing about the real driver by itself."""
    status = rec.get("return", 0) & 0xffffffff
    if not rec["ok"] or not status or status > 0xffff:
        return ""
    reasons = []
    if not world.has_vbios:
        reasons.append("stock has no VBIOS image in this world")
    if "INCOMPLETE" in world.other_rom + (getattr(world, "pascal", None) or {}).get("rom", ""):
        reasons.append("the --rom file is cut off, and what stock looked for can be in the missing part")
    begun = [n for n, t in STAGES if t in world.ran or any(f"(all of {n})" in why for why in world.not_ran)]
    if len(begun) < len(STAGES):
        reasons.append(f"stock's start ran only {'up to ' + begun[-1] if begun else 'the attach'} (--stage), so an object that stock needs can be missing. "
                       "--before calls can replace a part of the start; without --stage the whole start runs")
    if world.not_ran:
        gone = [n for n in world.attached if n not in world.objects]
        reasons.append(f"{len(world.not_ran)} of stock's initialisers failed (objects {', '.join(sorted(world.failed_objects()))}; all reasons: check --world)"
                       + (f"; objects that stock deleted during its start: {', '.join(gone)}" if gone else ""))
    return "NOT EVIDENCE OF A REFUSAL: the status can come from this world. " + ". ".join(r[0].upper() + r[1:] for r in reasons) if reasons else ""


def broken_objects(world):
    """The objects whose own initialiser failed. A stage that failed is not one of them: its initialisers then ran one by
    one, and each that failed is listed."""
    return {name for name, why in world.failed_objects().items() if any(" (all of " not in text for text in why)}


def send_watched(world, name, args, timeout):
    """send(), and in a world with failures the record also names the objects that the function read (read_objects). For an
    RM control: that its handler read, not what the driver's dispatch reads for every control."""
    if not world.not_ran:
        return send(world, name, args, timeout)
    from unicorn import UC_HOOK_MEM_READ
    handler = name
    if name.lower().startswith("0x"):
        world.allocate_class(int(name, 16) >> 16)
        handler = world.controls().get(int(name, 16), (0, name))[1]
    inside, outside = set(), set()

    def read(_uc, _access, address, *_):
        (inside if any(f[1] == handler for f in world.shadow) else outside).add(address & ~7)
    cpu = world.E.cpu
    hook = cpu.hook_add(UC_HOOK_MEM_READ, read, begin=HEAP, end=HEAP + 0xb000000)
    cpu.ctl_flush_tb()  # code that was translated before this point does not call the new hook
    try:
        rec = send(world, name, args, timeout)
    finally:
        cpu.hook_del(hook)
    rec["read_objects"] = sorted({world.place(a)[0] for a in inside or outside if world.extent(a)})
    return rec


def start_doubt(world, rec):
    """A success can be as wrong as a refusal: a function that reads an object whose initialiser failed, or that gives back
    nothing in a world with failures, must not read as the answer of the card."""
    if not world.not_ran or not rec["ok"] or rec.get("return", 0) & 0xffffffff:
        return ""
    reasons = []
    if used := sorted(broken_objects(world) & set(rec.get("read_objects", ()))):
        reasons.append("it read " + ", ".join(used) + ", whose initialiser failed")
    given = rec.get("given", [])
    if rec["buffers"] and all(not any(data) or i < len(given) and data == given[i] for i, (_a, data) in enumerate(rec["buffers"])):
        reasons.append("it put nothing into its buffers")
    if not reasons:
        return ""
    return (f"NOT A NORMAL ANSWER: {'; '.join(reasons)} ({len(world.not_ran)} failures in stock's start of this world: check --world). "
            "What is missing or zero here can be different on a card")


def cmd_run(ns):
    t0 = time.time()
    supplied = pairs(ns.perturb)
    if ns.diff and not supplied:
        raise Missing("--diff needs --perturb REG=VALUE")
    world = open_world(ns)
    built = time.time() - t0
    world.blaming = ns.blame
    world.latch, world.latched = ns.latch, {}
    base = None
    if ns.diff:
        world.checkpoint()
        stages, done = execute(world, ns)
        base = (stages, access_lines(stages[-1]), field_lines(world, stages[-1])) if done else None
        if done:
            world.rewind()
    if not ns.diff or done:
        world.supplied = supplied
        stages, done = execute(world, ns)
    rec = stages[-1]
    print(label(world) + "\n" + world.prepared() + "\nworld " + world.origin if ns.verbose else world.short((base[0] if base else []) + stages))
    for r in stages[:-1]:
        print("before: " + summary(r))
    print(("call: " if done else "a --before function did not complete, so the function was not run: ") + summary(rec))
    doubt = done and (refusal_doubt(world, rec) or start_doubt(world, rec))
    if doubt:
        print("  " + doubt)
    if rec["note"]:
        print("  " + ("" if rec["symbol"].startswith("0x") else "arguments chosen by nvx-exec: ") + rec["note"])
    if not rec["ok"]:
        print("  call stack: " + " < ".join(rec["stack"]))
    if ns.blame:
        print("\n".join(blame_lines(world, rec)))
    acc, fields = access_lines(rec), field_lines(world, rec)
    if base:
        before, b_acc, b_fields = base
        print("without --perturb: " + summary(before[-1]))
        if doubt := refusal_doubt(world, before[-1]) or start_doubt(world, before[-1]):
            print("  " + doubt)
        for title, a, b in (("BAR0", b_acc, acc), ("fields", b_fields, fields)):
            import difflib
            change = [d for d in difflib.unified_diff(a, b, "without", "with", n=0, lineterm="") if d[:2] not in ("--", "++", "@@")]
            print(f"{title} change:" + ("" if change else " none"))
            print("\n".join(clip(change, ns.max, "lines")) if change else "", end="\n" if change else "")
        if [d for _a, d in before[-1]["buffers"]] == [d for _a, d in rec["buffers"]]:
            print("buffers change: none")
        else:
            print("\n".join(buffer_lines(before[-1], ns.max, "without")))
    else:
        print("BAR0 in order (R read, W write, function < its callers):" if acc else "BAR0: no access")
        if acc:
            print("\n".join(clip(acc, ns.max, "accesses")))
        if fields:
            print("fields written (last value, stock function):")
            print("\n".join(clip(fields, ns.max, "fields")))
    print("\n".join(buffer_lines(rec, ns.max, "with" if base else "")), end="\n" if rec["buffers"] else "")
    doubts = trust(stages if not base else base[0] + stages)
    reads = sum(a[0] == "R" for r in stages for a in r["access"])
    if not any("INVENTED" in d for d in doubts):
        print(f"reads: all {reads} register reads returned a value from the trace" + (" or --perturb" if supplied else "")
              if reads else "reads: no register was read")
    for d in doubts + (world.falcon.lines() if ns.falcon else []):
        print(d)
    path = out_path(ns)
    record(path, world, stages, {"without_perturb": [summary(r) for r in base[0]]} if base else None)
    print(f"record: {path}  ({built:.0f} s world, {time.time() - t0:.0f} s total)")
    return 0 if rec["ok"] and done else 1


# `vector`: a register-value vector for a test, from two runs.
def register_reads(rec):
    """(offset, size) of each BAR0 read in order, with repeats."""
    return [(off, size) for kind, off, _value, _source, size, chain in rec["access"] if kind == "R" and not GPU_LOCK & set(chain)]


def vector_rule(index, seed=0):
    """The value of the index-th register: 4 distinct bytes, 2 distinct half words, not 0xbad....., not all ones."""
    n = [((index * 40503 + seed * 12345) >> (4 * k)) & 0xf for k in range(4)]
    return ((0x10 | n[0]) << 24) | ((0x80 | n[1]) << 16) | ((0x30 | n[2]) << 8) | (0xa0 | n[3])


def vector_plan(run, reads0, keep=(), sets=None, seed=0, narrow=(), probe=None, passes=6):
    """The second value set of a vector, with each register whose value steers the code kept at its trace value.

    run(supplied, timeout=None) executes the call with those register values and returns its record. A register
    steers when its value alone changes the read list, when it polls without end, or when it is needed for a
    changed one. Returns (supplied, reasons, rec); reasons says why each kept register was kept.
    """
    sets = dict(sets or {})
    order = []
    for off, _size in reads0:
        if off & ~3 not in order:
            order.append(off & ~3)
    reasons = {base: "--keep" for base in order if base in keep}
    supplied = {base: sets[base] if base in sets else vector_rule(i, seed)
                for i, base in enumerate(order) if base not in keep}

    def entries():
        out = dict(supplied)
        for off, size in reads0:  # a narrow read of a register whose trace read is narrow needs its own entry
            if size < 4 and off != off & ~3 and off & ~3 in supplied and off & ~3 in narrow:
                out[off] = supplied[off & ~3] >> 8 * (off & 3)
        return out

    rec = run(entries())
    for _pass in range(passes):
        if rec["ok"] and register_reads(rec) == reads0:
            return supplied, reasons, rec
        stuck = re.match(r"polls register ([0-9a-f]+)", rec.get("stop") or "")
        if not rec["ok"] and stuck:
            base = int(stuck[1], 16) & ~3
            if base in sets or base in keep:
                return supplied, reasons, rec
            reasons[base] = "polled without end with a fixed value"
            supplied.pop(base, None)
        else:
            progress = False
            for base in list(supplied):
                if base in sets:
                    continue
                trial = run({base: supplied[base]}, probe)
                why = ("with its value the call stops" if not trial["ok"] else
                       "with its value the read list changes" if register_reads(trial) != reads0 else None)
                if why:
                    reasons[base], progress = why, True
                    supplied.pop(base)
            if not progress:  # two values together? one whose removal brings the read list back
                for base in list(supplied):
                    if base in sets:
                        continue
                    trial = run({k: v for k, v in supplied.items() if k != base}, probe)
                    if trial["ok"] and register_reads(trial) == reads0:
                        reasons[base], progress = "without its value the read list comes back", True
                        supplied.pop(base)
                        break  # the next trial needs the set that this one made
            if not progress:
                return supplied, reasons, rec
        rec = run(entries())
    return supplied, reasons, rec


def vector_tokens(rec):
    """(offset, size, value, source) of each BAR0 read in order."""
    return [(off, size, value, source) for kind, off, value, source, size, chain in rec["access"] if kind == "R" and not GPU_LOCK & set(chain)]


def reply_of(rec):
    """(bytes of each buffer, all buffers as u32 words)."""
    sizes = [len(data) for _a, data in rec["buffers"]]
    data = b"".join(bytes(x) for _a, x in rec["buffers"])
    data += b"\0" * (-len(data) % 4)
    return sizes, list(struct.unpack(f"<{len(data) // 4}I", data))


def file_digest(path):
    """sha256 of a file, first 16 hex digits; '-' when it cannot be read."""
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()[:16]
    except (OSError, TypeError):
        return "-"


def tool_revision():
    """This tool's git commit, with '+dirty' when the tree has changes; 'unknown' without git."""
    try:
        head = subprocess.run(["git", "-C", str(HERE), "rev-parse", "--short=9", "HEAD"],
                              capture_output=True, text=True, timeout=10)
        if head.returncode:
            return "unknown"
        status = subprocess.run(["git", "-C", str(HERE), "status", "--porcelain", "--untracked-files=no"],
                                capture_output=True, text=True, timeout=10)
        return head.stdout.strip() + ("+dirty" if status.stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def vector_command(ns, names=False):
    """The command that made the vector. names=True gives a file argument as its name only (no host path)."""
    words = ["nvx-exec", *(getattr(ns, "argv", None) or ["vector", ns.symbol, *ns.args])]
    return " ".join(Path(w).name if names and "/" in w else w for w in words)


def vector_provenance(ns, world):
    """What the vector rests on: digests of its inputs, the tool's commit, the seed and the command."""
    if ns.trace:
        trace = Path(ns.trace)
    elif world.chip == "GV100":
        trace = UPSTREAM / GV100_TRACE
    else:
        path = next((t.get("path") for t in config().get("traces", []) if t.get("name") == fw.TRACE_ID), None)
        trace = Path(path).expanduser() if path else None
    if ns.rom:
        rom, rom_sha = Path(ns.rom).name, file_digest(ns.rom)
    else:  # the image comes from the PROM reads of the trace
        import hashlib
        image = prom_image(world.first)
        rom, rom_sha = "from the trace", hashlib.sha256(image).hexdigest()[:16] if image else "-"
    return dict(stock_name=stock_object().name, stock_sha=file_digest(stock_object()),
                trace_name=trace.name if trace else "-", trace_sha=file_digest(trace) if trace else "-",
                rom_name=rom, rom_sha=rom_sha, tool=getattr(ns, "tool_commit", None) or tool_revision(),
                seed=ns.seed, command=vector_command(ns), short=vector_command(ns, names=True))


BRANCH_LIMIT = 64


def vector_branches(run, reads, supplied, reply, probe):
    """(explored, [(register, what its zero value changes)]): one run for each register of the vector.

    A read value selects a branch (zero or not), so one value set shows one side. Zeroing a register shows
    whether the other side changes the read list or the reply; it is not proof that no branch exists.
    """
    bases = []
    for off, _size, _value, _source in reads:
        if off & ~3 not in bases:
            bases.append(off & ~3)
    if len(bases) > BRANCH_LIMIT:
        return False, []
    found = []
    for base in bases:
        trial = run({**supplied, base: 0}, probe)
        if not trial["ok"]:
            found.append((base, "the call stops"))
            continue
        what = []
        if register_reads(trial) != [(o, size) for o, size, _v, _src in reads]:
            what.append("the read list")
        words = reply_of(trial)[1]
        differ = sum(x != y for x, y in zip(words, reply))
        if differ or len(words) != len(reply):
            what.append(f"{max(differ, abs(len(words) - len(reply)))} reply words")
        if what:
            found.append((base, ", ".join(what)))
    return True, found


def vector_row(chip, ns, keep, sets):
    """One chip's vector as plain data: the first run, the second run and why registers were kept."""
    world = World(chip, stage=ns.stage, trace=ns.trace, rom=ns.rom, assume=pairs(ns.assume))
    if ns.at is not None:
        if not ns.trace:
            raise Missing("--at needs --trace")
        world.at(ns.trace, ns.at)
    world.blaming = False
    world.latch, world.latched = False, {}
    world.supplied = {}
    provenance = vector_provenance(ns, world)
    world.checkpoint()
    rec0 = send(world, ns.symbol, ns.args, ns.timeout)
    world.rewind()
    reads0 = register_reads(rec0)
    row = dict(chip=world.chip, verified=False, why="", supplied={}, reasons={}, sets=dict(sets),
               reads=vector_tokens(rec0), baseline=summary(rec0), run=summary(rec0), short=world.short([rec0]),
               doubts=trust([rec0]), provenance=provenance, branches=(True, []))
    row["sizes"], row["reply"] = reply_of(rec0)
    row["return"], row["doubt"] = rec0.get("return"), refusal_doubt(world, rec0)
    if not rec0["ok"]:
        row["why"] = "the first run stopped"
        return row

    def run(supplied, timeout=None):
        world.supplied = dict(supplied)
        world.checkpoint()
        try:
            return send(world, ns.symbol, ns.args, timeout or ns.timeout)
        finally:
            world.rewind()

    probe = max(1.0, min(ns.timeout, 4 * (rec0["seconds"] + 0.5)))
    supplied, reasons, rec = vector_plan(run, reads0, keep, sets, ns.seed, world.narrow, probe)
    row.update(supplied=supplied, reasons=reasons, reads=vector_tokens(rec), run=summary(rec),
               short=world.short([rec]), doubts=trust([rec]), verified=rec["ok"] and register_reads(rec) == reads0)
    row["sizes"], row["reply"] = reply_of(rec)
    row["return"], row["doubt"] = rec.get("return"), refusal_doubt(world, rec)
    if not row["verified"]:
        row["why"] = "the vector run does not follow the read list of the first run"
        first = next((i for i, (x, y) in enumerate(zip(reads0, row["reads"])) if x != y[:2]), None)
        if not rec["ok"]:
            row["why"] += f" ({rec['stop']})"
        elif first is not None:
            row["why"] += (f" (read {first}: {reads0[first][0]:06x} in the first run, "
                           f"{row['reads'][first][0]:06x} in the vector run)")
        elif len(reads0) != len(row["reads"]):
            row["why"] += f" ({len(reads0)} reads in the first run, {len(row['reads'])} in the vector run)"
    else:
        row["branches"] = vector_branches(run, row["reads"], supplied, row["reply"], probe)
    return row


def vector_lines(reads, kept, width=8):
    """The reads in order, repeats grouped, ? when INVENTED, * when kept at the trace value."""
    out, i = [], 0
    while i < len(reads):
        off, size, value, source = reads[i]
        j = i
        while j + 1 < len(reads) and reads[j + 1][:3] == (off, size, value):
            j += 1
        mark = "?" if source == "INVENTED" else "*" if off & ~3 in kept else ""
        out.append(f"{off:06x}={value:0{2 * size}x}{mark}" + (f" x{j - i + 1}" if j > i else ""))
        i = j + 1
    return ["  " + " ".join(out[k:k + width]) for k in range(0, len(out), width)]


def rust_vector(ns, row):
    """The constants of a test, as Rust. The same inputs give the same lines: no host path, time or origin."""
    p = row["provenance"]
    head = [f"// {p['short']}",
            f"// [E] stock 580.178.04 executed offline in Unicorn for {row['chip']}, not hardware",
            f"// stock {p['stock_name']} sha256 {p['stock_sha']}; trace {p['trace_name']} sha256 {p['trace_sha']}; "
            f"rom {p['rom_name']} sha256 {p['rom_sha']}",
            f"// tool {p['tool']}; seed {p['seed']}"]
    if not row["verified"]:
        return head + [f"// NOT A VECTOR: {row['why']}"]
    if row["return"] not in (0, None) and not ns.allow_error:
        return head + [f"// NOT A VECTOR: the call returned {row['return']:#x}; --allow-error offers it"]
    lines = head + [f"// returned {row['return']:#x}"]
    for name, items in (("ORDER", [x[0] for x in row["reads"]]), ("VALUES", [x[2] for x in row["reads"]]),
                        ("REPLY", row["reply"])):
        lines.append(f"const {name}: [u32; {len(items)}] = [" + ", ".join(f"{x:#x}" for x in items) + "];")
    return lines


def compare_chips(rows):
    """One line for several chips: they agree, or the differences."""
    names = " and ".join(r["chip"] for r in rows)
    missing = [r["chip"] for r in rows if not r["verified"]]
    if missing:
        return f"chips {names}: no vector for " + ", ".join(missing) + "; the others are not compared"
    a, diff = rows[0], []
    for b in rows[1:]:
        ra, rb = a["reads"], b["reads"]
        if len(ra) != len(rb):
            diff.append(f"{len(ra)} reads in {a['chip']}, {len(rb)} in {b['chip']}")
        for i, (x, y) in enumerate(zip(ra, rb)):
            if x[:3] != y[:3] and len(diff) < 20:
                diff.append(f"read {i}: {a['chip']} {x[0]:06x}={x[2]:#x}, {b['chip']} {y[0]:06x}={y[2]:#x}")
        if a["return"] != b["return"]:
            diff.append(f"return: {a['chip']} {a['return']!r}, {b['chip']} {b['return']!r}")
        wa, wb = a["reply"], b["reply"]
        if len(wa) != len(wb):
            diff.append(f"reply: {len(wa)} words in {a['chip']}, {len(wb)} in {b['chip']}")
        diff += [f"reply word {i}: {a['chip']} {x:#x}, {b['chip']} {y:#x}" for i, (x, y) in enumerate(zip(wa, wb))
                 if x != y and len(diff) < 20]
    if not diff:
        return (f"chips {names}: they agree: {len(a['reads'])} reads in the same order with the same values, the same "
                f"reply ({len(a['reply'])} u32 words) and the same return {a['return']!r}")
    return f"chips {names}: they differ:\n  " + "\n  ".join(diff) + ("\n  ..." if len(diff) >= 20 else "")


def print_vector(ns, row):
    p = row["provenance"]
    print(row["short"])
    print(f"provenance: stock {p['stock_name']} sha256 {p['stock_sha']}; trace {p['trace_name']} sha256 {p['trace_sha']}; "
          f"rom {p['rom_name']} sha256 {p['rom_sha']}; tool {p['tool']}; seed {p['seed']}")
    print("command: " + p["command"])
    if row["run"] != row["baseline"]:
        print("first run: " + row["baseline"])
    print("values: register i (in first-read order) = the bytes 0x10|n0, 0x80|n1, 0x30|n2, 0xa0|n3, where n0..n3 are "
          f"the nibbles of (i*40503 + seed*12345) & 0xffff: 4 distinct bytes, 2 distinct half words, never "
          f"0xbad....., never all ones; seed {ns.seed}")
    print("kept at the trace value: " + (", ".join(f"{b:06x} ({why})" for b, why in row["reasons"].items()) or "none"))
    if row["sets"]:
        print("set by --set: " + ", ".join(f"{b:06x}={v:#x}" for b, v in row["sets"].items()))
    print(f"reads in order ({len(row['reads'])}):")
    print("\n".join(vector_lines(row["reads"], set(row["reasons"]))))
    repeats = collections.Counter(off for off, _s, _v, _src in row["reads"])
    if any(n > 1 for n in repeats.values()):
        print("repeated: " + ", ".join(f"{off:06x} x{n}" for off, n in repeats.items() if n > 1))
    print("vector run: " + row["run"])
    total = sum(row["sizes"])
    print(f"reply: {total} bytes ({len(row['reply'])} u32 words" +
          (f", buffers {', '.join(map(str, row['sizes']))}" if len(row["sizes"]) > 1 else "") + "): " +
          " ".join(f"{x:08x}" for x in row["reply"]))
    explored, found = row["branches"]
    if not row["verified"]:
        print("branches were not explored: there is no vector to explore them from")
    elif not explored:
        print(f"branches were not explored: more than {BRANCH_LIMIT} registers would need one run each; "
              "--set REG=0 gives the other side of one")
    elif found:
        print("zero value changes the reply or the read list (--set REG=0 gives that vector; a branch only if the code tests it):")
        for base, what in found:
            print(f"  {base:06x}: {what}")
    else:
        print("zero value changes nothing: no register of this vector selects another path or reply field when it is 0")
    if not row["verified"]:
        print("NOT A VECTOR: " + row["why"] + ". A register whose value steers the code is kept with --keep REG, "
              "or given one with --set REG=VALUE")
    elif row["return"] not in (0, None) and not ns.allow_error:
        print(f"NOT OFFERED AS A VECTOR: the call returned {row['return']:#x}; --allow-error offers it")
    for line in row["doubts"]:
        print(line)


_vector = None


def _vector_chip(chip):
    ns, keep, sets = _vector
    return vector_row(chip, ns, keep, sets)


def cmd_vector(ns):
    global _vector
    chips = ns.chip or ["GM107"]
    if len(chips) > 1 and (ns.trace or ns.rom or ns.at is not None):
        raise Missing("--trace, --rom and --at describe one board: give one chip")
    keep = {int(x, 16) for x in ns.keep}
    sets = pairs(ns.set)
    for reg in sorted(keep | set(sets)):
        if reg & 3:
            raise Missing(f"{reg:#x}: give the 4-byte register address")
    for reg in sorted(keep & set(sets)):
        raise Missing(f"--keep and --set both name {reg:#06x}")
    ns.tool_commit = tool_revision()
    _vector = (ns, keep, sets)
    if len(chips) == 1:
        rows = [vector_row(chips[0], ns, keep, sets)]
    else:  # one process for each chip: a second world cannot be built or loaded in the same one
        with multiprocessing.get_context("fork").Pool(len(chips)) as pool:
            rows = pool.map(_vector_chip, chips)
    bad = [r for r in rows if r["return"] not in (0, None)]
    if bad:  # a wrong parameter size or a refused control answers non-zero, often with no reads
        print("RETURN " + ", ".join(f"{r['chip']} {r['return']:#x}" for r in bad) +
              ("" if ns.allow_error else " (not offered as a vector without --allow-error)"))
        print("".join(f"  {r['chip']}: {r['doubt']}\n" for r in bad if r["doubt"]), end="")
    for row in rows:
        print_vector(ns, row)
        if ns.rust:
            print("\n".join(rust_vector(ns, row)) + "\n")
    if len(rows) > 1:
        print(compare_chips(rows))
    print("chips that ran: " + ", ".join(dict.fromkeys(r["chip"] for r in rows)) + "; no other chip is covered")
    return 0 if all(r["verified"] for r in rows) and (ns.allow_error or not bad) else 1


def blame_lines(world, rec, tail=12):
    """The callees that returned the failing status, with the calls before the first one; or the last calls before a stop."""
    def show(rows):
        return ["  " + "  " * min(d, 12) + n + (" (not finished)" if v is None else f" = {v & 0xffffffff:#x}") +
                f"  called at {world.where(back)}" for d, n, v, back in rows]
    calls = world.calls
    if not rec["ok"]:
        return [f"blame: the last {min(tail, len(calls))} of {len(calls)} calls:"] + show(calls[-tail:])
    status = rec["return"] & 0xffffffff
    if not status or status > 0xffff:
        return [f"blame: the return value {status:#x} is not an error status"]
    hits = [i for i, c in enumerate(calls) if c[2] is not None and c[2] & 0xffffffff == status]
    if not hits:
        return [f"blame: no callee returned {status:#x}; {rec['symbol']} made it itself. Its last calls:"] + show(calls[-tail:])
    first = min(hits, key=lambda i: (-calls[i][0], i))
    return [f"blame: {len(hits)} callee(s) returned {status:#x}. The deepest one, and the calls before it:"] + \
        show(calls[max(0, first - 8):first + 1])


# The memory-clock switch. Stock builds a script for its PMU; the words are at ClockManager+0x1658 when it is submitted.
MCLK_BUILD, MCLK_SUBMIT, MCLK_POWER = "_nv020828rm", "_nv020823rm", "_nv043113rm"
MCLK_BEFORE = ["_nv044233rm gpu MemorySystem", "_nv020549rm gpu ClockManager", "MemorySystem@0x6b0 0"]


def script_steps(words):
    """The script as text: register writes, delays in ns, and the other operations with their arguments."""
    out, i = [], 0
    while i < len(words):
        op, n = words[i] & 0xffff, words[i] >> 16
        args = words[i + 1:i + n]
        if not n or len(args) != n - 1:
            return out + [f"NOT A SCRIPT at word {i}: {words[i]:#010x}"]
        if op == 0x21:
            out += [f"[0x{a:06x}]=0x{v:08x}" for a, v in zip(args[::2], args[1::2])]
        else:
            out.append(f"delay({args[0]})" if op == 0x2e else f"op{op:02x}(" + ", ".join(map(hex, args)) + ")")
        i += n
    return out


def build_mclk(world, khz, trained=False, timeout=30.0):
    """(steps, records) of the stock script for this memory clock from the present register state."""
    E, records, scripts = world.E, [], []
    clk, fb = world.objects["ClockManager"], world.objects["MemorySystem"]
    for text in MCLK_BEFORE:
        target, *args = text.split()
        symbol, *more = ((world.slot(target) or "") if "@" in target else text).split() or [None]
        if symbol:
            records.append(world.call(symbol, more + (args if "@" in target else []), timeout))
    if trained:
        E.cpu.mem_write(fb + 0x8cd3, b"\1\1")

    def submitted():  # stock waits for the PMU after this point, so the run ends here
        E.cpu.emu_stop()
        buffer = E.q(clk + 0x1658)
        start, end = E.q(buffer + 0x10), E.q(buffer + 0x40)
        scripts.append(struct.unpack(f"<{(end - start) // 4}I", E.read(start, end - start)))
    world.at_entry(MCLK_SUBMIT, submitted)
    if world.chip.startswith("GP"):  # stock first takes memory out of a power-saving state and waits for the PMU
        world.answer(MCLK_POWER, 0, "the PMU has left the memory power-saving state")
    records.append(world.call(MCLK_BUILD, ["gpu", "ClockManager", str(khz), "0"], timeout))
    return script_steps(scripts[0]) if scripts else None, records


def cmd_mclk(ns):
    world = open_world(ns)
    world.blaming = ns.blame
    steps, records = build_mclk(world, ns.khz, ns.trained, ns.timeout)
    print(world.short(records))
    print("training flags MemorySystem+0x8cd3/4: " + ("set by hand (--trained), as after stock loads its training patterns"
          if ns.trained else "as the world left them (--trained sets them, for the first switch up after driver load)"))
    if steps is None:
        print("no script: " + summary(records[-1]), *filter(None, [refusal_doubt(world, records[-1])]), *blame_lines(world, records[-1]) if ns.blame else ["next: --blame"], sep="\n")
    else:
        print(f"{ns.khz} kHz, {len(steps)} steps. Stock then sends them to the PMU, which this world does not have:")
        print("\n".join("  " + x for x in steps))
    print("\n".join(d for d in trust(records) if "INVENTED" in d))
    return 0 if steps else 1


def cmd_py(ns):
    sys.argv = [ns.file, *ns.args]
    exec(compile(Path(ns.file).read_text(), ns.file, "exec"), {"w": open_world(ns), "X": sys.modules[__name__], "ROM": ns.rom, "__name__": "__main__", "__file__": ns.file})
    return 0


# Recorded register sequences.
def cmd_writes(ns):
    path = HERE / f"data/{ns.chip.lower()}-graphics-writes.tsv"
    if not path.is_file():
        raise Missing(f"no recorded graphics sequence of {ns.chip}; there is one for "
                      + ", ".join(p.name.split("-")[0].upper() for p in sorted(HERE.glob("data/*-graphics-writes.tsv"))))
    lines = path.read_text().splitlines()
    notes, rows = [l[2:] for l in lines if l[0] == "#"], [l.split("\t") for l in lines if l[0] != "#"]
    keep = set()
    for what in ns.what:
        if m := re.fullmatch(r"(\d+)(?:-(\d+))?", what):  # by order
            hits = [i for i, _ in enumerate(rows, 1) if int(m[1]) <= i <= int(m[2] or m[1])]
        elif m := re.fullmatch(r"0x([0-9a-f]+)(?:-0x([0-9a-f]+))?", what.lower()):
            hits = [i for i, r in enumerate(rows, 1) if int(m[1], 16) <= int(r[2], 16) <= int(m[2] or m[1], 16)]
        else:
            hits = [i for i, r in enumerate(rows, 1) if what in (r[4], *r[5].split())]
        if not hits:
            print(f"{what}: stock does not write it in this sequence ({len(rows)} writes, all of them are recorded)")
        keep.update(j for i in hits for j in range(i - ns.around, i + ns.around + 1) if 0 < j <= len(rows))
    print("\n".join(notes[:-1]))
    keep = sorted(keep)
    for i in keep[:ns.limit]:
        order, stage, register, value, function, callers, *changed = rows[i - 1]
        print(f"{order:>5} {stage:<23} {register} = {value}  {function} < {callers}" + (f"  [card: {changed[0]}]" if changed else ""))
    if keep[ns.limit:]:
        print(f"{len(keep) - ns.limit} more (--limit)")
    return 0


# A world that stays ready.
_warm = None


def own_recording(ns):
    """The recording that this world was made from, for --at without --trace: only the P40's own world has one that knows times."""
    path = ns.trace or (fw.nvx_where.P40_TRACE if ns.chip == "GP102" and not ns.rom else None)
    return path and str(Path(path).resolve())


def open_world(ns):
    world = _warm or World(ns.chip, stage=getattr(ns, "stage", "load"), trace=ns.trace, rom=ns.rom, assume=pairs(ns.assume),
                           patience=getattr(ns, "patience", None), card=getattr(ns, "card", None))
    if ns.at is not None:
        path = world.trace_path if world is _warm else own_recording(ns)
        if not path:
            raise Missing("--at needs --trace")
        world.at(path, ns.at)
    if getattr(ns, "falcon", None):
        import nvx_live
        try:
            nvx_live.attach(world, ns.falcon_set, ns.falcon_model, which=ns.falcon)
        except (ValueError, OSError) as error:
            raise Missing(f"--falcon: {error}")
    return world


def socket_path(name):
    folder = os.environ.get("CSA_SCRATCH") or os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return Path(folder) / f"nvx-exec-{name}.sock"


def ask(name, argv):
    """Send a command to the served world; it writes to our stdout and stderr. Returns its exit status."""
    path = socket_path(name)
    try:
        s = socket.socket(socket.AF_UNIX)
        s.connect(str(path))
    except OSError as error:
        raise Missing(f"no world is served as {name!r} ({path}: {error.strerror}). Start it: `nvx-exec serve {name} [world options] &`")
    sys.stdout.flush()
    message = json.dumps({"argv": argv, "cwd": os.getcwd(), "tool": tool_version()}).encode() + b"\n"
    socket.send_fds(s, [message], [1, 2])
    reply = s.makefile().read()
    if not reply:
        raise Missing(f"the world {name!r} stopped without an answer")
    code, _, text = reply.partition(" ")
    if text:
        raise Missing(text)
    return int(code)


def tool_version():
    import hashlib
    return hashlib.sha256(b"".join(Path(p).read_bytes() for p in (__file__, fw.__file__, cache.__file__))).hexdigest()[:16]


def cmd_serve(ns):
    global _warm
    path, version, t0 = socket_path(ns.name), tool_version(), time.time()
    if path.exists():
        try:
            socket.socket(socket.AF_UNIX).connect(str(path))
            raise Missing(f"{ns.name!r} is already served; stop it with `nvx-exec serve {ns.name} --stop`")
        except OSError:
            path.unlink()
    _warm = World(ns.chip, trace=ns.trace, rom=ns.rom, patience=ns.patience, assume=pairs(ns.assume), card=ns.card)
    _warm.trace_path = own_recording(ns)
    server, old = socket.socket(socket.AF_UNIX), os.umask(0o077)
    server.bind(str(path))
    os.umask(old)
    server.listen(16)
    server.settimeout(ns.idle * 60)
    print(f"{_warm.short([])}\nready as {ns.name!r} after {time.time() - t0:.0f} s", flush=True)
    try:
        while True:
            try:
                client, _ = server.accept()
            except TimeoutError:
                return 0
            client.settimeout(10)
            message, fds, _flags, _ = socket.recv_fds(client, 1 << 20, 2)
            request = json.loads(message)
            if request["argv"] == ["stop"]:
                client.sendall(b"0")
                return 0
            if request["tool"] != version:
                client.sendall(f"2 nvx-exec changed after this world was built; stop and start {ns.name!r} again".encode())
            elif os.fork() == 0:
                code = 1
                try:
                    server.close()
                    os.dup2(fds[0], 1), os.dup2(fds[1], 2)
                    os.chdir(request["cwd"])
                    code = main(request["argv"])
                except SystemExit as error:
                    code = error.code if isinstance(error.code, int) else 1
                except BaseException:
                    traceback.print_exc()
                sys.stdout.flush(), sys.stderr.flush()
                client.sendall(str(code or 0).encode())
                os._exit(0)
            for fd in fds:
                os.close(fd)
            client.close()
            while True:
                try:
                    if not os.waitpid(-1, os.WNOHANG)[0]:
                        break
                except ChildProcessError:
                    break
    finally:
        path.unlink(missing_ok=True)


def sweep_entries(world):
    """Functions in the method tables of the child objects, and their state unloaders: {symbol: child}."""
    E, out = world.E, {}
    for text in world.stage_calls(("PreUnload", "Unload", "PostUnload")):
        symbol, _gpu, name = text.split()[:3]
        out.setdefault(symbol, name)
    for name, start in world.objects.items():
        e = world.extent(start)
        if not e:
            continue
        blob = E.read(start, (e[0] + e[1] - start) & ~7)
        for (value,) in struct.iter_unpack("<Q", blob):
            symbol = E.entry_names.get(value)
            if symbol:
                out.setdefault(symbol, name)
    return out


SWEEP_FORMS = ["0", "1", "2", "4", "0x12", "buf"]  # value of arguments 3 to 6; "buf" only when no number completed
CONTROL_FORMS = ["buf", "buf=1,1,1,1"]
WORKERS = min(8, os.cpu_count() or 1)


def index_path(chip):
    return HERE / f"nvx_exec_who_{chip.lower()}.json"


def cmd_sweep(ns):
    """Maintenance: execute every method of every child object and store which registers each touches."""
    t0 = time.time()
    world = World(ns.chip, light=True)
    print(world.prepared(), *world.not_ran, sep="\n", flush=True)
    entries = sorted(sweep_entries(world).items())
    controls = sorted(world.controls().items())
    print(f"{len(entries)} methods, {len(controls)} controls, {time.time() - t0:.0f} s", flush=True)
    world.checkpoint()

    def collect(regs, rec, entry, form):
        doubt = ""  # accesses after an invented read are marked with "?"
        for kind, off, _v, source, _s, chain in rec["access"]:
            doubt = "?" if source == "INVENTED" else doubt
            if 0x700000 <= off < 0x800000 or off >= BAR0_SIZE:  # the window into video memory holds data, not registers
                continue
            row = regs.setdefault(f"{off:06x}", {})
            key = f"{kind} {chain[0] if chain else '?'} {entry}"
            if key not in row or row[key].endswith("?") and not doubt:
                row[key] = form + doubt

    def share(number):  # a forked copy of the world runs every WORKERS-th entry
        regs, done = {}, collections.Counter()
        for symbol, child in entries[number::WORKERS]:
            complete = False
            for form in SWEEP_FORMS:
                if form == "buf" and complete:
                    break
                rec = world.call(symbol, ([child] if child == "gpu" else ["gpu", child]) + [form] * 4, timeout=2.0)
                world.rewind()
                complete |= rec["ok"]
                collect(regs, rec, symbol, form)
            done["complete" if complete else "stopped"] += 1
        for control, (size, _handler) in controls[number::WORKERS]:
            complete = False
            for form in CONTROL_FORMS:
                rec = world.control(control, [form] if size else [], timeout=2.0)
                world.rewind()
                complete |= rec["ok"]
                collect(regs, rec, rec["symbol"], form)
            done["controls complete" if complete else "controls stopped"] += 1
        return regs, done
    global _share
    _share = share
    regs, done = {}, collections.Counter()
    for rec in world.prepare_records:
        collect(regs, rec, rec["symbol"], "init")
    with multiprocessing.get_context("fork").Pool(WORKERS) as pool:
        for part, count in pool.imap_unordered(_run_share, range(WORKERS)):
            done += count
            for reg, row in part.items():
                regs.setdefault(reg, {}).update(row)
    objects = {**{r["symbol"]: r["args"][1] for r in world.prepare_records}, **dict(entries)}
    used = {key.split()[2] for row in regs.values() for key in row}
    data = {"about": label(world), "world": world.prepared(), "forms": SWEEP_FORMS, "counts": {"methods": len(entries),
            "controls": len(controls), **done}, "objects": {s: objects[s] for s in sorted(used) if s in objects},
            "registers": {r: sorted(f"{k} {v}" for k, v in row.items()) for r, row in sorted(regs.items())}}
    out = Path(ns.out or index_path(ns.chip))
    out.write_text(json.dumps(data, separators=(",", ":")).replace('],"', '],\n"') + "\n")
    print(f"{len(regs)} registers, {dict(done)}, {time.time() - t0:.0f} s, {out}")
    return 0


def _run_share(number):
    return _share(number)


def cmd_who(ns):
    path = index_path(ns.chip)
    if not path.is_file():
        raise Missing(f"no register index for {ns.chip}: {path}. Build it with `nvx-exec sweep --chip {ns.chip}`")
    data = json.loads(path.read_text())
    if ns.verbose:
        print(data["about"] + "\n" + data["world"] + "\nmethods were called with arguments 3 to 6 all set to " + ", ".join(data["forms"]))
    c = data["counts"]
    print(f"[E] executed offline, not hardware: {ns.chip}; {c['methods']} methods, {c['controls']} RM controls and the engine initialisers "
          f"touched {len(data['registers'])} registers. Not listed = not reached in this sweep; it proves nothing")
    for text in ns.registers:
        low, _, high = text.partition("-")
        low = int(low, 16)
        high = int(high, 16) if high else low
        rows = [(int(r, 16), v) for r, v in data["registers"].items() if low <= int(r, 16) <= high]
        if not rows:
            print(f"{text}: not touched in this sweep. Next: vbios-lab stock_register_refs, then "
                  "`nvx-exec run` on the candidate")
        for reg, found in rows[:ns.max]:
            groups = {}
            for row in found:
                kind, who, entry, form = row.split(" ", 3)
                groups.setdefault((kind, who), []).append((entry, form))
            print(f"{reg:06x}:")
            order = sorted(groups.items(), key=lambda g: (g[0][0] != "W", all(f.endswith("?") for _, f in g[1])))
            for (kind, who), entries in order[:ns.max]:
                direct = next((e for e in entries if e[0] == who), None)
                best = direct or min(entries, key=lambda e: e[1].endswith("?"))
                obj = data["objects"].get(best[0], "gpu")
                form = best[1].rstrip("?")
                if form == "init":
                    line = f"  {kind} {who}  seen in: initialiser {best[0]} of {obj}"
                elif best[0].startswith("0x"):
                    line = f"  {kind} {who}  seen with: run {best[0]}" + ("" if form == "buf" else f" {form}")
                else:
                    line = f"  {kind} {who}  seen with: run {best[0]} " + ("gpu" if obj == "gpu" else f"gpu {obj}") + f" {form}" * 4
                if len(entries) > 1:
                    others = [e for e, f in sorted(entries, key=lambda e: e[1].endswith("?")) if e != best[0]]
                    line += "  (also reached from " + ", ".join(others[:3]) + (f", +{len(others) - 3}" if others[3:] else "") + ")"
                print(line + ("  [only after an invented read]" if all(f.endswith("?") for _, f in entries) else ""))
            if len(order) > ns.max:
                print(f"  ... {len(order) - ns.max} more (--max)")
        if len(rows) > ns.max:
            print(f"... {len(rows) - ns.max} more registers in {text} (--max)")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # --driver first: the table of its version gives the choices of other options.
    early = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    early.add_argument("--driver", choices=sorted(nvx_profile.PROFILES), default=nvx_profile.DEFAULT)
    chosen, rest = early.parse_known_args(argv)
    use_driver(chosen.driver)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=f"--driver {{{','.join(sorted(nvx_profile.PROFILES))}}}: the driver version "
                                        f"(default {nvx_profile.DEFAULT}; nvx_profile.py)")
    sub = ap.add_subparsers(dest="command", required=True)
    who = sub.add_parser("who", help="which stock functions touched a register")
    run = sub.add_parser("run", help="execute one stock function")
    run.add_argument("symbol")
    run.add_argument("args", nargs="*")
    run.add_argument("--before", action="append", default=[], metavar="'SYM ARG...'")
    run.add_argument("--perturb", action="append", default=[], metavar="REG=VALUE", help="REG is hexadecimal")
    run.add_argument("--diff", action="store_true")
    run.add_argument("--latch", action="store_true", help="a register that this run wrote reads back the written value")
    for p in (run, who):
        p.add_argument("--verbose", action="store_true", help="the full description of the world and evidence")
    run.add_argument("--stage", choices=["attach", *(n for n, _ in STAGES)], default="load", help="how far stock\'s own initialisation runs first (default load)")
    run.add_argument("--max", type=int, default=40, help="lines for each part of the reply (default 40)")
    run.add_argument("--timeout", type=float, default=20.0, help="seconds for each call (default 20)")
    run.add_argument("--record", help="file for the full record")
    who.add_argument("registers", nargs="+", metavar="REG[-REG]", help="hexadecimal BAR0 offset")
    who.add_argument("--max", type=int, default=12)
    sweep = sub.add_parser("sweep", help="rebuild the index of `who` (a few minutes, 8 processes)")
    sweep.add_argument("--out", help="another file for the index")
    check = sub.add_parser("check")
    check.add_argument("--world", action="store_true", help="also build the world and list each initialiser that failed")
    mclk = sub.add_parser("mclk", help="build the stock memory-clock switch script")
    mclk.add_argument("khz", type=int)
    mclk.add_argument("--trained", action="store_true", help="set the flags that stock sets when it loads the training patterns")
    mclk.add_argument("--timeout", type=float, default=30.0)
    writes = sub.add_parser("writes", help="who writes this register in stock's graphics start, when and with what value (recorded; runs nothing)")
    writes.add_argument("what", nargs="+", help="register or range (0x419cc0, 0x419c00-0x419cff), stock function, or position (339, 330-345)")
    writes.add_argument("--chip", default="GM107")
    writes.add_argument("--around", type=int, default=0, metavar="N", help="also the N writes before and after")
    writes.add_argument("--limit", type=int, default=60)
    py = sub.add_parser("py", help="run a Python file in the world")
    py.add_argument("file")
    py.add_argument("args", nargs="*")
    py.add_argument("--stage", choices=["attach", *(n for n, _ in STAGES)], default="load", help="how far stock\'s own initialisation runs first (default load)")
    serve = sub.add_parser("serve", help="keep a world ready for --on NAME")
    serve.add_argument("name")
    serve.add_argument("--stop", action="store_true")
    serve.add_argument("--idle", type=float, default=30, help="minutes without a request before it stops (default 30)")
    objects = sub.add_parser("objects", help="the objects of the offline GPU, and those that stock deleted during its start")
    objects.add_argument("--stage", choices=["attach", *(n for n, _ in STAGES)], default="load", help="how far stock\'s own initialisation runs first (default load)")
    for p in (serve, run, py, check, objects):
        p.add_argument("--patience", type=float, metavar="SECONDS", help="limit for each initialiser that runs alone after a failed stage "
                       "(default 8, with --chip GP10x 128). A V100 needs 128: MemoryManager, Graphics and KernelBif have long loops")
    vector = sub.add_parser("vector", help="a register-value vector for a test, from two runs")
    vector.add_argument("symbol")
    vector.add_argument("args", nargs="*")
    vector.add_argument("--chip", type=str.upper, choices=("GM107", "GV100"), action="append",
                        help="repeat for several chips")
    vector.add_argument("--rust", action="store_true", help="print the constants of a test")
    vector.add_argument("--allow-error", action="store_true", help="offer a vector whose call returned an error")
    vector.add_argument("--seed", type=int, default=0, help="another value set (default 0)")
    vector.add_argument("--keep", action="append", default=[], metavar="REG", help="keep a register at its trace value")
    vector.add_argument("--set", action="append", default=[], metavar="REG=VALUE", help="give a register this value")
    vector.add_argument("--stage", choices=["attach", *(n for n, _ in STAGES)], default="load", help="how far stock\'s own initialisation runs first (default load)")
    vector.add_argument("--timeout", type=float, default=20.0, help="seconds for each call (default 20)")
    vector.add_argument("--trace", help="mmiotrace of another board")
    vector.add_argument("--rom", help="VBIOS of that board; without --trace as in `run`")
    vector.add_argument("--at", type=float, metavar="SECONDS", help="register values just before this time in the trace")
    for p in (run, who, sweep, objects, check, mclk, py, serve):
        p.add_argument("--chip", type=str.upper, choices=("GM107", "GV100") if p in (who, sweep) else ("GM107", "GV100", *PASCAL),
                       default="GM107")
    for p in (run, objects, check, mclk, py, serve):
        p.add_argument("--trace", help="trace of another board: an mmiotrace, or our compact form (r OFFSET VALUE) after a PCIDEV line; plain, .gz or .xz")
        p.add_argument("--rom", help="VBIOS of that board. Without --trace: this VBIOS on the registers of the recorded GM107; the reply is labelled MIXED")
    for p in (run, objects, check, mclk, py, serve, vector):
        p.add_argument("--assume", action="append", default=[], metavar="REG=VALUE", help="a register that the trace does not have, or the memory strap 0x10ebb0 of a Pascal card")
    for p in (run, objects, check, mclk, py, serve):
        p.add_argument("--card", type=card_ids, metavar="DEVICE[:SUBSYSTEM]", help="other PCI ids for the traced card")
    for p in (run, mclk, py):
        p.add_argument("--at", type=float, metavar="SECONDS", help="register values just before this time in the trace")
        p.add_argument("--on", metavar="NAME", help="use the world that `serve NAME` keeps ready")
    for p in (run, py):
        p.add_argument("--falcon", choices=("pmu", "sec2"), help="pmu: run the PMU's own firmware for the requests of the driver (GP102 to GP108; needs a world from "
                       "before the PMU's start: --stage init). Each answer is labelled firmware, modelled or recorded; an access without a value stops. "
                       "sec2: run what the driver loads into SEC2 for the ACR, up to the secure code, where it must stop. See nvx_live.py")
        p.add_argument("--falcon-set", action="append", default=[], metavar="REG=VALUE|FILE", help="a register that only the firmware reads and no input has, set by hand")
        p.add_argument("--falcon-model", action="append", default=[], metavar="UNIT,...", help="give the requests of these units (hexadecimal) a modelled 'done, no error' and do not run their handler")
    for p in (run, mclk):
        p.add_argument("--blame", action="store_true", help="name the callee that failed first")
    if rest[:1] == ["--chip"]:  # also accepted before the command
        rest = rest[2:] + rest[:2]
    ns = ap.parse_args(rest)
    ns.argv = list(argv)
    try:
        if START == "entries" and ns.command not in ("run", "py", "check", "objects", "serve"):
            raise Missing(f"`{ns.command}` needs names of functions that only the row of {nvx_profile.DEFAULT} has")
        if ns.command == "who":
            return cmd_who(ns)
        if ns.command == "serve" and ns.stop:
            return ask(ns.name, ["stop"])
        if _warm and (ns.trace or ns.rom or ns.assume or getattr(ns, "card", None) or getattr(ns, "stage", "load") != "load"):
            raise Missing("--trace, --rom and --stage belong to `serve`, not to a request with --on")
        if getattr(ns, "on", None) and not _warm:
            return ask(ns.on, argv)
        if _warm:
            return {"run": cmd_run, "mclk": cmd_mclk, "py": cmd_py}[ns.command](ns)
        rows = check_files((ns.chip if isinstance(ns.chip, list) else [ns.chip])[0])
        python = find_python()
        if python != sys.executable:
            os.execv(python, [python, "-I", str(Path(__file__).resolve()), *argv])
        if ns.command == "check":
            print("\n".join([f"python: {python}"] + [f"{w}: {p}" for w, p, _ in rows] + [f"upstream revision: {revision()}"]))
            if not ns.world:
                trace, rom, assume, plan = ns.trace, ns.rom, pairs(ns.assume), None
                if ns.chip in PASCAL and not trace:
                    trace, rom, plan = pascal_start(ns.chip, rom)
                    assume = pascal_assume(plan, assume)
                path = cache_path(ns.chip, "load", trace, rom, ns.patience or (PASCAL_PATIENCE if plan else PATIENCE), assume, ns.card, plan)
                print("world cache: " + ("off" if not path else f"{path} " + (
                    "is there: the next command loads it" if path.is_file() else "is not there: the next command builds it")))
                return 0
            world = World(ns.chip, trace=ns.trace, rom=ns.rom, assume=pairs(ns.assume), patience=ns.patience, card=ns.card)
            print(label(world), "world " + world.origin, world.prepared(), *world.not_ran, sep="\n")
            return 0
        if ns.command == "objects":
            world = World(ns.chip, stage=ns.stage, trace=ns.trace, rom=ns.rom, assume=pairs(ns.assume), patience=ns.patience, card=ns.card)
            print(label(world) + "\nworld " + world.origin)
            if gone := [n for n in world.attached if n not in world.objects]:
                print("deleted by stock during its start: " + ", ".join(gone))
            print("\n".join(f"{n}  {p:#x}" + ("" if world.extent(p) else "  (outside the heap)") for n, p in world.objects.items()))
            return 0
        return {"run": cmd_run, "sweep": cmd_sweep, "mclk": cmd_mclk, "py": cmd_py, "writes": cmd_writes, "serve": cmd_serve,
                "vector": cmd_vector}[ns.command](ns)
    except Missing as error:
        print(f"nvx-exec: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
