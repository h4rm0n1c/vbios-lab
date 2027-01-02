"""Clock tables of Pascal and Volta (and the vP-state 1.0 header of Kepler and Maxwell), decode only:

- Clock Programming table ('C' v2 dword 3), versions 0x10 and 0x35: header, entries, slave and V/F sub-entries;
- Clocks table entries ('C' v2 dword 2, version 0x10): stock HAL domain identities and the entry fields the
  stock reader copies; master / slave relationships with the Clock Programming ratios;
- VFE table ('P'+0x20, versions 0x3X): header, variables, equations and the value table;
- Virtual P-state 1.0 and 2.0 header selectors (which header byte fills which vP-state slot) and entry rules;
- P-state 5.0 clock domain identities.

Nothing here evaluates an equation, reads a sensor or computes an operating point. Every rule is version-checked
and bounded by the header and the file; fields without an established meaning stay raw as [offset, width, value].
Evidence keys: evidence.py (clkprog10, clkprog-530, clkdom-stock, clkdom-names, vfe3x, vfe-530, vfe-names,
vpstate10-slots, vpstate10-public, vpstate20-slots, vpstate-ratedtdp, pstate50-pcie).
"""
import math, struct
from container import u8, u16, u32
from evidence import section, unsupported
from kepler import vp10_header, vp10_bytes_read

def f32(x):
    """IEEE-754 single of a raw dword (inference view, evidence vfe-f32); None when not finite."""
    f = struct.unpack("<f", struct.pack("<I", x & 0xffffffff))[0]
    return f if math.isfinite(f) else None

def _end(b, a, n):
    return 0 <= a and a + n <= len(b)

def _none(x, invalid=0xff):
    return None if x == invalid else x

# ---------------------------------------------------------------- clock domain identities (stock _nv013024rm)

# Stock HAL table (_nv059905rm, 10 rows of 0x184 bytes): per Clocks table slot, the internal domain id and the
# noise-aware byte (+4 of the slot record). Indexed by clocksHAL (Clocks table header +4).
HAL_DOMAINS = {
    0: ((0x0d, 0), (0x0e, 0), (0x15, 0), (0x05, 0), (0x0f, 0), (0x10, 0), (0x14, 0), (0x13, 0), (0x07, 0), (0x1a, 0)),
    1: ((0x0d, 1), (0x0e, 1), (0x15, 1), (0x05, 0), (0x0f, 1), (0x10, 0), (0x14, 0), (0x13, 0), (0x07, 0), (0x1a, 0)),
    2: ((0x0d, 1), (0x0e, 1), (0x05, 0), (0x0f, 1), (0x10, 0), (0x14, 0), (0x13, 0), (0x07, 0), (0x1a, 0)),
    3: ((0x01, 1), (0x02, 1), (0x05, 0), (0x03, 1), (0x04, 0), (0x14, 1), (0x13, 0), (0x07, 0), (0x1a, 0), (0x06, 1)),
    4: ((0x01, 1), (0x02, 1), (0x05, 0), (0x03, 1), (0x14, 1), (0x13, 0), (0x1a, 0)),
    5: ((0x01, 1), (0x02, 1), (0x05, 0), (0x03, 1), (0x04, 0), (0x14, 1), (0x13, 0), (0x07, 0), (0x1a, 0)),
    6: ((0x01, 1), (0x02, 1), (0x05, 0), (0x03, 1), (0x14, 1), (0x13, 1), (0x1a, 0)),
    7: ((0x01, 1), (0x02, 1), (0x05, 0), (0x03, 1), (0x14, 1), (0x13, 1), (0x1a, 0), (0x0c, 1), (0x11, 1), (0x1f, 1),
        (0x20, 1), (0x21, 1), (0x22, 1), (0x23, 1), (0x24, 1)),
    8: ((0x01, 1), (0x02, 1), (0x05, 0), (0x03, 1), (0x14, 1), (0x13, 1), (0x1a, 0), (0x07, 0), (0x04, 0)),
    9: ((0x01, 1), (0x02, 1), (0x05, 0), (0x14, 1), (0x13, 1)),
}
# Internal id -> RM API domain mask (stock _nv021164rm)
API_MASK = {i: 1 << (i - 1) for i in range(1, 8)} | {i: 0x80 << (i - 8) for i in range(8, 12)} | {
    12: 0x800, 13: 0x1000, 14: 0x4000, 15: 0x8000, 16: 0x10000, 17: 0x20000, 18: 0x40000, 19: 0x80000, 20: 0x100000,
    21: 0x2000, 26: 0x200000} | {i: 0x400000 << (i - 22) for i in range(22, 26)} | {i: 0x4000000 << (i - 31) for i in range(31, 37)}
# API mask names used in nvdriver master (rmapi/gpu.rs, ctrl_ext2.rs); other masks stay hex
MASK_NAMES = {0x1: "GPCCLK", 0x2: "XBARCLK", 0x4: "SYSCLK", 0x10: "MCLK", 0x20: "HOSTCLK", 0x1000: "GPC2CLK",
              0x4000: "XBAR2CLK", 0x8000: "SYS2CLK", 0x10000: "HUB2CLK", 0x40000: "UTILSCLK", 0x80000: "PWRCLK",
              0x100000: "NVDCLK", 0x200000: "PCIEGENCLK"}

