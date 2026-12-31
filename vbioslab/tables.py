"""Decoders of tables behind BIT 'P' pointers, by version. Each takes the file bytes and the table's file
offset and returns a section (evidence.py). Reads past the end of the file are refused or reported as
truncation; nothing is read past a size the table header declares, except where the stock reader does.
"""
from container import u8, u16, u32, s32
from evidence import section, unsupported
import domain_identity

def _end(b, a, n):
    return a + n <= len(b)

# ---------------------------------------------------------------- P-state Table 4.0 (P+0x00)

KEPLER_CHIPS = ("GK104", "GK106", "GK107", "GK110", "GK180", "GK208")   # envytools chipsets 0xe4..0x108 (GK210: none)

# Entry byte +0x0b & 3 as Nouveau reads it (nvbios_perfEp), in GT/s.
PERF40_PCIE_GT_S = {0: 5.0, 1: 2.5, 2: 8.0, 3: 2.5}

def _perf40(row, flags):
    """Adds the perf40 readings to a P-state 4.0 row. `flags` is entry byte +0x0b, None when the base entry is too
    short to hold it. A P-state id 0xff entry is unused (Nouveau nvkm_pstate_new skips it): its values are None."""
    used = row["pstate_id"] != 0xff
    code = flags & 3 if used and flags is not None else None
    row["pcie_speed_code"] = code
    row["pcie_speed_gt_s"] = None if code is None else PERF40_PCIE_GT_S[code]
    row["clock_frequencies_mhz"] = [w & 0x3fff for w in row["clock_words"]] if used else None
    if code is not None:
        other = 2.5 if flags & 0x01 else 5.0 if flags & 0x20 else 8.0      # envytools nvbios.c, same byte
        if other != row["pcie_speed_gt_s"]:
            row["pcie_speed_envytools_gt_s"] = other

