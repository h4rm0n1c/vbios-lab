"""The memory switch script of a GM107, GM20x or Pascal GDDR5 / GDDR5X board, step by step, as the stock driver 580.178.04 builds it.

    vbios-lab memorder FILE --strap N --to MHZ [--from MHZ] [--regs JSON] [--trained] [--json OUT]

Input: the VBIOS, the strap, the clock to go to, the values that the card's registers have now (--regs, a JSON object or a
file: {"0x9a0200": "0x02cf9000", ...}) and the driver state, which is also named in that object (see STATE). --trained:
training patterns were just loaded. Each step has the text of stock's script, `why` and `from` (the stock function). A value
that needs a register that was not given has `mask` (the bits that are known) and `needs`. A case that was not read is
refused by name. This is an offline derivation, not a capture. Frame buffer registers are named by their
Pascal addresses in this file; for Maxwell they are translated at the input and the output (to_maxwell). The rules and comparisons are in docs/memorder.md."""
import json, os, re, sys
import memprog
from memprog import Refused

ALL = 0xffffffff
FB = 0x9a0000
BUILDER = "_nv020814rm"
CHIPS = ("GM107", "GM200", "GM204", "GM206", "GP102", "GP104", "GP106", "GP107")
GDDR5, GDDR5X = 8, 0x10
# MemorySystem HAL +0x798 is an empty function (_nv044392rm): only the first switch after the load, at any clock
LOAD_ONCE = ("GM107", "GM200", "GM206")

# driver state that is not in the VBIOS and not in a register. None: no default, the steps that need it say so
STATE = {
    "fbp_mask": None,           # frame buffer partitions that are on (gpu HAL +0x3a0): one training poll for each
    "last_train_khz": 0,        # ClockManager+0x151c: clock of the last load of training patterns
    "retrain_once": 0,          # MemorySystem+0x8cd6: extra training not done yet
    "slot_at_load": 0,          # 0x65c bits 7:4 when the driver filled the script slots (at load)
    "load_mhz": None,           # the clock at that time; None: the lowest clock, as on a card that starts; 0: not read
    "train_config_dll": 0,      # ClockManager struct +0x658, registry RMFBTrainingCMOS
    "train_config_data": 0,     # ClockManager struct +0x65c, registry RMFBTrainingCML
    "display": 1,               # the driver has a display object (OBJGPU+0x1f70); 0: no display engine, or the VBIOS has no display
    "stop_delay_us": 0,         # struct +0x638, registry RmIsoHubMCLKSwitch
    "boundary_khz": 750000,     # struct +0x64c: 750000, or 1200000 if ClockManager+0x7e0 is set
    "fast_l2": 0x15511554,      # MemorySystem+0x8bfc, registry RMG5xL2VidmemPromote (GDDR5X)
    "edc_4c0": 0xa,             # MemorySystem+0x8c00
}


class Word:
    """A register value of which only the bits in `k` are known. `needs`: the registers that would give the others."""
    __slots__ = ("v", "k", "needs")

    def __init__(self, v=0, k=ALL, needs=frozenset()):
        self.k = k & ALL
        self.v = v & self.k
        self.needs = frozenset() if self.k == ALL else needs

    def put(self, mask, value):
        return Word(self.v & ~mask | value & mask, self.k | mask, self.needs)

    def set(self, mask):
        return self.put(mask, ALL)

    def clear(self, mask):
        return self.put(mask, 0)

    def andor(self, keep, bits):
        return self.clear(~keep & ALL).set(bits)

    def get(self, mask):
        """The bits in `mask`, or None if one of them is not known."""
        return self.v & mask if self.k & mask == mask else None

    def any(self, mask):
        """True / False if a bit in `mask` is set, None if that is not known."""
        if self.v & mask: return True
        return False if self.k & mask == mask else None

    def differs(self, other):
        if (self.v ^ other.v) & self.k & other.k: return True
        return False if self.k == ALL and other.k == ALL else None


def to_maxwell(a):
    """The code below names the frame buffer registers by their Pascal addresses. GM107 has the block at 0x10f000 and
    the partitions at 0x110000, 0x1000 apart (Pascal: 0x9a0000, and 0x900000, 0x4000 apart)."""
    if 0x9a0000 <= a < 0x9a2000: return a - 0x9a0000 + 0x10f000
    if 0x900000 <= a < 0x940000: return 0x110000 + (a - 0x900000) // 0x4000 * 0x1000 + (a & 0xfff)
    return a


def from_maxwell(a):
    if 0x10f000 <= a < 0x110000: return a - 0x10f000 + 0x9a0000
    if 0x110000 <= a < 0x120000: return 0x900000 + (a - 0x110000) // 0x1000 * 0x4000 + (a & 0xfff)
    return a


def maxwell_names(steps):
    """Give the steps of a Maxwell script the addresses of the chip."""
    swap = lambda text: re.sub(r"0x0?(9[0-9a-f]{5})\b", lambda m: "0x%06x" % to_maxwell(int(m.group(1), 16)), text)
    for step in steps:
        if "register" in step:
            address = to_maxwell(int(step["register"], 16))
            step["register"] = "0x%06x" % address
            if step["op"] == "write":
                step["step"] = "[0x%06x]=%s" % (address, step["step"].split("=", 1)[1])
            else:
                step["step"] = "op01(0x%x)" % address
        if "only_if" in step:
            step["only_if"] = swap(step["only_if"])
        if "needs" in step:
            step["needs"] = [swap(n) for n in step["needs"]]
    return steps


def word(value):
    return value if isinstance(value, Word) else Word(value)


class Script:
    """The steps, and the register values as the builder sees them: `old` is what it read before the switch, `cache` what it
    has computed since. Stock's tests compare with these, not with what an earlier step of the script wrote."""

    def __init__(self, regs):
        self.regs, self.cache, self.steps, self.conditions = regs, {}, [], []
        self.poll_seen = [None, None]

    def old(self, reg):
        # 200, 300, 330 and 338 are read from the first partition (0x900000 + offset), the others at the broadcast address
        for a in ((reg - 0xa0000, reg) if reg in (FB + 0x200, FB + 0x300, FB + 0x330, FB + 0x338) else (reg,)):
            if a in self.regs:
                return Word(self.regs[a])
        return Word(0, 0, frozenset({"0x%06x" % reg}))

    def now(self, reg):
        return self.cache.get(reg) or self.old(reg)

    def add(self, op, text, why, fn, **more):
        step = {"op": op, "step": text, "why": why, "from": fn}
        if self.conditions:
            step["only_if"] = " and ".join(c for c, _ in self.conditions)
            more["needs"] = sorted(set(more.get("needs", ())).union(*(n for _, n in self.conditions)))
        step.update({k: v for k, v in more.items() if v})
        self.steps.append(step)

    def when(self, truth, condition="", needs=()):
        """for _ in when(...): the body runs if truth is True or not known. In the second case its steps say so."""
        if truth is False: return
        if truth is None: self.conditions.append((condition, frozenset(needs)))
        try:
            yield
        finally:
            if truth is None: self.conditions.pop()

    def write(self, reg, value, why, fn=BUILDER, cache=True):
        value = word(value)
        text = "[0x%06x]=0x%08x" % (reg, value.v) + ("" if value.k == ALL else "/0x%08x" % value.k)
        self.add("write", text, why, fn, register="0x%06x" % reg, value="0x%08x" % value.v, mask="0x%08x" % value.k, needs=sorted(value.needs))
        self.poll_seen = [None, None]
        if cache: self.cache[reg] = value

    def update(self, reg, value, why, fn=BUILDER, old=None):
        """Stock writes the value only if it differs from `old` (default: the cached value)."""
        value = word(value)
        old = self.now(reg) if old is None else word(old)
        different = value.differs(old)
        for _ in self.when(different, "0x%06x differs" % reg, value.needs | old.needs):
            self.write(reg, value, why, fn, cache=False)
        self.cache[reg] = value

    def delay(self, ns, why, fn=BUILDER):
        self.add("delay", "delay(%d)" % ns, why, fn)

    def wait(self, ns, why, fn):
        self.add("wait", "op13(0x%x)" % ns, why, fn)

    def poll(self, reg, mask, value, timeout_us, why, fn):
        # stock emits the value and the address only when they are not those of the poll before
        if self.poll_seen[0] != value: self.add("poll-value", "op00(0x%x)" % value, why, fn)
        if self.poll_seen[1] != reg: self.add("poll-address", "op01(0x%x)" % reg, why, fn, register="0x%06x" % reg)
        self.poll_seen = [value, reg]
        self.add("poll", "op15(0x%x, 0x%x)" % (mask, timeout_us * 1000), why + ": wait for (reg & mask) = value, timeout in ns", fn)

    def plain(self, text, why, fn=BUILDER):
        self.add("sequence", text, why, fn)