def domain_identity(hal, slot):
    """{"domain_id", "api_mask", "name", "noise_aware"} of Clocks table slot `slot` under clocksHAL `hal`, or None."""
    row = HAL_DOMAINS.get(hal)
    if row is None or slot >= len(row):
        return None
    i, na = row[slot]
    m = API_MASK.get(i, 0)
    return {"domain_id": i, "api_mask": m, "name": MASK_NAMES.get(m, "0x%x" % m), "noise_aware": bool(na)}

def clock_domain_detail(b, a, cd):
    """Adds the stock entry rules of _nv013024rm (version 0x10) to a Clocks table section, in place."""
    if cd.get("status") not in ("decoded", "truncated") or cd.get("version") != 0x10 or "entries" not in cd:
        return cd
    h = cd["header"]
    hs, es, n, hal = h["header_size"], h["entry_size"], h["entry_count"], h["clocks_hal"]
    det, stop = [], None
    for i, row in enumerate(cd["entries"]):
        e = a + hs + i * es
        use = b[e] & 0x1f
        d = {"identity": domain_identity(hal, i)}
        na = bool(d["identity"] and d["identity"]["noise_aware"])
        if use == 0:
            d["fixed_u16"] = u16(b, e + 3)
        elif use in (1, 2):
            d["byte7_low"] = b[e + 7] & 0x0f
            d["byte7_high"] = b[e + 7] >> 4 if na else None
            d["byte8_bit0"] = b[e + 8] & 1 if na else None
            if use == 2 and b[e + 3] & 0x0f == 0x0f:
                d["flag"] = "master index 0xf: stock rejects the table"
        else:
            d["flag"] = "usage %d: stock stops reading the table at this entry" % use
            stop = i if stop is None else stop
        det.append(d)
    cd["stock"] = {"entries": det, "hal_known": hal in HAL_DOMAINS, "evidence": ["clkdom-stock", "clkdom-names"]}
    if stop is not None:
        cd["stock"]["stops_at"] = stop
    if n > len(HAL_DOMAINS.get(hal, ())):
        cd["stock"]["note"] = "more entries than the stock HAL row has slots (%d)" % len(HAL_DOMAINS.get(hal, ()))
    cd["evidence"] = cd["evidence"] + [k for k in ("clkdom-stock", "clkdom-names") if k not in cd["evidence"]]
    return cd

# ---------------------------------------------------------------- FLL (NAFLL) table ('C' v2 dword 4, +0x10)
# Public layout: nvgpu (github.com/OE4T/linux-tegra-4.9 commit 30a11c940a50, nvidia/nvgpu/drivers/gpu/nvgpu/),
# include/nvgpu/bios.h fll_descriptor_header_10 / fll_descriptor_entry_10 / NV_FLL_DESC_*; reader clk/clk_fll.c
# devinit_get_fll_device_table; clock-domain mask clk/clk.h NV_PERF_DOMAIN_4X_CLOCK_DOMAIN_MASK. No stock reader read.

FLL_LAYOUT = (0x10, 6, 15)          # version, header size, entry size
FLL_MAX_ENTRIES = 32
FLL_NOTE = ("public-source layout (nvgpu), not a reading of the stock driver: field names and bit splits are nvgpu's, "
            "and stock behaviour for these bytes is not established")

def fll_table(b, a):
    """The FLL (NAFLL) descriptor table at file offset `a`, version 0x10 with a 6-byte header and 15-byte entries.
    Every slot is listed; a slot with device type 0 is marked unused and keeps only its bytes."""
    ev = ["fll10"]
    if not 0 <= a < len(b):
        return section("truncated", ev, reason="FLL table starts outside the file")
    if b[a] != FLL_LAYOUT[0]:
        return unsupported(ev, "FLL table version 0x%02x (only 0x10)" % b[a], version=b[a])
    if a + 4 > len(b):
        return section("truncated", ev, reason="FLL table header ends past the file", version=b[a])
    version, hs, es, count = b[a:a + 4]
    header = {"header_size": hs, "entry_size": es, "entry_count": count}
    if (hs, es) != FLL_LAYOUT[1:] or count > FLL_MAX_ENTRIES:
        return section("refused", ev, reason="header size %d, entry size %d, %d entries (only 6, 15 and at most %d entries)"
                       % (hs, es, count, FLL_MAX_ENTRIES), version=version, header=header)
    if a + hs > len(b):
        return section("truncated", ev, reason="FLL table header ends past the file", version=version, header=header)
    header.update(max_min_freq_mhz=u16(b, a + 4), raw=b[a:a + hs].hex())
    entries = []
    for i in range(count):
        e = b[a + hs + i * es:a + hs + (i + 1) * es]
        if len(e) < es:
            return section("truncated", ev, reason="FLL table entry %d of %d ends past the file" % (i, count),
                           version=version, header=header, entries=entries)
        row = {"index": i, "used": e[0] != 0, "device_type": e[0], "raw": e.hex()}
        if row["used"]:
            lut, params = u16(e, 3), u16(e, 7)
            row.update(clock_domain_raw=e[1], clock_domain=e[1] & 0x1f, fll_id=e[2],
                       lut_params=lut, lut_vselect=lut & 0x3, lut_hysteresis_threshold=(lut & 0x3c) >> 2,
                       vin_index_logic=e[5], vin_index_sram=e[6],
                       fll_params=params, mdiv=params & 0x1f, skip_pldiv_below_dvco_min=bool(params & 0x20),
                       fll_params_remaining=params & ~0x3f,
                       min_freq_vfe_idx=e[9], freq_ctrl_idx=e[10],
                       ref_freq_mhz=u16(e, 11), ffr_cutoff_freq_mhz=u16(e, 13))
        entries.append(row)
    return section("decoded", ev, version=version, layout_note=FLL_NOTE, header=header, entries=entries)

