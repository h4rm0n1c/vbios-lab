"""Power tables made here, with a value of its own in each field. Stock's answers to them are in regress/power-tables-stock.json: each table was
put in place of the table of a board image (Tesla P40, GTX 750) for an offline run of stock's start, then its controls 0x2080a618 and 0x2080a612.

    python3 tests/power_tables.py policy3|policy2|topology2 IMAGE OUT     writes IMAGE with the table, for
    nvx/nvx-exec py nvx/nvx_pascal.py REPLY --chip CHIP --rom OUT
"""
import struct, sys


def entry(size, cls, channel, limits, unit=0, bits=0, **at):
    """One policy: `at` maps b14, w18, d30 ... (width and offset) to a value."""
    e = bytearray(size)
    e[0], e[1], e[2:14] = cls | unit << 4 | bits, channel, struct.pack("<3I", *limits)
    for name, value in at.items():
        width, offset = {"b": 1, "w": 2, "d": 4}[name[0]], int(name[1:])
        e[offset:offset + width] = value.to_bytes(width, "little")
    return bytes(e)


def version3(entries=20):
    """Header 37, entry 46, 15 relationship rows, 13 violation rows: the sizes of most GP102 boards. No policy may lead back to itself: stock
    follows the relationship rows without a limit."""
    head = struct.pack("<4B2H2B4B4I6BB", 0x30, 37, 46, entries, 30, 300, 10, 15, 2, 255, 4, 3, 41000, 26000, 16000, 6000, 33, 15, 14, 7, 13, 13, 255)
    one = dict(b41=1)
    rows = {
        0: entry(46, 10, 1, (1, 5001000, 5001000), **{**one, "w14": 2048, "w16": 4096, "b18": 1, "b19": 0, "b22": 255, "b23": 255, "d26": 8001, "b34": 1}),
        1: entry(46, 4, 7, (1, 1001000, 1001000), **{**one, "b14": 5, "b15": 6}),
        2: entry(46, 1, 0, (125000, 245000, 260000), bits=0x20, **{"b14": 1, "b15": 0, "b16": 4, "b17": 7, "d18": 9000, "d26": 45001, "d30": 200000, "b34": 2, "b35": 43,
                                                                 "b36": 7, "w37": 3072, "w39": 4224, "b41": 2}),
        3: entry(46, 4, 3, (1000, 66000, 67000), **{**one, "b14": 0, "b15": 1, "d30": 15000, "b34": 2, "b35": 29, "b36": 4, "w37": 3072, "w39": 4544}),
        4: entry(46, 3, 4, (1100, 240000, 241000), **{**one, "w14": 3277, "d26": 30001, "b34": 1 | 3 << 2, "b42": 8}),
        7: entry(46, 5, 8, (1200, 28000, 29000), unit=1, **{**one, "b14": 2, "b15": 3, "b16": 1, "w18": 5000, "d30": 7000}),
        10: entry(46, 5, 3, (1300, 10000, 11000), unit=1, **{**one, "b14": 4, "b34": 1 << 2, "b42": 5}),
        13: entry(46, 2, 11, (1400, 204700, 205000), unit=1, **{**one, "w14": 2047, "w16": 4096, "b18": 10, "b19": 0, "b34": 2 << 2, "b42": 6}),
        14: entry(46, 10, 1, (1, 5001000, 5001000), bits=0x20, **{**one, "w14": 2048, "w16": 256, "b18": 1, "b19": 0, "b22": 1, "b23": 0}),
        15: entry(46, 1, 0, (2, 90000, 95000), bits=0x40, **{**one, "b14": 1, "b15": 0, "b22": 4}),
    }
    relations = {0: (1, 0, 4096), 1: (1, 1, 4915), 4: (1, 10, 3277), 5: (1, 13, 8192), 6: (1, 4, 4096), 7: (1, 14, 5461)}
    body = b"".join(rows.get(i, bytes(46)) for i in range(entries))
    body += b"".join(struct.pack("<2BH6x", *relations.get(i, (0, 0, 0))) for i in range(15))
    return head + body + struct.pack("<3BHIHH", 1, 27, 2, 8, 102400000, 0x0605, 0) + bytes(13 * 12)


