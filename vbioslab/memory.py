"""Memory configuration of NVIDIA VBIOS images (Fermi to Volta): BIT 'M' token versions 1 and 2, the Memory
Information Table (nouveau M0203), the strap translation table, the Memory Clock Table (nouveau rammap / ramcfg,
BIT 'P' +0x04), the Memory Tweak Table (nouveau timing, BIT 'P' +0x08), the training tables (nouveau M0205, M0209)
and the memory partition table header (BIT 'M' +0x0d).

Every table decoder takes the file bytes and the table's file offset and returns a section (evidence.py). Reads are
bounded by the declared header and the file; fields without an established meaning stay raw [offset, width, value].

Strap semantics. A board selects one configuration with a hardware strap (nouveau: register 0x101000 bits 5:2).
A file cannot show the strap. `configurations()` lists every configuration the file carries, indexed by strap;
`select()` shows the configuration for a strap value that the caller gives. Nothing here calls a configuration
"selected" without that value.
"""
import hashlib
from container import u8, u16, u32, resolve
from evidence import section, unsupported
from bit import fields, expand, split

def _in(b, a, n):
    return 0 <= a and a + n <= len(b)

def _h(x):
    return hashlib.sha256(bytes(x)).hexdigest()[:16]

# ---------------------------------------------------------------- BIT 'M' token

M1_NAMES = {0: "memory_reset_table_ptr", 2: "strap_data_count", 3: "strap_xlat_table_ptr", 5: "data_vref_on_ptr",
            7: "data_dqs_on_ptr", 9: "data_dlcell_on_ptr", 11: "data_dlcell_off_ptr"}

def token(ver, d):
    """BIT 'M' version 1 or 2 with every pointer the public sources name. Version 1: stock _nv037435rm formats by
    size (<= 4: 1w, 5..8: 1w1b1w, 9..12: 1w1b3w, >= 13: 1w1b5w); names of the NVIDIA BIT document. Version 2: the
    stock positions of bit.tok_M, and +5 / +9 (dwords) as nouveau's M0205 / M0209 pointers, +13 as the memory
    partition information table pointer (16 bits for 15..28-byte tokens, 32 bits from 29 bytes, as stock reads)."""
    if ver == 1:
        if len(d) < 2:
            return unsupported(["bit-M-v1"], "version 1 token shorter than 2 bytes", version=ver)
        fmt = "1w1b5w" if len(d) >= 13 else "1w1b3w" if len(d) >= 9 else "1w1b1w" if len(d) >= 5 else "1w"
        f, rest = split(fields(d, expand(fmt)), M1_NAMES)
        return section("decoded", ["bit-M-v1"], version=ver, size=len(d), fields=f, unknown=rest)
    if ver == 2:
        if len(d) < 13:
            return unsupported(["bit-M"], "version 2 token of %d bytes (stock needs 13 or more)" % len(d), version=ver)
        fmt = "1b2w6d" if len(d) >= 29 else "1b2w2d1w" if len(d) >= 15 else "1b2w2d"
        names = {0: "strap_data_count", 1: "strap_xlat_table_ptr", 3: "mem_info_table_ptr", 5: "train_table_ptr",
                 9: "train_pattern_table_ptr", 13: "partition_table_ptr"}
        f, rest = split(fields(d, expand(fmt)), names)
        return section("decoded", ["bit-M", "bit-M-public"], version=ver, size=len(d), fields=f, unknown=rest)
    return unsupported(["bit-M"], "data version %d (version 3 needs 33 bytes in stock; layout not derived)" % ver,
                       version=ver)

# ---------------------------------------------------------------- strap translation table

def strap_xlat(b, a, count):
    """Bytes 0..15 of the strap translation table: the index for each 4-bit strap value (nouveau
    nvbios_ramcfg_index reads xlat[strap]). The table has no header; 16 entries is nouveau's strap width."""
    if not _in(b, a, 1):
        return section("absent", ["mem-xlat"], reason="pointer outside the file")
    n = min(16, len(b) - a)
    out = section("decoded" if n == 16 else "truncated", ["mem-xlat"], index_by_strap=list(b[a:a + n]))
    if count is not None:
        out["above_count"] = [s for s, v in enumerate(out["index_by_strap"]) if v > count]
    return out

# ---------------------------------------------------------------- Memory Information Table (M0203)

