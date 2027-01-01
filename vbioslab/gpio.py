"""DCB GPIO Assignment Table: header and entries, function and pin fields (versions 0x40, 0x41; 0x30 / 0x31 by
the public layout only). The table pointer is the DCB header's GPIO pointer (+0x0a, or the 32-bit field at +0x0c
of a DCB 4.3 header). Nothing here programs a GPIO; the fields are reported as they are stored.

Sources (evidence.py): stock 580.178.04 _nv059910rm (read, header "4b1w", entries "1d" / "1d1w"), nvdriver master
rom_dcb::DcbGpioEntry; NVIDIA DCB 4.x specification (field names, function list); envytools gpio.c / bios.h and
nouveau bios/gpio.c (0x3X entries, function names).
"""
from container import u8, u16, u32
from evidence import section, unsupported

# Function numbers: (NVIDIA DCB 4.x specification short name, envytools bios.h name). "-" = no name in that source.
_NAMES = """
00 LCD0 backlight|PANEL_BACKLIGHT_ON;01 LCD0 power|PANEL_POWER;02 LCD0 power status|PANEL_POWER_STATUS;03 VSYNC|VSYNC
04 VSEL0|VID_0;05 VSEL1|VID_1;06 VSEL2|VID_2;07 Hotplug A|HPD_0;08 Hotplug B|HPD_1;09 Fan|FAN_PWM
0c DAC 1 select|TVDAC_0;0d DAC 1 alternate load detect|TVDAC_0_ALTERNATE_LOAD_DETECT;0e Stereo DAC select|STEREO_DAC_SELECT
0f Stereo toggle|STEREO_TOGGLE;10 Thermal and external power detect|ATX_POWER_BAD;11 Thermal event detect|THERM_EVENT_DETECT
12 Vtg rst|VTG_RST;13 Sus stat|SUS_STAT;14 Spread0|SPREAD_0;15 Spread1|SPREAD_1;16 VDS FrameID0|VDS_FRAMEID_0
17 VDS FrameID1|VDS_FRAMEID_1;18 FBVDDQ select|MEM_VOLTAGE;19 Customer|CUSTOMER;1a VSEL3|VID_3;1b VSEL default|VID_DEFAULT
1c Tuner|TUNER;1d Current share|CURRENT_SHARE;1e Current share enable|CURRENT_SHARE_ENABLE;1f LCD0 self test|PANEL_SELF_TEST
20 LCD0 lamp status|PANEL_LAMP_STATUS;21 LCD0 brightness|PANEL_BACKLIGHT_LEVEL;22 Required power sense|REQUIRED_POWER_SENSE
23 OverTemp|THERM_SHUTDOWN;24 HDTV select|HDTV_SELECT;25 HDTV alt-detect|HDTV_ALT_DETECT
27 Optional power sense|OPTIONAL_POWER_SENSE;28 DAC 0 select|-;29 Framelock daughter-card interrupt|FRAME_LOCK_DAUGHTER_INTRPT
2a SW performance level slowdown|SW_PERF_LEVEL_SLOWDOWN;2b HW slowdown enable|HW_SLOWDOWN_ENABLE
2c Disable power sense|DISABLE_POWER_SENSE;2d RSET HDTV select|TVDAC_1;2e FBVREF select|MEM_VREF
30 Generic initialized|GENERIC_INITIALIZED;31 HD over SDTV boot preference|HD_OVER_SDTV_BOOT_PREF
32 Digital encoder interrupt enable|DIGITAL_ENC_INTRPT_ENABLE;33 I2C or DDC select|I2C_OR_DDC;34 Thermal alert|THERM_ALERT
35 Thermal critical|THERM_CRITICAL;3c SCART select|SCART_SELECT;3d Fan speed sense|FAN_TACH;3f ExtSync0|EXT_SYNC_0
40 SLI raster sync A|SLI_SENSE_0;41 SLI raster sync B|SLI_SENSE_1;42 Swap ready in A|SWAP_RDY_SYNC_A;43 Swap ready out|SWAP_RDY_OUT
44 -|SLI_SENSE_1_ALT;45 SCART 0|SCART_0;46 SCART 1|SCART_1;47 -|HD_DONGLE_STRAP_0;48 -|HD_DONGLE_STRAP_1
49 Thermal alert output|THERM_ALERT_OUT;4a DP to DVI dongle present A|DP_EXT_0;4b DP to DVI dongle present B|DP_EXT_1
4c Power alert|ATX_POWER_BAD_ALT;4d DAC 0 load detect|TVDAC_0_LOAD_DETECT;4e Analogix encoder external reset|ANALOGIX_ENC_EXT_RESET
4f I2C SCL keeper circuit enable|I2C_SCL_KEEPER_CIRCUIT_ENABLE;50 DVI to DAC connector switch|DVI_DAC_SWITCH
51 Hotplug C|HPD_2;52 Hotplug D|HPD_3;53 DP to DVI dongle present C|DP_EXT_2;54 DP to DVI dongle present D|DP_EXT_3
55 External reset controller|MAXIM_EXT_RESET;56 SLI active display LED|SLI_LED_ACTIVE_DISPLAY;57 SPDIF input|SPDIF_INPUT
58 TOSLINK input|TOSLINK_INPUT;59 SPDIF/TOSLINK select|AUDIO_SELECT;5a DPAUX/I2C select A|DPAUX_I2C_0
5b DPAUX/I2C select B|DPAUX_I2C_1;5c DPAUX/I2C select C|DPAUX_I2C_2;5d DPAUX/I2C select D|DPAUX_I2C_3;5e Hotplug E|HPD_4
5f Hotplug F|HPD_5;60 Hotplug G|HPD_6;63 External device 1 interrupt|EXT_DEV_0_INTRPT;6a Switched outputs|SWITCHED_OUTPUTS
6b Customer asynchronous read/write|CUSTOMER_RW;6c MXM 3.0 direct GPIO0|MXM_3_0_PIN_26;6d MXM 3.0 direct GPIO1|MXM_3_0_PIN_28
6e MXM 3.0 direct GPIO2|MXM_3_0_PIN_30;6f HW only slowdown enable|HW_PWR_SLOWDOWN;70 Swap ready in B|SWAP_RDY_SYNC_B
71 Trigger condition for PMU|TRIGGER_PMU;72 Swap ready out B|SWAP_RDY_OUT_B;73 VSEL4|VID_4;74 VSEL5|VID_5;75 VSEL6|VID_6
76 VSEL7|VID_7;77 LVDS fast switch mux|LVDS_FAST_SWITCH_MUX;78 Fan failsafe PWM|FAN_FAILSAFE_PWM
79 External power emergency|ATX_POWER_LOW;7a NVVDD PSI|ATX_FORCE_LOW_PWR;7b Fan with overtemp|FAN_OVERTEMP
7c POSTed GPU LED|POST_GPU_LED;80 SMPBI event notification|SMPBI_EVENT;81 PWM serial VID for NVVDD|VID_PWM0;82 -|VID_PWM1
83 SLI bridge LED brightness|SLI_LED_PWM;84 Cover logo LED brightness|LOGO_LED_PWM;85 Panel self refresh frame lock A|PSR_FRAME_LOCK_A
86 FB clamp|FB_CLAMP_EC_JT_MEM_SRFSH;87 FB clamp toggle request|FB_CLAMP_TOGGLE_REQ;ff Skip entry|UNUSED
"""
FUNCTIONS = {}
for _item in _NAMES.replace("\n", ";").split(";"):
    if _item.strip():
        _code, _rest = _item.strip().split(" ", 1)
        _spec, _envy = _rest.split("|")
        FUNCTIONS[int(_code, 16)] = (None if _spec == "-" else _spec, None if _envy == "-" else _envy)
