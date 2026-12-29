"""Kepler tables read by the R470 (470.256.02) readers: decoders and annotations that follow those readers.

Static reading of nv-kernel.o_binary of 470.256.02 (no Ghidra program; objdump and pyelftools), cited in
evidence.py under the r470-* keys. The readers are reached from the R470 BIT parser (_nv027646rm, 'P' version 2:
the dwords are stored in the VBIOS object, one getter per table) through the getter slots and their callers:

    P+0x00 P-state      slot 0x348  _nv000215rm -> _nv009421rm (0x40), header _nv000251rm, entry _nv009438rm
    P+0x0c VDT          slot 0x350  _nv000210rm (0x30, 0x40, 0x50; 0x50 modes 0..3)
    P+0x18 coolers      slot 0x288  _nv000178rm (only for 'P' version 2), called from the thermal set-up _nv011574rm
    P+0x28 sensors      slot 0x2a0  _nv000213rm -> _nv009417rm (0x1X), _nv009418rm (0x2X)
    P+0x2c policy       slot 0x2b0  _nv000212rm -> 0x1X: nothing read; 0x2X _nv009415rm; 0x3X _nv009416rm
    P+0x38 vP-state     slot 0x3f8  _nv000226rm (1.0)

Every function returns a section (evidence.py) or adds fields to one. Values stay raw where no reader gives a
meaning. Bounded by the table header and the file; nothing past the declared table is read.
"""
from container import u8, u16, u32, resolve
from evidence import section, unsupported
import power, tables

def _end(b, a, n):
    return 0 <= a and a + n <= len(b)

def r470_s22(raw):
    """R470's base / step value: the low 24 bits, negative (bits 22..31 set) when bit 21 is set."""
    low = raw & 0xffffff
    return (low | 0xffc00000) - (1 << 32) if low & 0x200000 else low

def _div0(x, n):
    q = abs(x) // abs(n)
    return q if (x >= 0) == (n > 0) else -q

# ---------------------------------------------------------------- P-state 4.0 (R470 _nv009421rm)

# Clock lists of the R470 P-state reader (rodata table read by _nv000148rm): selector (header +7) -> API clock
# domain mask of clock entry k. Names: MCLK 0x10 (nvdriver master gsp_clk_offset.rs), GPC2CLK 0x1000 and SYS2CLK
# 0x8000 (master gpu.rs GP100_*); other masks are not named.
CLOCK_LISTS = {
    1: (0x8000, 0x10000, 0x20000, 0x1000, 0x2000, 0x10, 0x100000, 0x40, 0x20, 0x800, 0x80000, 0x4000),
    3: (0x1000, 0x4000, 0x2000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40),
    4: (0x1000, 0x4000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40)}
DOMAIN_NAMES = {0x10: "MCLK", 0x1000: "GPC2CLK", 0x8000: "SYS2CLK"}

def pstate40_r470(b, a, s):
    """Adds the R470 reading of the P-state 4.0 header to a decoded pstate section `s`: clock list selector and
    presence mask (header dword +7), the API domain of each clock entry, the R470 size bounds."""
    if s.get("version") != 0x40 or not _end(b, a, 11):
        return s
    h = s.get("header", {})
    hs, bs, cs = h.get("header_size", 0), h.get("base_entry_size", 0), h.get("clock_entry_size", 0)
    d7 = u32(b, a + 7)
    sel, mask = d7 & 0xff, d7 >> 8 & 0xffff
    lst = CLOCK_LISTS.get(sel)
    r = {"clock_list_selector": sel, "clock_mask": mask, "evidence": ["r470-pstate40"]}
    if lst is None:
        r["note"] = "selector %d: no clock list in R470 (lists 1, 3, 4)" % sel
    else:
        r["clock_domains"] = [{"entry": k, "api_mask": m, "name": DOMAIN_NAMES.get(m), "present": bool(mask >> k & 1)}
                              for k, m in enumerate(lst) if k < h.get("clock_count", 0)]
        mk = [d["entry"] for d in r["clock_domains"] if d["api_mask"] == 0x10 and d["present"]]
        r["memory_clock_entry"] = mk[0] if mk else None
        if "p0_memory_clock_mhz" in s and r["memory_clock_entry"] != 3:
            r["flag"] = "envytools memclk entry 3 differs from the R470 MCLK entry %s" % r["memory_clock_entry"]
    bad = [w for w, x in (("header < 27", hs < 27), ("base entry < 16", bs < 16), ("clock entry < 4", cs < 4)) if x]
    if bad:
        r["r470_refuses"] = ", ".join(bad)
    r["clock_rule"] = "clock u16 & 0x3fff = MHz (x 1000 kHz); bits 14..15 flags 1 / 2 (3 is invalid); entry k used when mask bit k is set"
    s["r470"] = r
    return s

