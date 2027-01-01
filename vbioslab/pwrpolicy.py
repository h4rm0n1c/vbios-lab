"""Power Policy table, BIT 'P'+0x2c, versions 0x2X and 0x3X: the limits, which power channel and which other policies each
limit works on, the filters, and the relationship and violation tables behind the policies.

Layout: stock 580.178.04 _nv000255rm (0x2X) and _nv013040rm (0x3X). Names: NVIDIA's public nvgpu driver, and the use that
stock makes of a value. docs/power-policy.md has the table of both. `unknown` holds [offset, width, value] of every byte
that is not zero and has no name.
"""
from container import u8, u16, u32
from evidence import section, unsupported

# 3.x: the class is (entry byte 0x42 << 4 | byte 0 & 0xf), cut to 8 bits; entries of fewer than 0x43 bytes have no byte 0x42.
# Stock skips classes 0 and 7, builds the classes below and rejects the whole table for any other.
PP3_CLASS_HIGH = 0x42
PP3_CLASSES = frozenset((1, 2, 3, 4, 5, 6, 8, 9, 10, 0x10, 0x11, 0x12, 0x13))
LIMIT_CLASSES = (2, 3, 6, 10, 0x11)                    # these share flag bit 5, the dword at 0x1a and flags1 bit 0
ONE = 4096                                             # weights and ratios: 4096 = 1.0
FILTERS = {1: ("block", "block_size"), 2: ("moving_average", "window_size"), 3: ("iir", "divisor")}
ROLES3 = (("tgp_index", 0x0a), ("rtp_index", 0x0b), ("mxm_index", 0x0c), ("d_notifier_index", 0x0d), ("power_target_index", 0x1f),
          ("power_target_floor_index", 0x20), ("smbus_index", 0x21))
ROLES2 = (("tgp_index", 9), ("rtp_index", 10), ("mxm_index", 13), ("d_notifier_index", 14))

# Boards whose power target policy stock doubles when the VBIOS is older than this build (`_nv051720rm`, list at .data+0x69380)
DOUBLED, DOUBLED_BEFORE = ("G411-0000", "G411-0020", "G413-0000"), 0x013ce95c

def _end(b, a, n):
    return a + n <= len(b)

def _header(b, a, hs, es, n, new):
    """Header fields and the offsets that have a name. A field is there only when the header is long enough for it."""
    h, named = {"header_size": hs, "entry_size": es, "entry_count": n}, {0, 1, 2, 3}
    def put(name, at, width, get):
        if at + width <= hs:
            h[name] = get(b, a + at); named.update(range(at, at + width))
    for name, at in ROLES3 if new else ROLES2:
        put(name, at, 1, u8)
    if new:
        put("base_sample_period", 4, 2, u16); put("min_client_sample_period", 6, 2, u16)
        put("relationship_entry_size", 8, 1, u8); put("relationship_count", 9, 1, u8)
        put("low_sampling_multiplier", 0x1e, 1, u8)
        put("violation_entry_size", 0x22, 1, u8); put("violation_count", 0x23, 1, u8)
    else:
        put("sampling_period_ms", 4, 2, u16); put("sample_count", 6, 1, u8)
        put("relationship_entry_size", 7, 1, u8); put("relationship_count", 8, 1, u8)
        put("low_power_sampling_period_ms", 11, 2, u16)
    at = 0x0e if new else 0x0f
    if hs >= at + 16:
        h["external_power_limits"] = {"D%d" % (k + 2): u32(b, a + at + 4 * k) for k in range(4)}
        named.update(range(at, at + 16))
    left = {k: b[a + k] for k in range(4, hs) if k not in named}
    if new and 0x25 in left:                           # evidence "board-power-shown"
        h["hide_board_power"] = bool(left[0x25] & 1); left[0x25] &= 0xfe
    h["unknown"] = [[k, 1, x] for k, x in left.items()]
    return h