for _k in range(8):                                   # LCD1..LCD7 groups (spec 138..179, envytools LCDn_*)
    for _j, (_s, _e) in enumerate((("backlight", "BACKLIGHT_ON"), ("power", "POWER"), ("power status", "POWER_STATUS"),
                                    ("self test", "SELF_TEST"), ("lamp status", "LAMP_STATUS"), ("brightness", "BACKLIGHT_LEVEL"))):
        if _k:
            FUNCTIONS[0x8a + (_k - 1) * 6 + _j] = ("LCD%d %s" % (_k, _s), "LCD%d_%s" % (_k, _e))
for _i in range(8):    # rail 1 in stock's _nv000275rm; no public list has these names
    FUNCTIONS[0xbb + _i] = ("VSEL%d of the second rail" % _i, None)
HOTPLUG = {0x07: "A", 0x08: "B", 0x51: "C", 0x52: "D", 0x5e: "E", 0x5f: "F", 0x60: "G"}   # spec; master display_outputs

def function_names(f):
    spec, envy = FUNCTIONS.get(f, (None, None))
    return {"function": f, "function_name": spec, "function_envytools": envy}

def entry40(w):
    """GPIO 4.0 entry (u32). Stock _nv059910rm: function byte 1 (0xff skips), pin bits 0..4 unless bits 16..18 = 1
    (then no pin), off / on data / enable bits 27..30, PWM bit 31, bits 25..26, init bit 24."""
    out_hw = w >> 16 & 7
    e = function_names(w >> 8 & 0xff)
    e.update(pin=None if out_hw == 1 else w & 0x1f, input_hw=w >> 5 & 7, output_hw=out_hw, init_on=bool(w >> 24 & 1),
             mode=w >> 25 & 3, off_data=w >> 27 & 1, off_enable=w >> 28 & 1, on_data=w >> 29 & 1, on_enable=w >> 30 & 1,
             pwm=bool(w >> 31), unknown=[[19, 5, w >> 19 & 0x1f]])
    return e

