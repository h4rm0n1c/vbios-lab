#!/usr/bin/env python3
"""nvx-pmureq: the request layout of a PMU command, observed in the firmware's own handler.

    nvx-pmureq layout UNIT/FUNCTION [--request HEX] [--size N] [--set OFF.WIDTH=VALUE]   run one request and report the fields
    nvx-pmureq layout ... --explore            also try the values around each constant that a request byte is compared with
    nvx-pmureq layout ... --surface FILE       what stock wrote to the PMU surface, as JSON (format: function host_surface); else zeros
    nvx-pmureq replay FILE [--only LIST | --skip LIST]   run a list of host commands in order on one PMU state
    --trace FILE    register values from a stock mmiotrace; the PMU's own start runs first (without it registers read as 0)
  --bar0 REG=VALUE    one register, for example a fuse that the trace does not have (REG in hex)
  --io PORT=VALUE     the same for an I/O port of the PMU
  --watch ADDR    report each write to this DMEM word      --json    the whole record

How: the request goes through the firmware's queue dispatcher and the unit's dispatcher in the Falcon model of vbios-lab. Each
byte of the request, of the queue header and of the surface carries its origin through registers and DMEM. So the report shows
which request bytes the code reads, what it compares them with, which reach a DMA length or offset, a pointer or a DMEM word,
and what the handler writes back.

[E]: an interpreter's answer, never hardware behaviour. A path that no run took is not in the report: "not read" means not read
in these runs. Replaced by a model (listed with --json): DMA, locks, page loading. Memory comes from the firmware's own heaps.
Time: PTIMER runs with the instructions (`cycles`), at the clock that the driver gives the firmware. It is the least time, not a card's: see UNTIMED.
The addresses that a firmware image needs are in data/pmu-IMAGE.json.

--request holds the request bytes from byte 0 (element byte 0x14); the unit, the function and byte 4 = 0x1b are put in for you.

Two images: GP102 to GP108 (data/pmu-0x114f698.json) and GV100 (data/pmu-0x114f6f8.json, --image 0x114f6f8); another image needs its own profile. A missing register reads 0 and is
listed. How a run ended is told for each kind of end; for a run that did not return, only the number of such runs.
"""
import argparse
import copy
import functools
import gzip
import json
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.append(str(HERE))
import nvx_where                              # noqa: E402
MODEL = nvx_where.VBIOSLAB / "vbioslab"
sys.path.append(str(MODEL))
import falcon_call as fc                      # noqa: E402
from falcon_exec import Falcon, Stop          # noqa: E402

HEADER = 0x14                                 # the queue header of an element; the request starts here
ITEM = 0x20000                                # DMEM of the model that the image does not use
SYMBOL = {"add": "+", "sub": "-", "shl": "<<", "shr": ">>", "and": "&", "or": "|", "xor": "^", "mulu": "*", "muls": "*"}
STEPS = 3000000


# Time that no public source gives. It counts as nothing (a register access as one instruction), so a time of the model is a lower limit.
UNTIMED = ["a register access outside the PMU takes 1 cycle: its real time has no public source",
           "DMA, page loading, the RTOS functions and other tasks take no time (they do not run)",
           "push and pop of several registers cost 1 cycle for each, long call and jump as the short ones: envytools does not give them"]


@functools.lru_cache(maxsize=1 << 16)
def cycles(asm):
    """(clock cycles if the next instruction runs, cycles if it goes elsewhere, before the 1 more for a target that is split over two
    words). envytools docs/hw/falcon: isa.rst (table of cycles), branch.rst, arith.rst (div). Where it gives a range, the low end."""
    op = asm.split()[0]
    if op in ("bra", "jmp", "lbra", "call", "lcall"):
        return 1 if op == "bra" else 4, 4
    if op in ("ret", "mpopret", "mpopaddret", "mpush", "mpop", "mpopadd"):
        registers = int(re.search(r"\$r(\d+)", asm)[1]) + 1 if op != "ret" else 0
        return registers, registers + 5
    return {"div": 30, "mod": 30, "iowrs": 9}.get(op, 1), 5         # goes elsewhere: a function that a rule answers ends as `ret` does


class Origin:
    """Where a value came from: text for people, sources (area, offset, width), and (source, k) if value = source + k."""
    __slots__ = ("text", "sources", "linear")

    def __init__(self, text, sources, linear=None):
        if len(text) >= 90:
            shown = sorted(sources)[:4] if len(sources) < 32 else []
            text = f"f({', '.join(map(name, shown))}{'' if len(sources) < 5 else f' and others, {len(sources)} in all'})"
        self.text, self.sources, self.linear = text, sources, linear


def name(source):
    area, offset, width = source
    return f"{area}[{offset:#x}].b{width}"


def direct(area, offset, width):
    source = (area, offset, width)
    return Origin(name(source), frozenset([source]), (source, 0))