# ---------------------------------------------------------------- Virtual P-state 1.0 (R470 _nv000226rm)

# header byte -> R470 slot index (the value is a row index, 0xff none); nvdriver master: byte 16 = vP-state 0x400
VP_SLOTS = {6: 0, 7: 1, 8: 2, 9: 3, 10: 4, 11: 5, 12: 6, 13: 7, 14: 8, 15: 0x11, 16: 0x12, 17: 0x10,
            18: 9, 19: 0xa, 20: 0xb, 21: 0xc, 22: 0xd, 23: 0x13}

def vp10_bytes_read(hs):
    """Header bytes the vP-state 1.0 reader reads (R470 _nv000226rm and R580 _nv000272rm: 16, 18, 20..24)."""
    return 24 if hs >= 0x18 else hs if hs >= 0x14 else 18 if hs >= 0x12 else 16

def vp10_header(b, a, hs):
    """Header bytes 0..23 as R470 and R580 hold them: read 16, 18, 20..24 bytes by the header size and fill the rest
    (16 = byte 15 and 17 = byte 6 when header <= 0x11; 18, 19, 21..23 = 0xff; 20 = 0)."""
    nread = vp10_bytes_read(hs)
    hb = [b[a + k] if k < nread else 0 for k in range(24)]
    if hs <= 0x11:
        hb[17], hb[16] = hb[6], hb[15]
    if hs <= 0x13:
        hb[18] = hb[19] = 0xff
    for k, lim in ((21, 0x15), (22, 0x16), (23, 0x17)):
        if hs <= lim:
            hb[k] = 0xff
    return hb