# ---------------------------------------------------------------- voltage sensors (VIN) and frequency controllers ('C' v2 +0x14, +0x18)

VIN_NAME = ("SYS", "LTC", "XBAR", "GPC0", "GPC1", "GPC2", "GPC3", "GPC4", "GPC5", "GPCS", "SRAM")

def _signed(v, bits):
    return v - (1 << bits) if v >> bits - 1 & 1 else v

def _head(b, a, key, need):
    """(version, header size, entry size, count), or the section that says why not. Version 0x10 only."""
    if not 0 <= a < len(b):
        return section("truncated", [key], reason="the table starts outside the file")
    if b[a] != 0x10:
        return unsupported([key], "version 0x%02x (only 0x10)" % b[a], version=b[a])
    if a + need > len(b) or a + b[a + 1] > len(b):
        return section("truncated", [key], version=b[a], reason="the header ends past the file")
    return b[a:a + 4]

def voltage_sensors(b, a):
    """The ADCs that measure the voltage of a part of the chip, and their nominal scale. Each card has its own scale in fuses."""
    h = _head(b, a, "vin10", 9)
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if hs < 9 or es < 3:
        return section("refused", ["vin10"], version=v, header=hdr, reason="header size %d, entry size %d (at least 9 and 3)" % (hs, es))
    f, cal = b[a + 4], u32(b, a + 5)
    kind = f >> 4
    hdr.update(calibration_revision=f & 7, disable_control=bool(f & 8), calibration_type={0: "slope and intercept", 1: "gain and offset"}.get(kind, kind),
               unknown=[[k, 1, b[a + k]] for k in range(9, hs)])
    if kind == 0:
        hdr.update(slope_uv_per_code=(cal >> 10 & 0xf) * 1000 + (cal & 0x3ff), intercept_uv=(cal >> 18 & 0x3ff) * 1000 + (cal >> 14 & 0xf) * 100)
    elif kind == 1:
        hdr.update(gain=_signed(cal & 0x7f, 7), offset=_signed(cal >> 7 & 0x1f, 5))
    rows = []
    for i in range(n):
        e = b[a + hs + i * es:a + hs + (i + 1) * es]
        if len(e) < es:
            return section("truncated", ["vin10"], version=v, header=hdr, entries=rows)
        if e[0]:
            rows.append({"index": i, "type": e[0], "voltage_domain": e[1], "sensor": VIN_NAME[e[2]] if e[2] < len(VIN_NAME) else e[2],
                         "unknown": [[k, 1, e[k]] for k in range(3, es)]})
    return section("decoded", ["vin10"], version=v, header=hdr, entries=rows)

def frequency_controllers(b, a, cd=None):
    """The closed loops that hold the real frequency of an NAFLL at its target by a change of the voltage."""
    h = _head(b, a, "fct10", 6)
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if hs < 6 or es < 26:
        return section("refused", ["fct10"], version=v, header=hdr, reason="header size %d, entry size %d (at least 6 and 26)" % (hs, es))
    hdr.update(sampling_period_ms=u16(b, a + 4), unknown=[[k, 1, b[a + k]] for k in range(6, hs)])
    names, rows = [r.get("domain") for r in (cd or {}).get("entries") or []], []
    for i in range(n):
        o = a + hs + i * es
        if o + es > len(b):
            return section("truncated", ["fct10"], version=v, header=hdr, entries=rows)
        kind = b[o] & 0xf
        if not kind:
            continue
        p0, p1 = u16(b, o + 2), u16(b, o + 4)
        s32 = lambda k: _signed(u32(b, o + k), 32)
        r = {"index": i, "type": {1: "PI"}.get(kind, kind), "clock_domain": names[b[o + 1]] if b[o + 1] < len(names) and names[b[o + 1]] else b[o + 1],
             "controller": VIN_NAME[p0 & 0xff] if p0 & 0xff < 10 else p0 & 0xff, "frequency_of": ("broadcast", "min", "max", "avg")[p0 >> 8 & 3],
             "slowdown_percent_min": p1 & 0xff, "poison_on_slowdown": bool(p1 & 0x100),
             "gain_proportional": s32(6), "gain_integral": s32(10), "integral_decay": s32(14), "voltage_delta_min_uv": s32(18), "voltage_delta_max_uv": s32(22)}
        if es >= 34:
            r.update(frequency_cap_mhz=_signed(u16(b, o + 26), 16), frequency_cap_below_vmin_mhz=_signed(u16(b, o + 28), 16),
                     hysteresis_up_mhz=_signed(u16(b, o + 30), 16), hysteresis_down_mhz=_signed(u16(b, o + 32), 16))
        r["unknown"] = [[k, 1, b[o + k]] for k in range(34 if es >= 34 else 26, es)]
        rows.append(r)
    return section("decoded", ["fct10"], version=v, header=hdr, entries=rows)

# ---------------------------------------------------------------- Clock Programming ('C' v2 dword 3)

PROG_TYPE = {0: "MASTER_RATIO", 1: "MASTER_TABLE", 2: "SLAVE", 0xf: "DISABLED"}
PROG_SOURCE = {0: "PLL", 1: "ONE_SOURCE", 2: "FLL"}

