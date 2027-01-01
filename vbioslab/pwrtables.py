"""Voltage Policy (BIT 'P'+0x70), Power Topology (P+0x3c) and Power Leakage (P+0x40) tables.

Layouts follow the stock 580.178.04 parsers read for this release (evidence.py "vpol", "ptopo", "pleak"): offsets,
widths, version and size checks, the entry types each parser accepts and how it routes each field. Names of the
types and the physical meaning of the fields are not derived; fields are reported by offset as stored, with the
stock parser's internal type.
"""
import math, struct
from container import u8
from evidence import section, unsupported
from therm import head, rows, _end

# ---------------------------------------------------------------- Voltage Policy (P+0x70)

VPOL2_TYPE = {0: 7, 1: 5, 2: 8, 3: 1}        # .rodata 0x05d698b0 = [07 05 08 01]

def rail_window(policy, vfe):
    """Adds `slave_minus_master_mv` ([least, most]) to a policy of two rails whose two equations are constants, as on all 26 boards known."""
    equations = vfe.get("equation_entries") or []
    for e in policy.get("entries") or []:
        window = []
        for key in ("slave_minus_master_min_equation", "slave_minus_master_max_equation"):
            k = e.get(key)
            q = equations[k] if k is not None and k < len(equations) else {}
            c = q.get("coefficients_f32") or [None]
            if q.get("name") == "quadratic" and q.get("output_type") == 4 and q.get("next") is None and c[1:] == [0.0, 0.0]:
                low, high = q["out_range_f32"]
                if low <= high:
                    window.append(min(max(c[0], low), high) / 1000)
        if len(window) == 2:
            e["slave_minus_master_mv"] = window

VPOL_NAME = {1: "single rail", 2: "two rails, several steps", 3: "two rails, one step"}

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
        if t in VPOL_NAME:
            r["name"] = VPOL_NAME[t]
        if t == 1:
            r["voltage_domain"] = p0 & 0xff
        elif t == 4:
            r.update(byte0=p0 & 0xff, word5=f[5] & 0xffff, d9=f.get(9), d13=f.get(13))
        elif t in (2, 3):
            r["master_domain"], r["slave_domain"] = p0 & 0xff, p0 >> 8 & 0xff
            if es >= 0x13:
                hi = f[17]
                lo, top = (p0 >> 16 & 0xff) | (hi & 0xff) << 8, (p0 >> 24 & 0xff) | (hi >> 8) << 8
            else:
                ex = lambda x: 0xffff if x == 0xff else x
                lo, top = ex(p0 >> 16 & 0xff), ex(p0 >> 24 & 0xff)
            r["slave_minus_master_min_equation"], r["slave_minus_master_max_equation"] = [None if x == 0xffff else x for x in (lo, top)]
            if t == 2:
                r["intermediate_settle_us"] = f[5] & 0xffff
            else:
                r["note"] = "type 3 becomes type 2 when the stock registry key RMConvertSplitRailSingleStepToMultiStepWAR is 1"
        else:
            r["mask"] = p0
        return r
    ents, status = rows(b, a, hs, es, n, "vpol", fmt, one)
    return section(status, ["vpol", "nvgpu-names"], version=v, header=hdr, entries=ents)

# ---------------------------------------------------------------- Power Topology (P+0x3c)

# The supply or rail that a channel measures. Stock 0x2X takes 0..0x37 and 0xa4..0xff; the names are those of a public header (evidence "ptopo-rails").
RAILS = {1: "OUTPUT_NVVDD", 2: "OUTPUT_FBVDD", 3: "OUTPUT_FBVDDQ", 4: "OUTPUT_FBVDD_Q", 5: "OUTPUT_PEXVDD", 6: "OUTPUT_A3V3", 7: "OUTPUT_3V3NV",
         8: "OUTPUT_TOTAL_GPU", 9: "OUTPUT_FBVDDQ_GPU", 10: "OUTPUT_FBVDDQ_MEM", 11: "OUTPUT_SRAM",
         **dict(enumerate(("INPUT_PEX12V1 INPUT_TOTAL_BOARD2 INPUT_HIGH_VOLT0 INPUT_HIGH_VOLT1 INPUT_NVVDD1 INPUT_NVVDD2 INPUT_EXT12V_8PIN2 INPUT_EXT12V_8PIN3 "
                           "INPUT_EXT12V_8PIN4 INPUT_EXT12V_8PIN5 INPUT_MISC0 INPUT_MISC1 INPUT_MISC2 INPUT_MISC3 INPUT_USBC0 INPUT_USBC1 INPUT_FAN0 INPUT_FAN1 "
                           "INPUT_SRAM INPUT_PWR_SRC_PP INPUT_3V3_PP INPUT_3V3_MAIN INPUT_3V3_AON INPUT_TOTAL_BOARD INPUT_NVVDD INPUT_FBVDD INPUT_FBVDDQ "
                           "INPUT_FBVDD_Q INPUT_EXT12V_8PIN0 INPUT_EXT12V_8PIN1 INPUT_EXT12V_6PIN0 INPUT_EXT12V_6PIN1 INPUT_PEX3V3 INPUT_PEX12V").split(), 222))}