def vpstate10_r470(b, a):
    """Virtual P-state 1.0 by the R470 reader: version 0x10, header >= 0x10, base entry >= 5, sub-entry >= 2
    (else R470 reads no row), any sub-entry count; row: +0 P-state id (rows with id 1..15 are used), +1 / +3 u16,
    clock u16 at base + k x sub-entry size (MHz, x 1000 = kHz) for k < min(sub count, rows - 1)."""
    v = u8(b, a)
    if v is None:
        return section("absent", ["r470-vp10"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["r470-vp10"], "version 0x%02x (R470 reads 0x10)" % v, version=v)
    if not _end(b, a, 6) or not _end(b, a, b[a + 1]):
        return section("truncated", ["r470-vp10"], version=v)
    hs, bs, ss, sc, n = b[a + 1:a + 6]
    hdr = {"header_size": hs, "base_entry_size": bs, "sub_entry_size": ss, "sub_entry_count": sc, "entry_count": n,
           "byte16_vpstate_0x400_selector": b[a + 16] if hs > 16 else None, "byte17_slot_0x10_selector": b[a + 17] if hs > 17 else None}
    if hs < 0x10 or (n and bs < 5):          # R470 (and R580) check the row count before the base entry size
        return section("refused", ["r470-vp10"], version=v, header=hdr, reason="R470 refuses header < 0x10 or, with rows, "
                       "base entry < 5")
    hb = vp10_header(b, a, hs)
    slots = {"0x%02x" % VP_SLOTS[k]: (None if hb[k] == 0xff else hb[k]) for k in sorted(VP_SLOTS)}
    out = section("decoded", ["r470-vp10"], version=v, header=hdr, r470_slots=slots, entries=[])
    if hs < 0x18:
        out["header_defaults"] = ("R470 fills header bytes past the header: 16 = byte 15 and 17 = byte 6 (header <= 0x11); "
                                  "18, 19, 21..23 = 0xff; 20 = 0")
    if n == 0:
        out["note"] = "no rows (R470 reads nothing)"
        return out
    if ss < 2:
        out["note"] = "sub-entry size %d < 2: R470 reads no row and returns success" % ss
        return out
    stride, nclk = bs + ss * sc, min(sc, n - 1)
    for i in range(n):
        e = a + hs + i * stride
        if not _end(b, e, max(5, bs + ss * nclk)):
            out["status"] = "truncated"; break
        pid = b[e]
        row = {"row": i, "pstate_id": pid, "used_by_r470": 1 <= pid <= 0x0f, "word1": u16(b, e + 1), "word3": u16(b, e + 3),
               "clocks_khz": [u16(b, e + bs + k * ss) * 1000 for k in range(nclk)]}
        if nclk:
            row["clock_raw"] = u16(b, e + bs) & 0x3fff                                   # the existing (master) field
        out["entries"].append(row)
    if nclk < sc:
        out["note"] = "R470 reads min(sub-entry count, rows - 1) = %d clocks per row" % nclk
    return out

def vpstate10(b, a, family_generation):
    """vP-state 1.0: the existing (nvdriver master) decode; on Kepler images the R470 reading is added, and a table
    that decoder refuses is decoded by the R470 rule."""
    s = tables.vpstate10(b, a)
    if family_generation != "Kepler" or s.get("version") != 0x10:
        return s
    r = vpstate10_r470(b, a)
    if s["status"] == "decoded":
        s["r470"] = {k: r[k] for k in ("r470_slots", "entries", "status") if k in r}
        s["evidence"] = s["evidence"] + ["r470-vp10"]
        return s
    if s["status"] == "refused" and r["status"] in ("decoded", "refused"):
        r["master_rule"] = s.get("reason")
        return r
    return s

# ---------------------------------------------------------------- Power Sensors 0x1X (R470 _nv009417rm)

SENSOR_TYPES = {0x30: "ADS1112", 0x4b: None, 0x4c: "INA219", 0x4d: "INA209", 0x4e: "INA3221"}   # R470 type map, envytools names

def psens10(b, a, base=None):
    v = u8(b, a)
    if v is None:
        return section("absent", ["r470-psens10"], reason="pointer outside the file")
    if v & 0xf0 != 0x10:
        return unsupported(["r470-psens10"], "version 0x%02x (this reader: 0x1X)" % v, version=v)
    if not _end(b, a, 4):
        return section("truncated", ["r470-psens10"], version=v)
    hs, es, n = b[a + 1:a + 4]
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if hs < 4 or es < 11 or n > 32:
        return section("refused", ["r470-psens10"], version=v, header=hdr,
                       reason="R470 refuses header < 4, entry < 11 or more than 32 entries")
    if not _end(b, a, hs):
        return section("truncated", ["r470-psens10"], version=v, header=hdr)
    hdr["unknown"] = [[k, 1, b[a + k]] for k in range(4, hs)]
    rows, status, devs = [], "decoded", False
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, es):
            status = "truncated"; break
        row = {"flag_bit0": b[e] & 1, "byte1": b[e + 1], "skipped_by_r470": b[e + 1] == 0, "i2c_device_index": b[e + 2],
               "unknown": [[0, 1, b[e] & 0xfe]]}
        if not row["skipped_by_r470"] and base is not None:
            dev = power.i2c_device(b, base, b[e + 2]); devs = True
            row["device"] = dev
            t = dev.get("type") if isinstance(dev, dict) else None
            if t in (0x4c, 0x4d):
                row.update(shunt_raw=u16(b, e + 3), config=u16(b, e + 5), word7=u16(b, e + 7))
            elif t == 0x30:
                d = u32(b, e + 3)
                row.update(value=(d & 0xffff) * 1000 if not d & 0x30000 else d & 0xffff, value_scaled=not d & 0x30000,
                           bits18_20=d >> 18 & 7, bits21_23=d >> 21 & 7)
            elif t not in SENSOR_TYPES:
                row["note"] = "device type not in the R470 sensor map (0x30, 0x4b..0x4e): no sensor"
        if es >= 19:
            row["dword15"] = u32(b, e + 15)
        named = set(range(3, 9)) if "shunt_raw" in row else set(range(3, 7)) if "value" in row else set()
        named |= set(range(15, 19)) if es >= 19 else set()
        row["unknown"] += [[k, 1, b[e + k]] for k in range(3, es) if k not in named]
        rows.append(row)
    ev = ["r470-psens10", "psens10-nouveau"] + (["ina3221"] if devs else [])
    return section(status, ev, version=v, header=hdr, entries=rows,
                   note="INA219 / INA209: u16 +3 shunt (R470 sets the 1/256 flag off: mOhm; nouveau: byte +3 mOhm, byte +4 "
                        "bit 6 disabled), u16 +5 config (nouveau), u16 +7 not named; ADS1112: u32 +3 positional")

