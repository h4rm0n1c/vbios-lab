"""nvx_live.py: stock's driver and the PMU's own firmware in one offline world (`--falcon pmu` of nvx-exec run and py; `sec2`: see the end).

The driver runs in Unicorn, the firmware in the Falcon interpreter of nvx-pmureq. They share one state:
- Start: when the driver starts the PMU, the firmware's main runs with the argument block that the driver wrote to DMEM, then the
  start of its command task. The first message comes from that code.
- Queue: a write of a queue head by the driver runs the firmware's interrupt work, its queue dispatcher and the handler of the unit
  at once. Tail, reply, events and message head are what the firmware's code writes.
- DMA: the address comes from the firmware's descriptor and goes through the FBIF aperture, the instance block and the page tables
  that the driver wrote, to the video memory that the driver sees.
- Registers: BAR0 and the Falcon's ports are the register model of the world. What the firmware writes, the driver reads back.

Labels. `firmware`: executed firmware computed it. `recorded`: the traced card gave it. `modelled`: a rule of ours, always with its name.
A `firmware` answer rests on the inputs of its run: the reply counts them, and names each modelled one.
A request stops the run, with program counter and address, at a register or port without a value, a DMA address without a page, a
handler that is not in the profile, or an exit of the firmware (its own assertion). No value is made up. The caller can decide:
  --falcon-set REG=VALUE    the firmware reads this value from a register (a Falcon port P is register 0x10a000 + P); or a file of lines
                            "REG VALUE reason". The reply names them as set by hand.
  --falcon-model UNIT,...   do not run the handler of these units: "done, no error" and no data, labelled modelled. UNIT is hexadecimal.

Rules of the model (each is named in the reply when a request used it): RTOS (tasks run one after another, to the end; locks are free),
memory pages of the firmware are present, dynamic memory is a pool, the timer runs with the instructions (a lower limit), an I2C write is accepted (a read stops), the
flush after a message completes, memory that nothing wrote reads 0. The boot loader and the ACR do not run: the image is in place.

It cannot prove what a card does: time, races between tasks, real sensor and clock values, and a handler that polls hardware.

`--falcon sec2`: the driver's own load of SEC2 for the ACR (code, tags, data, DMA, start) runs in the same way, without a profile of the
image: boot loader, then the plain part of the ACR image. The run stops at the call into the pages that were loaded as secure code. The
boot ROM checks their signature with a key in the chip, and the code then uses secrets of the chip (csecret). Neither is modelled.
"""
import collections
import hashlib
from pathlib import Path

import nvx_pmureq as q

PMU = 0x10a000
FIRMWARE, MODELLED, RECORDED = "firmware", "modelled", "recorded"
BY_HAND, BY_DRIVER, UNWRITTEN = "set by hand (--falcon-set)", "written by the driver", "memory that nothing wrote reads 0"
SET, CLEAR, STATUS, CONTROL, CONTROL_ALIAS = 0x0, 0x4, 0x8, 0x100, 0x130
QUEUE_PENDING, FLUSH, MEMORY_PORTS = 0x4c0, 0xe24, range(0x1c0, 0x200)
RULES = {"timer": "timer: runs with the instructions, a lower limit", "flush": "the flush after a message completes at once", "i2c": "I2C: a write is accepted",
         "queue": "an item for another task of the firmware is not run"}


class FirmwareStop(Exception):
    """The firmware met something that nobody supplied. It ends the call of the driver, too."""


def label_of(source):
    """(label, rule) for a source text of the world's register model."""
    text = source.removesuffix(", written before")
    if text in ("trace", "trace, after the PMU command"):
        return RECORDED, ""
    if text.startswith("PMU answer from the trace"):
        return RECORDED, text
    return (FIRMWARE, "") if text == FIRMWARE else (MODELLED, text)


class Ports:
    """The I/O space of the Falcon, as the interpreter asks for it."""
    def __init__(self, pmu):
        self.pmu = pmu

    def __contains__(self, _port):
        return True

    def keys(self):  # a copy of the interpreter asks
        return ()

    def __getitem__(self, port):
        return self.pmu.port_read(port)