TYPE_PUBLIC = {0x0: "DDR2", 0x1: "DDR3", 0x2: "GDDR3", 0x3: "GDDR5", 0x6: "HBM2", 0x8: "GDDR5X", 0x9: "GDDR6", 0xf: "skip"}
# stock _nv000180rm: type nibble -> NV2080_CTRL_FB_INFO_RAM_TYPE value (names: open-gpu-kernel-modules ctrl2080fb.h)
TYPE_STOCK = {0x0: (0x03, "SDDR2"), 0x1: (0x07, "SDDR3"), 0x2: (0x0b, None), 0x3: (0x08, "GDDR5"), 0x4: (0x0c, "SDDR4"),
              0x5: (0x0e, "HBM1"), 0x6: (0x0f, "HBM2"), 0x7: (0x0d, "LPDDR4"), 0x8: (0x10, "GDDR5X"),
              0x9: (0x11, "GDDR6"), 0xa: (0x12, "GDDR6X"), 0xb: (0x16, "HBM4"), 0xc: (0x14, "HBM3"), 0xd: (0x15, "GDDR7")}

def _info_format(es):
    """Stock _nv000180rm entry formats by entry size; None = stock refuses the table."""
    if es == 4: return "1d"
    if es == 5: return "1d1b"
    if 7 <= es <= 11: return "1d1b1w"
    if es == 12: return "1d1b1w5b"
    if es == 14: return "1d1b1w5b1w"
    if es >= 22: return "1d1b1w5b1w2d"
    return None

def _hbm(x, y):
    """Identity of the HBM that a row is for (row dwords x, y). The boot program of GV100 compares these with the DEVICE_ID that
    it reads from the HBM (selection mode 4): all equal, or, for a GEN2 part, the part number equal in the mask bits only."""
    return {"manufacturer": x >> 12 & 0xf, "density": x >> 20 & 0xf, "part": (x >> 24 & 7) << 4 | x >> 16 & 0xf,
            "stack_height": y >> 24 & 1, "part_mask": y >> 25}

