"""Decoders of voltage and power tables: Voltage Device Table 5.0 ('P'+0x0c), Voltage Device 1.x ('P'+0x6c),
Voltage Rail 1.x/2.x ('P'+0x68), the 0x30 table behind 'P'+0x20 (VFE variables and equations), voltage map 0x10,
Power Sensors ('P'+0x28) and the external power monitor (INA3221) it names through the DCB.
Version-checked, bounded by the table header and the file; unknown fields stay raw. Sources: evidence.py.
"""
from container import u8, u16, u32
from evidence import section, unsupported
import display, power_counter

def _end(b, a, n):
    return 0 <= a and a + n <= len(b)

def s22(raw):
    """22-bit signed value of the low 22 bits (#1416 base / scale rule)."""
    low = raw & 0x3fffff
    return low - 0x400000 if low & 0x200000 else low

# ---------------------------------------------------------------- Voltage Device Table 5.0 ('P'+0x0c), pending #1416

def vdt50(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["vdt50"], reason="pointer outside the file")
    if v != 0x50:
        return unsupported(["vdt50"], "version 0x%02x (only 0x50)" % v, version=v)
    if not _end(b, a, 4):
        return section("truncated", ["vdt50"], version=v)
    hs, es, n = b[a + 1:a + 4]
    if hs < 26:
        return section("refused", ["vdt50"], version=v, reason="header size %d < 26" % hs)
    if not _end(b, a, hs):
        return section("truncated", ["vdt50"], version=v)
    # stock waits this long after a voltage change (OBJTMR delay, ns = us * 1000); shorter headers: byte 5 * 64
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n, "settle_us": u16(b, a + 27) if hs >= 29 else b[a + 5] << 6}
    mode = b[a + 4] & 0x0f
    f = {"mode": mode, "pwm": mode == 3, "pwm_frequency_hz": u32(b, a + 6) & 0xffffff,
         "min_uv": u32(b, a + 10) & 0x1fffff, "max_uv": u32(b, a + 14) & 0x1fffff,
         "base_uv": s22(u32(b, a + 18)), "offset_scale_uv": s22(u32(b, a + 22))}
    if mode == 3:
        f["pwm_duty_step"] = b[a + 21] or 1
    raw = [[4, 1, b[a + 4]], [5, 1, b[a + 5]], [9, 1, b[a + 9]], [21, 1, b[a + 21]], [25, 1, b[a + 25]]]
    if hs >= 29:
        raw += [[26, 1, b[a + 26]], [27, 2, u16(b, a + 27)]]
    raw += [[k, 1, b[a + k]] for k in range(29, hs)]
    out = section("decoded", ["vdt50", "vdt50-settle"], version=v, header=hdr,
                  fields=f, unknown=raw, note="entries not decoded (no established layout); byte 4: #1416 mode = low nibble, "
                  "envytools flag bits")
    if mode == 2:          # GPIO VID, levels generated from the header (envytools nvbios.c; Kepler and GM20x boards)
        step = u16(b, a + 22); step = step - 0x10000 if step & 0x8000 else step
        g = {"mode": mode, "pwm": False, "gpio_vid_mask": b[a + 6], "min_uv": u32(b, a + 10), "max_uv": u32(b, a + 14),
             "base_uv": u32(b, a + 18) & 0xffffff, "step_uv": step}
        levels, uv = [], g["base_uv"]
        for vid in range(1 << bin(g["gpio_vid_mask"]).count("1")):
            if step == 0 or (step > 0 and uv > g["max_uv"]) or (step < 0 and uv < g["min_uv"]):
                break
            if g["min_uv"] <= uv <= g["max_uv"]:
                levels.append([vid, uv])
            uv += step
        raw = [[4, 1, b[a + 4]], [5, 1, b[a + 5]], [7, 2, u16(b, a + 7)], [9, 1, b[a + 9]], [21, 1, b[a + 21]], [24, 2, u16(b, a + 24)]]
        raw += [[k, 1, b[a + k]] for k in range(26, hs)]
        return section("decoded", ["vdt50-gpio", "vdt50-settle"], version=v, header=hdr,
                       fields=g, vid_levels=levels, unknown=raw, nvdriver_1416="refused: mode is not PWM (3)",
                       note="GPIO VID mode, levels from the header (envytools); entries not decoded; VID n = base + n x step "
                            "within [min, max]")
    if mode == 0:          # GPIO VID, one entry per VID (envytools nvbios.c "entry-based")
        g = {"mode": mode, "pwm": False, "gpio_vid_mask": b[a + 6]}
        rows, status = [], "decoded"
        for i in range(n):
            e = a + hs + i * es
            if es < 4 or not _end(b, e, max(es, 4)):
                status = "truncated" if es >= 4 else "refused"; break
            w = u32(b, e)
            rows.append({"uv": w & 0x1fffff, "vid": (u16(b, e + 2) >> 7) & 0xff, "unknown": [[21, 2, w >> 21 & 3], [31, 1, w >> 31]]
                         + [[k, 1, b[e + k]] for k in range(4, es)]})
        raw = [[4, 1, b[a + 4]], [5, 1, b[a + 5]]] + [[k, 1, b[a + k]] for k in range(7, hs)]
        return section(status, ["vdt50-gpio", "vdt50-settle"], version=v, header=hdr,
                       fields=g, entries=rows, unknown=raw, nvdriver_1416="refused: mode is not PWM (3)",
                       note="GPIO VID mode, one entry per VID (envytools): uV = entry & 0x1fffff, VID = (u16 at +2 >> 7) & 0xff")
    why = [w for w, bad in (("mode is not PWM (3)", mode != 3), ("min < 400000 uV", f["min_uv"] < 400000),
                            ("max > 1600000 uV", f["max_uv"] > 1600000), ("min > max", f["min_uv"] > f["max_uv"]),
                            ("scale 0", f["offset_scale_uv"] == 0)) if bad]
    if why:
        out.update(status="refused", reason="#1416 refuses the table: " + ", ".join(why))
    return out