class LivePmu(q.Pmu):
    """The firmware model with the memory and the registers of a driver world."""

    def __init__(self, image, prof, coupling):
        super().__init__(image, prof)
        self.host, self.follow, self.io = coupling, False, Ports(self)
        self.stubs.pop(prof["live"]["message_send"], None)

    def ports(self):
        pass

    def fork(self):
        new = super().fork()
        new.io = Ports(new)
        return new

    def port_read(self, port):
        pc = self.trace["pcs"][-1]
        if port in self.prof["io_timer"]:
            self.host.used(MODELLED, RULES["timer"])
            return self.time() & 0xffffffff if port == self.prof["io_timer"][0] else self.time() >> 32
        return self.host.register_read(PMU + port, pc)

    def read(self, addr, width, pc):
        if addr >> 24 in (0x14, 0x18):
            if width != 32:
                raise q.Stop(f"register read of {width} bits, D[{addr:#x}] at {pc:#x}")
            return self.host.register_read(addr & 0xffffff, pc)
        return super().read(addr, width, pc)

    def write(self, addr, width, value, pc):
        if addr >> 24 in (0x14, 0x18):
            if width != 32:
                raise q.Stop(f"register write of {width} bits, D[{addr:#x}] at {pc:#x}")
            return self.host.register_write(addr & 0xffffff, value & 0xffffffff)
        super().write(addr, width, value, pc)

    def fetch(self, descriptor, offset, size, pc):
        return self.host.memory_bytes(self.pages(descriptor, offset, size, pc))

    def deliver(self, descriptor, offset, data, pc):
        done = 0
        for address, n in self.pages(descriptor, offset, len(data), pc):
            self.host.memory_write(address, data[done:done + n])
            done += n
        self.host.dma["written"] += len(data)

    def pages(self, descriptor, offset, size, pc):
        """The parts of a DMA: (video memory address, bytes). The descriptor holds the base (64 bits) and the aperture index."""
        base = self.read(descriptor, 32, pc) | self.read(descriptor + 4, 32, pc) << 32
        index = self.read(descriptor + 8, 32, pc) >> 29
        return self.host.pages(index, base + offset, size, pc)

    def _step(self, pc, asm):
        if pc == self.prof.get("i2c"):
            self.host.used(MODELLED, RULES["i2c"])
            if self.read(self.sp + 4, 8, pc):
                raise q.Stop(f"I2C read at {pc:#x} of register {self.regs[12]:#x} of device {self.read(self.regs[10] + 6, 8, pc):#x}: no device is modelled")
        super()._step(pc, asm)
        if asm.startswith("iowr"):
            row = self.trace["io"][-1]
            self.host.register_write(PMU + row["port"], row["value"])