def pstate40(b, a, family=None, interpretation=domain_identity.R580):
    """P-state Table 4.0 (P+0x00). `interpretation` selects the driver rule for `domains` (the P-state 4.0
    domain-identity layer, domain_identity.pstate40_domains): "r580-178.04" (static 580.178.04 reading, the
    default) or "r470" (the existing kepler.py reader). It is echoed in the result and never chosen silently."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["pstate40"], reason="pointer outside the file")
    if v != 0x40:
        return unsupported(["pstate40"], "version 0x%02x (0x40 here, 0x50 in perf.pstate50)" % v, version=v)
    if not _end(b, a, 6):
        return section("truncated", ["pstate40"], version=v)
    hs, bs, cs, cc, n = b[a + 1:a + 6]
    if hs < 6 or bs == 0 or cs < 2:
        out = section("refused", ["pstate40"], version=v, reason="header %d, base entry %d, clock entry %d" % (hs, bs, cs))
        out["domains"] = domain_identity.pstate40_domains(b, a, interpretation)
        out["evidence"] = out["evidence"] + [k for k in out["domains"]["evidence"] if k not in out["evidence"]]
        return out
    stride, rows, status = bs + cs * cc, [], "decoded"
    mclk_ev = ("pstate40" if family in ("GM107", "GM108") else "pstate40-gm20x" if family in ("GM200", "GM204", "GM206")
               else "pstate40-kepler" if family in KEPLER_CHIPS else None)
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, stride):
            status = "truncated"; break
        row = {"pstate_id": b[e], "p0": b[e] == 0x0f,
               "base_raw": [[k, 1, b[e + k]] for k in range(1, bs)],
               "clock_words": [u16(b, e + bs + k * cs) for k in range(cc)]}
        if bs >= 16 and b[e + 13] & 0x10:                              # `_nv013086rm`: 2b2w1d1w2b1w2b1w1b1d1b3w from 32 bytes
            row["memory_offset_mhz"] = [u16(b, e + 28), u16(b, e + 30)] if bs >= 32 else [0, 0]
        _perf40(row, b[e + 11] if bs >= 12 else None)
        if cc > 3 and mclk_ev:
            row["memory_clock_mhz"] = row["clock_words"][3] & 0x3fff
        rows.append(row)
    ev = ["pstate40"] + (["perf40"] if any(r["clock_frequencies_mhz"] is not None for r in rows) else [])
    ev += [mclk_ev] if mclk_ev in ("pstate40-gm20x", "pstate40-kepler") else []
    out = section(status, ev, version=v, header={"header_size": hs, "base_entry_size": bs, "clock_entry_size": cs,
                                                  "clock_count": cc, "entry_count": n}, entries=rows)
    dom = domain_identity.pstate40_domains(b, a, interpretation)
    out["domains"] = dom
    out["interpretation"] = interpretation
    out["evidence"] = out["evidence"] + [k for k in dom["evidence"] if k not in out["evidence"]]
    p0 = [r for r in rows if r["p0"]]
    if p0 and "memory_clock_mhz" in p0[0]:
        out["p0_memory_clock_mhz"] = p0[0]["memory_clock_mhz"]
    elif not mclk_ev:
        out["note"] = "clock domain 3 as memory clock is established for GM10x (merged), GM20x (pending) and Kepler (public layout) only"
    return out

# ---------------------------------------------------------------- Virtual P-state Table 1.0 (P+0x38)

def vpstate10(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["vpstate10"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["vpstate10"], "version 0x%02x (0x10 here, 0x20 / 0x21 in perf.vpstate2x)" % v, version=v)
    if not _end(b, a, 6) or not _end(b, a, b[a + 1]):
        return section("truncated", ["vpstate10"], version=v)
    hs, bs, ss, sc, n = b[a + 1:a + 6]
    if (bs, ss, sc) != (5, 2, 1) or hs < 0x12:
        return section("refused", ["vpstate10"], version=v,
                       reason="layout base %d, sub %d x %d, header %d (only 5, 2 x 1)" % (bs, ss, sc, hs))
    stride, rows, status = bs + ss * sc, [], "decoded"
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, stride):
            status = "truncated"; break
        rows.append(None if b[e] == 0xff else {"pstate_id": b[e], "clock_raw": u16(b, e + 5) & 0x3fff})
    sel16, sel17 = b[a + 16], b[a + 17]
    out = section(status, ["vpstate10"], version=v, header={"header_size": hs, "entry_count": n,
                  "byte16_vpstate_0x400_selector": sel16, "byte17_slot_0x10_selector": sel17,
                  "unknown": [[k, 1, b[a + k]] for k in range(6, hs) if k not in (16, 17)]}, entries=rows)
    if hs != 0x17:
        out["note"] = ("header size 0x%02x: nvdriver master accepts 0x17 only; entries placed at table + header size "
                       "(inference)" % hs)
    if sel16 == 0 and rows and rows[0]:
        out["vpstate_0x400"] = {"row": 0, "clock_raw": rows[0]["clock_raw"], "khz_as_master": rows[0]["clock_raw"] * 500,
                                "evidence": ["vpstate10"]}
    elif sel16 < len(rows) and rows[sel16]:
        out["vpstate_0x400"] = {"row": sel16, "clock_raw": rows[sel16]["clock_raw"], "evidence": ["vpstate10-row"]}
        out["evidence"].append("vpstate10-row")
    return out

# ---------------------------------------------------------------- Voltage map 0x20 (P+0x20)

def _limit(raw):
    low = raw & 0x3fffff
    return low - 0x400000 if low & 0x200000 else low

def vmap20(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["vmap20"], reason="pointer outside the file")
    if v != 0x20:
        return unsupported(["vmap20"], "version 0x%02x (0x20 here, 0x1X and 0x30 in power.py)" % v, version=v)
    hs = u8(b, a + 1)
    if hs is None or not _end(b, a, 9):
        return section("truncated", ["vmap20"], version=v)
    es, n = b[a + 2], b[a + 3]
    if hs < 9 or es < 0x22:
        return section("refused", ["vmap20"], version=v, reason="header %d < 9 or entry %d < 0x22" % (hs, es))
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "byte4": b[a + 4], "word5": u16(b, a + 5),
           "byte7": b[a + 7], "byte8": b[a + 8]}
    for k, off, w, need in (("byte9", 9, 1, 10), ("word10", 10, 2, 12), ("byte12", 12, 1, 13), ("word13", 13, 2, 15)):
        if hs >= need:
            val = u8(b, a + off) if w == 1 else u16(b, a + off)
            if val is None:
                return section("truncated", ["vmap20"], version=v, header=hdr)
            hdr[k] = val
    hdr["limit_entries"] = [x if x is not None and x != 0xff else None for x in (hdr["byte7"], hdr["byte8"], hdr.get("byte12"))]
    hdr["speedo_override"] = hdr.get("word10") or None
    rows, read = [], 38 if es >= 0x26 else 34
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, read):
            return section("truncated", ["vmap20"], version=v, header=hdr, entries=rows)
        mode, d = b[e] & 0x1f, [u32(b, e + 2 + 4 * k) for k in range(8)]
        if mode > 3:
            return section("refused", ["vmap20"], version=v, header=hdr, reason="entry %d mode %d (stock rejects the table)" % (i, mode))
        sd = [x - (1 << 32) if x & 0x80000000 else x for x in d]
        coef = sd[2:5] if mode in (0, 2) else sd[2:8] if mode == 1 else [d[2] & 0xffff]
        rows.append({"mode": mode, "link": b[e + 1], "min": _limit(d[0]), "max": _limit(d[1]), "coefficients": coef})
    return section("decoded", ["vmap20", "vmap20-header"], version=v, header=hdr, entries=rows)

def _rsq(v, shift):
    sq = (v * v) & 0xffffffff
    return (sq >> shift) + ((sq >> (shift - 1)) & 1)

def _i32(x):
    x &= 0xffffffff
    return x - (1 << 32) if x & 0x80000000 else x

def _i64(x):
    x &= (1 << 64) - 1
    return x - (1 << 64) if x >> 63 else x

def _div0(a, n):                      # signed division toward zero
    q = abs(a) // abs(n)
    return q if (a >= 0) == (n > 0) else -q

def vmap20_mode0(c, S):
    """uV of a mode 0 entry's coefficients at speed value S."""
    sq = _div0(_i64(_i64(c[2] * S) * S + 5000), 10000)
    return _i32(_div0(_i64(S * c[1] + sq + c[0] + 5), 10))