class Tables:
    """What the builder knows from the VBIOS: the row of the target clock, the use flags (any used row has the field) and the
    board flags. Bytes are named as in docs/memprog.md: B = base entry, S = strap entry, T = Memory Tweak entry."""

    def __init__(self, path, strap, mhz):
        t = memprog.tables(path, strap, mhz)
        self.path, self.strap = path, strap
        if t["family"] not in CHIPS:
            raise Refused("family %s: not checked (the script was read and compared for %s)" % (t["family"], ", ".join(CHIPS)))
        self.family, self.khz = t["family"], mhz * 1000
        if len(t["info_entries"]) != 1:
            raise Refused("%d Memory Information entries for this strap: stock's path for several memory types on one board was not read" % len(t["info_entries"]))
        self.type = GDDR5X if "GDDR5X" in t["types"] else GDDR5
        self.B, self.S, self.T = t["row"]
        self.used = t["used"]
        p = memprog.build(path, strap, mhz)
        self.maxwell = self.family.startswith("GM")
        self.table = {from_maxwell(int(r["address"], 16)): (int(r["mask"], 16), int(r["value"], 16)) for r in p["registers"]}
        self.target = {"DRAM PLL": 2, "reference PLL": 1}[p["frequency"]["path"]]
        b, base = t["bytes"], t["base"]
        clock_header = base + t["clock"]["rel"]
        self.settle_us = b[clock_header + 7] or 0x40        # ClockManager+0x1518
        self.settle_reg = bool(b[clock_header + 6] & 4)     # MemorySystem+0x8bf8
        # MemorySystem+0x8ac4 (_nv000182rm): the bits of 0x824 that stay on while the memory voltage changes; 0: no change
        self.pads_kept = int.from_bytes(b[clock_header + 8:clock_header + 12], "little") if b[clock_header + 1] >= 12 else 0
        info = t["memory"]["info"]
        at = base + info["rel"] + info["header"]["header_size"] + t["info_index"] * info["header"]["entry_size"]
        d0, b4, w5 = int.from_bytes(b[at:at + 4], "little"), b[at + 4], int.from_bytes(b[at + 5:at + 7], "little")
        self.vendor = d0 >> 12 & 0xf
        self.limit_mhz = w5 & 0x1fff
        self.early_348 = not self.maxwell and self.type == GDDR5 and self.vendor == 15 and d0 >> 20 & 0xf == 5   # MemorySystem+0x8cc0 (_nv045277rm)
        self.mr_high_alt = (d0 >> 24 & 7) == 2
        token = next((k for k in t["image"]["bit"]["tokens"] if k["id"] == "i"), None)
        edc = b[base + token["rel"] + 0x25] if token and token["size"] > 0x25 else 0
        self.flags = self.board_flags(d0, b4, w5, edc)
        self.lines = memprog.voltage_rows(self.S, self.used, t["decoded"].get("gpio") or {}, not self.maxwell)

    def board_flags(self, d0, b4, w5, edc):
        """MemorySystem+0x4390 (_nv045275rm): the bits that the switch tests."""
        f, code = 0, d0 >> 20 & 0xf
        if d0 >> 28 & 1: f |= 0x400
        if self.vendor == 6:
            for bit, flag in ((27, 0x2000), (29, 0x100000), (30, 0x400000), (31, 0x800000)):
                if d0 >> bit & 1: f |= flag
            if w5 >> 13 & 1:
                if code == 4: f |= 0x1000000 | (0x4000000 if b4 >> 5 & 1 else 0)
            elif b4 >> 5 & 1 and code == 4: f |= 0x4000000
        if edc & 0x40: f |= 0x8000
        if f & 0x8000 and edc & 0x80: f |= 0x10000
        if self.vendor in (2, 3, 8, 15): f |= 0x40000
        if self.vendor == 15 and self.type == GDDR5X: f |= 0x2000000
        return f

    def any(self, test):
        """A use flag of _nv045883rm: at least one used row passes the test."""
        return any(test(b, s, t) for b, s, t in self.used)

    def differ(self, field):
        return len({field(b, s, t) for b, s, t in self.used}) > 1

    def script_slot(self, load_slot, load_mhz=None):
        """The slot of 0x65c that holds the target row's script (_nv045445rm, at driver load): the script of the clock of
        that time stays in the slot in use, then each used row takes the first free one, in the order of the clock. None: no slot for it."""
        if load_mhz:
            first = memprog.tables(self.path, self.strap, load_mhz)["row"][0]
        else:                   # 0: stock could not read the clock, and its row lookup (_nv045096rm) ends at the last row
            first = self.used[0 if load_mhz is None else -1][0]
        ids = list(dict.fromkeys(b[0x11] >> 2 & 3 for b in (first, *(u[0] for u in self.used))))
        if load_slot > 2 or len(ids) > 3:
            return None
        slots = [None] * 3
        slots[load_slot] = ids[0]
        for i in ids[1:]:
            slots[slots.index(None)] = i
        want = self.B[0x11] >> 2 & 3
        return slots.index(want) if want in slots else None

    def mode_high(self, t):
        """Bits 5:4 of MR1 that the timing entry gives (row +0x1d)."""
        return t[46] >> 6 if self.mr_high_alt else t[46] >> 4 & 3


