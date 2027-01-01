"""Decoders of the Pascal/Volta performance tables and of the clock tables: Clocks table (BIT 'C' v2 dword 2),
P-state Table 5.0, Virtual P-state Table 2.x, Factory OC semantics, Boost ('P'+0x30) and CSTEP ('P'+0x34).
Each decoder is version-checked and bounded by the table's header and the file; fields without an established
meaning stay raw as [offset, width, value]. See evidence.py for the source of every rule.
"""
import struct
from container import u8, u16, u32
from evidence import section, unsupported

def _end(b, a, n):
    return 0 <= a and a + n <= len(b)

def _s16(v):
    return v - 0x10000 if v & 0x8000 else v

# clocksHAL (Clocks table header +4) -> (domain 0 clock, kHz per MHz of domain 0, MCLK clock index); nvdriver master
HAL = {0: ("GPC2CLK", 500, 3), 1: ("GPC2CLK", 500, 3), 2: ("GPC2CLK", 500, 2)} | {h: ("GPCCLK", 1000, 2) for h in range(3, 10)}
# clocksHAL 2: clock index -> domain (pending #530 gp107_clock_domains.rs; names of the API masks in master gpu.rs)
HAL2_NAMES = ("GPC2CLK", "XBAR2CLK", "MCLK", "SYS2CLK", "HUB2CLK", "0x100000", "PWRCLK", "0x40", "PCIEGENCLK")
USAGE = {0: "FIXED", 1: "MASTER", 2: "SLAVE"}

# ---------------------------------------------------------------- Clocks table ('C' v2 +0x08)

def clock_domains(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["clkdom"], reason="pointer outside the file")
    if v not in (0x10, 0x35):
        return unsupported(["clkdom"], "version 0x%02x (0x10 and 0x35 only)" % v, version=v)
    if not _end(b, a, 5):
        return section("truncated", ["clkdom"], version=v)
    hs, es, n, hal = b[a + 1:a + 5]
    if hs < 5:
        return section("refused", ["clkdom"], version=v, reason="header size %d < 5" % hs)
    if not _end(b, a, hs):
        return section("truncated", ["clkdom"], version=v)
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "clocks_hal": hal,
           "sampling_period_ms": u16(b, a + 5) if hs >= 7 else None,
           "unknown": [[k, 1, b[a + k]] for k in range(7, hs)]}
    out = section("decoded", ["clkdom"], version=v, header=hdr)
    if hal in HAL:
        d0, scale, mi = HAL[hal]
        out["hal"] = {"domain0": d0, "domain0_khz_per_mhz": scale, "mclk_index": mi, "evidence": ["clkdom"]}
    else:
        out["note"] = "clocksHAL %d: nvdriver master accepts 0..9 only" % hal
    if es < 9 or n > 32:
        out["entries_note"] = "entry size %d < 9 or more than 32 entries: entries not decoded" % es
        return out
    rows, names = [], HAL2_NAMES if hal == 2 and v == 0x10 else None
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, es):
            out["status"] = "truncated"; break
        use = b[e] & 0x1f
        row = {"usage": USAGE.get(use, use), "usage_raw": b[e]}
        if use != 0:
            row["programming_first"], row["programming_last"] = b[e + 1], b[e + 2]
        if use == 1:
            row["oc_delta_min_mhz"], row["oc_delta_max_mhz"] = _s16(u16(b, e + 3)), _s16(u16(b, e + 5))
        elif use == 2:
            row["master_index"] = b[e + 3] & 0x0f
        elif use == 0:
            row["fixed_mhz"] = u16(b, e + 3)
        known = {0: (3, 4), 1: (3, 4, 5, 6, 7, 8), 2: (3, 7, 8)}.get(use, ())
        if use in (1, 2):                                # the order in which the domains are set, for each of the two voltage limits
            w = u16(b, e + 7)
            row["order_noise_unaware"], row["order_noise_aware"], row["force_noise_unaware_order"] = w & 0xf, w >> 4 & 0xf, bool(w >> 8 & 1)
        row["unknown"] = [[k, 1, b[e + k]] for k in range(1 if use == 0 else 3, es) if k not in known]
        if names and i < len(names):
            row["domain"] = names[i]
        rows.append(row)
    out["entries"] = rows
    out["evidence"] = out["evidence"] + ["clkdom-entry", "nvgpu-names"] + (["clkdom-hal2"] if names else [])
    return out