def clock_programming(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["clkprog10"], reason="pointer outside the file")
    if v not in (0x10, 0x35):
        return unsupported(["clkprog10"], "version 0x%02x (stock _nv000187rm reads 0x10 and 0x35)" % v, version=v)
    if not _end(b, a, 8):
        return section("truncated", ["clkprog10"], version=v)
    hs, bs, n, ss, sn, vs, vn = b[a + 1:a + 8]
    if hs < 8 or bs < 5 or ss < 3 or vs == 0 or vn >= 4:
        return section("refused", ["clkprog10"], version=v, reason="header %d, entry %d, slave entry %d, V/F entry %d x %d "
                       "(stock: header >= 8, entry >= 5, slave entry >= 3, V/F entry >= 1, V/F count < 4)" % (hs, bs, ss, vs, vn))
    if not _end(b, a, hs):
        return section("truncated", ["clkprog10"], version=v)
    xs, xn = (b[a + 8], b[a + 9]) if hs >= 10 else (0, 0)
    xn_eff = xn if xs >= 2 else 0
    hdr = {"header_size": hs, "entry_size": bs, "entry_count": n, "slave_entry_size": ss, "slave_entry_count": sn,
           "vf_entry_size": vs, "vf_entry_count": vn, "unknown": [[k, 1, b[a + k]] for k in range(10, hs)]}
    if hs >= 10:
        hdr.update(secondary_vf_entry_size=xs, secondary_vf_entry_count=xn)
    vf_stride = vs + xn_eff * xs
    stride = bs + sn * ss + vn * vf_stride
    rows, status, bad = [], "decoded", []
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, stride):
            status = "truncated"; break
        f = b[e]; t, src = f & 0x0f, f >> 4 & 7
        row = {"index": i, "type": PROG_TYPE.get(t, t), "flags_raw": f}
        unk = [[k, 1, b[e + k]] for k in range(13, bs)]
        if t == 0x0f:
            row["unknown"] = [[k, 1, b[e + k]] for k in range(1, bs)]
            rows.append(row); continue
        row.update(source=PROG_SOURCE.get(src, src), max_mhz=u16(b, e + 1))
        if src > 2:
            row["source_flag"] = "source %d: stock rejects the table (0x40)" % src
            bad.append((i, "entry %d source %d" % (i, src)))
        if src == 0:
            row["pll_step_mhz"] = b[e + 4]
            row["pll_index"] = b[e + 3]
        else:
            unk = [[3, 1, b[e + 3]], [4, 1, b[e + 4]]] + unk
        if bs >= 13:
            if src == 2:
                row["fll_data"] = [u32(b, e + 5), u32(b, e + 9)]
            else:
                unk = [[5, 4, u32(b, e + 5)], [9, 4, u32(b, e + 9)]] + unk
        if t in (0, 1):
            row["ov_oc_enabled"] = bool(f >> 7)
            sl = []
            for j in range(sn):
                s = e + bs + j * ss
                x = {"domain_index": _none(b[s])}
                if t == 1:
                    x["mhz"] = u16(b, s + 1) & 0x3fff
                    if u16(b, s + 1) >> 14:
                        x["unknown"] = [[1, 2, u16(b, s + 1) >> 14 << 14]]
                else:
                    x["ratio"] = b[s + 1]
                    x["unknown"] = [[2, 1, b[s + 2]]]
                x.setdefault("unknown", []).extend([k, 1, b[s + k]] for k in range(3, ss))
                sl.append(x)
            row["slaves"] = sl
            vf = []
            for k in range(vn):
                p = e + bs + sn * ss + k * vf_stride
                x = {"vfe_equation": _none(b[p]), "unknown": [[j, 1, b[p + j]] for j in range(2, vs)]}
                if vs > 1:
                    x["fll_gain_vfe_equation"] = _none(b[p + 1])
                if xn_eff:
                    x["secondary_raw"] = [[j, xs, b[p + vs + j * xs:p + vs + (j + 1) * xs].hex()] for j in range(xn_eff)]
                vf.append(x)
            row["vf"] = vf
        elif t != 2:
            row["flag"] = "type %d: stock rejects the table" % t
            bad.append((i, "entry %d type %d" % (i, t)))
        row["unknown"] = unk
        rows.append(row)
    out = section(status, ["clkprog10", "clkprog-530", "nvgpu-names"], version=v, header=hdr, entries=rows)
    fll = [r for r in rows if r.get("source") == "FLL" and "fll_data" in r]
    other = [r["index"] for r in rows if bs >= 13 and r.get("source") not in ("FLL", None)
             and any(w for o, wd, w in r["unknown"] if o in (5, 9))]
    out["layout"] = {"fll_data_present": bs >= 13, "fll_entries_with_data": [r["index"] for r in fll if any(r["fll_data"])],
                     "non_fll_entries_with_bytes_5_12": other,
                     "530_zero_check_fails": bool(bs >= 13 and ([r for r in fll if any(r["fll_data"])] or other))}
    if any(r.get("source") == "FLL" for r in rows) or out["layout"]["530_zero_check_fails"]:
        out["evidence"].append("clkprog-1483")
    notes = []
    if vn > 1:
        notes.append("V/F entry count %d: _nv013019rm stops at the first master entry (returns success), "
                     "_nv013018rm reads all entries" % vn)
    if vs < 2:
        notes.append("V/F entry size %d: _nv013018rm refuses the table, _nv013019rm reads 1 byte" % vs)
    if any(r["type"] == "DISABLED" for r in rows):
        notes.append("type 0xf entries: skipped by _nv013019rm, rejected by _nv013018rm")
    if notes:
        out["stock_notes"] = notes
    # _nv013019rm with V/F count > 1 returns at the first master entry: later entries are read by _nv013018rm only
    first = next((r["index"] for r in rows if r["type"] in ("MASTER_RATIO", "MASTER_TABLE")), None)
    bad = [w for i, w in bad if vn <= 1 or first is None or i <= first]
    if bad:
        out["status"] = "refused"
        out["reason"] = ("%s: _nv013018rm and _nv013019rm reject types other than 0, 1, 2 (0xf: skipped by 019) and "
                         "sources other than 0, 1, 2 (0x40)" % ", ".join(bad[:4] + (["..."] if len(bad) > 4 else [])))
    return out