def mem_info(b, a):
    """Memory Information Table version 0x10 (nouveau M0203): header version, header size (>= 5), entry size, entry
    count, byte 4 (& 7: stock's selection mode, 0 = by strap). Entry: type = byte 0 & 0xf, strap = byte 0 >> 4,
    group = byte 1 & 0xf (nouveau); stock adds byte 4 bit 4 to the strap, byte 4 bit 6 to the group, and byte 4
    & 0xf is the slot of the entry. Type 0xf entries are skipped by stock and nouveau."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["mem-info"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["mem-info"], "version 0x%02x" % v, version=v)
    if not _in(b, a, 5):
        return section("truncated", ["mem-info"], version=v)
    hs, es, n, b4 = b[a + 1], b[a + 2], b[a + 3], b[a + 4]
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "byte4": b4, "selection_mode": b4 & 7}
    fmt = _info_format(es)
    if hs < 5 or n == 0 or fmt is None:
        return section("refused", ["mem-info"], version=v, header=hdr,
                       reason="header %d, entry size %d, count %d (stock: header >= 5, sizes 4, 5, 7..12, 14, >= 22, "
                              "count > 0)" % (hs, es, n))
    entries, status, wide = [], "decoded", es >= 5
    for i in range(n):
        e = a + hs + i * es
        if not _in(b, e, es):
            status = "truncated"; break
        x4 = b[e + 4] if wide else 0
        t = b[e] & 0xf
        row = {"index": i, "type_nibble": t, "type": TYPE_PUBLIC.get(t), "strap": b[e] >> 4, "group": b[e + 1] & 0xf,
               "stock_type": TYPE_STOCK.get(t, (None, None))[0], "stock_type_name": TYPE_STOCK.get(t, (None, None))[1],
               "stock_strap": (b[e] >> 4) | ((x4 >> 4) & 1) << 4, "stock_group": (b[e + 1] & 0xf) | ((x4 >> 6) & 1) << 4,
               "slot": x4 & 0xf, "skip": t == 0xf,
               "raw": [f for f in fields(b[e:e + es], expand(fmt)) if f[0] != 0]}
        if t in (5, 6) and es >= 8: row["hbm"] = _hbm(u32(b, e), u32(b, e + 4))
        entries.append(row)
    out = section(status, ["mem-info", "mem-info-public", "mem-type-stock"], version=v, header=hdr, entries=entries)
    if hdr["selection_mode"] != 0:
        out["note"] = ("selection mode %d: stock selects entries by strap only in mode 0 (mode 4 by the entry index; "
                       "modes 1..3 are refused with 0x56; modes 5..7 return success with no entry selected)"
                       % hdr["selection_mode"])
    return out

# ---------------------------------------------------------------- Memory Clock Table (rammap / ramcfg)

def _clock_header_format(v, hs):
    if v == 0x10:
        return "8b" if hs == 8 else "8b1d" if hs >= 0xc else None
    if hs == 0x10: return "8b1d2w"
    if hs == 0x15: return "8b1d2w1d1b"
    if hs in (0x1a, 0x1b): return "8b1d2w1d1b1d1b"
    return "8b1d2w1d1b1d1b1w" if hs >= 0x1c else None

def _clock_base_format(v, bs):
    if v == 0x10:
        return {5: "2w1b", 9: "2w1b1d", 13: "2w1b2d"}.get(bs) or ("2w1b2d1b" if bs > 13 else None)
    if bs == 0x11: return "2w1d1b2d"
    if bs == 0x13: return "2w1d1b2d2b"
    return "2w1d1b2d3b" if bs >= 0x14 else None

def _clock_strap_format(v, ss):
    if v == 0x10:
        return None if ss < 9 else "1b%db" % min(ss - 1, 13)
    if ss < 8: return None
    if ss <= 11: return "%db" % ss
    return "12b" if ss < 0x34 else "12b1d1w3d1w4b4d"

def _bits(v, spec):
    return {n: (v >> lo) & ((1 << w) - 1) for n, lo, w in spec}

CFG0 = (("read_settings0", 0, 9), ("write_settings0", 9, 9), ("read_settings1", 20, 5))
CFG1 = (("read_settings0", 0, 4), ("write_settings0", 4, 4), ("read_settings1", 8, 4), ("write_settings1", 12, 4),
        ("read_settings2", 16, 4), ("write_settings2", 20, 4), ("timing_settings0", 24, 8))

def mem_clock(b, a):
    """Memory Clock Table version 0x10 / 0x11 (nouveau rammap): header +1 header size, +2 base entry size, +3 strap
    entry size, +4 strap entry count, +5 entry count. Entry = base entry, then one strap entry (nouveau ramcfg) per
    strap index. Base +0 / +2 minimum / maximum MHz (bits 13:0). Strap entry: timing (tweak) index at +1 (0x10) or
    +0 (0x11), 0xff = none; version 0x10 +0 is a signed byte stock adds to the maximum."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["mem-clock"], reason="pointer outside the file")
    if v not in (0x10, 0x11):
        return unsupported(["mem-clock"], "version 0x%02x" % v, version=v)
    if not _in(b, a, 6):
        return section("truncated", ["mem-clock"], version=v)
    hs, bs, ss, sn, n = b[a + 1:a + 6]
    hdr = {"header_size": hs, "base_entry_size": bs, "strap_entry_size": ss, "strap_entry_count": sn, "entry_count": n}
    hf, bf, sf = _clock_header_format(v, hs), _clock_base_format(v, bs), _clock_strap_format(v, ss)
    if None in (hf, bf, sf):
        return section("refused", ["mem-clock"], version=v, header=hdr,
                       reason="header %d, base entry %d or strap entry %d is not a size stock reads" % (hs, bs, ss))
    if not _in(b, a, hs):
        return section("truncated", ["mem-clock"], version=v, header=hdr)
    hdr["unknown"] = [f for f in fields(b[a:a + hs], expand(hf)) if f[0] >= 6]
    if v == 0x11:
        hdr.update(flags=b[a + 6], fbvdd_settle_time=b[a + 7], cfg_power_value=u32(b, a + 8), fbvddq_high=u16(b, a + 12), fbvddq_low=u16(b, a + 14))
        hdr["unknown"] = [f for f in hdr["unknown"] if f[0] > 25]
    if v == 0x11 and hs > 0x10:
        hdr["script_list_ptr"], hdr["script_count"] = u32(b, a + 16), b[a + 20]
        if hs > 0x19:                               # the list of register 0x..8e0
            hdr["script2_list_ptr"], hdr["script2_count"] = u32(b, a + 21), b[a + 25]
    stride, entries, status = bs + sn * ss, [], "decoded"
    for i in range(n):
        e = a + hs + i * stride
        if not _in(b, e, stride):
            status = "truncated"; break
        raw = fields(b[e:e + bs], expand(bf))
        lo, hi = u16(b, e), u16(b, e + 2)
        row = {"index": i, "min_mhz": lo & 0x3fff, "max_mhz": hi & 0x3fff, "unused": hi == 0}
        if (lo | hi) >> 14:
            row["frequency_high_bits"] = [lo >> 14, hi >> 14]
        if v == 0x11:
            row["config0"] = _bits(u32(b, e + 9), CFG0); row["config1"] = _bits(u32(b, e + 13), CFG1)
            row["unknown"] = [f for f in raw if f[0] not in (0, 2, 4, 9, 13, 18)]
            row["script_ptr"] = u32(b, e + 4)
            if hs > 0x10 and bs > 0x12:
                row["script_index"] = b[e + 17] >> 2 & 3
                row["spread"] = {"on": b[e + 17] & 1, "down": b[e + 17] >> 1 & 1, "amount": b[e + 18]}
                if bs > 0x13 and hs > 0x19: row["script2_index"] = b[e + 19] & 3
        else:
            row["unknown"] = [f for f in raw if f[0] >= 4]
        straps = []
        for k in range(sn):
            s = e + bs + k * ss
            d = b[s:s + ss]
            st = {"index": k, "timing_index": d[1] if v == 0x10 else d[0], "sha16": _h(d)}
            if v == 0x10:
                st["max_mhz_delta"] = d[0] - 256 if d[0] & 0x80 else d[0]
                st["unknown"] = [f for f in fields(d, expand(sf)) if f[0] >= 2]
            else:
                st["alignment_mode_pin"] = d[1] >> 7
                if ss > 8: st["mrs7_gddr5"] = d[8] >> 7
                if ss > 10: st["gddr5x_internal_vrefc"] = (d[10] >> 6) & 1
                st["unknown"] = [f for f in fields(d, expand(sf)) if f[0] >= 1]
            straps.append(st)
        row["straps"] = straps
        entries.append(row)
    return section(status, ["mem-clock", "mem-clock-public", "nvgpu-names"], version=v, header=hdr, entries=entries)

