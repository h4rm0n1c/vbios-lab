"""Thermal tables behind BIT 'P' version 2 on Kepler (GK11x and later) to Volta: Thermal Device (P+0x14), Thermal
Channel (P+0x48), Thermal Adjustment (P+0x4c), Thermal Policy (P+0x50) and Thermal Monitor (P+0x94). On Pascal
and Volta 'P'+0x10 (the older thermal table) is zero; these five tables carry the thermal configuration.

Layouts follow the stock 580.178.04 parsers read for this release (evidence.py "therm-*" keys): offsets, widths,
version and size checks, and the entry types the parser accepts. Names of the types and units are not derived;
the decoders report values as stored, with the stock parser's internal type where it maps one.
"""
import re
from container import u8, u16, u32
from evidence import section, unsupported

def _end(b, a, n):
    return 0 <= a and a + n <= len(b)

def read(b, a, fmt):
    """[(offset, width, value)] of a stock reader format ("2b3w4d": counts then b / w / d), or None past the file."""
    out, o = [], 0
    for n, k in re.findall(r"(\d*)([bwd])", fmt):
        w = {"b": 1, "w": 2, "d": 4}[k]
        for _ in range(int(n or 1)):
            if not _end(b, a + o, w):
                return None
            out.append((o, w, int.from_bytes(b[a + o:a + o + w], "little")))
            o += w
    return out

def s16(v):
    return v - 0x10000 if v & 0x8000 else v

def head(b, a, key, need=4):
    """(version, header size, entry size, count) or a section for absent / truncated."""
    v = u8(b, a)
    if v is None:
        return section("absent", [key], reason="pointer outside the file")
    if not _end(b, a, need):
        return section("truncated", [key], version=v)
    return v, b[a + 1], b[a + 2], b[a + 3]

def rows(b, a, hs, es, n, key, fmt, fn, limit=None):
    """Walk n entries at a + hs + i * es, reading `fmt` (stock format) and calling fn(i, fields by offset)."""
    out, status = [], "decoded"
    for i in range(n if limit is None else min(n, limit)):
        e = a + hs + i * es
        f = read(b, e, fmt)
        if f is None or not _end(b, e, es):
            status = "truncated"; break
        r = fn(i, {o: v for o, w, v in f})
        if r is not None:
            r["index"] = i
            out.append(r)
    return out, status

# ---------------------------------------------------------------- Thermal Device (P+0x14)

DEVICE_CLASS = {0x01: 1, 0x02: 2, 0x03: 3, 0x04: 4, 0x05: 5, 0x20: 6, 0x21: 7, 0x40: 8, 0x41: 9, 0x42: 0xa, 0x43: 0xb,
                0x44: 0xc, 0x45: 0xd, 0x46: 0xe, 0x60: 0xf, 0x70: 0x10, 0x71: 0x11, 0x72: 0x12, 0x73: 0x13}
DEVICE_I2C = {9, 0xb, 0xc, 0xd, 0xe}          # byte 1 indexes the I2C device array
DEVICE_BYTE1 = {2, 0x10, 0x12}                # byte 1 stored
DEVICE_REJECT = {6, 7, 8, 0xa, 0xf}           # the whole parse fails

