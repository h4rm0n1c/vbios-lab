"""Memory switch register words of a GDDR5 / GDDR5X board (Maxwell, Pascal) from its VBIOS, for one memory clock and one
strap value given by the user.

    vbios-lab memprog FILE --strap N --mhz M [--json OUT]

Each row is a register, the bits the rule sets (`mask`) and their value. A row is an offline derivation. It is not a
capture, and it is not proof that the words are safe on a board: stock writes them in an order, with memory training
and with registers whose other bits come from the hardware. `not_derived` lists what the rows leave out. The rules
and the captures they were compared with are in docs/memprog.md. The file does not hold the strap; `strap_register`
names where stock reads it."""
import json, sys
import container, decode, inventory, memclock, memory
from container import u32
from evidence import section

# stock _nv006018rm: which strap getter the VBIOS object gets, by chip
STRAP = {"GM": (0x101000, 2, 0xf), "GP": (0x10ebb0, 0, 0x1f)}
FAMILIES = ("GM107", "GM108", "GM200", "GM204", "GM206", "GP102", "GP104", "GP106", "GP107", "GP108")
TIMING = ((0, 0x290), (1, 0x294), (2, 0x298), (3, 0x29c), (4, 0x2a0), (5, 0x2a4), (6, 0x2a8), (7, 0x2ac), (8, 0x2cc),
          (9, 0x2e8), (10, 0x248))
REFMPLL, DRAMPLL = 0x0c, 0x04          # ids in the PLL info table
ALL = 0xffffffff


class Refused(ValueError):
    pass


# ---------------------------------------------------------------- PLLs

def limits(pll, ident):
    e = next((e for e in pll.get("entries", []) if e["id"] == ident and e.get("record_status") == "decoded"), None)
    if e is None:
        raise Refused("no PLL info entry 0x%02x" % ident)
    r = {k: v * 1000 if k.endswith("_mhz") else v for k, v in e["record"].items()}
    r["ref"] = e["reference_min_mhz"] * 1000
    if not r["ref"]:
        raise Refused("PLL info entry 0x%02x has no reference clock" % ident)
    return r

