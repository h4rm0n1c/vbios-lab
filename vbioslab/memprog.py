"""Memory switch register words of a GDDR5 / GDDR5X board (Maxwell, Pascal) from its VBIOS, for one memory clock and one
strap value given by the user.

    vbios-lab memprog FILE --strap N --mhz M [--json OUT]

Each row is a register, the bits the rule sets (`mask`) and their value. A row is an offline derivation. It is not a
capture, and it is not proof that the words are safe on a board: stock writes them in an order, with memory training
and with registers whose other bits come from the hardware. `not_derived` lists what the rows leave out. The rules
and the captures they were compared with are in docs/memprog.md. The file does not hold the strap; `strap_register`
names where stock reads it."""
import json, sys
import container, decode, inventory, memory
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
    r["ref"] = (e["raw_9"][2] | (e.get("raw_10_13") or e["raw_10"])[2] % 256 << 8) * 1000      # reference clock, u16 at +9, MHz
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

def pll_rows(pll, entry, mhz):
    R, D, t = limits(pll, REFMPLL), limits(pll, DRAMPLL), mhz * 1000
    if not entry[8] >> 6 & 1:
        raise Refused("integer-only reference PLL (memory map byte 8 bit 6 = 0): stock takes a path that was not checked")
    rows, dram = [], t > R["vco_max_mhz"]
    if dram:
        if t < D["vco_min_mhz"]:
            raise Refused("%d MHz is between the reference PLL maximum and the DRAM PLL minimum: stock's doubled path was "
                          "never seen in a capture" % mhz)
        (mr, nr, pr), (md, nd) = joint(t, R, D)
        feed = R["ref"] * nr // (mr * pr)
        rows.append((0x132004, 0x103fffff, 0x10000 | nd << 8 | md, "DRAM PLL M, N, P", "memprog-pll"))
    else:
        feed = t
    m, n, p, sdm = fractional(feed, R, dram)
    low, ends = (0, 0)
    if entry[17] & 1:
        low, ends = spread(m, n, sdm, entry[18], entry[17] >> 1 & 1, R["ref"])
    rows = [(0x132024, ALL, p << 16 | n << 8 | m, "reference PLL M, N, P", "memprog-pll"),
            (0x132030, ALL, sdm << 16 | low, "reference PLL SDM and spread step", "memprog-pll"),
            (0x132034, ALL, ends, "reference PLL spread limits", "memprog-pll")] + rows
    if p > 0x3f:
        raise Refused("reference PLL divider %d does not fit the 6-bit field of 0x132024" % p)
    out = R["ref"] * ((n << 13) + sdm + 0x1000) // (m * p << 13)
    return rows, {"path": "DRAM PLL" if dram else "reference PLL", "reference_khz": out,
                  "memory_khz": out * nd // md if dram else out}


# ---------------------------------------------------------------- timing table, mode registers

def timing_rows(d, strap, info3, x5, limit=None, mhz=0):
    w = [u32(d, 4 * i) for i in range(11)]
    rows = [(o, ALL, w[i], "timing table dword %d" % i, "memprog-timing") for i, o in TIMING]
    cl, wl, wr = w[1] & 0x7f, w[1] >> 7 & 0x7f, w[2] >> 16 & 0x7f
    rows += [(0x300, 0xfff, wl & 7 | (cl - 5) << 3 & 0x78 | (wr - 4) << 8 & 0xf00, "MR0 from CL %d, WL %d, WR %d" % (cl, wl, wr), "memprog-mode"),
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
    if x5:                          # a GTX 1080 Ti script at 5505 MHz differs from the GDDR5 rules in these bits only
        rows = [(o, m & ~(1 << 28), v, w, k) if o == 0x2a0 else (o, m, v, w, k) for o, m, v, w, k in rows if o != 0x300]
    return rows


NOT_DERIVED = {
    "GDDR5X": "MR0 and bit 28 of 0x2a0 are left out: the GDDR5 rules do not give the words of a GTX 1080 Ti at 5505 MHz",
    "order, polls, training": "the sequence between the writes is not in the rows",
    "control registers": "0x200, 0x338 (except bits 11:10), 0x348, 0x604, 0x60c, 0x65c, 0x698, 0x69c, 0x800, 0x808, 0x824, 0x82c, 0x830, 0x910, 0x914, "
                         "0x978: stock changes bits of the current register value",
    "0x33c": "stock also needs the current value; the EDC part is BIT 'i' +0x25 bit 6",
    "PLL control": "0x132000, 0x132020, 0x132028, 0x13202c, 0x137320, 0x1373ec, 0x1373f0, 0x1373f4: bits of the current value",
    "voltage": "FBVDD / VREF GPIO steps"}

def build(path, strap, mhz):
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
    # the first entry that reaches the clock, as stock _nv045096rm; 51 GM107 images have two entries for 0..162 MHz
    e = next((e for e in clock["entries"] if not e["unused"] and e["min_mhz"] <= mhz <= e["max_mhz"]
              and e["straps"][g]["timing_index"] != 0xff), None)
    if e is None:
        raise Refused("no Memory Clock Table entry holds %d MHz for strap index %d" % (mhz, g))
    a = base + clock["rel"] + ch["header_size"] + e["index"] * (ch["base_entry_size"] + ch["strap_entry_count"] * ch["strap_entry_size"])
    entry = b[a:a + ch["base_entry_size"]]
    s = a + ch["base_entry_size"] + g * ch["strap_entry_size"]
    sub = b[s:s + ch["strap_entry_size"]]
    if sub[0] >= len(tweak["entries"]):
        raise Refused("timing index %d is not in the Memory Tweak Table" % sub[0])
    q = base + tweak["rel"] + th["header_size"] + sub[0] * (th["base_entry_size"] + th["extended_entry_size"] * th["extended_entry_count"])
    fb = 0x10f000 if fam.startswith("GM") else 0x9a0000
    ptr = dec["bit"].get("C", {}).get("fields", {}).get("pll_info_ptr")
    if not ptr:
        raise Refused("no PLL info pointer in BIT 'C'")
    rows, freq = pll_rows(decode.pll_table(b, base, container.expansion(b, base), ptr), entry, mhz)
    rows = [(fb + o, m, v & m, w, k) for o, m, v, w, k in timing_rows(b[q:q + th["base_entry_size"]], sub, info3, "GDDR5X" in types, limit, mhz)] + rows
    reg, sh, mask = STRAP[fam[:2]]
    return section("decoded", sorted({k for *_, k in rows} | {"memprog-strap"}), evidence_class="offline derivation; not run on hardware",
                   family=fam, strap=strap, ramcfg_index=g, memory_types=types, mhz=mhz,
                   range_mhz=[e["min_mhz"], e["max_mhz"]], timing_index=sub[0], frequency=freq,
                   strap_register={"address": "0x%06x" % reg, "shift": sh, "mask": "0x%x" % mask},
                   registers=[{"address": "0x%06x" % o, "mask": "0x%08x" % m, "value": "0x%08x" % v, "from": w} for o, m, v, w, _ in rows],
                   not_derived=NOT_DERIVED)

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
