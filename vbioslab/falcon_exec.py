"""Small, bounded executor for envydis Falcon instruction rows.

This deliberately consumes the existing firmware index format; it is not a
decoder and stops when an instruction or input is outside the implemented
subset.
"""
import re


class Stop(Exception):
    pass


class UnknownValue:
    """Opaque input in opt-in exploratory runs; never a firmware value."""
    def __init__(self, source, pc, step):
        self.source, self.pc, self.step = source, pc, step

    def __repr__(self):
        return f"UNKNOWN({self.source}, pc=0x{self.pc:x}, step={self.step})"


class Falcon:
    IO_PORT_NAMES = {0x108: "UC_CAPS"}
    # Candidate meanings for fuc6 `fa/7 REG1, REG2` and `f9/3 REG1`. None is
    # established; a run that selects one is labelled as resting on inferred
    # semantics. All three read fa/7 as "tag physical DMEM page REG2 with the
    # virtual page REG1 >> 8"; they differ in f9/3 and in whether DMEM
    # accesses are translated afterwards.
    INFERRED_FUC6_DMEM_VM = {
        "tag-only": "fa/7 tags a DMEM page; f9/3 has no modelled effect; DMEM stays physical",
        "tag-translate": "fa/7 tags a DMEM page; f9/3 turns on DMEM translation; an untagged page misses",
        "tag-invalidate-translate": "fa/7 tags a DMEM page; f9/3 drops the tag of physical page REG1 and "
                                    "turns on DMEM translation; an untagged page misses",
    }
    # INFERRED, used only when an inferred_fuc6_dmem_vm candidate is selected:
    # GP104/GV100 fuc6 fa/7 operands are 16-bit-masked and NVIDIA documents
    # DMEM_VA_MAX = 2^(DMEM_TAG_WIDTH + 8) (SOE). Neither the PMU HWCFG1 value
    # nor the tag width is directly observed on hardware here.
    INFERRED_FUC6_DMEM_TAG_WIDTH = 16
    INFERRED_FUC6_DMEM_VA_MAX = 1 << (INFERRED_FUC6_DMEM_TAG_WIDTH + 8)
    # OPT-IN EXPERIMENT (off by default): GV100 aperture read values that are
    # Recorded values from the traced board's BAR0 trace v100-sxm2-b3-stock-580.
    # Trace source: nvdriver reports/original-mmiotrace-b3-first/b3-bar0.txt;
    # that trace file is not distributed with vbios-lab. Only static identity
    # reads recorded on that board/boot are listed; other aperture accesses stop.
    GV100_TRACE_APERTURE_READS = {
        0x14000a00: {
            "register": "PMC.NEW_ID (NV_PMC_BOOT_42)",
            "value": 0x140a1000,
            "trace": "v100-sxm2-b3-stock-580",
            "source": "nvdriver reports/original-mmiotrace-b3-first/b3-bar0.txt (not distributed with vbios-lab)",
            "trace_lines": [5, 8],
            "observed_mark": "nv_rs bind 0000:b3:00.0",
            "timing": "read at lines 5 and 8 (timestamps 217259.472087/217259.472119), "
                      "before the PMU STARTCPU write UC_CTRL=0x52 at line 147449 "
                      "(217506.073096) and before the first lost-event span (lines 10-197)",
            "state_dependence": "static boot identity value: 2 reads both 0x140a1000, "
                                "0 writes in the trace; writes during lost spans are not observable",
            "why_applies": "the GV100 PMU loads D[0x14000a00] (space 1, offset 0xa00) at PC 0x4879 "
                           "after writing I/O 0x164 bit 16; a read recorded on the same traced board/boot "
                           "returned this static identity value before PMU start, with no write recorded",
        },
        0x14088000: {
            "register": "PPCI.PCIID",
            "value": 0x1db510de,
            "trace": "v100-sxm2-b3-stock-580",
            "source": "nvdriver reports/original-mmiotrace-b3-first/b3-bar0.txt (not distributed with vbios-lab)",
            "trace_lines": [138920, 165436],
            "observed_mark": "nv_rs workload start",
            "timing": "read at line 138920 (217502.892800), 8529 lines / 3.180296 trace-time "
                      "units before PMU STARTCPU line 147449 (217506.073096), and again at line "
                      "165436 (217520.468559), 17987 lines / 14.395463 units after start",
            "state_dependence": "static PCI identity value (device/vendor ID): 2 reads both "
                                "0x1db510de, 0 writes; no lost-event span between lines 138920 and "
                                "165436 (last lost span at line 138662)",
            "why_applies": "the GV100 PMU loads D[0x14088000] (space 1, offset 0x88000) at PC 0x4887 "
                           "if reached; the value was recorded before and after PMU start on the same "
                           "traced board/boot, consistent with a static PCI ID register",
        },
    }

    def __init__(self, rows, dmem_size=0x10000, dmem=None, io=None,
                 external_code=None, decode_code_page=None, initial_code=None,
                 tlb_pages=None, mpush_count_delta=0, mpush_reverse=True,
                 uc_caps=None, inferred_fuc6_dmem_vm=None, gv100_trace_inputs=False):
        self.rows = {int(x["pc"]): x for x in rows}
        self.physical_rows = dict(self.rows)
        self.external_code = external_code
        self.decode_code_page = decode_code_page
        self.mpush_count_delta = mpush_count_delta
        self.mpush_reverse = mpush_reverse
        self.physical_code = bytearray(0x10000)
        if initial_code is not None:
            ncode = min(len(initial_code), len(self.physical_code))
            self.physical_code[:ncode] = initial_code[:ncode]
        # Physical page -> (virtual page, flags), matching envytools vm.rst.
        self.code_tlb = {pc >> 8: (pc >> 8, 1) for pc in self.rows}
        if tlb_pages:
            self.code_tlb.update(tlb_pages)
        self.regs = [0] * 16
        self.flags = {"z": False, "c": False, "o": False, "s": False}
        self.predicates = [False] * 8
        # $flags interrupt/trap state bits (envytools isa.rst $flags table).
        self.control_flags = {"ie0": False, "ie1": False, "ie2": False, "is0": False,
                              "is1": False, "is2": False, "ta": False}
        self.sp = 0
        self.pc = min(self.rows) if self.rows else 0
        self.stack = []
        self.call_frames = []
        self.dmem = bytearray(dmem_size)
        self.known = bytearray(dmem_size)
        self.sp_mask = dmem_size - 1 if dmem_size and dmem_size & (dmem_size - 1) == 0 else 0xffffffff
        self.io = {port: list(value) if isinstance(value, list) else value for port, value in (io or {}).items()}
        self.uc_caps = uc_caps
        # INFERRED, off by default: candidate meanings for the fuc6 encodings
        # fa/7 and f9/3 that no document defines (see INFERRED_FUC6_DMEM_VM).
        if inferred_fuc6_dmem_vm not in (None,) + tuple(self.INFERRED_FUC6_DMEM_VM):
            raise ValueError(f"unknown inferred_fuc6_dmem_vm candidate {inferred_fuc6_dmem_vm!r}")
        self.inferred_fuc6_dmem_vm = inferred_fuc6_dmem_vm
        if gv100_trace_inputs and not inferred_fuc6_dmem_vm:
            raise ValueError("gv100_trace_inputs requires an inferred_fuc6_dmem_vm aperture candidate")
        # OPT-IN EXPERIMENT, off by default: serve only the trace-observed
        # static GV100 aperture read values listed in GV100_TRACE_APERTURE_READS.
        self.gv100_trace_inputs = bool(gv100_trace_inputs)
        self.dmem_tags = {}
        self.dmem_translation = False
        # Inferred model state: reset aperture state is not observed; only a
        # firmware write to I/O 0x164 bit 16 enables the external aperture.
        self.inferred_aperture_enabled = False
        if uc_caps is not None:
            self.io[0x108] = uc_caps
        # Vector registers are stored only; no interrupt or trap is ever delivered
        # (envytools intr.rst): an enable of delivery through $flags still stops.
        self.special = {"xcbase": 0, "xdbase": 0, "xtargets": 0, "iv0": 0, "iv1": 0, "tv": 0}
        self.trace = {"pcs": [], "calls": [], "dmem": [], "io": [], "xfer": []}
        if dmem:
            for addr, value in dmem.items():
                self.write(addr, 32, value, self.pc)
        self.trace["dmem"].clear()

    def _observed_aperture_read(self, addr, width, pc):
        """Return a trace-observed GV100 aperture value when the opt-in option is on."""
        if not self.gv100_trace_inputs or not self.inferred_fuc6_dmem_vm:
            return None
        if width != 32 or not (addr & 0x10000000) or not self.inferred_aperture_enabled:
            return None
        entry = self.GV100_TRACE_APERTURE_READS.get(addr)
        if entry is None:
            return None
        self.trace.setdefault("aperture_inputs", []).append({
            "pc": pc, "address": addr, "width": width,
            "register": entry["register"], "value": entry["value"],
            "trace": entry["trace"], "source": entry["source"],
            "trace_lines": list(entry["trace_lines"]),
            "observed_mark": entry["observed_mark"], "timing": entry["timing"],
            "state_dependence": entry["state_dependence"],
            "why_applies": entry["why_applies"],
        })
        return entry["value"]

    def read(self, addr, width, pc):
        n = width // 8
        observed = self._observed_aperture_read(addr, width, pc)
        if observed is not None:
            return observed
        high = self._inferred_high_address_stop(addr, width, pc, "read")
        if high is not None:
            raise Stop(high)
        addr = self._dmem_address(addr, pc)
        if addr % n:
            raise Stop(f"unaligned DMEM read{width} at 0x{pc:x}: D[0x{addr:x}]")
        if addr < 0 or addr + n > len(self.dmem):
            raise Stop(f"DMEM fault at 0x{pc:x}: read{width} D[0x{addr:x}]")
        if not all(self.known[addr:addr+n]):
            raise Stop(f"unknown DMEM at 0x{pc:x}: read{width} D[0x{addr:x}]")
        value = int.from_bytes(self.dmem[addr:addr+n], "little")
        self.trace["dmem"].append({"pc": pc, "op": "R", "address": addr, "width": width, "value": value})
        return value

    def write(self, addr, width, value, pc):
        n = width // 8
        high = self._inferred_high_address_stop(addr, width, pc, "write")
        if high is not None:
            raise Stop(high)
        addr = self._dmem_address(addr, pc)
        if addr % n:
            raise Stop(f"unaligned DMEM write{width} at 0x{pc:x}: D[0x{addr:x}]")
        if addr < 0 or addr + n > len(self.dmem):
            raise Stop(f"DMEM fault at 0x{pc:x}: write{width} D[0x{addr:x}]")
        self.dmem[addr:addr+n] = int(value & ((1 << width)-1)).to_bytes(n, "little")
        self.known[addr:addr+n] = b"\1" * n
        self.trace["dmem"].append({"pc": pc, "op": "W", "address": addr, "width": width, "value": value & ((1 << width)-1)})

    def _inferred_high_address_stop(self, addr, width, pc, op):
        """Classify addresses above the inferred DMEM VA bound (inferred mode only).

        High-aperture data accesses are reported as external register accesses
        and always STOP: the aperture data path and register values are not
        modelled. Default (non-inferred) execution is unchanged.
        """
        if not self.inferred_fuc6_dmem_vm or addr < self.INFERRED_FUC6_DMEM_VA_MAX:
            return None
        access = f"{op}{width} D[0x{addr:x}]"
        if addr & 0x10000000:
            space = (addr >> 26) & 3
            offset = addr & 0xffffff
            enabled = "1" if self.inferred_aperture_enabled else "0"
            message = (f"external register access through the aperture at PC 0x{pc:x}: {access} "
                       f"(I/O 0x164 bit 16 is {enabled}; address bit28 set, space {space}, "
                       f"offset 0x{offset:x}; aperture data path not modelled, "
                       f"no register value supplied)")
            if width != 32:
                message += "; non-32-bit high-aperture access is unestablished"
            return message
        return (f"DMEM virtual address above inferred VA bound 0x{self.INFERRED_FUC6_DMEM_VA_MAX:x} "
                f"at PC 0x{pc:x}: {access} "
                f"(tag width {self.INFERRED_FUC6_DMEM_TAG_WIDTH}; not modelled)")

    def _dmem_address(self, addr, pc):
        if not self.dmem_translation:
            return addr
        hits = [phys for phys, virt in self.dmem_tags.items() if virt == addr >> 8]
        if len(hits) != 1:
            raise Stop(f"DMEM translation "
                       f"{'miss' if not hits else 'multiple hits'} at PC 0x{pc:x}: D[0x{addr:x}]")
        return (hits[0] << 8) | (addr & 0xff)

    def _inferred_fuc6(self, pc, physical_pc):
        """Execute fa/7 or f9/3 under the selected candidate; False if not one of them."""
        code = self.physical_code[physical_pc:physical_pc + 3]
        if len(code) >= 3 and code[0] == 0xfa and code[2] == 0x07:
            virt, phys = self.regs[code[1] >> 4], self.regs[code[1] & 0xf]
            self.dmem_tags[phys & 0xff] = (virt >> 8) & 0xffff
            event = {"pc": pc, "op": "fa/7", "physical_page": phys & 0xff, "virtual_page": (virt >> 8) & 0xffff}
            size = 3
        elif len(code) >= 2 and code[0] == 0xf9 and code[1] & 0xf == 3:
            value = self.regs[code[1] >> 4]
            if self.inferred_fuc6_dmem_vm == "tag-invalidate-translate":
                self.dmem_tags.pop(value & 0xff, None)
            if self.inferred_fuc6_dmem_vm != "tag-only":
                self.dmem_translation = True
            event = {"pc": pc, "op": "f9/3", "operand": value}
            size = 2
        else:
            return False
        self.trace.setdefault("inferred", []).append(event)
        self.trace["pcs"].append(pc)
        self.pc = pc + size
        return True

    def _translate(self, pc):
        """VTLB lookup for a code fetch (envytools vm.rst): (physical page, stop reason)."""
        vpage = pc >> 8
        matches = [(phys, flags) for phys, (virt, flags) in self.code_tlb.items()
                   if virt == vpage and flags]
        if len(matches) != 1:
            return None, (f"code TLB fetch trap at PC 0x{pc:x}: "
                          f"{'no hit' if not matches else 'multiple hits'} "
                          f"(tstatus 0x{10 if not matches else 11:x})")
        phys, flags = matches[0]
        if flags & 2:
            return None, f"code fetch waits on busy page at PC 0x{pc:x}"
        if not flags & 1:
            return None, f"code fetch from non-usable page at PC 0x{pc:x}"
        return phys, None

    def _decode_at(self, pc, physical_pc):
        """Decode the instruction at virtual `pc`, fetching each byte through
        the code TLB: vm.rst allows an instruction to cross a page boundary,
        with the second page translated (and able to fault) on its own."""
        data, fault = bytearray(), None
        for vpc in range(pc, pc + 8):
            phys, reason = self._translate(vpc) if vpc >> 8 != pc >> 8 else (physical_pc >> 8, None)
            if reason:
                fault = reason
                break
            address = (phys << 8) | (vpc & 0xff)
            if address >= len(self.physical_code):
                break
            data.append(self.physical_code[address])
        # Branch targets are virtual addresses and envydis computes
        # PC-relative targets from the base it is given, so decode at the
        # virtual PC, not at the physical page address.
        decoded = self.decode_code_page(bytes(data), pc)
        row = next((item for item in decoded if int(item["pc"]) == pc), None)
        if row is not None:
            row = {**row, "pc": physical_pc}
        return row, fault

    def run(self, start=None, budget=10000):
        if start is not None:
            self.pc = start
        reason = "step budget"
        for _ in range(budget):
            pc = self.pc
            phys, reason_ = self._translate(pc)
            if reason_:
                reason = reason_
                break
            physical_pc = (phys << 8) | (pc & 0xff)
            row = self.physical_rows.get(physical_pc)
            incomplete = row is not None and ("[incomplete]" in row["asm"] or "??" in row["asm"])
            if (row is None or incomplete) and self.decode_code_page is not None \
                    and physical_pc < len(self.physical_code):
                row, fault = self._decode_at(pc, physical_pc)
                if row is not None and "[incomplete]" in row["asm"] and fault:
                    reason = f"{fault} (instruction at PC 0x{pc:x} crosses into the faulting page)"
                    break
                if row is not None and (pc & 0xff) + row["size"] <= 0x100:
                    self.physical_rows[physical_pc] = row
            if row is None:
                reason = (f"no instruction row at PC 0x{pc:x}" if physical_pc == pc else
                          f"no instruction row at translated PC 0x{physical_pc:x} for virtual PC 0x{pc:x}")
                break
            asm = row["asm"].strip()
            if "[unknown instruction]" in asm and self.inferred_fuc6_dmem_vm:
                try:
                    if self._inferred_fuc6(pc, physical_pc):
                        continue
                except Stop as e:
                    reason = str(e)
                    break
            if "[unknown instruction]" in asm:
                reason = f"opcode without known semantics (envydis has no named row) at PC 0x{pc:x}: {asm}"
                break
            if "[incomplete]" in asm or "??" in asm:
                reason = f"incomplete instruction decode at PC 0x{pc:x}: {asm}"
                break
            self.trace["pcs"].append(pc)
            self.pc += row["size"]
            self._current_row_size = row["size"]
            self._current_immediate_bits = row.get("immediate_bits")
            try:
                self._step(pc, asm)
            except Stop as e:
                reason = str(e)
                break
        result = {"reason": reason, "pc": self.pc, "steps": len(self.trace["pcs"]), "trace": self.trace,
                  # Every dynamic outcome is interpreter output, never a hardware observation.
                  "evidence": "EXPLORATORY EXECUTION [E]: interpreter result, not hardware behaviour"}
        if self.inferred_fuc6_dmem_vm:
            result["inferred_semantics"] = (f"INFERRED, NOT ESTABLISHED: {self.inferred_fuc6_dmem_vm}: "
                                            f"{self.INFERRED_FUC6_DMEM_VM[self.inferred_fuc6_dmem_vm]}")
            result["reason"] = f"[inferred {self.inferred_fuc6_dmem_vm}] {reason}"
        if self.gv100_trace_inputs:
            result["gv100_trace_inputs"] = (
                "OPT-IN EXPERIMENT: only static GV100 aperture read values recorded on traced board "
                "v100-sxm2-b3-stock-580 are supplied from nvdriver reports/original-mmiotrace-b3-first/"
                "b3-bar0.txt (trace not distributed with vbios-lab); other aperture accesses stop")
        return result

    FLAG_BITS = (("c", 8), ("o", 9), ("s", 10), ("z", 11),
                 ("ie0", 16), ("ie1", 17), ("ie2", 18),
                 ("is0", 20), ("is1", 21), ("is2", 22), ("ta", 24))

    def _flags_word(self):
        """Read $flags in the envytools isa.rst bit layout (envydis tabfl names)."""
        value = 0
        for i in range(8):
            if self.predicates[i]:
                value |= 1 << i
        for name, bit in self.FLAG_BITS:
            if self.flags.get(name, self.control_flags.get(name)):
                value |= 1 << bit
        return value

    def _set_flags_word(self, value):
        for i in range(8):
            self.predicates[i] = bool(value & (1 << i))
        for name, bit in self.FLAG_BITS:
            bit_set = bool(value & (1 << bit))
            if name in self.flags:
                self.flags[name] = bit_set
            else:
                self.control_flags[name] = bit_set

    def _step(self, pc, asm):
        m = re.fullmatch(r"clear(?: b(8|16|32))? \$(r\d+)", asm)
        if m:
            # arith.rst intro: sized instructions leave the high 24/16 bits of
            # the destination unmodified.
            width = int(m[1]) if m[1] else 32
            reg = int(m[2][1:])
            self.regs[reg] &= ~((1 << width) - 1) & 0xffffffff
            return
        m = re.fullmatch(r"mov \$(r\d+) \$(r\d+)", asm)
        if m:
            self.regs[int(m[1][1:])] = self.regs[int(m[2][1:])]; return
        m = re.fullmatch(r"mov b(8|16|32) \$(r\d+) \$(r\d+)", asm)
        if m:
            width, dst, src = int(m[1]), int(m[2][1:]), int(m[3][1:])
            mask = (1 << width) - 1
            self.regs[dst] = ((self.regs[dst] & ~mask) | (self.regs[src] & mask)) & 0xffffffff
            return
        m = re.fullmatch(r"(shl|shr|sar|shlc|shrc) b(8|16|32) \$(r\d+)(?: (\$(r\d+)))? (\$(r\d+)|-?0x[0-9a-f]+)", asm)
        if m:
            op, width, reg = m[1], int(m[2]), int(m[3][1:])
            source = int(m[4][2:]) if m[4] else reg
            if m[6].startswith("$r"): count = self.regs[int(m[6][2:])]
            else:
                count_text = m[6]
                count = int(count_text, 16)
                if count_text.startswith("-"): count = -int(count_text[1:], 16)
            bits = self.regs[source] & ((1 << width) - 1)
            count &= {8: 7, 16: 15, 32: 31}[width]
            carry_in = int(bool(self.flags["c"]))
            if op == "shl":
                value = bits << count
            elif op == "shlc":
                # envytools arith.rst: the first shifted-in bit is carry, rest 0.
                value = bits << count
                if count: value |= carry_in << (count - 1)
            elif op == "shr":
                value = bits >> count
            elif op == "shrc":
                value = bits >> count
                if count: value |= carry_in << (width - count)
            else:
                sign = 1 << (width - 1)
                signed = bits - (1 << width) if bits & sign else bits
                value = signed >> count
            mask = (1 << width) - 1
            if count == 0:
                carry = 0
            elif op in ("shl", "shlc"):
                carry = (bits >> (width - count)) & 1
            else:
                carry = (bits >> (count - 1)) & 1
            self.regs[reg] = ((self.regs[reg] & ~mask) | (value & mask)) & 0xffffffff
            result = value & mask
            self.flags.update(c=bool(carry), o=False,
                              s=bool(result & (1 << (width - 1))), z=(result == 0))
            return
        m = re.fullmatch(r"(and|or|xor) \$(r\d+)(?: \$(r\d+))? (\$(r\d+)|0x[0-9a-f]+)", asm)
        if m:
            dst = int(m[2][1:]); src1 = self.regs[int(m[3][1:])] if m[3] else self.regs[dst]
            src2 = self.regs[int(m[5][1:])] if m[5] else int(m[4], 16)
            if m[1] == "and": value = src1 & src2
            elif m[1] == "or": value = src1 | src2
            else: value = src1 ^ src2
            self.regs[dst] = value & 0xffffffff
            self.flags.update(c=False, o=False, s=bool(value & 0x80000000), z=((value & 0xffffffff) == 0))
            return
        m = re.fullmatch(r"(mulu|muls) \$(r\d+) (\$(r\d+)|-?0x[0-9a-f]+) (\$(r\d+)|-?0x[0-9a-f]+)", asm)
        if m:
            def operand(token):
                return self.regs[int(token[2:])] if token.startswith("$r") else int(token, 16)
            a, b = operand(m[3]) & 0xffff, operand(m[5]) & 0xffff
            if m[1] == "muls":
                a = a - 0x10000 if a & 0x8000 else a
                b = b - 0x10000 if b & 0x8000 else b
            self.regs[int(m[2][1:])] = (a * b) & 0xffffffff
            return
        # envytools docs/hw/falcon/arith.rst: the R2,R2,R1 form aliases
        # DST with SRC1. Both inputs are signed low-16-bit values, and the
        # complete signed 32-bit product is written back to the destination.
        # envydis/falcon.c tab2 OP3B row for opcode 0x100fd prints this as
        # `mulu/muls REG1, REG2` (no separate third destination operand):
        # arith.rst lists the R2,R2,R1 form for both multiplies; DST aliases
        # SRC1 and the inputs are the low 16 bits of each register.
        # The R2,R2,I8 and R2,R2,I16 forms (f0/f1) print as `mulu REG1, IMM`.
        m = re.fullmatch(r"(mulu|muls) \$(r\d+) (?:\$(r\d+)|(-?0x[0-9a-f]+))", asm)
        if m:
            dst = int(m[2][1:])
            a = self.regs[dst] & 0xffff
            b = (self.regs[int(m[3][1:])] if m[3] else int(m[4], 16)) & 0xffff
            if m[1] == "muls":
                if a & 0x8000: a -= 0x10000
                if b & 0x8000: b -= 0x10000
            self.regs[dst] = (a * b) & 0xffffffff
            return
        m = re.fullmatch(r"(add|adc|sub|sbb) b(8|16|32) \$(r\d+)(?: \$(r\d+))? (\$(r\d+)|0x[0-9a-f]+)", asm)
        if m:
            op, width, dst = m[1], int(m[2]), int(m[3][1:])
            bits = self.regs[int(m[4][1:])] if m[4] else self.regs[dst]
            bits &= (1 << width) - 1
            src = self.regs[int(m[6][1:])] if m[6] else int(m[5], 16)
            src &= (1 << width) - 1
            carry_in = int(self.flags["c"]) if op in ("adc", "sbb") else 0
            if op in ("add", "adc"):
                total = bits + src + carry_in
                value = total & ((1 << width) - 1)
                carry = total > (1 << width) - 1
                signed_a = bits - (1 << width) if bits & (1 << (width - 1)) else bits
                signed_b = src - (1 << width) if src & (1 << (width - 1)) else src
                signed_result = signed_a + signed_b + carry_in
                overflow = not (-(1 << (width - 1)) <= signed_result < (1 << (width - 1)))
            else:
                subtrahend = src + carry_in
                value = (bits - subtrahend) & ((1 << width) - 1)
                carry = bits < subtrahend
                signed_a = bits - (1 << width) if bits & (1 << (width - 1)) else bits
                signed_b = src - (1 << width) if src & (1 << (width - 1)) else src
                signed_result = signed_a - signed_b - carry_in
                overflow = not (-(1 << (width - 1)) <= signed_result < (1 << (width - 1)))
            mask = (1 << width) - 1
            self.regs[dst] = ((self.regs[dst] & ~mask) | value) & 0xffffffff
            self.flags.update(c=carry, o=overflow,
                              s=bool(value & (1 << (width - 1))), z=(value == 0))
            return
        m = re.fullmatch(r"(cmpu|cmps|cmp)(?: b(8|16|32))? \$(r\d+) (\$(r\d+)|-?0x[0-9a-f]+)", asm)
        if m:
            width = int(m[2]) if m[2] else 32
            mask = (1 << width) - 1
            a = self.regs[int(m[3][1:])] & mask
            b = self.regs[int(m[5][1:])] if m[5] else int(m[4], 16)
            b &= mask
            diff = (a - b) & mask
            borrow = a < b
            self.flags["z"] = diff == 0
            if m[1] == "cmps":
                # envytools arith.rst: cmps sets only c and z; c is set iff
                # SRC1 is less than SRC2 when both are treated as signed.
                signbit = 1 << (width - 1)
                sa = a - (1 << width) if a & signbit else a
                sb = b - (1 << width) if b & signbit else b
                self.flags["c"] = sa < sb
            elif m[1] == "cmpu":
                self.flags["c"] = borrow
            else:
                self.flags["c"] = borrow
                signbit = 1 << (width - 1)
                sa = a - (1 << width) if a & signbit else a
                sb = b - (1 << width) if b & signbit else b
                sr = sa - sb
                self.flags["o"] = not (-signbit <= sr < signbit)
                self.flags["s"] = bool(diff & signbit)
            return
        m = re.fullmatch(r"extr(s)? \$(r\d+) \$(r\d+) (0x[0-9a-f]+):(0x[0-9a-f]+)", asm)
        if m:
            low, high = int(m[4], 16), int(m[5], 16)
            if high < low or high > 31: raise Stop(f"invalid bitfield at PC 0x{pc:x}: {asm}")
            size = high - low + 1
            value = (self.regs[int(m[3][1:])] >> low) & ((1 << size) - 1)
            sign = bool(m[1] and value & (1 << (size - 1)))
            if sign: value |= 0xffffffff << size
            value &= 0xffffffff
            self.regs[int(m[2][1:])] = value
            self.flags["s"], self.flags["z"] = sign, value == 0
            return
        m = re.fullmatch(r"ins \$(r\d+) \$(r\d+) (0x[0-9a-f]+):(0x[0-9a-f]+)", asm)
        if m:
            # envytools arith.rst ins: insert SRC1 low bits at low..high; sets no flags.
            dst, src = int(m[1][1:]), int(m[2][1:])
            low, high = int(m[3], 16), int(m[4], 16)
            if high >= low and high < 32:
                size = high - low + 1
                mask = ((1 << size) - 1) << low
                bf = self.regs[src] & ((1 << size) - 1)
                self.regs[dst] = ((self.regs[dst] & ~mask) | (bf << low)) & 0xffffffff
            return
        m = re.fullmatch(r"setf b(8|16|32) \$(r\d+)", asm)
        if m:
            # envytools arith.rst: setf sets z and s from SRC, o to 0, leaves c.
            width, reg = int(m[1]), int(m[2][1:])
            src = self.regs[reg] & ((1 << width) - 1)
            self.flags["o"] = False
            self.flags["s"] = bool(src & (1 << (width - 1)))
            self.flags["z"] = src == 0
            return
        m = re.fullmatch(r"(not|neg|hswap) b(8|16|32) \$(r\d+)(?: \$(r\d+))?", asm)
        if m:
            # envytools arith.rst unary operations (sized: high DST bits kept).
            op, width, dst = m[1], int(m[2]), int(m[3][1:])
            mask = (1 << width) - 1
            src = self.regs[int(m[4][1:])] if m[4] else self.regs[dst]
            src &= mask
            if op == "not": value, overflow = ~src & mask, False
            elif op == "neg":
                value = -src & mask
                overflow = value == 1 << (width - 1)
            else:
                half = width // 2
                value, overflow = ((src >> half) | (src << half)) & mask, False
            self.regs[dst] = ((self.regs[dst] & ~mask) | value) & 0xffffffff
            self.flags.update(o=overflow, s=bool(value & (1 << (width - 1))), z=value == 0)
            return
        m = re.fullmatch(r"sext \$(r\d+)(?: \$(r\d+))? (\$(r\d+)|0x[0-9a-f]+)", asm)
        if m:
            # envytools arith.rst sext: bit = SRC2 & 0x1f; copy bit `bit` upwards; sets s and z.
            dst = int(m[1][1:]); src1 = self.regs[int(m[2][1:])] if m[2] else self.regs[dst]
            bit = (self.regs[int(m[4][1:])] if m[4] else int(m[3], 16)) & 0x1f
            if src1 & (1 << bit): value = (src1 & ((1 << bit) - 1)) | (-(1 << bit) & 0xffffffff)
            else: value = src1 & ((1 << bit) - 1)
            self.regs[dst] = value
            self.flags["s"], self.flags["z"] = bool(value & 0x80000000), value == 0
            return
        m = re.fullmatch(r"(div|mod) \$(r\d+) \$(r\d+) (\$(r\d+)|0x[0-9a-f]+)", asm)
        if m:
            lhs = self.regs[int(m[3][1:])]
            rhs = self.regs[int(m[5][1:])] if m[5] else int(m[4], 16)
            quotient = 0xffffffff if rhs == 0 else lhs // rhs
            self.regs[int(m[2][1:])] = (quotient if m[1] == "div" else lhs - quotient * rhs) & 0xffffffff
            return
        m = re.fullmatch(r"xbit \$(r\d+) \$(r\d+) (\$(r\d+)|-?0x[0-9a-f]+)", asm)
        if m:
            # envytools arith.rst xbit register/immediate forms (opcodes c0/ff):
            # DST = SRC1 >> (bit & 0x1f) & 1; s=0; z iff extracted bit is 0.
            dst, src = int(m[1][1:]), self.regs[int(m[2][1:])]
            bit = (self.regs[int(m[3][2:])] if m[3].startswith("$r") else int(m[3], 16)) & 0x1f
            value = (src >> bit) & 1
            self.regs[dst] = value
            self.flags["s"], self.flags["z"] = False, value == 0
            return
        m = re.fullmatch(r"(bset|bclr|btgl) \$(r\d+) (\$(r\d+)|-?0x[0-9a-f]+)", asm)
        if m:
            # envytools arith.rst bit manipulation register forms (opcodes f0/fd):
            # bit index masked to 5 bits; sets no flags.
            op, dst = m[1], int(m[2][1:])
            bit = (self.regs[int(m[3][2:])] if m[3].startswith("$r") else int(m[3], 16)) & 0x1f
            if op == "bset":
                self.regs[dst] |= 1 << bit
            elif op == "bclr":
                self.regs[dst] &= ~(1 << bit)
            else:
                self.regs[dst] ^= 1 << bit
            self.regs[dst] &= 0xffffffff
            return
        m = re.fullmatch(r"xbit \$(r\d+) \$flags (\$?(?:p\d|c|o|s|z))", asm)
        if m:
            name = m[2].lstrip("$")
            bit = self.predicates[int(name[1:])] if name.startswith("p") else self.flags[name]
            self.regs[int(m[1][1:])] = int(bool(bit))
            self.flags["s"], self.flags["z"] = False, not bit
            return
        m = re.fullmatch(r"(bset|bclr|btgl) \$flags (\$?(?:p[0-7]|c|o|s|z|ie[012]|is[012]|ta))", asm)
        if m:
            op, name = m[1], m[2].lstrip("$")
            if name.startswith("p"):
                old = self.predicates[int(name[1:])]
            elif name in self.flags:
                old = self.flags[name]
            else:
                old = self.control_flags[name]
            value = True if op == "bset" else False if op == "bclr" else not old
            # intr.rst: delivery happens only when an active and enabled
            # interrupt for vector X is pending; no interrupt source is modelled
            # here, so changing ieX/ta updates the documented $flags bit only.
            if name.startswith("p"):
                self.predicates[int(name[1:])] = value
            elif name in self.flags:
                self.flags[name] = value
            else:
                self.control_flags[name] = value
            return
        m = re.fullmatch(r"sleep (\$?(?:p[0-7]|c|o|s|z|ie[012]|is[012]|ta))", asm)
        if m:
            # envytools proc.rst: if the named $flags bit is set, enter SLEEPING;
            # otherwise sleep is a nop. SLEEPING/interrupt wake-up is not modelled.
            name = m[1].lstrip("$")
            if name.startswith("p"):
                active = self.predicates[int(name[1:])]
            elif name in self.flags:
                active = self.flags[name]
            else:
                active = self.control_flags[name]
            if active:
                raise Stop(f"sleep {m[1]} at PC 0x{pc:x} enters SLEEPING state, which is not modelled")
            return
        m = re.fullmatch(r"mov \$sp \$(r\d+)", asm)
        if m:
            self.sp = self.regs[int(m[1][1:])] & self.sp_mask & ~3; return
        m = re.fullmatch(r"mov \$(r\d+) \$sp", asm)
        if m:
            self.regs[int(m[1][1:])] = self.sp; return
        m = re.fullmatch(r"mov \$flags \$(r\d+)", asm)
        if m:
            # envytools isa.rst $flags [$sr8] bitfield table.
            self._set_flags_word(self.regs[int(m[1][1:])])
            return
        m = re.fullmatch(r"mov \$(r\d+) \$flags", asm)
        if m:
            self.regs[int(m[1][1:])] = self._flags_word()
            return
        m = re.fullmatch(r"mov \$(xcbase|xdbase|xtargets|iv0|iv1|tv) \$(r\d+)", asm)
        if m:
            self.special[m[1]] = self.regs[int(m[2][1:])]; return
        m = re.fullmatch(r"mov \$(r\d+) \$(xcbase|xdbase|xtargets|iv0|iv1|tv)", asm)
        if m:
            self.regs[int(m[1][1:])] = self.special[m[2]]; return
        m = re.fullmatch(r"mov \$(r\d+) (-?0x[0-9a-f]+)", asm)
        if m:
            self.regs[int(m[1][1:])] = int(m[2], 16) & 0xffffffff; return
        m = re.fullmatch(r"sethi \$(r\d+) (0x[0-9a-f]+)", asm)
        if m:
            # envydis prints the 32-bit operand: `sethi $r12 0x20000` for an immediate field of 2 (falcon.c, imm16hoff).
            i, high = int(m[1][1:]), int(m[2], 16)
            if high & 0xffff or high > 0xffffffff: raise Stop(f"sethi operand is not a shifted 16-bit value at PC 0x{pc:x}: {asm}")
            self.regs[i] = (self.regs[i] & 0xffff) | high
            return
        m = re.fullmatch(r"ld b(8|16|32) \$(r\d+) D\[\$(r\d+|sp)\+\$(r\d+)(?:\*0x([0-9a-f]+))?\]", asm)
        if m:
            width=int(m[1]); scale=int(m[5],16) if m[5] else width//8
            addr=((self.sp if m[3] == "sp" else self.regs[int(m[3][1:])]) + self.regs[int(m[4][1:])] * scale) & 0xffffffff
            self.regs[int(m[2][1:])] = self.read(addr,width,pc); return
        m = re.fullmatch(r"st b(8|16|32) D\[\$(r\d+|sp)\+\$(r\d+)(?:\*0x([0-9a-f]+))?\] \$(r\d+)", asm)
        if m:
            width=int(m[1]); scale=int(m[4],16) if m[4] else width//8
            addr=((self.sp if m[2] == "sp" else self.regs[int(m[2][1:])]) + self.regs[int(m[3][1:])] * scale) & 0xffffffff
            self.write(addr,width,self.regs[int(m[5][1:])],pc); return
        m = re.fullmatch(r"(ld|st) b(8|16|32)(?: \$(r\d+))? D\[\$(r\d+|sp)(?:\+(0x[0-9a-f]+))?\]", asm)
        if not m:
            # envydis prints stores as `st b32 D[$rN] $rM`.
            m = re.fullmatch(r"st b(8|16|32) D\[\$(r\d+|sp)(?:\+(0x[0-9a-f]+))?\] \$(r\d+)", asm)
            if m:
                width, base, disp, reg = m.groups()
                m = ("st", width, reg, base, disp)
        if m:
            if isinstance(m, tuple):
                op,w,reg,base,disp=m
            else:
                op,w,reg,base,disp=m.groups()
            # envytools data.rst: $sp is also a base for the immediate-displacement forms.
            base_value = self.sp if base == "sp" else self.regs[int(base[1:])]
            w=int(w); addr=(base_value+(int(disp,16) if disp else 0))&0xffffffff
            if op == "ld":
                if reg is None: raise Stop(f"unsupported load form at PC 0x{pc:x}: {asm}")
                self.regs[int(reg[1:])] = self.read(addr,w,pc)
            else:
                if reg is None: raise Stop(f"unsupported store form at PC 0x{pc:x}: {asm}")
                self.write(addr,w,self.regs[int(reg[1:])],pc)
            return
        # Common ALU forms from Falcon arith.rst. Immediate arithmetic on SP
        # is used for the stack and does not affect the GPR bank.
        # Falcon data.rst: SP arithmetic wraps to the addressable DMEM span.
        m = re.fullmatch(r"add \$sp (-?0x[0-9a-f]+)", asm)
        if m:
            value = int(m[1], 16)
            if m[1].startswith("-"): value = -int(m[1][1:], 16)
            self.sp = (self.sp + value) & self.sp_mask & ~3
            return
        m = re.fullmatch(r"add \$sp \$(r\d+)", asm)
        if m:
            # envytools data.rst add $sp, R2 (opcode f9): $sp += SRC.
            self.sp = (self.sp + self.regs[int(m[1][1:])]) & self.sp_mask & ~3
            return
        m = re.fullmatch(r"push \$(r\d+)", asm)
        if m:
            self.sp = (self.sp - 4) & self.sp_mask
            self.write(self.sp, 32, self.regs[int(m[1][1:])], pc)
            return
        m = re.fullmatch(r"pop \$(r\d+)", asm)
        if m:
            self.regs[int(m[1][1:])] = self.read(self.sp, 32, pc)
            self.sp = (self.sp + 4) & self.sp_mask
            return
        # mpush $rN stores like push $r0, push $r1, ... push $rN: $rN at the
        # lowest address, $r0 at the highest. mpop reads it back. This order is
        # visible in stock's PMU firmware: it builds the first frame of a task
        # by hand, with the argument at word 5 of the 16, and the task takes
        # that argument from $r10 after `mpop $r15`
        # (tests/test_falcon_immediates.py, test_order_of_mpush).
        # Up to 0.9.6 the order was the opposite one. The register count (N+1)
        # and the direction of the stack follow the rule in xpu-forge/ghidra-falcon,
        # data/languages/falcon_stack.sinc, commit 8e4c9493 (AGPL-3.0), which was
        # consulted when this code was written; no code or text from that file is
        # reproduced here. Both agree with stock's prologue/epilogue pairs and
        # with the frame above.
        m = re.fullmatch(r"mpush \$r(\d+)", asm)
        if m:
            high = int(m[1])
            if high > 15: raise Stop(f"invalid mpush register at PC 0x{pc:x}: {asm}")
            count = max(0, min(16, high + 1 + self.mpush_count_delta))
            regs = list(range(count))
            if self.mpush_reverse: regs.reverse()
            self.sp = (self.sp - 4 * count) & self.sp_mask
            for i, reg in enumerate(regs): self.write(self.sp + 4 * i, 32, self.regs[reg], pc)
            return
        m = re.fullmatch(r"mpop(?:add(ret)?|ret)? \$r(\d+)(?: (-?0x[0-9a-f]+))?", asm)
        if m:
            ret, high = (m[1] is not None or asm.startswith("mpopret")), int(m[2])
            if high > 15: raise Stop(f"invalid mpop register at PC 0x{pc:x}: {asm}")
            count = max(0, min(16, high + 1 + self.mpush_count_delta))
            regs = list(range(count))
            if self.mpush_reverse: regs.reverse()
            for i, reg in enumerate(regs): self.regs[reg] = self.read(self.sp + 4 * i, 32, pc)
            self.sp = (self.sp + 4 * count) & self.sp_mask
            if m[3]:
                amount = int(m[3], 16)
                if m[3].startswith("-"): amount = -int(m[3][1:], 16)
                self.sp = (self.sp + amount) & self.sp_mask & ~3     # data.rst: the low 2 bits of $sp are 0
            if ret: self._return(pc)
            return
        # Conditional branches have a condition operand; do not silently
        # interpret them as unconditional just because their target is present.
        m = re.fullmatch(r"(lcall|call|lbra|bra) 0x([0-9a-f]+)", asm)
        if m:
            op,target=m[1],int(m[2],16)
            if op in ("lcall","call"):
                return_pc = self.pc
                self.sp = (self.sp - 4) & self.sp_mask
                self.write(self.sp, 32, return_pc, pc)
                self.stack.append(return_pc)
                self.call_frames.append({"call_pc": pc, "return_pc": return_pc, "call_size": self._current_row_size})
                self.trace["calls"].append({"pc":pc,"target":target}); self.pc=target
            else: self.pc=target
            return
        m = re.fullmatch(r"call \$(r\d+)", asm)
        if m:
            target = self.regs[int(m[1][1:])]
            return_pc = self.pc
            self.sp = (self.sp - 4) & self.sp_mask
            self.write(self.sp, 32, return_pc, pc)
            self.stack.append(return_pc)
            self.call_frames.append({"call_pc": pc, "return_pc": return_pc, "call_size": self._current_row_size})
            self.trace["calls"].append({"pc": pc, "target": target})
            self.pc = target
            return
        if asm in ("ret", "lret"):
            self._return(pc); return
        m = re.fullmatch(r"bra b(8|16|32) \$(r\d+) (0x[0-9a-f]+) (e|ne) 0x([0-9a-f]+)", asm)
        if m:
            width, imm = int(m[1]), int(m[3], 16)
            # No document defines this instruction. An immediate that is narrower than the compare and has its top bit
            # set depends on its extension, and a byte compare with a 16-bit immediate has no clear meaning: stop.
            # A row written by hand has no immediate_bits: then its size gives the width, or both widths must be safe.
            bits = self._current_immediate_bits or {4: 8, 6: 16}.get(self._current_row_size)
            for n in (bits,) if bits else (8, 16) if imm < 0x100 else (16,):
                if width == 8 and n == 16 or n < width and imm >> (n - 1):
                    raise Stop(f"unsupported bra at PC 0x{pc:x}: the meaning of this immediate is not established: {asm}")
            mask = (1 << width) - 1
            equal = (self.regs[int(m[2][1:])] & mask) == (imm & mask)
            if equal == (m[4] == "e"): self.pc = int(m[5], 16)
            return
        m = re.fullmatch(r"bra(?: ((?:not )?\$?p\d|\$?np\d|c|b|o|s|z|e|a|na|be|nc|nb|ae|no|ns|nz|ne|g|le|l|ge))? 0x([0-9a-f]+)", asm)
        if m:
            cc_raw, target = m[1], int(m[2], 16)
            if cc_raw and cc_raw.startswith("not "):
                cc = "np" + cc_raw[4:].lstrip("$")[1:]
            elif cc_raw:
                cc = cc_raw.lstrip("$")
            else:
                cc = None
            f = self.flags
            take = {
                None: True, "c": f["c"], "b": f["c"], "o": f["o"], "s": f["s"],
                "z": f["z"], "e": f["z"], "a": not f["c"] and not f["z"],
                "na": f["c"] or f["z"], "be": f["c"] or f["z"],
                "nc": not f["c"], "nb": not f["c"], "ae": not f["c"],
                "no": not f["o"], "ns": not f["s"], "nz": not f["z"], "ne": not f["z"],
                "g": not (f["o"] ^ f["s"]) and not f["z"],
                "le": (f["o"] ^ f["s"]) or f["z"], "l": f["o"] ^ f["s"],
                "ge": not (f["o"] ^ f["s"]),
            }
            if cc and cc.startswith("p"):
                take[cc] = self.predicates[int(cc[1:])]
            if cc and cc.startswith("np"):
                take[cc] = not self.predicates[int(cc[2:])]
            if take.get(cc, False): self.pc = target
            return
        m = re.fullmatch(r"bra \$(r\d+)", asm)
        if m:
            self.pc = self.regs[int(m[1][1:])]
            return
        if asm.startswith(("iord ","iords ")):
            m=re.fullmatch(r"iords? \$(r\d+) (?:0x([0-9a-f]+)|I\[\$(r\d+)(?:\+\$(r\d+)\*0x4|\+(0x[0-9a-f]+))?\])",asm)
            if not m: raise Stop(f"unsupported I/O read form at PC 0x{pc:x}: {asm}")
            reg=int(m[1][1:])
            if m[2]: port=int(m[2],16)
            else:
                port=self.regs[int(m[3][1:])]
                if m[4]: port += self.regs[int(m[4][1:])] * 4
                if m[5]: port += int(m[5],16)
            if port not in self.io:
                name = self.IO_PORT_NAMES.get(port)
                label = f"{name} (0x{port:x})" if name else f"0x{port:x}"
                raise Stop(f"unknown I/O port {label} at PC 0x{pc:x}")
            value=self.io[port]
            if isinstance(value,list):
                if not value: raise Stop(f"I/O script exhausted at port 0x{port:x} at PC 0x{pc:x}")
                value=value.pop(0)
            self.regs[reg]=value; self.trace["io"].append({"pc":pc,"op":"R","port":port,"value":value}); return
        m=re.fullmatch(r"iowrs? (?:0x([0-9a-f]+)|I\[\$(r\d+)(?:\+\$(r\d+)\*0x4|\+(0x[0-9a-f]+))?\]) \$(r\d+)",asm)
        if m:
            if m[1]: port=int(m[1],16)
            else:
                port=self.regs[int(m[2][1:])]
                if m[3]: port += self.regs[int(m[3][1:])] * 4
                if m[4]: port += int(m[4],16)
            value_reg = int(m[5][1:])
            value = self.regs[value_reg]
            # io.rst defines per-register behaviour (commands on write, status on
            # read, ...); there is no generic register model.  The write is
            # recorded only and the caller's io script remains the model of any
            # later read of the same port.
            self.trace["io"].append({"pc":pc,"op":"W","port":port,"value":value})
            if self.inferred_fuc6_dmem_vm and port == 0x164:
                self.inferred_aperture_enabled = bool(value & 0x10000)
            return
        if asm in ("xcwait", "xdwait"):
            if asm == "xcwait":
                for phys, (virt, flags) in list(self.code_tlb.items()):
                    if flags & 2:
                        self.code_tlb[phys] = (virt, (flags & ~2) | 1)
            return
        m = re.fullmatch(r"(xcld|xdld|xdst) \$(r\d+) \$(r\d+)", asm)
        if m:
            mode = {"xcld": "code_load", "xdld": "data_load", "xdst": "data_store"}[m[1]]
            port_bits = {"code_load": 0, "data_load": 8, "data_store": 12}[mode]
            ext_offset = self.regs[int(m[2][1:])]
            local = self.regs[int(m[3][1:])] & 0xffff
            external_base = self.special["xcbase"] if mode == "code_load" else self.special["xdbase"]
            xfer_port = (self.special["xtargets"] >> port_bits) & 7
            self.trace["xfer"].append({"pc": pc, "mode": mode,
                "port": xfer_port,
                "external_base": external_base, "external_offset": ext_offset,
                "local_address": local})
            # xfer.rst: the external address is ($ext_base << 8) + $ext_offset
            # and port selects the external space.  The code page source below
            # uses $ext_offset in port 0's memory only, so any other base/port
            # would silently load the wrong page: stop instead.
            if mode == "code_load" and (external_base != 0 or xfer_port != 0):
                raise Stop(f"xcld external base/port is not modelled at PC 0x{pc:x}: "
                           f"xcbase 0x{external_base:x}, port {xfer_port}")
            if mode != "code_load" or self.external_code is None or self.decode_code_page is None:
                raise Stop(f"external memory input is not mapped for {mode} at PC 0x{pc:x}")
            if (ext_offset & 0xff) or (local & 0xff) or ext_offset + 0x100 > len(self.external_code):
                raise Stop(f"invalid code page source/destination at PC 0x{pc:x}: ext 0x{ext_offset:x}, local 0x{local:x}")
            page_rows = self.decode_code_page(self.external_code[ext_offset:ext_offset + 0x100], ext_offset)
            phys_page, virt_page = local >> 8, ext_offset >> 8
            # The page's previous contents no longer exist; drop their rows.
            for ppc in [ppc for ppc in self.physical_rows if ppc >> 8 == phys_page]:
                del self.physical_rows[ppc]
            for item in page_rows:
                vpc = int(item["pc"])
                if vpc >> 8 == virt_page:
                    ppc = (phys_page << 8) | (vpc & 0xff)
                    self.physical_rows[ppc] = {**item, "pc": ppc}
            self.physical_code[local:local + 0x100] = self.external_code[ext_offset:ext_offset + 0x100]
            # xcld maps the page busy; xcwait marks it usable.
            self.code_tlb[phys_page] = (virt_page, 2)
            return
        if asm.startswith(("vtlb ", "ptlb ")):
            m = re.fullmatch(r"(vtlb|ptlb) \$(r\d+) \$(r\d+)", asm)
            if not m: raise Stop(f"unsupported TLB read form at PC 0x{pc:x}: {asm}")
            dst, arg = int(m[2][1:]), self.regs[int(m[3][1:])]
            if m[1] == "ptlb":
                virt, flags = self.code_tlb.get(arg, (0, 0))
                result = (virt << 8) | (flags << 24)
            else:
                virt_page = (arg >> 8) & 0xffff
                hits = [(phys, flags) for phys, (virt, flags) in self.code_tlb.items()
                        if flags and virt == virt_page]
                flags = 0
                for _, page_flags in hits: flags |= page_flags
                # vm.rst VTLB: the loop assigns phys = i on every match, so a
                # multihit result carries the last matching physical page.
                result = ((hits[-1][0] if hits else 0) | (flags << 24) |
                          (0x80000000 if not hits else 0) |
                          (0x40000000 if len(hits) > 1 else 0))
            self.regs[dst] = result & 0xffffffff
            return
        if asm.startswith("itlb "):
            m = re.fullmatch(r"itlb \$(r\d+)", asm)
            if not m: raise Stop(f"unsupported ITLB form at PC 0x{pc:x}: {asm}")
            phys = self.regs[int(m[1][1:])]
            if not self.code_tlb.get(phys, (0, 0))[1] & 4:
                self.code_tlb.pop(phys, None)
            return
        raise Stop(f"unsupported {asm.split()[0] if asm else 'empty'} at PC 0x{pc:x}: {asm}")

    def _return(self, pc):
        # envytools branch.rst ret operation: $pc = LD(32, $sp); $sp += 4.
        # A return address placed on the stack without a tracked call is valid;
        # when a tracked call frame exists keep the return-address invariant check.
        target = self.read(self.sp, 32, pc)
        self.sp = (self.sp + 4) & self.sp_mask
        if not self.call_frames:
            self.pc = target
            return
        frame = self.call_frames.pop()
        self.stack.pop()
        if target != frame["return_pc"] or target != frame["call_pc"] + frame["call_size"]:
            raise Stop(f"return invariant failed at PC 0x{pc:x}: target 0x{target:x} is not immediately after call at PC 0x{frame['call_pc']:x} (expected 0x{frame['return_pc']:x})")
        self.pc = target
