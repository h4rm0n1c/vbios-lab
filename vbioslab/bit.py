"""BIT header, token directory and the token decoders whose layouts nvdriver has established.

Each decoder takes the token's data bytes (exactly `size` bytes, or fewer when the file ends) and returns a
section (see evidence.py). Fields without an established meaning are kept as raw [offset, width, value].
"""
from container import u8, u16, u32, resolve
from evidence import section, unsupported

SIG = b"\xff\xb8BIT\x00"

def valid_header(b, o):
    """rom_bit::is_valid_bit_header_at: signature, header >= 12, token >= 6, directory inside, checksum 0."""
    if b[o:o + 6] != SIG or o + 12 > len(b):
        return False
    hs, ts, n = b[o + 8], b[o + 9], b[o + 10]
    return hs >= 12 and ts >= 6 and o + hs + ts * n <= len(b) and sum(b[o:o + hs]) & 0xff == 0

def locate(b, base, end):
    """(file offset, checksum valid) of the BIT header in [base, end): the first checksum-valid header,
    else the first signature (marked invalid), else None."""
    first, o = None, b.find(SIG, base, end)
    while 0 <= o:
        if valid_header(b, o):
            return o, True
        first = o if first is None else first
        o = b.find(SIG, o + 1, end)
    return (first, False) if first is not None else None

def directory(b, base, exp, end):
    found = locate(b, base, end)
    if found is None:
        return None
    o, ok = found
    hs, ts, n = u8(b, o + 8), u8(b, o + 9), u8(b, o + 10)
    toks = []
    for i in range(n or 0):
        t = o + (hs or 0) + i * (ts or 0)
        wide = (ts or 0) >= 8
        if (ts or 0) < 6 or t + (8 if wide else 6) > len(b):
            break
        ptr = u32(b, t + 4) if wide else u16(b, t + 4)
        rel = resolve(ptr, exp)
        toks.append({"id": chr(b[t]) if 32 <= b[t] < 127 else "0x%02x" % b[t], "version": b[t + 1],
                     "size": u16(b, t + 2), "ptr": ptr, "rel": rel})
    return {"offset": o - base, "checksum_valid": ok, "header_size": hs, "token_size": ts, "count": n,
            "tokens": toks, "evidence": ["bit-locate", "bit-token"]}

def fields(d, fmt):
    """[(offset, width, value)] of a b/w/d format string (the stock reader's), as far as `d` reaches."""
    out, o = [], 0
    for c in fmt:
        w = {"b": 1, "w": 2, "d": 4}[c]
        if o + w > len(d):
            break
        out.append([o, w, int.from_bytes(d[o:o + w], "little")])
        o += w
    return out

def expand(fmt):
    """'1d2b4w' -> 'dbbwwww'."""
    out, n = "", ""
    for c in fmt:
        if c.isdigit(): n += c
        else: out += c * int(n or 1); n = ""
    return out

def split(raw, names):
    """Named fields by offset; the rest stays raw."""
    named = {names[o]: v for o, w, v in raw if o in names}
    return named, [f for f in raw if f[0] not in names]

def bios_version_string(v, oem):
    return "%02X.%02X.%02X.%02X.%02X" % (v >> 24, v >> 16 & 0xff, v >> 8 & 0xff, v & 0xff, oem)

def tok_B(ver, d):
    if ver in (0, 1):
        if len(d) < 22: return unsupported(["bit-B"], "version %d token shorter than 22 bytes" % ver, version=ver)
        raw = fields(d, expand("1d2b4w8b"))
        names = {0: "bios_version", 4: "oem_version", 5: "checksum", 6: "int15_post", 8: "int15_system",
                 10: "board_id", 12: "frame_count"}
    elif ver == 2:
        if len(d) < 21: return unsupported(["bit-B"], "version 2 token shorter than 21 bytes", version=ver)
        fmt = ("1d2b3w1d4b4b3w3b" if len(d) >= 33 else "1d2b3w1d4b4b2w" if len(d) >= 28 else
               "1d2b3w1d4b1b1b" if len(d) >= 22 else "1d2b3w1d4b1b")
        raw = fields(d, expand(fmt))
        names = {0: "bios_version", 4: "oem_version", 5: "checksum", 6: "int15_post", 8: "int15_system", 10: "frame_count"}
    else:
        return unsupported(["bit-B"], "data version %d" % ver, version=ver)
    f, rest = split(raw, names)
    f["bios_version_string"] = bios_version_string(f["bios_version"], f["oem_version"])
    return section("decoded", ["bit-B", "bios-version"], version=ver, fields=f, unknown=rest)

