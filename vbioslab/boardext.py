"""Board tables added in 0.9.8: memory clock per P-state and strap (BIT 'P' +0x54), fan cooler / policy / test (+0x58,
+0x5c, +0x64), DI/DT settings (+0x60), noise-aware PLL (BIT 'C' version 1 +14), virtual straps (BIT 'V') and the
DisplayPort info table (BIT 'd').

Layouts follow the 580.178.04 readers named in evidence.py ("mclk-strap", "fan-*", "didt", "napll", "vstrap",
"dp-info"). Public names (envytools, nouveau, the NVIDIA BIT document) are used only for a field that the stock
reader takes from the same place. Bytes without a name stay in "unknown" as [offset, width, value].
"""
from container import u8, u16, u32, resolve
from evidence import section, unsupported
from therm import _end, head, rows

def _temp(v):
    """A temperature word: 1/32 degC (stock multiplies by 8 to get its 1/256 degC format)."""
    return v / 32

def _start(b, a, key, version, need_hs, need_es, mask=0xff):
    """(header dict, None) or (None, section): the four-byte header with stock's size checks."""
    h = head(b, a, key)
    if isinstance(h, dict):
        return None, h
    v, hs, es, n = h
    if v & mask != version:
        return None, unsupported([key], "version 0x%02x (only 0x%02x, mask 0x%02x)" % (v, version, mask), version=v)
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if hs < need_hs or es < need_es:
        return None, section("refused", [key], version=v, header=hdr,
                             reason="header size < %d or entry size < %d (stock 0x40)" % (need_hs, need_es))
    if not _end(b, a, hs):
        return None, section("truncated", [key], version=v, header=hdr)
    return hdr, None

# ---------------------------------------------------------------- Memory clock per P-state and strap (P+0x54)

def pstate_of(sel):
    """Stock's reading of the selector byte: 0..15 = P-state 15 - value; 0x10 matches the selector 0x10; 0xff = not used."""
    return {"pstate": 15 - sel} if sel < 0x10 else {"selector_0x10": True} if sel == 0x10 else \
           {"not_used": True} if sel == 0xff else {"unknown_selector": True}

def pstate_memory_clock(b, a):
    key = "mclk-strap"
    v = u8(b, a)
    if v is None:
        return section("absent", [key], reason="pointer outside the file")
    if v != 0x10:
        return unsupported([key], "version 0x%02x (stock accepts 0x10)" % v, version=v)
    if not _end(b, a, 6):
        return section("truncated", [key], version=v)
    hs, ehs, ses, straps, n = b[a + 1:a + 6]
    # The names that _declared_size (vbios_locate) knows: one entry is its own header and one value for each strap.
    hdr = {"header_size": hs, "entry_size": ehs, "strap_entry_size": ses, "strap_entry_count": straps, "entry_count": n}
    if hs < 6:
        return section("refused", [key], version=v, header=hdr, reason="header size %d < 6 (stock 0xffff)" % hs)
    out, status = [], "decoded"
    for i in range(n):
        e = a + hs + i * (ehs + ses * straps)
        w = u16(b, e)
        vals = [u16(b, e + (s + 1) * ses) for s in range(straps)]         # stock: (strap + 1) x value size, not the header size
        if w is None or None in vals:
            status = "truncated"; break
        kind = w >> 8 & 0xf
        row = {"index": i, "selector": w & 0xff, **pstate_of(w & 0xff), "kind": kind, "used_by_stock": kind == 3,
               "mhz_by_strap": [x & 0x3fff for x in vals]}
        if w >> 12: row["byte1_high"] = w >> 12
        if any(x >> 14 for x in vals): row["bits14_15_by_strap"] = [x >> 14 for x in vals]
        out.append(row)
    return section(status, [key], version=v, header=hdr, entries=out,
                   note="the strap is a hardware value (virtual strap field 5, translated by the BIT M strap table), not in "
                        "the file; 0 MHz = no value for this strap (stock returns an error)")

