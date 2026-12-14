"""DCB 4.x header by the stock reader (versions 0x40..0x43, including the 32-bit DCB 4.3 header) and the board
cross-references between DCB device entries, the connector table, the CCB (I2C / AUX ports) and the GPIO table.

Stock 580.178.04 _nv000066rm (read; nvdriver master rom_dcb::parse_header): versions 0x40..0x42 read "4b1w1d6w1b"
(header >= 23), then "...1w" (>= 25), "...2w" (>= 27) or "...2w2d" (>= 35); version 0x43 reads "4b8d1b4d" and needs a
header of more than 0x34 (53) bytes: every pointer is 32 bits, the flags byte moves to +0x24.
"""
from container import u8, u16, u32
from evidence import section

PTRS = ("ccb_ptr", "signature", "gpio_ptr", "input_devices_ptr", "personal_cinema_ptr", "spread_spectrum_ptr",
        "i2c_devices_ptr", "connector_ptr")

def header(b, a):
    """Header fields of a DCB 4.x header at file offset a, or (None, reason)."""
    v, hs = u8(b, a), u8(b, a + 1)
    if v is None or hs is None:
        return None, "DCB pointer outside the file"
    if v == 0x43:
        if hs <= 0x34:
            return None, "DCB 4.3 header size %d <= 0x34 (stock 0x40)" % hs
        if a + 53 > len(b):
            return None, "DCB 4.3 header past the end of the file"
        h = {"version": v, "header_size": hs, "entry_count": b[a + 2], "entry_size": b[a + 3]}
        h.update({k: u32(b, a + 4 + 4 * i) for i, k in enumerate(PTRS)})
        h["flags"] = b[a + 36]
        h.update(hdtv_ptr=u32(b, a + 37), switched_outputs_ptr=u32(b, a + 41), display_patch_ptr=u32(b, a + 45),
                 connector_patch_ptr=u32(b, a + 49), pointer_width=32)
        return h, None
    if not 0x40 <= v <= 0x42:
        return None, "version 0x%02x" % v
    if hs < 23:
        return None, "header size %d < 23" % hs
    if a + min(hs, 35) > len(b):
        return None, "DCB header past the end of the file"
    h = {"version": v, "header_size": hs, "entry_count": b[a + 2], "entry_size": b[a + 3], "ccb_ptr": u16(b, a + 4),
         "signature": u32(b, a + 6)}
    h.update({k: u16(b, a + 10 + 2 * i) for i, k in enumerate(PTRS[2:])})
    h["flags"] = b[a + 22]
    if hs >= 25: h["hdtv_ptr"] = u16(b, a + 23)
    if hs >= 27: h["switched_outputs_ptr"] = u16(b, a + 25)
    if hs >= 35: h.update(display_patch_ptr=u32(b, a + 27), connector_patch_ptr=u32(b, a + 31))
    h["pointer_width"] = 16
    return h, None

HOTPLUG_LETTERS = "ABCDEFG"

def xref(display, gpio):
    """Per output: connector, CCB port and the GPIO pins of the connector's hotplug lines (DCB 4.x specification:
    connector hotplug bits A..G; GPIO functions Hotplug A..G)."""
    if (display or {}).get("status") not in ("decoded", "truncated"):
        return section("absent", ["dcb"], reason="no decoded DCB")
    pins = (gpio or {}).get("hotplug_pins", {}) if (gpio or {}).get("status") in ("decoded", "truncated") else None
    conns, ports = display.get("connectors", {}), display.get("ccb", {}).get("ports", {})
    out = []
    for d in display.get("outputs", []):
        c = conns.get(str(d["connector"]))
        hp = [HOTPLUG_LETTERS[k] for k in range(7) if c and c["hotplug_mask"] >> k & 1]
        p = ports.get(str(d["i2c"]))
        out.append({"index": d["index"], "type_name": d["type_name"] or d["type"], "connector": d["connector"],
                    "connector_type": c["type"] if c else None, "connector_type_name": c["type_name"] if c else None,
                    "ccb_index": d["i2c"], "i2c_port": p.get("i2c") if p else None, "aux_port": p.get("aux") if p else None,
                    "hotplug": hp, "hotplug_gpio_pins": None if pins is None else {h: pins.get(h) for h in hp}})
    return section("decoded", ["dcb", "connector", "gpio-spec"] + (["gpio"] if pins is not None else []), outputs=out)