def thermal_device(b, a):
    h = head(b, a, "therm-device")
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if v & 0xf0 == 0x20:
        return thermal_device2(b, a, v, hdr)
    if v & 0xf0 != 0x10:
        return unsupported(["therm-device"], "version 0x%02x (0x1X and 0x2X)" % v, version=v)
    if hs <= 3:
        return section("refused", ["therm-device"], version=v, header=hdr, reason="header size %d <= 3 (stock 0x40)" % hs)
    short = es <= 3
    fmt = "3b" if short else "3b2d1w1d"
    bad = []

    def one(i, f):
        cls = f[0]
        t = DEVICE_CLASS.get(cls, 0)
        r = {"class": cls, "stock_type": t or None}
        if t == 0:
            r["skipped_by_stock"] = True
        elif t in DEVICE_REJECT:
            bad.append(i)
        elif t in DEVICE_I2C:
            r["i2c_device_index"] = f[1]
        elif t in DEVICE_BYTE1:
            r["byte1"] = f[1]
        elif t == 1 and not short:
            r["flags"] = f[1] & 7
            r["unknown"] = [[3, 4, f[3]], [7, 4, f[7]], [11, 2, f[11]], [13, 4, f[13]]]
        r.setdefault("unknown", [])
        r["unknown"] = [[2, 1, f[2]]] + r["unknown"]
        return r
    ents, status = rows(b, a, hs, 3 if short else es, n, "therm-device", fmt, one)
    out = section(status, ["therm-device"] + (["therm-device-envy"] if any(e["class"] == 1 for e in ents) else []),
                  version=v, header=hdr, entries=ents, entry_layout="3 bytes" if short else "17 bytes (3b2d1w1d)")
    if not short and es < 17:
        out["note"] = ("entry size %d < 17: stock reads 17 bytes (3b2d1w1d) at each entry, into the next entry; the "
                       "fields past the entry size are reported as stock reads them" % es)
    if bad:
        out.update(status="refused", reason="entries %s have a class whose stock type fails the parse (0x40)" % bad)
    return out

DEVICE2_CLASS = {1: 0x14, 2: 0x15, 3: 0x16, 4: 0x17, 7: 0x1a}

def thermal_device2(b, a, v, hdr):
    hs, es, n = hdr["header_size"], hdr["entry_size"], hdr["entry_count"]
    if hs < 10 or es < 0xc:
        return section("refused", ["therm-device2"], version=v, header=hdr, reason="header < 10 or entry < 12 (stock 0x40)")
    f = {o: x for o, w, x in read(b, a, "6b2w") or []}
    if not f:
        return section("truncated", ["therm-device2"], version=v, header=hdr)
    hdr.update(byte4=f[4], byte5_flags=f[5] & 7, word6=f[6], word8=f[8])

    def one(i, e):
        return {"class": e[0], "stock_type": DEVICE2_CLASS.get(e[0]), "index": e[1], "word2": e[2],
                "unknown": [[4, 4, e[4]], [8, 4, e[8]]]}
    ents, status = rows(b, a, hs, es, n, "therm-device2", "2b1w2d", one)
    return section(status, ["therm-device2"], version=v, header=hdr, entries=ents,
                   note="version 0x2X: positional fields; per-class sub-fields not decoded")

# ---------------------------------------------------------------- Thermal Channel (P+0x48)

def thermal_channel(b, a, devices=None):
    h = head(b, a, "therm-channel")
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if v & 0xf0 == 0x20:
        return thermal_channel2(b, a, v, hdr)
    if v & 0xf0 != 0x10:
        return unsupported(["therm-channel"], "version 0x%02x (0x1X and 0x2X)" % v, version=v)
    if hs < 4:
        return section("refused", ["therm-channel"], version=v, header=hdr, reason="header size %d < 4 (stock 0x40)" % hs)
    if hs < 9:
        return section("refused", ["therm-channel"], version=v, header=hdr,
                       reason="header size %d < 9: stock reads no channel (0x56)" % hs)
    if es < 5:
        return section("refused", ["therm-channel"], version=v, header=hdr,
                       reason="entry size %d < 5 (stock reads 5 bytes per entry and does not check)" % es)
    if not _end(b, a, 9):
        return section("truncated", ["therm-channel"], version=v, header=hdr)
    hdr["unknown"] = [[k, 1, b[a + k]] for k in range(4, 9)]
    devs = (devices or {}).get("entries") if (devices or {}).get("status") in ("decoded", "refused") else None
    bad = []

    def one(i, f):
        r = {"class": f[0]}
        if f[0] != 1:
            r["skipped_by_stock"] = True
            r["unknown"] = [[k, 1, f[k]] for k in range(1, 5)]
            return r
        r.update(device_index=f[1], provider_index=f[2], byte3_low=f[3] & 0xf, byte3_bit4=f[3] >> 4 & 1,
                 byte3_bits5_6=f[3] >> 5 & 3, byte3_bit7=f[3] >> 7, byte4=f[4])
        if r["byte3_low"] > 4 or r["byte3_bit7"]:
            bad.append(i)
        if devs is not None:
            d = next((x for x in devs if x["index"] == f[1]), None)
            r["device_class"] = d["class"] if d else None
        return r
    ents, status = rows(b, a, hs, es, n, "therm-channel", "5b", one)
    out = section(status, ["therm-channel"], version=v, header=hdr, entries=ents)
    if bad:
        out.update(status="refused", reason="entries %s: byte 3 low nibble > 4 or bit 7 set (stock 0x40)" % bad)
    return out