def power_sensors(b, a, base=None, generation=None):
    """Power Sensors: 0x1X by the R470 reader (any generation); 0x2X and above by #1419 (power.py), with the R470
    reading added on Kepler images."""
    v = u8(b, a)
    if v is not None and v & 0xf0 == 0x10:
        return psens10(b, a, base)
    s = power.power_sensors(b, a, base)
    if generation == "Kepler" and s.get("status") == "decoded" and s.get("version", 0) & 0xf0 == 0x20:
        hs, es = s["header"]["header_size"], s["header"]["entry_size"]
        bad = []
        for i, row in enumerate(s["entries"]):
            if row["class"] > 3:
                bad.append(i)
            e = a + hs + i * es
            if row["class"] == 1 and isinstance(row.get("device"), dict) and row["device"].get("type") == 0x4e and es >= 17:
                x = {"word13": u16(b, e + 13), "byte15": b[e + 15]}
                if es >= 21:
                    w17 = u16(b, e + 17)
                    x.update(word17=w17, word17_r470=w17 or 0x1000, word19=u16(b, e + 19))
                row["r470"] = x
        if bad:
            s["r470_flag"] = "entries %s: class above 3, R470 rejects the table" % bad
    return s

# ---------------------------------------------------------------- Power Policy 0x1X (R470 _nv000212rm reads nothing)

def power_policy(b, a):
    v = u8(b, a)
    if v is None or v & 0xf0 != 0x10:
        return tables.power_policy(b, a)
    if not _end(b, a, 4):
        return section("truncated", ["r470-pp10", "pp10"], version=v)
    hs, es, n = b[a + 1:a + 4]
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "tgp_index": None}
    if hs < 4 or (n and es < 6):
        return unsupported(["r470-pp10", "pp10"], "header < 4 or entry < 6: the envytools layout does not fit (a vbios-lab "
                           "bound, not a stock rule: R470 accepts version 0x1X and reads nothing)", version=v, header=hdr)
    if not _end(b, a, hs):
        return section("truncated", ["r470-pp10", "pp10"], version=v, header=hdr)
    hdr["unknown"] = [[k, 1, b[a + k]] for k in range(4, hs)]
    rows, status = [], "decoded"
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, es):
            status = "truncated"; break
        row = {"byte0": b[e], "byte1": b[e + 1]}
        if es == 6:
            row["avg_mw"] = u32(b, e + 2)
        elif es >= 14:
            row.update(min_mw=u32(b, e + 2), avg_mw=u32(b, e + 6), peak_mw=u32(b, e + 10))
            if es >= 0x16:
                row["unkn12"] = u32(b, e + 0x12)
        rows.append(row)
    return section(status, ["r470-pp10", "pp10", "pp-unit"], version=v, header=hdr, entries=rows,
                   note="stock R470 accepts version 0x1X and reads nothing; field names are envytools' (POWER BUDGET)")

