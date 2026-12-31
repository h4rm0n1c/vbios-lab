#!/usr/bin/env python3
"""Run chosen functions of a stock PMU/SEC2 LS image offline, from a state that the caller gives.

    python3 -m vbioslab falcon-call --chip GV100 --image 0x114f6f8 --call 0x1a821,r10=3,r11=0,r12=5,r13=0
    ... --w32 ADDR=VALUE --mem ADDR=HEXBYTES       DMEM the run may read (little-endian), as if set before the calls
    ... --io PORT=VALUE[,VALUE..] --bar0 REG=VALUE  replies to I/O and register reads, in order
    ... --stub ADDR[=VALUE]                         return at once from a function (r10 = VALUE), for OS services
    ... --until ADDR                                stop with success when this PC is reached

The PMU images of GM107 to GV100 and two SEC2 images fit (table: pmu_images.py). Without --image: the PMU image of the chip.
Each port of the PMU in the reply carries the BAR0 register behind it, None where no source gives it.

Addresses are IMEM (payload - app_start_offset). Several --call run in order on the same DMEM. Code address prefixes:
a plain number is IMEM, p:0x... is a payload offset.

[E] offline execution by falcon_exec: an interpreter's answer for the state given, never hardware behaviour. Library
and command only; the MCP server does not load it. What the run assumed is in the reply: every value read from the
image's initial DMEM (the running firmware may have changed it), every input used, every stub. A register or a memory
byte that nobody set stops the run; it is not read as zero.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import firmware  # noqa: E402
import ls_layout  # noqa: E402
from falcon_exec import Falcon, Stop  # noqa: E402

DMEM_SIZE = 0x400000                    # flat view of the DMEM virtual space; overlays lie at their link address
STACK_TOP = 0x3ff000
STACK_LOW = 0x3f0000
RETURN_TO = 0xfffffe                    # no code there: reaching it is the return of the called function
MAX_STEPS = 200000
LIST_LIMIT = 48
CLOBBERED = (9, *range(10, 16))         # not saved by mpush/mpopret users: unknown after a stubbed call

# What supports the interpreter's meaning of an instruction. DOCUMENTED: envytools docs/hw/falcon (*.rst) defines it.
# ARITHMETIC_CHECK: used by the firmware's own 64-bit multiply, divide and shift, whose results equal Python's
# (tests/test_falcon_call.py). Anything else that a run executes is listed in the reply.
DOCUMENTED = frozenset("""add adc sub sbb shl shr sar shlc shrc not neg mov hswap sethi clear setf cmp cmpu cmps mulu muls
    sext extr extrs ins and or xor xbit bset bclr btgl div mod ld st push pop bra call ret exit iord iowr iowrs iords
    sleep""".split())
ARITHMETIC_CHECK = frozenset("""lcall lbra mpush mpopret mpopaddret bra-compare""".split())


READS_FLAGS = re.compile(r"(adc|sbb|shlc|shrc|sleep) |bra [a-z$]\S*( \S+)? 0x|xbit \$r\d+ \$flags|mov \$r\d+ \$flags|"
                         r"(bset|bclr|btgl) \$flags")
SETS_FLAGS = re.compile(r"(add|adc|sub|sbb|shl|shr|sar|shlc|shrc|not|neg|hswap|cmp|cmpu|cmps|sext|extrs?|and|or|xor|xbit|"
                        r"setf) |mov \$flags ")


def number(text):
    return int(text, 0)


def mnemonic(asm):
    if re.match(r"bra b(8|16|32) ", asm):
        return "bra-compare"            # fuc5/fuc6 compare and branch in one instruction
    return asm.split()[0]


class CallFalcon(Falcon):
    """Falcon with declared inputs only: undefined registers stop, and each assumed value is recorded."""

    def __init__(self, rows, image_dmem, *, stubs=None, until=(), bar0=None, **kwargs):
        super().__init__(rows, dmem_size=DMEM_SIZE, **kwargs)
        self.dmem[:len(image_dmem)] = image_dmem
        self.known[:len(image_dmem)] = b"\1" * len(image_dmem)
        self.pristine = bytearray(b"\1" * len(image_dmem))      # image-initial, not written since
        self.initial_reads, self.bar0_log, self.stub_log = {}, [], []
        self.bar0 = {k: list(v) for k, v in (bar0 or {}).items()}
        self.stubs, self.until = dict(stubs or {}), set(until)
        self.undefined = set(range(16))
        self.flags_set = False
        self.outcome = None
        self.used = {}

    def supply(self, addr, data):
        if addr < 0 or addr + len(data) > STACK_LOW:
            raise ValueError(f"DMEM input 0x{addr:x} is outside 0..0x{STACK_LOW:x}")
        self.dmem[addr:addr + len(data)] = data
        self.known[addr:addr + len(data)] = b"\1" * len(data)
        if addr < len(self.pristine):
            end = min(addr + len(data), len(self.pristine))
            self.pristine[addr:end] = bytes(end - addr)

    def read(self, addr, width, pc):
        if addr >= 0x10000000:
            reg = addr & 0xffffff
            if addr >> 24 != 0x14 or width != 32:
                raise Stop(f"external address D[0x{addr:x}] read{width} at 0x{pc:x} is not modelled")
            if not self.bar0.get(reg):
                raise Stop(f"register read 0x{reg:06x} at 0x{pc:x} has no value; give --bar0 0x{reg:x}=VALUE")
            value = self.bar0[reg].pop(0)
            self.bar0_log.append({"pc": pc, "op": "R", "register": reg, "value": value})
            return value
        value = super().read(addr, width, pc)
        if any(self.pristine[addr:addr + width // 8]):
            self.initial_reads.setdefault((addr, width), (value, pc))
        return value

    def write(self, addr, width, value, pc):
        if addr >= 0x10000000:
            if addr >> 24 != 0x14 or width != 32:
                raise Stop(f"external address D[0x{addr:x}] write{width} at 0x{pc:x} is not modelled")
            self.bar0_log.append({"pc": pc, "op": "W", "register": addr & 0xffffff, "value": value & 0xffffffff})
            return
        super().write(addr, width, value, pc)
        if addr < len(self.pristine):
            end = min(addr + width // 8, len(self.pristine))
            self.pristine[addr:end] = bytes(end - addr)

    def _translate(self, pc):
        # Every page is mapped once at its link address, and xcld stops: skip the search through all pages.
        return (pc >> 8, None) if pc >> 8 in self.code_tlb else super()._translate(pc)

    def _registers(self, asm):
        """(registers read, register written, whether the write is complete) of one instruction."""
        op, names = asm.split()[0], [int(n) for n in re.findall(r"\$r(\d+)", asm)]
        if not names or op.startswith("mp"):
            return [], None, True
        if op in ("st", "cmp", "cmpu", "cmps", "bra", "call", "push", "setf", "iowr", "iowrs", "xcld", "xdld", "xdst",
                  "itlb") or re.match(r"mov \$(?!r\d)", asm) or re.match(r"(add|bset|bclr|btgl) \$(sp|flags)", asm):
            return names, None, True
        sized = re.match(r"\w+ b(8|16) ", asm) and op != "ld"
        one_operand = len(names) == 1 and not re.search(r"\s-?0x[0-9a-f]+$|\$(sp|flags|p\d)", asm)
        same = op in ("sethi", "bset", "bclr", "btgl", "ins") or op not in ("mov", "ld", "clear", "pop") and (
            one_operand or len(re.findall(r"\$r\d+|\s-?0x[0-9a-f]+", asm)) == 2 and op not in (
                "extr", "extrs", "not", "neg", "hswap", "xbit", "ptlb", "vtlb", "iord", "iords"))
        return names[1:] + names[:1] * bool(same), names[0], not sized

    def _step(self, pc, asm):
        if pc in self.until:
            self.outcome = "reached"
            raise Stop(f"reached 0x{pc:x}")
        if pc in self.stubs:
            value = self.stubs[pc]
            self.stub_log.append({"function": pc, "r10_r15": [None if r in self.undefined else self.regs[r]
                                                              for r in range(10, 16)], "returned": value})
            self._return(pc)
            self.undefined |= set(CLOBBERED)
            self.flags_set = False
            if value is not None:
                self.regs[10] = value & 0xffffffff
                self.undefined.discard(10)
            return
        self.used.setdefault(mnemonic(asm), pc)
        if asm == "exit":
            self.outcome = "firmware_exit"
            raise Stop(f"the firmware executed exit at 0x{pc:x}: it stops itself here")
        reads, written, complete = self._registers(asm)
        missing = [r for r in reads if r in self.undefined]
        if missing:
            raise Stop(f"$r{missing[0]} is read at 0x{pc:x} ({asm}) but nothing has set it")
        if not self.flags_set and not re.match(r"bra b(8|16|32) ", asm) and READS_FLAGS.match(asm) \
                and "$flags p" not in asm:
            raise Stop(f"the flags are read at 0x{pc:x} ({asm}) but no instruction has set them")
        self.flags_set = self.flags_set or bool(SETS_FLAGS.match(asm))
        multiple = re.match(r"mp(ush|op)\w* \$r(\d+)", asm)
        slots = {}
        if multiple and multiple[1] == "op":
            for reg in range(int(multiple[2]) + 1):
                at = self.sp + 4 * (int(multiple[2]) - reg)     # $r0 is at the highest address
                slots[reg] = all(self.known[at:at + 4])
                self.known[at:at + 4] = b"\1" * 4       # an undefined register saved by mpush comes back undefined
        super()._step(pc, asm)
        if multiple and multiple[1] == "ush":
            for reg in range(int(multiple[2]) + 1):
                if reg in self.undefined:
                    at = self.sp + 4 * (int(multiple[2]) - reg)
                    self.known[at:at + 4] = bytes(4)
        for reg, known in slots.items():
            (self.undefined.discard if known else self.undefined.add)(reg)
        if written is not None and (complete or written not in self.undefined):
            self.undefined.discard(written)
        elif written is not None:
            self.undefined.discard(written)
            self.regs[written] &= 0xffff if " b16 " in asm else 0xff
            self.trace.setdefault("upper_bits", []).append(f"$r{written} at 0x{pc:x}")


def load(chip, image):
    """Decoded code, initial DMEM and identity of one stock LS image."""
    rows = firmware._stock_records(chip)
    hits = [r for r in rows if image.lower() in (r.get("name", "").lower(), r.get("descriptor", "").lower())]
    if len(hits) != 1:
        raise ValueError(f"image selector {image!r} matched {len(hits)} stock descriptors")
    row = hits[0]
    space = firmware._ls_address_space(row, rows)
    if space["status"] == "unknown":
        raise ValueError("only the stock PMU and SEC2 LS images have a known IMEM and DMEM layout")
    key = firmware.LS_IMAGE_LAYOUT[(row["chip"], row["descriptor"].lower())]
    layout = next(r for r in rows if r["descriptor"].lower() == key)
    fields = ls_layout.decode(layout["_data"], firmware.LS_LAYOUT_DESCRIPTORS[key])["fields"]
    app, data_at = fields["app_start_offset"], fields["app_resident_data_offset"]
    code = row["_data"][app:app + data_at]
    isa = "fuc6" if row["chip"] == "GV100" else "fuc5"
    return {"rows": firmware._parse_falcon_listing(firmware._envydis(isa, code, 0, len(code))),
            "dmem": row["_data"][app + data_at:app + fields["app_size"]], "app": app,
            "resident_data": fields["app_resident_data_size"],
            "identity": {"chip": row["chip"], "image": row["descriptor"], "name": row.get("name"),
                         "sha256": row["sha256"], "isa": isa, "address_unit": f"IMEM = payload - 0x{app:x}"}}


def code_address(text, app):
    return number(text[2:]) - app if text.startswith("p:") else number(text)


def _limited(rows):
    return rows if len(rows) <= LIST_LIMIT else rows[:LIST_LIMIT] + [f"{len(rows) - LIST_LIMIT} more not shown"]


def run(loaded, calls, *, memory=(), io=None, bar0=None, stubs=None, until=(), steps=20000):
    """Run calls [(address, {register: value})] in order on one DMEM state. Returns one reply dict."""
    if not calls:
        raise ValueError("give at least one call")
    if not 1 <= steps <= MAX_STEPS:
        raise ValueError(f"steps must be 1..{MAX_STEPS}")
    code = {x["pc"] for x in loaded["rows"]}
    for address in [c[0] for c in calls] + list(stubs or {}) + list(until):
        if address not in code:
            raise ValueError(f"0x{address:x} is not an instruction address of this image")
    cpu = CallFalcon(loaded["rows"], loaded["dmem"], stubs=stubs, until=until, bar0=bar0, io=io)
    for addr, data in memory:
        cpu.supply(addr, data)
    before = bytes(cpu.dmem[:STACK_LOW])
    known = bytes(cpu.known[:STACK_LOW])
    results = []
    for address, registers in calls:
        left = steps - len(cpu.trace["pcs"])
        cpu.outcome, cpu.undefined, cpu.flags_set = None, set(range(16)) - set(registers), False
        for reg, value in registers.items():
            cpu.regs[reg] = value & 0xffffffff
        cpu.sp, cpu.stack, cpu.call_frames = STACK_TOP, [], []
        Falcon.write(cpu, cpu.sp - 4, 32, RETURN_TO, address)
        cpu.sp -= 4
        first = len(cpu.trace["calls"])
        done = cpu.run(start=address, budget=max(left, 0))
        outcome = "returned" if cpu.pc == RETURN_TO else cpu.outcome or (
            "step_limit" if done["reason"] == "step budget" else "stopped")
        row = {"call": f"0x{address:x}", "registers": {f"r{r}": f"0x{v:x}" for r, v in sorted(registers.items())},
               "outcome": outcome}
        if outcome == "returned":
            row["r10"], row["r11"] = (None if r in cpu.undefined else f"0x{cpu.regs[r]:x}" for r in (10, 11))
        else:
            row["reason"] = done["reason"]
            row["pc"] = f"0x{cpu.trace['pcs'][-1]:x}" if cpu.trace["pcs"] else None
            row["call_path"] = [f"0x{x['call_pc']:x}" for x in cpu.call_frames]
            if outcome == "reached":
                row["state"] = {f"r{r}": f"0x{cpu.regs[r]:x}" for r in range(16) if r not in cpu.undefined}
        row["calls_made"] = _limited([f"0x{x['pc']:x}->0x{x['target']:x}" for x in cpu.trace["calls"][first:]])
        results.append(row)
        if outcome != "returned":
            break
    changed = []
    for at in sorted({x["address"] & ~3 for x in cpu.trace["dmem"] if x["op"] == "W" and x["address"] < STACK_LOW}):
        new = bytes(cpu.dmem[at:at + 4])
        if new != before[at:at + 4] or known[at:at + 4] != bytes(cpu.known[at:at + 4]):
            shown = "".join("%02x" % b if k else "??" for b, k in zip(new, cpu.known[at:at + 4]))
            changed.append(f"D[0x{at:x}] bytes {shown}")
    unsupported = {op: f"0x{pc:x}" for op, pc in cpu.used.items() if op not in DOCUMENTED | ARITHMETIC_CHECK}
    if loaded["identity"].get("image", "").lower() in firmware.pmu_images.IMAGES:
        for x in cpu.trace["io"]:
            x["register"] = firmware.pmu_images.register(x["port"], loaded["identity"]["chip"])["register"]
    assumptions = {
        "initial_dmem": _limited([f"D[0x{a:x}] {w // 8} byte(s) = 0x{v:x}, read at 0x{pc:x}"
                                  for (a, w), (v, pc) in cpu.initial_reads.items()]),
        "stubs": _limited(cpu.stub_log), "upper_bits_zero": _limited(cpu.trace.get("upper_bits", [])),
        "io": _limited(cpu.trace["io"]), "bar0": _limited(cpu.bar0_log),
        "always": "code overlays are present at their link address; no interrupt, no scheduler, no other task; "
                  "initial_dmem is the image's data, which the running firmware may have changed"}
    return {"evidence": "[E] offline execution: an interpreter's result for the inputs given, not hardware behaviour",
            "image": loaded["identity"], "complete": len(results) == len(calls) and results[-1]["outcome"] in
            ("returned", "reached"), "results": results, "steps": len(cpu.trace["pcs"]),
            "dmem_changed": _limited(changed), "assumptions": assumptions,
            "instructions_without_a_semantic_check": unsupported}


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m vbioslab falcon-call", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--chip", required=True)
    p.add_argument("--image", help="stock descriptor, e.g. 0x114f6f8 (GV100 PMU); default: the PMU image of the chip")
    p.add_argument("--call", action="append", required=True, metavar="ADDR[,rN=VALUE...]")
    for name in ("w32", "mem", "io", "bar0", "stub", "until"):
        p.add_argument("--" + name, action="append", default=[])
    p.add_argument("--steps", type=number, default=20000)
    a = p.parse_args(argv)

    def pair(text):
        key, sep, value = text.partition("=")
        if not sep or not value:
            raise ValueError(f"{text!r}: write KEY=VALUE")
        return key, value

    loaded = load(a.chip, a.image or firmware.pmu_images.image_of(a.chip))
    calls = []
    for text in a.call:
        at, *regs = text.split(",")
        values = {}
        for key, value in map(pair, regs):
            if not re.fullmatch(r"r(\d|1[0-5])", key):
                raise ValueError(f"unknown register {key!r}")
            values[int(key[1:])] = number(value)
        calls.append((code_address(at, loaded["app"]), values))
    memory = [(number(k), (number(v) & 0xffffffff).to_bytes(4, "little")) for k, v in map(pair, a.w32)]
    memory += [(number(k), bytes.fromhex(v)) for k, v in map(pair, a.mem)]

    def replies(items):
        return {number(k): [number(x) for x in v.split(",")] for k, v in map(pair, items)}

    stubs = {code_address(k, loaded["app"]): number(v) if v else None for k, _, v in (s.partition("=") for s in a.stub)}
    reply = run(loaded, calls, memory=memory, io=replies(a.io), bar0=replies(a.bar0), stubs=stubs,
                until=[code_address(x, loaded["app"]) for x in a.until], steps=a.steps)
    print(json.dumps(reply, indent=1))
    return 0 if reply["complete"] else 3


if __name__ == "__main__":
    sys.exit(main())