class Pool(list):
    """An I/O port that always has a value."""
    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def pop(self, _i=0):
        return self.answer()

    def __len__(self):
        return 1

    def __iter__(self):
        return iter(())


class Ports(dict):
    """I/O ports: a port without a model reads as 0, and `missing` names it."""
    missing = set()

    def __contains__(self, port):
        return True

    def __missing__(self, port):
        self.missing.add(port)
        return 0


def profile(image):
    path = HERE / "data" / f"pmu-{image.lower()}.json"
    if not path.is_file():
        have = sorted(p.stem[4:] for p in (HERE / "data").glob("pmu-0x*.json"))
        raise SystemExit(f"no addresses for the image {image}; there is {', '.join(have)}. Add data/{path.name}")

    def numbers(x):
        if isinstance(x, dict):
            return {int(k, 16) if k.startswith("0x") else k: numbers(v) for k, v in x.items()}
        if isinstance(x, list):
            return [numbers(v) for v in x]
        return int(x, 16) if isinstance(x, str) and re.fullmatch(r"0x[0-9a-f]{1,8}", x) else x
    raw = json.loads(path.read_text())
    keep = {k: raw.pop(k) for k in ("image", "sha256", "about", "chip", "chips")}
    return {**numbers(raw), **keep}


class StartStop(SystemExit):
    """The start of the PMU did not reach its end."""
    def __init__(self, how):
        super().__init__("the start of the PMU did not reach its end")
        self.how = how