def vmap20_mode1(c, S, t, t2):
    """uV of a mode 1 entry's coefficients at speed value S; t: the temperature in 8.8 degrees C, t2: its square as stock rounds it."""
    base = _i32(_i32(c[1] * _i32(S)) + _i32(c[4] * _i32(_rsq(S, 12))) + c[0])
    prod = _i32(t * _i32(S))
    st = prod >> 8
    if prod & 0x80:
        st += -1 if prod < 0 else 1
    total = _i32(_i32(t2 * c[5]) + _i32(st * c[3]) + _i32(t * c[2]) + base)
    frac = ((total & 0xffffffff) << 8) & 0xffffffff
    micro = frac // 4295 + (1 if frac % 4295 > 2147 else 0)
    return _i32(_i32((total >> 24) * 1000000) + micro)

def vmap20_evaluate(table, fuse_speedo, fuse_version, temperature, mode2_enabled=False, only=None):
    """Pure evaluation of a decoded vmap20 section with caller-supplied inputs (pending #1444). `temperature`
    is ("reading", signed 8.8 deg C), ("fixed",) for 127.0 C or ("none",). Returns {"speedo", "evaluates",
    "entries": [entry uV], "chains": [chain uV, unrounded]} with None where evaluation is refused. This is
    arithmetic on table fields; it is not a physical limit and selects no entry for any clock. `only`: the entries to
    evaluate; the others stay None."""
    hdr, rows = table["header"], table["entries"]
    n, w10 = hdr["entry_count"], hdr.get("word10") or 0
    S = w10 if w10 else fuse_speedo
    evaluates = bool(w10) or fuse_version == hdr["byte4"] & 7

    def chain_ok(i):
        k = 0
        while i != 0xff:
            k += 1
            if k > 5 or i >= n: return False
            i = rows[i]["link"]
        return True
    if not all(chain_ok(i) for i in range(n)):
        return {"speedo": S, "evaluates": evaluates, "refused": "a chain longer than 5 entries or a link to no entry"}

    t = _i32(temperature[1]) if temperature[0] == "reading" else 0x7f00 if temperature[0] == "fixed" else 0
    t2 = _i32(_rsq(t & 0xffffffff, 16))

    budget = [0]
    def entry(i, depth):
        budget[0] += 1
        if budget[0] > 256: return None
        r = rows[i]; mid = _div0(r["min"] + r["max"], 2)
        if not evaluates: return mid
        m, c = r["mode"], r["coefficients"]
        if m == 0 or (m == 2 and mode2_enabled): val = vmap20_mode0(c, S)
        elif m == 2: val = 0
        elif m == 1: val = vmap20_mode1(c, S, t, t2)
        else:
            x, y = c[0] & 0xff, c[0] >> 8
            if x >= n or y >= n: val = mid
            else:
                if depth + 1 > 8: return None
                p, q = chain(x, depth + 1), chain(y, depth + 1)
                if p is None or q is None: return None
                val = max(max(min(p, 2**31 - 1), -2**31), max(min(q, 2**31 - 1), -2**31))
        return min(max(val, r["min"]), r["max"])

    def chain(i, depth):
        s = 0
        while i != 0xff:
            v = entry(i, depth)
            if v is None: return None
            s += v; i = rows[i]["link"]
        return s

    ents, chs = [], []
    for i in range(n):
        if only is not None and i not in only:
            ents.append(None); chs.append(None); continue
        budget[0] = 0; ents.append(entry(i, 0))
        budget[0] = 0; s = chain(i, 0)
        chs.append(None if s is None else min(max(s, 0), 0xffffffff))
    return {"speedo": S, "evaluates": evaluates, "entries": ents, "chains": chs, "evidence": ["vmap20-eval"]}

