#!/usr/bin/env python3
"""The census of the firmware images in stock's driver and in VBIOS files, made once into a cache.

    python3 nvx_fwcensus.py build [OUT]     list the images and take every readable Falcon image apart (about 5 minutes)
    python3 nvx_fwcensus.py list [OUT]      print the image table of the cache

Default output: deps/census/fw-census.json.gz. nvx-pmufacts reads it.

The images are the packed records of stock's kernel object: an 8-byte size pair, a pointer to the stored bytes and a flag word (bit 0:
raw deflate). A record that does not inflate to its declared size is not one. Records come in tagged bundles; the functions that name
a bundle or a record are the getters. Which chip uses a getter is what stock's own HAL init functions say when they run (vbios-lab
stockhal; the call form is not checked, so chips are inference). No second disassembler: envydis, and llvm only for a RISC-V note.

What a record is, is judged from its bytes: entropy above 7.9 = encrypted or compressed once more (cannot be read); few undecodable
instructions and enough `ret` = Falcon code; a netlist with four regions = FECS and GPCCS code and data. Everything else is data.
"""
import bisect
import collections
import concurrent.futures
import gzip
import hashlib
import json
import math
import os
import pickle
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from nvx_where import CENSUS as CACHE, ENVYDIS, OBJECT, ROMS, VBIOSLAB as VBL  # noqa: E402
# VBIOS files whose Falcon images are listed too, if they are in deps/roms.
ROM_PICKS = ("nvidia-tesla-v100-16384-1737770483.rom", "nvidia-titan-v-12288-1737770471.rom", "nvidia-tesla-p40-24576-1737769248.rom",
             "nvidia-gtx-1080-8192-1737771173.rom", "nvidia-gtx-1060-6144-1737770343.rom", "nvidia-gt-1030-2048-1737769830.rom",
             "nvidia-gtx-titan-x-12288-1737771455.rom", "nvidia-gtx-980-4096-1737771685.rom")
OBJECT_SHA = "5269a23ffba19a17fe16f076463e7ad4151254659441d1711bee6c6221ff6f4b"
CHIP_ORDER = ("GM107", "GM108", "GM200", "GM204", "GM206", "GP100", "GP102", "GP104", "GP106", "GP107", "GP108", "GV100")
CLASS_UNIT = {"Pmu": "pmu", "OBJSEC2": "sec2", "OBJACR": "acr", "OBJBSP": "nvdec", "OBJMSENC": "nvenc", "OBJDISP": "disp",
              "OBJCIPHER": "cipher", "OBJFBFLCN": "fbfalcon", "OBJVBIOS": "vbios-ucode", "OBJHDA": "hda", "Graphics": "gr"}
# Host address of a Falcon's registers (envytools rnndb; SEC2 of GP102 to GV100 by nouveau gp102_sec2).
FALCON_BASE = {"pmu": 0x10a000, "fecs": 0x409000, "gpccs": 0x41a000, "sec2": 0x87000, "nvdec": 0x84000, "nvenc": 0x1c8000}


# --- the records of the kernel object ---------------------------------------------------------------------------------------------

