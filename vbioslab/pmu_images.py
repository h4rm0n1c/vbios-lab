"""The PMU firmware images of stock 580.178.04, one profile for each: chips, records, addresses of the ports.

Stock picks the image with slot 0x318 of its Pmu HAL: one getter for a group of chips, and each getter returns a bundle of two
records, the layout (tag 0x12) and the image (tag 0x23) [D: the HAL table and the relocations of the object]. The runner
(falcon_call), the disassembler and the index (firmware) and the request runner (nvx-pmureq) take an image by this table.

A record in the object is {decoded size, stored size, pointer, flags}; flag 1 means raw DEFLATE. Nothing is written to a file.
"""
import functools
import hashlib
import re
import struct
import zlib

OBJECT_SHA256 = "5269a23ffba19a17fe16f076463e7ad4151254659441d1711bee6c6221ff6f4b"      # nv-kernel.o of 580.178.04
DATA_BASE = {".data": 0x00f7e890, ".rodata": 0x0111d660}        # the addresses that all tools use for this object
HAL_SLOT = 0x318

IMAGES = {
    "0x114f638": {"chips": ("GM107", "GM108"), "layout": "0x114f620", "bundle": 0x11437b8, "getter": "_nv052095rm",
                  "isa": "fuc5", "sha256": "4aabb592a2a96274"},
    "0x114f668": {"chips": ("GM200", "GM204", "GM206"), "layout": "0x114f650", "bundle": 0x1143790, "getter": "_nv052096rm",
                  "isa": "fuc5", "sha256": "a74b40f0454d4d3f"},
    "0x114f6c8": {"chips": ("GP100",), "layout": "0x114f6b0", "bundle": 0x1143740, "getter": "_nv052097rm",
                  "isa": "fuc5", "sha256": "3a7737f9b3aa6648"},
    "0x114f698": {"chips": ("GP102", "GP104", "GP106", "GP107", "GP108"), "layout": "0x114f680", "bundle": 0x1143768,
                  "getter": "_nv052098rm", "isa": "fuc5", "sha256": "2980c0eea45a0bfc"},
    "0x114f6f8": {"chips": ("GV100",), "layout": "0x114f6e0", "bundle": 0x1143718, "getter": "_nv052099rm",
                  "isa": "fuc6", "sha256": "6c58617a8a38cd43"},
}
CHIPS = {chip: image for image, p in IMAGES.items() for chip in p["chips"]}
LAYOUTS = {p["layout"]: image for image, p in IMAGES.items()}


def image_of(chip):
    """The image record of a chip's PMU, or a ValueError that names the chips that have one here."""
    try:
        return CHIPS[chip.upper()]
    except KeyError:
        raise ValueError(f"no PMU image for {chip}; there is one for {', '.join(CHIPS)}") from None


@functools.lru_cache(maxsize=1)
def _object(path):
    """(sections, pointers) of the stock object: {name: bytes}, {address of a pointer: address it holds}."""
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != OBJECT_SHA256:
        raise RuntimeError(f"{path} is not nv-kernel.o of 580.178.04: the record addresses hold for that build only")
    at, size, count, names = struct.unpack_from("<Q", raw, 0x28) + struct.unpack_from("<HHH", raw, 0x3a)
    heads = [struct.unpack_from("<IIQQQQIIQQ", raw, at + i * size) for i in range(count)]
    strings = heads[names][4]
    index = {raw[strings + h[0]:raw.index(b"\0", strings + h[0])].decode(): i for i, h in enumerate(heads)}
    base = {index[n]: a for n, a in DATA_BASE.items()}
    sections = {n: raw[heads[index[n]][4]:heads[index[n]][4] + heads[index[n]][5]] for n in DATA_BASE}
    symbols = heads[index[".symtab"]]
    pointers = {}
    for name, start in DATA_BASE.items():
        rela = heads[index[".rela" + name]]
        for where, info, add in struct.iter_unpack("<QQq", raw[rela[4]:rela[4] + rela[5]]):
            if info & 0xffffffff == 1:                  # R_X86_64_64
                section, value = struct.unpack_from("<HQ", raw, symbols[4] + (info >> 32) * symbols[9] + 6)
                if section in base:
                    pointers[start + where] = base[section] + value + add
    return sections, pointers