def _class_fields(cls, e, new, take):
    """What the class makes of its four parameters. `take(name, offset, width)` reads a value and marks its bytes as named."""
    r, es = {}, len(e)
    if cls == 1:
        r["relationships"] = [take(14), take(15)]
        if e[0] & 0x20:
            r["second_relationship_range"] = [take(16), take(17)]
        if new and e[0] & 0x40:
            r["static_channel_index"] = take(22)
        else:
            r["static_power"] = take(18, 4)
        steps = [take(k, 4) for k in (0x1a, 0x2e, 0x32, 0x4b, 0x4f) if k + 4 <= es and (new or k == 0x1a)]
        if any(steps):
            r["step_limits"] = [x for x in steps if x]
        if any(y > x for x, y in zip(steps, steps[1:])):
            r["step_limits_rise"] = True
    elif cls in (4, 8):
        r["relationship_range"] = [take(14), take(15)]
    elif cls == 5:
        r["threshold_index"] = take(14)
        if e[16] & 1:
            r.update(low_threshold_index=take(15), low_threshold_value=take(18, 2))
            take(16, mask=1)
    elif cls == 3:
        r["scale"] = take(14, 2) / ONE
    elif cls in (2, 10):
        r["scales_raw"] = [take(14, 2), take(16, 2)]
        if cls == 2:
            r["leakage_index"] = take(19)
        else:
            rails = [[e[1], take(19)], [take(22), take(23)]]
            r["rails"] = [{"channel_index": c, "leakage_index": k} for c, k in rails if c != 0xff]
    if cls in LIMIT_CLASSES:
        if es >= 0x1e and u32(e, 0x1a):
            r["step_limits"] = [take(0x1a, 4)]
        if es > 0x22:
            r["full_deflection_limit"] = bool(take(0x22, mask=1))
    return r

def _entry(e, cls, new):
    es, named = len(e), {0: 0x1f, **{k: 0xff for k in range(1, 14)}}
    def take(at, width=1, mask=0xff):
        for k in range(at, at + width):
            named[k] = named.get(k, 0) | mask
        return int.from_bytes(e[at:at + width], "little") & (mask if width == 1 else -1)
    r = {"limit_unit": "mA" if e[0] >> 4 & 1 else "mW", "channel_index": e[1]}
    if cls == 1:
        named[0] |= 0x20 | (0x40 if new else 0)
    r.update(_class_fields(cls, e, new, take))
    if es >= 0x22:
        batt = take(0x1e, 4)
        if new and es >= 0x47:                         # no board we have seen; stock keeps it as a limit of its own
            r["limit_5"] = take(0x43, 4)
        if batt:
            r["battery_limit"] = batt
    if es >= 0x29:
        if e[0x22] & 2:
            take(0x22, mask=2)
            r["integral"] = {"past_samples": take(0x23), "next_samples": take(0x24), "ratio_min": take(0x25, 2) / ONE, "ratio_max": take(0x27, 2) / ONE}
    if new:
        r["sample_multiplier"] = take(0x29) or 1       # stock makes 1 of a 0 in old images and rejects it in new ones
        kind = take(0x22, mask=0x3c) >> 2
        if kind:
            name, parameter = FILTERS.get(kind, ("rejected by stock", "parameter"))
            r["filter"] = {"type": name, parameter: take(0x2a)}
        if es > PP3_CLASS_HIGH:
            take(PP3_CLASS_HIGH)
    left = [[k, 1, e[k] & ~named.get(k, 0)] for k in range(es) if e[k] & ~named.get(k, 0)]
    if left:
        r["unknown"] = left
    return r

def _relationships(b, at, size, count, n):
    """(rows in use, status, reason). Row: byte 0 & 0xf type (0: not used), byte 1 the policy that the row points at."""
    rows = []
    if count and size < 4:
        return rows, "refused", "relationship entry %d < 4" % size
    for i in range(count):
        e = b[at + i * size:at + (i + 1) * size]
        if len(e) < size:
            return rows, "truncated", None
        kind = e[0] & 0xf
        row = {"index": i, "type": kind, "policy_index": e[1]}
        if kind == 0:
            continue
        if kind > 3:
            return rows, "refused", "relationship %d type %d (stock rejects the table)" % (i, kind)
        elif kind == 1:
            row["weight"] = u16(e, 2) / ONE
        elif kind == 2:
            row.update(byte2=e[2], gpio_function=e[3])
            if size >= 10:
                row.update(percent_1=e[4], percent_2=e[5], pwm_frequency_hz=u32(e, 6) & 0xffffff, byte9=e[9])
        else:
            row["raw"] = e[2:].hex()
        if e[1] >= n:
            row["flag"] = "no such policy"
        rows.append(row)
    return rows, "decoded", None