def relationships(cd, cp):
    """Master / slave partition of the Clocks table and the Clock Programming slave entries of each master's
    programs. Positional: indices are Clocks table slots. Returns None without both tables decoded."""
    if not cd or "entries" not in cd or not cp or cp.get("status") not in ("decoded", "truncated"):
        return None
    ents, progs = cd["entries"], cp.get("entries") or []
    ident = [d.get("identity") for d in cd.get("stock", {}).get("entries", [])]
    name = lambda i: (ident[i] or {}).get("name") if i is not None and i < len(ident) else None
    out, used = [], {}
    for i, r in enumerate(ents):
        if r.get("usage") != "MASTER":
            continue
        slaves = [j for j, s in enumerate(ents) if s.get("usage") == "SLAVE" and s.get("master_index") == i]
        first, last = r.get("programming_first"), r.get("programming_last")
        m = {"master": i, "name": name(i), "slaves": [{"index": j, "name": name(j)} for j in slaves],
             "programs": [], "flags": []}
        if first is None or last is None or first > last:
            m["flags"].append("programming range %s..%s empty" % (first, last))
        else:
            for p in range(first, last + 1):
                for k, o in used.items():
                    if p in o:
                        m["flags"].append("program %d also in the range of master %d" % (p, k))
                used.setdefault(i, set()).add(p)
                if p >= len(progs):
                    m["flags"].append("program %d past the table" % p); continue
                g = progs[p]
                q = {"program": p, "type": g["type"], "source": g.get("source"), "max_mhz": g.get("max_mhz")}
                if "slaves" in g:
                    q["slave_entries"] = [dict({k: v for k, v in s.items() if k != "unknown"}, name=name(s["domain_index"]))
                                          for s in g["slaves"] if s["domain_index"] is not None]
                    extra = [s["domain_index"] for s in g["slaves"] if s["domain_index"] is not None and s["domain_index"] not in slaves]
                    if extra:
                        m["flags"].append("program %d names domain(s) %s that are not slaves of this master" % (p, extra))
                m["programs"].append(q)
        out.append(m)
    fixed = [{"index": i, "name": name(i)} for i, r in enumerate(ents) if r.get("usage") == "FIXED"]
    return {"masters": out, "fixed": fixed, "evidence": ["clkdom-entry", "clkprog10", "clkprog-530"]}

# ---------------------------------------------------------------- VFE table ('P'+0x20 0x3X), stock _nv013056rm

VAR_NAMES = {0: "disabled", 1: "frequency", 2: "voltage", 3: "temperature", 4: "fuse", 5: "product", 6: "sum"}
# equation type 0: "skipped" is our label (evidence vfe-names, inference); stock skips types 0, 4 and 5
EQU_NAMES = {0: "skipped", 1: "quadratic", 2: "min/max", 3: "compare", 4: "quadratic, fixed point", 5: "min/max, fixed point"}
OUTPUT_NAMES = {0: "no unit", 1: "MHz", 2: "uV", 3: "VF gain", 4: "uV difference"}
COMPARE_NAMES = {0: "equal", 1: "greater or equal", 2: "greater"}

def _var_size(s):
    return 17 if s == 0x11 else 25 if 0x19 <= s <= 0x1c else 29 if s >= 0x1d else None

def _equ_size(s):
    return 23 if s == 0x17 else 24 if s == 0x18 else 25 if s >= 0x19 else None

def _variable(b, e, size, read):
    t = b[e]
    p = b[e + 9:e + read]
    x = {"type": t, "name": VAR_NAMES.get(t), "out_range_raw": [u32(b, e + 1), u32(b, e + 5)]}
    x["out_range_f32"] = [f32(r) for r in x["out_range_raw"]]
    rest = lambda k: [[o, 1, b[e + o]] for o in range(k, size)]
    if t == 0:
        x["unknown"] = rest(9)
    elif t == 1:
        x["byte10_if_byte9_bit0"] = b[e + 10] if b[e + 9] & 1 else None
        x["unknown"] = [[9, 1, b[e + 9] & 0xfe]] + rest(11)
    elif t == 2:
        x["unknown"] = rest(9)
    elif t in (3, 12):
        x.update(channel=b[e + 9], hysteresis_raw=[b[e + 10], b[e + 11]], byte12_bit0=b[e + 12] & 1)
        if t == 12:
            x["byte13"] = b[e + 13]
        x["unknown"] = [[12, 1, b[e + 12] & 0xfe]] + rest(14 if t == 12 else 13)
    elif t in (4, 9):
        f = b[e + 12]
        x.update(fuse_id=b[e + 9], version_fuse_id=b[e + 10], expected_version=(~b[e + 11] & 0xff) if f & 4 else b[e + 11],
                 flags={"default_when_version_differs": f & 1, "signed": f >> 1 & 1, "version_inverted": f >> 2 & 1}, default_raw=u32(b, e + 13))
        if read >= 25:
            x["scale_raw"], x["offset_raw"] = u32(b, e + 17), u32(b, e + 21)
        elif t == 4:
            x["stock_default_scale_offset"] = [0x32000 if b[e + 9] & 0xfd == 9 else 0x1000, 0]
        x["unknown"] = [[12, 1, f & 0xf8]] + rest(read)
    elif t in (5, 6):
        x["variables"] = [b[e + 9], b[e + 10]]
        x["unknown"] = rest(11)
    elif t in (7, 8, 10, 11):
        x["params_raw"] = p.hex()
        x["unknown"] = rest(read)
    return x