TOTAL_BOARD = 0xf5
CHANNEL_KIND = {1: "sensor", 2: "summation", 3: "estimation", 4: "pstate_estimation_lut", 5: "sensor_client_aligned"}
RELATION_KIND = {1: "weight", 2: "balanced_phase_est", 3: "balancing_pwm_weight", 4: "regulator_loss_est"}
ONE = 4096                                             # slopes and weights: 4096 = 1.0

def signed(x):
    return x - (x >> 31 << 32)

def pstate_of(x):
    """_nv000178rm: P-state ID x < 0x10 is P(15 - x), 0x10 is P16; the driver keeps 0x81 for 0xff and 0xff for others."""
    return "P%d" % (15 - x) if x < 0x10 else "P16" if x == 0x10 else None

def _channel(f, v2, size):
    """One channel that stock builds an object from: f = {offset: value}."""
    t, sel = f[0] & 0xf, f[0] >> 4 & 3
    r = {"rail": f[1], "rail_name": RAILS.get(f[1])}
    used = {0: 0x3f if v2 else 0xf}                    # offset: bits that have a name
    # Stock 0x2X keeps the voltage for types 3, 4 (not by index) and 7 only, and the PMU measures it for the others
    voltage = not v2 or t in (3, 7) or t == 4 and not f.get(22, 0) & 1
    r["fixed_voltage_uv" if voltage else "voltage_uv_not_used"] = f[2]
    if t in (1, 2, 3, 5) or not v2:                    # 0x1X: the power; 0x2X: the current (0) or the power (1)
        what = "power" if not v2 or sel == 1 else "current"
        if t != 3 or not v2:
            r[what + "_slope"] = (f[6] & 0xffff) / ONE if not v2 else f[6] / ONE
            used[6] = 0xffff if not v2 else ~0
        r[what + ("_offset_mw" if what == "power" else "_offset_ma")] = signed(f[10]); used[10] = ~0
    if t in (1, 5):
        r.update(sensor_index=f[14] & 0xff, provider_index=f[14] >> 8 & 0xff); used[14] = 0xffff
    elif t == 2:
        r["relationship_range"] = [f[14] & 0xff, f[14] >> 8 & 0xff]; used[14] = 0xffff
    elif t == 4 and v2:
        by_index = f.get(22, 0) & 1
        r["pstates"] = [{"pstate_id": x & 0xff, "pstate": pstate_of(x & 0xff), **({"index": x >> 8 & 0xff} if by_index else {"power_mw": x >> 8})}
                        for x in (f[14], f.get(18, 0))]
        used.update({14: 0xffff if by_index else ~0, 18: 0xffff if by_index else ~0, 22: 1})
        if 18 not in f:                                # stock reads '2b4d'; the second row keeps the zeros the parser starts with
            r["short_entry"] = "entry size %d < 0x16: dwords 18 and 22 are not read (stock uses 0)" % size
    elif t == 6 and v2:
        r.pop("voltage_uv_not_used"); r.update(byte_d2=f[2] & 0xff, subtype=f[2] >> 8 & 0xf); used[2] = 0xfff
    used.update({1: 0xff, **({} if 2 in used else {2: ~0})})
    left = [[k, 1 if k < 2 else 4, x & ~used.get(k, 0)] for k, x in f.items() if x & ~used.get(k, 0)]
    # a slope of 1.0 in a channel without a slope says nothing
    left = [x for x in left if x != [6, 4, ONE]]
    if left:
        r["unknown"] = left
    return r

