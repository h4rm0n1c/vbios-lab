"""Small, bounded executor for envydis Falcon instruction rows.

This deliberately consumes the existing firmware index format; it is not a
decoder and stops when an instruction or input is outside the implemented
subset.
"""
import re


class Stop(Exception):
    pass


class Falcon:
    def __init__(self, rows, dmem_size=0x10000, dmem=None, io=None):
        self.rows = {int(x["pc"]): x for x in rows}
        self.regs = [0] * 16
        self.flags = {"z": False, "c": False, "o": False, "s": False}
        self.sp = 0
        self.pc = min(self.rows) if self.rows else 0
        self.stack = []
        self.call_frames = []
        self.dmem = bytearray(dmem_size)
        self.known = bytearray(dmem_size)
        self.sp_mask = dmem_size - 1 if dmem_size and dmem_size & (dmem_size - 1) == 0 else 0xffffffff
        self.io = io or {}
        self.trace = {"pcs": [], "calls": [], "dmem": [], "io": []}
        if dmem:
            for addr, value in dmem.items():
                self.write(addr, 32, value, self.pc)
        self.trace["dmem"].clear()

    def read(self, addr, width, pc):
        n = width // 8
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
        if addr % n:
            raise Stop(f"unaligned DMEM write{width} at 0x{pc:x}: D[0x{addr:x}]")
        if addr < 0 or addr + n > len(self.dmem):
            raise Stop(f"DMEM fault at 0x{pc:x}: write{width} D[0x{addr:x}]")
        self.dmem[addr:addr+n] = int(value & ((1 << width)-1)).to_bytes(n, "little")
        self.known[addr:addr+n] = b"\1" * n
        self.trace["dmem"].append({"pc": pc, "op": "W", "address": addr, "width": width, "value": value & ((1 << width)-1)})

    def run(self, start=None, budget=10000):
        if start is not None:
            self.pc = start
        reason = "step budget"
        for _ in range(budget):
            pc = self.pc
            row = self.rows.get(pc)
            if row is None:
                reason = f"no instruction row at PC 0x{pc:x}"
                break
            asm = row["asm"].strip()
            self.trace["pcs"].append(pc)
            self.pc += row["size"]
            try:
                self._step(pc, asm)
            except Stop as e:
                reason = str(e)
                break
        return {"reason": reason, "pc": self.pc, "steps": len(self.trace["pcs"]), "trace": self.trace}

    def _step(self, pc, asm):
        m = re.fullmatch(r"clear(?: b(?:8|16|32))? \$(r\d+)", asm)
        if m:
            self.regs[int(m[1][1:])] = 0; return
        m = re.fullmatch(r"mov \$(r\d+) \$(r\d+)", asm)
        if m:
            self.regs[int(m[1][1:])] = self.regs[int(m[2][1:])]; return
        m = re.fullmatch(r"mov b(8|16|32) \$(r\d+) \$(r\d+)", asm)
        if m:
            width, dst, src = int(m[1]), int(m[2][1:]), int(m[3][1:])
            mask = (1 << width) - 1
            self.regs[dst] = ((self.regs[dst] & ~mask) | (self.regs[src] & mask)) & 0xffffffff
            return
        m = re.fullmatch(r"(shl|shr|sar) b(8|16|32) \$(r\d+) (-?0x[0-9a-f]+)", asm)
        if m:
            op, width, reg, count = m[1], int(m[2]), int(m[3][1:]), int(m[4], 16)
            if m[4].startswith("-"): count = -int(m[4][1:], 16)
            bits = self.regs[reg] & ((1 << width) - 1)
            count &= {8: 7, 16: 15, 32: 31}[width]
            if op == "shl": value = bits << count
            elif op == "shr": value = bits >> count
            else:
                sign = 1 << (width - 1)
                signed = bits - (1 << width) if bits & sign else bits
                value = signed >> count
            mask = (1 << width) - 1
            if count == 0:
                carry = 0
            elif op == "shl":
                carry = (bits >> (width - count)) & 1
            else:
                carry = (bits >> (count - 1)) & 1
            self.regs[reg] = ((self.regs[reg] & ~mask) | (value & mask)) & 0xffffffff
            result = value & mask
            self.flags.update(c=bool(carry), o=False,
                              s=bool(result & (1 << (width - 1))), z=(result == 0))
            return
        m = re.fullmatch(r"(and|or|xor) \$(r\d+) (\$(r\d+)|0x[0-9a-f]+)", asm)
        if m:
            dst = int(m[2][1:]); src = self.regs[int(m[4][1:])] if m[4] else int(m[3], 16)
            if m[1] == "and": value = self.regs[dst] & src
            elif m[1] == "or": value = self.regs[dst] | src
            else: value = self.regs[dst] ^ src
            self.regs[dst] = value & 0xffffffff
            self.flags.update(c=False, o=False, s=bool(value & 0x80000000), z=((value & 0xffffffff) == 0))
            return
        m = re.fullmatch(r"mov \$sp \$(r\d+)", asm)
        if m:
            self.sp = self.regs[int(m[1][1:])] & self.sp_mask & ~3; return
        m = re.fullmatch(r"mov \$(r\d+) \$sp", asm)
        if m:
            self.regs[int(m[1][1:])] = self.sp; return
        m = re.fullmatch(r"mov \$(r\d+) (-?0x[0-9a-f]+)", asm)
        if m:
            self.regs[int(m[1][1:])] = int(m[2], 16) & 0xffffffff; return
        m = re.fullmatch(r"sethi \$(r\d+) (0x[0-9a-f]+)", asm)
        if m:
            i=int(m[1][1:]); self.regs[i]=(self.regs[i]&0xffff)|((int(m[2],16)&0xffff)<<16); return
        m = re.fullmatch(r"(ld|st) b(8|16|32)(?: \$(r\d+))? D\[\$(r\d+)(?:\+(0x[0-9a-f]+))?\]", asm)
        if not m:
            # envydis prints stores as `st b32 D[$rN] $rM`.
            m = re.fullmatch(r"st b(8|16|32) D\[\$(r\d+)(?:\+(0x[0-9a-f]+))?\] \$(r\d+)", asm)
            if m:
                width, base, disp, reg = m.groups()
                m = ("st", width, reg, base, disp)
        if m:
            if isinstance(m, tuple):
                op,w,reg,base,disp=m
            else:
                op,w,reg,base,disp=m.groups()
            w=int(w); addr=(self.regs[int(base[1:])]+(int(disp,16) if disp else 0))&0xffffffff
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
        # Stack-multiple semantics were rederived from local GP102 PMU LS
        # prologue/epilogue pairs. External rule source: xpu-forge/ghidra-falcon,
        # data/languages/falcon_stack.sinc, commit 8e4c9493 (AGPL-3.0); no
        # source code or text from that file is reproduced here.
        m = re.fullmatch(r"mpush \$r(\d+)", asm)
        if m:
            high = int(m[1])
            if high > 15: raise Stop(f"invalid mpush register at PC 0x{pc:x}: {asm}")
            self.sp = (self.sp - 4 * (high + 1)) & self.sp_mask
            for i in range(high + 1): self.write(self.sp + 4 * i, 32, self.regs[i], pc)
            return
        m = re.fullmatch(r"mpop(?:add(ret)?|ret)? \$r(\d+)(?: (-?0x[0-9a-f]+))?", asm)
        if m:
            ret, high = (m[1] is not None or asm.startswith("mpopret")), int(m[2])
            if high > 15: raise Stop(f"invalid mpop register at PC 0x{pc:x}: {asm}")
            for i in range(high + 1): self.regs[i] = self.read(self.sp + 4 * i, 32, pc)
            self.sp = (self.sp + 4 * (high + 1)) & self.sp_mask
            if m[3]:
                amount = int(m[3], 16)
                if m[3].startswith("-"): amount = -int(m[3][1:], 16)
                self.sp = (self.sp + amount) & self.sp_mask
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
                self.call_frames.append({"call_pc": pc, "return_pc": return_pc})
                self.trace["calls"].append({"pc":pc,"target":target}); self.pc=target
            else: self.pc=target
            return
        if asm in ("ret", "lret"):
            self._return(pc); return
        if asm.startswith(("iord ","iords ")):
            m=re.fullmatch(r"iords? \$(r\d+) (?:0x([0-9a-f]+)|I\[\$(r\d+)\])",asm)
            if not m: raise Stop(f"unsupported I/O read form at PC 0x{pc:x}: {asm}")
            reg=int(m[1][1:]); port=int(m[2],16) if m[2] else self.regs[int(m[3][1:])] * 4
            if port not in self.io: raise Stop(f"unknown I/O port 0x{port:x} at PC 0x{pc:x}")
            value=self.io[port]; self.regs[reg]=value; self.trace["io"].append({"pc":pc,"op":"R","port":port,"value":value}); return
        m=re.fullmatch(r"iowrs? (0x[0-9a-f]+) \$(r\d+)",asm)
        if m:
            self.trace["io"].append({"pc":pc,"op":"W","port":int(m[1],16),"value":self.regs[int(m[2][1:])]}); return
        raise Stop(f"unsupported {asm.split()[0] if asm else 'empty'} at PC 0x{pc:x}: {asm}")

    def _return(self, pc):
        if not self.call_frames: raise Stop(f"return with empty call stack at PC 0x{pc:x}")
        target = self.read(self.sp, 32, pc)
        frame = self.call_frames.pop()
        self.sp = (self.sp + 4) & self.sp_mask
        self.stack.pop()
        if target != frame["return_pc"] or target != frame["call_pc"] + self.rows[frame["call_pc"]]["size"]:
            raise Stop(f"return invariant failed at PC 0x{pc:x}: target 0x{target:x} is not immediately after call at PC 0x{frame['call_pc']:x} (expected 0x{frame['return_pc']:x})")
        self.pc = target