# ---------------------------------------------------------------- Thermal records (P+0x10)

def thermal(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["thermal"], reason="pointer outside the file")
    if not _end(b, a, 4):
        return section("truncated", ["thermal"], version=v)
    hs, rs, n = b[a + 1:a + 4]
    if v < 0x20 or hs < 4 or n > 80:
        return section("refused", ["thermal"], version=v, reason="version < 0x20, header < 4 or more than 80 records")
    recs, end = [], "declared"
    for i in range(n):
        r = a + hs + rs * i
        if not _end(b, r, 3):
            end = "truncated"; break
        if b[r] == 0xfe:
            end = "end id 0xfe"; break
        recs.append([b[r], u16(b, r + 1)])
    if not recs:
        return section("refused", ["thermal"], version=v, reason="no record before the end")
    return section("truncated" if end == "truncated" else "decoded", ["thermal"], version=v,
                   header={"header_size": hs, "record_size": rs, "declared": n}, end=end, records=recs)

# ---------------------------------------------------------------- Power policy (P+0x2c)

# 3.x, stock _nv013040rm: the class is (entry byte 0x42 << 4 | byte 0 & 0xf), cut to 8 bits; entries of fewer than 0x43 bytes
# have no byte 0x42. Stock skips classes 0 and 7, builds the classes below and rejects the whole table for any other.
PP3_CLASS_HIGH = 0x42
PP3_CLASSES = frozenset((1, 2, 3, 4, 5, 6, 8, 9, 10, 0x10, 0x11, 0x12, 0x13))