def tok_C(ver, d):
    if ver == 1 and len(d) >= 14:
        raw = fields(d, expand("2d4w" if len(d) >= 16 else "2d3w"))
        # NVIDIA's public list gives the word at +14 to the DAC/CRTC FIFO table. The table there is not that one: see
        # "bit-C-napll" in evidence.py.
        f, rest = split(raw, {0: "pll_register_table_ptr", 4: "clock_script_ptr", 8: "pll_info_ptr", 14: "noise_aware_pll_table_ptr"})
        return section("decoded", ["bit-C"] + (["bit-C-napll"] if len(d) >= 16 else []), version=ver, fields=f, unknown=rest)
    elif ver == 2 and len(d) >= 24:
        n = 12 if len(d) >= 48 else 11 if len(d) >= 44 else 8 if len(d) >= 32 else 7 if len(d) >= 28 else 6
        f, rest = split(fields(d, "d" * n), {0: "pll_info_ptr", 4: "vbe_mode_pclk_ptr", 8: "clocks_table_ptr",
                                             12: "clock_programming_ptr"})
    else:
        return unsupported(["bit-C"], "data version %d with %d bytes" % (ver, len(d)), version=ver)
    return section("decoded", ["bit-C"], version=ver, fields=f, unknown=rest)

def tok_M(ver, d):
    if ver != 2 or len(d) < 13:
        return unsupported(["bit-M"], "data version %d with %d bytes (only version 2, 13 bytes or more)" % (ver, len(d)), version=ver)
    fmt = "1b2w6d" if len(d) >= 29 else "1b2w2d1w" if len(d) >= 15 else "1b2w2d"
    f, rest = split(fields(d, expand(fmt)), {0: "strap_data_count", 1: "strap_xlat_table_ptr", 3: "mem_info_table_ptr", 5: "train_table_ptr",
                                                 9: "train_pattern_table_ptr", 13: "partition_table_ptr"})
    return section("decoded", ["bit-M", "bit-M-public"], version=ver, fields=f, unknown=rest)

def tok_U(ver, d):
    if ver != 1 or len(d) < 3:
        return unsupported(["bit-U"], "data version %d with %d bytes" % (ver, len(d)), version=ver)
    f, rest = split(fields(d, "wbw" if len(d) >= 5 else "wb"),
                    {0: "display_scripting_table_ptr", 2: "display_control_flags", 3: "sli_table_header_ptr"})
    return section("decoded", ["bit-U"], version=ver, fields=f, unknown=rest)

P_V2 = {0x00: ("perf_table_ptr", "bit-P"), 0x04: ("memory_clock_table_ptr", "bit-P"), 0x0c: ("voltage_table_ptr", "bit-P"),
        0x10: ("thermal_table_ptr", "bit-P"), 0x20: ("voltage_map_table_ptr", "bit-P-vmap"),
        0x28: ("power_sensors_table_ptr", "bit-P-power"), 0x2c: ("power_policy_table_ptr", "bit-P-power"),
        0x30: ("boost_table_ptr", "bit-P-public"), 0x34: ("cstep_table_ptr", "bit-P-public"),
        0x38: ("virtual_pstate_table_ptr", "bit-P-vpstate"), 0x44: ("perf_test_spec_table_ptr", "bit-P-pts"),
        0x68: ("voltage_rail_table_ptr", "bit-P-public"), 0x6c: ("voltage_device_table_ptr", "bit-P-public"),
        0x98: ("factory_oc_table_ptr", "foc"),
        # 0.5.0 board stream: thermal / voltage policy / power topology and leakage pointers
        0x14: ("thermal_device_table_ptr", "bit-P-board"), 0x3c: ("power_topology_table_ptr", "bit-P-board"),
        0x40: ("power_leakage_table_ptr", "bit-P-board"), 0x48: ("thermal_channel_table_ptr", "bit-P-board"),
        0x4c: ("thermal_adjustment_table_ptr", "bit-P-board"), 0x50: ("thermal_policy_table_ptr", "bit-P-board"),
        0x70: ("voltage_policy_table_ptr", "bit-P-board"), 0x94: ("thermal_monitor_table_ptr", "bit-P-board"),
        # 0.9.8: names from envytools (bit-P-names), users in stock read
        0x54: ("pstate_memory_clock_table_ptr", "bit-P-ext"), 0x58: ("fan_cooler_table_ptr", "bit-P-ext"),
        0x5c: ("fan_policy_table_ptr", "bit-P-ext"), 0x60: ("didt_table_ptr", "bit-P-ext"),
        0x64: ("fan_test_table_ptr", "bit-P-ext"),
        # idle and PCIe power tables (lowpower.py)
        0x74: ("lpwr_index_table_ptr", "bit-P-lpwr"), 0x78: ("lpwr_pcie_table_ptr", "bit-P-lpwr"), 0x7c: ("lpwr_pcie_host_table_ptr", "bit-P-lpwr"),
        0x80: ("lpwr_graphics_table_ptr", "bit-P-lpwr"), 0x84: ("lpwr_memory_table_ptr", "bit-P-lpwr"), 0x8c: ("lpwr_gc6_table_ptr", "bit-P-lpwr")}