def _relation(f, v2, size):
    t, d = f[0] & 0xf, f[2]
    r = {"channel_index": f[1]}
    if t == 1:
        r["weight"] = signed(d) / ONE
    elif t == 2:
        r.update(total_phases=d & 0xff, static_phases=d >> 8 & 0xff, balance_policy_relationships=[d >> 16 & 0xff, d >> 24])
    elif t == 3:
        r.update(balance_policy_relationship=d & 0xff, primary=bool(d >> 8 & 1))
    elif t == 4:
        r.update(coefficients=[signed(f.get(k, 0)) for k in (2, 6, 10, 14, 18, 22)], regulator_type=f.get(26, 0) & 7)
    elif t == 6:
        r.update(byte_d2=d & 0xff, d2_bits8_9=d >> 8 & 3, dwords=[f.get(k, 0) for k in range(6, 46, 4)])
    elif t == 7:
        r.update(byte_d2=d & 0xff, d2_high=d >> 8)
    return r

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
    v2, total = fam == 0x20, None
    if v2:
        if hs >= 13 and b[a + 10] & 1:
            hdr["sampling_period_ms"] = b[a + 11] | b[a + 12] << 8
        left = [[k, 1, b[a + k]] for k in (6, 7, 8, 9) if k < hs and b[a + k] != 0xff]      # four more channels; what for is not known
        if left:
            hdr["unknown"] = left
        if hs >= 14 and 0x20 <= b[a + 13] <= 0xfe:
            return section("refused", ["ptopo"], version=v, header=hdr, reason="header byte 13 in 0x20..0xfe (stock 0x40)")
        if hs > 0x10 and b[a + 14] < 9:
            return section("refused", ["ptopo"], version=v, header=hdr, reason="header byte 14 < 9 (stock 0x40)")
        if hs >= 14 and b[a + 13] != 0xff:
            total = b[a + 13]
    cfmt = "2b4d" if not v2 or cs < 0x16 else "2b5d" if cs < 0x1a else "2b6d"
    bad = []

    def chan(i, f):
        t, sel = f[0] & 0xf, f[0] >> 4 & 3
        # stock: type 0 skipped; byte 1 checked for the other types, the selector only for types 1, 2, 3, 5
        if v2 and t and (0x37 < f[1] < 0xa4 or (sel > 1 and t in (1, 2, 3, 5)) or t > 7 or t == 6 and f[2] >> 8 & 0xf > 5) or not v2 and t > 3:
            bad.append(i)
        return dict({"type": t}, skipped_by_stock=True) if t == 0 else dict({"type": t, "kind": CHANNEL_KIND.get(t)}, **_channel(f, v2, cs))
    chans, status = rows(b, a, hs, cs, cn, "ptopo", cfmt, chan)
    rbase = hs + cn * cs
    rfmt = "2b1d" if not v2 or rs < 0x1b else "2b6d1b" if rs < 0x2e else "2b11d"

    def rel(i, f):
        t = f[0] & 0xf
        if t == 0:
            return {"type": 0, "skipped_by_stock": True}
        if t not in (1, 2, 3) and not (v2 and t in (4, 6, 7)):
            bad.append("r%d" % i)
            return {"type": t}
        r = dict({"type": t, "kind": RELATION_KIND.get(t)}, **_relation(f, v2, rs))
        if f[1] >= cn:
            r["flag"] = "no such channel"
        return r
    rels, rstatus = rows(b, a + rbase, 0, rs, rn, "ptopo", rfmt, rel)
    if total is None or not (v2 and hs >= 14):         # the last channel of the whole board, if the header does not name one
        total = next((c["index"] for c in reversed(chans) if c.get("rail") == TOTAL_BOARD), None)
    hdr["total_board_channel_index"] = total
    out = section("truncated" if "truncated" in (status, rstatus) else "decoded", ["ptopo", "ptopo-rails", "ptopo-use"] + ["ptopo-names"] * (not v2),
                  version=v, header=hdr, channels=chans, relationships=rels, relationship_offset=rbase)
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
