#!/usr/bin/env python3
"""Build synthetic VBIOS-shaped images for tests. Every value is invented; no byte comes from a real ROM.

    vbios-lab synth OUT.rom [--full] [--nvgi] [--ccb41] [--pp30] [--pascal]

Default: one legacy PCI ROM image of 0x2000 bytes (PCIR + NPDE, checksum zero) with a checksum-valid BIT
header and tokens 'i', 'P' (version 2, 104 bytes), 'B', 'C', 'M', 'U'. Behind 'P': P-state 4.0, voltage map
0x20 (modes 0 to 3), thermal records, virtual P-state 1.0 (0x18-byte header), PERF TEST SPEC, Power Policy
0x20. A DCB 4.0 with three device entries, a CCB 4.0 and a connector table.
--full appends an EFI image (code type 3), a code-type 0xe0 image holding a table that a BIT 'P' pointer
reaches through the expansion adjustment, a 0x70 image with an ISBN BV record and a 0x70 image with an
ISBN RI record and an InfoROM area. --nvgi puts a 0x600-byte IFR (NVGI version 1) prefix in front.
--pascal makes a Pascal-shaped image (device 10de:1c82, subsystem in a 0x14-byte NPDE, "PMID" at +0x54).
"""
import struct, sys

BIT, P, I = 0x100, 0x140, 0x1c0
B_, C_, M_, U_ = 0x200, 0x228, 0x240, 0x258
DCB, CCB, CONN = 0x800, 0x880, 0x8c0
IMG0 = 0x2000

def fix_checksum(img, at=None):
    at = len(img) - 1 if at is None else at
    img[at] = 0; img[at] = (-sum(img)) & 0xff

def pci_image(size, code_type, last, device=0x1380, npde=True, extra_pcir=0, npde_sub=None):
    """A bare PCI image: 55AA, PCIR at 0x1c (or 0x60), optional NPDE (0x0c bytes, or 0x14 bytes with the
    subsystem dword `npde_sub` at +0x10). No checksum yet."""
    img = bytearray(size)
    img[0:2] = b"\x55\xaa"; img[2] = size // 512
    pc = 0x60 if npde else 0x1c
    struct.pack_into("<H", img, 0x18, pc)
    img[pc:pc + 24] = b"PCIR" + struct.pack("<HHHHB3sHHBBH", 0x10de, device, 0, 0x18 + extra_pcir, 0, b"\x00\x00\x03",
                                            size // 512, 1, code_type, 0x80 if last else 0, 0)
    if npde:
        e = (pc + 0x18 + extra_pcir + 0xf) & ~0xf
        ln = 0x0c if npde_sub is None else 0x14
        img[e:e + 12] = b"NPDE" + struct.pack("<HHHBB", 0x0101, ln, size // 512, 0x80 if last else 0, 0)
        if npde_sub is not None:
            struct.pack_into("<I", img, e + 0x10, npde_sub)
    return img

PASCAL_SUB = 0xabcd4321                  # invented subsystem 4321:abcd (vendor 0x4321, device 0xabcd)

def build(full=False, nvgi=False, ccb41=False, pp30=False, pascal=False):
    if pascal:     # a Pascal-shaped image: device 10de:1c82, NPDE of 0x14 bytes holding the subsystem, "PMID" at +0x54
        rom = pci_image(IMG0, 0, last=not full, device=0x1c82, npde_sub=PASCAL_SUB)
        rom[0x54:0x58] = b"PMID"
    else:
        rom = pci_image(IMG0, 0, last=not full)
        struct.pack_into("<HH", rom, 0x54, 0x1234, 0x5678)
    struct.pack_into("<H", rom, 0x36, DCB)
    rom[0xd0:0xde] = b"12.34.56.78.9A"
    toks = [("i", 2, 0x34, I), ("P", 2, 104, P), ("B", 2, 33, B_), ("C", 1, 16, C_), ("M", 2, 17, M_), ("U", 1, 5, U_)]
    rom[BIT:BIT + 12] = b"\xff\xb8BIT\x00" + bytes([0x00, 0x01, 12, 6, len(toks), 0])
    for k, (tid, ver, size, ptr) in enumerate(toks):
        rom[BIT + 12 + 6 * k:BIT + 18 + 6 * k] = bytes([ord(tid), ver]) + struct.pack("<HH", size, ptr)
    rom[BIT + 11] = (-sum(rom[BIT:BIT + 11])) & 0xff                       # header checksum: sum of 12 bytes is 0
    rom[I:I + 5] = bytes([0x78, 0x56, 0x34, 0x12, 0x00]); rom[I + 0x30:I + 0x33] = b"Q9Z"
    rom[B_:B_ + 12] = struct.pack("<IBBHHH", 0x12345678, 0x9a, 0x11, 0x2222, 0x3333, 0x0444)
    rom[C_:C_ + 16] = struct.pack("<IIHHHH", 0, 0x0101, 0x5150, 0x0102, 0x0103, 0x5160)
    rom[M_:M_ + 17] = bytes([0x07]) + struct.pack("<HHIIHH", 0x5170, 0x5180, 0x10, 0x20, 0x5190, 0)
    rom[U_:U_ + 5] = struct.pack("<HBH", 0x51a0, 0x01, 0x51b0)
    tables = {}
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
    at = 0x400
    for off in (0x20, 0x00, 0x10, 0x38, 0x44, 0x2c):                      # not in pointer order
        rom[at:at + len(tables[off])] = tables[off]
        struct.pack_into("<I", rom, P + off, at); at += len(tables[off])
    # DCB 4.0: header 27 bytes, three entries (TMDS, DP, end), CCB, connector table
    hdr = bytearray(27); hdr[0:4] = bytes([0x40, 27, 3, 8])
    struct.pack_into("<HIH", hdr, 4, CCB, 0x4edcbdcb, 0); struct.pack_into("<H", hdr, 20, CONN)
    rom[DCB:DCB + 27] = hdr
    for k, path in enumerate((0x01000302, 0x02011316, 0x0000000e)):
        struct.pack_into("<II", rom, DCB + 27 + 8 * k, path, 0x10 if path & 0xf == 6 else 0)
    if ccb41:
        rom[CCB:CCB + 5] = bytes([0x41, 5, 3, 4, 0])
        words = (0x20000000 | 0x1f << 5 | 0, 0x1f | 1 << 5, 0x3ff)
    else:
        rom[CCB:CCB + 5] = bytes([0x40, 5, 3, 4, 0])
        words = (0x05000020, 0x06000001, 0xff000000)
    for k, w in enumerate(words): struct.pack_into("<I", rom, CCB + 5 + 4 * k, w)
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
                           pascal="--pascal" in args))
