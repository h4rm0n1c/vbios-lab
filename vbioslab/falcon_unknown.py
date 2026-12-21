"""Opt-in taint executor for bounded Falcon path exploration.

Unknown input shadow state is kept separate from the ordinary Falcon values so
the strict interpreter and its default results are untouched. Shadow values
may be copied and stored. They stop execution if they affect control flow,
addresses, or externally visible writes.
"""
import re

try:
    from .falcon_exec import Falcon, Stop, UnknownValue
except ImportError:  # direct module import used by the repository's tests
    from falcon_exec import Falcon, Stop, UnknownValue


class UnknownFalcon(Falcon):
    def __init__(self, *args, branch_io240=None, aperture_inputs=None, **kwargs):
        self._store_source = None
        self.unknown_dmem = {}
        super().__init__(*args, **kwargs)
        self.branch_io240 = branch_io240
        self.aperture_inputs = dict(aperture_inputs or {})
        self.aperture_write_bytes = {}
        self.unknown_regs = {}
        self.pending_unknown = None
        self._store_source = None
        self.trace["unknowns"] = []
        self.trace["aperture_writes"] = []
        self.trace["own_write_reads"] = []

    def _unknown(self, source, pc):
        u = UnknownValue(source, pc, len(self.trace["pcs"]))
        self.trace["unknowns"].append({"source": source, "pc": hex(pc), "step": len(self.trace["pcs"])})
        return u

    def _is_unknown_address(self, addr, width):
        if addr >= self.INFERRED_FUC6_DMEM_VA_MAX and addr & 0x10000000:
            return True
        return False

    def read(self, addr, width, pc):
        if self._is_unknown_address(addr, width):
            n = width // 8
            if n and all((addr + i) in self.aperture_write_bytes for i in range(n)):
                value = sum(self.aperture_write_bytes[addr + i] << (8 * i) for i in range(n))
                self.trace["own_write_reads"].append({
                    "step": len(self.trace["pcs"]), "pc": pc, "address": addr,
                    "width": width, "value": value, "source": "own write",
                })
                return value
            if addr in self.aperture_inputs:
                return self.aperture_inputs[addr]
            self.pending_unknown = self._unknown(f"MMIO D[0x{addr:x}]", pc)
            return 0
        n = width // 8
        if addr in self.unknown_dmem and self.unknown_dmem[addr] is not None:
            self.pending_unknown = self.unknown_dmem[addr]
            return 0
        return super().read(addr, width, pc)

    def write(self, addr, width, value, pc):
        if self._is_unknown_address(addr, width):
            if self._store_source is not None:
                raise Stop(f"{self._store_source!r} reaches MMIO write value at PC 0x{pc:x}")
            mask = (1 << width) - 1
            value &= mask
            n = width // 8
            for i in range(n):
                self.aperture_write_bytes[addr + i] = (value >> (8 * i)) & 0xff
            self.trace["aperture_writes"].append({
                "step": len(self.trace["pcs"]), "pc": pc, "address": addr,
                "width": width, "value": value,
                "space": (addr >> 26) & 3, "offset": addr & 0xffffff,
            })
            return
        if isinstance(value, UnknownValue) or self._store_source is not None:
            value = self._store_source or value
            n = width // 8
            for off in range(addr, addr + n):
                self.unknown_dmem[off] = value
            self.trace["dmem"].append({"pc": pc, "op": "W", "address": addr, "width": width,
                                       "unknown": repr(value)})
            return
        for off in range(addr, addr + width // 8):
            self.unknown_dmem.pop(off, None)
        super().write(addr, width, value, pc)

    def _step(self, pc, asm):
        # Identify address and branch sinks before the integer shadow can be
        # consulted by Falcon._step. Values otherwise move with conservative
        # register taint through scalar operations.
        regs = [int(x) for x in re.findall(r"\$r(\d+)", asm)]
        m = re.fullmatch(r"iords? \$(r\d+) (?:0x([0-9a-f]+)|I\[.*)", asm)
        if m:
            dst = int(m[1][1:])
            if m[2]: port = int(m[2], 16)
            else:
                am = re.search(r"I\[\$(r\d+)", asm)
                port = self.regs[int(am[1][1:])] if am else -1
            if port == 0x240 and self.branch_io240 is not None:
                value = self.branch_io240
                self.regs[dst] = value
                self.unknown_regs.pop(dst, None)
                self.trace["io"].append({"pc": pc, "op": "R", "port": port, "value": value,
                                         "branch_choice": f"bit0={value & 1}"})
                self.trace.setdefault("branch_choices", []).append({"pc": hex(pc), "port": "0x240",
                                                                       "bit0": value & 1})
                return
            if port not in self.io:
                u = self._unknown(f"I/O 0x{port:x}", pc)
                self.regs[dst] = 0
                self.unknown_regs[dst] = u
                self.trace["io"].append({"pc": pc, "op": "R", "port": port, "unknown": repr(u)})
                return
            if self.io[port] is None:
                u = self._unknown(f"I/O 0x{port:x}", pc)
                self.regs[dst] = 0
                self.unknown_regs[dst] = u
                self.trace["io"].append({"pc": pc, "op": "R", "port": port, "unknown": repr(u)})
                return
        if re.match(r"(?:bra|call) \$r", asm):
            r = regs[0]
            if r in self.unknown_regs:
                raise Stop(f"{self.unknown_regs[r]!r} reaches call/branch target at PC 0x{pc:x}")
        if asm.startswith("bra"):
            tainted = [self.unknown_regs[r] for r in regs if r in self.unknown_regs]
            if tainted:
                raise Stop(f"{tainted[0]!r} reaches branch condition at PC 0x{pc:x}")
            if self.trace.get("flags_unknown"):
                raise Stop(f"{self.trace['flags_unknown']!r} reaches branch condition at PC 0x{pc:x}")
        if asm.startswith(("ld ", "st ", "iords", "iord", "iowr", "iowrs", "xcld", "xdld", "xdst")):
            if asm.startswith(("ld ", "iords", "iord")):
                addr_regs = regs[1:]
            elif asm.startswith(("st ", "iowr")):
                addr_regs = regs[:-1]
            else:
                addr_regs = regs
            for r in addr_regs:
                if r in self.unknown_regs:
                    raise Stop(f"{self.unknown_regs[r]!r} reaches address at PC 0x{pc:x}: {asm}")
        if asm.startswith(("iowr ", "iowrs ")) and regs and regs[-1] in self.unknown_regs:
            raise Stop(f"{self.unknown_regs[regs[-1]]!r} reaches I/O write value at PC 0x{pc:x}")
        # Opaque values stored to DMEM are preserved by write(); stop only if
        # a later operation needs their numeric result to affect a decision.
        dst = regs[0] if regs else None
        source_unknown = [self.unknown_regs[r] for r in regs[1:] if r in self.unknown_regs]
        # The destination is also a source only in the two-operand forms
        # (`add $rA $rB` is rA += rB; `cmp`/`test` read both). A three-operand
        # form (`mulu $rD $rA $rB`, `and $rD $rA 0x40`) overwrites rD without reading it,
        # so a stale token in rD must not survive the instruction.
        if dst in self.unknown_regs and re.match(r"(?:and|or|xor|add|adc|sub|sbb|cmp|test|shl|shr|sar|mulu|muls)\b", asm):
            operands = [t for t in asm.split()[1:] if not re.fullmatch(r"b(?:8|16|32)", t)]
            if len(operands) < 3 or asm.startswith(("cmp", "test")):
                source_unknown.append(self.unknown_regs[dst])
        # AND with an immediate zero has a trivial, fully-known result.
        if source_unknown and re.fullmatch(r"and \$(r\d+) 0x0", asm):
            source_unknown = []
            self.unknown_regs.pop(dst, None)
        if asm.startswith("st ") and regs and regs[-1] in self.unknown_regs:
            self._store_source = self.unknown_regs[regs[-1]]
        else:
            self._store_source = None
        if source_unknown and (asm.startswith("bra") or asm.startswith("call")):
            raise Stop(f"{source_unknown[0]!r} reaches branch/call condition at PC 0x{pc:x}")
        if not source_unknown and re.match(r"(?:and|or|xor|add|adc|sub|sbb|cmp|test|shl|shr|sar)\b", asm):
            self.trace.pop("flags_unknown", None)
        super()._step(pc, asm)
        pending = self.pending_unknown
        if self.pending_unknown is not None and dst is not None:
            self.unknown_regs[dst] = self.pending_unknown
            self.pending_unknown = None
            self.regs[dst] = 0
        if source_unknown and dst is not None and not asm.startswith("st "):
            self.unknown_regs[dst] = source_unknown[0]
            self.regs[dst] = 0
            if re.match(r"(?:and|or|xor|add|adc|sub|sbb|cmp|test|shl|shr|sar)", asm):
                self.trace["flags_unknown"] = source_unknown[0]
        elif pending is None and dst is not None and re.match(
                r"(?:clear|mov|sethi|ld|iords?|and|or|xor|add|adc|sub|sbb|shl|shr|sar|mulu|muls|neg|not)\b",
                asm):
            self.unknown_regs.pop(dst, None)