class Elf:
    def __init__(self, raw):
        self.raw = raw
        shoff, = struct.unpack_from("<Q", raw, 40)
        size, num, strndx = struct.unpack_from("<HHH", raw, 58)
        self.sh = [struct.unpack_from("<IIQQQQIIQQ", raw, shoff + i * size) for i in range(num)]
        self.secs = {self.text(self.sh[strndx][4], s[0]): (i, s) for i, s in enumerate(self.sh)}
        # The addresses of the project's analysis database (tools/extract_gv100_firmware.py of nvdriver).
        self.base = {self.secs[".data"][0]: 0x00f7e890, self.secs[".rodata"][0]: 0x0111d660}
        _, tab = self.secs[".symtab"]
        strings = self.secs[".strtab"][1][4]
        self.syms = []
        for i in range(tab[5] // tab[9]):
            n, info, _o, shndx, value, size = struct.unpack_from("<IBBHQQ", raw, tab[4] + i * tab[9])
            self.syms.append((self.text(strings, n), info & 0xf, shndx, value, size))
        self.textidx = self.secs[".text"][0]
        self.funcs = sorted((x[3], x[4], x[0]) for x in self.syms if x[1] == 2 and x[2] == self.textidx)
        self.heads = [f[0] for f in self.funcs]

    def text(self, table, at):
        return self.raw[table + at:self.raw.index(b"\0", table + at)].decode()

    def relocs(self, name):
        _, s = self.secs[name]
        for off in range(s[4], s[4] + s[5], s[9]):
            at, info, addend = struct.unpack_from("<QQq", self.raw, off)
            yield at, info & 0xffffffff, self.syms[info >> 32], addend

    def func_at(self, address):
        i = bisect.bisect_right(self.heads, address) - 1
        return self.funcs[i][2] if i >= 0 and address < self.funcs[i][0] + max(self.funcs[i][1], 1) else None


def records(raw):
    """({descriptor address: (decoded size, stored size, flags, decoded bytes)}, {pointer address: target}, getter graph)."""
    elf = Elf(raw)
    regions = {i: (base, raw[elf.sh[i][4]:elf.sh[i][4] + elf.sh[i][5]]) for i, base in elf.base.items()}
    pointers = {}
    for rela, target in ((".rela.data", ".data"), (".rela.rodata", ".rodata")):
        base = elf.base[elf.secs[target][0]]
        for at, kind, sym, addend in elf.relocs(rela):
            if kind == 1 and sym[2] in regions:
                pointers[base + at] = elf.base[sym[2]] + sym[3] + addend

    def read(address, n):
        for base, data in regions.values():
            if base <= address and address + n <= base + len(data):
                return data[address - base:address - base + n]
        return None

    def word(address):
        r = read(address, 4)
        return None if r is None else struct.unpack("<I", r)[0]

    found = {}
    for at, target in pointers.items():
        o = at - 8
        size, stored, flags = word(o), word(o + 4), word(o + 0x10)
        if size is None or stored is None or flags is None or not 0 < stored <= 0x4000000 or not 0 < size <= 0x8000000 or flags > 0x1f:
            continue
        data = read(target, stored)
        if data is None:
            continue
        if flags & 1:
            z = zlib.decompressobj(-15)
            try:
                out = z.decompress(data)
            except zlib.error:
                continue
            if not z.eof or not size - 0x100 <= len(out) <= size or len(z.unused_data) > 8:
                continue
        elif stored != size:
            continue
        else:
            out = data
        found[o] = (size, stored, flags, bytes(out))

    crefs, callers, taken = collections.defaultdict(set), collections.defaultdict(set), collections.defaultdict(set)
    for at, kind, sym, addend in elf.relocs(".rela.text"):
        pc_relative = 4 if kind in (2, 4) else 0
        if sym[2] in elf.base:
            crefs[elf.base[sym[2]] + sym[3] + addend + pc_relative].add(elf.func_at(at))
        callee = sym[0] if sym[1] == 2 else elf.func_at(sym[3] + addend + pc_relative) if sym[2] == elf.textidx else None
        f = elf.func_at(at)
        if callee and f and f != callee:
            (taken if kind in (1, 10, 11) else callers)[callee].add(f)
    body_at = elf.secs[".text"][1][4]
    for start, size, name in elf.funcs:                 # calls within the object have no relocation
        body = raw[body_at + start:body_at + start + size]
        j = body.find(b"\xe8")
        while 0 <= j <= len(body) - 5:
            t = start + j + 5 + struct.unpack_from("<i", body, j + 1)[0]
            k = bisect.bisect_left(elf.heads, t)
            if k < len(elf.heads) and elf.heads[k] == t and elf.funcs[k][2] != name:
                callers[elf.funcs[k][2]].add(name)
            j = body.find(b"\xe8", j + 1)

    bundles = {}
    for b in set(crefs) | set(pointers.values()):
        n = word(b)
        if n and n <= 64:
            entries = [(word(b + 8 + 16 * i), pointers.get(b + 8 + 16 * i + 8)) for i in range(n)]
            if all(p in found for _, p in entries):
                bundles[b] = entries
    users, inbundle = collections.defaultdict(set), collections.defaultdict(list)
    for o in found:
        users[o] |= {f for f in crefs.get(o, ()) if f}
    for b, entries in bundles.items():
        for _tag, p in entries:
            users[p] |= {f for f in crefs.get(b, ()) if f}
            inbundle[p].append(b)
    return found, bundles, users, inbundle, callers, taken


def chips_of(users, callers, taken):
    """{getter: (class of the object that the HAL init function fills, chips whose slot gets the getter or a caller of it)}."""
    sys.path.insert(0, str(VBL / "vbioslab"))
    import stockhal
    classes = json.loads((VBL / "vbioslab/nvoc_classes.json").read_text())
    constructor = {c["constructor"]: c["name"] for c in classes}
    wanted = {}
    for u in {f for s in users.values() for f in s}:
        seen, front = {u}, [u]
        for _depth in range(6):
            got = {g: taken[g] for g in front if taken.get(g)}
            if got:
                break
            front = [c for g in front for c in callers.get(g, ()) if c not in seen]
            seen.update(front)
        else:
            got = {}
        wanted[u] = got
    binders = sorted({b for v in wanted.values() for s in v.values() for b in s})
    slots = {}
    for binder in binders:
        best = None
        for form in stockhal.FORMS:
            try:
                reply = stockhal.bind(binder, form=form)
            except Exception:           # a wrong form faults; that is the expected answer for two of the three
                continue
            hits = collections.defaultdict(set)
            for chip, row in reply["tags"].items():
                for fn in row.get("slots", {}).values():
                    hits[fn].add(chip)
            n = sum(len(hits[g]) for v in wanted.values() for g in v if g in hits)
            if n and (best is None or n > best[0]):
                best = n, hits
        front, seen, name = [binder], {binder}, None
        for _depth in range(6):
            name = next((constructor[g] for g in front if g in constructor), None)
            if name:
                break
            front = [c for g in front for c in callers.get(g, set()) | taken.get(g, set()) if c not in seen]
            seen.update(front)
        slots[binder] = name, best[1] if best else {}
    out = {}
    for u, got in wanted.items():
        names, chips = set(), set()
        for g, bs in got.items():
            for b in bs:
                name, hits = slots[b]
                names.update([name] if name else [])
                chips.update(hits.get(g, ()))
        out[u] = names, chips
    return out


# --- judging bytes ----------------------------------------------------------------------------------------------------------------

def entropy(data):
    n = len(data)
    return -sum(v / n * math.log2(v / n) for v in collections.Counter(data).values()) if n else 0.0


LINE = re.compile(r"\s*([0-9a-fA-F]+):\s+((?:[0-9a-f]{2}\s+)+)(?:[A-Z]+\s+)?(.*?)\s*$")


def envydis(data, variant, base=0):
    """[(pc, size, text)] of a linear disassembly; pc = base + offset."""
    p = subprocess.run([str(ENVYDIS), "-n", "-i", "-m", "falcon", "-V", variant, "-b", f"{base:x}"], input=data, capture_output=True, timeout=300, check=True)
    out = []
    for line in p.stdout.decode(errors="replace").splitlines():
        if m := LINE.match(line):
            out.append((int(m[1], 16), len(m[2].split()), m[3]))
    return out


def unknown(text):
    return "???" in text or "[unknown" in text


def judge(data):
    """"falcon", "netlist", "encrypted", "riscv" or "data" of a decoded record of 256 bytes or more."""
    if len(data) < 256:
        return "data"
    if netlist(data):
        return "netlist"
    if entropy(data) > 7.9:
        return "encrypted" if len(data) >= 1024 else "data"
    rows = envydis(data, "fuc6")
    if rows:
        bad = sum(unknown(t) for _, _, t in rows) / len(rows)
        rets = sum(t.startswith(("ret", "mpopret", "mpopaddret")) for _, _, t in rows) / len(rows)
        if len(data) >= 4096 and bad < 0.13 and rets >= 0.0015 or len(data) < 4096 and bad < 0.10 and rets > 0:
            return "falcon"
    if data.count(b"\x82\x80") / len(data) * 1000 >= 0.7:
        return "riscv"
    return "data"


def netlist(data):
    """{region id: bytes} of a graphics netlist that has the four Falcon regions, else None."""
    if len(data) < 64:
        return None
    _, n = struct.unpack_from("<II", data, 0)
    if not 4 <= n <= 64 or 8 + 12 * n > len(data):
        return None
    out = {}
    for i in range(n):
        rid, size, off = struct.unpack_from("<III", data, 8 + 12 * i)
        if off + size > len(data) or off < 8 + 12 * n or rid > 200 or rid in out:
            return None
        out[rid] = data[off:off + size]
    return out if all(k in out for k in (0, 1, 2, 3)) else None


# --- where an image loads ---------------------------------------------------------------------------------------------------------

def ls_fields(data):
    sys.path.insert(0, str(VBL / "vbioslab"))
    import ls_layout
    if not 500 <= len(data) <= 1400:
        return None
    for version in ("v2", "v1"):
        try:
            return ls_layout.decode(data, version)["fields"]
        except ValueError:
            continue
    return None


def layout_of(size, sibling_records):
    """How the image of `size` bytes is laid out, by the descriptor in its bundle: {"code": [(start, end)], "data": (start, end) or
    None, "delta": payload - IMEM, "entry": IMEM, "basis": text}."""
    for data in sibling_records:
        f = ls_fields(data)
        if f and not f["app_imem_offset"] and f["app_start_offset"] + f["app_size"] == size:
            app, code = f["app_start_offset"], f["app_resident_data_offset"]
            # The first bytes are the loader itself, at an IMEM address of its own (vbios-lab _imem_of); they are left out of the census.
            return {"code": [(app, app + code)], "data": (app + code, app + code + f["app_resident_data_size"]), "delta": app,
                    "entry": f["app_imem_entry"], "basis": "LS layout record of the same bundle"}
    for data in sibling_records:
        if len(data) == 36:                              # nouveau nvfw_hs_load_header
            _off, _size, data_at, data_size, apps = struct.unpack_from("<5I", data, 0)
            if 0 < data_at <= size and data_at + data_size <= size and apps <= 2:
                return {"code": [(0, data_at)], "data": (data_at, data_at + data_size), "delta": 0, "entry": 0,
                        "basis": "HS load header of the same bundle"}
    return {"code": [(0, size)], "data": None, "delta": 0, "entry": 0, "basis": "no descriptor: whole image, loaded at IMEM 0 (inference)"}


# --- one image --------------------------------------------------------------------------------------------------------------------

TERMINAL = re.compile(r"(ret|iret|exit|mpopret|mpopaddret)\b|(l?bra|jmp) 0x[0-9a-f]+$")
TARGET = re.compile(r"(l?call|l?bra|jmp)\b.*?\b(0x[0-9a-f]+)(?: \[unknown.*)?$")
MEM = re.compile(r"(ld|st)x? (b8|b16|b32) (?:(\$r\d+) )?D\[([^]]+)\](?: (\$r\d+))?")
IO = re.compile(r"(iowr|iowrs|iord|iords) (?:(\$r\d+) )?I\[([^]]+)\](?: (\$r\d+))?")
MOVE = re.compile(r"(mov|sethi)(?: b32)? (\$r\d+) (\S+)$")
ALU = re.compile(r"(add|or|and)(?: b32)? (\$r\d+) (?:(\$r\d+) )?(\$r\d+|-?0x[0-9a-f]+)$")
WRITES = re.compile(r"(?!st|iowr|cmp|cmpu|cmps|bra|push)[a-z0-9]+(?: b8| b16| b32)? (\$r\d+)\b")
VECTOR = re.compile(r"mov \$(iv0|iv1|tv) (\$r\d+)")


def number(text):
    return int(text, 16) & 0xffffffff if re.fullmatch(r"-?0x[0-9a-f]+", text) else None


def operand(text):
    """(register or None, offset, index register or None) of the inside of D[..] or I[..]."""
    reg, off, index = None, 0, None
    for part in text.split("+"):
        if "*" in part:
            index = part.split("*")[0]
        elif part.startswith("$"):
            if reg is None:
                reg = part
            else:
                index = part
        else:
            off += int(part, 16)
    return reg, off, index


def analyse(rows, delta, unit, data=b"", extra_starts=()):
    """The census of one image. rows: (payload pc, size, text) of the code ranges. delta: payload - IMEM. data: initial DMEM.
    All addresses in the result are IMEM."""
    pcs = [r[0] for r in rows]
    have = set(pcs)
    listing = {r[0]: r[2] for r in rows}
    absolute = ("call", "lcall", "lbra")

    def target(text):
        m = TARGET.match(text)
        if not m:
            return None
        t = int(m[2], 16)
        return m[1], t + delta if m[1] in absolute else t

    previous, after_end = None, set()                  # a place where a function can start
    for pc, size, text in rows:
        if previous is None or TERMINAL.match(previous) or unknown(previous):
            after_end.add(pc)
        previous = text
    called = {t for _, _, x in rows if (tt := target(x)) and "call" in tt[0] for t in [tt[1]] if t in have}
    called |= {s + delta for s in extra_starts if s + delta in have}
    pointers = set()                                   # code addresses that are loaded into a register or stored in data
    for pc, size, text in rows:
        if (m := MOVE.match(text)) and m[1] == "mov" and (v := number(m[3])) is not None and v > 0x20 and v + delta in after_end:
            pointers.add(v + delta)
        if m := VECTOR.match(text):
            pass
    words = [struct.unpack_from("<I", data, i)[0] for i in range(0, len(data) - 3, 4)]
    in_data = {v + delta for v in words if v > 0x20 and v + delta in after_end}
    starts = called | pointers | in_data
    # A linear sweep: after an instruction that does not go on, a new function starts where no branch of this one has gone past.
    far, previous = -1, None
    for pc, size, text in rows:
        if previous is not None and TERMINAL.match(previous) and pc > far and not unknown(text):
            starts.add(pc)
        if pc in starts:
            far = -1
        if (tt := target(text)) and "call" not in tt[0] and tt[1] > pc and tt[1] - pc < 0x800 and tt[1] not in called:
            far = max(far, tt[1])
        previous = text
    if rows:
        starts.add(rows[0][0])
    heads = sorted(starts)

    def function(pc):
        return heads[bisect.bisect_right(heads, pc) - 1]

    labels = {tt[1] for _, _, x in rows if (tt := target(x)) and "call" not in tt[0]}
    bodies = collections.defaultdict(list)
    for pc, size, text in rows:
        bodies[function(pc)].append((pc, size, text))

    out = {k: set() for k in ("calls", "icalls", "dmem", "ptr", "tables", "ports", "pri", "vectors", "enables", "pricalls", "computed")}
    unresolved_calls = 0
    accessors = {}                                      # function -> (number of the argument, "R" or "W")
    pri_port = {0x7a0} if unit == "pmu" else {0x1ca00, 0x1ce00}
    for head, body in bodies.items():
        written = collections.Counter(m[1] for _, _, x in body if (m := WRITES.match(x)))
        state = {f"$r{n}": ("p", n - 10) for n in range(10, 16)}
        stable = {}                                     # registers that one instruction of the function sets: kept over labels
        for pc, size, text in body:
            if pc in labels:
                state = dict(stable)
            if m := MEM.match(text):
                op, width, dst, inside, src = m.groups()
                reg, off, index = operand(inside)
                base = state.get(reg) if reg else ("c", 0)
                rw = "R" if op == "ld" else "W"
                if "$sp" in inside:
                    base = None
                if base and base[0] == "c":
                    address = (base[1] + off) & 0xffffffff
                    if address >= 0x10000000:           # the aperture to the host's registers (falcon_exec: inferred)
                        out["pri"].add((head, address & 0xfffffc, rw, pc, "aperture"))
                    elif index:
                        out["tables"].add((head, address, rw, pc))
                    else:
                        out["dmem"].add((head, f"g0x{base[1]:x}" if reg and off else "g", off if reg and off else address, rw, pc))
                elif base and base[0] == "p":
                    out["dmem"].add((head, f"0x{head - delta:x}.a{base[1]}", off, rw, pc))
                elif base and base[0] == "pa":
                    if base[1] is None:
                        out["computed"].add((head, pc))
                    else:
                        had = accessors.get(head, (base[1], rw))[1]
                        accessors[head] = (base[1], rw if had == rw else "?")
                elif base and base[0] == "f":
                    out["dmem"].add((head, base[1], off, rw, pc))
                    out["ptr"].add((base[2], base[1], pc))
                if op == "ld" and dst:
                    if base and base[0] == "c" and not index and width == "b32":
                        where = (f"g0x{base[1]:x}", off) if reg and off else ("g", (base[1] + off) & 0xffffffff)
                    elif base and base[0] == "p":
                        where = (f"0x{head - delta:x}.a{base[1]}", off)
                    else:
                        where = None
                    state.pop(dst, None)
                    if where and width == "b32":
                        state[dst] = ("f", f"{where[0]}+0x{where[1]:x}>", where)
                continue
            if m := IO.match(text):
                op, dst, inside, src = m.groups()
                reg, off, index = operand(inside)
                base = state.get(reg) if reg else ("c", 0)
                rw = "R" if op.startswith("iord") else "W"
                if base and base[0] == "c":
                    port = base[1] + off
                    out["ports"].add((head, port, rw, pc))
                    value = state.get(src) if rw == "W" else None
                    if rw == "W" and port in pri_port and value:
                        if value[0] == "c":
                            out["pri"].add((head, value[1] & 0x1fffffc, "?", pc, "port"))
                        elif value[0] == "p":
                            accessors[head] = (value[1], None)
                    if rw == "W" and value and value[0] == "c" and unit != "other":
                        if port == (0x10 if unit == "pmu" else 0x400):
                            out["enables"].add((head, value[1], pc))
                if dst:
                    state.pop(dst, None)
                continue
            if m := VECTOR.match(text):
                value = state.get(m[2])
                if value and value[0] == "c":
                    out["vectors"].add((m[1], value[1], head, pc))
                continue
            if tt := target(text):
                kind, t = tt
                if "call" in kind or (function(t) != head if t in have else False) and t in starts:
                    if t in have:
                        out["calls"].add((head, function(t), pc))
                        if t in starts:
                            out["pricalls"].add((head, t, pc, tuple(sorted((n, s) for n in range(6) if (s := state.get(f"$r{10 + n}"))))))
                    else:
                        unresolved_calls += 1
                if "call" in kind:
                    for n in range(9, 16):
                        state.pop(f"$r{n}", None)
                continue
            if re.match(r"l?call(?: b32)? \$r\d+", text):
                out["icalls"].add((head, pc))
                for n in range(9, 16):
                    state.pop(f"$r{n}", None)
                continue
            new = None
            if m := MOVE.match(text):
                op, dst, src = m.groups()
                value = number(src)
                if op == "sethi" and value is not None and state.get(dst, ("",))[0] == "c":
                    new = ("c", state[dst][1] & 0xffff | value)
                elif op == "mov" and value is not None:
                    new = ("c", value)
                elif op == "mov" and src.startswith("$r"):
                    new = state.get(src)
            elif m := ALU.match(text):
                op, dst, src, last = m.groups()
                old = state.get(src or dst)
                if last.startswith("$"):                # a register operand: the argument stays through masks and flag bits
                    other = state.get(last)
                    if other and other[0] == "c":
                        imm = other[1]
                    else:
                        imm = None
                        new = old if old and old[0] in ("p", "pa") else other if op == "or" and other and other[0] == "p" else None
                else:
                    imm = number(last)
                if op == "or" and (imm is None or imm >> 28 == 1):
                    # An aperture bit joined to an address that is not fixed: what D[] then reaches is a host register.
                    other = state.get(last) if last.startswith("$") else ("c", imm)
                    for bit, address in ((old, other), (other, old)):
                        if bit and bit[0] == "c" and bit[1] >> 28 == 1 and not (address and address[0] == "c"):
                            new = ("pa", address[1] if address and address[0] == "p" else None)
                if imm is None or new:
                    pass
                elif old and old[0] == "c":
                    new = ("c", (old[1] + imm if op == "add" else old[1] | imm if op == "or" else old[1] & imm) & 0xffffffff)
                elif old and old[0] == "p" and op in ("or", "and"):
                    new = old
            if m := WRITES.match(text):
                dst = m[1]
                if new:
                    state[dst] = new
                    if written[dst] == 1 and new[0] in ("c", "p"):
                        stable[dst] = new
                else:
                    state.pop(dst, None)

    # A function that gives its argument to the register port is a way to the host's registers; so is one that passes it on to one.
    ports = collections.defaultdict(set)
    for head, port, rw, pc in out["ports"]:
        ports[head].add((port, rw))
    for head in [h for h in accessors if accessors[h][1] is None or ports[h] & {(p, "W") for p in pri_port}]:
        data_reads = any(rw == "R" and port in (0x7a4, 0x1cb00) for port, rw in ports[head])
        data_writes = any(rw == "W" and port in (0x7a4, 0x1cc00, 0x1d400) for port, rw in ports[head])
        accessors[head] = (accessors[head][0], "?" if data_writes == data_reads else "W" if data_writes else "R")
    for _round in range(3):
        for head, t, pc, args in out["pricalls"]:
            if head not in accessors and t in accessors:
                got = dict(args).get(accessors[t][0])
                if got and got[0] == "p":
                    accessors[head] = (got[1], accessors[t][1])
    unfixed = []
    for head, t, pc, args in out["pricalls"]:
        if t in accessors:
            got = dict(args).get(accessors[t][0])
            if got and got[0] == "c":
                out["pri"].add((head, got[1] & 0x1fffffc, accessors[t][1], pc, "accessor"))
            elif head not in accessors:
                unfixed.append((head, pc))
    unfixed += out["computed"]
    imem = lambda x: x - delta
    return {
        "functions": {f"0x{imem(h):x}": {"size": sum(s for _, s, _ in bodies[h]),
                                           "why": "called" if h in called else "address taken" if h in pointers | in_data else "after the end of the one before"}
                      for h in heads if h in bodies},
        "calls": sorted((imem(a), imem(b), imem(pc)) for a, b, pc in out["calls"]),
        "icalls": sorted((imem(f), imem(pc)) for f, pc in out["icalls"]),
        "dmem": sorted((imem(f), b, o, rw, imem(pc)) for f, b, o, rw, pc in out["dmem"]),
        "ptr": sorted({(list_[0], list_[1], name) for list_, name, _ in out["ptr"]}),
        "tables": sorted((imem(f), a, rw, imem(pc)) for f, a, rw, pc in out["tables"]),
        "ports": sorted((imem(f), p, rw, imem(pc)) for f, p, rw, pc in out["ports"]),
        "pri": sorted((imem(f), a, rw, imem(pc), via) for f, a, rw, pc, via in out["pri"]),
        "pri_sites": sorted({(imem(f), imem(pc)) for f, pc in unfixed}),
        "vectors": sorted((v, t, imem(f), imem(pc)) for v, t, f, pc in out["vectors"]),
        "enables": sorted((imem(f), v, imem(pc)) for f, v, pc in out["enables"]),
        "accessors": sorted((imem(f), a, rw) for f, (a, rw) in accessors.items()),
        "unresolved_calls": unresolved_calls,
    }


def disassemble(data, layout, chip):
    """The rows of the code ranges, with the ISA variant that leaves the fewest instructions undecoded."""
    best = None
    for variant in (("fuc6", "fuc5") if chip in (None, "GV100") else ("fuc5", "fuc6")):
        rows = [r for a, b in layout["code"] for r in envydis(data[a:min(b, len(data))], variant, a)]
        bad = sum(unknown(t) for _, _, t in rows)
        if best is None or bad < best[0]:
            best = bad, variant, rows
    return best[1], best[2], best[0]


def target_hits(rows, delta):
    """The share of direct call targets that are the first instruction after one that does not go on: the check of the load address."""
    ends = {r[0] + r[1] for r in rows if TERMINAL.match(r[2])} | ({rows[0][0]} if rows else set())
    targets = [int(m[1], 16) + delta for _, _, t in rows if (m := re.match(r"l?call (0x[0-9a-f]+)$", t))]
    return (sum(t in ends for t in targets) / len(targets), len(targets)) if targets else (0.0, 0)


def handlers(unit_dispatchers, rows, delta):
    """[(unit, function, handler IMEM or None, dispatcher, how)] from the compare trees, with nvx_pmumap's walk."""
    import nvx_pmumap as m
    code = [(pc - delta, text, 0 if text.split()[0] in ("call", "lcall", "lbra") else delta) for pc, _, text in rows]
    index = {pc: n for n, (pc, _, _) in enumerate(code)}
    out = []
    for unit, start in sorted(unit_dispatchers.items()):
        found = {}
        for f in range(256):
            try:
                found[f] = m.walk(code, index, start, f)
            except (KeyError, IndexError):
                found[f] = (None, None)
        reject = collections.Counter(h for h, _ in found.values()).most_common(1)[0][0]
        if sum(h != reject for h, _ in found.values()) > 128:
            continue
        for f, (handler, _size) in found.items():
            if handler is None or handler == reject:
                continue
            stub = m.fixed_answer(code, index[handler]) is not None
            out.append((unit, f, None if stub else handler, start, "answers a fixed status" if stub else "compare tree"))
    return out


# --- all images -------------------------------------------------------------------------------------------------------------------

def stock_images():
    raw = OBJECT.read_bytes()
    if hashlib.sha256(raw).hexdigest() != OBJECT_SHA:
        raise SystemExit("not the 580.178.04 kernel object")
    found, bundles, users, inbundle, callers, taken = records(raw)
    bound = chips_of(users, callers, taken)
    unique = collections.defaultdict(list)
    for o in sorted(found):
        unique[hashlib.sha256(found[o][3]).hexdigest()].append(o)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        verdict = dict(zip(unique, pool.map(lambda s: judge(found[unique[s][0]][3]), unique)))
    images, seen_code, counts = [], {}, collections.Counter()
    for sha, descs in unique.items():
        o = descs[0]
        data = found[o][3]
        kind = verdict[sha]
        getters = sorted({f for d in descs for f in users.get(d, ())})
        classes = sorted({c for f in getters for c in bound.get(f, ((), ()))[0]})
        chips = sorted({c for f in getters for c in bound.get(f, ((), ()))[1]}, key=CHIP_ORDER.index)
        unit = next((CLASS_UNIT[c] for c in classes if c in CLASS_UNIT), "other")
        if o in (0x114f3e0,):
            unit = "minion"
        counts[kind] += 1
        base = {"sha256": sha, "size": len(data), "desc": f"0x{o:x}", "also": [f"0x{d:x}" for d in descs[1:]], "loader": getters,
                "classes": classes, "chips": chips, "source": "stock kernel object 580.178.04",
                "stored": found[o][1], "flags": found[o][2]}
        tag = chips[0].lower() if chips else "x"
        if kind == "data":
            continue
        if kind == "netlist":
            regions = netlist(data)
            for name, code_id, data_id in (("fecs", 1, 0), ("gpccs", 3, 2)):
                code, dmem = regions[code_id], regions[data_id]
                key = name, hashlib.sha256(code + dmem).hexdigest()
                if key in seen_code:
                    images[seen_code[key]]["also"].append(f"0x{o:x}")
                    images[seen_code[key]]["loader"] = sorted(set(images[seen_code[key]]["loader"]) | set(getters))
                    images[seen_code[key]]["chips"] = sorted(set(images[seen_code[key]]["chips"]) | set(chips), key=CHIP_ORDER.index)
                    continue
                seen_code[key] = len(images)
                state = "encrypted" if len(code) >= 1024 and entropy(code) > 7.9 else "falcon" if len(code) else "empty"
                images.append({**base, "id": f"{name}.{tag}.0x{o:x}", "unit": name, "kind": state, "sha256": key[1], "size": len(code) + len(dmem),
                               "sections": [["code", len(code)], ["data", len(dmem)]], "_code": code, "_dmem": dmem,
                               "layout": {"code": [(0, len(code))], "data": None, "delta": 0, "entry": 0, "basis": "netlist region, loaded at IMEM 0"}})
            continue
        siblings = [found[p][3] for d in descs for b in inbundle.get(d, ()) for _, p in bundles[b] if p != d]
        layout = layout_of(len(data), siblings)
        sections = [[f"code {a:#x}-{b:#x}", b - a] for a, b in layout["code"]]
        if layout["data"]:
            sections.append(["data", layout["data"][1] - layout["data"][0]])
        images.append({**base, "id": f"{unit}.{tag}.0x{o:x}", "unit": unit, "kind": kind, "sections": sections, "layout": layout, "_code": data,
                       "_dmem": data[slice(*layout["data"])] if layout["data"] else b""})
    return images, {"records": len(found), "distinct": len(unique), "kinds": dict(counts),
                    "data_bytes": sum(found[unique[s][0]][0] for s in unique if verdict[s] == "data")}


def vbios_images():
    sys.path.insert(0, str(VBL / "vbioslab"))
    import firmware
    images, seen = [], {}
    for name in ROM_PICKS:
        path = ROMS / name
        if not path.is_file():
            continue
        table = firmware._falcon_table(path, rust_devinit=False)
        chip = table.get("chip", "unknown")
        for row in table.get("images", []):
            if not row.get("_data"):
                continue
            fields, data = row.get("descriptor_fields") or {}, bytes(row["_data"])
            if row.get("descriptor_version") == 1:
                if fields["uncompressed_size"] != fields["stored_size"]:
                    data = zlib.decompress(data, -15)
                code = data[:fields["imem_load_size"]]
                dmem = data[fields["dmem_offset"]:fields["dmem_offset"] + fields["dmem_load_size"]]
            else:
                code, dmem = data, bytes(row.get("_dmem", b""))
            sha = hashlib.sha256(code + dmem).hexdigest()
            if sha in seen:
                images[seen[sha]]["roms"].append(name)
                images[seen[sha]]["chips"] = sorted(set(images[seen[sha]]["chips"]) | {chip})
                continue
            seen[sha] = len(images)
            app = row["application"].lower().replace("unknown_", "app")
            base = fields.get("imem_virt_base", 0)
            state = "encrypted" if entropy(code) > 7.9 else "falcon"
            images.append({"id": f"vbios-{app}.{chip.lower()}.{sha[:8]}", "unit": f"vbios-{app}", "kind": state, "sha256": sha,
                           "size": len(code) + len(dmem), "desc": row.get("descriptor_offset"), "also": [], "loader": [], "classes": [],
                           "chips": [chip], "roms": [name], "source": f"BIT 'p' Falcon table of {name}",
                           "sections": [["code", len(code)], ["data", len(dmem)]], "_code": code, "_dmem": dmem,
                           "layout": {"code": [(0, len(code))], "data": None, "delta": -base, "entry": fields.get("virtual_entry", 0),
                                      "basis": f"descriptor: IMEM base {base:#x}"}})
    return images


def build(out):
    stock, stats = stock_images()
    images = stock + vbios_images()
    profiles = {}
    for path in (Path(__file__).resolve().parent / "data").glob("pmu-0x*.json"):
        d = json.loads(path.read_text())
        profiles[d["sha256"]] = {int(u, 16): int(row["dispatcher"], 16) for u, row in d.get("units", {}).items()}, d

    def one(image):
        if image["kind"] != "falcon":
            return
        layout = image["layout"]
        chip = image["chips"][0] if image["chips"] else None
        variant, rows, bad = disassemble(image["_code"], layout, chip)
        if layout["basis"].startswith("no descriptor"):
            share, _, best = max((target_hits(rows, d)[0], -d, d) for d in (0, 0x100, 0x200, 0x300, 0x400))
            if best and share >= 0.9:            # the bytes before the offset are a header or a loader: left out
                rows = [r for r in rows if r[0] >= best]
                layout = {**layout, "delta": best, "code": [(best, len(image["_code"]))], "basis": layout["basis"] + f"; load offset {best:#x} by the call targets"}
            image["layout"] = layout
        share, n = target_hits(rows, layout["delta"])
        image.update(isa=variant, instructions=len(rows), undecoded=bad, call_check=[round(share, 3), n])
        image["census"] = analyse(rows, layout["delta"], image["unit"], image["_dmem"], [layout["entry"]])
        if image["sha256"] in profiles:
            units, data = profiles[image["sha256"]]
            image["commands"] = handlers(units, rows, layout["delta"])
            image["names"] = {data[k]: k for k in ("queue_dispatcher", "queue_send") if k in data}

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(one, images))
    for image in images:
        image.pop("_code"), image.pop("_dmem")
    write(out / "fw-census.json.gz", {"made": "python3 nvx_fwcensus.py build", "object_sha256": OBJECT_SHA, "stats": stats, "images": images})


def write(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".new")
    with os.fdopen(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as f:
        f.write(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
    os.replace(tmp, path)


def read(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


def show(out):
    data = read(out / "fw-census.json.gz")
    print(data["stats"])
    for i in sorted(data["images"], key=lambda i: (i["unit"], i["id"])):
        c = i.get("census")
        print(f"{i['id']:<34} {i['kind']:<9} {i['size']:>8} {i.get('isa', '-'):<4} {','.join(i['chips'])[:40]:<40} "
              + (f"fn {len(c['functions']):>5} calls {len(c['calls']):>6} pri {len(c['pri']):>5} hit {i['call_check']}" if c else "")
              + (f" cmds {len(i['commands'])}" if "commands" in i else ""))


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "list"
    where = Path(sys.argv[2]) if len(sys.argv) > 2 else CACHE
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    {"build": build, "list": show}[what](where)