def version2(entries, size, relations, relation_size):
    """Header 31; sizes and counts of the board whose table is replaced."""
    head = struct.pack("<4BH5BH2B4I", 0x20, 31, size, entries, 100, 3, relation_size, relations, 2, 255, 500, 255, 255, 42000, 27000, 17000, 7000)
    rows = {
        0: entry(size, 2, 2, (1, 200000, 201000), w14=2048, w16=4096, b18=3, b19=0),
        1: entry(size, 3, 1, (1000, 100000, 101000), w14=3277),
        2: entry(size, 1, 0, (30000, 38500, 39000), b14=1, b15=0, d18=5000, d26=45001),
        3: entry(size, 4, 1, (1100, 50000, 51000), b14=0, b15=1),
        4: entry(size, 5, 0, (1200, 60000, 61000), b14=1),
    }
    pairs = {0: (1, 0, 4096), 1: (1, 1, 3072)}
    return head + b"".join(rows.get(i, bytes(size)) for i in range(entries)) + \
        b"".join(struct.pack("<2BH", *pairs.get(i, (0, 0, 0))) + bytes(relation_size - 4) for i in range(relations))


def topology2():
    """Header 6, 20 channels of 22 bytes, 15 relationships of 27 bytes, the sizes of a Tesla P40. Its own channels stay, because its policies use them."""
    channels, relations = [bytes(22)] * 20, [bytes(27)] * 15
    def channel(i, kind, rail, voltage=12000000, slope=4096, offset=0, what=0, more=0, selector=0):
        channels[i] = struct.pack("<2B2Ii2I", kind | selector << 4, rail, voltage, slope, offset, what, more)
    def relation(i, kind, channel_index, *dwords, last=0):
        relations[i] = struct.pack("<2B6iB", kind, channel_index, *(dwords + (0,) * 6)[:6], last)
    for i, kind, rail, what in ((0, 2, 245, 0x0200), (1, 2, 246, 0x0707), (3, 1, 255, 0), (4, 2, 250, 0x0201), (5, 1, 241, 0x0200), (6, 1, 241, 0x0100), (7, 2, 241, 0x0605),
                                (8, 1, 250, 0x0300), (10, 1, 1, 5), (11, 1, 1, 6)):
        channel(i, kind, rail, what=what)
    channel(2, 3, 254, 3300000, offset=1152)
    channel(9, 3, 252, 5000000, offset=2500, selector=1)
    channel(12, 4, 253, what=31455 << 8 | 0xa, more=40000 << 8 | 0xf)
    channel(13, 6, 11, 0x344)
    channel(14, 1, 249, slope=4064, offset=-100, what=0x0100, selector=1)
    channel(15, 2, 248, 1550000, 6144, 58, 0x0b08)
    channel(16, 2, 10, 1000000, 5461, 217, 0x0b09)
    channel(17, 5, 3, 1350000, 4049, -77, 0x0200)
    channel(18, 2, 2, 1200000, 8192, -750, 0x0808, selector=1)
    for i, other, weight in ((0, 3, 4096), (1, 5, 4096), (2, 6, 4096), (5, 1, -4096), (6, 0, 4096), (7, 6, 14336), (8, 5, -2048)):
        relation(i, 1, other, weight)
    relation(9, 2, 14, 6 | 4 << 8 | 7 << 16 | 8 << 24)
    relation(10, 3, 17, 5 | 1 << 8)
    relation(11, 4, 6, 1000, -2000, 3000, -4000, 5000, -6000, last=5)
    return bytes((0x20, 6, 22, 20, 27, 15)) + b"".join(channels) + b"".join(relations)


def place(image, head, table, spare, fits=lambda b, at: True):
    """Puts the table where the one with this head is. Byte `spare` of a row that is not used takes the difference, so that the sum of the image stays."""
    at = image.find(head)
    while at >= 0 and not fits(image, at):
        at = image.find(head, at + 1)
    if at < 0:
        raise SystemExit("this image has no such table")
    table = bytearray(table(image, at))
    i = spare(table)
    table[i] = sum(image[at:at + len(table)]) - sum(table) & 0xff
    image[at:at + len(table)] = table
    print(hex(at), len(table), "bytes")


def main(name, image, out):
    b = bytearray(open(image, "rb").read())
    policy = lambda t: t[1] + 7 * t[2] - 1
    if name == "policy3":
        place(b, bytes((0x30, 37, 46, 20)), lambda b, at: version3(), policy)
    elif name == "policy2":
        place(b, bytes((0x20, 31)), lambda b, at: version2(b[at + 3], b[at + 2], b[at + 8], b[at + 7]), policy,
              lambda b, at: b[at + 2] in (34, 35, 41) and b[at + 7] in (4, 10) and b[at + 8] < 32)
    else:
        place(b, bytes((0x20, 6, 22, 20, 27, 15)), lambda b, at: topology2(), lambda t: 6 + 20 * 22 - 1)
    open(out, "wb").write(b)


if __name__ == "__main__":
    main(*sys.argv[1:])