def hal_of(cd):
    """(domain 0 name, kHz per MHz, MCLK index) of a decoded Clocks table, or None."""
    h = (cd or {}).get("hal")
    return (h["domain0"], h["domain0_khz_per_mhz"], h["mclk_index"]) if h else None

# ---------------------------------------------------------------- P-state Table 5.0 ('P'+0x00)

GPC_KHZ, MCLK_KHZ = (100000, 3500000), (100000, 10000000)        # nvdriver master range checks

def pstate50(b, a, cd=None):
    v = u8(b, a)
    if v is None:
        return section("absent", ["pstate50"], reason="pointer outside the file")
    if v != 0x50:
        return unsupported(["pstate50"], "version 0x%02x (only 0x50)" % v, version=v)
    if not _end(b, a, 10):
        return section("truncated", ["pstate50"], version=v)
    hs, bs, n, cs, cc = b[a + 1:a + 6]
    if hs < 10 or bs < 2 or n > 16 or cs < 6 or cc > 32:
        return section("refused", ["pstate50"], version=v, reason="header %d, base %d, count %d, clock entry %d x %d "
                       "(nvdriver: header >= 10, base >= 2, count <= 16, clock entry >= 6, clocks <= 32)" % (hs, bs, n, cs, cc))
    hdr = {"header_size": hs, "base_entry_size": bs, "entry_count": n, "clock_entry_size": cs, "clock_count": cc,
           "boot_level": b[a + 7], "cpi_support_level": b[a + 8], "cpi_features": b[a + 9], "unknown": [[6, 1, b[a + 6]]] + [[k, 1, b[a + k]] for k in range(10, hs)]}
    stride, rows, status = bs + cs * cc, [], "decoded"
    hal = hal_of(cd)
    names = [r.get("domain") for r in (cd or {}).get("entries", [])]
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, stride):
            status = "truncated"; break
        clocks = []
        for k in range(cc):
            c = e + bs + k * cs
            w, d = u16(b, c), u32(b, c + 2)
            clk = {"nominal_mhz": w & 0x3fff, "min_mhz": d & 0x3fff, "max_mhz": d >> 14 & 0x3fff,
                   "unknown": [[0, 2, w >> 14], [2, 4, d >> 28]] + [[j, 1, b[c + j]] for j in range(6, cs)]}
            if k < len(names) and names[k]:
                clk["domain"] = names[k]
            clocks.append(clk)
        lvl = b[e]
        rows.append({"level": lvl, "p0": lvl == 0x0f, "pstate": 0xf - lvl if lvl <= 0xf else None, "unused": lvl == 0xff,
                     "lpwr_index": b[e + 2] if bs > 2 else None, "base_raw": [[k, 1, b[e + k]] for k in range(1, bs)], "clocks": clocks})
    ev = ["pstate50", "pstate50-min"]
    out = section(status, ev, version=v, header=hdr, entries=rows)
    p0 = next((r for r in rows if r["p0"]), None)
    if p0 and hal and cc > max(0, hal[2]):
        g, m = p0["clocks"][0], p0["clocks"][hal[2]]
        mclk = max(m["nominal_mhz"], m["max_mhz"])
        out["p0"] = {"domain0": hal[0], "domain0_nominal_mhz": g["nominal_mhz"], "domain0_max_mhz": g["max_mhz"],
                     "gpc_nominal_khz": g["nominal_mhz"] * hal[1], "gpc_max_khz": g["max_mhz"] * hal[1],
                     "mclk_index": hal[2], "mclk_mhz": mclk, "evidence": ["pstate50", "clkdom"]}
        bad = [k for k, (x, lim) in (("gpc_max_khz", (g["max_mhz"] * hal[1], GPC_KHZ)), ("mclk_khz", (mclk * 1000, MCLK_KHZ)))
               if not lim[0] <= x <= lim[1]]
        if bad:
            out["p0"]["flag"] = "outside the nvdriver range: " + ", ".join(bad)
    elif p0:
        out["note"] = "no decoded Clocks table with a known clocksHAL: P0 domains not named"
    return out

# ---------------------------------------------------------------- Virtual P-state Table 2.x ('P'+0x38)