class Link:
    """A Falcon in a nvx_exec.World: one memory, one set of registers, and who wrote what."""
    name, base, space = "", 0, 0x1000       # the Falcon's registers in BAR0; its port P is base + P
    aperture, instance = 0, 0               # ports: FBIF_TRANSCFG of DMA index 0, and the instance block

    def connect(self, world, by_hand, wrapped=()):
        self.world, self.by_hand, self.mark = world, dict(by_hand), 1
        self.cells = {}                     # register -> (value, who wrote it last): firmware, or the driver for the Falcon's own registers
        self.marks = {}                     # page of video memory -> label number of each byte: 1 firmware, 2 modelled handler
        self.rows, self.inputs, self.dma, self.answers = [], collections.Counter(), collections.Counter(), collections.Counter()
        self.plain = {n: getattr(world, n) for n in ("access", "value", "memory_at", "why", *wrapped)}
        for name in self.plain:
            setattr(world, name, getattr(self, name))
        world.falcon = self

    def access(self, kind, off, value, size):
        value = self.plain["access"](kind, off, value, size)
        if kind == "W":
            self.cells.pop(off & ~3, None)
            if self.base <= off < self.base + self.space and size == 4:
                self.cells[off] = value, BY_DRIVER
                self.driver_write(off - self.base, value)
        return value

    def value(self, off, size):
        if off & ~3 in self.cells and self.cells[off & ~3][1] == FIRMWARE and off & ~3 not in self.world.supplied:
            return self.cells[off & ~3][0] >> 8 * (off & 3) & (1 << 8 * size) - 1, FIRMWARE
        return self.plain["value"](off, size)

    def memory_at(self, kind, address, value, size, up=1):
        marks = self.marks.get(address & ~0xfff)
        if marks:
            at = address & 0xfff
            if kind == "W":
                marks[at:at + size] = bytes(size)
            elif self.world.rec is not None and any(marks[at:at + size]):
                self.answers[MODELLED if 2 in marks[at:at + size] else FIRMWARE] += 1
        return self.plain["memory_at"](kind, address, value, size, up)

    def why(self, error, timed_out):
        return str(error) if isinstance(error, FirmwareStop) else self.plain["why"](error, timed_out)

    def used(self, label, rule, count=1):
        self.inputs[label, rule] += count

    def on_world(self, action):
        """Run action(record) with a record of its own: an access of the firmware is not an access of the driver."""
        w, record = self.world, dict(access=[], memory=[], written=set(), reads=set(), poll=0, last=None, repeat=0)
        keep, w.rec, latched = w.rec, record, dict(w.latched)
        try:
            return action(record)
        finally:
            w.rec, w.latched = keep, latched

    def register_read(self, off, pc):
        if off in self.cells:
            value, who = self.cells[off]
            if who != FIRMWARE:
                self.used(who, "")
            return value
        if off in self.by_hand:
            self.used(MODELLED, f"{BY_HAND}: {off:#x}")
            return self.by_hand[off]

        def read(record):
            value = self.plain["access"]("R", off, None, 4)
            return value, record["access"][-1][3] if record["access"] else "video memory window"
        value, source = self.on_world(read)
        if source == "INVENTED":
            raise q.Stop(f"register {off:#08x} is read at {pc:#x} and has no value: not in the trace, and nothing wrote it")
        if source == "trace" and off in self.world.latched and self.world.latched[off] != value:
            source = "the trace's value, though the driver wrote another one"
        self.used(*label_of(source))
        return value

    def register_write(self, off, value):
        if not self.base <= off < self.base + self.space:
            self.on_world(lambda _record: self.plain["access"]("W", off, value, 4))
        self.cells[off] = value, FIRMWARE

    def pages(self, index, address, size, pc):
        w, out = self.world, []
        how = self.cells.get(self.base + self.aperture + 4 * index, (None,))[0]
        if how is None or how & 3:
            raise q.Stop(f"DMA at {pc:#x} to {address:#x}: aperture {index} " + ("was not set by the driver" if how is None else "is system memory, not modelled"))
        instance = self.cells.get(self.base + self.instance, (0,))[0]
        while size:
            n = min(size, 0x1000 - (address & 0xfff))
            at = address if how & 4 else w.version2_address(w.memory_word(((instance & 0xfffffff) << 12) + 0x200), address) if instance else None
            if at is None:
                raise q.Stop(f"DMA at {pc:#x} to virtual address {address:#x}: the driver's page tables have no page in video memory there")
            out.append((at, n))
            address, size = address + n, size - n
        return out

    def memory_bytes(self, parts, count=True):
        """(bytes, how many of them nothing wrote) at [(video memory address, bytes)]."""
        out, nothing = bytearray(), 0
        for address, n in parts:
            data, known = self.world.memory.get(address & ~0xfff) or (bytes(0x1000), bytes(0x1000))
            at = address & 0xfff
            nothing += n - sum(known[at:at + n])
            out += bytes(b if k else 0 for b, k in zip(data[at:at + n], known[at:at + n]))
        self.dma["read"] += len(out) * count
        if nothing and count:
            self.used(MODELLED, UNWRITTEN, nothing)
        return bytes(out), nothing

    def memory_write(self, address, data):
        self.on_world(lambda _record: self.plain["memory_at"]("W", address, int.from_bytes(data, "little"), len(data)))
        marks = self.marks.setdefault(address & ~0xfff, bytearray(0x1000))
        at = address & 0xfff
        marks[at:at + len(data)] = bytes([self.mark]) * len(data)

    def run(self, what, action):
        """action() -> (how it ended, program counter, calls); anything but the planned end stops the driver, too."""
        try:
            how, pc, path = action()
        except (SystemExit, q.Stop) as error:
            raise FirmwareStop(f"{self.name} firmware, {what}: {error}") from None
        if how not in ("returned", "reached"):
            if how in ("firmware_exit", "step budget"):
                raise FirmwareStop(f"{self.name} firmware, {what}: it did not return")
            raise FirmwareStop(f"{self.name} firmware, {what}: {how}; program counter {pc:#x}, called from {', '.join(f'{x:#x}' for x in path[:6]) or '-'}")
        return how