# ---------------------------------------------------------------- Voltage Device Table 0x50 modes (R470 _nv000210rm)

def vdt50(b, a, generation=None):
    """power.vdt50 (nvdriver #1416, envytools GPIO modes) with the R470 mode handlers: mode 1 decoded by R470's
    reading, the entry valid bit of modes 0 / 1, and the R470 header arithmetic of the GPIO modes."""
    s = power.vdt50(b, a)
    if generation != "Kepler" or s.get("version") != 0x50 or "header" not in s or not _end(b, a, 26):
        return s
    hs, es, n = s["header"]["header_size"], s["header"]["entry_size"], s["header"]["entry_count"]
    mode = b[a + 4] & 0x0f
    if mode not in (0, 1, 2):
        return s
    mn, mx = u32(b, a + 10) & 0x1fffff, u32(b, a + 14) & 0x1fffff
    base, step = r470_s22(u32(b, a + 18)), r470_s22(u32(b, a + 22))
    r = {"min_uv": mn, "max_uv": mx, "base_uv": base, "step_uv": step}
    if step:
        lo, hi = _div0(mn - base, step), _div0(mx - base, step)
        r["vid_range"] = sorted([lo & 0xff, hi & 0xff])
    if mode == 1:
        rows, status = [], "decoded"
        for i in range(n):
            e = a + hs + i * es
            if es < 4 or not _end(b, e, 4):
                status = "truncated" if es >= 4 else "refused"; break
            w = u32(b, e)
            rows.append({"valid": bool(w >> 31), "byte0": w & 0xff, "byte1": w >> 8 & 0xff, "bit16": w >> 16 & 1,
                         "index": w >> 23 & 0xff, "unknown": [[17, 6, w >> 17 & 0x3f]] + [[k, 1, b[e + k]] for k in range(4, es)]})
        g = dict(r, mode=1, pwm=False, gpio_vid_mask=b[a + 6], word7=u16(b, a + 7), byte9=b[a + 9])
        levels = [[k, base + k * step] for k in range(r["vid_range"][0], r["vid_range"][1] + 1)] if step else []
        return section(status, ["r470-vdt50-modes", "vdt50", "vdt50-settle"], version=0x50, header=s["header"], fields=g, entries=rows,
                       vid_levels=[l for l in levels if mn <= l[1] <= mx], nvdriver_1416="refused: mode is not PWM (3)",
                       unknown=[[5, 1, b[a + 5]], [21, 1, b[a + 21]], [25, 1, b[a + 25]]] + [[k, 1, b[a + k]] for k in range(26, hs)],
                       note="R470 mode 1: GPIO VID; header min / max / base / step as mode 2, VID n = base + n x step "
                            "within [min, max]; one GPIO entry per VID bit (bit 31 valid, bits 23..30 index; bytes 0, 1 "
                            "name the GPIO, not established); envytools prints byte 4 bit 0 as PWM")
    s["r470"] = r
    s["evidence"] = s["evidence"] + ["r470-vdt50-modes"]
    if mode == 2:
        f = s["fields"]
        diff = [k for k in ("min_uv", "max_uv", "base_uv", "step_uv") if f.get(k) != r[k]]
        if diff:
            s["r470"]["flag"] = "R470 reads %s otherwise (22-bit signed base / step, min / max & 0x1fffff)" % ", ".join(diff)
    if mode == 0:
        for row in s.get("entries", []):
            row["valid_r470"] = bool(row["unknown"][1][2])
    return s

