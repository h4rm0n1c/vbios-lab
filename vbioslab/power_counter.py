"""The power counter of a Maxwell or Pascal GPU: what a VBIOS says about it, and the register words that stock gives it.

    vbios-lab power-counter FILE --mv MV --temperature C (--leakage-ma MA | --fuse ID=VALUE ...) [--json OUT]

The GPU counts the activity of its blocks. Two words turn the count into a power or a current: a factor that depends on the
core voltage, and the leakage, which depends on the voltage, the temperature and the leakage current of the one chip (a fuse).
The host driver makes the configuration word; the PMU firmware makes the other words again when the voltage or temperature
changes. The arithmetic here is the PMU's own 20.12 fixed point, so the results are the same words. docs/power-counter.md has
the functions and the comparison with a card.

The leakage current is a value of one chip. The reply does not repeat it."""
import json, math, sys
from evidence import section

COUNTER = 2                                                             # Power Sensors class of a counter; 1 = I2C sensor chip
# _nv013043rm: the driver's power device type for the type index of the entry
DEVICE_TYPE = (0x02, 0x04, 0, 0, 0, 0x06, 0x07, 0x08, 0, 0x09, 0x0a, 0x0b)
TYPE_NAME = {0x06: "BA12HW", 0x07: "BA13HW", 0x08: "BA14HW"}            # names from nvdriver
# Therm HAL slot 392: highest window code, first window code, highest instance, configuration bit that says "use the extra words"
CONFIG = {"GM107": (0x15, 6, 1, 0), "GM108": (0x15, 6, 1, 0), "GM200": (0x15, 6, 2, 0), "GM204": (0x15, 6, 2, 0),
          "GM206": (0x15, 6, 2, 0), **{c: (0x1b, 0, 2, 1 << 25) for c in ("GP100", "GP102", "GP104", "GP106", "GP107", "GP108")}}
TYPE_OF = {c: 0x06 if c.startswith("GM") else 0x07 for c in CONFIG}
SHIFT_AT_MV = 1300                                                      # _nv015562rm: the shift is chosen for this voltage
VALUE = 0xfffff
ONE, U32 = 0x1000, 0xffffffff


class Refused(ValueError):
    pass


# ---------------------------------------------------------------- the PMU's arithmetic (addresses of the GM107 image)

def _s32(x):
    x &= U32
    return x - (1 << 32) if x >> 31 else x

def mul(a, b):
    """a * b in 20.12, to nearest, at most 32 bits (0x14651)."""
    return min(a * b + 0x800 >> 12, U32)

def _smul(a, b):
    """mul with the sign apart (0x14620)."""
    p = mul(abs(a), abs(b))
    return _s32(-p if (a < 0) != (b < 0) else p)

def _div(a, b):
    """a / b to nearest, a half down."""
    return a // b + (a % b > b // 2)

def _quot(a, b):
    """Division toward 0, as the PMU's signed division."""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q

def ln(x):
    """Natural logarithm of a value above 0 (0x14776)."""
    octave = 0
    while x < ONE: x, octave = x * 2, octave - 1
    while x > 2 * ONE: x, octave = x // 2, octave + 1
    base = 0
    if x > 0x183f: x, base = mul(x, 0x930), 0x8de
    elif x > 0x1260: x, base = mul(x, 0xc20), 0x46f
    t = _quot((x - ONE) << 12, x + ONE)
    sq = _smul(t, t)
    return base + _quot(_smul(2 * t, _smul(-0x444, sq) + ONE) << 12, _smul(-0x99a, sq) + ONE) + octave * 0xb17

WHOLE = (0x1000, 0x2b7e, 0x763a, 0x1415e, 0x36992, 0x9469c, 0x1936dc, 0x448a21, 0xba4f54, 0x1fa7158, 0x560a774, 0xe9e2244,
         0x27bc2caa, 0x6c02d646)

def _reciprocal(x):
    return _div(1 << 24, x) if x else U32