VP_INDEX = ((6, "rated_tdp", "vpstate2x-code"), (7, "turbo_boost", "vpstate2x"), (8, "boost", "vpstate2x-code"),
            (11, "cuda_max", "vpstate2x-code"))

def vpstate2x(b, a, cd=None):
    v = u8(b, a)
    if v is None:
        return section("absent", ["vpstate2x"], reason="pointer outside the file")
    if v not in (0x20, 0x21):
        return unsupported(["vpstate2x"], "version 0x%02x (0x20, 0x21)" % v, version=v)
    if not _end(b, a, 11) or not _end(b, a, b[a + 1]):
        return section("truncated", ["vpstate2x"], version=v)
    hs, bs, n, cs, cc = b[a + 1:a + 6]
    if hs < 11 or bs < 1 or n > 32 or cs < 4 or cc > 32:
        return section("refused", ["vpstate2x"], version=v, reason="header %d, base %d, count %d, clock entry %d x %d "
                       "(nvdriver: header >= 11, base >= 1, count <= 32, clock entry >= 4, clocks <= 32)" % (hs, bs, n, cs, cc))
    idx = {name: b[a + o] for o, name, _ in VP_INDEX if o < hs}
    hdr = {"header_size": hs, "base_entry_size": bs, "entry_count": n, "clock_entry_size": cs, "clock_count": cc,
           "indices": idx, "unknown": [[k, 1, b[a + k]] for k in range(9, hs) if k != 11]}
    stride, rows, status = bs + cs * cc, [], "decoded"
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, stride):
            status = "truncated"; break
        ds = [u32(b, e + bs + k * cs) for k in range(cc)]
        rows.append({"level": b[e], "clock_mhz": [d & 0x3fff for d in ds], "second_field_raw": [d >> 14 & 0x3fff for d in ds],
                     "unknown": [[k, 1, b[e + k]] for k in range(1, bs)] + [[bs + k * cs, 4, d >> 28] for k, d in enumerate(ds) if d >> 28]})
    out = section(status, ["vpstate2x", "vpstate2x-code"], version=v, header=hdr, entries=rows)
    hal = hal_of(cd)
    div2 = hal is not None and hal[1] == 500
    sem = {}
    for o, name, ev in VP_INDEX:
        i = idx.get(name)
        if i is None or i >= len(rows) or cc == 0:
            sem[name] = None; continue
        r = rows[i]
        valid = 1 <= r["level"] <= 15 if (v == 0x20 and div2) else r["level"] != 0xff
        sem[name] = {"row": i, "level": r["level"], "valid": valid, "domain0_mhz": r["clock_mhz"][0], "evidence": [ev]}
        if hal:
            sem[name]["domain0"] = hal[0]; sem[name]["khz"] = r["clock_mhz"][0] * hal[1]
            if name == "turbo_boost" and div2 and not GPC_KHZ[0] <= sem[name]["khz"] <= GPC_KHZ[1]:
                sem[name]["valid"] = False
                sem[name]["flag"] = "outside 100000..3500000 kHz: nvdriver drops it (#786)"
    out["semantic"] = sem
    t = sem.get("turbo_boost")
    if t and t["valid"]:
        out["vpstate_0x400"] = dict(t)
    else:
        out["note"] = "TURBO_BOOST (byte 7) names no valid row: stock answers NOT_SUPPORTED for vP-state 0x400 (#797)"
    return out

# ---------------------------------------------------------------- Factory OC semantics ('P'+0x98), pending #1451

def factory_oc_semantics(foc, cd=None):
    """Adds the #1451 reading to a decoded factory_oc section (in place)."""
    if foc.get("status") != "decoded":
        return foc
    s1, s2 = foc["section1"], foc["section2"]
    used = lambda s, i: s[i][1] if i < len(s) and s[i][0] == 1 else None
    hal = hal_of(cd)
    sem = {"gpc_delta_khz": used(s1, 0), "factory_base_khz": used(s2, 0), "factory_boost_khz": used(s2, 1),
           "flag_is_value_nonzero": all((f == 1) == (x != 0) for f, x in s1 + s2), "evidence": ["foc-1451"]}
    if hal:
        sem["clock"] = hal[0]
    if sem["gpc_delta_khz"] is not None and sem["factory_base_khz"] is not None:
        sem["base_minus_delta_khz"] = sem["factory_base_khz"] - sem["gpc_delta_khz"]
        sem["evidence"].append("foc-reference")
    ents = (cd or {}).get("entries")
    if ents and hal and (cd["header"]["entry_size"] >= 7):
        masters = [i for i, r in enumerate(ents) if r["usage"] == "MASTER" and (r["oc_delta_min_mhz"] or r["oc_delta_max_mhz"])]
        sem["section1_domains"] = masters[:len(s1)]
        if hal[2] in masters:
            k = masters.index(hal[2])
            d = used(s1, k)
            r = ents[hal[2]]
            sem["mclk_delta_khz"] = d
            if d is not None and not r["oc_delta_min_mhz"] * 1000 <= d <= r["oc_delta_max_mhz"] * 1000:
                sem["mclk_delta_flag"] = "outside the Clocks table delta range (#1451 does not apply it)"
    foc["semantic"] = sem
    foc["evidence"] = foc["evidence"] + [k for k in sem["evidence"] if k not in foc["evidence"]]
    return foc