# ---------------------------------------------------------------- Fan cooler (P+0x58)

def fan_cooler(b, a):
    key = "fan-cooler"
    hdr, bad = _start(b, a, key, 0x10, 4, 0x16)
    if bad:
        return bad
    es = hdr["entry_size"]
    fmt = "2b6d" if es >= 0x1a else "2b5d"

    def one(i, f):
        e = a + hdr["header_size"] + i * es
        t = b[e]
        if t not in (1, 2):
            return {"type": t, "skipped_by_stock": True, "raw": b[e:e + es].hex()}
        r = {"type": t, "duty_min_percent": b[e + 2], "duty_max_percent": b[e + 3],
             "tach_gpio_function": b[e + 4], "tach_pulses_per_revolution": b[e + 5], "pwm_gpio_function": b[e + 10],
             "pwm_frequency_hz": u32(b, e + 10) >> 8, "rpm_min": u16(b, e + 14), "rpm_max": u16(b, e + 16),
             "max_fan_hold_ms": u16(b, e + 20), "pwm_scale": u16(b, e + 6) / 4096, "pwm_offset": u16(b, e + 8), "unknown": [[1, 1, b[e + 1]]]}
        for k in ("tach_gpio_function", "pwm_gpio_function"):
            if r[k] == 0xff: r[k] = None                                     # 0xff = no GPIO
        if t == 2:                                                           # the speed loop
            r["speed_gain"] = u16(b, e + 18) / 65536
        if es >= 0x1a:
            r["max_fan_duty_percent"] = b[e + 23]
            if t == 2:
                r["max_duty_drop_percent"] = b[e + 22] or None
            r["unknown"].append([24, 2, u16(b, e + 24)])                     # the parser does not use it
        return r
    ents, status = rows(b, a, hdr["header_size"], es, hdr["entry_count"], key, fmt, one)
    return section(status, [key, "fan-public", "fan-cooler-use"], version=0x10, header=dict(hdr, unknown=[[k, 1, b[a + k]] for k in range(4, hdr["header_size"])]),
                   entries=ents)

# ---------------------------------------------------------------- Fan policy (P+0x5c)

def fan_policy(b, a):
    key = "fan-policy"
    hdr, bad = _start(b, a, key, 0x10, 4, 0x21)
    if bad:
        return bad
    es, hs = hdr["entry_size"], hdr["header_size"]
    fmt = "3b1w12d1b" if es >= 0x36 else "3b1w12d" if es >= 0x35 else "3b1w7d"

    def one(i, f):
        e = a + hs + i * es
        if b[e] != 1:
            return {"type": b[e], "skipped_by_stock": True}
        w = lambda o: u16(b, e + o)
        gain = lambda o: w(o) / 65536
        r = {"type": 1, "flags": b[e + 1], "controls": "speed" if b[e + 1] & 1 else "duty", "cooler_index": b[e + 2], "sampling_ms": w(3),
             "curve": [{"temp_c": _temp(w(0x15 + 4 * k)), "duty_percent": b[e + 0x11 + k], "rpm": w(0x17 + 4 * k)} for k in range(3)],
             "filter": {"fast_gain": gain(9), "slow_gain_min": gain(5), "slow_gain_max": gain(7), "slow_gain_exponent": b[e + 11], "slow_every_samples": b[e + 12],
                        "width_cooling_c": w(13) / 32, "width_heating_c": w(15) / 32},
             "unknown": [[20, 1, b[e + 20]]]}                                # the parser does not use it
        r["fan_stop"] = None
        if es >= 0x35:
            if b[e + 1] & 2:
                r["fan_stop"] = {"on_by_default": bool(b[e + 1] & 4), "stop_below_c": w(33) / 32, "start_from_c": w(35) / 32, "stop_below_mw": u32(b, e + 37),
                                 "start_from_mw": u32(b, e + 41), "power_filter_gain": w(45) / 4096, "minimum_run_ms": w(47),
                                 "power_channel_index": None if b[e + 49] == 0xff else b[e + 49]}
            else:
                r["unknown"] += [[o, n, v] for o, n in ((33, 2), (35, 2), (37, 4), (41, 4), (45, 2), (47, 2)) if (v := int.from_bytes(b[e + o:e + o + n], "little"))]
        if es >= 0x36:
            r["thermal_channel_index"] = None if b[e + 53] == 0xff else b[e + 53]
        return r
    ents, status = rows(b, a, hs, es, hdr["entry_count"], key, fmt, one)
    return section(status, [key, "fan-public", "fan-policy-use"], version=0x10, header=dict(hdr, policy_indexes=[b[a + k] for k in range(4, min(hs, 6))],
                   unknown=[[k, 1, b[a + k]] for k in range(6, hs)]), entries=ents)

