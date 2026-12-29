"""Voltage Policy (BIT 'P'+0x70), Power Topology (P+0x3c) and Power Leakage (P+0x40) tables.

Layouts follow the stock 580.178.04 parsers read for this release (evidence.py "vpol", "ptopo", "pleak"): offsets,
widths, version and size checks, the entry types each parser accepts and how it routes each field. Names of the
types and the physical meaning of the fields are not derived; fields are reported by offset as stored, with the
stock parser's internal type.
"""
import math, struct
from container import u8
from evidence import section, unsupported
from therm import read, head, rows, _end

# ---------------------------------------------------------------- Voltage Policy (P+0x70)

VPOL2_TYPE = {0: 7, 1: 5, 2: 8, 3: 1}        # .rodata 0x05d698b0 = [07 05 08 01]

def voltage_policy(b, a):
    h = head(b, a, "vpol")
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    fam = v & 0xf0
    if fam not in (0x10, 0x20):
        return unsupported(["vpol"], "version 0x%02x (0x1X and 0x2X)" % v, version=v)
    if hs < 4:
        return section("refused", ["vpol"], version=v, header=hdr, reason="header size %d < 4 (stock 0x40)" % hs)
    if hs >= 5 and _end(b, a, 5):
        hdr["unknown"] = [[4, 1, b[a + 4]]]
        hdr["note"] = ("header byte 4 is read but not used by the stock parser (it stores 0)" if fam == 0x10 else
                       "header byte 4 is not read by the stock parser (version 0x2X reads 4 header bytes)")
    if fam == 0x20:
        if es < 5:
            return section("refused", ["vpol"], version=v, header=hdr, reason="entry size %d < 5 (stock 0x40)" % es)

        def one2(i, f):
            t = f[0]
            st = VPOL2_TYPE.get(t, 0xff)
            r = {"type": t, "stock_type": st, "param": f[1]}
            if st == 1:
                r["byte0"] = f[1] & 0xff
            elif st in (5, 7, 8):
                r["mask"] = f[1]
            return r
        ents, status = rows(b, a, hs, es, n, "vpol", "1b1d", one2, limit=256)
        return section(status, ["vpol"], version=v, header=hdr, entries=ents)
    if es < 9:
        return section("refused", ["vpol"], version=v, header=hdr, reason="entry size %d < 9 (stock 0x40)" % es)
    fmt = "1b2d" if es < 0x11 else "1b4d" if es < 0x13 else "1b4d1w"

    def one(i, f):
        t = f[0]
        r = {"type": t}
        if not 1 <= t <= 5:
            r["skipped_by_stock"] = True
            return r
        p0 = f[1]
        if t == 1:
            r["byte0"] = p0 & 0xff
        elif t == 4:
            r.update(byte0=p0 & 0xff, word5=f[5] & 0xffff, d9=f.get(9), d13=f.get(13))
        elif t in (2, 3):
            r["pair"] = [p0 & 0xff, p0 >> 8 & 0xff]
            if es >= 0x13:
                hi = f[17]
                r["index_a"], r["index_b"] = (p0 >> 16 & 0xff) | (hi & 0xff) << 8, (p0 >> 24 & 0xff) | (hi >> 8) << 8
            else:
                ex = lambda x: 0xffff if x == 0xff else x
                r["index_a"], r["index_b"] = ex(p0 >> 16 & 0xff), ex(p0 >> 24 & 0xff)
            if t == 2:
                r["word5"] = f[5] & 0xffff
            else:
                r["note"] = "type 3 becomes type 2 when the stock registry key RMConvertSplitRailSingleStepToMultiStepWAR is 1"
        else:
            r["mask"] = p0
        return r
    ents, status = rows(b, a, hs, es, n, "vpol", fmt, one)
    return section(status, ["vpol"], version=v, header=hdr, entries=ents)

# ---------------------------------------------------------------- Power Topology (P+0x3c)

def _f(x):
    """_nv000178rm: x < 0x10 -> 0xf - x, 0x10 -> 0x10, 0xff -> 0x81, else 0xff."""
    return 0xf - x if x < 0x10 else 0x10 if x == 0x10 else 0x81 if x == 0xff else 0xff