# ---------------------------------------------------------------- Memory Tweak Table (timing)

T10_NAMES = {0x00: "WR", 0x01: "WTR", 0x02: "CL", 0x03: "RC", 0x05: "RFC", 0x07: "RAS", 0x09: "RP", 0x0a: "RCDRD",
             0x0b: "RCDWR", 0x0c: "RRD", 0x13: "CWL"}
CONFIG = (("RC", 0, 8), ("RFC", 8, 9), ("RAS", 17, 7), ("RP", 24, 7)), \
         (("CL", 0, 7), ("WL", 7, 7), ("RD_RCD", 14, 6), ("WR_RCD", 20, 6)), \
         (("RPRE", 0, 4), ("WPRE", 4, 4), ("CDLR", 8, 7), ("WR", 16, 7), ("W2R_BUS", 24, 4), ("R2W_BUS", 28, 4)), \
         (("PDEX", 0, 5), ("PDEN2PDEX", 5, 4), ("FAW", 9, 8), ("AOND", 17, 7), ("CCDL", 24, 4), ("CCDS", 28, 4)), \
         (("REFRESH_LO", 0, 3), ("REFRESH", 3, 12), ("RRD", 15, 6), ("DELAY0", 21, 6)), \
         (("ADR_MIN", 0, 3), ("WRCRC", 4, 7), ("OFFSET0", 12, 6), ("DELAY0_MSB", 18, 2), ("OFFSET1", 20, 4),
          ("OFFSET2", 24, 4), ("DELAY0", 28, 4))
BYTE_FIELDS = {0x2f: (("drive_strength", 0, 2), ("voltage0", 2, 3), ("voltage1", 5, 3)),
               0x30: (("voltage2", 0, 3), ("R2P", 3, 5)), 0x31: (("voltage3", 0, 3), ("voltage4", 4, 3)),
               0x32: (("voltage5", 0, 3),), 0x33: (("RDCRC", 0, 4),)}

def _tweak20_format(bs):
    return {0x33: "11d1w5b", 0x40: "11d1w6b3d", 0x44: "11d1w6b4d"}.get(bs) or ("11d1w6b4d" if bs >= 0x45 else None)