def thermal_channel2(b, a, v, hdr):
    hs, es, n = hdr["header_size"], hdr["entry_size"], hdr["entry_count"]
    if hs < 9 or es < 0xe:
        return section("refused", ["therm-channel2"], version=v, header=hdr, reason="header < 9 or entry < 14 (stock 0x40)")
    f = {o: x for o, w, x in read(b, a, "5b2w") or []}
    if not f:
        return section("truncated", ["therm-channel2"], version=v, header=hdr)
    hdr.update(byte4=f[4], word5=f[5], word7=f[7])

    def one(i, e):
        t = e[0]
        r = {"type": t, "flags": e[1], "d2": e[2], "d6": e[6] if e[1] & 1 else None,
             "d10_halves": [s16(e[10] & 0xffff), s16(e[10] >> 16)] if e[1] & 2 else None}
        if not 1 <= t <= 4:
            r["skipped_by_stock"] = True
        return r
    ents, status = rows(b, a, hs, es, n, "therm-channel2", "2b3d", one)
    return section(status, ["therm-channel2"], version=v, header=hdr, entries=ents,
                   note="version 0x2X: per-type use of the dword at 2 not decoded")

# ---------------------------------------------------------------- Thermal Adjustment (P+0x4c)

def thermal_adjustment(b, a):
    h = head(b, a, "therm-adjust")
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if v & 0xf0 != 0x10:
        return unsupported(["therm-adjust"], "version 0x%02x (only 0x1X)" % v, version=v)
    if hs < 4 or es < 5:
        return section("refused", ["therm-adjust"], version=v, header=hdr, reason="header < 4 (stock 0x40) or entry < 5")
    ents, status = rows(b, a, hs, es, n, "therm-adjust", "1b2w",
                        lambda i, f: {"channel_index": f[0], "word1": f[1], "word3": f[3], "scale": s16(f[1]) / 256,
                                      "offset_c": s16(f[3]) / 256})
    return section(status, ["therm-adjust", "therm-units"], version=v, header=hdr, entries=ents,
                   note="scale = word1 and offset_c = word3 as signed 8.8 numbers; the unit of word3 (degC) is an "
                        "inference from the values")

# ---------------------------------------------------------------- Thermal Policy (P+0x50)