def power_topology(b, a):
    if not _end(b, a, 6):
        v = u8(b, a)
        return section("absent" if v is None else "truncated", ["ptopo"], **({} if v is None else {"version": v}))
    v, hs, cs, cn, rs, rn = b[a:a + 6]
    fam = v & 0xf0
    hdr = {"header_size": hs, "channel_entry_size": cs, "channel_count": cn, "relationship_entry_size": rs,
           "relationship_count": rn}
    if fam not in (0x10, 0x20):
        return unsupported(["ptopo"], "version 0x%02x (0x1X and 0x2X)" % v, version=v)
    if hs < 6 or cs < 0x12 or cn > 0x20 or rn > 0x20 or rs < 6:
        return section("refused", ["ptopo"], version=v, header=hdr,
                       reason="header < 6, channel entry < 0x12, relationship entry < 6 or more than 32 entries (stock 0x40)")
    if not _end(b, a, hs):
        return section("truncated", ["ptopo"], version=v, header=hdr)
    v2 = fam == 0x20
    if v2:
        hx = {k: b[a + k] for k in range(6, min(hs, 17)) if k not in (11, 12)}
        if hs >= 13:
            hx["word11"] = b[a + 11] | b[a + 12] << 8
        hdr["v2"] = hx
        if hs >= 14 and 0x20 <= b[a + 13] <= 0xfe:
            return section("refused", ["ptopo"], version=v, header=hdr, reason="header byte 13 in 0x20..0xfe (stock 0x40)")
        if hs > 0x10 and b[a + 14] < 9:
            return section("refused", ["ptopo"], version=v, header=hdr, reason="header byte 14 < 9 (stock 0x40)")
    cfmt = "2b4d" if not v2 or cs < 0x16 else "2b5d" if cs < 0x1a else "2b6d"
    bad = []

    def chan(i, f):
        t, sel = f[0] & 0xf, f[0] >> 4 & 3
        r = {"type": t, "byte1": f[1], "d2": f[2], "d6": f[6], "d10": f[10], "d14": f[14]}
        if not v2 and t:
            r.update(fixed_voltage_uv=f[2], current_slope=(f[6] & 0xffff) / 4096, current_offset_ma=f[10] - (f[10] >> 31 << 32))
        for k in (18, 22):
            if k in f:
                r["d%d" % k] = f[k]
        if v2:
            r["sel"] = sel
            # stock: type 0 skipped; byte 1 checked for the other types, the selector only for types 1, 2, 3, 5
            if t and (not (f[1] <= 0x37 or f[1] >= 0xa4) or (sel > 1 and t in (1, 2, 3, 5)) or t > 7):
                bad.append(i)
        elif t > 3:
            bad.append(i)
        if t in (1, 5):
            r.update(sensor_index=f[14] & 0xff, provider_index=f[14] >> 8 & 0xff)
        elif t == 4 and v2:
            # entry < 0x16: stock reads '2b4d'; the dwords at 18 / 22 keep the zeros the parser starts with
            r.update(index_a=_f(f[14] & 0xff), index_b=_f(f.get(18, 0) & 0xff), d22_bit0=f.get(22, 0) & 1)
            if 18 not in f:
                r["short_entry"] = "entry size %d < 0x16: dwords 18 and 22 are not read (stock uses 0)" % cs
        elif t == 6 and v2:
            r.update(byte_d2=f[2] & 0xff, subtype=f[2] >> 8 & 0xf)
            if r["subtype"] > 5:
                bad.append(i)
        if t == 0:
            r["skipped_by_stock"] = True
        return r
    chans, status = rows(b, a, hs, cs, cn, "ptopo", cfmt, chan)
    rbase = hs + cn * cs
    rfmt = "2b1d" if not v2 or rs < 0x1b else "2b6d1b" if rs < 0x2e else "2b11d"

    def rel(i, f):
        t = f[0] & 0xf
        r = {"type": t, "byte1": f[1], "d2": f[2]}
        if t == 3:
            r.update(byte_d2=f[2] & 0xff, d2_bit8=f[2] >> 8 & 1)
        elif t == 4 and v2 and rs >= 0x1b:
            r.update(dwords=[f[k] for k in (2, 6, 10, 14, 18, 22)], byte26_low3=f[26] & 7)
        elif t == 6 and v2 and rs >= 0x2e:
            r.update(byte_d2=f[2] & 0xff, d2_bits8_9=f[2] >> 8 & 3, dwords=[f[k] for k in range(6, 46, 4)])
        elif t == 7 and v2:
            r.update(byte_d2=f[2] & 0xff, d2_high=f[2] >> 8)
        if t == 0:
            r["skipped_by_stock"] = True
        elif t not in (1, 2, 3) and not (v2 and t in (4, 6, 7)):
            bad.append("r%d" % i)
        return r
    rels, rstatus = rows(b, a + rbase, 0, rs, rn, "ptopo", rfmt, rel)
    out = section("truncated" if "truncated" in (status, rstatus) else "decoded", ["ptopo"] if v2 else ["ptopo", "ptopo-names"], version=v, header=hdr,
                  channels=chans, relationships=rels, relationship_offset=rbase)
    if v2 and hs > 0x10 and b[a + 15]:
        sbase = rbase + rn * rs
        subs, sst = rows(b, a + sbase, 0, b[a + 14], b[a + 15], "ptopo", "1b2d",
                         lambda i, f: {"slot": f[0] & 0xf, "sub": f[0] >> 4 & 7, "d1": f[1], "d5": f[5]})
        out.update(third_table=subs, third_table_offset=sbase)
        if sst == "truncated":
            out["status"] = "truncated"
    if bad:
        out.update(status="refused", reason="entries %s have a type, selector or byte 1 the stock parser rejects (0x40)" % bad)
    return out