def power_policy(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["pp20", "pp3x"], reason="pointer outside the file")
    fam = v & 0xf0
    if fam == 0x10:
        return unsupported(["pp20"], "version 0x%02x: stock parses nothing for 0x1X" % v, version=v)
    if fam not in (0x20, 0x30):
        return unsupported(["pp20", "pp3x"], "version 0x%02x (only 0x2X and 0x3X)" % v, version=v)
    key = "pp20" if fam == 0x20 else "pp3x"
    if not _end(b, a, 4):
        return section("truncated", [key], version=v)
    hs, es, n = b[a + 1:a + 4]
    if fam == 0x20:
        if hs < 7 or es < 22:
            return section("refused", [key], version=v, reason="header %d < 7 or entry %d < 22" % (hs, es))
        idx = u8(b, a + 9) if hs > 10 else None
        hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "tgp_index": idx,
               "unknown": [[4, 2, u16(b, a + 4)]] + [[k, 1, u8(b, a + k)] for k in (6, 7, 8, 0x0a) if k < hs]}
    else:
        if hs <= 0x0a or es < 14 or n == 0 or n > 32:
            return section("refused", [key], version=v, reason="header %d, entry %d, count %d" % (hs, es, n))
        idx = u8(b, a + 0x0a)
        hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "tgp_index": idx,
               "unknown": [[0x0b, 1, u8(b, a + 0x0b)]] if hs > 0x0b else []}
    if not _end(b, a, hs):
        return section("truncated", [key], version=v, header=hdr)
    rows, status = [], "decoded"
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, es):
            status = "truncated"; break
        cls = b[e] & 0xf
        if fam == 0x30 and es > PP3_CLASS_HIGH:
            cls = (b[e + PP3_CLASS_HIGH] << 4 | cls) & 0xff
        skipped = cls in (0, 7)
        if (cls >= 10 if fam == 0x20 else not (skipped or cls in PP3_CLASSES)):
            return section("refused", [key], version=v, header=hdr, reason="entry %d class %d (stock rejects the table)" % (i, cls))
        rows.append({"class": cls, "flag_bit4": b[e] >> 4 & 1, "byte1": b[e + 1], "min": u32(b, e + 2),
                     "rated": u32(b, e + 6), "max": u32(b, e + 10), "skipped_by_stock": skipped})
    out = section(status, [key, "pp-unit"], version=v, header=hdr, entries=rows)
    if idx is not None and idx < len(rows) and rows[idx]["skipped_by_stock"]:
        out["tgp_mw"] = None
        out["note"] = "TGP index 0x%02x names an entry of class %d, which stock skips: no TGP policy" % (idx, rows[idx]["class"])
    elif idx is not None and idx < len(rows):
        t = rows[idx]
        out["tgp_mw"] = {"min": t["min"], "rated": t["rated"], "max": t["max"], "class": t["class"]}
        if not t["min"] <= t["rated"] <= t["max"]:
            out["tgp_mw"]["flag"] = "limits not ordered"
    elif idx is not None:
        out["tgp_mw"] = None
        out["note"] = "TGP index 0x%02x >= entry count: no TGP policy" % idx
    return out

# ---------------------------------------------------------------- PERF TEST SPEC (P+0x44)

def perf_test_spec(b, a):
    if not _end(b, a, 2):
        return section("absent", ["pts"], reason="pointer outside the file")
    v, hs = b[a], b[a + 1]
    if hs < 13:
        return section("refused", ["pts"], version=v, reason="header size %d < 13 (stock writes nothing)" % hs)
    n = 14 if hs >= 14 else 13
    if not _end(b, a, n):
        return section("truncated", ["pts"], version=v)
    raw = [[2, 1, b[a + 2]], [3, 2, u16(b, a + 3)], [5, 4, u32(b, a + 5)]] + [[k, 1, b[a + k]] for k in range(9, n)]
    return section("decoded", ["pts"], version=v, header_size=hs, fields_positional=raw,
                   note="version byte not checked by stock; positional fields, meanings not derived")

# ---------------------------------------------------------------- Factory OC (P+0x98), pending #1451

def factory_oc(b, a):
    if not _end(b, a, 6):
        return section("absent", ["foc"], reason="pointer outside the file")
    v, hs, e1, n1, e2, n2 = b[a:a + 6]
    if v != 0x10:
        return unsupported(["foc"], "version 0x%02x (only 0x10)" % v, version=v)
    if hs < 6 or n1 > 32 or n2 > 32 or (n1 and e1 < 5) or (n2 and e2 < 5):
        return section("refused", ["foc"], version=v, reason="header or section sizes")
    s1, s2 = a + hs, a + hs + n1 * e1
    if not _end(b, s2, n2 * e2):
        return section("truncated", ["foc"], version=v)
    return section("decoded", ["foc"], version=v,
                   section1=[[b[s1 + i * e1], s32(b, s1 + i * e1 + 1)] for i in range(n1)],
                   section2=[[b[s2 + i * e2], u32(b, s2 + i * e2 + 1)] for i in range(n2)],
                   note="[flag byte, value]; section 1 signed kHz deltas, section 2 kHz targets per #1451; not applied")