def mem_tweak(b, a):
    """Memory Tweak Table 0x10 (header +2 count, +3 entry size >= 25; nouveau timing 0x10 names) or 0x20 (header
    +2 base entry size, +3 extended entry size, +4 extended entries per entry, +5 entry count; NVIDIA Memory Tweak
    Table fields). Values are raw counts as the table holds them; no unit is implied."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["mem-tweak"], reason="pointer outside the file")
    if v not in (0x10, 0x20):
        return unsupported(["mem-tweak"], "version 0x%02x" % v, version=v)
    if not _in(b, a, 6):
        return section("truncated", ["mem-tweak"], version=v)
    hs = b[a + 1]
    if v == 0x10:
        n, es = b[a + 2], b[a + 3]
        hdr = {"header_size": hs, "entry_count": n, "entry_size": es}
        if hs < 6 or es < 25:
            return section("refused", ["mem-tweak"], version=v, header=hdr,
                           reason="header %d or entry size %d below stock's 6 / 25" % (hs, es))
        stride, xs, xn = es, 0, 0
    else:
        es, xs, xn, n = b[a + 2:a + 6]
        hdr = {"header_size": hs, "base_entry_size": es, "extended_entry_size": xs, "extended_entry_count": xn,
               "entry_count": n, "envytools_count_byte3": xs}
        fmt = _tweak20_format(es)
        if hs < 6 or fmt is None or (xn and xs < 12):
            return section("refused", ["mem-tweak"], version=v, header=hdr,
                           reason="header %d, base entry %d or extended entry %d is not a size stock reads" % (hs, es, xs))
        stride = es + xs * xn
    entries, status = [], "decoded"
    for i in range(n):
        e = a + hs + i * stride
        if not _in(b, e, stride):
            status = "truncated"; break
        d = b[e:e + es]
        row = {"index": i, "sha16": _h(b[e:e + stride])}
        if v == 0x10:
            row["named"] = {T10_NAMES[o]: d[o] for o in sorted(T10_NAMES)}
            row["named"]["ODT"] = d[0x0e] & 7
            row["unknown"] = [[o, 1, d[o]] for o in range(es) if o not in T10_NAMES and o != 0x0e] + \
                             [[0x0e, 1, d[0x0e] & 0xf8]]
        else:
            raw = fields(d, expand(fmt))
            row["config"] = [_bits(u32(d, 4 * k), CONFIG[k]) for k in range(6)]
            named = {}
            for o, spec in BYTE_FIELDS.items():
                if o < es: named.update(_bits(d[o], spec))
            if es >= 0x3c:
                named["TIMING22"] = _bits(u32(d, 0x38), (("RFCSBA", 0, 10), ("RFCSBR", 10, 8)))
            row["named"] = named
            row["unknown"] = [f for f in raw if f[0] not in range(0, 0x18, 4) and f[0] not in BYTE_FIELDS and f[0] != 0x38] + \
                             [[o, 1, d[o] & ~sum(((1 << w) - 1) << lo for _, lo, w in BYTE_FIELDS[o]) & 0xff]
                              for o in BYTE_FIELDS if o < es]
            row["extended"] = [[u32(b, x) & 0xffffff, u32(b, x + 4), u32(b, x + 8)]
                               for x in (e + es + k * xs for k in range(xn))]
        entries.append(row)
    return section(status, ["mem-tweak", "mem-tweak-public"], version=v, header=hdr, entries=entries)

# ---------------------------------------------------------------- training tables (M0205, M0209), partition table

def train(b, a):
    """nouveau M0205 / envytools MEM TRAIN, version 0x10: header +1 size, +2 entry size, +3 sub-entry size, +4
    sub-entries per entry, +5 entry count, +6 u16 training clock (MHz; nouveau M0205T.freq). Entry +0 & 0xf type;
    sub-entry k (by strap index) +0 = the M0209 entry that holds the data."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["mem-train"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["mem-train"], "version 0x%02x" % v, version=v)
    if not _in(b, a, 6):
        return section("truncated", ["mem-train"], version=v)
    hs, es, ss, sn, n = b[a + 1:a + 6]
    hdr = {"header_size": hs, "entry_size": es, "sub_entry_size": ss, "sub_entry_count": sn, "entry_count": n}
    if hs < 6 or es < 1 or (sn and ss < 1):
        return section("refused", ["mem-train"], version=v, header=hdr, reason="header %d, entry %d, sub-entry %d" % (hs, es, ss))
    if hs >= 8 and _in(b, a, 8):
        hdr["training_clock_mhz"] = u16(b, a + 6)
    stride, entries, status = es + sn * ss, [], "decoded"
    for i in range(n):
        e = a + hs + i * stride
        if not _in(b, e, stride):
            status = "truncated"; break
        entries.append({"index": i, "type": b[e] & 0xf, "pattern_by_strap": [b[e + es + k * ss] for k in range(sn)]})
    return section(status, ["mem-train"], version=v, header=hdr, entries=entries)

def train_pattern(b, a):
    """nouveau M0209 / envytools MEM TRAIN PATTERN, version 0x10: header +1 size, +2 entry size, +3 data size, +4
    entry count. Entry +0 & 0x3f bits per value, +1 modulo, +2 & 7 (1 direct data, 2 values index the data of
    entry +3), bits 0x40 of +0 and +2 raw. The data is reported by hash only."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["mem-train"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["mem-train"], "version 0x%02x" % v, version=v)
    if not _in(b, a, 5):
        return section("truncated", ["mem-train"], version=v)
    hs, es, ds, n = b[a + 1:a + 5]
    hdr = {"header_size": hs, "entry_size": es, "data_size": ds, "entry_count": n}
    if hs < 5 or es < 4:
        return section("refused", ["mem-train"], version=v, header=hdr, reason="header %d, entry %d" % (hs, es))
    stride, entries, status = es + ds, [], "decoded"
    for i in range(n):
        e = a + hs + i * stride
        if not _in(b, e, stride):
            status = "truncated"; break
        entries.append({"index": i, "bits": b[e] & 0x3f, "modulo": b[e + 1], "values": b[e + 1], "mode": b[e + 2] & 7, "remap_entry": b[e + 3],
                        "raw_bits": [[0, 1, b[e] & 0xc0], [2, 1, b[e + 2] & 0xf8]], "data_sha16": _h(b[e + es:e + stride])})
    return section(status, ["mem-train"], version=v, header=hdr, entries=entries)

def partition(b, a):
    """The table behind BIT 'M' +0x0d (NVIDIA: memory partition information table; envytools UNK0D): header only,
    version 0x10, +1 header size, +2 entry size, +3 entry count."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["mem-partition"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["mem-partition"], "version 0x%02x" % v, version=v)
    if not _in(b, a, 4):
        return section("truncated", ["mem-partition"], version=v)
    hs, es, n = b[a + 1:a + 4]
    end = a + hs + es * n
    return section("decoded" if end <= len(b) else "truncated", ["mem-partition"], version=v,
                   header={"header_size": hs, "entry_size": es, "entry_count": n},
                   entries_sha16=_h(b[a + hs:end]) if end <= len(b) else None)