# ---------------------------------------------------------------- Power Leakage (P+0x40)

def f32(x):
    """IEEE-754 single of a raw dword; None when not finite (NaN / infinity are not valid JSON)."""
    f = struct.unpack("<f", struct.pack("<I", x & 0xffffffff))[0]
    return f if math.isfinite(f) else None

def power_leakage(b, a):
    if not _end(b, a, 5):
        v = u8(b, a)
        return section("absent" if v is None else "truncated", ["pleak"], **({} if v is None else {"version": v}))
    v, hs, es, n, b4 = b[a:a + 5]
    fam = v & 0xf0
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "byte4_low3": b4 & 7}
    if fam not in (0x10, 0x20):
        return unsupported(["pleak"], "version 0x%02x (0x1X and 0x2X)" % v, version=v)
    if hs < 5 or n > 0x20 or es < (0x15 if fam == 0x10 else 0x19):
        return section("refused", ["pleak"], version=v, header=hdr,
                       reason="header < 5, more than 32 entries or entry too small (stock 0x40)")
    bad = []
    if fam == 0x10:
        fmt = "1b2w4d" if es < 0x19 else "1b2w5d" if es < 0x1d else "1b2w6d"

        def one(i, f):
            t = f[0] & 0xf
            r = {"type": t}
            if t == 0:
                r["skipped_by_stock"] = True
                return r
            if t not in (1, 2, 3, 5, 6, 7, 8):
                bad.append(i)
                return r
            d = [f.get(k) for k in (5, 9, 13, 17, 21, 25)]
            if t in (1, 2):
                r.update(word1=f[1], word3=f[3], d17=d[3])
                if t == 1:
                    r["floats_5_9_13"] = [f32(x) for x in d[:3]]
                else:
                    r["dwords_5_9_13"] = d[:3]
            elif t in (3, 7):
                r.update(d5=d[0], d9=d[1], d13_low16=d[2] & 0xffff, d13_high16=d[2] >> 16)
                if t == 7:
                    r["d17_low8"] = d[3] & 0xff
                if d[0]:
                    r["reference"] = {"voltage_uv": d[0], "value": d[1], "clock_mhz": d[2] & 0xffff, "target_clock_mhz": d[2] >> 16}
            elif t in (5, 8):
                r.update(word1=f[1], word3=f[3], dwords_5_17=d[:4], d21_low16=(d[4] or 0) & 0xffff)
                if t == 8:
                    r.update(d21_high16=(d[4] or 0) >> 16, d25_low16=(d[5] or 0) & 0xffff if d[5] is not None else None)
            elif t == 6:
                r["d5"] = d[0]
            return r
    else:
        fmt = "1b6d"

        def one(i, f):
            t = f[0] & 0xf
            r = {"type": t}
            d = [f[k] for k in (1, 5, 9, 13, 17, 21)]
            if t == 0:
                r["skipped_by_stock"] = True
            elif t == 1:
                r["d1"] = d[0]
            elif t == 2:
                r.update(d1=d[0], d5=d[1], d9_low16=d[2] & 0xffff, d9_high16=d[2] >> 16, d13_low8=d[3] & 0xff)
            elif t == 3:
                r.update(dwords_1_13=d[:4], d17_halves=[d[4] & 0xffff, d[4] >> 16], d21_halves=[d[5] & 0xffff, d[5] >> 16])
            else:
                bad.append(i)
            return r
    ents, status = rows(b, a, hs, es, n, "pleak", fmt, one)
    out = section(status, ["pleak", "pleak-type3"] if fam == 0x10 and any(e.get("type") == 3 for e in ents) else ["pleak"], version=v, header=hdr, entries=ents)
    if bad:
        out.update(status="refused", reason="entries %s have a type the stock parser rejects (0x40)" % bad)
    return out