# ---------------------------------------------------------------- Fan test (P+0x64)

def fan_test(b, a):
    key = "fan-test"
    hdr, bad = _start(b, a, key, 0x10, 4, 5, 0xf0)
    if bad:
        return bad

    def one(i, f):
        r = {"type": f[0]}
        if f[0] != 1:
            r["skipped_by_stock"] = True
        d = f[1]
        r.update(cooler_index=None if d & 0xff == 0xff else d & 0xff, duty_percent=d >> 8 & 0xff, unknown=[[3, 2, d >> 16]])
        return r
    ents, status = rows(b, a, hdr["header_size"], hdr["entry_size"], hdr["entry_count"], key, "1b1d", one)
    return section(status, [key], version=b[a], header=hdr, entries=ents)

# ---------------------------------------------------------------- DI/DT (P+0x60)

DIDT_UNITS = (("sm", 0x419ed8, 0x419ee0), ("tex0", 0x419ad0, 0x419ad4), ("tex1", 0x419ae0, 0x419ae4),
              ("tex2", 0x419af0, 0x419af4), ("tex3", 0x419af8, 0x419afc))

def didt(b, a, generation=None):
    key = "didt"
    h = head(b, a, key)
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    if v == 0x20:
        hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
        if es != 9 or n > 0x20:
            return section("refused", [key], version=v, header=hdr, reason="entry size %d != 9 or more than 32 entries" % es)
        ents, status = rows(b, a, hs, es, n, key, "1b2d", lambda i, f: {"type": f[0], "dword1": f[1], "dword5": f[5]} if f[0] else None)
        return section(status, [key], version=v, header=hdr, entries=ents, note="entries of type 0 are left out, as in stock")
    if v != 0x10:
        return unsupported([key], "version 0x%02x (0x10 and 0x20)" % v, version=v)
    # Bytes 2 and 3 count dwords here, not the size and the number of entries.
    hdr = {"header_size": hs, "control_words": es, "data_words": n, "declared_bytes": hs + 4 * (es + n)}
    if es > 5 or n > 5:
        return section("refused", [key], version=v, header=hdr, reason="more than 5 control or data words")
    d = [u32(b, a + hs + 4 * i) for i in range(10)]
    if None in d:
        return section("truncated", [key], version=v, header=hdr)
    out = section("decoded", [key], version=v, header=hdr, control=d[:5], data=d[5:],
                  note="each unit gets its control word, then all data words one after the other in its data register")
    if generation == "Maxwell1":
        out["writes"] = [{"unit": u, "control_register": "0x%06x" % c, "control": d[k], "data_register": "0x%06x" % r}
                         for k, (u, c, r) in enumerate(DIDT_UNITS)]
    return out

# ---------------------------------------------------------------- Noise-aware PLL (BIT C version 1 +14)