class Pmu(fc.CallFalcon):
    def __init__(self, loaded, prof, surface=None, watch=()):
        stubs = {a: v for a, (v, _why) in prof["stubs"].items()}
        super().__init__(loaded["rows"], loaded["dmem"], stubs=stubs)
        self.prof, self.surface, self.watch = prof, surface if surface is not None else {}, tuple(watch)
        self.origin = [None] * 16
        self.memory_origin = {}               # DMEM byte -> (Origin, index) or (area, offset): a raw byte of a source area
        self.follow = True                    # False: run without origins, several times faster (commands that only prepare)
        self.cycles, self.hz, self.booted, self.element, self.stacks = 0, prof["arguments"][0], False, None, []
        self.clear()
        self.ready, self.invented = set(), {}  # register that no input gave a value -> first reader
        self.io = Ports(self.io)
        self.ports()

    def ports(self):
        low, high = self.prof["io_timer"]
        self.io[low], self.io[high] = Pool(lambda: self.time() & 0xffffffff), Pool(lambda: self.time() >> 32)

    def time(self):
        """PTIMER: ns since the start of the PMU, in steps of 32 (envytools docs/hw/bus/ptimer.rst: bits 0-4 are always 0)."""
        return self.cycles * 10 ** 9 // self.hz & ~0x1f

    def clear(self):
        self.events, self.pending = [], None
        for rows in self.trace.values():
            rows.clear()

    def fork(self):
        """A copy of this PMU with its own memory: the code, which never changes, is shared."""
        new = copy.copy(self)
        for field in ("dmem", "known", "pristine"):
            setattr(new, field, bytearray(getattr(self, field)))
        new.io = Ports(self.io)
        for field in ("surface", "memory_origin", "stubs", "bar0", "invented", "initial_reads", "used", "flags"):
            setattr(new, field, dict(getattr(self, field)))
        for field in ("regs", "origin", "stub_log", "bar0_log", "predicates"):
            setattr(new, field, list(getattr(self, field)))
        new.trace = {k: [] for k in self.trace}
        new.undefined, new.ready = set(self.undefined), set(self.ready)
        new.events, new.pending, new.stack, new.call_frames = [], None, [], []
        new.ports()
        return new

    # memory: registers of the chip read as zero and are listed
    def read(self, addr, width, pc):
        if addr >> 24 in (0x14, 0x18):
            register = addr & 0xffffff
            if register not in self.bar0:
                self.invented.setdefault(register, pc)
            value = (self.bar0.get(register) or [0])[0]
            self.bar0_log.append({"pc": pc, "op": "R", "register": register, "value": value})
            return value
        return super().read(addr, width, pc)

    def write(self, addr, width, value, pc):
        if addr >> 24 in (0x14, 0x18):
            self.bar0_log.append({"pc": pc, "op": "W", "register": addr & 0xffffff, "value": value & 0xffffffff})
            self.bar0[addr & 0xffffff] = [value & 0xffffffff]
            return
        super().write(addr, width, value, pc)

    def event(self, kind, pc, **more):
        self.events.append({"kind": kind, "pc": pc, **more})

    def load_origin(self, addr, width):
        n = width // 8
        cells = [self.memory_origin.get(addr + i) for i in range(n)]
        if not any(cells):
            return None
        first = cells[0]
        if all(cells) and isinstance(first[0], str) and all(c == (first[0], first[1] + i) for i, c in enumerate(cells)):
            return direct(first[0], first[1], width)
        if all(cells) and not isinstance(first[0], str) and all(c[0] is first[0] and c[1] == i for i, c in enumerate(cells)):
            return first[0]
        sources = set()
        for cell in filter(None, cells):
            sources |= {(cell[0], cell[1], 8)} if isinstance(cell[0], str) else cell[0].sources
        return Origin("f(" + ", ".join(sorted(map(name, sources))[:4]) + ")", frozenset(sources))

    def store_origin(self, addr, width, origin):
        for i in range(width // 8):
            if origin is None:
                self.memory_origin.pop(addr + i, None)
            else:
                self.memory_origin[addr + i] = (origin, i)

    def in_element(self, addr):
        return self.element is not None and self.element[0] <= addr < self.element[0] + self.element[1]

    def transfer(self, pc):
        """The DMA primitive: (DMEM address, descriptor, surface offset, bytes, 1 = to DMEM)."""
        to, descriptor, offset, size, inward = self.regs[10], self.regs[11], self.regs[12], self.regs[13], self.regs[14] & 0xff
        self.event("dma", pc, dmem=to, descriptor=descriptor, offset=offset, size=size, inward=bool(inward), caller=self.caller(),
                   offset_origin=self.origin[12], size_origin=self.origin[13], into_request=self.in_element(to), from_nothing=0)
        if (to | offset | size) & 3:
            self.stubs[pc] = 0x3f
            return
        self.stubs[pc] = 0
        if not inward:
            self.deliver(descriptor, offset, bytes(self.dmem[to:to + size]), pc)
            return
        data, self.events[-1]["from_nothing"] = self.fetch(descriptor, offset, size, pc)
        self.dmem[to:to + size], self.known[to:to + size] = data, b"\1" * size
        if to < len(self.pristine):
            end = min(to + size, len(self.pristine))
            self.pristine[to:end] = bytes(end - to)
        for i in range(size if self.follow else 0):
            self.memory_origin[to + i] = ("surface", offset + i)

    def fetch(self, _descriptor, offset, size, _pc):
        """(bytes from the surface, how many of them nothing wrote). nvx_live.py reads the memory of a driver world instead."""
        cells = [self.surface.get(offset + i) for i in range(size)]
        return bytes(c or 0 for c in cells), cells.count(None)

    def deliver(self, _descriptor, offset, data, _pc):
        self.surface.update({offset + i: b for i, b in enumerate(data)})

    def caller(self):
        return [f["call_pc"] for f in self.call_frames[-4:]][::-1] or [0]

    def _step(self, pc, asm):
        after = pc + self._current_row_size
        self._model_step(pc, asm)
        if pc not in self.stubs:
            here, away = cycles(asm)
            if self.pc != after:
                here = away + (self.pc in self.rows and self.pc % 4 + self.rows[self.pc]["size"] > 4)
            self.cycles += here

    def _model_step(self, pc, asm):
        origin, regs = self.origin, self.regs
        if pc == self.prof["dma"]:
            self.transfer(pc)
        elif pc == self.prof["heap_pages"]:   # the allocator runs; the pages of a heap that is not resident are always there (heap 0 is resident)
            regs[2] = 0
        elif pc == self.prof["queue_send"]:
            self.event("queue", pc, handle=regs[10], item=bytes(self.dmem[regs[11]:regs[11] + regs[12]]))
            self.stubs[pc] = 0
        elif pc == self.prof.get("i2c"):      # one register of a device on the board (a power sensor); the I2C task is not in the model
            read, size, at = self.read(self.sp + 4, 8, pc), regs[14] & 0xff, regs[13]
            self.event("i2c", pc, device=(self.read(regs[10] + 6, 8, pc), self.read(regs[10] + 4, 16, pc)), register=regs[12],
                       read=bool(read), data=None if read else bytes(self.dmem[at:at + size]), size=size, caller=self.caller())
            self.stubs[pc] = 0x35 if read else 0          # a write is accepted; a read fails: the model has no sensor value
        if pc in self.stubs:
            super()._step(pc, asm)
            for r in fc.CLOBBERED:
                origin[r] = None
            return
        if not self.follow:
            mark = len(self.trace["dmem"])
            super()._step(pc, asm)
            for row in self.trace["dmem"][mark:] if self.watch and asm.startswith("st ") else ():
                if row["address"] & ~3 in self.watch:
                    self.event("watch", pc, address=row["address"], width=row["width"], value=row["value"], caller=self.caller(), origin=None)
            return
        op = asm.split()[0]
        names = [int(n) for n in re.findall(r"\$r(\d+)", asm)]
        held = [origin[n] for n in names]
        values = [regs[n] for n in names]
        mark, at_stack = len(self.trace["dmem"]), self.sp
        super()._step(pc, asm)
        if op == "mpush":
            for r in range(names[0] + 1):       # $r0 is at the highest address
                self.store_origin(self.sp + 4 * (names[0] - r), 32, origin[r])
        elif op.startswith("mpop"):
            for r in range(names[0] + 1):
                origin[r] = self.load_origin(at_stack + 4 * (names[0] - r), 32)
        elif op == "ld" and names:
            self.loaded(pc, asm, names, held, mark)
        elif op == "st":
            self.stored(pc, held, values, mark)
        elif op in ("cmp", "cmpu", "cmps") or re.match(r"bra b(8|16|32) ", asm):
            self.compared(pc, asm, names, held, values)
        elif op == "bra" and self.pending:
            if m := re.match(r"bra (\w+) 0x", asm):
                self.pending["branches"].append((m[1], self.pc != pc + self._current_row_size))
        elif op == "call" and names:
            self.event("call", pc, target=values[0], origin=held[0])
        elif names and op not in ("bra", "push", "setf", "iowr", "iowrs", "xcld", "xdld", "xdst"):
            self.computed(asm, op, names, held, values)

    def loaded(self, pc, asm, names, held, mark):
        rows = self.trace["dmem"][mark:]
        if not rows:                          # a register of the chip
            self.origin[names[0]] = None
            return
        addr, width, value = rows[0]["address"], rows[0]["width"], rows[0]["value"]
        got = self.load_origin(addr, width)
        by = [h for h in held[1:] if h]
        if got and got.linear and got.linear[1] == 0:
            self.event("read", pc, source=got.linear[0], value=value)
        if by:
            self.event("index", pc, address=addr, origin=by[0], value=value)
        self.origin[names[0]] = got

    def stored(self, pc, held, values, mark):
        for row in self.trace["dmem"][mark:]:
            addr, width = row["address"], row["width"]
            origin = held[-1]
            if self.in_element(addr):
                self.event("reply", pc, offset=addr - self.element[0] - HEADER, width=width, value=row["value"], origin=origin)
            elif addr < fc.STACK_LOW:
                if origin:
                    self.event("store", pc, address=addr, width=width, value=row["value"], origin=origin)
                if addr & ~3 in self.watch:
                    self.event("watch", pc, address=addr, width=width, value=row["value"], caller=self.caller(), origin=origin)
            self.store_origin(addr, width, origin)

    def compared(self, pc, asm, names, held, values):
        m = re.match(r"(?:bra|cmp[us]?) (?:b(\d+) )?\$r\d+ (\$r\d+|-?0x[0-9a-f]+)(?: (\w+))?", asm)
        if not m or not any(held):
            self.pending = None if asm.startswith("cmp") else self.pending
            return
        width = int(m[1] or 32)
        mask = (1 << width) - 1
        right = held[1] if len(held) > 1 else None
        other = (values[1] if len(values) > 1 else int(m[2], 16)) & mask
        if held[0]:
            this, value, against = held[0], values[0] & mask, right or other
        else:
            this, value, against, other = right, values[1] & mask, values[0] & mask, values[0] & mask
        self.event("compare", pc, origin=this, width=width, value=value, against=against, constant=other, swapped=not held[0], branches=[])
        row = self.events[-1]
        if asm.startswith("bra"):
            row["branches"].append((m[3], self.pc != pc + self._current_row_size))
        else:
            self.pending = row

    def computed(self, asm, op, names, held, values):
        dst = names[0]
        reads, written, _complete = self._registers(asm)
        if written is None:
            return
        parts = [(o, v) for o, v in zip(held, values)] if len(names) > 1 and names[1:] != reads else None
        used = parts if parts else [(self_o, v) for self_o, v in zip(held[1:] or held, values[1:] or values)]
        if not reads:
            used = []
        if not any(o for o, _v in used):
            self.origin[dst] = None
            return
        if op == "mov":
            self.origin[dst] = used[-1][0]
            return
        if op == "sethi" and asm.endswith(" 0x0"):
            return
        number = re.search(r" (-?0x[0-9a-f]+)$", asm)
        terms = [(o.text if o else f"{v:#x}") for o, v in used] + ([number[1]] if number else [])
        sources = frozenset().union(*[o.sources for o, _v in used if o])
        first, linear = used[0][0], None
        if op in ("add", "sub") and first and first.linear and len(used) + bool(number) == 2 and (number or not used[1][0]):
            k = int(number[1], 16) if number else used[1][1]
            linear = (first.linear[0], first.linear[1] + (k if op == "add" else -k))
        if op in ("add", "sub") and linear and linear[1] == 0:
            self.origin[dst] = Origin(name(linear[0]), sources, linear)
            return
        if linear and first.linear[1]:
            k = linear[1]
            text = f"({name(linear[0])} {'+' if k > 0 else '-'} {abs(k):#x})"
        elif op in SYMBOL and len(terms) == 2:
            text = f"({terms[0]} {SYMBOL[op]} {terms[1]})"
        elif bits := re.search(r"(0x[0-9a-f]+):(0x[0-9a-f]+)$", asm):
            text = f"{used[0][0].text if used[0][0] else hex(used[0][1])}<bits {int(bits[1], 16)}..{int(bits[2], 16)}>"
        else:
            text = f"{op}({', '.join(terms)})"
        self.origin[dst] = Origin(text, sources, linear)

    def call(self, address, r10=0, until=()):
        self.outcome, self.undefined, self.flags_set = None, set(range(16)) - {10}, False
        self.origin, self.until = [None] * 16, set(until)
        self.regs[10] = r10
        self.sp, self.stack, self.call_frames = fc.STACK_TOP - 4, [], []
        Falcon.write(self, self.sp, 32, fc.RETURN_TO, address)
        done = self.run(start=address, budget=STEPS)
        if self.pc == fc.RETURN_TO:
            return "returned", None, []
        return self.outcome or done["reason"], self.trace["pcs"][-1], [f["call_pc"] for f in self.call_frames][::-1]

    def boot(self, arguments=b""):
        """The start of the PMU itself: it makes the task queues, the clock counters and the first state of the units.
        arguments: the block that the driver writes to DMEM before it (without it, the one of the profile). Word 0 is the PMU's clock."""
        boot = self.prof["boot"]
        arguments = arguments or struct.pack(f"<{len(self.prof['arguments'])}I", *self.prof["arguments"])
        self.hz = struct.unpack_from("<I", arguments)[0]
        if not self.hz:
            raise SystemExit("the argument block of the PMU has no clock in word 0")
        stubs, self.stubs = self.stubs, {**self.stubs, **{a: v for a, (v, _why) in boot["stubs"].items()}}
        self.supply(ITEM, arguments.ljust(boot["argument_bytes"], b"\0"))
        self.follow = False
        how = self.call(boot["entry"], ITEM, until=[boot["until"]])
        if how[0] != "reached":
            raise StartStop(how)
        self.stubs, self.follow, self.booted = stubs, True, True
        self.clear()

    def start_task(self, unit):
        """The start of the unit's task, up to its wait for the first command."""
        task = self.prof["units"][unit].get("task")
        if not task or task[0] in self.ready:
            return None
        how = self.call(task[0], until=[task[1]])
        if how[0] != "reached":
            raise SystemExit(f"the start of the task at {task[0]:#x} did not reach its end")
        self.ready.add(task[0])
        return task

    def command(self, element, slot=0x200):
        """One queue element, through the queue dispatcher and the unit's dispatcher. Returns the record of the run."""
        p = self.prof
        queue, index = divmod((slot - p["slot_first"]) // p["slot_size"], 16)
        unit, size, heap = element[8], *struct.unpack_from("<HH", element, 4)
        if unit not in p["units"]:
            raise SystemExit(f"unit {unit:#04x} is not in the profile of {p['image']}")
        self.clear()                          # events of the command before this one
        self.stubs[p["task_number"]] = p["units"][unit]["task_number"]
        follow, self.follow = self.follow, False
        self.start_task(unit)
        self.follow = follow
        starting = [e for e in self.events if e["kind"] == "watch"]
        self.clear()
        self.surface.update({slot + i: b for i, b in enumerate(element.ljust(p["slot_size"], b"\0"))})
        self.io[p["io_head"] + 4 * queue], self.io[p["io_tail"] + 4 * queue] = Pool(lambda: (index + 1) % 16), Pool(lambda: index)
        self.supply(p["queue_read_index"] + 4 * queue, struct.pack("<I", index))
        if not self.booted:                   # the start makes them
            self.supply(p["queue_handles"], b"".join(struct.pack("<I", 0xaa00 + i) for i in range(16)))
        self.element = (p["heap"] + heap, size)
        record = {"unit": unit, "function": element[HEADER + 2], "size": size, "request": element[HEADER:size].hex(), "at_start": starting}
        record["queue"] = self.call(p["queue_dispatcher"], queue)
        sent = [e for e in self.events if e["kind"] == "queue"]
        if record["queue"][0] != "returned" or not sent:
            record.update(end="the queue dispatcher did not accept the element", events=list(self.events))
            return record
        self.events.clear()
        self.supply(ITEM, sent[0]["item"])
        for i in range(size if self.follow else 0):
            self.memory_origin[self.element[0] + i] = ("queue header", i) if i < HEADER else ("request", i - HEADER)
        first = len(self.trace["pcs"])
        how, pc, path = self.call(p["units"][unit]["dispatcher"], ITEM)
        reply = bytes(self.surface.get(slot + i, 0) for i in range(size))[HEADER:]
        record.update(end=how, pc=pc, path=path, events=list(self.events), steps=len(self.trace["pcs"]) - first, reply=reply.hex())
        if how == "returned":
            record["status"], record["task"] = reply[5], reply[4]
        self.element = None
        return record


def element(unit, function, request, size, number=0, heap=0, flags=0):
    body = bytearray(request.ljust(size - HEADER, b"\0"))[:size - HEADER]
    body[0:3] = bytes([flags, unit, function])
    body[4] = 0x1b
    return struct.pack("<IHHBBBBHHI", 0, size, heap, unit, 0xc, 1, number & 0xff, flags << 8, 0, heap + HEADER) + bytes(body)


def loaded(prof):
    image = fc.load(prof["chip"], prof["image"])
    if image["identity"]["sha256"] != prof["sha256"]:
        raise SystemExit(f"the image {prof['image']} is not the one of the profile: {image['identity']['sha256']}")
    return image


def summary(records):
    """The fields of a request, joined over several runs."""
    fields, sizes, dma, replies, targets, ends = {}, {}, {}, {}, {}, {}
    for r in records:
        key = r.get("tried", "")
        ends.setdefault((r["end"], r.get("status"), r.get("pc")), []).append(key)
        for e in r["events"]:
            origin = e.get("origin")
            mine = [s for s in (origin.sources if origin else ()) if s[0] == "request"]
            if e["kind"] == "read" and e["source"][0] == "request":
                fields.setdefault(e["source"], {"pcs": set(), "uses": {}})["pcs"].add(e["pc"])
            uses = []
            if e["kind"] == "compare":
                against = e["against"].text if isinstance(e["against"], Origin) else f"{e['against']:#x}"
                text = ("test", e["pc"], origin.text if not origin.linear else name(origin.linear[0]) + (" + k" if origin.linear[1] else ""),
                        against if not origin.linear or not isinstance(e["constant"], int) or isinstance(e["against"], Origin)
                        else e["constant"] - origin.linear[1] & (1 << e["width"]) - 1)
                if origin.linear and origin.linear[0] == ("queue header", 4, 16) and not isinstance(e["against"], Origin):
                    least = e["constant"] - origin.linear[1] + any(c in ("a", "be") for c, _t in e["branches"])
                    sizes.setdefault((least, e["pc"]), []).append((key, r["size"]))
                uses = [text]
            elif e["kind"] == "index":
                uses = [f"index at {e['pc']:#x} into DMEM near {e['address'] & ~0xff:#x}"]
            elif e["kind"] == "store":
                uses = [f"stored at {e['pc']:#x} in DMEM {e['address']:#x}" + ("" if origin.linear and not origin.linear[1] else f" as {origin.text}")]
            elif e["kind"] == "reply" and mine:
                uses = [f"copied at {e['pc']:#x} to request {e['offset']:#x}"]
            elif e["kind"] == "dma":
                for what in ("offset", "size"):
                    for s in (e[what + "_origin"].sources if e[what + "_origin"] else ()):
                        if s[0] == "request":
                            fields.setdefault(s, {"pcs": set(), "uses": {}})["uses"][f"DMA {what} at {e['caller'][0]:#x}: {e[what + '_origin'].text}"] = 1
                if not e["inward"] and e["offset"] < 0x10200:
                    continue
                dma.setdefault((e["offset"], e["size"], e["inward"], e["into_request"]), []).append(key)
            if e["kind"] == "reply":
                replies.setdefault((e["offset"], e["width"], e["pc"]), set()).add(e["value"])
            if e["kind"] == "call":
                targets.setdefault((e["pc"], e["target"]), []).append(key)
            for s in mine:
                if uses:
                    fields.setdefault(s, {"pcs": set(), "uses": {}})["uses"].update(dict.fromkeys(uses, 1))
    return {"fields": fields, "sizes": sizes, "dma": dma, "replies": replies, "calls": targets, "ends": ends}


def explore(base, unit, function, request, size, limit):
    """Run a request, then the same request with each compared field at the constant and one below and above it."""
    first = bytes(request.ljust(size - HEADER, b"\0"))
    waiting, seen, out = [(first, "")], {first}, []
    while waiting and len(out) < limit:
        body, label = waiting.pop(0)
        pmu = base.fork()
        record = pmu.command(element(unit, function, body, size))
        record["tried"] = label
        out.append(record)
        for e in record["events"]:
            if e["kind"] != "compare" or not e["origin"].linear or isinstance(e["against"], Origin):
                continue
            (area, offset, width), k = e["origin"].linear
            if area != "request" or offset < 3:
                continue
            for near in (-1, 0, 1):
                value = (e["constant"] - k + near) & ((1 << width) - 1)
                new = bytearray(body)
                new[offset:offset + width // 8] = value.to_bytes(width // 8, "little")
                if bytes(new) not in seen:
                    seen.add(bytes(new))
                    rest = [t for t in label.split(" ") if t and not t.startswith(f"[{offset:#x}]=")]
                    waiting.append((bytes(new), " ".join(sorted([*rest, f"[{offset:#x}]={value:#x}"]))))
    return out, len(waiting)


def show(records, size, left=0):
    ended = [r for r in records if r["end"] == "returned"]
    s = summary(ended)
    print(f"{len(records)} run(s) of unit {records[0]['unit']:#04x} function {records[0]['function']:#04x}, element size {size:#x}"
          + (f"; {left} more requests not tried (--limit)" if left else ""))
    print("== how the runs ended")
    for (end, status, pc), who in s["ends"].items():
        what = f"status {status:#x}" if status is not None else f"at {pc:#x}" if pc is not None else ""
        print(f"  {end} {what}: {len(who)} run(s): {compact(who)}")
    if len(ended) < len(records):
        print(f"  did not return: {len(records) - len(ended)} run(s), left out below")
    print("== request bytes that the code read (offsets from request byte 0)")
    for source in sorted(s["fields"], key=lambda x: (x[1], x[2])):
        f = s["fields"][source]
        print(f"  {source[1]:#04x} {source[2] // 8} byte(s), read at {', '.join(f'{p:#x}' for p in sorted(f['pcs']))}")
        tests, rest = {}, []
        for use in f["uses"]:
            if isinstance(use, tuple):
                tests.setdefault(use[2].removesuffix(" + k"), {}).setdefault(use[3], set()).add(use[1])
            else:
                rest.append(use)
        for text, against in tests.items():
            shown = [f"{k:#x}" if isinstance(k, int) else k for k in sorted(against, key=str if any(isinstance(k, str) for k in against) else None)]
            where = sorted(set().union(*against.values()))
            print(f"        {text} is compared with {', '.join(shown[:24])}{' ...' if len(shown) > 24 else ''} (at {', '.join(f'{p:#x}' for p in where[:6])}{' ...' if len(where) > 6 else ''})")
        for use in rest[:12]:
            print(f"        {use}")
    print("== element size that the code asks for (bytes, with the queue header)")
    for (least, pc), who in sorted(s["sizes"].items()):
        print(f"  {least:#x} or more (at {pc:#x}): {compact([k for k, _n in who])}")
    print("== surface transfers (DMA)")
    for (offset, n, inward, scratch), who in sorted(s["dma"].items())[:40]:
        print(f"  {'read ' if inward else 'write'} {offset:#x}, {n:#x} bytes" + (" through the request's own bytes" if scratch else "") + f": {compact(who)}")
    print("== written into the request")
    for (offset, width, pc), values in sorted(s["replies"].items()):
        shown = ", ".join(f"{v:#x}" for v in sorted(values)[:8])
        print(f"  {offset:#04x} {width // 8} byte(s) at {pc:#x}: {shown}")


def compact(labels):
    labels = [x or "the request as given" for x in labels]
    return "; ".join(labels[:12]) + (f"; {len(labels) - 12} more" if len(labels) > 12 else "")


def host_surface(path, upto=None):
    """The surface as stock left it before command `upto` (all commands without it)."""
    surface = {}
    for row in json.loads(Path(path).read_text()):
        for offset, text in row["writes"]:
            surface.update({offset + i: b for i, b in enumerate(bytes.fromhex(text))})
        if upto is not None and row["n"] == upto:
            break
    return surface


def registers(path):
    """The first value that a stock mmiotrace of the card shows for each BAR0 register."""
    opener, first, bar = gzip.open if str(path).endswith(".gz") else open, {}, None
    with opener(path, "rt") as lines:
        for line in lines:
            f = line.split()
            if f[0] == "PCIDEV":
                bar = int(f[4], 16) & ~0xf
            elif f[0] in "RW" and f[1] == "4" and bar is not None and 0 <= int(f[4], 16) - bar < 0x1000000:
                first.setdefault(int(f[4], 16) - bar, [int(f[5], 16)])
    return first


def numbers(text):
    out = set()
    for part in filter(None, (text or "").split(",")):
        a, _, b = part.partition("-")
        out |= set(range(int(a), int(b or a) + 1))
    return out


def replay(base, rows, only=None, skip=(), units=None):
    """Host commands in order on one PMU. Stops at the first command that stops the PMU. Yields (row, record)."""
    pmu = base.fork()
    pmu.follow = False
    for row in rows:
        raw = bytes.fromhex(row["element"])
        for offset, text in row["writes"]:
            pmu.surface.update({offset + i: b for i, b in enumerate(bytes.fromhex(text))})
        if (only and row["n"] not in only) or row["n"] in skip or len(raw) < HEADER + 3 or raw[8] not in (units or pmu.prof["units"]):
            continue
        record = pmu.command(raw, row["slot"])
        yield row, record, pmu
        if record["end"] != "returned":
            return


def plain(x):
    if isinstance(x, Origin):
        return x.text
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [plain(v) for v in x]
    return x.hex() if isinstance(x, (bytes, bytearray)) else x


def main(argv=None):
    p = argparse.ArgumentParser(prog="nvx-pmureq", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=("layout", "replay"))
    p.add_argument("what", help="UNIT/FUNCTION in hex, or the file of host commands")
    p.add_argument("--image", default="0x114f698")
    p.add_argument("--request", default="", help="hex bytes from request byte 0")
    p.add_argument("--set", action="append", default=[], metavar="OFF.WIDTH=VALUE", help="a request field, e.g. 0x10.8=6")
    p.add_argument("--flags", type=fc.number, default=0, help="request byte 0")
    p.add_argument("--size", type=fc.number, help="element size in bytes, with the 0x14 bytes of the queue header")
    p.add_argument("--surface")
    p.add_argument("--before", metavar="FILE", help="host commands to run first (with --only or --skip)")
    p.add_argument("--explore", action="store_true")
    p.add_argument("--limit", type=int, default=150)
    p.add_argument("--only")
    p.add_argument("--skip")
    p.add_argument("--units", help="replay only these units, e.g. 0d,0e")
    p.add_argument("--trace", help="a stock mmiotrace: the first value of each BAR0 register is what the PMU reads")
    p.add_argument("--bar0", action="append", default=[], metavar="REG=VALUE")
    p.add_argument("--io", action="append", default=[], metavar="PORT=VALUE")
    p.add_argument("--watch", action="append", default=[], type=fc.number)
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    prof = profile(a.image)
    base = Pmu(loaded(prof), prof, watch=a.watch)
    base.bar0 = registers(a.trace) if a.trace else {}
    base.bar0.update({int(k, 16): [fc.number(v)] for k, v in (x.split("=") for x in a.bar0)})
    base.io.update({int(k, 16): fc.number(v) for k, v in (x.split("=") for x in a.io)})
    if a.trace:
        base.boot()
    units = {int(u, 16) for u in a.units.split(",")} if a.units else None
    pick = dict(only=numbers(a.only) or None, skip=numbers(a.skip), units=units)
    if a.mode == "replay":
        rows, bad, lost = json.loads(Path(a.what).read_text()), 0, 0
        for row, r, pmu in replay(base, rows, **pick):
            watched = [e for e in r["at_start"] + r["events"] if e["kind"] == "watch"]
            bad += r["end"] != "returned" or r["status"] != 0
            if r["end"] != "returned":
                lost += 1
                continue
            if a.json:
                print(json.dumps(plain({"n": row["n"], **r})))
                continue
            print(f"{row['n']:3} {r['unit']:02x}/{r['function']:02x} {r['request'][32:48]:16} {r['end']}"
                  + (f" status {r['status']:#x}, byte 4 {r['task']:#x}" if r["end"] == "returned" else "")
                  + "".join(f"; D[{e['address']:#x}] = {e['value']:#x} at {e['pc']:#x}" + (" (start of the task)" if e in r["at_start"] else "") for e in watched))
        if lost:
            print(f"{lost} request(s) did not return: not listed", file=sys.stderr)
        print(f"registers without a value (read as 0): {', '.join(f'{r:#x}' for r in sorted(pmu.invented)) or 'none'}; "
              f"I/O ports: {', '.join(f'{r:#x}' for r in sorted(pmu.io.missing)) or 'none'}")
        return 1 if bad else 0
    unit, function = (int(x, 16) for x in a.what.split("/"))
    if a.surface:
        base.surface.update(host_surface(a.surface))
    if a.before:
        for _row, _r, pmu in replay(base, json.loads(Path(a.before).read_text()), **pick):
            base = pmu
        base.follow = True
        base.memory_origin.clear()
    request = bytearray(bytes.fromhex(a.request))
    size = a.size or max(HEADER + len(request), 0x28)
    request = bytearray(request.ljust(size - HEADER, b"\0"))
    request[0] = a.flags or request[0]
    for text in a.set:
        where, value = text.split("=")
        offset, width = where.split(".")
        n = int(width) // 8
        request[fc.number(offset):fc.number(offset) + n] = fc.number(value).to_bytes(n, "little")
    records, left = explore(base, unit, function, bytes(request), size, a.limit if a.explore else 1)
    if a.json:
        ended = [r for r in records if r["end"] == "returned"]
        print(json.dumps(plain(ended), indent=1))
        print(f"{len(records) - len(ended)} run(s) did not return: not listed", file=sys.stderr)
    else:
        show(records, size, left if a.explore else 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
