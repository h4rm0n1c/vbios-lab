#!/usr/bin/env python3
"""Build synthetic VBIOS-shaped images for tests. Every value is invented; no byte comes from a real ROM.

    vbios-lab synth OUT.rom [--full] [--nvgi] [--ccb41] [--pp30] [--pascal] [--power] [--kepler] [--board]

Default: one legacy PCI ROM image of 0x2000 bytes (PCIR + NPDE, checksum zero) with a checksum-valid BIT
header and tokens 'i', 'P' (version 2, 104 bytes), 'B', 'C', 'M', 'U'. Behind 'P': P-state 4.0, voltage map
0x20 (modes 0 to 3), thermal records, virtual P-state 1.0 (0x18-byte header), PERF TEST SPEC, Power Policy
0x20. A DCB 4.0 with three device entries, a CCB 4.0 and a connector table.
--full appends an EFI image (code type 3), a code-type 0xe0 image holding a table that a BIT 'P' pointer
reaches through the expansion adjustment, a 0x70 image with an ISBN BV record and a 0x70 image with an
ISBN RI record and an InfoROM area. --nvgi puts a 0x600-byte IFR (NVGI version 1) prefix in front.
--power adds a Voltage Device Table 5.0, Power Sensors, Boost 0x11 and CSTEP 0x10 to the Maxwell image.
--kepler makes a Kepler-shaped image (device 10de:1187, 'P' token of 100 bytes, the --power tables, and the Kepler
table shapes of kepler_tables()).
--pascal makes a Pascal-shaped image (device 10de:1c82, subsystem in a 0x14-byte NPDE, "PMID" at +0x54) with a
'C' version 2 Clocks table, P-state 5.0, vP-state 2.0, Factory OC, VFE 0x30, Voltage Device / Rail 1.0, Power
Sensors naming an INA3221 through the DCB I2C devices table, and Power Policy 3.x.
--board (with --pascal) adds the 0.5.0 board tables: Thermal Device / Channel / Adjustment / Policy / Monitor, Voltage
Policy, Power Topology, Power Leakage, a DCB GPIO table with hotplug pins and a BIT 'I' token with one init script.
"""
import struct, sys

BIT, P, I = 0x100, 0x140, 0x1c0
B_, C_, M_, U_ = 0x200, 0x228, 0x240, 0x258
DCB, CCB, CONN = 0x800, 0x880, 0x8c0
IMG0 = 0x2000

def fix_checksum(img, at=None):
    at = len(img) - 1 if at is None else at
    img[at] = 0; img[at] = (-sum(img)) & 0xff

