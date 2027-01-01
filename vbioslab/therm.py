"""Thermal tables behind BIT 'P' version 2 on Kepler (GK11x and later) to Volta: Thermal Device (P+0x14), Thermal
Channel (P+0x48), Thermal Adjustment (P+0x4c), Thermal Policy (P+0x50) and Thermal Monitor (P+0x94). On Pascal
and Volta 'P'+0x10 (the older thermal table) is zero; these five tables carry the thermal configuration.

Layouts follow the stock 580.178.04 parsers read for this release (evidence.py "therm-*" keys): offsets, widths,
version and size checks, and the entry types the parser accepts. Names of the types and units are not derived;
the decoders report values as stored, with the stock parser's internal type where it maps one.
"""
import re
from container import u8, u16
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

CHANNEL_TYPE = ("GPU_AVG", "GPU_MAX", "BOARD", "MEMORY", "PWR_SUPPLY")      # byte 3 bits 3:0; header bytes 4 to 8 name the first channel of each type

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
    hdr["primary_channels"] = {t: None if b[a + 4 + k] == 0xff else b[a + 4 + k] for k, t in enumerate(CHANNEL_TYPE)}
    devs = (devices or {}).get("entries") if (devices or {}).get("status") in ("decoded", "refused") else None
    bad = []

    def one(i, f):
        r = {"class": f[0]}
        if f[0] != 1:
            r["skipped_by_stock"] = True
            return r
        kind = f[3] & 0xf
        r.update(device_index=f[1], provider_index=f[2], channel_type=CHANNEL_TYPE[kind] if kind < 5 else kind,
                 location=("internal", "external")[f[3] >> 4 & 1], target_gpu=f[3] >> 5 & 3, flags=f[4])
        if kind > 4 or f[3] >> 7:
            bad.append(i)
        if devs is not None:
            d = next((x for x in devs if x["index"] == f[1]), None)
            r["device_class"] = d["class"] if d else None
        return r
    ents, status = rows(b, a, hs, es, n, "therm-channel", "5b", one)
    out = section(status, ["therm-channel", "therm-channel-names"], version=v, header=hdr, entries=ents)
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
                   note="scale = word1 and offset_c = word3 as signed 8.8 numbers")

# ---------------------------------------------------------------- Thermal Policy (P+0x50)

POLICY_TYPES = {1: "vpstate", 2: "vf_point", 3: "voltage", 4: "power_limit"}      # what one step of the policy changes
THRESHOLDS = ("lowest_above", "steps_down_above", "one_step_down_above", "hold_from", "release_below")
POWER_POLICY = {0: "power_target_index", 1: "power_target_floor_index"}             # field of the power policy header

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
    index = lambda at: None if hs <= at or b[a + at] == 0xff else b[a + at]
    hdr.update(acoustic_policy_index=index(4), platform_request_policy_index=index(5), memory_policy_index=index(6),
               hotspot_offset_c=u16(b, a + 7) / 32 if hs >= 9 else None, slowdown_policy_index=index(9),
               unknown=[[10, 1, b[a + 10]]] if hs >= 11 else [])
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
        kind, d24, unknown = d8 >> 28 & 7, f.get(24, 0), [[12, 1, f[12] & 0xff], [13, 1, f[12] >> 8 & 0xff]]
        offsets = [s16(f[12] >> 16), s16(f[16] & 0xffff), s16(f[16] >> 16), s16(f[20] & 0xffff), s16(f[20] >> 16)]
        r.update(thermal_channel_index=f[1], policy_type=kind, changes=POLICY_TYPES.get(kind), limit_rated_c=f[2] / 32, limit_min_c=f[4] / 32,
                 limit_max_c=f[6] / 32, sampling_ms=d8 & 0xffff, steps_down=d8 >> 16 & 0xf, steps_up=d8 >> 20 & 0xf, offsets_c=[x / 32 for x in offsets],
                 thresholds_c={k: (f[2] + x) / 32 for k, x in zip(THRESHOLDS, offsets)})
        if kind not in POLICY_TYPES or offsets != sorted(offsets, reverse=True):
            bad.append(i)
        curve = 28 in f and d24 >> 31
        if kind == 4:
            # 0 = by the two bits; 1, 2, 3 = mode 0, 1, 2. Stock looks at the selector on some chips only
            r.update(power_step_mw=d24 & 0xffff, power_policy=POWER_POLICY[int(bool(d8 >> 31 or curve))])
            if d24 >> 18 & 0xff:
                unknown.append(["24 bits 18..25", 1, d24 >> 18 & 0xff])
        else:
            r["not_below_base_clock"] = bool(d8 >> 31)
            if kind == 3:
                r["voltage_step_uv"] = d24 & 0xffff
            elif d24 & 0xffff:
                unknown.append([24, 2, d24 & 0xffff])
        if d24 >> 16 & 3:
            unknown.append(["24 bits 16..17", 1, d24 >> 16 & 3])
        if curve:
            r["curve"] = [{"vpstate_index": f[k] >> 16 & 0xff, "temp_c": (f[k] & 0xffff) / 32} for k in (28, 32, 36)]
        return dict(r, unknown=unknown)
    ents, status = rows(b, a, hs, es, n, "therm-policy", fmt, one)
    out = section(status, ["therm-policy", "therm-units", "therm-policy-use", "therm-policy-roles"], version=v, header=hdr, entries=ents,
                  note="limit_min_c, limit_rated_c and limit_max_c are the minimum, default and maximum that stock's control 0x2080852a gives. "
                       "thresholds_c = limit_rated_c + offsets_c")
    if bad:
        out.update(status="refused", reason="entries %s: class other than 0..2, policy type 0 or 5..7, or thresholds that are not in falling order" % bad)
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