def _equation(b, e, size, read, wide):
    t, flags = b[e], (b[e + 0x17] if read >= 24 else 0)
    d0, d1, d2 = u32(b, e + 0x0b), u32(b, e + 0x0f), u32(b, e + 0x13)
    nxt = b[e + 2] | (b[e + 0x18] << 8 if wide and read >= 25 else 0)
    idx = lambda lo, hi: (lo | hi << 8) if wide else _none(lo)
    x = {"type": t, "name": EQU_NAMES.get(t), "variable": b[e + 1], "next": (nxt if wide else _none(nxt)) if nxt != 0xffff else None,
         "out_range_raw": [u32(b, e + 3), u32(b, e + 7)], "output_type": flags & 0x0f, "output_unit": OUTPUT_NAMES.get(flags & 0x0f) if read >= 24 else None}
    x["out_range_f32"] = [f32(r) for r in x["out_range_raw"]]
    if t == 1:
        x["coefficients_raw"] = [d0, d1, d2]
        x["coefficients_f32"] = [f32(c) for c in (d0, d1, d2)]
    elif t == 2:
        x.update(equations=[idx(d0 & 0xff, d1 & 0xff), idx(d0 >> 8 & 0xff, d1 >> 8 & 0xff)], max=d0 >> 16 & 1)
    elif t == 3:
        x.update(function=d1 >> 16 & 0xf, function_name=COMPARE_NAMES.get(d1 >> 16 & 0xf), equations=[idx(d1 & 0xff, d2 & 0xff), idx(d1 >> 8 & 0xff, d2 >> 8 & 0xff)],
                 criteria_raw=d0 & 0xffff if flags & 0x10 else d0, criteria_16bit=flags >> 4 & 1)
        if not flags & 0x10:
            x["criteria_f32"] = f32(d0)
    elif t == 6:
        x["equation"] = (d0 & 0xffff) if wide else _none(d0 & 0xff)
    elif t == 7:
        x.update(value_index=d0 & 0xffff, value_count=d0 >> 16 & 0xf,
                 coefficient_count={1: 3, 2: 6, 3: 10}.get(d0 >> 16 & 0xf))
    if t in (0, 4, 5):
        x["stock"] = "type %d: entry skipped by stock (not instantiated)" % t
    if t == 4:      # the start program of the VBIOS reads it: low, high, c0, c1, c2, whole numbers
        x["type4_raw"] = [v - ((v & 1 << 31) << 1) for v in (*x["out_range_raw"], d0, d1, d2)]
    x["unknown"] = [[0x17, 1, flags & 0xe0]] + [[k, 1, b[e + k]] for k in range(read, size)] if read >= 24 else \
        [[k, 1, b[e + k]] for k in range(read, size)]
    return x