class Switch(Script):
    """One switch. The methods from stop_framebuffer to start_framebuffer are the phases of the script, in stock's order."""

    def __init__(self, tables, regs, state, source, trained):
        super().__init__(regs)
        self.t, self.state, self.trained = tables, state, trained
        t = tables
        self.x = t.type == GDDR5X
        self.fast = bool(t.B[17] >> 7)                      # base byte 0x11 bit 7: quad data rate
        self.edc = bool(t.flags & 0x8000)
        self.klass = t.S[7] >> 2 & 3                        # kind of training; 2 = with data
        self.source = source
        self.volt_settle_ns = 0
        self.raised = {}

    # ---- values from the tables

    def apply(self, value, reg, mask):
        """The bits of `mask` that the tables give for this register (memprog); the others stay."""
        m, v = self.t.table.get(reg, (0, 0))
        return value.put(mask & m, v)

    def entry_word(self, reg):
        return self.t.table[reg][1]

    # ---- phases

    def stop_framebuffer(self):
        t, S, B = self.t, self.t.S, self.t.B
        if self.state["display"]:                           # a card without a display engine has no display object
            for text in ("op0b(0x62c040)", "op22(0xa)", "op0b(0x616340)", "op22(0xb)", "op34(0xc)"):
                self.plain(text, "tell the display side that the frame buffer stop is coming", "_nv056276rm")
        else:
            self.plain("op34(0xa)", "tell the frame buffer stop is coming", "_nv056276rm")
        self.plain("op20(0x1, 0x0)", "stop the frame buffer", "_nv056276rm")
        if self.state["stop_delay_us"]:
            self.delay(self.state["stop_delay_us"] * 1000, "registry delay after the stop")
        self.early_mode_register()
        for g in t.lines:                                   # FBVREF: off before the switch, on after it
            if g[3].startswith("FBVREF") and not S[2] & 8:
                self.line(g, "memory VREF for the target row (strap byte 2 bit 3 is 0): set before the switch", 20000)
        r200 = FB + 0x200
        v = self.now(r200)
        self.keep_200_bit11 = v.put(1 << 11, B[8] << 11) if t.any(lambda b, s, _: b[8] & 1) else v
        self.cache[r200] = v
        self.update(r200, v.clear(0x800), "turn off 200 bit 11 for the switch")
        self.update(r200, self.now(r200).clear(0x20000000), "turn off EDC replay (200 bit 29)")
        v = self.old(FB + 0x914).andor(0x3e9cffff, 0xc0000)
        self.training_control(v, "stop periodic training")

    def training_control(self, value, why, fn="_nv045649rm"):
        self.write(FB + 0x910, value, why, fn)
        self.write(FB + 0x914, value, why, fn)

    def pads_off(self):
        """_nv045229rm: before the memory voltage changes, 0xe00 bit 0 on and 0x824 down to the bits of the clock table header."""
        why = "pads for the voltage change (Memory Clock Table header bytes 8 to 11)"
        self.write(FB + 0xe00, self.old(FB + 0xe00).set(1), why, "_nv045229rm", cache=False)
        self.write(FB + 0x824, self.now(FB + 0x824).andor(self.t.pads_kept, 0), why, "_nv045229rm", cache=False)

    def pads_on(self):
        self.write(FB + 0x824, self.now(FB + 0x824), "pads as before the voltage change", cache=False)
        self.write(FB + 0xe00, self.old(FB + 0xe00), "pads as before the voltage change", cache=False)

    def line(self, g, why, trigger_ns=None, pads=False):
        """A memory voltage GPIO line. Returns after the trigger."""
        reg, mask, value = g[0], g[1], g[2]
        new = self.now(reg).put(mask, value)
        different = new.differs(self.now(reg))
        for _ in self.when(different, "0x%06x differs" % reg, new.needs):
            if pads:
                self.pads_off()
            self.write(reg, new, why, cache=False)
            self.write(0x00d604, 1, "apply the GPIO change")
            if trigger_ns:
                self.delay(trigger_ns, "VREF settle time, a constant of stock")
        self.cache[reg] = new
        return different

    def mr1(self):
        """The two MR1 (0x330) values of the switch: the one before self refresh and the final one (_nv044286rm)."""
        t, T = self.t, self.t.T
        current = self.old(FB + 0x330).set(0x100000)
        high = t.mode_high(T)
        use_low = t.any(lambda b, s, x: x[47] & 3)
        use_mid = t.any(lambda b, s, x: x[46] & 7)
        use_high = t.any(lambda b, s, x: t.mode_high(x))
        first = final = current
        if t.any(lambda b, s, x: s[1] >> 5 & 1):            # use bit 0: bit 7 from strap byte 1 bit 5 (_nv044289rm)
            final = current.put(0x80, 0 if t.S[1] >> 5 & 1 else 0x80)
            # GDDR5: the first value can lose bit 7 but not get it (_nv044288rm). GDDR5X: only the final value changes
            if not self.x: first = first.put(0x80, 0) if t.S[1] >> 5 & 1 else first
        if use_high:
            if high != 3: first = first.put(0x30, high << 4)
            final = final.put(0x30, high << 4)
        if use_mid:
            if T[46] & 3: first = first.put(0xc, T[46] << 2)
            final = final.put(0xc, T[46] << 2)
        if use_low:
            final = final.put(3, T[47])
        return current, first, final

    def early_mode_register(self):
        current, first, _ = self.mr1()
        self.cache[FB + 0x330] = current
        self.update(FB + 0x330, first, "MR1: the bits that the target row needs before self refresh", old=current)

    def self_refresh_in(self):
        t = self.t
        self.write(FB + 0x210, 0, "turn off refresh by the controller")
        self.delay(1000, "constant")
        self.write(FB + 0x310, 1, "sequence command")
        self.delay(1000, "constant")
        r348, r200 = FB + 0x348, FB + 0x200
        before = start = self.old(r348)
        if t.early_348 and not t.S[1] >> 6 & 1 and t.any(lambda b, s, x: s[1] >> 6 & 1): start = before.clear(8)
        new = start.clear(0x300).put(0x100, 0 if t.S[8] >> 7 & 1 else 0x100)
        self.cache[r348] = start
        different = new.differs(before)
        for _ in self.when(different, "0x%06x differs" % r348, before.needs):
            self.write(r348, new, "348 bit 8 from strap byte 8 bit 7; Micron memory: bit 3 off if the target row has it off", cache=False)
        v = self.now(r200)
        self.write(r200, v.set(0x80000000), "start self refresh entry", cache=False)
        self.write(FB + 0x314, 1, "sequence command")
        self.write(r200, v.clear(0x80000000), "end self refresh entry")
        self.write(FB + 0x90, 0x61, "memory command")
        self.write(FB + 0x90, 0xc000007f, "memory enters self refresh")
        self.delay(1000, "constant")
        self.burst_delay(0)

    def burst_delay(self, byte):
        for reg in (FB + 0x698, FB + 0x69c):
            self.write(reg, byte * 0x01010101, "strap byte 4 in each lane (0 for training kind 1)", "_nv044273rm")

    def prepare_clock(self):
        """0x824 and 0xd40 for the new row."""
        t, S, B = self.t, self.t.S, self.t.B
        r824 = FB + 0x824
        v = self.old(r824)
        self.cache[r824] = v
        if t.maxwell:                                       # one write
            new = self.merge_824(self.taps(v.set(0x30000)), second=True, arrival=False)
            self.d40()
            self.update(r824, new.clear(8), "table bits of the target row, before the clock change")
            return
        bit28, bit29 = B[17] >> 4 & 1, B[17] >> 5 & 1
        if self.t.target == 2:
            v = v.set(0x10000 * bit28 | 0x20000 * bit29)
        else:
            v = v.set(0x10000 * (not bit28) | 0x20000 * (not bit29))
        self.update(r824, v, "delay line setup from base byte 0x11 bits 4, 5")
        if self.t.target != 2:
            self.byte_delays(bit28, bit29)
        v = v.set(0x800807e0)
        v = self.merge_824(v, second=False, arrival=False)
        self.update(r824, v, "all delay taps on, training kind bits", "_nv020539rm")
        if self.t.target != 2:
            v = self.taps(v)
        v = self.merge_824(v, second=True, arrival=False)
        self.d40()
        v = self.fb_978(v)
        self.update(r824, v, "table bits of the target row")

    def taps(self, v):
        """_nv020539rm(1): strap byte 3 bits 5:4 and 7:6 each turn one of four taps off."""
        return self.apply(v, FB + 0x824, 0x800807e0)

    def merge_824(self, v, second, arrival):
        """_nv045937rm: the bits of 0x824 that depend on the training kind."""
        if self.t.maxwell:
            return self.merge_824_maxwell(v, second)
        if self.klass == 2:
            v = v.put(2, 0 if arrival or second is None else 2)
        else:
            v = v.set(2)
        if not second:
            if not self.t.S[2] >> 7 & 1: v = v.set(0x3000000)
            if self.klass == 2: v = v.set(0x74000000)
        else:
            if self.t.S[2] >> 7 & 1: v = v.clear(0x3000000)
            if self.klass != 2:
                busy = self.old(FB + 0x978).any(0x800000)
                if busy is None:
                    v = Word(v.v & ~0x14000000, v.k & ~0x60000000 | 0x14000000, v.needs | {"0x9a0978"})
                else:
                    v = v.clear(0x60000000 if busy else 0x20000000)
                v = v.clear(0x14000000)
        return v

    def merge_824_maxwell(self, v, second):
        """_nv045936rm: bits 13, 14, 24, 25 follow strap bits; the training kind picks 0x74000000 or bits 0, 1."""
        S = self.t.S
        own = (0x2000 * (S[2] >> 6 & 1)) | (0x4000 * (S[7] >> 4 & 1)) | (0x3000000 * (S[2] >> 7 & 1))
        if not second:
            return v.set((0x3006000 & ~own) | (0x74000000 if self.klass == 2 else 3))
        v = v.clear(own)
        if self.klass == 2:
            return v.clear(3)
        busy = self.old(FB + 0x978).any(0x800000)     # GDDR5 types of this branch
        if busy is None:
            return Word(v.v, v.k & ~0x60000000, v.needs | {"0x9a0978"}).clear(0x14000000)
        return v.clear(0x60000000 if busy else 0x20000000).clear(0x14000000)

    def d40(self):
        reg = FB + 0xd40
        m, value = self.t.table.get(reg, (0, 0))
        v = self.old(reg)
        self.update(reg, v.put(m, value), "strap byte 8 bit 6", old=v)

    def fb_978(self, v):
        busy = self.old(FB + 0x978).any(0x800000)
        if busy is None:
            v = Word(v.v, v.k & ~0x40000, v.needs | {"0x9a0978"})
        elif busy:
            v = v.set(0x40000)
        return v.clear(8)

    def byte_delays(self, bit28, bit29):
        """_nv045908rm: base byte 0x11 bits 4 and 5."""
        for reg, bit in ((FB + 0x1f38, bit29), (FB + 0x1f34, bit28)):
            self.write(reg, self.old(reg).put(0x10000, 0 if bit else 0x10000), "base byte 0x11 bits 4, 5", "_nv045908rm")
        v = self.old(FB + 0xd34).andor(0x77ffffff, bit28 << 27 | bit29 << 31)
        self.write(FB + 0xd34, v, "base byte 0x11 bits 4, 5", "_nv045908rm")

    # ---- the clock

    def switch_clock(self):
        source, target = self.source, self.t.target
        divider = self.old(0x132040)
        for _ in self.when(divider.any(0x10000), "0x132040 bit 16 is 1", divider.needs):
            self.write(0x132040, divider.clear(0x10000), "the reference divider of the present clock goes off", cache=False)
        has_voltage = self.t.differ(lambda b, s, _: s[2] >> 2 & 1)
        if source == 2:
            if target != 2:
                self.leave_dram_pll()
            if has_voltage:
                self.voltage()
            elif target != 2:
                self.settle_or_132040()
            if target == 2:
                self.stay_dram_pll()
        else:
            if target != 2:
                self.pll_source(source, target)
                self.reference_mux(target, changed_only=False)
            self.voltage()
            if target == 2:
                self.enter_dram_pll(source)

    def voltage(self):
        used, settle, changed = False, 0, False
        if self.t.differ(lambda b, s, _: s[2] >> 2 & 1):
            for g in self.t.lines:
                if g[3].startswith("FBVDDQ"):
                    used = True
                    changed = self.line(g, "memory voltage from strap byte 2 bit 2", pads=bool(self.t.pads_kept))
                    if changed is not False:
                        settle = self.t.settle_us
        self.settle_or_132040(settle)
        if self.t.pads_kept:
            for _ in self.when(changed, "the memory voltage line changes", ()):
                self.pads_on()
        if used:
            self.voltage_done = True
            if self.t.settle_reg:
                v = self.old(0x100750)
                self.write(0x100750, v.set(8), "pulse 0x100750 bit 3 after the voltage (clock table header byte 6 bit 2)", "_nv045557rm")
                self.write(0x100750, v.clear(8), "end of the pulse", "_nv045557rm")

    def settle_or_132040(self, settle_us=0):
        t = self.t
        if (t.S[2] >> 6 & 1 or t.S[7] >> 4 & 1) and t.target != 2:   # row +8 & 0x4400
            v = self.old(0x132040)
            up = self.state["boundary_khz"] < t.khz
            new = v.andor(0xeffeffff, 0x10000) if up else v.andor(~0x10000 & ALL, 0x10010000)
            new = new.put(0x20000, 0x20000 if t.target == 0 else 0)
            self.write(0x132040, new, "reference divider of the reference PLL (strap byte 2 bit 6 or byte 7 bit 4)")
            self.delay((settle_us + 20) * 1000, "20 us and the voltage settle time")
        elif settle_us:
            self.delay(settle_us * 1000, "voltage settle time: Memory Clock Table header byte 7, in us")

    def pll_source(self, source, target):
        """_nv012780rm: move the memory clock mux (0x1373f4) away and program the PLLs."""
        reg = 0x1373f4
        s = self.now(reg)
        why = "clock mux: "
        fn = "_nv012780rm"
        if source == 1:
            w = s.set(0x10000)
        else:
            w = s.set(0x1100)
            self.update(reg, w, why + "enable the bypass paths", fn, old=s)
            s = w
        x = w.set(0x10)
        self.update(reg, x, why + "bypass on", fn, old=s)
        y = w.andor(~3 & ALL, 0x10)
        self.update(reg, y, why + "select the bypass source", fn, old=x)
        y = w.andor(0xffffffec, 0)
        self.write(reg, y, why + "leave the present PLL", fn)
        if target == 2:
            self.refpll_if_needed()
            z = w.andor(0xfffeffec, 0)
            self.update(reg, z, why + "reference PLL ready", fn, old=y)
            self.drampll()
            v3, x4 = z, z.set(0x1100)
        else:
            en = self.old(0x132000)
            if self.t.maxwell:                          # Pascal (HAL +0x6e8) turns it off by bit 1 instead
                for _ in self.when(en.any(1), "0x132000 bit 0", en.needs):
                    self.write(0x132000, en.clear(1), "DRAM PLL off", fn)
            for _ in self.when(False if self.t.maxwell else None if en.any(2) is None else not en.any(2), "0x132000 bit 1 is 0", en.needs):
                self.write(0x132000, en.clear(1), "DRAM PLL off", "_nv020714rm")
                self.write(0x132000, en.andor(~1 & ALL, 2), "DRAM PLL off, 132000 bit 1", "_nv020714rm")
            self.refpll_if_needed()
            v3, x4 = y, y.set(0x10100)
        self.update(reg, x4, why + "select the new source", fn, old=v3)
        u = x4.set(0x10)
        self.update(reg, u, why + "keep the bypass on", fn, old=x4)
        self.cache[reg] = u

    def mux_done(self, target):
        """_nv012781rm."""
        reg = 0x1373f4
        s = self.now(reg)
        fn = "_nv012781rm"
        if target == 2:
            a, b = s.andor(~3 & ALL, 2), s.andor(0xffffeefc, 2)
        else:
            a, b = s.andor(~3 & ALL, 1), s.andor(0xfffefffc, 1)
        self.write(reg, a, "clock mux: run from the new PLL", fn)
        self.write(reg, b, "clock mux: bypass off", fn)

    def refpll_if_needed(self):
        """Stock leaves the reference PLL as it is if it already has the settings of the target (_nv020072rm). It reads
        them at 0x131c24 to 0x131c34, not at 0x132024."""
        target = self.t.table
        pairs = [(self.old(0x131c24), target[0x132024]), (self.old(0x131c30), target[0x132030]), (self.old(0x131c34), target[0x132034]),
                 (self.old(0x131c2c), (0x200, 0x200 if self.t.B[17] & 1 else 0))]
        different = any((old.v ^ value) & mask & old.k for old, (mask, value) in pairs)
        needs = frozenset().union(*(old.needs for old, _ in pairs))
        truth = True if different else None if needs else False
        for _ in self.when(truth, "the reference PLL does not have the target settings", needs):
            self.refpll()

    def refpll(self):
        """_nv020853rm: program the reference PLL. Values that stock reads before the switch are the base of each write."""
        fn = "_nv020853rm"
        r20, r2c, r28 = self.old(0x132020), self.old(0x13202c), self.old(0x132028)
        v20 = r20.clear(5)
        self.update(0x132020, v20, "reference PLL off", fn, old=r20)
        self.write(0x137320, 0, "reference PLL input select", fn)
        spread = self.t.B[17] & 1
        new28 = r28.andor(0xfff3ffff, 0x80000)
        new2c = r2c.put(0x100, 0x100).put(0x200, 0)
        for reg, what in ((0x132030, "sigma-delta and spread step"), (0x132034, "spread limits"), (0x132024, "M, N, P")):
            old = self.old(reg)
            m, v = self.t.table[reg]
            self.update(reg, old.put(m, v), "reference PLL " + what, fn, old=old)
        if not self.t.maxwell:
            self.update(0x13202c, new2c, "reference PLL spread off", fn, old=r2c)
        self.write(0x132028, new28, "reference PLL lock detector", fn)
        on = v20.set(1)
        self.write(0x132020, on, "reference PLL on", fn)
        for _ in self.when(on.any(0x10), "0x132020 bit 4", on.needs):
            self.write(0x132020, on.clear(0x10), "clear 132020 bit 4", "_nv020668rm")
        self.poll(0x137390, 0x20000, 0x20000, 0xfa00 // 1000, "reference PLL lock", "_nv020668rm")
        if spread and not self.t.maxwell:
            self.write(0x13202c, new2c.set(0x200), "spread on (base byte 0x11 bit 0)", fn)
        self.write(0x132028, new28.put(0xc0000, r28.get(0xc0000) or 0) if r28.get(0xc0000) is not None else new28.clear(0xc0000),
                   "restore the lock detector", "_nv021103rm")

    def drampll(self):
        """_nv020830rm: program the DRAM PLL."""
        fn = "_nv020830rm"
        v = self.old(0x132000).set(0x80000000)
        if self.source != 2:
            v = v.clear(2)      # stock clears bit 1 with a CPU write while it builds the script (_nv020714rm)
        enabled = v.any(0x10000)
        for _ in self.when(None if enabled is None else not enabled, "0x132000 bit 16 is 0", v.needs):
            self.write(0x132000, v.set(2), "power up", fn)
            self.write(0x132000, v.clear(2), "power up", fn)
            self.delay(5000, "constant", fn)
        v = v.clear(1)
        self.write(0x132000, v, "DRAM PLL off", fn)
        old = self.old(0x132004)
        m, value = self.t.table[0x132004]
        coefficient = Word(old.v & 0xefc00000 | value | 0x10000, old.k | 0x103fffff, old.needs)
        self.update(0x132004, coefficient, "DRAM PLL M, N", fn, old=old)
        self.write(0x132000, v.set(1), "DRAM PLL on", fn)
        self.poll(0x137390, 2, 2, 0xfa00 // 1000, "DRAM PLL lock", "_nv020668rm")

    def reference_mux(self, target, changed_only):
        """1373ec, the clock mux and 0x800 of a switch to the reference PLL."""
        t, S = self.t, self.t.S
        a, b = S[3] >> 4 & 3, S[3] >> 6
        if t.differ(lambda _, s, __: s[3] >> 4):
            v = self.now(0x1373ec).put(0x30000, a << 16)
            if changed_only: self.update(0x1373ec, v, "divider from strap byte 3 bits 5:4")
            else: self.write(0x1373ec, v, "divider from strap byte 3 bits 5:4")
        self.mux_done(target)
        r800 = FB + 0x800
        v = self.now(r800).put(0x30, (a ^ b) << 4)
        if changed_only: v = v.set(4)
        self.update(r800, v, "strap byte 3 bits 5:4 xor 7:6")

    def leave_dram_pll(self):
        t = self.t
        r808, r200, r800, r830 = FB + 0x808, FB + 0x200, FB + 0x800, FB + 0x830
        self.update(r808, self.now(r808).clear(0x80000), "808 bit 19 off: leave the DRAM PLL")
        self.update(r200, self.now(r200).andor(0xc7ffffff, 0x808000), "200 mode bits for the reference PLL")
        self.update(r800, self.now(r800).set(4), "800 bit 2 on")
        start = self.now(r830)
        v = start.andor(0xf0efffff, 0x1040010)
        v = self.pll_830(v).clear(0x8000)
        self.update(r830, v, "clock tree setup before the PLL change", old=start)
        self.write(r830, v.andor(0xf0ffffff, 0), "clock tree release")
        self.pll_source(2, t.target)
        v = self.now(0x1373f0)
        self.update(0x1373f0, v.andor(~2 & ALL, 1), "memory clock from the reference PLL")
        self.reference_mux(t.target, changed_only=True)
        start = self.now(r830)
        v = self.pll_830(start.andor(0xdf3fffff, 0x240001)).andor(0xf0ffffff, 0)
        self.update(r830, v, "clock tree for the reference PLL", old=start)

    def pll_830(self, v):
        """_nv021171rm: base byte 8 bits 3:2."""
        code = self.t.B[8] >> 2 & 3
        return v.put(0x30000, {0: 0, 1: 1, 2: 2, 3: 3}[code] << 16)

    def stay_dram_pll(self):
        t = self.t
        r800 = FB + 0x800
        self.write(r800, self.now(r800).clear(4), "800 bit 2 off")
        self.pll_source(2, 2)
        if t.differ(lambda _, s, __: s[3] >> 4):
            self.write(0x1373ec, self.now(0x1373ec).put(0x30000, (t.S[3] >> 4 & 3) << 16), "divider from strap byte 3 bits 5:4")
        self.mux_done(2)
        v = self.now(r800).put(0x30, ((t.S[3] >> 4 ^ t.S[3] >> 6) & 3) << 4).andor(0xffffffcb, 0)
        self.update(r800, v, "strap byte 3 bits 5:4 xor 7:6")
        self.arrive()

    def enter_dram_pll(self, source):
        t = self.t
        r808, r200, r800, r830 = FB + 0x808, FB + 0x200, FB + 0x800, FB + 0x830
        if self.edc and (not self.x or self.fast):
            self.write(r200, self.now(r200).set(0x18000000), "EDC on before the DRAM PLL")
        self.write(r800, self.now(r800).clear(4), "800 bit 2 off")
        self.write(0x1373f0, self.now(0x1373f0).set(2), "memory clock path of the DRAM PLL")
        self.write(r830, self.now(r830).andor(0xff7ffffe, 0x408010), "clock tree setup before the PLL change")
        self.pll_source(source, 2)
        if t.differ(lambda _, s, __: s[3] >> 4):
            self.write(0x1373ec, self.now(0x1373ec).put(0x30000, (t.S[3] >> 4 & 3) << 16), "divider from strap byte 3 bits 5:4")
        self.write(0x1373f0, self.now(0x1373f0).andor(~1 & ALL, 2), "memory clock from the DRAM PLL")
        self.mux_done(2)
        v = self.now(r800).put(0x30, ((t.S[3] >> 4 ^ t.S[3] >> 6) & 3) << 4).andor(0xffffffcb, 0)
        self.update(r800, v, "strap byte 3 bits 5:4 xor 7:6")
        self.write(r808, self.now(r808).set(0x80000), "808 bit 19 on: DRAM PLL")
        self.write(r200, self.now(r200).andor(0xffff7fff, 0x800000), "200 mode bits for the DRAM PLL")
        self.arrive()

    def arrive(self):
        """The Pascal block after a change to the DRAM PLL."""
        if self.t.maxwell:
            return
        r824, r808 = FB + 0x824, FB + 0x808
        v = self.merge_824(self.now(r824), second=False, arrival=True)
        self.update(r824, v, "training kind bits at the new clock", "_nv045937rm")
        self.update(r808, self.now(r808).andor(0xffcfffff, 0x200000).andor(0xfc3fffff, 0x2800000), "808 fields on for the DRAM PLL", "_nv045833rm")
        self.update(r824, self.taps(self.now(r824)), "delay taps of the target row", "_nv020539rm")
        self.byte_delays(self.t.B[17] >> 4 & 1, self.t.B[17] >> 5 & 1)
        self.wait(300, "constant", "_nv056270rm")

    # ---- after the clock

    def after_clock(self):
        t, S = self.t, self.t.S
        row_8800 = S[2] >> 7 & 1 and S[7] >> 6 & 1
        reg = FB + 0x65c
        slot = t.script_slot(self.state["slot_at_load"], self.state["load_mhz"])
        if slot is None:
            raise Refused("no script slot for the target row: stock stops the switch here (_nv045445rm)")
        self.write(reg, self.old(reg).put(0xff, slot * 0x11), "memory script slot of the row (base byte 0x11 bits 3:2)", "_nv045816rm")
        r670 = FB + 0x670
        if row_8800:
            self.write(r670, self.old(r670).set(0x80000000), "strap byte 2 bit 7 and byte 7 bit 6")
        r694, r60c = FB + 0x694, FB + 0x60c
        v60c = self.old(r60c)
        if self.klass == 1: self.burst_delay(0)
        elif self.klass == 0: self.burst_delay(S[4])
        if t.target != 2:
            d = S[4]
            self.write(r694, self.old(r694).andor(0x00ff00ff, d << 8 | d << 24), "strap byte 4 in bytes 1 and 3")
            new = v60c.clear(0x80)
        else:
            new = v60c.put(0x80, 0x80 if S[8] >> 4 & 1 else 0)
        self.update(r60c, new, "60c bit 7", old=v60c)
        r824 = FB + 0x824
        v = self.now(r824)
        if t.target != 2 or t.maxwell:
            v = self.merge_824(v, second=False, arrival=False)
        if not getattr(self, "voltage_done", False) and t.settle_reg:
            old = self.old(FB + 0xed4)
            self.write(FB + 0xed4, old.set(0x40000000), "pulse 9a0ed4 bit 30 (no voltage step in this switch)", "_nv044710rm")
            self.write(FB + 0xed4, old.clear(0x40000000), "end of the pulse", "_nv044710rm")
        v = v.clear(0x30000)
        busy = self.old(FB + 0x978).any(0x800000)
        if busy: v = v.clear(0x40000)
        self.update(r824, v, "clear the switch bits of 824")
        # a chip function: GP107 has its own, with a longer wait
        gp107 = t.family == "GP107"
        if not t.maxwell:
            self.wait(500 if gp107 else 300, "constant", "_nv045316rm" if gp107 else "_nv045315rm")
        if row_8800:
            self.delay(10000, "constant")
            self.write(r670, self.old(r670).clear(0x80000000), "end 670 bit 31")

    def timing(self):
        """_nv045801rm / _nv045800rm."""
        if self.x and not self.fast: self.r590()
        self.timing_main()
        if self.x and self.fast: self.r590()
        self.timing_tail()

    def r590(self):
        reg = FB + 0x590
        old = self.old(reg)
        self.update(reg, self.apply(old, reg, 1 << 17), "quad data rate select", "_nv045801rm", old=old)

    def timing_main(self):
        t, S, B, T = self.t, self.t.S, self.t.B, self.t.T
        fn = "_nv045800rm"
        r82c, r830, r808, r604 = FB + 0x82c, FB + 0x830, FB + 0x808, FB + 0x604
        old = self.old(r82c)
        self.cache[r82c] = old
        self.update(r82c, old.put(0x100000, (S[8] & 1) << 20), "strap byte 8 bit 0", fn)
        start = self.now(r830)
        v = start.put(0x7000, (S[8] >> 1 & 1) << 14 | (S[8] >> 2 & 3) << 12)
        self.update(r830, v, "strap byte 8 bits 3:1", fn, old=start)
        start808 = self.now(r808)
        n808 = start808.clear(0x300000).put(0x200000, 0 if S[1] >> 2 & 1 else 0x200000)
        n808 = n808.clear(0x3c00000).put(0x2800000, 0 if S[7] >> 7 & 1 else 0x2800000)
        r100770, r100778 = 0x100770, 0x100778
        old770, old778 = self.old(r100770), self.old(r100778)
        n604 = self.now(r604)
        n770, n778 = old770, old778
        if t.any(lambda b, s, _: s[2] & 3):
            n604 = n604.put(0x300, S[2] << 8)
            n770 = n770.put(3, S[10] >> 4)
        if t.any(lambda b, s, _: s[1] >> 4 & 1):
            n770 = n770.put(4, S[1] >> 4 << 2)
        if t.maxwell:                                       # the table has the FB hub bits of the row
            n770, n778 = self.apply(n770, r100770, 0x7), self.apply(n778, r100778, 0x777)
        low_nibble = bool(B[8] >> 2 & 3)
        if not S[3] >> 4:
            n808 = n808.clear(0x40000000)
            if low_nibble: n808 = n808.andor(~0x20 & ALL, 0x8000004)
        else:
            n808 = n808.clear(0x4000000)
            if low_nibble:
                n808 = n808.andor(0xf3fffffb, 0x8000000).put(0x20, 0x20 if S[7] >> 7 & 1 else 0)
        if t.maxwell:
            n808 = self.apply(n808, r808, 0x30000000)       # bits that only Maxwell has
        r614, r610, r1373f8, r224 = FB + 0x614, FB + 0x610, 0x1373f8, FB + 0x224
        old614, old610 = self.old(r614), self.old(r610)
        n614, n610 = old614, old610
        n1373f8 = self.now(r1373f8)
        if t.any(lambda b, s, _: s[1] & 1):
            on = bool(S[1] & 1)
            n614 = n614.put(0x100, 0x100 if on else 0)
            n778 = n778.put(0x80000000, 0x80000000 if on else 0)
            mask = self.state["fbp_mask"]
            if mask is None:
                n1373f8 = Word(n1373f8.v, n1373f8.k & 0xaaaaaaaa, n1373f8.needs | {"fbp_mask"})
            else:
                bits = sum(1 << 2 * i for i in range(16) if mask >> i & 1)
                n1373f8 = n1373f8.put(bits, bits if on else 0)
        if t.any(lambda b, s, _: s[1] >> 1 & 1):
            n610 = n610.put(0x100, 0x100 if S[1] >> 1 & 1 else 0)
        if t.any(lambda b, s, x: x[47] >> 2):
            field = (T[47] >> 5) << 16 | (T[47] >> 2 & 7) << 12
            n610, n614 = n610.put(0x77000, field), n614.put(0x77000, field)
            n778 = n778.put(0x77, (T[47] >> 2 & 7) | (T[47] >> 5) << 4)
        if t.any(lambda b, s, x: x[48] & 7):
            n610, n614 = n610.put(0x70000000, T[48] << 28), n614.put(0x70000000, T[48] << 28)
            n778 = n778.put(0x700, T[48] << 8)
        old248 = self.old(FB + 0x248)
        new248 = self.timing_word(FB + 0x248)
        for _ in self.when(None if new248 is None else True):
            self.update(FB + 0x248, new248, "timing word 248", fn, old=old248)
        for off in (0x290, 0x294, 0x298, 0x29c, 0x2a0, 0x2a4, 0x2a8, 0x2ac, 0x2cc, 0x2e8):
            reg = FB + off
            old = self.old(reg)
            self.update(reg, self.timing_word(reg), "timing word %x of the row's Memory Tweak entry" % off, fn, old=old)
        self.mode_200()
        self.update(r604, n604, "strap byte 2 bits 1:0", fn)
        self.update(r614, n614, "strap byte 1 bit 0, timing bytes 47, 48", fn, old=old614)
        self.update(r610, n610, "strap byte 1 bit 1, timing bytes 47, 48", fn, old=old610)
        self.cache[r808] = start808
        self.update(r808, n808, "808 fields of the target row", fn)
        v = self.now(0x1373ec)
        self.cache[0x1373ec] = v
        self.update(r1373f8, n1373f8, "clock per partition (strap byte 1 bit 0)", fn)
        if t.any(lambda b, s, _: s[3] & 0xf):
            self.write(FB + 0x870, (S[3] & 0xf) * 0x11111111, "strap byte 3 bits 3:0", fn)
        changed = None if (n770.k & old770.k & 4) == 0 else bool((n770.v ^ old770.v) & 4)
        if n770 is old770: changed = False
        for _ in self.when(changed, "0x100770 bit 2 changes", n770.needs):
            v = self.old(0x100750)
            self.write(0x100750, v.set(8), "100770 bit 2 changes: stop refresh of the FB hub", fn)
            self.write(0x100710, 0, "start of the hub flush", fn)
            self.poll(0x100710, 0x80000000, 0x80000000, 200, "hub flush done", fn)
        self.update(r100770, n770, "strap byte 10 bits 5:4, strap byte 1 bit 4", fn, old=old770)
        self.update(r100778, n778, "FB hub copy of the 610 fields", fn, old=old778)
        r250, r24c = FB + 0x250, FB + 0x24c
        old250 = self.old(r250)
        v = old250.put(0x3f0, (T[44] & 0x3f) << 4)
        self.update(r250, v, "timing byte 0x2c bits 5:0", fn, old=old250)
        old = self.old(r24c)
        self.update(r24c, self.apply(old, r24c, 0x7f000000), "larger of timing word 248 and timing bytes 0x2c, 0x2d", fn, old=old)
        old = self.old(r224)
        self.update(r224, old.put(0x1f0000, (T[48] >> 3) << 16), "timing byte 0x30 bits 7:3", fn, old=old)
        if t.maxwell:
            old = self.old(FB + 0xec4)
            self.update(FB + 0xec4, self.apply(old, FB + 0xec4, 0x41e0f07), "timing bytes 0x31 and 0x32", "_nv045967rm", old=old)
        else:
            old = self.old(FB + 0x1f30)
            self.update(FB + 0x1f30, old.put(0xe00, (T[50] >> 4 & 7) << 9), "timing byte 0x32 bits 6:4", "_nv045698rm", old=old)
            old = self.old(FB + 0xec8)
            self.update(FB + 0xec8, old.put(0x20, (T[50] >> 7) << 5), "timing byte 0x32 bit 7", "_nv045698rm", old=old)

    def timing_word(self, reg):
        return Word(self.entry_word(reg))

    def mode_200(self):
        """_nv045735rm."""
        t, S = self.t, self.t.S
        r200 = FB + 0x200
        v = self.now(r200).put(0x1000, 0 if S[1] >> 3 & 1 else 0x1000)
        if t.any(lambda b, s, _: s[8] >> 5 & 1):
            v = v.put(0x1000000, (S[8] >> 5 & 1) << 24)
        if self.x:
            v = v.andor(0xfff7ffff, 3) if self.fast else v.andor(0xfffffffc, 0x80002)
        self.update(r200, v, "200 bits 12, 24 (strap byte 1 bit 3, byte 8 bit 5)", "_nv045735rm")

    def timing_tail(self):
        """_nv045801rm after _nv045800rm."""
        t, S, B, T = self.t, self.t.S, self.t.B, self.t.T
        fn = "_nv045801rm"
        reg = FB + 0x8e0
        if not t.maxwell:
            self.write(reg, self.apply(self.old(reg), reg, 0xff), "memory script slot of the row (base byte 0x13)", "_nv045714rm")
        b00 = self.old(FB + 0xb00)
        for off in () if t.maxwell else (0x390, 0x394, 0x508):
            reg = FB + off
            old = self.old(reg)
            new = Word(self.t.table[reg][1] & (~1 if off == 0x390 else ALL))
            self.update(reg, new, "timing word %x" % off, fn, old=old)
        if not t.maxwell:
            self.update(FB + 0xb00, b00.andor(0x8080ffff, 0x22220000), "constant", fn, old=b00)
        if self.edc:
            r250 = FB + 0x250
            start = self.now(r250)
            self.update(r250, start.put(0xf, T[51]), "timing byte 0x33 bits 3:0 (EDC boards)", fn, old=start)
        if not t.maxwell:
            old = self.old(FB + 0x2f4)
            self.update(FB + 0x2f4, Word(self.t.table.get(FB + 0x2f4, (ALL, 0))[1]), "timing word 2f4 (0 if the entry has no dword 16)", fn, old=old)
        if self.x:
            self.data_rate_pads()

    def data_rate_pads(self):
        fn = "_nv045801rm"
        start = self.now(FB + 0x82c)
        if self.fast:
            v82c = start.set(0x208000 if self.edc else 0x8000)
        else:
            v82c = start.clear(~0xffdf7fff & ALL)
        self.update(FB + 0x82c, v82c, "data rate pads", fn)
        high = 0x33330000 if self.fast else 0x55550000
        b04, b14 = self.old(FB + 0xb04), self.old(FB + 0xb14)
        self.update(FB + 0xb04, b04.put(0xffff0000, high), "data rate pads", fn, old=b04)
        self.update(FB + 0xb14, b14.put(0xffff0000, high), "data rate pads (stock compares with the value of b04)", fn, old=b04)
        for off in (0xb08, 0xb18):
            old = self.old(FB + off)
            self.update(FB + off, old.put(0xffff0000, high), "data rate pads", fn, old=old)
        old = self.old(FB + 0x8d0)
        self.update(FB + 0x8d0, old.andor(0xff00ff00, 0xf000f if self.fast else 0x330033), "data rate pads", fn, old=old)

    def self_refresh_out(self):
        self.write(FB + 0x90, 0x4000007e, "memory leaves self refresh")
        self.delay(2000, "25 clocks (Memory Information Table) in us, plus 1 us")
        self.write(FB + 0x314, 1, "sequence command")
        self.write(FB + 0x310, 1, "sequence command")
        self.write(FB + 0x210, 0x80000000, "refresh by the controller on")
        if not self.t.maxwell:
            reg = FB + 0x390
            old = self.old(reg)
            self.update(reg, Word(self.t.table[reg][1] & ~0), "timing word 390 with bit 0", "_nv045820rm", old=old)

    def after_refresh(self):
        t, S = self.t, self.t.S
        r338 = FB + 0x338
        old = self.old(r338)
        v = old.clear(0xc00)
        limit = t.limit_mhz * 1000
        over = bool(limit) and t.khz > limit
        if not S[8] >> 4 & 1:
            if t.target != 2:
                v = v.set(0x20)
            else:
                v = (v.set(0xc00) if over else v).clear(0x20)
        elif t.target == 2:
            if self.trained:
                self.one_shot()
            v = (v.set(0xc00) if over else v).clear(0x20)
        else:
            v = v.set(0x20)
        if not t.maxwell:
            v = v.clear(0x300)
        # _nv045941rm on Maxwell: bits 8, 9 for the DRAM PLL
        if (t.target == 2 if t.maxwell else t.B[17] >> 6 & 1):
            if t.maxwell:
                v = v.clear(0x300)
            cache200 = self.now(FB + 0x200)
            drop = cache200.any(0x400000)
            busy = self.old(FB + 0x978).any(0x800000)
            if drop is None or busy is None:
                v = Word(v.v, v.k & ~0x300, v.needs | {"0x9a0200", "0x9a0978"})
            else:
                v = v.set(0x200 if drop and not busy else 0x100)
        self.update(r338, v, "338 bits of the target row, clock limit of the memory", old=old)
        if self.edc:
            self.r33c()
        if self.x and t.flags & 0x18000 == 0x18000:
            self.r4c0()

    def one_shot(self):
        """_nv044393rm, _nv044264rm: the first switch after a load of training patterns."""
        t = self.t
        if t.family not in LOAD_ONCE and not t.khz > self.state["last_train_khz"] * 101 // 100:
            return
        if self.klass == 2:
            c = self.state["train_config_data"]
            cache = self.now(FB + 0x914)
            if not c or c & 1:
                v = cache.andor(0x86f1ffff, 0xa4010000)
                r294 = FB + 0x294
                new294 = self.entry_word(r294)
                self.write(r294, new294 & 0x3ffffff | 0x24000000, "training pattern load: 294 with the load value", "_nv044264rm", cache=False)
                self.training_control(v, "load the training patterns")
                self.fbp_poll(0x7a120 // 1000, "_nv044267rm")
                self.delay(1000, "constant", "_nv044264rm")
                self.write(r294, new294, "294 back to the row's value", "_nv044264rm")
            else:
                v = cache.andor(0x86f0ffff, 0xa4000000)
            self.cache[FB + 0x914] = v

    def fbp_poll(self, timeout_us, fn):
        mask = self.state["fbp_mask"]
        if mask is None:
            for _ in self.when(None, "for each partition in fbp_mask", {"fbp_mask"}):
                self.poll(0x900974, 0xf, 0, timeout_us, "training done on each partition", fn)
            return
        for i in range(16):
            if mask >> i & 1:
                self.poll(0x900974 + 0x4000 * i, 0xf, 0, timeout_us, "training done on partition %d" % i, fn)

    def r33c(self):
        """_nv045548rm."""
        r33c, T = FB + 0x33c, self.t.T
        fn = "_nv045548rm"
        old = self.old(r33c)
        row = (T[51] & 3) << 7 | ((self.entry_word(FB + 0x2a4) & ~0xf) - 0x70 & 0x70)
        v = old.put(0x1f0, row)
        self.update(r33c, v, "EDC timing from timing bytes 0x14, 0x33", fn, old=old)
        if self.source == 2:
            if self.t.target != 2:
                self.update(r33c, v.set(0x600), "leaving the DRAM PLL: 33c bits 9, 10", fn, old=v)
        elif self.t.target == 2 and (not self.x or self.fast):
            had = old.any(0x600)
            for _ in self.when(had, "0x33c bits 9, 10 were set", old.needs):
                self.write(r33c, old.put(0x7f0, row), "entering the DRAM PLL: clear 33c bits 9, 10", fn)

    def r4c0(self):
        """_nv045542rm."""
        reg = FB + 0x4c0
        old = self.old(reg)
        fn = "_nv045542rm"
        if self.source == 2 and self.t.table.get(FB + 0x590, (0, 0))[1] & 0x20000:
            if not (self.t.target == 2 and self.fast):
                self.update(reg, old.put(0x3f, self.state["edc_4c0"]), "4c0", fn, old=old)
        elif self.t.target == 2 and self.fast:
            self.update(reg, old.put(0x3f, 0x18), "4c0", fn, old=old)

    def mode_registers(self):
        """_nv045776rm."""
        t, S, B, T = self.t, self.t.S, self.t.B, self.t.T
        fn = "_nv045776rm"
        r300, r354, r330 = FB + 0x300, FB + 0x354, FB + 0x330
        cl = self.entry_word(FB + 0x294) & 0x7f
        if t.any(lambda b, s, x: x[4] & 0x7f):
            self.write(r300, self.t.table[r300][1], "MR0: CL, WL, WR of the row", fn)
            old = self.old(r354)
            v = self.apply(old, r354, 0x223)
            self.update(r354, v, "MR8: CL, WR (and GDDR5X bits)", "_nv045791rm", old=old)
            self.delay(1000, "constant", fn)
        _, first, final = self.mr1()
        different = final.differs(first)
        for _ in self.when(different, "0x%06x differs" % r330, final.needs):
            self.write(r330, final, "MR1: all bits of the target row", fn, cache=False)
            if self.x and final.any(0x80): self.wait(2000, "after an MR1 with bit 7", "_nv056267rm")
        if self.x or t.flags & 0x40400:
            reg = FB + 0x340
            old = self.old(reg)
            v = old.clear(4) if t.flags & 0x400 else old
            if self.x or t.flags & 0x40000:
                v = v.put(0xfc0, (self.entry_word(FB + 0x290) >> 17 & 0x3f) << 6)
            self.update(reg, v, "MR4", fn, old=old)
        use35 = t.any(lambda b, s, _: s[1] >> 7)
        use53 = not self.x and t.any(lambda b, s, _: s[6])
        if use35 or use53:
            reg = FB + 0x344
            old = self.old(reg)
            v = old
            if use35: v = v.put(1, S[1] >> 7)
            if use53: v = v.put(0xff0, S[6] << 4)
            self.update(reg, v, "MR6 / MR7 from strap byte 6 and byte 1 bit 7", fn, old=old)
        reg = FB + 0x348
        old = self.old(reg)
        v = old
        if t.any(lambda b, s, _: s[1] >> 6 & 1):
            v = v.put(8, (S[1] >> 6 & 1) << 3)
        if t.any(lambda b, s, _: s[2] >> 4 & 1):
            v = v.put(0x80, (S[2] >> 4 & 1) << 7)
        if self.x:
            v = self.apply(v, reg, 0x44)
        v = v.clear(0x300).put(0x100, 0 if S[8] >> 7 & 1 else 0x100)
        self.update(reg, v, "348: strap byte 1 bit 6, byte 2 bit 4, byte 8 bit 7", "_nv045791rm", old=old)

    def restore(self):
        for g in self.t.lines:
            if g[3].startswith("FBVREF") and self.t.S[2] & 8:
                self.line(g, "memory VREF for the target row (strap byte 2 bit 3 is 1): set after the switch", 20000)
        r200 = FB + 0x200
        v = self.now(r200)
        self.write(r200, v.set(0x80000000), "end self refresh", "_nv044698rm", cache=False)
        self.write(FB + 0x318, 1, "sequence command", "_nv044698rm")
        self.write(r200, v.clear(0x80000000), "end self refresh", "_nv044698rm")
        self.delay(1000, "constant", "_nv044698rm")

    def training(self):
        """_nv044269rm: the training round after the switch."""
        t, S = self.t, self.t.S
        st = self.state
        reg = FB + 0x978
        old = self.old(reg)
        v = old.andor(0xfffbfeff, 0x8b) if self.edc and self.fast else old.andor(0xfffbfe7f, 0xb)
        if self.klass == 1:
            v = v.clear(0x2004).clear(0x4000)
        elif self.klass == 2:
            v = v.andor(0xffff9fff, 4)
            if S[7] >> 5 & 1 and st["retrain_once"]:
                v = old.andor(0xfffbfeff, 0x8b) if self.edc and self.fast else old.andor(0xfffbfe7f, 0xb)
                v = v.andor(0xffff9fff, 0x104)
            v = v.set(0x40000)
        else:
            v = v.andor(0xffffbfff, 0x2004)
        if t.maxwell:
            v = self.apply(v, reg, 0x40)                    # quad data rate bit of Maxwell
        self.write(reg, v, "training setup: kind from strap byte 7 bits 3:2", "_nv045824rm")
        cache = self.now(FB + 0x914)
        if self.klass == 2:
            self.data_training(cache)
        else:
            self.short_training(cache)

    def pads_348(self, bits, why):
        reg = FB + 0x348
        v = self.cache[reg].put(0xc00, bits)
        self.write(reg, v, why, "_nv044269rm")

    def data_training(self, cache):
        flags, c = self.t.flags, self.state["train_config_data"]
        fn = "_nv044269rm"
        base = cache.andor(0x86f0ffff, 0)
        done = False
        if not c or c & 2:
            u = base.set(0xa4020000)
            if flags & 0x802000:
                self.cache[FB + 0x348] = self.now(FB + 0x348)
                self.pads_348(0x800, "vendor step before training")
                self.delay(1000, "constant", fn)
                self.training_control(u, "first training step")
                self.fbp_poll(500, "_nv044267rm")
                self.pads_348(0x400, "vendor step")
                self.delay(2000, "constant", fn)
                mode = flags & 0x802000
                self.pads_348({0x2000: 0, 0x800000: 0x400, 0x802000: 0xc00}[mode], "vendor step")
                u = base.set(0xa4000000)
            if not c:
                u = u.set(0xc0000)
                done = True
        else:
            u = base.set(0xa4000000)
        if c:
            if c & 4: u = u.set(0x40000)
            if c & 8:
                u = u.set(0x80000)
                done = True
        skip = None
        if u.get(0xe0000) != 0:
            self.training_control(u, "start training")
            self.fbp_poll(500, "_nv044267rm")
            self.delay(1000, "constant", fn)
        if not done:
            self.pattern_writes(0xc20, self.t.S[5] * 0x01010101, "strap byte 5")
        if not u.get(0x40000):
            self.pattern_writes(0xb20, 0x19191919, "constant 0x19")
            self.wait(1000, "constant", "_nv056267rm")
        self.cache[FB + 0x914] = u

    def pattern_writes(self, first, value, what):
        self.wait(1000, "constant", "_nv056267rm")
        for off in range(first, first + 0x60, 4):
            self.write(FB + off, value, "training offsets: " + what, "_nv044269rm")
        self.wait(1000, "constant", "_nv056267rm")

    def short_training(self, cache):
        fn = "_nv044269rm"
        reg = FB + 0x830
        self.write(reg, self.now(reg).set(1), "830 bit 0 for training", fn)
        if self.t.flags & 0x2000:
            self.cache[FB + 0x348] = self.now(FB + 0x348)
            self.pads_348(0, "vendor step before training")
            self.delay(1000, "constant", fn)
        u = cache.andor(0x8af0ffff, 0x98000000 if self.klass == 1 else 0x88000000)
        c = self.state["train_config_dll"]
        if not c:
            if not self.t.B[8] >> 4 & 1: u = u.set(0x80000)
            u = u.set(0x20000)
        else:
            u = u.set((0x80000 if c & 8 else 0) | (0x40000 if c & 4 else 0) | (0x20000 if c & 2 else 0))
        if u.get(0xe0000) != 0:
            self.training_control(u, "start training")
            self.fbp_poll(500, "_nv044267rm")
        if not u.get(0x80000):
            self.wait(1000, "constant", "_nv056267rm")
            for off in (0xc20, 0xc2c, 0xc38, 0xc44, 0xc50, 0xc5c, 0xc68, 0xc74):
                self.write(FB + off, self.t.S[5], "training offset: strap byte 5", fn)
            self.wait(1000, "constant", "_nv056267rm")
        self.cache[FB + 0x914] = u

    def start_framebuffer(self):
        t, S = self.t, self.t.S
        r200, r800, r830 = FB + 0x200, FB + 0x800, FB + 0x830
        if not (self.edc and t.target == 2 and (not self.x or self.fast)):
            v = self.now(r800)
            self.update(r800, v.set(4), "800 bit 2 on")
        else:
            v = self.now(r200).clear(0x20000000)
            if t.flags & 0x10000: v = v.set(0x20000000)
            self.write(r200, v, "EDC replay on")
        if t.flags & 0x400:
            reg = FB + 0x340
            old = self.now(reg)
            new = old.put(4, 0 if S[7] >> 1 & 1 else 4)
            for _ in self.when(new.differs(old), "0x%06x differs" % reg, old.needs):
                self.write(reg, new, "MR4 bit 2")
                self.delay(1000, "constant")
        if t.flags & 0x400000:
            for value in (0x5b7, 0x5ca):
                self.write(FB + 0x324, value, "vendor command")
        if t.target != 2:
            v = self.now(r830)
            self.write(r830, v.andor(0xf0ffffff, 0x1000000), "clock tree pulse", cache=False)
            self.write(r830, v, "end of the pulse")
        c = self.state["train_config_data"]
        if S[7] >> 1 & 1 and (not c or c & 0x100):
            u = self.now(FB + 0x914).andor(0xfffcffff, 0)
            u = u.andor(0xfff8ffff, 0) if self.klass == 1 else u.set(0x40000)
            u = u.andor(0x3f9fffff, 0x1080000)
            self.training_control(u, "periodic training on (strap byte 7 bit 1)")
        self.plain("op20(0x0, 0x0)", "start the frame buffer", "_nv056274rm")
        if self.state["display"]:
            self.plain("op34(0xd)", "tell the display side that the frame buffer runs", "_nv056274rm")
            # display head HAL +0x168 (_nv035165rm): two bits for each of the four heads
            self.write(0x62c000, 0x0f0f0f00, "display side runs again", "_nv056274rm")
        else:
            self.plain("op34(0xb)", "tell the frame buffer runs", "_nv056274rm")
        self.update(r200, self.bit11_back(), "200 bit 11 back")
        if self.x:
            reg = 0x17e298
            old = self.old(reg)
            self.update(reg, self.state["fast_l2"] if self.fast else 0, "L2 setting of quad data rate", "_nv045540rm", old=old)
        elif t.khz > 2499999 and t.flags & 0x5000000:
            self.vendor_commands()
        self.plain("op16(0x0)", "end of the script", "_nv056265rm")

    def bit11_back(self):
        v, want = self.now(FB + 0x200), self.keep_200_bit11
        if want.get(0x800) is None:
            return Word(v.v, v.k & ~0x800, v.needs | want.needs)
        return v.put(0x800, want.v)

    def vendor_commands(self):
        for value in (0x5e7, 0x580, 0x5b4, 0x5a3, 0x581):
            self.write(FB + 0x324, value, "vendor command")
        self.wait(4, "constant", "_nv045550rm")
        for value in (0x5eb, 0x5cf, 0x6bc, 0x5a3, 0x581):
            self.write(FB + 0x324, value, "vendor command")
        if self.t.flags & 0x4000000:
            for value in (0x5cf, 0x580, 0x5b4, 0x5a3):
                self.write(FB + 0x324, value, "vendor command")

    def run(self):
        self.prepare()
        for phase in (self.stop_framebuffer, self.self_refresh_in, self.prepare_clock, self.switch_clock, self.after_clock,
                      self.timing, self.self_refresh_out, self.after_refresh, self.mode_registers, self.restore,
                      self.training, self.start_framebuffer):
            start = len(self.steps)
            phase()
            for step in self.steps[start:]:
                step["phase"] = phase.__name__
        return self.steps

    def prepare(self):
        """What stock does to its cache before the first step: if the row has strap byte 3 bits 7:4, it sets 808 bit 30 at
        once, outside the script."""
        r808 = FB + 0x808
        v = self.old(r808)
        self.cache[r808] = v.set(0x40000000) if self.t.S[3] >> 4 else v


def build(path, strap, to_mhz, from_mhz=None, regs=None, state=None, trained=False):
    """The script as a list of steps. regs: {address: value}. state: overrides of STATE."""
    regs = dict(regs or {})
    unknown = set(state or {}) - set(STATE)
    if unknown:
        raise Refused("unknown driver state: %s" % ", ".join(sorted(unknown)))
    state = {**STATE, **(state or {})}
    mask = state["fbp_mask"]
    if mask is not None and not 0 < mask < 1 << 16:
        raise Refused("fbp_mask 0x%x: it must name at least one of the partitions 0 to 15 and no other" % mask)
    if from_mhz == to_mhz:
        return {"to_mhz": to_mhz, "steps": [], "note": "stock builds no script when the clock does not change"}
    tables = Tables(path, strap, to_mhz)
    if tables.maxwell:
        regs = {from_maxwell(a): v for a, v in regs.items()}
    mux = regs.get(0x1373f4)
    if mux is not None:
        source = {1: 1, 2: 2}.get(mux & 3, 0)
        if not source:
            raise Refused("0x1373f4 = 0x%x: the memory clock does not come from a PLL now; that path was not read" % mux)
    elif from_mhz:
        source = Tables(path, strap, from_mhz).target
    else:
        raise Refused("the present clock source is needed: give register 0x1373f4 or --from")
    switch = Switch(tables, regs, state, source, trained)
    steps = switch.run()
    if tables.maxwell:
        maxwell_names(steps)
    needs = sorted({n for s in steps for n in s.get("needs", ())})
    return {"family": tables.family, "strap": strap, "to_mhz": to_mhz, "memory_type": "GDDR5X" if tables.type == GDDR5X else "GDDR5",
            "source": {1: "reference PLL", 2: "DRAM PLL"}[source], "trained": trained, "state": state,
            "missing": needs, "steps": steps}


def parse_regs(text):
    """(registers, driver state) from a JSON object or a file that holds one."""
    if text is None:
        return {}, {}
    if os.path.exists(text):
        with open(text) as f:
            text = f.read()
    number = lambda v: int(v, 0) if isinstance(v, str) else int(v)
    regs, state = {}, {}
    for key, value in json.loads(text).items():
        if key.lower().startswith("0x"): regs[int(key, 16)] = number(value)
        else: state[key] = number(value)
    return regs, state


def main(argv=None):
    pos, opts, it = [], {}, iter(sys.argv[1:] if argv is None else argv)
    trained = False
    for a in it:
        if a in ("--json", "--strap", "--to", "--from", "--regs"): opts[a] = next(it, None)
        elif a == "--trained": trained = True
        else: pos.append(a)
    if len(pos) != 1 or None in opts.values() or not {"--strap", "--to"} <= opts.keys():
        print(__doc__); return 2
    try:
        regs, state = parse_regs(opts.get("--regs"))
        p = build(pos[0], int(opts["--strap"], 0), int(opts["--to"], 0), int(opts["--from"], 0) if "--from" in opts else None,
                  regs, state, trained)
    except (Refused, ValueError) as x:
        print("refused: %s" % x); return 1
    if "note" in p:
        print(p["note"])
    else:
        print("%s, %s, strap %d, to %d MHz from the %s%s: %d steps" % (p["family"], p["memory_type"], p["strap"], p["to_mhz"], p["source"],
              ", training patterns just loaded" if trained else "", len(p["steps"])))
        print("offline derivation; not run on hardware")
    phase = None
    for s in p["steps"]:
        if s["phase"] != phase:
            phase = s["phase"]
            print("# " + phase.replace("_", " "))
        extra = "".join(["  needs %s" % ", ".join(s["needs"]) if "needs" in s else "", "  only if %s" % s["only_if"] if "only_if" in s else ""])
        print("%-40s %s [%s]%s" % (s["step"], s["why"], s["from"], extra))
    if p.get("missing"):
        print("missing: %s" % ", ".join(p["missing"]))
    if "--json" in opts:
        with open(opts["--json"], "w") as f:
            json.dump(p, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