# ---------------------------------------------------------------- BIT 'P' +0x18 (R470 _nv000178rm), envytools THERMAL COOLERS

def cooler(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["r470-cooler"], reason="pointer outside the file")
    if v != 0x10:
        return unsupported(["r470-cooler"], "version 0x%02x (R470 reads 0x10)" % v, version=v)
    if not _end(b, a, 4):
        return section("truncated", ["r470-cooler"], version=v)
    hs, es, n = b[a + 1:a + 4]
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if hs < 4 or n > 10:
        return section("refused", ["r470-cooler"], version=v, header=hdr, reason="R470 refuses header < 4 or more than 10 entries")
    read = 20 if es >= 20 else 16 if es >= 16 else 10
    rows, status = [], "decoded"
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, max(es, read)):
            status = "truncated"; break
        row = {"enable": b[e], "mode": b[e + 1], "r470_selects": b[e] & 0xf == 1 and b[e + 1] & 7 == 1,
               "words": [[k, 2, u16(b, e + k)] for k in range(2, read, 2)]}
        if es > read:
            row["unknown"] = [[k, 1, b[e + k]] for k in range(read, es)]
        rows.append(row)
    sel = [i for i, r in enumerate(rows) if r["r470_selects"]]
    return section(status, ["r470-cooler", "cooler-envytools"], version=v, header=hdr, entries=rows,
                   r470_selected_entry=sel[0] if sel else None,
                   note="R470 reads the entries as dwords (5 for entries >= 20 bytes, 4 for 16..19, else 2 and a word) and "
                        "uses the first entry with byte 0 & 0xf = 1 and byte 1 & 7 = 1; envytools: enable, mode, +8 PWM "
                        "frequency, +10 duty max, +12 duty offset (words kept raw)")

# ---------------------------------------------------------------- the Kepler pass

def annotate(out, b, base, exp):
    """Kepler images: R470 readings added to decoded sections, and the 'P'+0x18 table as a section."""
    ps = out.get("pstate")
    if isinstance(ps, dict) and ps.get("status") == "decoded" and ps.get("version") == 0x40 and "rel" in ps:
        pstate40_r470(b, base + ps["rel"], ps)
        ps["evidence"] = ps["evidence"] + ["r470-pstate40"]
        # the R470 rule as its own section, beside the R580-rule `domains`; never merged into one truth
        import domain_identity
        ps["domains_r470"] = domain_identity.pstate40_domains(b, base + ps["rel"], domain_identity.R470)
        ps["evidence"] = ps["evidence"] + [k for k in ps["domains_r470"]["evidence"] if k not in ps["evidence"]]
    elif isinstance(ps, dict) and isinstance(ps.get("version"), int) and ps["version"] not in (0x40, 0x50, 0x60):
        ps["r470_rejects"] = "R470 _nv000215rm accepts P-state versions 0x40, 0x50, 0x60 only"
    v = out.get("voltage")
    if isinstance(v, dict) and isinstance(v.get("version"), int) and v["version"] not in (0x30, 0x40, 0x50):
        v["r470_rejects"] = "R470 _nv000210rm accepts VDT versions 0x30, 0x40, 0x50 only (family by & 0xf0, then the exact version)"
    P = out.get("bit", {}).get("P")
    ptr = (P or {}).get("public_pointers", {}).get("0x18") if (P or {}).get("version") == 2 else None
    if not ptr:
        out["thermal_cooler"] = section("absent", ["r470-cooler"], reason="no 'P' version 2 dword 0x18")
    else:
        rel = resolve(ptr, exp)
        out["thermal_cooler"] = cooler(b, base + rel)
        out["thermal_cooler"]["rel"] = rel
    return out