def joint(t, R, D, feed_max=600000):
    """Integer search of the reference PLL (R) and the DRAM PLL (D), kHz: (M, N, P), (M, N). The first smallest error
    wins; P from high to low, the others from low to high (stock _nv019852rm)."""
    top = max(D["vco_max_mhz"], t + t // 50)
    ref, best, res = R["ref"], None, None
    for pr in range(R["p_max"], max(R["p_min"], 1) - 1, -1):
        for mr in range(max(R["m_min"], 1), R["m_max"] + 1):
            if ref // mr < R["input_min_mhz"]: break
            if ref // mr > R["input_max_mhz"]: continue
            for nr in range(R["n_min"], R["n_max"] + 1):
                vco = ref * nr // mr; feed = vco // pr
                if feed > feed_max: break
                if not R["vco_min_mhz"] <= vco <= R["vco_max_mhz"]: continue
                for md in range(max(D["m_min"], 1), D["m_max"] + 1):
                    if feed // md < D["input_min_mhz"]: break
                    if feed // md > D["input_max_mhz"]: continue
                    for nd in range(t * md // feed, (t * md + feed - 1) // feed + 1):
                        f = nd * feed // md
                        if not (D["n_min"] <= nd <= D["n_max"] and D["vco_min_mhz"] <= f <= top): continue
                        err = abs(f - t)
                        if best is None or err < best: best, res = err, ((mr, nr, pr), (md, nd))
                        if not err: return res
    if res is None:
        raise Refused("no PLL setting for %d kHz inside the limits" % t)
    return res

def fractional(t, R, first):
    """Reference PLL with sigma-delta: f = ref * (N + 0.5 + SDM / 8192) / (M * P): (M, N, P, SDM). `first`: take the first
    result within t / 218 (the DRAM PLL path); else the best (stock _nv019859rm)."""
    ref, tp = R["ref"], t + t // 50
    top = max(R["vco_max_mhz"], tp, 2 * R["vco_min_mhz"])
    clamp = lambda x: max(R["p_min"], min(R["p_max"], x))
    best, res = None, None
    for p in range(clamp((top + tp - 1) // tp), max(clamp(R["vco_min_mhz"] // tp), 1) - 1, -1):
        for m in range(max(R["m_min"], 1), R["m_max"] + 1):
            if ref // m < R["input_min_mhz"]: break
            if ref // m > R["input_max_mhz"]: continue
            n = (t * p * m - ref // 2) // ref
            if not R["n_min"] <= n <= R["n_max"]: continue
            sdm = ((t * p * m << 13) + ref // 2) // ref - (n << 13) - 0x1000
            f = ((n << 13) + sdm + 0x1000) * ref // (m << 13)
            if not R["vco_min_mhz"] <= f <= top: continue
            err = abs((f + p // 2) // p - t)
            if best is None or err < best: best, res = err, (m, n, p, sdm)
            if not err or (first and t // err > 218): return res
    if res is None:
        raise Refused("no reference PLL setting for %d kHz inside the limits" % t)
    return res

def spread(m, n, sdm, amount, down, ref):
    """(0x132030 low half, 0x132034) for a spread of `amount` x 0.01 %."""
    dev = ((n << 13) + 0x1000 + sdm) * amount // 10000
    hi, lo = sdm if down else sdm + dev, sdm - dev
    x = (hi - lo) * m; k = x * 66
    if not x: low, step = 1, 0                # an amount of 0 or a very small one: stock 0x23558f, 0x2355d1
    elif ref >= k: low, step = 1, (k // 2 + ref) // k - 1
    else:
        k = (ref // 2 + x * 132) // ref
        low, step = (k, 1) if k & 1 else (k // 2, 0)
    return (step << 12) & 0xf000 | low & 0xfff, (lo & 0xffff) << 16 | hi & 0xffff

def pll_rows(pll, entry, mhz, exact=False):
    """`exact`: GP107 and GP108 (stock _nv019854rm) set the reference PLL to the target divided by the DRAM PLL's factor. The
    others (_nv019853rm) set it to the output that the search found without sigma-delta. They also take the nearest N."""
    R, D, t = limits(pll, REFMPLL), limits(pll, DRAMPLL), mhz * 1000
    if not entry[8] >> 6 & 1:
        raise Refused("integer-only reference PLL (memory map byte 8 bit 6 = 0): stock takes a path that was not checked")
    rows, dram = [], t > R["vco_max_mhz"]
    if dram:
        if t < D["vco_min_mhz"]:
            raise Refused("%d MHz is between the reference PLL maximum and the DRAM PLL minimum: stock's doubled path was "
                          "never seen in a capture" % mhz)
        (mr, nr, pr), (md, nd) = joint(t, R, D)
        feed = t * md // nd if exact else R["ref"] * nr // (mr * pr)
        rows.append((0x132004, 0x103fffff, 0x10000 | nd << 8 | md, "DRAM PLL M, N, P", "memprog-pll"))
    else:
        feed = t
    m, n, p, sdm = fractional(feed, R, dram)
    if exact and sdm > 0x1000 and n < R["n_max"]:   # stock _nv021119rm: the same factor with the nearest N
        n, sdm = n + 1, sdm - 0x2000
    low, ends = (0, 0)
    if entry[17] & 1:
        low, ends = spread(m, n, sdm, entry[18], entry[17] >> 1 & 1, R["ref"])
    rows = [(0x132024, ALL, p << 16 | n << 8 | m, "reference PLL M, N, P", "memprog-pll"),
            (0x132030, ALL, (sdm & 0xffff) << 16 | low, "reference PLL SDM and spread step", "memprog-pll"),
            (0x132034, ALL, ends, "reference PLL spread limits", "memprog-pll")] + rows
    if p > 0x3f:
        raise Refused("reference PLL divider %d does not fit the 6-bit field of 0x132024" % p)
    out = R["ref"] * ((n << 13) + sdm + 0x1000) // (m * p << 13)
    return rows, {"path": "DRAM PLL" if dram else "reference PLL", "reference_khz": out,
                  "memory_khz": out * nd // md if dram else out}


# ---------------------------------------------------------------- timing table, mode registers

def timing_rows(d, strap, info3, x5, limit=None, mhz=0, fast=0, pascal=False, gm10x=False):
    w = [u32(d, 4 * i) for i in range(11)]
    rows = [(o, ALL, w[i], "timing table dword %d" % i, "memprog-timing") for i, o in TIMING]
    if limit and 500 < mhz <= limit:    # stock _nv044293rm calls _nv044290rm (GM107, GM108) or _nv044291rm (GM20x, GP10x)
        rows[3] = (0x29c, ALL, w[3] & 0xffffff | (0x22000000 if gm10x else 0), "timing table dword 3, but bits 31:24 are %s "
                   "above 500 MHz up to the clock limit %d MHz of the memory information entry" % ("0x22" if gm10x else "0", limit), "memprog-top-byte")
    cl, wl, wr = w[1] & 0x7f, w[1] >> 7 & 0x7f, w[2] >> 16 & 0x7f
    rows += [(0x300, 0xfff, wl & 7 | (cl - 5) << 3 & 0x78 | ((wr - 20) // 2 if x5 and wr > 19 else wr - 4) << 8 & 0xf00, "MR0 from CL %d, WL %d, WR %d" % (cl, wl, wr), "memprog-mode"),
             (0x354, 3, (cl > 20) | (wr > 19) << 1, "MR8 from CL, WR", "memprog-mode"),
             (0x344, 0xff0, strap[6] << 4, "MR6 from strap byte 6", "memprog-mode"),
             (0xd40, 0x20, (strap[8] >> 6 & 1) << 5, "strap byte 8 bit 6", "memprog-flag")]
    if len(d) > 47:                 # stock _nv000298rm: bits 7:6 if bits 2:0 of byte 3 of the memory information entry are 2, else 5:4
        lo = (d[46] & 3) << 2 | d[47] & 3
        hi = None if info3 is None else d[46] >> 6 if info3 & 7 == 2 else d[46] >> 4 & 3
        rows.append((0x330, 0xf, lo, "MR1 bits 3:0 from timing bytes 46, 47; bits 5:4 need a Memory Information Table", "memprog-mode")
                    if hi is None else
                    (0x330, 0x3f, hi << 4 | lo, "MR1 bits 5:0 from timing bytes 46, 47 and information entry byte 3", "memprog-mode"))
    if limit is not None:           # stock _nv000180rm keeps the word, _nv020814rm compares it with the target clock
        rows.append((0x338, 0xc00, 0xc00 if 0 < limit < mhz else 0,
                     "clock limit %s of the memory information entry" % ("%d MHz" % limit if limit else "0 (none)"), "memprog-limit"))
    if pascal:                      # stock _nv044294rm
        rows += [(o, ALL, u32(d, i), "timing table dword %d" % (i >> 2), "memprog-x5") for o, i in ((0x390, 0x34), (0x394, 0x38), (0x508, 0x3c), (0x2f4, 0x40)) if i + 4 <= len(d)]
    if x5:                          # stock _nv044294rm: three fields have fixed values for each mode, and more words of the entry are written
        fix = {0x2a0: (0xf8000000, 13 << 27 if fast else 26 << 27), 0x2a8: (0xc0008000, 1 << 30 if fast else 1 << 15)}
        rows = [(o, m, v & ~fix[o][0] | fix[o][1], w + ", with fixed bits of the mode", k) if o in fix else (o, m, v, w, k) for o, m, v, w, k in rows]
        rows += [(0x340, 0xfc0, w[0] >> 17 << 6, "MR4 from timing dword 0 bits 22:17", "memprog-x5")]
    return rows

# ---------------------------------------------------------------- control registers

# Bits of the Memory Clock Table row (B: base entry, S: strap entry) and of its Memory Tweak entry (T), and the register bits
# that stock makes of them. Found by changing each table bit in stock's own memory and building the switch again
# (docs/memprog.md). Stock sets a use flag per field when the board has a row that uses it (_nv045883rm); without the flag
# the register keeps its value. `gate`: "set" = a used row has the field above 0, None = no flag, "EDC" = the board has the flag of
# BIT 'i' +0x25 bit 6, "differ" = the used rows do not all have the same bits 7:4 of this byte. Read from stock's flags after each table bit was set in no row, one row and
# all rows.
_V = lambda v: v
_LOW = lambda *bits: lambda v: sum(1 << b for i, b in enumerate(bits) if i != v)      # all bits 1, but the one of this value 0
CONTROL = (
    # part, byte, bit, width, gate, chips, ((register, mask, value of the field -> register bits), ...)
    ("B", 8, 0, 1, "set", "MPX", ((0x200, 1 << 11, lambda v: v << 11),)),
    ("B", 0x11, 4, 1, None, "PX", ((0xd34, 1 << 27, lambda v: v << 27), (0x1f34, 1 << 16, lambda v: (v ^ 1) << 16))),
    ("B", 0x11, 5, 1, None, "PX", ((0xd34, 1 << 31, lambda v: v << 31), (0x1f38, 1 << 16, lambda v: (v ^ 1) << 16))),
    ("B", 0x11, 6, 1, None, "PX", ((0x338, 1 << 8, lambda v: v << 8),)),
    ("B", 0x11, 7, 1, None, "P", ((0x978, 1 << 7, lambda v: v << 7),)),
    ("S", 1, 0, 1, "set", "MPX", ((0x614, 1 << 8, lambda v: v << 8),)),
    ("S", 1, 1, 1, "set", "MPX", ((0x610, 1 << 8, lambda v: v << 8),)),
    ("S", 1, 2, 1, None, "MPX", ((0x808, 1 << 21, lambda v: (v ^ 1) << 21),)),
    ("S", 1, 2, 1, "set", "M", ((0x808, 1 << 29, lambda v: (v ^ 1) << 29),)),
    ("S", 1, 3, 1, "set", "MPX", ((0x200, 1 << 12, lambda v: (v ^ 1) << 12),)),
    ("S", 1, 5, 1, "set", "MPX", ((0x330, 1 << 7, lambda v: (v ^ 1) << 7),)),
    ("S", 1, 6, 1, "set", "MPX", ((0x348, 1 << 3, lambda v: v << 3),)),
    ("S", 1, 7, 1, "set", "MPX", ((0x344, 1, _V),)),
    ("S", 2, 0, 2, "set", "MPX", ((0x604, 3 << 8, lambda v: v << 8),)),
    ("S", 2, 4, 1, "set", "MPX", ((0x348, 1 << 7, lambda v: v << 7),)),
    ("S", 2, 6, 1, None, "M", ((0x824, 1 << 13, lambda v: (v ^ 1) << 13),)),
    ("S", 2, 7, 1, None, "MPX", ((0x824, 3 << 24, lambda v: 3 * (v ^ 1) << 24),)),
    ("S", 3, 0, 4, "set", "MPX", ((0x870, ALL, lambda v: v * 0x11111111),)),
    ("S", 3, 4, 2, "differ", "MPX", ((0x1373ec, 3 << 16, lambda v: v << 16),)),
    ("S", 3, 4, 2, None, "MPX", ((0x824, 0x802a0, _LOW(9, 19, 7, 5)),)),
    ("S", 3, 6, 2, None, "MPX", ((0x824, 0x80000540, _LOW(10, 31, 8, 6)),)),
    ("S", 7, 1, 1, None, "MPX", tuple((r, 0x81020000, lambda v: 0x1000000 if v else 0x80020000) for r in (0x910, 0x914))),
    ("S", 7, 4, 1, None, "M", ((0x824, 1 << 14, lambda v: (v ^ 1) << 14),)),
    ("S", 7, 7, 1, None, "MPX", ((0x808, 5 << 23, lambda v: 5 * (v ^ 1) << 23),)),
    ("S", 7, 7, 1, None, "M", ((0x808, 1 << 28, lambda v: (v ^ 1) << 28),)),
    ("S", 8, 1, 1, None, "MPX", ((0x830, 1 << 14, lambda v: v << 14),)),
    ("S", 8, 2, 2, None, "MPX", ((0x830, 3 << 12, lambda v: v << 12),)),
    ("S", 8, 5, 1, "set", "MPX", ((0x200, 1 << 24, lambda v: v << 24),)),
    ("S", 8, 7, 1, None, "MPX", ((0x348, 1 << 8, lambda v: (v ^ 1) << 8),)),
    ("T", 0x2c, 0, 6, "set", "MPX", ((0x250, 0x3f0, lambda v: v << 4),)),
    ("T", 0x2f, 2, 6, "set", "MPX", tuple((r, 0x77000, lambda v: (v & 7) << 12 | v >> 3 << 16) for r in (0x610, 0x614))
                                     + ((0x100778, 0x77, lambda v: v & 7 | v >> 3 << 4),)),
    ("T", 0x30, 0, 3, "set", "MPX", tuple((r, 7 << 28, lambda v: v << 28) for r in (0x610, 0x614)) + ((0x100778, 0x700, lambda v: v << 8),)),
    ("T", 0x30, 3, 5, "set", "MPX", ((0x224, 0x1f0000, lambda v: v << 16),)),
    ("T", 0x32, 4, 3, None, "PX", ((0x1f30, 0xe00, lambda v: v << 9),)),
    ("B", 8, 7, 1, None, "X", ((0x348, 1 << 2, lambda v: v << 2),)),
    ("B", 0x11, 0, 1, None, "PX", ((0x13202c, 1 << 9, lambda v: v << 9),)),
    ("S", 1, 4, 1, "set", "MPX", ((0x100770, 1 << 2, lambda v: v << 2),)),
    ("T", 0x33, 0, 4, "EDC", "P", ((0x250, 0xf, _V),)),
    ("T", 0x33, 0, 2, "EDC", "P", ((0x33c, 3 << 7, lambda v: v << 7),)),
    ("T", 0x14, 4, 3, "EDC", "P", ((0x33c, 7 << 4, lambda v: (v + 1 & 7) << 4),)),
    ("S", 8, 0, 1, None, "MPX", ((0x82c, 1 << 20, lambda v: v << 20),)),
    ("S", 0x0a, 4, 2, "S2", "PX", ((0x100770, 3, _V),)),      # the flag is that of byte 2 bits 1:0
    ("S", 2, 0, 2, "set", "M", ((0x100770, 3, _V),)),
    ("T", 0x31, 0, 12, None, "M", ((0xec4, 0x41e0f07, lambda v: v & 7 | (v >> 3 & 15) << 8 | (v >> 7 & 15) << 17 | (v >> 11) << 26),)),
    ("T", 0x32, 4, 3, None, "M", ((0xec8, 7, _V),)),
    ("T", 0x32, 7, 1, None, "MPX", ((0xec8, 1 << 5, lambda v: v << 5),)),
    ("S", 0x0a, 6, 1, None, "X", ((0x348, 1 << 6, lambda v: v << 6),)),
    # GDDR5X only. Base byte 0x11 bit 7 is the fast mode (quad data rate)
    ("B", 0x11, 7, 1, None, "X", ((0x200, 0x80001, lambda v: 1 if v else 1 << 19), (0x354, 1 << 9, lambda v: v << 9), (0x590, 1 << 17, lambda v: v << 17),
                                  (0x82c, 1 << 15, lambda v: v << 15), (0x8d0, ALL, lambda v: 0xf000f if v else 0x330033))
                                 + tuple((r, 0xffff0000, lambda v: 0x33330000 if v else 0x55550000) for r in (0xb04, 0xb08, 0xb14, 0xb18))),
    ("S", 0x0a, 3, 1, None, "X", ((0x354, 1 << 5, lambda v: v << 5),)),
)

def _field(d, byte, lo, width):
    return int.from_bytes(d[byte:byte + 2], "little") >> lo & ((1 << width) - 1) if byte < len(d) else None

def control_rows(row, used, kind, dram=False, edc=True):
    """(rows, kept). `row` is (base entry, strap entry, tweak entry) of the clock, `used` the same for each used row of the
    table at this strap index, `dram` true above the reference PLL's range, `edc` the EDC flag of the board. rows: as timing_rows, for the register bits that come from the table. kept: the bits that stock
    leaves as they are on this board, because no row uses the field, the rows do not differ in it, or the board has no EDC."""
    acc, kept = {}, {}
    def put(to, reg, mask, value, why):
        m, v, w = to.get(reg, (0, 0, []))
        to[reg] = (m | mask, v | value, w + [why])
    for part, byte, lo, width, gate, chips, outs in CONTROL:
        k = "BST".index(part)
        v = _field(row[k], byte, lo, width)
        if v is None or kind not in chips: continue
        every = [_field(u[k], byte, lo, width) for u in used]
        on = {None: True, "set": any(every), "S2": any(u[1][2] & 3 for u in used), "EDC": edc,
              "differ": len({u[k][byte] >> 4 for u in used}) > 1}[gate]
        where = "%s byte 0x%02x bit%s" % ({"B": "base", "S": "strap", "T": "timing"}[part], byte, "s %d:%d" % (lo + width - 1, lo) if width > 1 else " %d" % lo)
        for reg, mask, fn in outs:
            put(acc if on else kept, reg, mask, fn(v) if on else 0, where)
    b, s, t = row
    put(acc, 0x24c, 0x7f << 24, max(_field(t, 0x2c, 6, 7), _field(t, 0x2b, 0, 5 if kind == "M" else 6)) << 24, "larger of timing word 0x2c bits 12:6 and byte 0x2b")
    put(*((acc, 0x808, 1 << 5, _field(s, 7, 7, 1) << 5) if _field(b, 8, 2, 2) else (kept, 0x808, 1 << 5, 0)), "strap byte 0x07 bit 7, if base byte 0x08 bits 3:2 are not 0")
    if dram and _field(s, 7, 2, 2) == 2:            # below that range, with the value 0, stock did not use this bit
        put(acc, 0x978, 1 << 8, _field(s, 7, 5, 1) << 8, "strap byte 0x07 bit 5")
    mode, delay = _field(s, 7, 2, 2), s[4]          # the kind of training: 2 = with data. 3 acts as 0, but without the delay
    for r in (0x698, 0x69c): put(acc, r, ALL, delay * 0x01010101 if mode == 0 else 0, "strap byte 0x04, if strap byte 0x07 bits 3:2 are 0")
    if delay or not dram: put(acc, 0x694, 0xff00ff00, delay * 0x01000100, "strap byte 0x04")      # with 0 and the DRAM PLL stock leaves the register as it is
    # bit 30 of 0x824 is set with the value 2; with another value it is 0 on a P40 and 1 on a GTX 1070, so it is not given
    fast = mode == 2
    for r, m, v in ((0x824, 0x74000000 if fast else 0x34000000, 0x74000000 if fast else 0),
                    (0x824, 3, 0 if fast else 3) if kind == "M" else (0x824, 2, 0 if fast and dram else 2),
                    (0x830, 1, int(not (fast and dram))),
                    (0x978, 0x4600f, 0x4000f if fast else 0xb if mode == 1 else 0x200f),
                    *(((0x978, 0x40, 0x40 if fast else 0),) if kind == "M" else ()),
                    *((r, 0x3c040000, 0x24040000 if fast else 0x18000000 if mode == 1 else 0x8000000) for r in (0x910, 0x914))):
        put(acc, r, m, v, "strap byte 0x07 bits 3:2")
    for r, byte, lo, slots in ((0x65c, 0x11, 2, 3), (0x8e0, 0x13, 0, 2)):
        # an index into a list of scripts. _nv045445rm gives the slots when the driver loads: the script of the present clock keeps the
        # slot in use (a card starts at the lowest clock, in slot 0), then the rows fill the free slots in the order of the clock.
        # _nv045446rm gives the slots of the second list in the order of the clock only
        v = _field(b, byte, lo, 2)
        if v is None: continue
        order = list(dict.fromkeys(_field(u[0], byte, lo, 2) for u in sorted(used, key=lambda u: int.from_bytes(u[0][2:4], "little") & 0x3fff)))
        if v in order[:slots] and max(order) < slots:
            put(acc, r, 0xff, order.index(v) * 0x11, "base byte 0x%02x bits %d:%d, slot of the memory script" % (byte, lo + 1, lo))
    put(acc, 0x800, 3 << 4, (_field(s, 3, 4, 2) ^ _field(s, 3, 6, 2)) << 4, "strap byte 0x03 bits 5:4 xor bits 7:6")
    rows = [(r, m, v, ", ".join(dict.fromkeys(w)), "memprog-control") for r, (m, v, w) in sorted(acc.items())]
    return rows, [(r, m, ", ".join(dict.fromkeys(w))) for r, (m, _, w) in sorted(kept.items())]


def voltage_rows(strap, used, gpio, pascal):
    """The two memory voltage lines: FBVDDQ (function 0x18, strap byte 2 bit 2) and FBVREF (0x2e, bit 3). A bit of 1 selects the
    "off" state of the line in the DCB GPIO table, 0 the "on" state. Stock leaves FBVDDQ alone if each used row has the same
    bit, and FBVREF if no row has the bit set (the use flags of _nv045883rm). Only Pascal copies the FBVDDQ bit to the setting
    that the switch uses (_nv044294rm). On Maxwell the setting stays 0, so stock selects "on" in each switch."""
    out = []
    for function, bit, name in ((0x18, 2, "FBVDDQ"), (0x2e, 3, "FBVREF")):
        every = {u[1][2] >> bit & 1 for u in used}
        if every == {0} or function == 0x18 and len(every) < 2: continue
        for g in gpio.get("entries") or []:
            if g["function"] != function: continue
            own = strap[2] >> bit & 1 if function == 0x2e or pascal else 0
            state = "off" if own else "on"
            out.append((0xd610 + 4 * g["pin"], 0x3000, (g[state + "_enable"] ^ 1) << 13 | g[state + "_data"] << 12,
                        "%s line, GPIO %d, from strap byte 0x02 bit %d: state %s%s" % (name, g["pin"], bit, state,
                        "" if function == 0x2e or pascal else " in each switch on Maxwell"), "memprog-gpio"))
    return out

def merged(rows):
    """One row per register: the same register can get bits from the timing rules and from the control rules."""
    out = {}
    for o, m, v, w, k in rows:
        m0, v0, w0, k0 = out.get(o, (0, 0, "", k))
        out[o] = (m0 | m, v0 | v & m, w0 + "; " + w if w0 else w, k0)
    return [(o, *x) for o, x in out.items()]

NOT_DERIVED = {
    "order, polls, training": "the sequence between the writes is not in the rows. extra_training (GDDR5; null = not known for GDDR5X): the first switch to such a row after a cold start trains "
                              "the link once more before the usual round, with a wait on each memory partition (strap byte 0x08 bit 4)",
    "control registers": "only the bits in `mask` come from the tables. The other bits keep the card's present value or belong to the sequence. Left out: "
                         "0x090, 0x210, 0x310, 0x314, 0x318 (the sequence; the same words in each captured script), 0x60c, 0x670; on GDDR5X also 0x17e298",
    "0x33c": "bits 8:4 are given for Pascal GDDR5. The others need the current value; the EDC part is BIT 'i' +0x25 bit 6",
    "PLL control": "0x132000, 0x132020, 0x132028, 0x13202c, 0x137320, 0x1373f0, 0x1373f4: bits of the current value",
    "voltage": "the lines of FBVDDQ and FBVREF are given. The level in volts is not in the file"}

def tables(path, strap, mhz):
    """The rows of the tables that one switch uses, after each refusal. Also used by memorder."""
    if type(mhz) is not int or type(strap) is not int:
        raise Refused("strap and mhz must be whole numbers")
    with open(path, "rb") as f:
        b = f.read(inventory.MAX_FILE + 1)
    r = inventory.describe_bytes(b, path)
    if not r.get("nvidia"):
        raise Refused("not an NVIDIA VBIOS image")
    fam, dec = r["inferred"]["family"], r["decoded"]
    if fam not in FAMILIES:
        raise Refused("family %s: the rules were read and compared for Maxwell and Pascal GDDR5 / GDDR5X only" % fam)
    if not 0 <= strap <= STRAP[fam[:2]][2]:
        raise Refused("strap %d: the strap field of this family holds 0 to %d" % (strap, STRAP[fam[:2]][2]))
    if mhz < 1:
        raise Refused("clock %d MHz" % mhz)
    mem = dec["memory"]
    sel = memory.select(mem, strap)
    g = sel["ramcfg_index"]
    if g is None:
        raise Refused("strap %d: %s" % (strap, sel["rule"]))
    types = sorted({e["stock_type_name"] or "nibble 0x%x" % e["type_nibble"] for e in sel["info_entries"]})
    if any(t not in ("GDDR5", "GDDR5X") for t in types):
        raise Refused("memory type %s: only GDDR5 / GDDR5X rules" % "/".join(types))
    clock, tweak = mem.get("clock", {}), mem.get("tweak", {})
    if (clock.get("status"), clock.get("version"), tweak.get("status"), tweak.get("version")) != ("decoded", 0x11, "decoded", 0x20):
        raise Refused("needs a decoded Memory Clock Table 0x11 and Memory Tweak Table 0x20")
    base, info3, limit = r["prefix_bytes"], None, None
    if sel["info_entries"]:
        k = min(sel["info_entries"], key=lambda e: (e["slot"], e["index"]))["index"]
        ih = mem["info"]["header"]
        i = base + mem["info"]["rel"] + ih["header_size"] + k * ih["entry_size"]
        info3 = b[i + 3]
        if ih["entry_size"] >= 7: limit = (b[i + 5] | b[i + 6] << 8) & 0x1fff
    ch, th = clock["header"], tweak["header"]
    if ch["base_entry_size"] < 19 or ch["strap_entry_size"] < 9 or g >= ch["strap_entry_count"]:
        raise Refused("Memory Clock Table entries are too short for the rules, or strap index %d is outside them" % g)
    e, above = memclock.choose(clock, mhz, g) or (None, False)
    if e is None or e["straps"][g]["timing_index"] == 0xff:
        raise Refused("no Memory Clock Table entry with timings for %d MHz and strap index %d" % (mhz, g))
    def parts(x):
        """(base entry, strap entry, tweak entry) of one row of the clock table at this strap index."""
        a = base + clock["rel"] + ch["header_size"] + x["index"] * (ch["base_entry_size"] + ch["strap_entry_count"] * ch["strap_entry_size"])
        s = a + ch["base_entry_size"] + g * ch["strap_entry_size"]
        q = base + tweak["rel"] + th["header_size"] + b[s] * (th["base_entry_size"] + th["extended_entry_size"] * th["extended_entry_count"])
        return b[a:a + ch["base_entry_size"]], b[s:s + ch["strap_entry_size"]], b[q:q + th["base_entry_size"]]
    entry, sub, times = parts(e)
    if sub[0] >= len(tweak["entries"]):
        raise Refused("timing index %d is not in the Memory Tweak Table" % sub[0])
    # Some boards have an empty timing entry. _nv045776rm stops the switch when the row has no CL but another row of the strap has one
    if not times[4] & 0x7f:
        raise Refused("timing entry %d, for %d MHz on strap index %d, is empty (CL 0): stock refuses this switch" % (sub[0], mhz, g))
    token = next((k for k in r["bit"]["tokens"] if k["id"] == "i"), None)
    edc = token is not None and token["size"] > 0x25 and bool(b[base + token["rel"] + 0x25] & 0x40)
    return dict(bytes=b, image=r, edc=edc, family=fam, decoded=dec, memory=mem, types=types, clock=clock, base=base, info3=info3, limit=limit,
                ramcfg_index=g, entry=e, above=above, parts=parts, row=(entry, sub, times),
                # stock sorts the rows by clock (_nv045883rm) before it uses them; rows of the same clock keep their order
                used=[parts(x) for x in sorted(clock["entries"], key=lambda x: x["max_mhz"]) if not x["unused"] and x["straps"][g]["timing_index"] < len(tweak["entries"])],
                info_index=None if not sel["info_entries"] else min(sel["info_entries"], key=lambda e: (e["slot"], e["index"]))["index"],
                info_entries=sel["info_entries"])

def build(path, strap, mhz):
    t = tables(path, strap, mhz)
    b, fam, dec, types, base, info3, limit = (t[k] for k in ("bytes", "family", "decoded", "types", "base", "info3", "limit"))
    g, e, above, used, (entry, sub, times) = (t[k] for k in ("ramcfg_index", "entry", "above", "used", "row"))
    fb = 0x10f000 if fam.startswith("GM") else 0x9a0000
    ptr = dec["bit"].get("C", {}).get("fields", {}).get("pll_info_ptr")
    if not ptr:
        raise Refused("no PLL info pointer in BIT 'C'")
    rows, freq = pll_rows(decode.pll_table(b, base, container.expansion(b, base), ptr), entry, mhz, fam in ("GP107", "GP108"))
    control, kept = control_rows((entry, sub, times), used, "M" if fam.startswith("GM") else "X" if "GDDR5X" in types else "P", freq["path"] == "DRAM PLL", t["edc"])
    def full(o): return o if o > 0xffff else 0x9a0000 + o if o > 0xfff else fb + o
    timing = timing_rows(times, sub, info3, "GDDR5X" in types, limit, mhz, entry[17] >> 7, fam.startswith("GP"), fam in ("GM107", "GM108"))
    if not any(u[1][6] for u in used):              # the use flag of strap byte 6
        timing = [x for x in timing if x[0] != 0x344]
        kept.append((0x344, 0xff0, "strap byte 0x06"))
    rows = [(full(o), m, v & m, w, k) for o, m, v, w, k in merged(timing + control)] + rows + voltage_rows(sub, used, dec.get("gpio") or {}, fam.startswith("GP"))
    reg, sh, mask = STRAP[fam[:2]]
    return section("decoded", sorted({k for *_, k in rows} | {"memprog-strap"}), evidence_class="offline derivation; not run on hardware",
                   family=fam, strap=strap, ramcfg_index=g, memory_types=types, mhz=mhz,
                   range_mhz=[e["min_mhz"], e["max_mhz"]], above_table=above, timing_index=sub[0], frequency=freq,
                   strap_register={"address": "0x%06x" % reg, "shift": sh, "mask": "0x%x" % mask},
                   extra_training=None if "GDDR5X" in types else bool(sub[8] >> 4 & 1),
                   registers=[{"address": "0x%06x" % o, "mask": "0x%08x" % m, "value": "0x%08x" % v, "from": w} for o, m, v, w, _ in rows],
                   kept=[{"address": "0x%06x" % full(o), "mask": "0x%08x" % m, "field": w} for o, m, w in kept], not_derived=NOT_DERIVED)

def main(argv=None):
    pos, opts, it = [], {}, iter(sys.argv[1:] if argv is None else argv)
    for a in it:
        if a in ("--json", "--strap", "--mhz"): opts[a] = next(it, None)
        else: pos.append(a)
    if len(pos) != 1 or None in opts.values() or not {"--strap", "--mhz"} <= opts.keys():
        print(__doc__); return 2
    try:
        p = build(pos[0], int(opts["--strap"], 0), int(opts["--mhz"], 0))
    except Refused as x:
        print("refused: %s" % x); return 1
    print("%s, strap %d (index %d), %d MHz, %s: %s, %d kHz" % (p["family"], p["strap"], p["ramcfg_index"], p["mhz"],
          "/".join(p["memory_types"]), p["frequency"]["path"], p["frequency"]["memory_khz"]))
    print(p["evidence_class"])
    for x in p["registers"]: print("  %(address)s & %(mask)s = %(value)s  %(from)s" % x)
    for k, v in p["not_derived"].items(): print("  not derived: %s: %s" % (k, v))
    if "--json" in opts:
        with open(opts["--json"], "w") as f: json.dump(p, f, indent=1, sort_keys=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