class Coupling(Link):
    """One PMU and one nvx_exec.World. It takes the place of the world's modelled PMU."""
    name, base, space, aperture, instance = "PMU", PMU, 0x2000, 0xe00, 0x480

    def __init__(self, world, prof, image, by_hand=(), modelled=()):
        self.prof, self.live, self.model = prof, prof["live"], set(modelled)
        self.booted, self.irq, self.pending, self.saved = False, 0, 0, None
        self.connect(world, by_hand, ("pmu_access", "checkpoint", "rewind"))
        self.pmu = LivePmu(image, prof, self)
        world.pmu_modelled = lambda: False  # no first message from us

    # What the driver does.
    def driver_write(self, port, value):
        if port == CLEAR:
            self.irq &= ~value
        elif port in MEMORY_PORTS and self.booted:
            raise FirmwareStop(f"the driver writes the data memory of the running PMU through {PMU + port:#x}: its physical addresses are not modelled")
        elif port in (CONTROL, CONTROL_ALIAS) and value & 2 and not self.booted:
            self.start()
        elif (port - self.prof["io_head"]) in range(0, 16, 4) and self.booted:
            self.pending |= 1 << (port - self.prof["io_head"]) // 4
            self.interrupt()

    def pmu_access(self, kind, off, value):
        """The PMU registers that the world models from the trace: after its start the firmware's own values are there."""
        if kind == "R" and self.booted:
            port = off - PMU
            if port == STATUS:
                value, source = self.world.first.get(off, 0) & ~0x40 | self.irq, FIRMWARE
            elif off in self.cells:
                value, source = self.cells[off]
            else:
                raise FirmwareStop(f"the driver reads PMU register {off:#x}, and neither side wrote it" if port not in MEMORY_PORTS else
                                   f"the driver reads the PMU's data memory through {off:#x}: its physical addresses are not modelled")
            if source != BY_DRIVER and self.world.rec is not None:
                self.answers[FIRMWARE] += 1
            return value, source
        return self.plain["pmu_access"](kind, off, value)

    STATE = ("cells", "marks", "booted", "irq", "pending", "rows", "inputs", "dma", "answers")

    def state(self):
        out = {n: getattr(self, n) for n in self.STATE}
        out.update(cells=dict(self.cells), marks={p: bytearray(m) for p, m in self.marks.items()}, rows=list(self.rows),
                   **{n: collections.Counter(out[n]) for n in ("inputs", "dma", "answers")})
        return out, self.pmu.fork()

    def checkpoint(self):
        self.plain["checkpoint"]()
        self.saved = self.state()

    def rewind(self):
        self.plain["rewind"]()
        state, self.pmu = self.saved
        vars(self).update(state)
        self.saved = self.state()

    # What the firmware does.
    def register_read(self, off, pc):
        if off == PMU + STATUS:
            return self.irq
        if off == PMU + QUEUE_PENDING:
            return self.pending
        if off == PMU + FLUSH:
            self.used(MODELLED, RULES["flush"])
            return self.cells.get(off, (0,))[0] & ~1
        return super().register_read(off, pc)

    def register_write(self, off, value):
        if off == PMU + SET:
            self.irq |= value
        elif off == PMU + CLEAR:
            self.irq &= ~value
        elif off == PMU + QUEUE_PENDING:
            self.pending &= ~value
        else:
            super().register_write(off, value)

    def memory_read(self, descriptor, offset, size):
        return self.memory_bytes(self.pmu.pages(descriptor, offset, size, 0), False)[0]

    def start(self):
        """The driver started the PMU: main with the driver's arguments, then the command task up to its loop."""
        memory, live = self.world.pmu["memory"], self.live
        block = [memory.get(live["argument_at"] + i) for i in range(0, live["argument_bytes"], 4)]
        if None in block:
            raise FirmwareStop(f"the driver starts a PMU image without the argument block at DMEM {live['argument_at']:#x}: not the image {self.prof['image']}")

        def main():
            self.pmu.boot(b"".join(x.to_bytes(4, "little") for x in block))
            self.pmu.follow = False
            return "reached", 0, []
        head = self.begin()
        self.run("start", main)
        for at, (value, why) in live["command_task_stubs"].items():
            self.pmu.stubs[at] = value
            self.used(MODELLED, why)
        self.run("start of the command task", lambda: self.pmu.call(live["command_task"][0], until=[live["command_task"][1]]))
        self.booted = True
        self.finish(head, dict(request="start", answer=FIRMWARE))

    def begin(self):
        """A new row: its inputs are counted from here on. Returns the message head."""
        self.pmu.clear()
        self.inputs, self.dma = collections.Counter(), collections.Counter()
        return self.head()

    def head(self):
        return self.cells.get(PMU + self.prof["io_message_head"], (0,))[0]

    def finish(self, head, row):
        labels = collections.Counter()
        for (label, _rule), n in self.inputs.items():
            labels[label] += n
        row.update(messages=(self.head() - head) % 16, inputs=dict(labels), dma=dict(self.dma),
                   rules={rule: n for (label, rule), n in self.inputs.items() if label == MODELLED})
        self.rows.append(row)
        if self.world.rec is not None:
            self.world.rec.setdefault("falcon", []).append(row)
        if not row["messages"]:
            raise FirmwareStop(f"PMU firmware, {row['request']}: it sent no message to the driver")

    def interrupt(self):
        """The queue interrupt: the firmware takes each waiting element and gives it to the task of its unit."""
        head = self.begin()
        self.run("queue interrupt", lambda: self.pmu.call(self.live["interrupt"]))
        items = [e["item"] for e in self.pmu.events if e["kind"] == "queue"]
        if not items:
            raise FirmwareStop("PMU firmware: the queue interrupt gave no request to a task")
        taken = [e for e in self.pmu.events if e["kind"] == "dma" and e["inward"]]
        for item in items:
            self.request(item, head, taken)
            head = self.begin()

    def request(self, item, head, taken):
        pmu, p = self.pmu, self.prof
        unit, at = item[1], int.from_bytes(item[4:8], "little") - 8
        size = int.from_bytes(pmu.dmem[at + 4:at + 6], "little")
        element = bytes(pmu.dmem[at:at + size])
        name = f"{unit:02x}/{element[q.HEADER + 2]:02x}" if size > q.HEADER + 2 else f"{unit:02x}"
        slot = next((e for e in taken if e["dmem"] == at), None)
        row = dict(n=sum(r["request"] != "start" for r in self.rows), request=name, size=size, words=element[q.HEADER:].hex())
        pmu.supply(q.ITEM, item)
        pmu.clear()
        if unit in self.model:
            self.mark = 2
            if size > q.HEADER + 4:
                pmu.supply(at + q.HEADER + 4, b"\x10")   # as a P40 answered (nvdriver #1186, comment 8025583264); byte 5, the status, stays 0
            try:
                self.run(f"end of request {name}", lambda: pmu.call(self.live["end_of_request"], q.ITEM))
            finally:
                self.mark = 1
            row.update(answer=MODELLED, status=0)
            self.used(MODELLED, f"handler of unit {unit:02x} not run (--falcon-model): done, no error, no data")
            return self.finish(head, row)
        if unit not in p["units"]:
            raise FirmwareStop(f"PMU firmware, request {name}: the profile of {p['image']} has no handler address for unit {unit:#04x}")
        pmu.stubs[p["task_number"]] = p["units"][unit]["task_number"]        # before the start: it clears the bit of this task in the list of tasks to start (0x34aa), once
        self.run(f"start of the task of unit {unit:02x}", lambda: (pmu.start_task(unit), ("reached", 0, []))[1])
        pmu.clear()
        self.run(f"request {name}", lambda: pmu.call(p["units"][unit]["dispatcher"], q.ITEM))
        back = self.memory_read(slot["descriptor"], slot["offset"], size) if slot else b""
        for e in pmu.events:
            if e["kind"] == "queue":
                self.used(MODELLED, f"{RULES['queue']} (handle {e['handle']:#x})")
        row.update(answer=FIRMWARE, status=back[q.HEADER + 5] if len(back) > q.HEADER + 5 else None, steps=len(pmu.trace["pcs"]), reply=back.hex())
        self.finish(head, row)

    def lines(self):
        """The part of the reply that says where each answer came from."""
        out, rows = [], [r for r in self.rows if r["request"] != "start"]
        name = lambda some: ", ".join(f"{k} x{n}" if n > 1 else k for k, n in collections.Counter(r["request"] for r in some).items())
        ran, not_ran = ([r for r in rows if r["answer"] == a] for a in (FIRMWARE, MODELLED))
        out.append(f"PMU: its firmware ran (image {self.prof['image']}, sha256 {self.prof['sha256'][:16]}): " + (
            f"{len(ran)} of {len(rows)} requests are answered by it [firmware]" + (f": {name(ran)}" if ran else "") if self.booted else "not started by the driver"))
        if not_ran:
            out.append(f"  {len(not_ran)} request(s) got 'done, no error' and no data, the handler did not run [modelled, --falcon-model]: {name(not_ran)}")
        if bad := [r for r in ran if r["status"]]:
            out.append("  the firmware refused: " + ", ".join(f"{r['request']} (number {r['n']}) status {r['status']:#x}" for r in bad))
        inputs, rules = collections.Counter(), collections.Counter()
        for r in self.rows:
            inputs.update(r["inputs"]), rules.update(r["rules"])
        out.append(f"  what the driver read from the PMU: {self.answers[FIRMWARE]} reads [firmware], {self.answers[MODELLED]} [modelled]")
        out.append("  inputs of the firmware: " + ", ".join(f"{inputs[k]} register reads [{k}]" for k in (RECORDED, BY_DRIVER) if inputs[k]) + f"; {inputs[MODELLED]} [modelled]:")
        out += [f"    {rule} x{n}" for rule, n in sorted(rules.items(), key=lambda x: (BY_HAND in x[0], -x[1], x[0]))]
        out.append("  a firmware answer rests on these inputs; the run shows neither time nor what a card's sensors, clocks and fuses give")
        return out