def noise_aware_pll(b, a):
    key = "napll"
    h = head(b, a, key)
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if v not in (0x10, 0x20):
        return unsupported([key], "version 0x%02x (0x10 and 0x20; stock has a third layout above 0x20)" % v, version=v)
    need = 7 if v == 0x10 else 9
    if hs < 11 or es < need:
        return section("refused", [key], version=v, header=hdr, reason="header size < 11 or entry size < %d" % need)
    if not _end(b, a, hs):
        return section("truncated", [key], version=v, header=hdr)
    hdr["unknown"] = [[4, 1, b[a + 4]], [5, 1, b[a + 5]], [6, 1, b[a + 6]], [7, 2, u16(b, a + 7)], [9, 1, b[a + 9]], [10, 1, b[a + 10]]]

    def v10(i, f):
        r = {"clock_domain": f[0] & 0x1f, "mhz_1": f[1], "mhz_3": f[3], "unknown": [[5, 1, f[5]], [6, 1, f[6]]]}
        if f[0] >> 5: r["byte0_high"] = f[0] >> 5
        if r["clock_domain"] == 0x10 or not f[3]: r["skipped_by_stock"] = True
        return r

    def v20(i, f):
        r = {"pll_id": f[0], "scale_slope": f[1] - (f[1] >> 31 << 32), "scale_offset": f[5] - (f[5] >> 31 << 32)}
        if not f[0]: r["skipped_by_stock"] = True
        return r
    ents, status = rows(b, a, hs, es, n, key, "1b2w2b" if v == 0x10 else "1b2d", v10 if v == 0x10 else v20)
    note = ("stock uses an entry only when its clock_domain is that of the core clock GPC2CLK. mhz_1 and mhz_3 are named by their "
            "place: two frequencies in MHz whose use was not established" if v == 0x10 else
            "pll_id is the id of the PLL limits table; id 8 is the GPC PLL. (scale_offset + scale_slope * mV of the core rail) / 10000, "
            "limited to 0..255, is the scale with which that PLL follows the voltage: a register field without a unit")
    return section(status, [key], version=v, header=hdr, entries=ents, note=note)

# ---------------------------------------------------------------- Virtual straps (BIT V)

VSTRAP_KIND = {1: "register", 2: "register behind an index", 4: "vga index / data", 5: "vga index / data"}

VSTRAP_FIELD = {0: "crystal frequency", 5: "memory strap"}

def virtual_straps(b, base, exp, V):
    """The strap fields and the registers that hold them. `V` is the decoded BIT 'V' token."""
    key = "vstrap"
    if not V or V["status"] != "decoded":
        return section("absent", [key], reason="no BIT 'V' token of version 1 or 2")
    ptr = [V["fields"][k] for k in ("strap_field_table_ptr", "strap_register_table_ptr", "strap_translation_table_ptr")]
    if not ptr[0] or not ptr[1]:
        return section("absent", [key], reason="no field or register table pointer")
    f, r = (base + resolve(p, exp) for p in ptr[:2])
    if not _end(b, f, 3) or not _end(b, r, 3):
        return section("truncated", [key], reason="table header past the file")
    fh, rh = ({"version": b[x], "header_size": 3, "entry_size": b[x + 1], "entry_count": b[x + 2]} for x in (f, r))
    out = section("decoded", [key], version=b[f], rel=f - base, header=fh, register_table={"rel": r - base, "header": rh})
    if fh["entry_size"] < 3 or rh["entry_size"] < 13:
        out.update(status="refused", reason="field entry < 3 or register entry < 13 bytes")
        return out
    if not _end(b, f, 3 + fh["entry_size"] * fh["entry_count"]) or not _end(b, r, 3 + rh["entry_size"] * rh["entry_count"]):
        out.update(status="truncated")
        return out
    regs = []
    for i in range(rh["entry_count"]):
        e = r + 3 + i * rh["entry_size"]
        k, x = b[e], [u32(b, e + 1 + 4 * j) for j in range(3)]
        row = {"index": i, "kind": k >> 5, "access_bits": {0: 8, 1: 16, 2: 32}.get(k >> 3 & 3), "register": "0x%06x" % x[0]}
        if k >> 5 in VSTRAP_KIND: row["kind_name"] = VSTRAP_KIND[k >> 5]
        if k >> 5 in (2, 4, 5): row.update(index_register="0x%06x" % x[1], index_value=x[2])
        elif x[1] or x[2]: row["unknown"] = [[5, 4, x[1]], [9, 4, x[2]]]
        if k & 7: row["kind_low"] = k & 7
        regs.append(row)
    fields = []
    for i in range(fh["entry_count"]):
        e = f + 3 + i * fh["entry_size"]
        x = u16(b, e + 1)
        row = {"id": b[e], "low_bit": x & 0x1f, "high_bit": x >> 5 & 0x1f, "register_index": x >> 10}
        if b[e] in VSTRAP_FIELD: row["name"] = VSTRAP_FIELD[b[e]]
        if row["register_index"] < len(regs): row["register"] = regs[row["register_index"]]["register"]
        else: row["register_index_out_of_range"] = True
        fields.append(row)
    out.update(fields=fields, registers=regs,
               note="a field with more than one entry is built from all of them, the first entry in the highest bits")
    return out

