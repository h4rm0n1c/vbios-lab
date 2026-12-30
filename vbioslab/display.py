"""DCB 4.x display devices, connector table and CCB (I2C / DP AUX ports), natively (no envytools).

Pointers inside the DCB are image-relative and are not moved by the expansion adjustment (the nvdriver
readers do not move them either).
"""
from container import u8, u16, u32
from evidence import section, unsupported
import dcb43

DCB_SIG = 0x4edcbdcb
DEV_TYPES = {0: "CRT", 1: "TV", 2: "TMDS", 3: "LVDS", 5: "SDI", 6: "DP", 8: "WFD"}
CONN_NAMES = {0x30: "DVI-I", 0x46: "DisplayPort", 0x61: "HDMI-A", 0x70: "WFD"}    # cited in #1407 (public spec)
CCB_SPEED = {0: 100, 1: 100, 2: 200, 4: 800, 5: 1600, 6: 3400, 7: 60} | {c: 100 for c in range(9, 16)}
# speed code -> kHz (#1455); codes 3 and 8 depend on OBJI2C flags (400 or 100, 300 or 100) and stay None;
# stock logs codes 9..15 and uses 100 kHz

def device(path, caps):
    t = path & 0xf
    out = {"type": t, "type_name": DEV_TYPES.get(t), "i2c": path >> 4 & 0xf, "heads": path >> 8 & 0xf,
            "connector": path >> 12 & 0xf, "bus": path >> 16 & 0xf, "location": path >> 20 & 3,
            "boot": bool(path >> 22 & 1), "or_mask": path >> 24 & 0xf, "sor_links": caps >> 4 & 3}
    if t == 6:
        out.update(rate_code=caps >> 21 & 7, lane_code=caps >> 24 & 0xf)
    return out

def connector(raw):
    hp = (raw >> 12 & 3) | (raw >> 16 & 3) << 2 | (raw >> 24 & 7) << 4
    return {"type": raw & 0xff, "type_name": CONN_NAMES.get(raw & 0xff), "location": raw >> 8 & 0xf,
            "hotplug_mask": hp, "dp2tmds": bool((raw >> 14 & 3) | (raw >> 18 & 3)), "lcd_id": raw >> 28 & 7}

def ccb_entry(ver, w):
    """_nv021796rm (#1455): version <= 0x40 uses the CCB 4.0 layout, above it the CCB 4.1 layout."""
    if ver <= 0x40:
        acc = w >> 24
        if acc == 5:
            code = w >> 4 & 0xf
            return {"i2c": w & 0xf, "aux": None, "speed_code": code, "speed_khz": CCB_SPEED.get(code), "access": 5}
        if acc == 6:
            return {"i2c": None, "aux": w & 0xf, "access": 6}
        return {"i2c": None, "aux": None, "access": acc, "unused": acc == 0xff}
    i2c, aux, code = w & 0x1f, w >> 5 & 0x1f, w >> 28
    out = {"i2c": None if i2c == 0x1f else i2c, "aux": None if aux == 0x1f else aux}
    if out["i2c"] is not None:
        out.update(speed_code=code, speed_khz=CCB_SPEED.get(code))
    out["unused"] = out["i2c"] is None and out["aux"] is None
    return out

def _table(b, base, ptr, want_size):
    """(version, header, count, entry size, file offset) of a small DCB-pointed table, or a reason string."""
    a = base + ptr
    if a + 4 > len(b):
        return "outside the file"
    v, hs, n, es = b[a:a + 4]
    if v == 0:
        return "disabled (version 0)"
    if hs < 4 or es != want_size:
        return "header %d, entry size %d" % (hs, es)
    if a + hs + n * es > len(b):
        return "table runs past the end of the file"
    return v, hs, n, es, a

def dcb(b, base):
    ptr = u16(b, base + 0x36)
    if not ptr:
        return section("absent", ["dcb"], reason="no DCB pointer at image +0x36")
    a = base + ptr
    v, hs = u8(b, a), u8(b, a + 1)
    if v is None or hs is None:
        return section("absent", ["dcb"], reason="DCB pointer outside the file")
    if not 0x40 <= v <= 0x43:
        return unsupported(["dcb"], "DCB version 0x%02x (0x40..0x43 decoded)" % v, version=v)
    if hs < 23 or a + hs > len(b):
        return section("refused", ["dcb"], version=v, reason="header size %d (< 23 or past the file)" % hs)
    h, why = dcb43.header(b, a)
    if h is None:
        return section("refused", ["dcb", "dcb43"] if v == 0x43 else ["dcb"], version=v, reason=why)
    n, es, ccb_ptr, sig, gpio_ptr, conn_ptr = (h["entry_count"], h["entry_size"], h["ccb_ptr"], h["signature"],
                                               h["gpio_ptr"], h["connector_ptr"])
    if sig != DCB_SIG:
        return section("refused", ["dcb"], version=v, reason="signature 0x%08x" % sig)
    if n and es != 8:
        return section("refused", ["dcb"], version=v, reason="entry size %d (only 8)" % es)
    ev = {"dcb", "dcb43"} if v == 0x43 else {"dcb"}
    conns, conn_note = {}, None
    if conn_ptr:
        t = _table(b, base, conn_ptr, 4)
        if isinstance(t, str):
            conn_note = t
        else:
            cv, chs, cn, _, ca = t
            ev.add("connector")
            for i in range(cn):
                raw = u32(b, ca + chs + 4 * i)
                if raw & 0xff != 0xff:
                    conns[i] = connector(raw)
    outs, status = [], "decoded"
    for i in range(n):
        e = a + hs + 8 * i
        if e + 8 > len(b):
            status = "truncated"; break
        path, caps = u32(b, e), u32(b, e + 4)
        if path == 0 or path & 0xf == 0xe:
            break
        if path & 0xf == 0xf:
            continue
        d = device(path, caps)
        d["index"] = i
        if d["type"] == 8:
            ev.add("dcb-wfd")
        c = conns.get(d["connector"])
        if c:
            d["connector_type"], d["connector_type_name"], d["hotplug_mask"] = c["type"], c["type_name"], c["hotplug_mask"]
        outs.append(d)
    ports, ccb_note, ccb_ver, icn = {}, None, None, 0
    if ccb_ptr:
        t = _table(b, base, ccb_ptr, 4)
        if isinstance(t, str):
            ccb_note = t
        else:
            ccb_ver, ihs, icn, _, ia = t
            ev.add("ccb40" if ccb_ver <= 0x40 else "ccb41")
            for i in range(icn):
                p = ccb_entry(ccb_ver, u32(b, ia + ihs + 4 * i))
                if not p.pop("unused", False):
                    ports[i] = p
    out = section(status, sorted(ev), version=v,
                  header={"header_size": hs, "entry_count": n, "ccb_ptr": ccb_ptr, "gpio_ptr": gpio_ptr, "connector_ptr": conn_ptr,
                          "fields": {k: x for k, x in h.items() if k not in ("version", "signature")}},
                  outputs=outs, connectors={str(k): c for k, c in sorted(conns.items())},
                  ccb={"version": ccb_ver, "entry_count": icn, "ports": {str(k): p for k, p in sorted(ports.items())}})
    if conn_note: out["connector_note"] = conn_note
    if ccb_note: out["ccb"]["note"] = ccb_note
    out["output_ports"] = [{"index": d["index"], "type_name": d["type_name"] or d["type"],
                            "i2c": ports.get(d["i2c"], {}).get("i2c"), "aux": ports.get(d["i2c"], {}).get("aux")}
                           for d in outs]
    return out