class RawFalcon(q.fc.CallFalcon):
    """A Falcon that runs what the driver loaded: physical code memory with page tags, DMA, and the crypto unit up to its first answer."""

    def __init__(self, link, code, tags, data, entry):
        super().__init__([], b"", decode_code_page=self.decode)
        self.link, self.io = link, Ports(self)
        for at, word in code.items():
            self.physical_code[at:at + 4] = word.to_bytes(4, "little")
        self.code_tlb = {page: (tag, 1) for page, tag in tags.items()}
        for at, word in data.items():
            self.supply(at, word.to_bytes(4, "little"))
        self.start, self.segments, self.crypto, self.locked, self.loaded = entry, {10: 0, 14: 0, 15: 0}, 0, set(), {}

    @staticmethod
    def decode(data, pc):
        """Rows of envydis, and the crypto instructions f4 3c and f5 3c (envytools falcon.c, tabcocmd), which it leaves unnamed."""
        firmware = q.fc.firmware
        rows = firmware._parse_falcon_listing(firmware._envydis("fuc5", data, pc, len(data)))
        for row in rows:
            raw = data[int(row["pc"]) - pc:]
            if raw[:2] == b"\xf4\x3c" and len(raw) > 2:
                row["asm"] = f"cxset {raw[2]:#x}"
            elif raw[:2] == b"\xf5\x3c" and len(raw) > 3:
                row["asm"] = f"crypto {raw[2] | raw[3] << 8:#x}"
        return rows

    def port_read(self, port):
        return self.link.register_read(self.link.base + port, self.trace["pcs"][-1])

    def _translate(self, pc):
        page, reason = q.Falcon._translate(self, pc)
        if page in self.locked:
            frame = self.call_frames[-1]["call_pc"] if self.call_frames else self.trace["pcs"][-1]
            raise SecureCode(f"the call at {frame:#x} enters {pc:#x}, a page that was loaded as secure code ($cauth = {self.segments[10]:#x}). Here the boot ROM of "
                             "the Falcon checks the signature of these pages with a key that exists only in the chip, before it lets them run. Not modelled, and not skipped")
        return page, reason

    def _step(self, pc, asm):
        m = q.re.fullmatch(r"mov \$s(\d+) \$r(\d+)", asm) or q.re.fullmatch(r"mov \$r(\d+) \$s(\d+)", asm)
        if m and " $s" in asm[:7]:
            if int(m[2]) in self.undefined:
                raise q.Stop(f"$r{m[2]} is read at {pc:#x} but nothing has set it")
            self.segments[int(m[1])] = self.regs[int(m[2])]
        elif m:
            self.regs[int(m[1])] = self.segments[int(m[2])]
            self.undefined.discard(int(m[1]))
        elif asm.startswith("cxset "):
            self.crypto = int(asm[6:], 16)
        elif asm.startswith("crypto "):
            raise q.Stop(f"crypto instruction {asm[7:]} at {pc:#x}: the crypto unit and its secrets are not modelled")
        elif x := q.re.fullmatch(r"(xcld|xdld|xdst) \$r(\d+) \$r(\d+)", asm):
            self.transfer(pc, x[1], self.regs[int(x[2])], self.regs[int(x[3])])
        else:
            super()._step(pc, asm)
            if asm.startswith("iowr"):
                row = self.trace["io"][-1]
                self.link.register_write(self.link.base + row["port"], row["value"])
            elif asm in ("xcwait", "xdwait"):
                self.crypto = max(0, self.crypto - 1)

    def transfer(self, pc, op, offset, local):
        size, local = 4 << (local >> 16 & 7), local & 0xffff
        if self.crypto:
            if op != "xdst":
                raise q.Stop(f"{op} at {pc:#x} reads from the crypto unit, which is not modelled")
            self.crypto -= 1
            self.link.used(MODELLED, "bytes for the crypto unit are dropped (the signature of the secure code)")
            return
        shift, base, high = {"xcld": (0, "xcbase", 14), "xdld": (8, "xdbase", 15), "xdst": (12, "xdbase", 15)}[op]
        address = (self.special[base] << 8) + (self.segments[high] << 40) + offset
        parts = lambda n: self.link.pages(self.special["xtargets"] >> shift & 7, address, n, pc)
        if op == "xcld":
            if local & 0xff or offset & 0xff:
                raise q.Stop(f"xcld at {pc:#x}: not a whole page")
            page, data = local >> 8, self.link.memory_bytes(parts(0x100))[0]
            self.physical_code[local:local + 0x100] = data
            self.physical_rows = {at: row for at, row in self.physical_rows.items() if at >> 8 != page}
            self.code_tlb[page] = offset >> 8, 1
            (self.locked.add if self.segments[10] >> 16 & 1 and not self.segments[10] & 0xffff else self.locked.discard)(page)
            self.loaded["secure code" if page in self.locked else "code", offset] = data
        elif op == "xdld":
            data = self.link.memory_bytes(parts(size))[0]
            self.supply(local, data)
            self.loaded["data", offset] = data
        else:
            data, at = bytes(self.dmem[local:local + size]), 0
            if not all(self.known[local:local + size]):
                raise q.Stop(f"xdst at {pc:#x} sends DMEM {local:#x} that nothing wrote")
            for address, n in parts(size):
                self.link.memory_write(address, data[at:at + n])
                at += n