def pci_image(size, code_type, last, device=0x1380, npde=True, extra_pcir=0, npde_sub=None, npde_blocks=None):
    """A bare PCI image: 55AA, PCIR at 0x1c (or 0x60), optional NPDE (0x0c bytes, or 0x14 bytes with the
    subsystem dword `npde_sub` at +0x10). npde_blocks overrides the NPDE's next-image block count so the
    NPDE-corrected length can differ from the PCIR length. No checksum yet."""
    img = bytearray(size)
    img[0:2] = b"\x55\xaa"; img[2] = size // 512
    pc = 0x60 if npde else 0x1c
    struct.pack_into("<H", img, 0x18, pc)
    img[pc:pc + 24] = b"PCIR" + struct.pack("<HHHHB3sHHBBH", 0x10de, device, 0, 0x18 + extra_pcir, 0, b"\x00\x00\x03",
                                            size // 512, 1, code_type, 0x80 if last else 0, 0)
    if npde:
        e = (pc + 0x18 + extra_pcir + 0xf) & ~0xf
        ln = 0x0c if npde_sub is None else 0x14
        blocks = size // 512 if npde_blocks is None else npde_blocks
        img[e:e + 12] = b"NPDE" + struct.pack("<HHHBB", 0x0101, ln, blocks, 0x80 if last else 0, 0)
        if npde_sub is not None:
            struct.pack_into("<I", img, e + 0x10, npde_sub)
    return img

PASCAL_SUB = 0xabcd4321                  # invented subsystem 4321:abcd (vendor 0x4321, device 0xabcd)

P_PASCAL, I2CDEV, CLOCKS = 0x900, 0x8e0, 0x1800

def maxwell_power_tables():
    """Voltage Device Table 5.0, Power Sensors, Boost 0x11 and CSTEP 0x10 (invented values), by 'P' offset."""
    vdt = bytearray([0x50, 29, 4, 2, 0x03, 0x03]) + struct.pack("<IIIII", 0xff000000 | 1000000, 600000, 1200000,
                                                               600000 | 1 << 24, 500000) + bytes([0, 0x80, 0])
    vdt += bytes([1, 2, 3, 4, 5, 6, 7, 8])
    sens = bytearray([0x20, 8, 0x15, 2, 0x12, 0x34, 0, 0]) + bytes([2, 5]) + bytes(19) + bytes(21)
    boost = bytearray([0x11, 6, 6, 6, 2, 2])
    for w, lo, hi, subs in ((0x00e0, 300, 900, ((4, 90, 900, 900), (1, 92, 900, 900))),
                            (0x01e0, 300, 2400, ((4, 90, 1000, 2400), (1, 92, 1000, 2400)))):
        boost += struct.pack("<HHH", w, lo, hi) + b"".join(struct.pack("<BBHH", *x) for x in subs)
    cstep = bytearray([0x10, 7, 8, 2, 5, 4, 0])
    cstep += struct.pack("<HBB4x", 0x00e0, 0, 0) + struct.pack("<HBB4x", 0x01e0, 1, 3)
    for mhz, a, b, v in ((900, 1, 2, 10), (1000, 0, 1, 11), (1100, 0, 1, 12), (0, 0, 0, 0)):
        cstep += struct.pack("<HBBB", mhz, a, b, v)
    return {0x0c: bytes(vdt), 0x28: bytes(sens), 0x30: bytes(boost), 0x34: bytes(cstep)}

def pascal_tables():
    """Clocks table, P-state 5.0, vP-state 2.0, Factory OC, VFE 0x30, Voltage Device 1.0, Voltage Rail 1.0, Power
    Sensors with an INA3221 entry, Power Policy 3.x (invented values). Returns (Clocks table, {'P' offset: bytes})."""
    usage = (1, 2, 1, 2, 2, 0, 0, 1, 2)
    clocks = bytearray([0x10, 7, 9, 9, 2]) + struct.pack("<H", 1000)
    for i, u in enumerate(usage):
        e = bytearray(9); e[0] = u
        if u: e[1], e[2] = i, i + 1
        if i == 0: struct.pack_into("<hh", e, 3, -300, 2000)
        if i == 2: struct.pack_into("<hh", e, 3, -900, 900)
        if u == 2: e[3] = 0
        clocks += e
    t = {}
    ps = bytearray([0x50, 10, 3, 2, 6, 9, 0, 7, 0, 5])
    for lvl, d0, mclk in ((0x07, (600, 250, 1300), (810, 810, 810)), (0x0f, (1100, 300, 3500), (3500, 3500, 3600))):
        ps += bytes([lvl, 0, 0])
        for k in range(9):
            nom, mn, mx = d0 if k == 0 else mclk if k == 2 else (500, 100, 900)
            ps += struct.pack("<HI", nom, mx << 14 | mn)
    t[0x00] = bytes(ps)
    vp = bytearray([0x20, 16, 1, 4, 4, 10, 0, 2, 1, 0xff, 0xff, 1, 0xff, 0xff, 0xff, 0xff])
    for lvl, c in ((0x0f, 2800), (0x0f, 2900), (0x0f, 3100), (0x07, 0)):
        vp += bytes([lvl]) + struct.pack("<I", 0x1234 << 14 | c) + bytes(36)
    t[0x38] = bytes(vp)
    t[0x98] = bytes([0x10, 6, 5, 2, 5, 2]) + b"".join(bytes([f]) + struct.pack("<i", v) for f, v in
                                                       ((1, 200000), (1, 150000), (1, 3000000), (1, 3300000)))
    vfe = bytearray([0x30, 7, 25, 2, 24, 2, 200]) + bytes([1]) + bytes(24) + bytes([3]) + bytes(24)
    q0 = bytearray(24); q0[0], q0[1], q0[2], q0[0x17] = 1, 0, 1, 0x12
    q1 = bytearray(24); q1[0], q1[1], q1[2] = 2, 1, 0xff
    t[0x20] = bytes(vfe + q0 + q1)
    vd = bytearray([0x10, 4, 24, 2])
    for op in (0, 1):
        vd += struct.pack("<BBHIIIII", 2, 0, 100, 0xff000000 | 500000, 400000 | op << 24, 1250000, 400000, 900000)
    t[0x6c] = bytes(vd)
    t[0x68] = bytes([0x10, 5, 11, 1, 0]) + struct.pack("<I", 850000) + bytes([3, 0xff, 4, 0, 0, 1, 2])
    sens = bytearray([0x20, 8, 0x15, 2, 0, 0, 0, 0])
    sens += bytes([1, 0, 1, 0, 0]) + struct.pack("<HHHH", 0x0500, 0x0500, 0x0200, 0x7127) + bytes(8)
    sens += bytes([2, 6]) + bytes(19)
    t[0x28] = bytes(sens)
    pp = bytearray([0x30, 31, 46, 3]) + bytes(27); pp[0x0a] = 2; pp[0x0b] = 0xff
    for cls, lim in ((2, (1, 2, 3)), (3, (4, 5, 6)), (1, (75000, 120000, 150000))):
        e = bytearray(46); e[0] = cls
        struct.pack_into("<III", e, 2, *lim); pp += e
    t[0x2c] = bytes(pp)
    return bytes(clocks), t

def kepler_tables():
    """Kepler-shaped tables (invented values; shapes as in Kepler images): P-state 4.0 with a 30-byte header and a
    25-byte base entry, vP-state 1.0 with a 0x16-byte header, Voltage Device Table 5.0 in GPIO VID mode (levels
    from the header), Power Sensors with a 4-byte header, PERF TEST SPEC with a 13-byte header."""
    t = {}
    perf = bytearray([0x40, 30, 25, 4, 4, 2]) + bytes(24)
    for pid, clocks in ((0x07, (324, 324, 324, 0x4000 | 405)), (0x0f, (950, 950, 950, 0x4000 | 3000))):
        perf += bytes([pid]) + bytes(24) + b"".join(struct.pack("<HH", c, 0) for c in clocks)
    t[0x00] = bytes(perf)
    vp = bytearray([0x10, 0x16, 5, 2, 1, 3] + [0xff] * 10 + [1, 0] + [0xff] * 4)
    for clock in (1900, 2000, 1800): vp += bytes([0x0f, 0, 0, 0, 0]) + struct.pack("<H", clock)
    t[0x38] = bytes(vp)
    vdt = bytearray([0x50, 29, 4, 3, 0x02, 0x03, 0x0f, 0, 0, 0xff]) + struct.pack("<IIIhH", 850000, 1150000, 1150000, -25000, 0)
    vdt += bytes([0, 0x80, 0]) + bytes(12)
    t[0x0c] = bytes(vdt)
    t[0x28] = bytes([0x20, 4, 0x15, 2]) + bytes([2, 4]) + bytes(19) + bytes(21)
    t[0x44] = bytes([0x10, 0x0d, 40, 0, 0, 1, 2, 3, 4, 2, 5, 6, 7])
    return t

BOARD, ITOK, GPIO = 0x1400, 0x1c00, 0x1c80

def board_tables():
    """0.5.0 board tables (invented values), by 'P' offset: thermal device / channel / adjustment / policy / monitor,
    voltage policy, power topology, power leakage."""
    pol = bytearray([0x10, 11, 0x18, 1]) + bytes(7) + bytearray([1, 0]) + bytes(22)
    struct.pack_into("<I", pol, 11 + 8, 1 << 28)                          # entry dword 8: policy type 1
    topo = bytearray([0x10, 6, 0x12, 1, 6, 1]) + bytes([0x01, 0]) + bytes(12) + struct.pack("<I", 0x0102)
    topo += bytes([0x01, 0]) + struct.pack("<I", 5)
    return {0x14: bytes([0x10, 4, 3, 2, 0x01, 0, 0, 0x45, 2, 0]),
            0x48: bytes([0x10, 9, 5, 1, 0, 0, 0, 0, 0, 0x01, 0, 0, 0x02, 0]),
            0x4c: bytes([0x10, 4, 5, 1, 0, 1, 0, 2, 0]),
            0x50: bytes(pol), 0x94: bytes([0x10, 4, 2, 2, 1, 5, 0x0c, 0]),
            0x70: bytes([0x10, 5, 9, 1, 0, 1]) + bytes(8),
            0x3c: bytes(topo), 0x40: bytes([0x10, 5, 0x15, 1, 0, 6]) + bytes(4) + struct.pack("<I", 77) + bytes(12)}

def pstate40_domains_table(spec=None, selector=None, mask=None, order=None, clock_count=None, header_size=None):
    """A P-state 4.0 table with a chosen domain-identity shape (invented values):
    spec = None: 6-byte header (no order field; header_too_small), 2 rows, 4 clocks.
    spec = "linear" (selector 3, mask 0x1ff, order 0..8, 9 clocks), "nonlinear" (selector 3,
    mask 0x1fb, order 0,1,3,4,5,6,7,8,2), "maxwell2" (selector 3, mask 0x1bf, linear),
    "sparse1" (selector 1, mask 0xfff, linear, 12 clocks), "selector2" (selector 2, no block),
    "selector0" (selector 0, no block), "above" (selector 3, clock count 12 > block 9),
    "small" (header size 0x13, selector 0). Each explicit keyword overrides the spec."""
    cfg = {"selector": 3, "mask": 0x1ff, "order": tuple(range(16)), "clock_count": 9,
           "header_size": 0x1d, "rows": 2}
    if spec is None:
        h = bytearray([0x40, 6, 4, 4, 4, 2])
        for pid, clocks in ((0x07, (300, 400, 500, 405)), (0x0f, (900, 1000, 1100, 0x4000 | 1234))):
            h += bytes([pid, 0, 0, 0]) + b"".join(struct.pack("<HH", c, 0) for c in clocks)
        return bytes(h)
    if spec == "linear":
        pass
    elif spec == "nonlinear":
        cfg.update(mask=0x1fb, order=(0, 1, 3, 4, 5, 6, 7, 8, 2) + tuple(range(9, 16)))
    elif spec == "maxwell2":
        cfg.update(mask=0x1bf)
    elif spec == "sparse1":
        cfg.update(selector=1, mask=0xfff, clock_count=12)
    elif spec == "selector2":
        cfg.update(selector=2, mask=0x1bf)
    elif spec == "selector0":
        cfg.update(selector=0, mask=0x1ff, header_size=0x13)
    elif spec == "above":
        cfg.update(clock_count=12)
    elif spec == "small":
        cfg.update(selector=0, header_size=0x13)
    else:
        raise ValueError(spec)
    if selector is not None: cfg["selector"] = selector
    if mask is not None: cfg["mask"] = mask
    if order is not None: cfg["order"] = order
    if clock_count is not None: cfg["clock_count"] = clock_count
    if header_size is not None: cfg["header_size"] = header_size
    hs, cc, n = cfg["header_size"], cfg["clock_count"], cfg["rows"]
    if hs < 0x1b:
        # a short header: bytes 0..hs-1, entries placed at +hs (1 row of 4 + 4-byte clocks)
        h = bytearray(hs)
        h[0], h[1], h[2], h[3], h[4], h[5] = 0x40, hs, 4, 4, cc, n
        struct.pack_into("<I", h, 7, cfg["selector"] | (cfg["mask"] << 8))
        body = bytes([0x07]) + bytes(31) + b"".join(struct.pack("<HH", 300 + k, 0) for k in range(cc))
        return bytes(h) + body
    h = bytearray(hs)
    h[0], h[1], h[2], h[3], h[4], h[5], h[6] = 0x40, hs, 32, 4, cc, n, 0
    struct.pack_into("<I", h, 7, cfg["selector"] | (cfg["mask"] << 8))
    q = sum((nib & 0xf) << (4 * i) for i, nib in enumerate(cfg["order"][:16]))
    struct.pack_into("<Q", h, 0x13, q)
    body = b""
    for r_ in range(n):
        body += bytes([0x07 if r_ == 0 else 0x0f]) + bytes(31) + b"".join(struct.pack("<HH", 300 + 100 * k, 0) for k in range(cc))
    return bytes(h) + body


def build(full=False, nvgi=False, ccb41=False, pp30=False, pascal=False, power=False, kepler=False, board=False,
          pstate40_domains=None):
    if pascal:     # a Pascal-shaped image: device 10de:1c82, NPDE of 0x14 bytes holding the subsystem, "PMID" at +0x54
        rom = pci_image(IMG0, 0, last=not full, device=0x1c82, npde_sub=PASCAL_SUB)
        rom[0x54:0x58] = b"PMID"
    else:
        rom = pci_image(IMG0, 0, last=not full, device=0x1187 if kepler else 0x1380)
        struct.pack_into("<HH", rom, 0x54, 0x1234, 0x5678)
    struct.pack_into("<H", rom, 0x36, DCB)
    rom[0xd0:0xde] = b"12.34.56.78.9A"
    pat = P_PASCAL if pascal else P
    toks = [("i", 2, 0x34, I), ("P", 2, 0x9c if pascal else 100 if kepler else 104, pat), ("B", 2, 33, B_),
            ("C", 2, 24, C_) if pascal else ("C", 1, 16, C_), ("M", 2, 17, M_), ("U", 1, 5, U_)]
    if board:
        toks.append(("I", 1, 0x1c, ITOK))
    rom[BIT:BIT + 12] = b"\xff\xb8BIT\x00" + bytes([0x00, 0x01, 12, 6, len(toks), 0])
    for k, (tid, ver, size, ptr) in enumerate(toks):
        rom[BIT + 12 + 6 * k:BIT + 18 + 6 * k] = bytes([ord(tid), ver]) + struct.pack("<HH", size, ptr)
    rom[BIT + 11] = (-sum(rom[BIT:BIT + 11])) & 0xff                       # header checksum: sum of 12 bytes is 0
    rom[I:I + 5] = bytes([0x78, 0x56, 0x34, 0x12, 0x00]); rom[I + 0x30:I + 0x33] = b"Q9Z"
    rom[B_:B_ + 12] = struct.pack("<IBBHHH", 0x12345678, 0x9a, 0x11, 0x2222, 0x3333, 0x0444)
    if pascal:
        rom[C_:C_ + 24] = struct.pack("<6I", 0x5150, 0, CLOCKS, 0x5160, 0, 0)
    else:
        rom[C_:C_ + 16] = struct.pack("<IIHHHH", 0, 0x0101, 0x5150, 0x0102, 0x0103, 0x5160)
    rom[M_:M_ + 17] = bytes([0x07]) + struct.pack("<HHIIHH", 0x5170, 0x5180, 0x10, 0x20, 0x5190, 0)
    rom[U_:U_ + 5] = struct.pack("<HBH", 0x51a0, 0x01, 0x51b0)
    tables = {}
    if pstate40_domains is not None:
        perf = pstate40_domains_table(pstate40_domains)
    else:
        perf = bytearray([0x40, 6, 4, 4, 4, 2])
        for pid, clocks in ((0x07, (300, 400, 500, 405)), (0x0f, (900, 1000, 1100, 0x4000 | 1234))):
            perf += bytes([pid, 0, 0, 0]) + b"".join(struct.pack("<HH", c, 0) for c in clocks)
    tables[0x00] = bytes(perf)                                             # 6 + 2 * (4 + 4 * 4) = 46
    vmap = bytearray([0x20, 15, 0x26, 4, 0x01, 0x11, 0x00, 0x02, 0x03, 0x04, 0x05, 0x00, 0x06, 0x07, 0x00])
    for mode, lo, hi, link, coef in ((0, 100, 200, 0xff, (1, -2, 3)), (1, -5, 5, 0xff, (4, 5, 6, 7, 8, 9)),
                                     (2, 0, 0, 0xff, (10, 11, 12)), (3, 7, 9, 0xff, (0x0100,))):
        e = bytearray(0x26); e[0] = mode | 0xe0; e[1] = link
        struct.pack_into("<II", e, 2, lo & 0x3fffff | 0xffc00000, hi & 0x3fffff)
        for k, c in enumerate(coef): struct.pack_into("<i", e, 10 + 4 * k, c)
        vmap += e
    tables[0x20] = bytes(vmap)
    tables[0x10] = bytes([0x24, 4, 3, 4, 0x11, 0x34, 0x12, 0x22, 0x78, 0x56, 0xfe, 0, 0, 0x33, 1, 0])
    vp = bytearray([0x10, 0x18, 5, 2, 1, 3] + [0xff] * 9 + [2, 0, 1] + [0xff] * 6)
    for clock in (2000, 1500, 1000): vp += bytes([0x0f, 0, 0, 0, 0]) + struct.pack("<H", clock)
    tables[0x38] = bytes(vp)
    tables[0x44] = bytes([0x10, 0x0e, 50, 0, 0, 1, 2, 3, 4, 2, 5, 6, 7, 52])
    if pp30:
        pp = bytearray([0x30, 31, 46, 3]) + bytes(27); pp[0x0a] = 2; pp[0x0b] = 0xff
        es = 46
    else:
        pp = bytearray([0x20, 31, 35, 3]) + bytes(27); pp[9] = 2; pp[0x0a] = 0xff
        es = 35
    for cls, lim in ((2, (1, 2, 3)), (3, (4, 5, 6)), (1, (25000, 41000, 41000))):
        e = bytearray(es); e[0] = cls; e[1] = 0
        struct.pack_into("<III", e, 2, *lim); pp += e
    tables[0x2c] = bytes(pp)
    if pascal:
        clocks, tables = pascal_tables()
        tables[0x44] = bytes([0x10, 0x0e, 50, 0, 0, 1, 2, 3, 4, 2, 5, 6, 7, 52])
        rom[CLOCKS:CLOCKS + len(clocks)] = clocks
        order, at = (0x20, 0x00, 0x38, 0x98, 0x6c, 0x68, 0x28, 0x2c, 0x44), 0xa00
        if board:
            bt = board_tables(); tables.update(bt)
            o = BOARD
            for off, t in bt.items():
                rom[o:o + len(t)] = t; struct.pack_into("<I", rom, pat + off, o); o += len(t)
    else:
        order, at = (0x20, 0x00, 0x10, 0x38, 0x44, 0x2c), 0x400            # not in pointer order
        if power or kepler:
            tables.update(maxwell_power_tables()); order += (0x0c, 0x28, 0x30, 0x34)
        if kepler:
            tables.update(kepler_tables())
        if pstate40_domains is not None:
            tables[0x00] = pstate40_domains_table(pstate40_domains)
    for off in order:
        if not pascal and off == 0x0c: at = 0xa00                          # the power tables go after the DCB
        rom[at:at + len(tables[off])] = tables[off]
        struct.pack_into("<I", rom, pat + off, at); at += len(tables[off])
    # DCB 4.0: header 27 bytes, three entries (TMDS, DP, end), CCB, connector table
    hdr = bytearray(27); hdr[0:4] = bytes([0x40, 27, 3, 8])
    struct.pack_into("<HIH", hdr, 4, CCB, 0x4edcbdcb, 0); struct.pack_into("<H", hdr, 20, CONN)
    if board:      # DCB 4.x header +0x0a: GPIO table 4.1, hotplug A on pin 3, hotplug C on pin 9
        struct.pack_into("<H", hdr, 10, GPIO)
        g = bytes([0x41, 6, 2, 5, 0, 0])
        for pin, func in ((3, 0x07), (9, 0x51)):
            g += struct.pack("<IB", pin | func << 8 | 5 << 24, 0xff)
        rom[GPIO:GPIO + len(g)] = g
        struct.pack_into("<H", rom, ITOK, ITOK + 0x20)                     # 'I' +0: script table
        struct.pack_into("<HH", rom, ITOK + 0x20, ITOK + 0x40, 0)
        rom[ITOK + 0x40:ITOK + 0x4e] = bytes([0x74, 1, 0, 0x7a]) + bytes(8) + bytes([0x71, 0])
    rom[DCB:DCB + 27] = hdr
    for k, path in enumerate((0x01000302, 0x02011316, 0x0000000e)):
        struct.pack_into("<II", rom, DCB + 27 + 8 * k, path, 0x10 if path & 0xf == 6 else 0)
    if pascal:     # I2C devices table (DCB+0x12) with an INA3221; port table header 6 bytes (primary port 2)
        struct.pack_into("<H", rom, DCB + 0x12, I2CDEV)
        rom[I2CDEV:I2CDEV + 9] = bytes([0x40, 5, 1, 4, 0, 0x4e, 0x80, 0, 0])
    if pascal:
        rom[CCB:CCB + 6] = bytes([0x41, 6, 3, 4, 2, 0x0f])
        words = (0x20000000 | 0x1f << 5 | 0, 0x1f | 1 << 5, 0x10000000 | 0x1f << 5 | 2)
    elif ccb41:
        rom[CCB:CCB + 5] = bytes([0x41, 5, 3, 4, 0])
        words = (0x20000000 | 0x1f << 5 | 0, 0x1f | 1 << 5, 0x3ff)
    else:
        rom[CCB:CCB + 5] = bytes([0x40, 5, 3, 4, 0])
        words = (0x05000020, 0x06000001, 0xff000000)
    for k, w in enumerate(words): struct.pack_into("<I", rom, CCB + (6 if pascal else 5) + 4 * k, w)
    rom[CONN:CONN + 5] = bytes([0x40, 5, 2, 4, 0])
    struct.pack_into("<II", rom, CONN + 5, 0x1030, 0x2146)
    if not full:
        fix_checksum(rom)
        return (ifr_prefix(sub=PASCAL_SUB if pascal else 0x56781234) if nvgi else b"") + bytes(rom)
    # --full: image 0 is not the last; EFI, 0xe0 continuation, 0x70 BV, 0x70 RI
    fix_checksum(rom)
    efi = pci_image(0x200, 3, last=False, npde=False)
    cont = pci_image(0x400, 0xe0, last=False, npde=False)
    moved = bytes([0x10, 0x0e, 60, 0, 0, 9, 9, 9, 9, 2, 5, 6, 7, 61])
    cont[0x100:0x100 + len(moved)] = moved                               # logical IMG0 + 0x100, physical + 0x200
    struct.pack_into("<I", rom, P + 0x44, IMG0 + 0x100); fix_checksum(rom)
    fix_checksum(cont)
    bv = pci_image(0x200, 0x70, last=False, npde=False)
    bv[0x34:0x44] = b"ISBN" + struct.pack("<I", 0x0e) + b"\x02\x01BV" + bytes(4)
    fix_checksum(bv)
    ri = pci_image(0x1000, 0x70, last=True, npde=False)
    struct.pack_into("<H", ri, 0x16, 0x100)                               # ISBN not at the PCIR end: u16(+0x16)
    ri[0x100:0x10c] = b"ISBN" + struct.pack("<I", 0x0e) + b"\x02\x01RI"
    S = 0x100 + 0x0e
    ri[S + 8:S + 14] = b"RI" + struct.pack("<I", 0x400 + 0x10)
    ri[S + 0x10:S + 0x14] = b"JFFS"
    fix_checksum(ri)
    return (ifr_prefix(sub=PASCAL_SUB if pascal else 0x56781234) if nvgi else b"") + bytes(rom + efi + cont + bv + ri)

def ifr_prefix(base=0x600, sub=None):
    """A minimal IFR: NVGI, version 1, the base dword at 0x14, optionally a subsystem dword at 0x0c."""
    p = bytearray(b"\xff" * base)
    p[0:8] = b"NVGI" + struct.pack("<I", 0x10 << 16 | 1 << 8)
    if sub is not None:
        struct.pack_into("<I", p, 0x0c, sub)
    struct.pack_into("<I", p, 0x14, base)
    return bytes(p)

if __name__ == "__main__":
    args = sys.argv[1:]
    out = [a for a in args if not a.startswith("--")]
    if len(out) != 1:
        print(__doc__); sys.exit(2)
    with open(out[0], "wb") as stream:
        stream.write(build(full="--full" in args, nvgi="--nvgi" in args, ccb41="--ccb41" in args, pp30="--pp30" in args,
                           pascal="--pascal" in args, power="--power" in args, kepler="--kepler" in args,
                           board="--board" in args))