def _read(sections, address, length):
    for name, start in DATA_BASE.items():
        if start <= address and address + length <= start + len(sections[name]):
            return sections[name][address - start:address - start + length]
    raise RuntimeError(f"0x{address:x}+0x{length:x} is outside the data of the stock object")


def _record(path, address, chip, name, bundle, tag):
    sections, pointers = _object(path)
    size, stored_size, flags = struct.unpack("<II8xI4x", _read(sections, address, 0x18))
    stored = _read(sections, pointers[address + 8], stored_size)
    data = zlib.decompressobj(-15).decompress(stored) if flags & 1 else stored
    if len(data) < size:
        raise RuntimeError(f"record 0x{address:x} decodes to 0x{len(data):x} bytes, its size is 0x{size:x}")
    return {"id": f"{address:x}", "name": name, "chip": chip, "descriptor": f"0x{address:x}", "bundle": f"0x{bundle:x}",
            "tag": f"0x{tag:x}", "decoded_size": size, "stored_size": stored_size, "flags": f"0x{flags:x}",
            "stored_sha256": hashlib.sha256(stored).hexdigest(), "sha256": hashlib.sha256(data[:size]).hexdigest(),
            "_data": data[:size],
            "evidence": f"stock object 580.178.04 [D]: Pmu HAL slot 0x{HAL_SLOT:x} of {chip} -> "
                        f"{IMAGES[CHIPS[chip]]['getter']} -> bundle 0x{bundle:x}"}


def records(chip, path):
    """The two records of a chip's PMU from the stock object at `path`, as firmware._stock_records gives them."""
    chip, image = chip.upper(), image_of(chip)
    p = IMAGES[image]
    rows = [_record(path, int(p["layout"], 16), chip, "PMU LS layout", p["bundle"], 0x12),
            _record(path, int(image, 16), chip, "PMU LS image", p["bundle"], 0x23)]
    if not rows[1]["sha256"].startswith(p["sha256"]):
        raise RuntimeError(f"the PMU image {image} has another hash than its profile")
    return rows


# The I/O ports of the PMU. envytools docs/hw/pm/pdaemon: io.rst (GF119 and later: a port is the offset in the MMIO window
# of the PMU) and therm.rst (GF119 and later: PTHERM register 0x20000+x is port 0x1000+x, up to port 0x17ff; the host does not
# see it at 0x10b000+x).
BLOCK, THERM = 0x10a000, 0x020000
DOCUMENTED = "envytools docs/hw/pm/pdaemon io.rst and therm.rst (GF119 and later)"
# GTX 750 Ti with stock 580.178.04, 31 Dec 2026 [O]: the host read these registers while the firmware ran. The words that the
# firmware writes to the ports, or computes for them, stood at 0x020000+x; each read of 0x10b000+x gave 0xbadf1100.
CAPTURED = {"GM107": frozenset((0x1050, 0x1154, 0x1170, 0x1190, 0x11c0, 0x11f0, 0x1270, 0x12b0, 0x12e8, 0x12f4, 0x1330))}


