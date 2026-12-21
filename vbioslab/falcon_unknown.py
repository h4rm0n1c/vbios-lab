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
    class CompositeUnknown:
        """A conservative union whose repr retains the legacy first-source prefix."""
        def __init__(self, values):
            flat = []
            for value in values:
                flat.extend(value.sources if isinstance(value, UnknownFalcon.CompositeUnknown) else [value])
            seen = set()
            self.sources = tuple(x for x in flat if not (repr(x) in seen or seen.add(repr(x))))
            self.source = self.sources[0].source

        def __repr__(self):
            first = repr(self.sources[0])
            if len(self.sources) == 1:
                return first
            return first + " [also " + ", ".join(repr(x) for x in self.sources[1:]) + "]"

    @classmethod
    def _union(cls, values):
        values = [v for v in values if v is not None]
        if not values: return None
        if len(values) == 1 and not isinstance(values[0], cls.CompositeUnknown): return values[0]
        return cls.CompositeUnknown(values)

    def __init__(self, *args, branch_io240=None, aperture_inputs=None, **kwargs):
        self._store_source = None
        self.unknown_dmem = {}
        super().__init__(*args, **kwargs)
        self.branch_io240 = branch_io240
        self.aperture_inputs = dict(aperture_inputs or {})
        self.aperture_write_bytes = {}
        self.unknown_regs = {}
        # Sized register operations need byte-accurate shadow state. Entries
        # are four dependency tokens (or None), least significant byte first.
        self.unknown_reg_bytes = {}
        self.unknown_sp = None
        self.unknown_special = {}
        self.pending_unknown = None
        self._store_source = None
        self.trace["unknowns"] = []
        self.trace["aperture_writes"] = []
        self.trace["own_write_reads"] = []
        self.flag_unknowns = {}

    def _reg_bytes(self, reg):
        if reg not in self.unknown_reg_bytes and reg in self.unknown_regs:
            self.unknown_reg_bytes[reg] = [self.unknown_regs[reg]] * 4
        return self.unknown_reg_bytes.get(reg, [None] * 4)

    def _reg_token(self, reg, count=4):
        values = self._reg_bytes(reg)[:count]
        unique = []
        seen = set()
        for value in values:
            if value is not None and repr(value) not in seen:
                seen.add(repr(value)); unique.append(value)
        return self._union(unique)

    def _put_reg_bytes(self, reg, deps):
        deps = list(deps)
        if any(x is not None for x in deps):
            self.unknown_reg_bytes[reg] = deps
            self.unknown_regs[reg] = self._reg_token(reg)
        else:
            self.unknown_reg_bytes.pop(reg, None)
            self.unknown_regs.pop(reg, None)

    def _flag_sources(self, names):
        values = [self.flag_unknowns.get(name) for name in names if self.flag_unknowns.get(name) is not None]
        if not self.flag_unknowns and self.trace.get("flags_unknown") is not None:
            values.append(self.trace["flags_unknown"])
        return self._union(values)

    def _set_flag_sources(self, names, token):
        for name in names:
            if token is None: self.flag_unknowns.pop(name, None)
            else: self.flag_unknowns[name] = token
        aggregate = self._union(list(self.flag_unknowns.values()))
        if aggregate is None: self.trace.pop("flags_unknown", None)
        else: self.trace["flags_unknown"] = aggregate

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

    def _return(self, pc):
        # A return address read from DMEM must never silently become the
        # concrete stand-in 0: stop with the token that reaches it.
        slots = [(self.sp + i) & self.sp_mask for i in range(4)]
        tokens = [self.unknown_dmem.get(slot) for slot in slots]
        token = self._union([t for t in tokens if t is not None])
        if token is not None:
            raise Stop(f"{token!r} reaches return address at PC 0x{pc:x}")
        super()._return(pc)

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
                raise Stop(f"{self._union(tainted)!r} reaches branch condition at PC 0x{pc:x}")
            cc = re.match(r"bra(?: ((?:not )?\$?p\d|\$?np\d|c|b|o|s|z|e|a|na|be|nc|nb|ae|no|ns|nz|ne|g|le|l|ge))? ", asm)
            cond = (cc[1] if cc else None) or ""
            bits = ("p" + cond[-1],) if "p" in cond else (
                ("c", "z") if cond in ("a", "na", "be") else
                ("c",) if cond in ("c", "b", "nc", "nb", "ae") else
                ("o",) if cond in ("o", "no") else
                ("s",) if cond in ("s", "ns") else
                ("z",) if cond in ("z", "e", "nz", "ne") else
                ("o", "s", "z") if cond in ("g", "le", "l", "ge") else ())
            flag_token = self._flag_sources(bits)
            if flag_token is not None:
                raise Stop(f"{flag_token!r} reaches branch condition at PC 0x{pc:x}")
        sleep = re.fullmatch(r"sleep \$?(p\d|c|o|s|z|ie[012]|is[012]|ta)", asm)
        if sleep:
            flag_token = self._flag_sources((sleep[1],))
            if flag_token is not None:
                raise Stop(f"{flag_token!r} reaches sleep condition at PC 0x{pc:x}")
        if asm.startswith(("ld ", "st ", "push ", "pop ", "mpush ", "mpop", "call ", "ret", "lret")):
            uses_sp = "$sp" in asm or asm.startswith(("push ", "pop ", "mpush ", "mpop", "call ", "ret", "lret"))
            if uses_sp and self.unknown_sp is not None:
                raise Stop(f"{self.unknown_sp!r} reaches stack/address at PC 0x{pc:x}: {asm}")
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
        if asm.startswith("xcld") and any(k in self.unknown_special for k in ("xcbase", "xtargets")):
            token = self._union([self.unknown_special.get("xcbase"), self.unknown_special.get("xtargets")])
            raise Stop(f"{token!r} reaches xfer parameter at PC 0x{pc:x}: {asm}")
        if asm.startswith(("xdld", "xdst")) and any(k in self.unknown_special for k in ("xdbase", "xtargets")):
            token = self._union([self.unknown_special.get("xdbase"), self.unknown_special.get("xtargets")])
            raise Stop(f"{token!r} reaches xfer parameter at PC 0x{pc:x}: {asm}")
        if asm.startswith(("iowr ", "iowrs ")) and regs and regs[-1] in self.unknown_regs:
            raise Stop(f"{self.unknown_regs[regs[-1]]!r} reaches I/O write value at PC 0x{pc:x}")
        # Opaque values stored to DMEM are preserved by write(); stop only if
        # a later operation needs their numeric result to affect a decision.
        dst = regs[0] if regs else None
        sized = re.match(r"\w+ b(8|16)\b", asm)
        sized_count = (int(sized[1]) // 8) if sized else 4
        # Sized register reads consume only the low bytes. Address operands
        # are checked above as full-width values and remain conservative.
        source_unknown = [self._reg_token(r, sized_count) for r in regs[1:]
                          if self._reg_token(r, sized_count) is not None]
        if re.fullmatch(r"mov \$r\d+ \$sp", asm) and self.unknown_sp is not None:
            source_unknown.append(self.unknown_sp)
        sp_add = re.fullmatch(r"add \$sp \$(r\d+)", asm)
        sp_add_source = self.unknown_regs.get(int(sp_add[1][1:])) if sp_add else None
        special_read = re.fullmatch(r"mov \$r\d+ \$(xcbase|xdbase|xtargets|iv0|iv1|tv)", asm)
        if special_read and special_read[2] in self.unknown_special:
            source_unknown.append(self.unknown_special[special_read[2]])
        if re.fullmatch(r"mov \$r\d+ \$flags", asm):
            token = self._flag_sources(tuple(self.flags) + tuple(self.control_flags) + tuple(f"p{i}" for i in range(8)))
            if token is not None: source_unknown.append(token)
        xbit_flag = re.fullmatch(r"xbit \$r\d+ \$\w+ (?:\$?(p\d|c|o|s|z))", asm)
        if xbit_flag:
            token = self._flag_sources((xbit_flag[1],))
            if token is not None: source_unknown.append(token)
        # The destination is also a source only in the two-operand forms
        # (`add $rA $rB` is rA += rB; `cmp`/`test` read both). A three-operand
        # form (`mulu $rD $rA $rB`, `and $rD $rA 0x40`) overwrites rD without reading it,
        # so a stale token in rD must not survive the instruction.
        if dst in self.unknown_regs and re.match(r"(?:and|or|xor|add|adc|sub|sbb|cmp|cmpu|cmps|test|shl|shr|sar|mulu|muls|sext)\b", asm):
            operands = [t for t in asm.split()[1:] if not re.fullmatch(r"b(?:8|16|32)", t)]
            if len(operands) < 3 or asm.startswith(("cmp", "test")):
                source_unknown.append(self._reg_token(dst, sized_count))
        # These instructions preserve some bits of DST even when their visible
        # syntax has a separate source operand. Their old high/unselected bits
        # are real inputs to the resulting 32-bit register value.
        if dst in self.unknown_regs and re.match(
                r"(?:mov b(?:8|16)|sethi|(?:shl|shr|sar|shlc|shrc) b(?:8|16)|"
                r"(?:not|neg|hswap) b(?:8|16)|ins|bset|bclr|btgl)\b", asm):
            if re.match(r"mov b(?:8|16)\b", asm):
                # Old upper bytes remain represented in their own slots below;
                # they must not contaminate the newly copied low bytes.
                pass
            else:
                source_unknown.append(self._reg_token(dst, 4))
        if dst in self.unknown_regs and re.fullmatch(r"(?:not|neg|hswap)(?: b(?:8|16|32))? \$r\d+", asm):
            source_unknown.append(self._reg_token(dst, sized_count))
        if re.match(r"setf\b", asm) and dst in self.unknown_regs:
            source_unknown.append(self.unknown_regs[dst])
        if re.match(r"(?:adc|sbb|shlc|shrc)\b", asm):
            token = self._flag_sources(("c",))
            if token is not None: source_unknown.append(token)
        # Immediate AND masks preserve dependencies byte by byte only where
        # the corresponding immediate byte is nonzero. Register-register AND
        # remains conservative.
        and_mask = re.fullmatch(
            r"and(?: b(8|16|32))? \$(r\d+)(?: \$(r\d+))? (0x[0-9a-f]+|\d+)", asm)
        and_result_bytes = None
        if and_mask:
            width_bytes = int(and_mask[1]) // 8 if and_mask[1] else 4
            target = int(and_mask[2][1:])
            source_regs = [target] if and_mask[3] is None else [int(and_mask[3][1:])]
            immediate = int(and_mask[4], 0)
            and_result_bytes = list(self._reg_bytes(target))
            for i in range(width_bytes):
                byte_dep = self._union([self._reg_bytes(r)[i] for r in source_regs])
                and_result_bytes[i] = byte_dep if (immediate >> (8 * i)) & 0xff else None
            source_unknown = [x for x in and_result_bytes[:width_bytes] if x is not None]
        if asm.startswith("st ") and regs and regs[-1] in self.unknown_regs:
            store_width = re.match(r"st b(8|16|32)\b", asm)
            self._store_source = self._reg_token(regs[-1], int(store_width[1]) // 8 if store_width else 4)
        elif asm.startswith("push ") and regs and regs[0] in self.unknown_regs:
            self._store_source = self.unknown_regs[regs[0]]
        else:
            self._store_source = None
        if source_unknown and (asm.startswith("bra") or asm.startswith("call")):
            raise Stop(f"{self._union(source_unknown)!r} reaches branch/call condition at PC 0x{pc:x}")
        super()._step(pc, asm)
        pending = self.pending_unknown
        flag_move_source = (self.unknown_regs.get(regs[0])
                            if re.fullmatch(r"mov \$flags \$r\d+", asm) and regs else None)
        sp_move_source = (self.unknown_regs.get(regs[0])
                          if re.fullmatch(r"mov \$sp \$r\d+", asm) and regs else None)
        special_move_source = (self.unknown_regs.get(int(re.fullmatch(
            r"mov \$(?:xcbase|xdbase|xtargets|iv0|iv1|tv) \$(r\d+)", asm)[1][1:]))
            if re.fullmatch(r"mov \$(?:xcbase|xdbase|xtargets|iv0|iv1|tv) \$r\d+", asm) else None)
        if self.pending_unknown is not None and dst is not None:
            self.unknown_regs[dst] = self.pending_unknown
            self.pending_unknown = None
            self.regs[dst] = 0
        if self.pending_unknown is not None:
            token, self.pending_unknown = self.pending_unknown, None
            raise Stop(f"{token!r} was read but not consumed at PC 0x{pc:x}")
        compare_only = re.match(r"(?:cmp|cmpu|cmps)\b", asm)
        old_dst_bytes = self._reg_bytes(dst) if dst is not None else [None] * 4
        if source_unknown and dst is not None and not asm.startswith("st ") and not compare_only:
            self.unknown_regs[dst] = self._union(source_unknown)
            self.regs[dst] = 0
        elif pending is None and dst is not None and re.match(
                r"(?:clear|mov|sethi|ld|iords?|and|or|xor|add|adc|sub|sbb|shl|shr|sar|mulu|muls|neg|not)\b",
                asm):
            self.unknown_regs.pop(dst, None)
        # Replace only bytes written by b8/b16 operations; full-width writes
        # conservatively give every output byte the union of all dependencies.
        if dst is not None and re.match(r"(?:clear|mov|sethi|ld|iords?|and|or|xor|add|adc|sub|sbb|shl|shr|sar|mulu|muls|neg|not)\b", asm):
            if pending is not None:
                out_dep = pending
            elif source_unknown:
                out_dep = self._union(source_unknown)
            else:
                out_dep = None
            written = sized_count if sized else 4
            new_bytes = list(old_dst_bytes)
            for i in range(written): new_bytes[i] = out_dep
            self._put_reg_bytes(dst, new_bytes)
            if and_result_bytes is not None:
                self._put_reg_bytes(dst, and_result_bytes)
        written_flags = ()
        if re.match(r"(?:cmpu|cmps)\b", asm): written_flags = ("c", "z")
        elif re.match(r"cmp\b", asm): written_flags = ("c", "o", "s", "z")
        elif re.match(r"(?:and|or|xor|add|adc|sub|sbb|shl|shr|sar|shlc|shrc)\b", asm):
            written_flags = ("c", "o", "s", "z")
        elif re.match(r"(?:setf|not|neg|hswap)\b", asm): written_flags = ("o", "s", "z")
        elif re.match(r"(?:xbit|extrs?|sext)\b", asm): written_flags = ("s", "z")
        if written_flags:
            self._set_flag_sources(written_flags, self._union(source_unknown))
        if re.fullmatch(r"mov \$flags \$r\d+", asm):
            flag_bits = ("c", "o", "s", "z", *(f"p{i}" for i in range(8)),
                         "ie0", "ie1", "ie2", "is0", "is1", "is2", "ta")
            self._set_flag_sources(flag_bits, self._union([flag_move_source]))
        flag_bit_op = re.fullmatch(r"(?:bset|bclr|btgl) \$flags \$?(p\d|c|o|s|z|ie[012]|is[012]|ta)", asm)
        if flag_bit_op:
            name = flag_bit_op[1]
            token = self._flag_sources((name,)) if asm.startswith("btgl") else None
            self._set_flag_sources((name,), token)
        if re.fullmatch(r"mov \$sp \$r\d+", asm):
            self.unknown_sp = sp_move_source
        elif re.fullmatch(r"add \$sp \$(?:r\d+)", asm):
            self.unknown_sp = self._union([self.unknown_sp, sp_add_source])
        elif re.fullmatch(r"add \$sp -?0x[0-9a-f]+", asm):
            pass
        special_write = re.fullmatch(r"mov \$(xcbase|xdbase|xtargets|iv0|iv1|tv) \$(r\d+)", asm)
        if special_write:
            token = special_move_source
            if token is None: self.unknown_special.pop(special_write[1], None)
            else: self.unknown_special[special_write[1]] = token
