#!/usr/bin/env python3
"""Build a synthetic VBIOS-shaped image for tests. Every value is invented; no byte comes from a real ROM.

    vbios-lab synth OUT.rom

Layout: one legacy PCI ROM image (PCIR + NPDE, checksum zero), a BIT header with tokens 'i' and 'P'
(version 2, 104 bytes), and five small tables behind 'P': performance (public layout sizes), voltage map
(version 0x20, 15-byte header, entries of 0x26 bytes, modes 0 to 3), thermal (two records and an 0xfe end
record), virtual P-state (0x18-byte header) and a 14-byte performance-test-specification header.
"""
import struct, sys

def build():
    rom = bytearray(0x2000)
    rom[0:2] = b"\x55\xaa"; rom[2] = len(rom) // 512
    struct.pack_into("<H", rom, 0x18, 0x60)
    rom[0x60:0x78] = b"PCIR" + struct.pack("<HHHHB3sHHBBH", 0x10de, 0x1380, 0, 0x18, 0, b"\x00\x00\x03", len(rom) // 512, 1, 0, 0x00, 0)
    rom[0x80:0x8b] = b"NPDE" + struct.pack("<HHHB", 1, 0x14, len(rom) // 512, 0x80)
    struct.pack_into("<HH", rom, 0x54, 0x1234, 0x5678)
    rom[0xd0:0xde] = b"12.34.56.78.9A"
    bit = 0x100
    rom[bit:bit + 12] = b"\xff\xb8BIT\x00" + bytes([0x00, 0x01, 12, 6, 2, 0])
    P, I = 0x140, 0x1c0
    rom[bit + 12:bit + 18] = bytes([ord("i"), 2]) + struct.pack("<HH", 8, I)
    rom[bit + 18:bit + 24] = bytes([ord("P"), 2]) + struct.pack("<HH", 104, P)
    rom[I:I + 5] = bytes([0x78, 0x56, 0x34, 0x12, 0x00])
    tables = {}
    perf = bytes([0x40, 6, 4, 4, 2, 2]) + bytes(range(1, 25))                       # 6 + 2 * (4 + 2 * 4) = 30
    tables[0x00] = perf
    vmap = bytearray([0x20, 15, 0x26, 4, 0x01, 0x11, 0x00, 0x02, 0x03, 0x04, 0x05, 0x00, 0x06, 0x07, 0x00])
    for mode, lo, hi, coef in ((0, 100, 200, (1, -2, 3)), (1, -5, 5, (4, 5, 6, 7, 8, 9)), (2, 0, 0, (10, 11, 12)), (3, 7, 9, (0x1234,))):
        e = bytearray(0x26); e[0] = mode | 0xe0; e[1] = 0x55
        struct.pack_into("<II", e, 2, lo & 0x3fffff | 0xffc00000, hi & 0x3fffff)
        for k, c in enumerate(coef): struct.pack_into("<i", e, 10 + 4 * k, c)
        vmap += e
    tables[0x20] = bytes(vmap)
    tables[0x10] = bytes([0x24, 4, 3, 4, 0x11, 0x34, 0x12, 0x22, 0x78, 0x56, 0xfe, 0, 0, 0x33, 1, 0])
    vp = bytearray([0x10, 0x18, 5, 2, 1, 3] + [0xff] * 9 + [2, 0, 1] + [0xff] * 6)
    for clock in (2000, 1500, 1000): vp += bytes([0x0f, 0, 0, 0, 0]) + struct.pack("<H", clock)
    tables[0x38] = bytes(vp)
    tables[0x44] = bytes([0x10, 0x0e, 50, 0, 0, 1, 2, 3, 4, 2, 5, 6, 7, 52])
    at = 0x400
    for off in sorted(tables, key=lambda o: (o != 0x20, o)):      # voltage map first, so tables are not in pointer order
        rom[at:at + len(tables[off])] = tables[off]
        struct.pack_into("<I", rom, P + off, at); at += len(tables[off])
    rom[-1] = (-sum(rom[:-1])) & 0xff
    return bytes(rom)

if __name__ == "__main__":
    open(sys.argv[1], "wb").write(build())