P_V1 = {0x00: ("perf_table_ptr", "bit-P"), 0x04: ("memory_clock_table_ptr", "bit-P"), 0x0c: ("thermal_table_ptr", "bit-P"),
        0x10: ("voltage_table_ptr", "bit-P")}

def tok_P(ver, d):
    """Pointer dwords of 'P' version 1 or 2. A dword past the declared size is absent (#1414)."""
    names = P_V2 if ver == 2 else P_V1 if ver == 1 else None
    if names is None:
        return unsupported(["bit-P"], "data version %d" % ver, version=ver)
    f, ev = {}, {"bit-P"}
    for o, (n, e) in names.items():
        if o + 4 <= len(d):
            f[n] = u32(d, o); ev.add(e)
    other = {"0x%02x" % o: u32(d, o) for o in range(0, len(d) - 3, 4) if o not in names}
    out = section("decoded", sorted(ev), version=ver, fields=f, public_pointers=other)
    out["public_pointers_note"] = "other 'P' dwords: table pointers by the public layout (names: corpuslib.NAMES); not decoded"
    return out

def tok_i(ver, d):
    if len(d) < 4:
        return unsupported(["bit-i"], "token shorter than 4 bytes", version=ver)
    f = {"version_bytes": "%02X.%02X.%02X.%02X" % (d[3], d[2], d[1], d[0])}
    if ver == 2 and len(d) >= 0x33:
        sku = d[0x30:0x33]
        text = lambda raw: raw.decode() if all(chr(c).isalnum() and c < 128 for c in raw) else None
        f["chip_sku"], f["build_number"], f["notebook"] = text(sku), u32(d, 7), bool(d[5] & 0x10)      # `_nv037435rm`
        if len(d) >= 0x3c:
            parts = text(d[0x34:0x38]), text(d[0x38:0x3c])
            f["board_project"] = "-".join(parts) if None not in parts else None
    return section("decoded", ["bit-i"], version=ver, fields=f)

def tok_V(ver, d):
    w = {1: "w", 2: "d"}.get(ver)
    if w is None or len(d) < (6 if ver == 1 else 12):
        return unsupported(["bit-V"], "data version %d with %d bytes" % (ver, len(d)), version=ver)
    k = 2 if ver == 1 else 4
    f, _ = split(fields(d, w * 3), {0: "strap_field_table_ptr", k: "strap_register_table_ptr", 2 * k: "strap_translation_table_ptr"})
    return section("decoded", ["bit-V"], version=ver, fields=f)

def tok_d(ver, d):
    if ver != 1 or len(d) < 2:
        return unsupported(["bit-d"], "data version %d with %d bytes" % (ver, len(d)), version=ver)
    return section("decoded", ["bit-d"], version=ver, fields={"dp_info_table_ptr": u16(d, 0)})

DECODERS = {"B": tok_B, "C": tok_C, "M": tok_M, "U": tok_U, "P": tok_P, "i": tok_i, "V": tok_V, "d": tok_d}

def decode_tokens(b, base, bitdir):
    """{token id: section} for the first token of each decoded id."""
    out = {}
    for t in bitdir["tokens"]:
        if t["id"] in DECODERS and t["id"] not in out:
            a = base + t["rel"]
            d = b[a:a + (t["size"] or 0)] if 0 <= a <= len(b) else b""
            s = DECODERS[t["id"]](t["version"], d)
            if len(d) < (t["size"] or 0):
                s["truncated"] = "token data ends at the end of the file (%d of %d bytes)" % (len(d), t["size"])
            out[t["id"]] = s
    return out