def entry41(w, x):
    """GPIO 4.1 entry (u32 + byte 4). Stock _nv059910rm: bit 6 set = no pin, else pin bits 0..5; byte 4 bits 4..7
    off data / off enable / on data / on enable; PWM bit 31; output HW select bits 16..23; byte 4 low nibble 0xf is
    tested; bit 29 and init bit 7 used. Names of the fields by the DCB 4.x specification."""
    e = function_names(w >> 8 & 0xff)
    e.update(pin=None if w & 0x40 else w & 0x3f, io_type=w >> 6 & 1, init_on=bool(w >> 7 & 1), output_hw_select=w >> 16 & 0xff,
             input_hw_select=w >> 24 & 0x1f, gsync=w >> 29 & 1, pwm=bool(w >> 31), lock_pin=None if x & 0xf == 0xf else x & 0xf,
             off_data=x >> 4 & 1, off_enable=x >> 5 & 1, on_data=x >> 6 & 1, on_enable=x >> 7 & 1, unknown=[[30, 1, w >> 30 & 1]])
    return e

def entry3x(v):
    """GPIO 3.x entry (u16), envytools gpio.c and nouveau gpio.c: line bits 0..4, function bits 5..10 (0x3f = unused
    in envytools), off / on state bits 11..12 / 13..14, PWM / parameter bit 15."""
    f = v >> 5 & 0x3f
    e = function_names(0xff if f == 0x3f else f)
    e.update(pin=v & 0x1f, off_state=v >> 11 & 3, on_state=v >> 13 & 3, pwm=bool(v >> 15))
    return e

def gpio(b, base, ptr):
    """The GPIO table at image offset `ptr` (from the DCB header)."""
    if not ptr:
        return section("absent", ["gpio"], reason="no GPIO table pointer in the DCB header")
    a = base + ptr
    v = u8(b, a)
    if v is None:
        return section("absent", ["gpio"], reason="GPIO table pointer outside the file")
    if v == 0:
        return section("absent", ["gpio"], version=0, reason="version 0: table invalid (DCB 4.x specification)")
    if v in (0x30, 0x31):
        keys, need_h, need_e = ["gpio3x"], (4 if v == 0x30 else 6), 2
    elif v in (0x40, 0x41):
        keys, need_h, need_e = ["gpio", "gpio-spec"], 4, (4 if v == 0x40 else 5)
    else:
        return unsupported(["gpio"], "GPIO table version 0x%02x (0x30, 0x31, 0x40, 0x41 decoded)" % v, version=v)
    if a + 4 > len(b):
        return section("truncated", keys, version=v)
    hs, n, es = b[a + 1], b[a + 2], b[a + 3]
    hdr = {"header_size": hs, "entry_count": n, "entry_size": es}
    if hs < need_h or es < need_e:
        return section("refused", keys, version=v, header=hdr,
                       reason="header %d < %d or entry %d < %d" % (hs, need_h, es, need_e))
    if hs >= 6:
        hdr["ext_gpio_master_ptr"] = u16(b, a + 4)
    rows, unused, status = [], 0, "decoded"
    for i in range(n):
        e = a + hs + i * es
        if e + es > len(b):
            status = "truncated"; break
        if v >= 0x40:
            w = u32(b, e)
            if w >> 8 & 0xff == 0xff:
                unused += 1; continue
            row = entry40(w) if v == 0x40 else entry41(w, b[e + 4])
            row["unknown"] += [[k, 1, b[e + k]] for k in range(need_e, es)]
        else:
            row = entry3x(u16(b, e))
            if row["function"] == 0xff:
                unused += 1; continue
        row["index"] = i
        rows.append(row)
    hp = {}
    for r in rows:
        if r["function"] in HOTPLUG and r["pin"] is not None:
            hp.setdefault(HOTPLUG[r["function"]], r["pin"])
    out = section(status, keys + ["gpio-names"], version=v, header=hdr, entries=rows, unused_entries=unused,
                  hotplug_pins=hp)
    if es > need_e:
        out["note"] = "entry size %d: bytes past %d kept raw (stock reads %s)" % (es, need_e, "1d1w" if v == 0x41 else "1d")
    return out
