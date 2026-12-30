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
OR_TYPES = {"DAC": 1, "SOR": 2}                                     # NV0073_CTRL_SPECIFIC_OR_TYPE_*
TMDS_PROTOCOL = {1: ("SINGLE_TMDS_A", 1), 2: ("SINGLE_TMDS_B", 2), 3: ("DUAL_TMDS", 5)}  # ..._OR_PROTOCOL_SOR_*
DP_PROTOCOL = {1: ("DP_A", 8), 2: ("DP_B", 9)}
DP_LANES = {1: 1, 2: 2, 4: 4, 3: 2, 15: 4}      # 1, 2, 4: _nv021797rm, table 0x05d678b0; 3 and 15 (a lane mask, up to Kepler): nouveau
DP_RATE = {0: 1620, 1: 2700, 2: 5400}                               # _nv021797rm: 6, 10, 20 (x 270 Mb/s); 3 and up: 30

def display_ids(outputs, connectors, ccb_version, ports, port_count):
    """{output index: display ID mask}, in the order in which stock hands the IDs out (_nv021849rm, _nv023469rm).

    A CRT gets the first free bit from 0, every other output the first free bit from 8. An output that keeps no ID is
    dropped by stock and is not in the result; an output on an external chip (location 1) and a WFD output use up an ID
    but stock makes no display for them (_nv021797rm), so they are not in the result either."""
    used, ids = 0, {}
    conn = lambda d: (connectors.get(str(d["connector"])) or {}).get("type")
    live = [d for d in outputs if not (d["type"] == 8 and d["location"] == 1)]          # _nv021802rm
    def give(d):
        nonlocal used
        k = 0 if d["type"] == 0 else 8
        while used >> k & 1:
            k += 1
        used |= 1 << k
        ids[d["index"]] = 1 << k
    # 1. outputs without a port, in DCB order; without any (CRT not counted), the LVDS outputs in DCB order
    portless = [d for d in live if d["i2c"] == 15 and conn(d) != 0x70 and d["type"] in (0, 2, 3, 6, 7, 8)]
    for d in portless:
        give(d)
    if all(d["type"] == 0 for d in portless):
        for d in live:
            if d["type"] in (3, 7):
                give(d)
    # 2. port by port; a CCB 4.0 port that is neither I2C (5) nor AUX (6) is passed over
    scan = [k for k in range(port_count) if ccb_version > 0x40 or ports.get(str(k), {}).get("access") in (5, 6)]
    for k in scan:
        for d in live:
            if d["i2c"] == k and (d["type"] in (0, 2, 8) or d["type"] == 3 and d["index"] not in ids
                                  or d["type"] == 6 and d["location"] == 0):
                give(d)
    # 3. DP on an external chip, port by port; 4. virtual outputs
    for k in scan:
        for d in live:
            if d["i2c"] == k and d["type"] == 6 and d["index"] not in ids:
                give(d)
    for d in live:
        if d["type"] == 8 and conn(d) == 0x70:
            give(d)
    return {d["index"]: ids[d["index"]] for d in live if d["index"] in ids and d["location"] != 1 and d["type"] != 8}

def resource(d):
    """The output resource and protocol that stock reports for a DCB output (control 0x73028b)."""
    t, links = d["type"], d["sor_links"]
    kind = "DAC" if t == 0 else "SOR" if t in (2, 3, 6) else None
    name, code = (("RGB_CRT", 0) if t == 0 else ("LVDS_CUSTOM", 0) if t == 3 else TMDS_PROTOCOL.get(links, (None, None)) if t == 2 else
                  DP_PROTOCOL.get(links, (None, None)) if t == 6 else (None, None))
    m = d["or_mask"]
    return {"or_type": kind, "or_index": (m & -m).bit_length() - 1 if kind and m else None,
            "protocol": name if kind else None, "protocol_code": code if kind else None}

def xref(display, gpio, generation=None):
    """Per output: connector, CCB port and the GPIO pins of the connector's hotplug lines (DCB 4.x specification:
    connector hotplug bits A..G; GPIO functions Hotplug A..G)."""
    if (display or {}).get("status") not in ("decoded", "truncated"):
        return section("absent", ["dcb"], reason="no decoded DCB")
    pins = (gpio or {}).get("hotplug_pins", {}) if (gpio or {}).get("status") in ("decoded", "truncated") else None
    conns, ports = display.get("connectors", {}), display.get("ccb", {}).get("ports", {})
    ccb, out = display.get("ccb", {}), []
    cut = display["status"] == "truncated"                                  # an ID depends on every output, port and connector
    ids = {} if cut else display_ids(display.get("outputs", []), conns, ccb.get("version") or 0, ports, ccb.get("entry_count") or 0)
    for d in display.get("outputs", []):
        c = conns.get(str(d["connector"]))
        hp = [HOTPLUG_LETTERS[k] for k in range(7) if c and c["hotplug_mask"] >> k & 1]
        p = ports.get(str(d["i2c"]))
        i = ids.get(d["index"])
        out.append({"index": d["index"], "display_id": None if i is None else "0x%08x" % i,
                    "type_name": d["type_name"] or d["type"], "connector": d["connector"],
                    "connector_type": c["type"] if c else None, "connector_type_name": c["type_name"] if c else None,
                    "ccb_index": d["i2c"], "i2c_port": p.get("i2c") if p else None, "aux_port": p.get("aux") if p else None,
                    "hotplug": hp, "hotplug_gpio_pins": None if pins is None else {h: pins.get(h) for h in hp},
                    **resource(d)})
        if d["type"] == 6:
            out[-1].update(dp_max_lanes=DP_LANES.get(d["lane_code"]), dp_max_link_mbps=DP_RATE.get(d["rate_code"], 8100))
    return section(display["status"], ["dcb", "connector", "display-id", "gpio-spec"] + (["gpio"] if pins is not None else []), outputs=out,
                   **({"display_id_note": "not given: the display tables are cut off"} if cut else {"display_id_note": "the rule is that of driver 580.178.04, which has no support for %s: here it is an assumption" % generation}
                      if generation and generation not in ("Maxwell1", "Maxwell2", "Pascal", "Volta") else {}))