# ---------------------------------------------------------------- strap-indexed view

ROW_REGISTERS = "GP100 0x10e5c0 bits 4:0, GV100 0x205e4 bits 6:2"

def index_of_row(mem, row):
    """index_of_strap for selection mode 4: `row` is the register value (ROW_REGISTERS), and stock takes the entry with
    that index (_nv000180rm)."""
    info = mem.get("info", {})
    mode = info["header"]["selection_mode"] if "entries" in info else None
    if mode != 4:
        return None, "a row selects an entry in selection mode 4 only; this image needs the strap", []
    e = next((e for e in info["entries"] if e["index"] == row), None)
    if e is None or e["skip"]:
        return None, "information-table entry %d is %s" % (row, "absent" if e is None else "marked unused"), []
    return e["stock_group"], "Memory Information Table entry %d (selection mode 4)" % row, [e]

def index_of_strap(mem, strap):
    """(ramcfg index, rule, Memory Information entries) for a strap value given by the caller. Memory Information
    Table (mode 0): the entries whose strap equals the value; the group of the slot-0 entry (stock: of the slot
    asked for). Else the translation table, else the strap itself (nouveau nvbios_ramcfg_index; stock
    _nv000237rm)."""
    info = mem.get("info", {})
    mode = info["header"]["selection_mode"] if "entries" in info else None
    if mode == 4:
        return None, ("selection mode 4: stock picks the information-table entry by its index, not by the strap. The index "
                      "is a register value, %s; give it as the row" % ROW_REGISTERS), []
    if mode in (1, 2, 3):
        return None, "selection mode %d: stock refuses the table (0x56)" % mode, []
    if mode not in (None, 0):
        return None, ("selection mode %d: stock returns success and selects no entry (the group it then reads is not "
                      "set by the table)" % mode), []
    if mode == 0:
        hits = [e for e in info["entries"] if not e["skip"] and e["stock_strap"] == strap]
        if not hits:
            return None, "no Memory Information Table entry for this strap", []
        first = min(hits, key=lambda e: (e["slot"], e["index"]))
        same = [e for e in hits if e["slot"] == first["slot"]]
        if len({e["stock_group"] for e in same}) > 1:   # four GP106 / GP107 images, strap 1
            return None, ("entries %s have this strap and slot %d with different groups; stock expects one entry and reports an "
                          "error (0x4a, _nv000180rm)" % (", ".join(str(e["index"]) for e in same), first["slot"])), hits
        return first["stock_group"], "Memory Information Table group", hits
    x = mem.get("strap_xlat", {})
    if x.get("index_by_strap"):
        if strap >= len(x["index_by_strap"]):
            return None, "strap beyond the translation table as read", []
        return x["index_by_strap"][strap], "strap translation table", []
    return strap, "strap value used directly (no table)", []

def _per_frequency(mem, g):
    clock, tweak = mem.get("clock", {}), mem.get("tweak", {})
    tw = {e["index"]: e for e in tweak.get("entries", [])}
    out = []
    for e in clock.get("entries", []):
        if g is None or g >= len(e["straps"]):
            out.append({"entry": e["index"], "min_mhz": e["min_mhz"], "max_mhz": e["max_mhz"], "ramcfg": None,
                        "note": "strap index %s is not below the strap entry count" % g}); continue
        s = e["straps"][g]
        t = s["timing_index"]
        out.append({"entry": e["index"], "min_mhz": e["min_mhz"], "max_mhz": e["max_mhz"], "unused": e["unused"],
                    "timing_index": None if t == 0xff else t, "timing_present": t == 0xff or t in tw,
                    "ramcfg_sha16": s["sha16"], "timing_sha16": tw[t]["sha16"] if t in tw else None})
    return out