class SecureCode(q.Stop):
    """The point where only the hardware can go on."""


class Sec2(Link):
    """SEC2 as the driver loads it for the ACR: its boot loader and the plain part of the ACR image run, up to the secure code."""
    name, base, space, aperture, instance = "SEC2", 0x87000, 0x1000, 0x600, 0x54

    def __init__(self, world, by_hand=()):
        self.connect(world, by_hand)
        self.code, self.tags, self.data, self.at, self.booted = {}, {}, {}, {}, False

    def driver_write(self, port, value):
        if port in (0x180, 0x1c0):                     # control: offset in bits 15:2, bit 24 counts up after a write
            self.at[port] = value
        elif port == 0x188:
            self.tags[(self.at[0x180] & 0xffff) >> 8] = value & 0xffff
        elif port in (0x184, 0x1c4):
            control = self.at[port - 4]
            (self.code if port == 0x184 else self.data)[control & 0xfffc] = value
            self.at[port - 4] = control + 4 * (control >> 24 & 1)
        elif port in (CONTROL, CONTROL_ALIAS) and value & 2:
            self.run_image()

    def run_image(self):
        entry = self.cells.get(self.base + 0x104, (0,))[0]
        self.booted, self.falcon = True, RawFalcon(self, self.code, self.tags, self.data, entry)
        pages = {}

        def go():
            f = self.falcon
            f.undefined, f.flags_set = set(range(16)), False
            try:
                done = f.run(start=entry, budget=q.STEPS)
                how, pc = f.outcome or done["reason"], f.trace["pcs"][-1]
            except SecureCode as error:
                how, pc = str(error), f.trace["pcs"][-1]
            return how, pc, [x["call_pc"] for x in f.call_frames][::-1]
        try:
            self.run("the image that the driver loaded", go)
        finally:
            for (kind, offset), data in sorted(self.falcon.loaded.items()):
                pages.setdefault(kind, bytearray()).extend(data)
            row = dict(request="start", answer=FIRMWARE, steps=len(self.falcon.trace["pcs"]), dma=dict(self.dma),
                       loaded={kind: dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest()) for kind, data in pages.items()},
                       inputs=[[label, rule, n] for (label, rule), n in self.inputs.items()])
            self.rows.append(row)
            if self.world.rec is not None:
                self.world.rec.setdefault("falcon", []).append(row)

    def lines(self):
        if not self.rows:
            return ["SEC2: the driver did not start it"]
        r = self.rows[0]
        return [f"SEC2: {r['steps']} instructions of the image that the driver loaded ran [firmware]; its DMA fetched " +
                ", ".join(f"{x['bytes']} bytes of {kind} (sha256 {x['sha256'][:16]})" for kind, x in r["loaded"].items())] + [
                f"  input [{label}]{' ' + rule if rule else ''} x{n}" for label, rule, n in r["inputs"]]