def vid_pwm_uv(fields, period, duty):
    """#1416 arithmetic: uV for a PWM period and duty (caller-supplied register values), or None when #1416 refuses."""
    if period == 0 or duty > period:
        return None
    sc = fields["offset_scale_uv"]
    eff = period - duty if sc < 0 else duty
    x = eff * sc
    uv = fields["base_uv"] + (x // period if x >= 0 else -(-x // period))      # division truncates toward zero
    return uv if fields["min_uv"] <= uv <= fields["max_uv"] and 500000 <= uv <= 1500000 else None

# ---------------------------------------------------------------- Voltage Device 1.x ('P'+0x6c), pending #1313 / #332

OPS = {1: "DEFAULT", 2: "LPWR_SLEEP", 3: "IPC_VMIN", 4: "DEFAULT_THERM"}

def _hdr(b, a, key, versions, min_entry):
    v = u8(b, a)
    if v is None:
        return section("absent", [key], reason="pointer outside the file")
    if v & 0xf0 not in versions:
        return unsupported([key], "version 0x%02x" % v, version=v)
    if not _end(b, a, 4):
        return section("truncated", [key], version=v)
    hs, es, n = b[a + 1:a + 4]
    me = min_entry(v) if callable(min_entry) else min_entry
    if hs < 4 or es < me or not 1 <= n <= 32:
        return section("refused", [key], version=v, reason="header %d, entry %d (>= %d), count %d (1..32)" % (hs, es, me, n))
    if not _end(b, a, hs + es * n):
        return section("truncated", [key], version=v)
    return v, hs, es, n

# GPIO functions of the voltage select pins 0..7, by rail (stock _nv000275rm, lists 05 06 07 1b 93..96 and d1..d8, taken back
# to DCB codes with the table that _nv059995rm reads)
VID_PINS = ((0x04, 0x05, 0x06, 0x1a, 0x73, 0x74, 0x75, 0x76), (0xbb, 0xbc, 0xbd, 0xbe, 0xbf, 0xc0, 0xc1, 0xc2))

def _vid(raw, rail, min_uv, max_uv, base, step):
    """Type 1 entry: the voltage is base + code * step, and the code stands on GPIO pins (_nv000275rm). None when stock refuses it."""
    mask, fixed = raw & 0xff, raw >> 8 & 0xff
    low = mask & -mask
    if not step or not mask or mask & fixed or (mask // low + 1) & (mask // low):
        return None
    codes = sorted(int((uv - base) / step) & 0xff for uv in (min_uv, max_uv))
    if any(c & fixed != fixed or c & ~(mask | fixed) for c in codes):
        return None
    pins = VID_PINS[rail] if rail < len(VID_PINS) else ()
    return {"mask": mask, "fixed": fixed, "code_min": codes[0], "code_max": codes[1],
            "pins": [pins[i] for i in range(8) if mask >> i & 1] if pins else None}

def voltage_device(b, a):
    h = _hdr(b, a, "vdev10", (0x10,), 24)
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    rows = []
    for i in range(n):
        e = a + hs + i * es
        p1, p2 = u32(b, e + 8), u32(b, e + 12)
        row = {"type": b[e], "pwm": b[e] == 0x02, "rail_index": b[e + 1], "settle_us": u16(b, e + 2),
               "pwm_frequency_hz": None if b[e] == 1 else u32(b, e + 4) & 0xffffff, "ext_device_index": None if b[e + 7] == 0xff else b[e + 7],
               "min_uv": p1 & 0xffffff, "operation": OPS.get((p1 >> 24) + 1, (p1 >> 24) + 1),
               "max_uv": p2 & 0xffffff, "hi_offset_flag": p2 >> 24 & 1,
               "base_uv": s22(u32(b, e + 16)), "offset_scale_uv": s22(u32(b, e + 20)),
               "voltage_steps": b[e + 19],
               "unknown": [[15, 1, p2 >> 25], [23, 1, b[e + 23]]] + [[k, 1, b[e + k]] for k in range(28 if es >= 32 else 24, es)]}
        if b[e] == 1:
            row["vid"] = _vid(u32(b, e + 4), b[e + 1], row["min_uv"], row["max_uv"], row["base_uv"], row["offset_scale_uv"])
            row["unknown"].insert(0, [6, 1, b[e + 6]])
        if es >= 32:
            p5 = u32(b, e + 24); row["gpio_function"] = p5 & 0xff; row["hi_offset"] = p5 >> 8
        rows.append(row)
    return section("decoded", ["vdev10", "vdev10-names"], version=v, header={"header_size": hs, "entry_size": es, "entry_count": n,
                   "unknown": [[k, 1, b[a + k]] for k in range(4, hs) if _end(b, a, k + 1)]}, entries=rows)

def voltage_rail(b, a):
    h = _hdr(b, a, "vrail", (0x10, 0x20), lambda v: 7 if v & 0xf0 == 0x10 else 17)
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    if hs < 5:
        return section("refused", ["vrail"], version=v, reason="header %d < 5" % hs)
    none = lambda x: None if x == 0xff else x
    rows = []
    for i in range(n):
        e = a + hs + i * es
        row = {"boot_uv": u32(b, e)}
        if v & 0xf0 == 0x10:
            row.update(rel_limit_vfe=none(b[e + 4]), alt_rel_limit_vfe=none(b[e + 5]), ov_limit_vfe=none(b[e + 6]))
            for k, name in enumerate(("power_equation", "boot_voltage_vfe", "vmin_limit_vfe", "margin_limit_vfe"), 7):
                if k < es:
                    row[name] = b[e + k] if k == 7 else none(b[e + k])
            row["unknown"] = [[k, 1, b[e + k]] for k in range(11, es)]
        else:
            row["unknown"] = [[k, 1, b[e + k]] for k in range(4, es)]
        rows.append(row)
    return section("decoded", ["vrail"] + ["vrail-names"] * (v & 0xf0 == 0x10), version=v, header={"header_size": hs, "entry_size": es, "entry_count": n,
                   "split_rail": b[a + 4] == 1, "hal_raw": b[a + 4], "unknown": [[k, 1, b[a + k]] for k in range(5, hs)]}, entries=rows)

# ---------------------------------------------------------------- 'P'+0x20 version 0x30: VFE variables and equations

VFE_VAR = {0: "disabled", 1: "frequency", 2: "voltage", 3: "temperature", 4: "fuse", 5: "product", 6: "sum"}
VFE_EQU = {1: "quadratic", 2: "min/max", 3: "compare", 4: "type 4", 5: "type 5"}

def vfe30(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["vfe30"], reason="pointer outside the file")
    if v != 0x30:
        return unsupported(["vfe30"], "version 0x%02x (only 0x30)" % v, version=v)
    if not _end(b, a, 7):
        return section("truncated", ["vfe30"], version=v)
    hs, vs, vn, qs, qn, poll = b[a + 1:a + 7]
    if hs < 7 or vs < 22 or qs < 24:
        return section("refused", ["vfe30"], version=v, reason="header %d, variable entry %d, equation entry %d "
                       "(#332: 7, 25, 24; master GV100 reader: >= 22, >= 24)" % (hs, vs, qs))
    qa = a + hs + vn * vs
    if not _end(b, qa, qn * qs):
        return section("truncated", ["vfe30"], version=v)
    var = [b[a + hs + i * vs] for i in range(vn)]
    equ = []
    for i in range(qn):
        e = qa + i * qs
        equ.append({"type": b[e], "variable": b[e + 1], "next": None if b[e + 2] == 0xff else b[e + 2], "output_type": b[e + 0x17] & 0x0f})
    hist = lambda xs, names: {names.get(x, str(x)): xs.count(x) for x in sorted(set(xs))}
    out = section("decoded", ["vfe30", "vfe30-gv100"], version=v, header={"header_size": hs, "variable_entry_size": vs,
                  "variable_count": vn, "equation_entry_size": qs, "equation_count": qn, "polling_period_ms": poll},
                  variable_types=var, equations=equ, variable_type_counts=hist(var, VFE_VAR),
                  equation_type_counts=hist([q["type"] for q in equ], VFE_EQU),
                  note="variable and equation parameters are positional (not decoded); BIT document name: Continuous "
                       "Virtual Binning table; envytools: VOLT MAPPING")
    bad = [i for i, t in enumerate(var) if t > 6] + [i for i, q in enumerate(equ) if q["type"] > 5]
    if bad:
        out["flag"] = "type outside #332's ranges (variable > 6 or equation > 5): #332 refuses the table"
    return out

# ---------------------------------------------------------------- voltage map 0x10 ('P'+0x20)

def vmap10(b, a):
    v = u8(b, a)
    if v is None or not _end(b, a, 4):
        return section("absent" if v is None else "truncated", ["vmap10"], version=v)
    if v & 0xf0 != 0x10:
        return unsupported(["vmap10"], "version 0x%02x (only 0x1X)" % v, version=v)
    hs, es, n = b[a + 1:a + 4]
    if hs < 4 or es < 20 or n > 0x80:
        return section("refused", ["vmap10"], version=v, reason="header %d, entry %d (< 20 bytes), count %d (> 0x80)" % (hs, es, n))
    if not _end(b, a, hs):
        return section("truncated", ["vmap10"], version=v)
    rows, status = [], "decoded"
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, 20):
            status = "truncated"; break
        rows.append({"min": u32(b, e) & 0x1fffff, "max": u32(b, e + 4) & 0x1fffff,
                     "coefficients": [u32(b, e + 8 + 4 * k) for k in range(3)]})
    return section(status, ["vmap10"], version=v, header={"header_size": hs, "entry_size": es, "entry_count": n,
                   "unknown": [[k, 1, b[a + k]] for k in range(4, hs) if _end(b, a, k + 1)]}, entries=rows)

# ---------------------------------------------------------------- Power Sensors ('P'+0x28) and INA3221, pending #1419

DEVICES = {0x4c: "INA219", 0x4d: "INA209", 0x4e: "INA3221"}
SHUNTS = {0x4c: 1, 0x4e: 3}      # shunt words of a class 1 entry at +5; the config word follows them

def i2c_device(b, base, index):
    """DCB I2C devices table (DCB+0x12) entry `index` with its port, as #1419 finds the INA3221; or a reason."""
    dcb = u16(b, base + 0x36)
    if not dcb or u32(b, base + dcb + 6) != display.DCB_SIG:
        return "no DCB"
    d = base + dcb
    t, pt = u16(b, d + 0x12), u16(b, d + 4)
    if not t or not _end(b, base + t, 4):
        return "no I2C devices table"
    a = base + t
    hs, n, es = b[a + 1:a + 4]
    if hs < 4 or not 1 <= n <= 32 or es < 4 or index >= n or not _end(b, a + hs + index * es, 4):
        return "I2C devices table header %d, count %d, entry %d; index %d" % (hs, n, es, index)
    e = a + hs + index * es
    out = {"type": b[e], "type_name": DEVICES.get(b[e]), "address_8bit": b[e + 1], "address_7bit": b[e + 1] >> 1,
           "secondary_port": bool(b[e + 2] >> 4 & 1)}
    if not pt or not _end(b, base + pt, 6):
        return dict(out, port_note="no I2C port table")
    p = base + pt
    phs, pn, pes = b[p + 1:p + 4]
    if phs < 6 or pes < 4:
        return dict(out, port_note="port table header %d, entry %d" % (phs, pes))
    logical = (b[p + 5] if out["secondary_port"] else b[p + 4]) & 0x0f
    out["logical_port"] = None if logical == 0xf else logical
    if out["logical_port"] is not None and logical < pn and _end(b, p + phs + logical * pes, 4):
        e = display.ccb_entry(b[p], u32(b, p + phs + logical * pes)); e.pop("unused", None)
        out["port"] = e
    return out

def power_sensors(b, a, base=None):
    v = u8(b, a)
    if v is None:
        return section("absent", ["psens"], reason="pointer outside the file")
    if v < 0x20:
        return unsupported(["psens"], "version 0x%02x (#1419 reads 0x20 and above)" % v, version=v)
    if not _end(b, a, 4):
        return section("truncated", ["psens"], version=v)
    hs, es, n = b[a + 1:a + 4]
    if hs < 4 or es < 13 or not 1 <= n <= 32:
        return section("refused", ["psens"], version=v, reason="header %d, entry %d, count %d (#1419: >= 4, >= 13, 1..32)" % (hs, es, n))
    if not _end(b, a, hs):
        return section("truncated", ["psens"], version=v)
    rows, status = [], "decoded"
    for i in range(n):
        e = a + hs + i * es
        if not _end(b, e, es):
            status = "truncated"; break
        row = {"class": b[e] & 0x0f, "class_raw": b[e]}
        named = {0}
        if row["class"] == 0:
            row["skipped_by_stock"] = True
        elif row["class"] == 1:
            row["i2c_device_index"], fx = b[e + 1], b[e + 2] & 1
            named.add(1)
            if base is not None:
                row["device"] = i2c_device(b, base, b[e + 1])
            dev = row.get("device")
            channels = SHUNTS.get(dev.get("type")) if isinstance(dev, dict) else None
            if channels:
                sh = [u16(b, e + 5 + 2 * k) for k in range(channels)]
                row.update(shunt_fx8_8=bool(fx), shunt_raw=sh, shunt_mohm=[x / 256 if fx else x for x in sh],
                           config=u16(b, e + 5 + 2 * channels))
                named |= set(range(5, 7 + 2 * channels))
                if channels == 1:                      # INA219; the name is an inference: 0x4000 and 0x2000 fit this register of the chip
                    row["calibration"] = u16(b, e + 9); named |= {9, 10}
                if channels == 3 and es >= 21:         # INA3221 (stock takes a slope of 0 as 1.0)
                    row.update(mask_enable=u16(b, e + 13), gpio_function=b[e + 15], current_slope=(u16(b, e + 17) or 4096) / 4096,
                               current_offset_raw=u16(b, e + 19))
                    named |= {13, 14, 15, 17, 18, 19, 20}
                if any(m > 100 for m in row["shunt_mohm"]):
                    row["flag"] = "shunt above 100 mOhm (#1419 refuses)"
            else:
                row["note"] = "no shunts named: the I2C device is not an INA3221 or INA219, or it was not found"
        elif row["class"] == 2:
            row.update(power_counter.sensor(b[e:e + es]))   # a counter in the GPU: no I2C device and no shunt
            named |= {1, 5, 11, 12} | ({13, 14, 15, 16, 17, 18, 19, 20} if "extra_words" in row else set())
        row["unknown"] = [[k, 1, b[e + k] & (0xfe if k == 2 and ("shunt_raw" in row or row["class"] == 2) else
                                    0xf if k == 9 and row["class"] == 2 else 0xff)]
                          for k in range(1, es) if k not in named and row["class"]]
        row["unknown"] = [x for x in row["unknown"] if x[2]]
        if not row["unknown"]:
            del row["unknown"]
        rows.append(row)
    ev = ["psens", "psens-class", "psens-config"] + (["ina3221"] if any("device" in r for r in rows) else []) + ["psens-counter"] * any(r["class"] == 2 for r in rows)
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if hs >= 8:
        hdr["ba_script_pointer"] = u32(b, a + 4)
    left = [[k, 1, b[a + k]] for k in range(8 if hs >= 8 else 4, hs) if b[a + k]]
    return section(status, ev + ["psens-names"], version=v, header=dict(hdr, **({"unknown": left} if left else {})), entries=rows)