def configurations(mem):
    """Every configuration the file carries, by ramcfg index, with the straps that index it. A configuration is
    available, not selected: the strap is a hardware value that the file does not hold."""
    info = mem.get("info", {})
    clock = mem.get("clock", {})
    by_index = {}
    if "entries" in info:
        source = "Memory Information Table"
        for e in info["entries"]:
            if e["skip"]:
                continue
            c = by_index.setdefault(e["stock_group"], {"straps": [], "types": set(), "slots": set()})
            c["straps"].append(e["stock_strap"]); c["types"].add(e["type"] or "nibble 0x%x" % e["type_nibble"])
            c["slots"].add(e["slot"])
    elif mem.get("strap_xlat", {}).get("index_by_strap"):
        source = "strap translation table"
        for s, g in enumerate(mem["strap_xlat"]["index_by_strap"]):
            by_index.setdefault(g, {"straps": [], "types": set(), "slots": set()})["straps"].append(s)
    elif clock.get("entries"):
        source = "strap entries of the Memory Clock Table (no strap table)"
        for g in range(clock["header"]["strap_entry_count"]):
            by_index[g] = {"straps": [g], "types": set(), "slots": set()}
    else:
        return section("absent", ["mem-strap"], reason="no strap table and no Memory Clock Table")
    rows = []
    for g in sorted(by_index):
        c = by_index[g]
        pf = _per_frequency(mem, g)
        sig = _h(repr([(p.get("ramcfg_sha16"), p.get("timing_sha16")) for p in pf]).encode())
        rows.append({"ramcfg_index": g, "straps": sorted(set(c["straps"])), "types": sorted(c["types"]),
                     "slots": sorted(c["slots"]), "per_frequency": pf, "signature": sig})
    types = sorted({t for r in rows for t in r["types"]})
    return section("decoded", ["mem-strap", "mem-config"], source=source, configurations=rows,
                   distinct_indices=len(rows), distinct_signatures=len({r["signature"] for r in rows}),
                   types=types, mixed_types=len(types) > 1,
                   note="available configurations; the board's hardware strap selects one (not in the file)")

def select(mem, strap=None, row=None):
    """The configuration that strap value `strap` or, in selection mode 4, register value `row` (given by the user)
    would index, with the decoded Memory Clock Table strap entries and Memory Tweak Table entries."""
    what, value = ("strap", strap) if row is None else ("row", row)
    g, rule, hits = index_of_strap(mem, strap) if row is None else index_of_row(mem, row)
    out = {"label": "selected for %s %d given by the user" % (what, value), what: value, "rule": rule, "ramcfg_index": g,
           "info_entries": [{k: e[k] for k in ("index", "type", "type_nibble", "stock_type_name", "slot", "stock_group")}
                            for e in hits], "evidence": ["mem-strap"]}
    info = mem.get("info", {})
    if info.get("entries") and row is None:
        # nouveau nvbios_M0203Em: the first entry whose 4-bit strap matches, type 0xf not skipped
        nv = next((e for e in info["entries"] if e["strap"] == strap), None)
        out["nouveau_index"] = None if nv is None else nv["group"]
        out["nouveau_type"] = None if nv is None else nv["type"]
        if out["nouveau_index"] != g:
            out["nouveau_differs"] = True
    if g is None:
        return out
    count = mem.get("token", {}).get("fields", {}).get("strap_data_count")
    if count is not None and g > count:
        out["note"] = "index %d is above the strap data count %d (stock refuses it)" % (g, count)
    tw = {e["index"]: e for e in mem.get("tweak", {}).get("entries", [])}
    rows = []
    for e in mem.get("clock", {}).get("entries", []):
        r = {"entry": e["index"], "min_mhz": e["min_mhz"], "max_mhz": e["max_mhz"], "unused": e["unused"]}
        if g < len(e["straps"]):
            s = e["straps"][g]; r["ramcfg"] = s
            t = s["timing_index"]
            r["timing"] = None if t == 0xff else tw.get(t, "entry %d not in the table" % t)
        else:
            r["ramcfg"] = None
        rows.append(r)
    out["per_frequency"] = rows
    return out

# ---------------------------------------------------------------- one image

def _table(b, base, exp, ptr, dec):
    if not ptr:
        return None
    a = base + resolve(ptr, exp)
    s = dec(b, a)
    s["rel"] = a - base
    return s