# ---------------------------------------------------------------- Boost ('P'+0x30, 0x11) and CSTEP ('P'+0x34, 0x10)

def _level(w):
    return {"word": w, "level": w >> 5 & 0x1f, "domain_index": w & 0x1f}

MHZ_2X = "MHz of clock domain 0 (core) is GPC2CLK on Kepler and Maxwell: twice the GPC clock"

def boost(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["boost"], reason="pointer outside the file")
    if v != 0x11:
        return unsupported(["boost"], "version 0x%02x (only 0x11)" % v, version=v)
    if not _end(b, a, 6):
        return section("truncated", ["boost"], version=v)
    hs, rl, ss, sn, n = b[a + 1:a + 6]
    if hs < 6 or rl < 6 or (sn and ss < 6):
        return section("refused", ["boost"], version=v, reason="header %d, row %d, sub-entry %d" % (hs, rl, ss))
    stride, rows, status = rl + ss * sn, [], "decoded"
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, stride):
            status = "truncated"; break
        subs = [dict(domain=b[s], percent=b[s + 1], min_mhz=u16(b, s + 2), max_mhz=u16(b, s + 4))
                for s in (e + rl + j * ss for j in range(sn))]
        rows.append(dict(_level(u16(b, e)), min_mhz=u16(b, e + 2), max_mhz=u16(b, e + 4), sub_entries=subs))
    return section(status, ["boost", "boost-1361", "mhz-2x"], version=v, note=MHZ_2X, header={"header_size": hs, "row_size": rl,
                   "sub_entry_size": ss, "sub_entry_count": sn, "row_count": n}, rows=rows)

def cstep(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["cstep"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["cstep"], "version 0x%02x (only 0x10)" % v, version=v)
    if not _end(b, a, 6):
        return section("truncated", ["cstep"], version=v)
    hs, isz, icn, esz, ecn = b[a + 1:a + 6]
    if hs < 6 or (icn and isz < 4) or (ecn and esz < 5):
        return section("refused", ["cstep"], version=v, reason="header %d, index record %d, entry %d" % (hs, isz, esz))
    eb = a + hs + icn * isz
    if not _end(b, eb, ecn * esz) or not _end(b, a, hs):
        return section("truncated", ["cstep"], version=v)
    own = hs > 6 and isz > 7 and b[a + 6] & 1                      # each index record has its own clock offset range (`_nv000250rm`)
    idx = [dict(_level(u16(b, r)), first_entry=b[r + 2], last_entry=b[r + 3], **({"offset_mhz": list(struct.unpack_from("<2h", b, r + 4))} if own else {}))
           for r in (a + hs + i * isz for i in range(icn))]
    ents = [{"index": i, "mhz": u16(b, e), "voltage_map_entry": b[e + 4], "step_code": b[e + 2], "step_flags": b[e + 3] & 3,
             "unknown": [[2, 1, b[e + 2]], [3, 1, b[e + 3]]]}
            for i, e in enumerate(eb + j * esz for j in range(ecn)) if u16(b, e)]
    return section("decoded", ["cstep", "cstep-1361", "cstep-step", "mhz-2x"] + (["cstep-offset"] if own else []), version=v, note=MHZ_2X, header={"header_size": hs, "index_size": isz,
                   "index_count": icn, "entry_size": esz, "entry_count": ecn,
                   "unknown": [[k, 1, b[a + k]] for k in range(6, hs)]}, index=idx, entries=ents)