def vfe(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["vfe3x"], reason="pointer outside the file")
    if v & 0xf0 != 0x30:
        return unsupported(["vfe3x"], "version 0x%02x (stock _nv000273rm reads 0x3X)" % v, version=v)
    if not _end(b, a, 7) or not _end(b, a, b[a + 1]):
        return section("truncated", ["vfe3x"], version=v)
    hs, vs, vn, qs, qn, poll = b[a + 1:a + 7]
    rv, rq = _var_size(vs), _equ_size(qs)
    if hs < 7 or rv is None or rq is None:
        return section("refused", ["vfe3x"], version=v, reason="header %d, variable entry %d, equation entry %d (stock: header "
                       ">= 7, variable 0x11 / 0x19..0x1c / >= 0x1d, equation 0x17 / 0x18 / >= 0x19)" % (hs, vs, qs))
    wide = hs >= 11 and b[a + 9] & 1
    if wide:
        qn |= b[a + 10] << 8
    hdr = {"header_size": hs, "variable_entry_size": vs, "variable_count": vn, "equation_entry_size": qs,
           "equation_count": qn, "polling_period_ms": poll, "wide_indices": bool(wide)}
    unk = [[k, 1, b[a + k]] for k in range(7, min(hs, 9))]
    if hs >= 11:
        unk.append([9, 1, b[a + 9] & 0xfe])
    vt = None
    if hs >= 14:
        hdr.update(value_entry_size=b[a + 11], value_count=u16(b, a + 12))
        vt = (b[a + 11], u16(b, a + 12))
        unk += [[k, 1, b[a + k]] for k in range(14, hs)]
    elif hs > 11:
        unk += [[k, 1, b[a + k]] for k in range(11, hs)]
    hdr["unknown"] = unk
    qa = a + hs + vn * vs
    va = qa + qn * qs
    if not _end(b, a + hs, vn * vs) or not _end(b, qa, qn * qs):
        return section("truncated", ["vfe3x"], version=v, header=hdr)
    flags = []
    var = []
    for i in range(vn):
        x = _variable(b, a + hs + i * vs, vs, rv)
        if x["type"] > 12:
            flags.append("variable %d type %d: stock rejects the table" % (i, x["type"]))
        if x["type"] == 7 and b[a + hs + i * vs + 9] > 2:
            flags.append("variable %d (type 7) mode %d: stock rejects the table" % (i, b[a + hs + i * vs + 9]))
        var.append(x)
    equ, notes = [], []
    for i in range(qn):
        x = _equation(b, qa + i * qs, qs, rq, wide)
        if x["type"] > 7:
            flags.append("equation %d type %d: stock rejects the table" % (i, x["type"]))
        if x["output_type"] in (5, 15):            # checked for every entry, before the type dispatch
            flags.append("equation %d output type %d: stock rejects the table" % (i, x["output_type"]))
        if x["type"] == 3 and x["function"] > 2:
            flags.append("equation %d compare function %d: stock rejects the table" % (i, x["function"]))
        if x["type"] == 7 and x["coefficient_count"] is None:
            notes.append("equation %d (type 7) value count %d: not 1..3; stock does not reject it (the coefficients it "
                         "copies are not derived)" % (i, x["value_count"]))
        equ.append(x)
    hist = lambda xs, names: {names.get(t, "type %d" % t): xs.count(t) for t in sorted(set(xs))}
    out = section("decoded", ["vfe3x", "vfe-530", "vfe-f32"] + (["vfe-names"] if 0 in [x["type"] for x in equ] else []), version=v, header=hdr, variables=var, equation_entries=equ,
                  variable_types=[x["type"] for x in var], variable_type_counts=hist([x["type"] for x in var], VAR_NAMES),
                  equation_type_counts=hist([x["type"] for x in equ], EQU_NAMES),
                  equations=[{"type": x["type"], "variable": x["variable"], "next": x["next"], "output_type": x["output_type"]}
                             for x in equ])
    if vt and vt[1]:
        es, cnt = vt
        if es <= 4:
            out["value_table_note"] = "value entry size %d <= 4: stock does not read the value table" % es
        elif not _end(b, va, es * cnt):
            out["status"] = "truncated"
        else:
            vals = []
            for i in range(cnt):
                e = va + i * es
                t, d = b[e], u32(b, e + 1)
                if t > 3:
                    flags.append("value %d type %d: stock rejects the table" % (i, t))
                vals.append({"type": t, "value": None if t == 0 else d if t == 1 else d & 0xff if t == 2 else d & 0xffff})
            out["values"] = vals
    if notes:
        out["stock_notes"] = notes
    if flags:
        out["status"], out["reason"] = "refused", "; ".join(flags[:4]) + ("; ..." if len(flags) > 4 else "")
    if any(t > 6 for t in out["variable_types"]) or any(x["type"] > 5 for x in equ):
        out["flag_332"] = "type outside #332's ranges (variable > 6 or equation > 5): #332 refuses the table"
    return out

# ---------------------------------------------------------------- Virtual P-state header selectors

# vP-state slot -> API vP-state key (stock _nv058431rm)
SLOT_KEY = {0: 0x1, 1: 0x2, 2: 0x4, 3: 0x8, 4: 0x10, 5: 0x20, 6: 0x40, 7: 0x80, 8: 0x100, 0x11: 0x200, 0x12: 0x400,
            0x10: 0x800, 9: 0x1000, 10: 0x2000, 0xc: 0x4000, 0xd: 0x8000, 0x13: 0x10000, 0x14: 0x20000, 0x15: 0x40000,
            0x16: 0x80000, 0x17: 0x100000, 0x18: 0x200000, 0x19: 0x400000, 0x1a: 0x800000}
# slot -> envytools name (power.c: 1.0 header +6..+0x16, 2.0 header +6..+0xf); the same name falls on the same stock slot
# in both versions (vrhot 5, max_batt 6, boost 0x11, turbo_boost 0x12, rated_tdp 0x10, unk15 0xc, unk16 0xd)
SLOT_NAME = {0: "d2", 1: "d3", 2: "d4", 3: "d5", 4: "over_current", 5: "vrhot", 6: "max_batt", 7: "max_sli",
             8: "max_therm_sustain", 9: "slowdown_pwr", 10: "mid_point", 0xc: "unk15", 0xd: "unk16", 0x10: "rated_tdp",
             0x11: "boost", 0x12: "turbo_boost"}
# 1.0 (_nv000272rm): header byte -> slot (values go through a key lookup, _nv013015rm)
SLOTS10 = {6: 0, 7: 1, 8: 2, 9: 3, 10: 4, 11: 5, 12: 6, 13: 7, 14: 8, 15: 0x11, 16: 0x12, 17: 0x10, 18: 9, 19: 10,
           20: 0xb, 21: 0xc, 22: 0xd, 23: 0x13}