def decode(b, base, exp, toks_dir, P):
    """The memory section of one image. `toks_dir` = bit.directory()["tokens"]; `P` = the decoded 'P' token."""
    out = {}
    t = next((x for x in (toks_dir or []) if x["id"] == "M"), None)
    if t is None:
        out["token"] = section("absent", ["bit-M"], reason="no BIT 'M' token")
    else:
        a = base + t["rel"]
        d = b[a:a + (t["size"] or 0)] if 0 <= a <= len(b) else b""
        out["token"] = token(t["version"], d)
    f = out["token"].get("fields", {}) if out["token"]["status"] == "decoded" else {}
    xp = f.get("strap_xlat_table_ptr")
    if xp:
        out["strap_xlat"] = strap_xlat(b, base + resolve(xp, exp), f.get("strap_data_count"))
        out["strap_xlat"]["rel"] = resolve(xp, exp)
    for name, key, dec in (("info", "mem_info_table_ptr", mem_info), ("train", "train_table_ptr", train),
                           ("train_pattern", "train_pattern_table_ptr", train_pattern),
                           ("partition", "partition_table_ptr", partition)):
        s = _table(b, base, exp, f.get(key), dec)
        if s is not None:
            out[name] = s
    pf = P.get("fields", {}) if P and P.get("status") == "decoded" else {}
    pv = P.get("version") if P else None
    if pv == 2:
        s = _table(b, base, exp, pf.get("memory_clock_table_ptr"), mem_clock)
        if s is not None:
            out["clock"] = s
    tp = pf.get("memory_clock_table_ptr") if pv == 1 else (P or {}).get("public_pointers", {}).get("0x08") if pv == 2 else None
    s = _table(b, base, exp, tp, mem_tweak)
    if s is not None:
        out["tweak"] = s
    out["configurations"] = configurations(out)
    st = "decoded" if any(isinstance(v, dict) and v.get("status") == "decoded" for k, v in out.items() if k != "token") \
        else "absent"
    return dict(section(st, ["bit-M"]), **out)

# ---------------------------------------------------------------- text

def text(m, sel=None):
    """Profile lines of a memory section and an optional select() result."""
    if not m:
        return ["memory    not decoded"]
    def st(s):
        return "absent" if not s else s["status"] + (" version 0x%02x" % s["version"] if isinstance(s.get("version"), int) else "") \
            + (" (%s)" % s["reason"] if s.get("reason") else "")
    L = ["memory    tables: " + ", ".join("%s %s" % (k, st(m.get(k))) for k in
                                         ("token", "strap_xlat", "info", "clock", "tweak", "train", "train_pattern", "partition"))]
    info = m.get("info", {})
    for e in info.get("entries", []):
        L.append("  info %2d: strap %2d slot %d type %-6s (nibble 0x%x, stock %s) group %d"
                 % (e["index"], e["stock_strap"], e["slot"], e["type"] or "-", e["type_nibble"], e["stock_type_name"], e["stock_group"])
                 + ("; for HBM of maker %(manufacturer)d, density %(density)d, part 0x%(part)02x, stack height bit %(stack_height)d"
                    % e["hbm"] if "hbm" in e and info["header"]["selection_mode"] == 4 else ""))
    c = m.get("clock", {})
    for e in c.get("entries", []):
        L.append("  clock %d: %d..%d MHz%s; timing index by strap index %s" % (e["index"], e["min_mhz"], e["max_mhz"],
                 " (unused)" if e["unused"] else "", [s["timing_index"] for s in e["straps"]]))
    tw = m.get("tweak", {})
    if tw.get("header"):
        L.append("  tweak: %d entries; header %s" % (len(tw.get("entries", [])), {k: v for k, v in tw["header"].items()}))
    cf = m.get("configurations", {})
    if cf.get("status") == "decoded":
        L.append("  available configurations (%s): %d strap indices, %d distinct; types %s%s" % (
            cf["source"], cf["distinct_indices"], cf["distinct_signatures"], cf["types"], " (MIXED)" if cf["mixed_types"] else ""))
        for r in cf["configurations"]:
            L.append("    index %d: straps %s types %s; timing per clock entry %s" % (r["ramcfg_index"], r["straps"], r["types"],
                     [p.get("timing_index") for p in r["per_frequency"]]))
        L.append("  note: " + cf["note"])
    if sel is not None:
        L.append("  %s: %s -> index %s%s" % (sel["label"], sel["rule"], sel["ramcfg_index"],
                                             "; " + sel["note"] if sel.get("note") else ""))
        for e in sel.get("info_entries", []):
            L.append("    info entry %d: type %s slot %d" % (e["index"], e["type"], e["slot"]))
        for r in sel.get("per_frequency", []):
            t = r.get("timing")
            L.append("    clock %d %d..%d MHz: strap entry %s; tweak entry %s" % (
                r["entry"], r["min_mhz"], r["max_mhz"],
                None if r["ramcfg"] is None else "%d (timing index %s)" % (r["ramcfg"]["index"], r["ramcfg"]["timing_index"]),
                t if not isinstance(t, dict) else (t.get("config") and t["config"][:2]) or t.get("named")))
        if sel.get("nouveau_differs"):
            L.append("    nouveau's rule (first entry with the 4-bit strap, type 0xf not skipped) gives index %s"
                     % sel.get("nouveau_index"))
    return L