def thermal_policy(b, a):
    h = head(b, a, "therm-policy")
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if v in (0x20, 0x30):
        return unsupported(["therm-policy"], "version 0x%02x: stock parser located, layout not decoded" % v, version=v)
    if v != 0x10:
        return unsupported(["therm-policy"], "version 0x%02x (stock accepts 0x10, 0x20, 0x30)" % v, version=v)
    if hs < 6 or n > 0x10 or es < 0x18:
        return section("refused", ["therm-policy"], version=v, header=hdr,
                       reason="header < 6, more than 16 entries or entry < 0x18 (stock 0x40)")
    if not _end(b, a, hs):
        return section("truncated", ["therm-policy"], version=v, header=hdr)
    hdr.update(byte4=b[a + 4], byte5=b[a + 5], byte6=b[a + 6] if hs >= 7 else None,
               word7=u16(b, a + 7) if hs >= 9 else None, byte9=b[a + 9] if hs >= 10 else None,
               byte10_bits=[b[a + 10] & 1, b[a + 10] >> 1 & 1] if hs >= 11 else None)
    if hdr["word7"] is not None:
        hdr["word7_c"] = hdr["word7"] / 32
    fmt = "2b3w4d" if es < 0x1c else "2b3w5d" if es < 0x28 else "2b3w8d"
    bad = []

    def one(i, f):
        r = {"class": f[0]}
        if f[0] in (0, 2):
            r["skipped_by_stock"] = True
            return r
        if f[0] != 1:
            bad.append(i)
            return r
        d8 = f[8]
        r.update(byte1=f[1], word2=f[2], word4=f[4], word6=f[6], policy_type=d8 >> 28 & 7, d8_bit31=d8 >> 31,
                 d8_low16=d8 & 0xffff, d8_bits16_19=d8 >> 16 & 0xf, d8_bits20_23=d8 >> 20 & 0xf,
                 byte12=f[12] & 0xff, byte13=f[12] >> 8 & 0xff,
                 s16_14_22=[s16(f[12] >> 16), s16(f[16] & 0xffff), s16(f[16] >> 16), s16(f[20] & 0xffff), s16(f[20] >> 16)])
        r.update(limit_rated_c=f[2] / 32, limit_min_c=f[4] / 32, limit_max_c=f[6] / 32, sampling_ms=d8 & 0xffff,
                 offsets_c=[x / 32 for x in r["s16_14_22"]])
        if r["policy_type"] not in (1, 2, 3, 4):
            bad.append(i)
        if 24 in f:
            r.update(d24_low16=f[24] & 0xffff, d24_bit16=f[24] >> 16 & 1, d24_bit17=f[24] >> 17 & 1,
                     d24_bits18_25=f[24] >> 18 & 0xff, d24_bit31=f[24] >> 31)
        if 28 in f:
            r["d28_36"] = [[f[k] >> 16 & 0xff, f[k] & 0xffff] for k in (28, 32, 36)]
            r["d28_36_c"] = [w / 32 for _, w in r["d28_36"]]
        return r
    ents, status = rows(b, a, hs, es, n, "therm-policy", fmt, one)
    out = section(status, ["therm-policy", "therm-units"], version=v, header=hdr, entries=ents,
                  note="the 2b3w4d reader splits bytes 12..23 into dwords; byte 12 / 13 and the five s16 at 14..22 "
                       "are reported from them. Temperatures are in 1/32 degC; offsets_c are added to limit_rated_c. The names "
                       "rated / min / max of word2 / word4 / word6 are an inference from the values")
    if bad:
        out.update(status="refused", reason="entries %s: class other than 0..2 or policy type 0 / 5..7 (stock 0x40)" % bad)
    return out

# ---------------------------------------------------------------- Thermal Monitor (P+0x94)

def thermal_monitor(b, a):
    h = head(b, a, "therm-monitor")
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if v & 0xf0 != 0x10:
        return unsupported(["therm-monitor"], "version 0x%02x (only 0x1X)" % v, version=v)
    if hs < 4 or es < 2:
        return section("refused", ["therm-monitor"], version=v, header=hdr, reason="header < 4 or entry < 2 (stock 0x40)")

    def one(i, f):
        r = {"class": f[0], "byte1": f[1]}
        if f[0] >= 0xc:
            r["skipped_by_stock"] = True
        else:
            r["stock_type"] = f[0] + 1
        return r
    ents, status = rows(b, a, hs, es, n, "therm-monitor", "2b", one)
    return section(status, ["therm-monitor"], version=v, header=hdr, entries=ents)