def _violations(b, at, size, count):
    rows = []
    for i in range(count if size >= 13 else 0):        # stock reads the table only when its rows have 13 bytes or more
        e = b[at + i * size:at + (i + 1) * size]
        if len(e) < size:
            return rows, "truncated"
        if e[0] & 7:
            rows.append({"index": i, "type": e[0] & 7, "flag_bit3": e[0] >> 3 & 1, "byte1": e[1], "byte2": e[2], "word3": u16(e, 3),
                         "d5": u32(e, 5), "word9": u16(e, 9)})
    return rows, "decoded"

def power_policy(b, a):
    v = u8(b, a)
    if v is None:
        return section("absent", ["pp20", "pp3x"], reason="pointer outside the file")
    fam = v & 0xf0
    if fam == 0x10:
        return unsupported(["pp20"], "version 0x%02x: stock parses nothing for 0x1X" % v, version=v)
    if fam not in (0x20, 0x30):
        return unsupported(["pp20", "pp3x"], "version 0x%02x (only 0x2X and 0x3X)" % v, version=v)
    new, key = fam == 0x30, "pp3x" if fam == 0x30 else "pp20"
    if not _end(b, a, 4):
        return section("truncated", [key], version=v)
    hs, es, n = b[a + 1:a + 4]
    if not new and (hs < 7 or es < 22):
        return section("refused", [key], version=v, reason="header %d < 7 or entry %d < 22" % (hs, es))
    if new and (hs < 0x1e or es < 0x2e or n == 0 or n > 32):
        return section("refused", [key], version=v, reason="header %d, entry %d, count %d" % (hs, es, n))
    if not _end(b, a, hs):
        return section("truncated", [key], version=v, header={"header_size": hs, "entry_size": es, "entry_count": n})
    hdr = _header(b, a, hs, es, n, new)
    idx, rows, status = hdr.setdefault("tgp_index", None), [], "decoded"
    for i in range(n):
        e = b[a + hs + i * es:a + hs + (i + 1) * es]
        if len(e) < es:
            status = "truncated"; break
        cls = e[0] & 0xf
        if new and es > PP3_CLASS_HIGH:
            cls = (e[PP3_CLASS_HIGH] << 4 | cls) & 0xff
        skipped = cls in (0, 7)
        if (cls >= 10 if not new else not (skipped or cls in PP3_CLASSES)):
            return section("refused", [key], version=v, header=hdr, reason="entry %d class %d (stock rejects the table)" % (i, cls))
        row = {"class": cls, "min": u32(e, 2), "rated": u32(e, 6), "max": u32(e, 10), "skipped_by_stock": skipped}
        rows.append(row if skipped else dict(row, **_entry(e, cls, new)))
        if rows[-1].pop("step_limits_rise", False):
            return section("refused", [key, "pp-use"], version=v, header=hdr, entries=rows, reason="entry %d: a step limit is above the one before it (stock rejects the entry)" % i)
    out = section(status, [key, "pp-unit", "pp-names", "pp-use", "pp-scale"], version=v, header=hdr, entries=rows)
    if status == "decoded":
        at, size, count = a + hs + n * es, hdr.get("relationship_entry_size", 0), hdr.get("relationship_count", 0)
        rels, state, why = _relationships(b, at, size, count, n)
        out["relationships"] = rels
        if state != "decoded":
            out["relationships_note"] = why or "the file ends inside the relationship table"
        target = {r["index"]: r["policy_index"] for r in rels}
        for r in rows:
            if "relationships" in r:                   # the two policies that share this limit
                r["child_policies"] = [target.get(k) for k in r["relationships"]]
        if hdr.get("violation_count"):
            out["violations"], state = _violations(b, at + size * count, hdr["violation_entry_size"], hdr["violation_count"])
            if state != "decoded":
                out["violations_note"] = "the file ends inside the violation table"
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

def added_by_stock(policy, bit_i):
    """{"policy": N, "copy_of": I}: on three old Pascal boards stock makes policy N, a copy of the power target policy I, and uses it as the power target."""
    if bit_i.get("board_project") not in DOUBLED or not (bit_i.get("build_number") or DOUBLED_BEFORE) < DOUBLED_BEFORE:
        return None
    target, rows = (policy.get("header") or {}).get("power_target_index"), policy.get("entries") or []
    used = [i for i, r in enumerate(rows) if not r.get("skipped_by_stock")]           # a Fermi row does not have the key
    if policy.get("status") != "decoded" or target not in used or used[-1] > 30:
        return None
    return {"policy": used[-1] + 1, "copy_of": target}