# 2.0 (_nv013055rm): header byte -> slot, with the header size above which stock reads it; the value is a row index
SLOTS20 = ((6, 0x11, 0), (7, 0x12, 0), (8, 0x10, 0), (9, 0x0e, 0), (10, 0x0f, 0), (11, 0x13, 0xb), (12, 5, 0xf), (13, 6, 0xf),
           (14, 0xc, 0xf), (15, 0xd, 0xf), (16, 0x14, 0x11), (17, 0x15, 0x11), (18, 0x16, 0x12), (19, 0x17, 0x14),
           (20, 0x18, 0x14), (21, 0x19, 0x16), (22, 0x1a, 0x16))

def vpstate10_detail(b, a, vp):
    """Adds the stock header selectors and the public layout of vP-state 1.0 (in place). Stock reads 16, 18, 20..24
    header bytes by the header size and fills the others (R580 _nv000272rm and R470 _nv000226rm alike): every one of
    the 18 slots gets a value."""
    if vp.get("version") != 0x10 or vp.get("status") not in ("decoded", "truncated") or not _end(b, a, 6):
        return vp
    hs, bs, ss, sc, n = b[a + 1:a + 6]
    if hs < 0x10 or not _end(b, a, hs):
        return vp
    hb = vp10_header(b, a, hs)
    nread = vp10_bytes_read(hs)
    sel = []
    for k, s in sorted(SLOTS10.items()):
        x = {"byte": k, "slot": s, "vpstate_key": SLOT_KEY.get(s), "envytools_name": SLOT_NAME.get(s), "value": hb[k]}
        if hs <= 0x11 and k in (16, 17):
            x["byte"] = 15 if k == 16 else 6                 # stock copies byte 15 / 6 into the absent bytes 16 / 17
            x["header_byte"] = k
        elif k >= nread:
            x["stock_default"] = True                        # byte not read: stock holds 0xff (byte 20: 0)
        sel.append(x)
    det = {"selectors": sel, "rated_tdp_selector": hb[17], "header_bytes_read": nread,
           "evidence": ["vpstate10-slots", "vpstate10-public", "vpstate-slot-names"]}
    rows = []
    stride = bs + ss * sc
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, stride) or ss < 2 or bs < 5:
            break
        rows.append({"words_raw": [u16(b, e + 1), u16(b, e + 3)],
                     "domain_mhz": [u16(b, e + bs + j * ss) for j in range(sc)]})
    det["entries"] = rows
    det["note"] = ("stock reads min(domain count, entry count - 1) domain values per row as u16 MHz (all 16 bits); the "
                   "public document calls entry bytes 1..4 reserved, stock reads them as two u16")
    vp["stock"] = det
    vp["evidence"] = vp["evidence"] + [k for k in det["evidence"] if k not in vp["evidence"]]
    return vp

def vpstate20_detail(b, a, vp):
    """Adds the stock header selectors of vP-state 2.0 (_nv013055rm) and the row rule (in place). 0x21: not read."""
    if vp.get("version") != 0x20 or vp.get("status") not in ("decoded", "truncated") or "header" not in vp:
        return vp
    hs, n = vp["header"]["header_size"], vp["header"]["entry_count"]
    if not _end(b, a, hs):
        return vp
    sel = [{"byte": k, "slot": s, "vpstate_key": SLOT_KEY.get(s), "envytools_name": SLOT_NAME.get(s),
            "row": b[a + k] if b[a + k] < n else None, "value": b[a + k]} for k, s, need in SLOTS20 if hs > max(need, k)]
    rows = vp.get("entries", [])
    det = {"selectors": sel, "valid_rows": [i for i, r in enumerate(rows) if 1 <= r["level"] <= 15],
           "evidence": ["vpstate20-slots", "vpstate-slot-names"]}
    by = {x["byte"]: x for x in sel}
    r6, r8 = by.get(6, {}).get("row"), by.get(8, {}).get("row")
    if r6 is not None and r8 is not None and max(r6, r8) < len(rows) and rows[0]["clock_mhz"]:
        det["byte6_vs_byte8"] = {"byte6_row": r6, "byte6_domain0_mhz": rows[r6]["clock_mhz"][0], "byte8_row": r8,
                                 "byte8_domain0_mhz": rows[r8]["clock_mhz"][0], "evidence": ["vpstate-ratedtdp"]}
    det["note"] = "entry: level byte (valid 1..15), clock u32 bits 0..13 and 14..27 copied, bits 28..31 ignored by stock"
    vp["stock"] = det
    vp["evidence"] = vp["evidence"] + [k for k in det["evidence"] if k not in vp["evidence"]]
    return vp

# ---------------------------------------------------------------- P-state 5.0 clock identities

def pstate50_detail(ps, cd):
    """Names the P-state 5.0 clock entries by the stock HAL identities of the Clocks table slots (in place)."""
    if ps.get("version") != 0x50 or "entries" not in ps or "header" not in ps or not cd or "stock" not in cd:
        return ps
    ids = [d.get("identity") for d in cd["stock"]["entries"]]
    names = [(x or {}).get("name") for x in ids]
    det = {"clock_domains": names, "evidence": ["clkdom-stock"]}
    pcie = [k for k, x in enumerate(ids) if x and x["api_mask"] == 0x200000 and k < ps["header"]["clock_count"]]
    if pcie:
        det["pcie_gen_clock_index"] = pcie[0]
        det["pcie_note"] = "this clock entry holds a PCIe rate code, not MHz (pending #530)"
        det["evidence"].append("pstate50-pcie")
    ps["stock"] = det
    ps["evidence"] = ps["evidence"] + [k for k in det["evidence"] if k not in ps["evidence"]]
    return ps