# ---------------------------------------------------------------- DisplayPort info (BIT d)

def dp_info(b, base, exp, D):
    key = "dp-info"
    if not D or D["status"] != "decoded":
        return section("absent", [key], reason="no BIT 'd' token of version 1")
    ptr = D["fields"]["dp_info_table_ptr"]
    if not ptr:
        return section("absent", [key], reason="no DP info table pointer")
    a = base + resolve(ptr, exp)
    h = head(b, a, key)
    if isinstance(h, dict):
        return h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if not 0x40 <= v <= 0x42:
        return unsupported([key], "version 0x%02x (stock 0x40 to 0x42)" % v, version=v, header=hdr, rel=a - base)
    if hs < 9 or es < 2 or not _end(b, a, max(hs, 9)):
        return section("refused", [key], version=v, header=hdr, rel=a - base, reason="header < 9 or entry < 2 bytes, or past the file")
    sets, rs, per = b[a + 5], b[a + 6], b[a + 7]
    need = 4 if v < 0x42 else 3
    hdr.update(output_size=b[a + 4], level_set_count=sets, level_entry_size=rs, levels_in_set=per,
               level_entry_count=sets * per, flags=b[a + 8])                # the level rows follow the pointers
    if hs > 9: hdr["unknown"] = [[k, 1, b[a + k]] for k in range(9, hs)]
    if rs < need:
        return section("refused", [key], version=v, header=hdr, rel=a - base, reason="level entry size %d < %d" % (rs, need))
    out, status = [], "decoded"
    for i in range(n):
        p = u16(b, a + hs + i * es)
        if p is None: status = "truncated"; break
        if not p: continue
        e = base + resolve(p, exp)
        if not _end(b, e, 19): status = "truncated"; break
        w = u32(b, e)
        row = {"index": i, "ptr": p, "rel": e - base, "type": w & 0xffff, "mask": w >> 16, "flags": b[e + 4],
               "scripts": ["0x%04x" % u16(b, e + o) for o in (5, 7, 11, 13, 15)], "link_compare_ptr": u16(b, e + 9),
               "level_set": b[e + 17]}
        if b[e + 18]: row["unknown"] = [[18, 1, b[e + 18]]]
        out.append(row)
    names = ("pc", "dc", "pe", "tx_pu") if v < 0x42 else ("dc", "pe", "tx_pu")
    L, levels = a + hs + n * es, []
    for s in range(sets):
        q = L + s * per * rs
        if not _end(b, q, per * rs): status = "truncated"; break
        levels.append([[b[q + k * rs + j] for j in range(need)] for k in range(per)])
    return section(status, [key, "dp-public"], version=v, header=hdr, rel=a - base, outputs=out, level_fields=list(names), level_sets=levels,
                   note="level row = post cursor * 10 + (0, 4, 7, 9)[voltage swing] + pre-emphasis; an output uses the set level_set")