def by_hand(texts):
    """{register: value} from REG=VALUE and from files with lines "REG VALUE reason"."""
    out = {}
    for text in texts:
        left, eq, right = text.partition("=")
        pairs = [(left, right)] if eq else [line.split()[:2] for line in Path(text).read_text().splitlines() if line.strip() and line[0] != "#"]
        for register, value in pairs:
            out[int(register, 16)] = int(value, 0) & 0xffffffff
    return out


def attach(world, texts=(), modelled=(), image=None, which="pmu"):
    """Give the world the firmware of its PMU or SEC2. `image`: another decoded PMU image (a test, a changed byte); else the profile's own."""
    if which == "sec2":
        return Sec2(world, by_hand(texts))
    profs = [q.profile(p.stem[4:]) for p in sorted((q.HERE / "data").glob("pmu-0x*.json"))]
    prof = next((p for p in profs if world.chip in p["chips"]), None)
    if not prof:
        raise ValueError(f"no PMU image is known for {world.chip}; there are images for " + ", ".join(c for p in profs for c in p["chips"]))
    if world.pmu["started"] or world.pmu["commands"]:
        raise ValueError("this world already started its PMU with modelled replies; take one from before that: --stage init, and run _nv031502rm gpu 0 (StateLoad)")
    units = {int(u, 16) for text in modelled for u in text.split(",") if u}
    return Coupling(world, prof, image or q.loaded(prof), by_hand(texts), units)