def register(address, chip=None):
    """The BAR0 register behind an address that PMU code uses: a port (0..0x17ff), a port written as 0x10a000 + port, the
    register itself (0x0200xx to 0x0207ff), or an external address 0x14RRRRRR. `register` is None and `basis` "unknown" where no source or capture gives it."""
    a = int(address, 0) if isinstance(address, str) else int(address)
    chip = chip.upper() if chip else None
    if chip is not None:
        image_of(chip)
    out = {"address": f"0x{a:x}", "chip": chip}
    if a >> 24 == 0x14:
        return {**out, "register": f"0x{a & 0xffffff:06x}", "space": "external", "basis": "code",
                "evidence": "the firmware reads registers of the whole card through D[0x14000000 + register]"}
    port = a - BLOCK if BLOCK <= a < BLOCK + 0x2000 else a - THERM + 0x1000 if THERM <= a < THERM + 0x800 else a
    if 0 <= port < 0x1000:
        return {**out, "port": f"0x{port:x}", "register": f"0x{BLOCK + port:06x}", "space": "PMU", "basis": "documented",
                "evidence": DOCUMENTED}
    if 0x1000 <= port < 0x1800:
        seen = port in CAPTURED.get(chip, ())
        out |= {"port": f"0x{port:x}", "register": f"0x{THERM + port - 0x1000:06x}", "space": "THERM",
                "basis": "captured" if seen else "documented",
                "evidence": f"read on a {chip} beside the running firmware [O]; {DOCUMENTED}" if seen else DOCUMENTED}
        if a >= BLOCK:
            out["note"] = f"the host does not see this port at 0x{a:x}"
        return out
    return {**out, "register": None, "space": "unknown", "basis": "unknown",
            "evidence": "no public source and no capture says which register this is"}


def port_accesses(rows, chip=None):
    """The port reads and writes of a listing (firmware._parse_falcon_listing), with the port where the code gives it.

    A register holds `constant + step * (something unknown)`; step 0 is a plain constant. Code reaches the ports of numbered
    units as (number + 0x4ba) << 2: port 0x12e8, step 4, and `register` is that of unit 0. Constants end at a jump; a call or
    an unknown write drops them."""
    values, out = {}, []
    for row in rows:
        asm = row["asm"]
        access = re.match(r"(iord|iowr)s? .*?I\[\$(r\d+)(?:\+(0x[0-9a-f]+))?\]", asm)
        if access:
            port, step = values.get(access[2], (None, None))
            hit = {"pc": row["pc"], "op": "read" if access[1] == "iord" else "write", "port": None, "step": None,
                   "register": None, "basis": "unknown"}
            if port is not None and 0 <= port + int(access[3] or "0", 16) < 0x10000:
                port += int(access[3] or "0", 16)
                # Step 1 is an unknown base with an offset: the constant alone is no port.
                place = register(port, chip) if step != 1 else {"register": None, "basis": "unknown"}
                hit |= {"port": port, "step": step, "register": place["register"], "basis": place["basis"]}
            out.append(hit)
        new = _value(asm, values)
        for n in written(asm):
            values.pop(f"r{n}", None)
        if new:
            values[new[0]] = new[1]
        if re.match(r"(lbra|ret|exit|mpopret|mpopaddret|bra 0x)", asm):
            values.clear()
    return out


def _value(asm, values):
    """(register, (constant, step)) that one instruction leaves in a register, if it is known."""
    m = re.fullmatch(r"(mov|sethi) \$(r\d+) (-?0x[0-9a-f]+)", asm)
    if m:
        number = int(m[3], 16) & 0xffffffff
        if m[1] == "sethi":
            low = values.get(m[2])
            return None if low is None or low[1] else (m[2], (number | low[0] & 0xffff, 0))
        return m[2], (number, 0)
    m = re.fullmatch(r"clear b32 \$(r\d+)", asm)
    if m:
        return m[1], (0, 0)
    m = re.fullmatch(r"mov b32 \$(r\d+) \$(r\d+)", asm)
    if m:
        return (m[1], values[m[2]]) if m[2] in values else None
    m = re.fullmatch(r"add b32 \$(r\d+)(?: \$(r\d+))? (-?0x[0-9a-f]+)", asm)
    if m:
        base, step = values.get(m[2] or m[1], (0, 1))
        return m[1], (base + int(m[3], 16), step)
    m = re.fullmatch(r"shl b32 \$(r\d+)(?: \$(r\d+))? (0x[0-9a-f]+)", asm)
    if m and (m[2] or m[1]) in values:
        base, step = values[m[2] or m[1]]
        return m[1], (base << int(m[3], 16), step << int(m[3], 16))
    return None


def written(asm):
    import firmware
    return firmware.written_registers(asm)