def exp(x):
    """e to the power of x (0x146fe)."""
    size = min(abs(x), 0xddce)
    part, total = size & 0xfff, ONE
    if part:
        for n in range(8, 0, -1): total = mul(total, part // n) + ONE
    v = mul(WHOLE[size >> 12], total)
    return _reciprocal(v) if x < 0 else v

def power(x, y):
    """x to the power of y (0x14838)."""
    if x == 0 or y == ONE: return x
    if y == 0: return ONE
    v = exp(_smul(abs(y), ln(x)))
    return _reciprocal(v) if y < 0 else v

def milli(x):
    return min(x + 500, U32) // 1000

def per_square_volt(v0_uv, value, reference_mhz, counter_mhz):
    """The scale at 1 V, 20.12 (host, _nv015562rm); None when it does not fit in 32 bits."""
    near = lambda a, b: (a + b // 2) // b
    if not v0_uv or not reference_mhz: return None
    k = near(near(near(value * counter_mhz * 10**6, reference_mhz), v0_uv) * 10**6, v0_uv)
    return k if k <= U32 else None

def scale(k, uv, current):
    """Value per count at this voltage, 20.12 (0x12138)."""
    v = _div(milli(uv) << 12, 1000)
    s = mul(k, v)
    return s if current else mul(s, v)

def shift(k, current):
    """The shift that keeps the factor in 8 bits (0x12185); None where the PMU stops."""
    s = 19 - max(max(scale(k, SHIFT_AT_MV * 1000, current), 1).bit_length() - 1, 11)
    return s if s >= 0 else None

def leakage(eq, iddq, uv, t256, current):
    """Leakage in mW, or in mA (0x1490b, 0x148eb). eq = k0 mV, k1, k2, k3, efficiency; t256 = temperature in 1/256 C."""
    k0, k1, k2, k3, eff = eq
    v = power(_div(milli(uv) << 12, k0), _s32(k1))
    t = power(k2, _s32(_s32((t256 & ~7) + _s32(k3)) << 4))
    grown = mul(v, t) * iddq
    if grown > U32: raise Refused("the leakage is outside the PMU's 32-bit arithmetic")
    ma = mul(grown + 0x800 >> 12, eff)
    return ma if current else milli(min(ma * milli(uv), U32))


# ---------------------------------------------------------------- the VBIOS

def sensor(entry):
    """The named fields of one counter entry of the Power Sensors table (class 2), as _nv013043rm reads them."""
    w13, w17 = (int.from_bytes(entry[k:k + 4], "little") if len(entry) >= k + 4 else 0 for k in (13, 17))
    kind = entry[1] & 0xf
    device = DEVICE_TYPE[kind] if kind < len(DEVICE_TYPE) else 0
    row = {"sensor_type_index": kind, "device_type": device or None, "instance": entry[1] >> 4,
           "reports": "current" if entry[2] & 1 else "power", "window_code": entry[5], "mode": entry[9] >> 4,
           "leakage_equation": entry[11], "scale_equation": entry[12]}
    if TYPE_NAME.get(device): row["device_name"] = TYPE_NAME[device]
    if device in (0x07, 0x08) and len(entry) >= 21:
        row["extra_words"] = [w13 & 0x1ff | (w13 >> 9 & 7) << 12 | (w13 >> 12 & 0x1ff) << 16 | (w13 >> 21 & 7) << 28,
                              w17 & 0x1ff | (w17 >> 9 & 7) << 12 | (w17 >> 12 & 0xf) << 16]
    return row

def power_sensing(decoded, generation):
    """How a board measures its power, by the Power Sensors table: a sensor chip on the board, a counter in the GPU, or both."""
    t = decoded.get("power_sensors") or {}
    if t.get("status") != "decoded":
        return section("absent", [], reason="Power Sensors table: %s" % (t.get("reason") or t.get("status")))
    chips, counters, unknown, off = [], [], [], 0
    for i, e in enumerate(t["entries"]):
        if t["version"] & 0xf0 == 0x10:                                 # one kind of entry: a device behind I2C
            device = e.get("device")
            if e.get("skipped_by_r470") or "note" in e: off += 1; continue
            device = device if isinstance(device, dict) else {}
        elif e["class"] == COUNTER:
            counters.append({"index": i, **{k: e[k] for k in ("device_type", "device_name", "instance", "reports") if e.get(k) is not None}})
            continue
        elif e["class"] != 1:
            unknown += [i] if e["class"] else []
            continue
        else: device = e.get("device") if isinstance(e.get("device"), dict) else {}
        chips.append({"index": i, "chip": device.get("type_name") or ("type 0x%02x" % device["type"] if "type" in device else None),
                      "address_7bit": device.get("address_7bit")})
    kind = "both" if chips and counters else "sensor chip" if chips else "counter" if counters else "unknown" if unknown else "none"
    out = section("decoded", ["power-sensing"], kind=kind, sensor_chips=chips, counters=counters)
    if unknown: out["entries_of_another_class"] = unknown
    if off: out["unused_entries"] = off
    if counters and generation == "Kepler": out["note"] = "counter type by the 580 reader; the 470 reader for Kepler was not read"
    return out

def _fuse_current(decoded, equation, fuses):
    """(leakage current in mA or None, what it needs) from raw fuse fields: VBIOS field 9 in steps of 50 mA on Maxwell; the
    voltage variable that the equation names on Pascal."""
    if equation["type"] == 2:
        need, get = [9], lambda: fuses[9] * 50
    else:
        variables = (decoded.get("voltage_map") or {}).get("variables") or []
        need = []
        def walk(i, depth=0):
            v = variables[i] if i < len(variables) and depth < 8 else {}
            if v.get("name") == "fuse":
                need.append(v["fuse_id"])
                return lambda: (fuses[v["fuse_id"]] * v["scale_raw"] + _s32(v["offset_raw"])) / 4096
            if v.get("name") == "sum":
                a, b = (walk(j, depth + 1) for j in v["variables"])
                return lambda: a() + b()
            raise Refused("voltage variable %d (leakage current) is not a fuse or a sum of fuses" % i)
        get = walk(equation["d21_low16"] & 0xff)
    return (int(get()) if set(need) <= set(fuses) else None), sorted(set(need))

def words(decoded, family, mv, temperature, leakage_ma=None, fuses=None):
    """The register words of each counter of one image. leakage_ma, or the raw values of the fuse fields {id: value}."""
    if family not in CONFIG:
        raise Refused("%s: the counter words are derived for %s" % (family, ", ".join(CONFIG)))
    if not 300 <= mv <= 2000: raise Refused("voltage %s mV is outside 300..2000 mV" % mv)
    if not -40 <= temperature <= 150: raise Refused("temperature %s C is outside -40..150 C" % temperature)
    t, eqs = decoded.get("power_sensors") or {}, decoded.get("power_leakage") or {}
    for name, s in (("Power Sensors", t), ("Power Leakage", eqs)):
        if s.get("status") != "decoded": raise Refused("%s table: %s" % (name, s.get("reason") or s.get("status")))
    uv, t256 = round(mv * 1000), math.floor(temperature * 256)
    out, evidence = [], {"power-counter"}
    for i, e in enumerate(t["entries"]):
        if e.get("class") != COUNTER: continue
        row = {"index": i, "reports": e["reports"], "instance": e["instance"]}
        out.append(row)
        try:
            row.update(_counter(decoded, family, e, eqs["entries"], uv, t256, leakage_ma, fuses or {}))
        except Refused as x:
            row["refused"] = str(x)
    if not out: raise Refused("the image has no power counter entry (Power Sensors class 2)")
    done = [r for r in out if "registers" in r]
    if not done: raise Refused("; ".join(sorted({r["refused"] for r in out})))
    return section("decoded", sorted(evidence), evidence_class="offline derivation; not run on hardware", family=family,
                   inputs={"mv": mv, "temperature_c": temperature, "leakage_current": "given" if leakage_ma is not None or fuses else "not given"},
                   counters=out, shared_registers=SHARED, not_derived=NOT_DERIVED)

SHARED = [{"address": "0x020050", "mask": "0x00100000", "value": "0x00100000", "from": "counter enable, one bit for all counters"}]
NOT_DERIVED = {"order": "stock's PMU writes the configuration, the shift, the enable bit and the limits once, then the factor and the leakage at each change",
               "power over time": "a register holds the present value; averages and the power limit are software"}

def _counter(decoded, family, e, eqs, uv, t256, leakage_ma, fuses):
    top, first, last, extra = CONFIG[family]
    if e["device_type"] != TYPE_OF[family]:
        raise Refused("device type %s: %s has type 0x%02x" % (e["device_type"], family, TYPE_OF[family]))
    window, n, current = e["window_code"] - first, e["instance"], e["reports"] == "current"
    if not 0 <= window <= top or n > last:
        raise Refused("stock refuses window code %d, instance %d on %s" % (e["window_code"], n, family))
    pick = lambda k, types: next((q for q in eqs[e[k]:e[k] + 1] if q["type"] in types), None)
    fit, leak = pick("scale_equation", (3,)), pick("leakage_equation", (2, 5))
    if not fit or not leak:
        raise Refused("the entry names no %s equation that is decoded" % ("scale" if not fit else "leakage"))
    k = per_square_volt(fit["d5"], fit["d9"], fit["d13_low16"], fit["d13_high16"])
    sh = shift(k, current) if k is not None else None
    if sh is None: raise Refused("the scale equation does not fit the counter")
    d = leak["dwords_5_9_13"] if leak["type"] == 2 else leak["dwords_5_17"][:3]
    eq = (d[0], d[1], d[2], leak["d17"] if leak["type"] == 2 else leak["dwords_5_17"][3], leak["word1"])
    if not eq[0]: raise Refused("the leakage equation has no reference voltage")
    ma, need = _fuse_current(decoded, leak, fuses)
    ma = leakage_ma if leakage_ma is not None else ma
    unit = "mA" if current else "mW"
    at = lambda a: "0x%06x" % (a + 4 * n)
    mode = e["mode"]
    more = e.get("extra_words") or [0, 0]
    config = 1 << 31 | (mode & 1) << 29 | (mode >> 1 & 1) << 28 | (extra if any(more) else 0) | window
    rows = [(at(0x020154), U32, config, "configuration: start, mode, window"),
            (at(0x0202e8), 0x1fff, sh << 8 | (scale(k, uv, current) << sh >> 12 & 0xff), "factor (bits 7:0) and its shift (12:8)")]
    out = {"value_register": {"address": at(0x020330), "mask": "0x%08x" % VALUE, "unit": unit}}
    if family.startswith("GM"):
        rows += [(at(0x020270), U32, 0x600000, "constant"), (at(0x0202b0), U32, 0x600000, "constant")]
    else:
        rows += [(at(a), U32, w, "extra word, sensor bytes %s" % b) for a, w, b in zip((0x020358, 0x020364), more, ("13..16", "17..20"))]
    rows += [(at(a), U32, 0, "limit, off") for a in (0x020170, 0x020190, 0x0201c0, 0x0201f0)]
    if ma is None:
        out["leakage_refused"] = "give leakage_ma, or the raw value of fuse field%s %s" % ("s" * (len(need) > 1), " and ".join(map(str, need)))
    else:
        if not 0 < ma <= 10**6: raise Refused("the leakage current must be above 0 and at most 1000000 mA")
        rows.append((at(0x0202f4), U32, leakage(eq, round(ma), uv, t256, current) & VALUE, "leakage in " + unit))
    return {**out, "leakage_fuse_fields": need,
            "registers": [{"address": a, "mask": "0x%08x" % m, "value": "0x%08x" % v, "from": w} for a, m, v, w in rows]}

def from_file(path, mv, temperature, leakage_ma=None, fuses=None):
    import inventory
    with open(path, "rb") as f:
        r = inventory.describe_bytes(f.read(inventory.MAX_FILE + 1), path)
    if not r.get("nvidia"): raise Refused("not an NVIDIA VBIOS image")
    return words(r["decoded"], r["inferred"]["family"], mv, temperature, leakage_ma, fuses)

def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="python3 -m vbioslab power-counter", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("file")
    p.add_argument("--mv", type=float, required=True)
    p.add_argument("--temperature", type=float, required=True)
    p.add_argument("--leakage-ma", type=float)
    p.add_argument("--fuse", action="append", default=[], metavar="ID=VALUE")
    p.add_argument("--json")
    a = p.parse_args(argv)
    try:
        fuses = {int(k, 0): int(v, 0) for k, v in (f.split("=", 1) for f in a.fuse)}
    except ValueError:
        p.error("--fuse wants ID=VALUE")
    try:
        r = from_file(a.file, a.mv, a.temperature, a.leakage_ma, fuses)
    except Refused as x:
        print("refused: %s" % x); return 1
    print("%s, %g mV, %g C: %s" % (r["family"], a.mv, a.temperature, r["evidence_class"]))
    for c in r["counters"]:
        print("counter %d, instance %d, reports %s" % (c["index"], c["instance"], c["reports"]))
        if "refused" in c: print("  refused: " + c["refused"]); continue
        for x in c["registers"]: print("  %(address)s & %(mask)s = %(value)s  %(from)s" % x)
        if "leakage_refused" in c: print("  leakage: " + c["leakage_refused"])
        print("  read %(address)s & %(mask)s: %(unit)s" % c["value_register"])
    if a.json:
        with open(a.json, "w") as f: json.dump(r, f, indent=1, sort_keys=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
