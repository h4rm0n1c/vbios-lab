"""Evidence layers and citations. Every decoded section names one or more keys of CITES.

Layers: "observed" (bytes of the file), "public layout" (NVIDIA documents, envytools, Nouveau),
"stock-derived" (a layout rule derived from a driver binary in nvdriver work; cited, not included),
"inference" (our conclusion). For stock-derived rules, "merged" means the rule is in nvdriver master,
"pending" that it is in an open pull request and not merged.
"""
NV = "https://github.com/nvdriver/nvdriver"
CITES = {
    # containers
    "chain": ("stock-derived", "merged", "nvdriver master rom_validate::npde, rom_descriptors::parse_owned_gv100 (_nv060125rm); "
              "NPDE at the 16-byte aligned absolute position, 16-bit length, short-NPDE rule; lessons of #1470"),
    "chain-end": ("stock-derived", "pending", "#1468: the image extent is the end of the last image of the chain (NPDE length)"),
    "ifr": ("stock-derived", "merged", "_nv059939rm IFR (NVGI) decode in nvdriver master rom_prom/rom_descriptors; "
            "one decode for both sources in pending #1479"),
    "expansion": ("stock-derived", "merged", "nvdriver master nvml_ctrl prom_expansion_rom_delta (_nv060069rm): pointers at or past "
                  "the end of image 0 are moved by the length of the code-type-3 images"),
    "isbn": ("stock-derived", "pending", "InfoROM locate _nv037083rm (issue #1454): code-type 0x70 images, ISBN record at the "
             "PCIR end or u16(image+0x16), type RI; S = rec + u32(rec+4), area = S+0x10, size = u32(S+10)-0x10"),
    "isbn-translation": ("inference", "n/a", "research note: located offset + IFR prefix is 4 KiB aligned and holds JFFS in "
                         "20 of 20 known cases; the stock translation (X+0x220) is not derived"),
    # BIT
    "bit-locate": ("stock-derived", "merged", "nvdriver master rom_bit::locate_validated (header checksum, header >= 12, token >= 6)"),
    "bit-token": ("stock-derived", "merged", "nvdriver master rom_bit::read_bit_token: 16-bit data pointer when the token size "
                  "is below 8, else 32-bit"),
    "bit-B": ("stock-derived", "merged", "#1380, reports/bit-biosdata-token-rea/versions.md"),
    "bios-version": ("stock-derived", "merged", "nvdriver master read_prom_bios_version: 'B' dword 0 and OEM byte "
                     "(test: 0x88008000, 0x01 = 88.00.80.00.01)"),
    "bit-C": ("stock-derived", "merged", "#1379, reports/bit-clock-token-rea/versions.md"),
    "bit-M": ("stock-derived", "merged", "#1377, reports/bit-memory-display-tokens-rea/tokens.md"),
    "bit-U": ("public layout", "merged", "#1377: NVIDIA BIT document; stock's BIT parser has no case for 'U'"),
    "bit-P": ("stock-derived", "merged", "#1369, reports/bit-perf-token-rea/voltage-thermal-pointers.md"),
    "bit-P-power": ("stock-derived", "pending", "#1414, reports/bit-perf-token-rea/power-pointers.md (dwords 10, 11)"),
    "bit-P-pts": ("stock-derived", "pending", "#1415 (dword 17)"),
    "bit-P-vmap": ("stock-derived", "merged", "#1374 (dword 8)"),
    "bit-P-vpstate": ("stock-derived", "merged", "nvdriver master nvml_ctrl prom_perf_tables (dword 14, +0x38)"),
    "bit-P-public": ("public layout", "n/a", "NVIDIA BIT document, BIT_PERF_PTRS version 2: +0x30 P-State Clock Range "
                     "(envytools BOOST), +0x34 Voltage Frequency (CSTEP), +0x68 / +0x6c Voltage Rail / Device; the same "
                     "offsets in pending #1313 and #1361"),
    "bit-P-names": ("public layout", "n/a", "names that envytools nvbios prints for BIT 'P' version 2 pointers"),
    "bit-i": ("public layout", "n/a", "envytools envy_bios_parse_bit_i; SKU at +0x30 as nvdriver master chip_sku_from_bit_i"),
    # tables
    "pstate40": ("stock-derived", "merged", "#1314, nvdriver master nvml_ctrl prom_pstate40_p0_mclk_khz: P-state Table 4.0, "
                 "P0 = id 0x0f, clock domain 3 low 14 bits = memory clock MHz on GM10x"),
    "pstate40-kepler": ("public layout", "n/a", "envytools nvbios.c P-state 4.0: for chipsets 0xe4..0x12f (GK104 to GM20x) "
                        "clock entry 3 is memclk, MHz in bits 0..13; the R470 reader is not identified"),
    "pstate40-gm20x": ("stock-derived", "pending", "#1406: the same domain 3 rule on GM20x"),
    "vpstate10": ("stock-derived", "merged", "nvdriver master nvml_ctrl prom_vpstate_v10_boost_khz, reports/vpstate10-rea/"
                  "byte16-to-0x400.md: header byte 16 selects vP-state 0x400, byte 17 slot 0x10; key 0 = row 0"),
    "vpstate10-row": ("stock-derived", "pending", "#1366: a non-zero byte 16 as a zero-based row index"),
    "vmap20": ("stock-derived", "merged", "#1374, nvdriver master vbios_voltage_map.rs (_nv000274rm)"),
    "vmap20-eval": ("stock-derived", "pending", "#1444, reports/vbios-voltage-map-rea/evaluation.md; caller-supplied inputs only"),
    "thermal": ("stock-derived", "merged", "#1375, nvdriver master thermal_vbios_table.rs (_nv059504rm)"),
    "pp3x": ("stock-derived", "pending", "#1413: Power Policy 3.x, header +0x0a TGP index, entry +2/+6/+10 min/rated/max"),
    "pp20": ("stock-derived", "pending", "research record on #1413 (comment 7681902037): Power Policy 0x2X, header +0x09 index, "
             "entry +2/+6/+0x0a; header < 7 or entry < 22 or class 10..15 rejects the table"),
    "pp-unit": ("inference", "n/a", "limits in mW (no scaling in stock; envytools prints mW)"),
    "pts": ("stock-derived", "pending", "#1415, reports/perf-test-spec-rea/README.md (_nv000248rm)"),
    "foc": ("observed", "pending", "#1451: one board's table and stock nvidia-smi values; no stock derivation"),
    # Pascal / Volta performance and clock tables
    "clkdom": ("stock-derived", "merged", "nvdriver master nvml_ctrl read_prom_vbios_p0_clocks (#636, #786): Clocks table "
               "behind 'C' v2 dword 2, version 0x10 or 0x35, header >= 5, +4 clocksHAL: 0-2 domain 0 GPC2CLK (kHz = MHz x 500), "
               "3-9 GPCCLK (x 1000); MCLK index 3 (HAL 0, 1) or 2; merged code citing _nv013024rm / _nv059905rm, no REA record"),
    "clkdom-entry": ("stock-derived", "pending", "#530 gp107_clock_domains.rs, #1451 fixtures: entry +2 size, +3 count, "
                     "+5 sampling period ms; entry +0 & 0x1f usage (0 FIXED, 1 MASTER, 2 SLAVE), +1/+2 clock programming "
                     "index range, MASTER i16 +3 / +5 factory OC delta range (MHz), SLAVE +3 & 0xf master index"),
    "clkdom-hal2": ("stock-derived", "pending", "#530: clocksHAL 2 domain list GPC2CLK, XBAR2CLK, MCLK, SYS2CLK, HUB2CLK, "
                    "0x100000, PWRCLK, 0x40, PCIEGENCLK (API masks; names from master gpu.rs)"),
    "pstate50": ("stock-derived", "merged", "nvdriver master read_prom_vbios_p0_clocks (#636, #786): P-state 5.0, header >= 10, "
                 "base >= 2, <= 16 entries, clock entry >= 6, <= 32 clocks; level 0x0f = P0 (first); clock k: u16 & 0x3fff "
                 "nominal MHz, (u32 @+2 >> 14) & 0x3fff max MHz; P0 MCLK = max(nominal, max). envytools reads the third "
                 "value at bits 16..29 (disagrees)"),
    "pstate50-min": ("stock-derived", "pending", "#530 gp107_clock_pstate.rs: u32 @+2 & 0x3fff min MHz; header +7 boot "
                     "level; P-state number = 0xf - level"),
    "vpstate2x": ("stock-derived", "merged", "#797 (stock REA _nv058431rm), #786: Virtual P-state 2.0/2.1, header >= 11, "
                  "base >= 1, <= 32 entries, clock entry >= 4, <= 32 clocks; +7 TURBO_BOOST row = vP-state 0x400; clock "
                  "u32 bits 0..13 MHz; version 0x20 with clocksHAL 0-2: a row is valid at levels 1..15"),
    "vpstate2x-code": ("stock-derived", "merged", "nvdriver master read_prom_vbios_p0_clocks comments: +6 RATED_TDP, "
                       "+8 BOOST, +11 CUDA_MAX (merged code, no stock record; envytools and #530 name +6 / +8 otherwise)"),
    "foc-1451": ("observed", "pending", "#1451 read_prom_vbios_factory_oc: flag 1 = used; section 2 [0] factory base "
                 "(RATED_TDP), [1] factory boost (TURBO_BOOST), GPC2CLK kHz under clocksHAL 0-2; section 1 slot k = k-th "
                 "MASTER clock domain with a non-zero delta range, only the MCLK slot applied; no stock derivation"),
    "foc-reference": ("inference", "pending", "#1451 comment 7685765756: section 2 [0] - section 1 [0] equals the chip's "
                      "reference base clock (GPC2 MHz) within 1 MHz in 177 images: section 1 [0] is the GPC delta"),
    "boost": ("public layout", "n/a", "envytools power.c BOOST 0x11: header +1, row +2, sub-entry +3 x +4, rows +5; row "
              "u16 min/max MHz at +2/+4; sub-entry domain, percent, min, max"),
    "boost-1361": ("stock-derived", "pending", "#1361 report section 6 and research comment 7662889196 (GM107): word "
                   "& 0x1f = clock domain index, (word >> 5) & 0x1f = level (P-state = 0xf - level, 0x10 special)"),
    "cstep": ("public layout", "n/a", "envytools power.c CSTEP 0x10: header +1, index record +2 x +3, entry +4 x +5; "
              "entry u16 MHz at +0, valid when not zero"),
    "cstep-1361": ("stock-derived", "pending", "#1361 (GM107): index record bytes 2..3 = entry range, entry +4 = voltage "
                   "map entry; the same level / domain word as the boost table"),
    "vdt50": ("stock-derived", "pending", "#1416 read_prom_vbios_volt_pwm_v50 (_nv000251rm, format 6b5d1b1w): +4 & 0xf "
              "mode (3 = PWM), +6 & 0xffffff PWM frequency Hz, +10 / +14 & 0x1fffff min / max uV, +18 / +22 base / "
              "offset scale uV (22-bit signed); refuses min < 400000, max > 1600000, min > max, scale 0"),
    "vdev10": ("stock-derived", "pending", "#1313 parse_volt_device_at, #332 gp107_voltage.rs: version 0x1X, entry >= 24; "
               "type 0x02 = PWM, +1 rail, +2 settle us, +4 & 0xffffff PWM Hz, +8 min uV & 0xffffff with operation "
               "(>> 24) + 1, +12 max uV, bit 24 hi-offset, +16 / +20 base / scale uV"),
    "vrail": ("stock-derived", "pending", "#1313 volt_rail_header (_nv000915rm): version 0x1X / 0x2X, header >= 5, +4 = 1 "
              "split rail; entry +0 boot uV; v1 +4 / +5 / +6 VFE indices (0xff none)"),
    "vfe30": ("stock-derived", "pending", "#332 gp107_clock_vfe.rs ClockVfe::from_rom: +1 header 7, +2 variable entry 25, "
              "+3 variables, +4 equation entry 24, +5 equations, +6 polling ms; variable +0 type (0 disabled .. 6 sum), "
              "equation +0 type (1 quadratic, 2 min/max, 3 compare), +1 variable, +2 next (0xff none), +0x17 & 0xf output"),
    "vfe30-gv100": ("observed", "merged", "nvdriver master gv100_pmu_tables vfe(): the same header read on GV100 (no "
                    "version check; mapping from one board's capture)"),
    "vmap10": ("stock-derived", "merged", "reports/vbios-voltage-map-rea/parser.md: the 0x1X branch of _nv000274rm, 5-dword "
               "entries, limits & 0x1fffff, at most 0x80 entries; header +1 size, +2 entry, +3 count by envytools"),
    "psens": ("stock-derived", "pending", "#1419 (_nv013039rm, entry 1b5d, comment 7656331912): version >= 0x20, header >= 4, "
              "entry >= 13, 1..32 entries; +0 & 0xf class (1 = I2C sensor), +1 DCB I2C device index, +2 bit 0 shunts in "
              "1/256 mOhm (else mOhm), +5 / +7 / +9 shunt per channel (0 = off)"),
    "psens-config": ("public layout", "n/a", "envytools: u16 at +11 'config' of an INA3221 sensor entry"),
    "ina3221": ("stock-derived", "pending", "#1419 (_nv060134rm): DCB+0x12 I2C devices table, entry +0 type (0x4e INA3221; "
                "envytools 0x4c INA219, 0x4d INA209), +1 8-bit address, +2 bit 4 secondary port; DCB+0x04 port table "
                "header +4 / +5 & 0xf primary / secondary logical port, entry decoded as a CCB entry"),
    "vdt50-gpio": ("public layout", "n/a", "envytools nvbios.c Voltage table 0x50: byte 4 bit 0 PWM, bit 1 GPIO levels from the "
                   "header; byte 6 VID GPIO mask, +10 / +14 min / max uV, +18 & 0xffffff base uV, s16 +22 step uV; mode 0: one "
                   "entry per VID, uV = entry & 0x1fffff, VID = (u16 at +2 >> 7) & 0xff"),
    # Kepler: R470 (470.256.02 nv-kernel.o_binary) readers compared statically with the R580 readers cited above
    "r470-vmap20": ("stock-derived (R470)", "comparison", "R470 _nv000229rm = R580 _nv000274rm: the same 11 reader format "
                    "strings and the same compare constants (0x9, 0xb, 0xc, 0xe, 0x20, 0x21, 0x25, 0x80, ...)"),
    "r470-thermal": ("stock-derived (R470)", "comparison", "R470 _nv039875rm = R580 _nv059504rm: formats 1b1w, 4b; constants "
                     "0x3, 0x1f, 0xf1, 0xfe"),
    "r470-pts": ("stock-derived (R470)", "comparison", "R470 _nv000206rm = R580 _nv000248rm: formats 2b, 3b1w1d4b, 3b1w1d5b; "
                 "header compare 0xd"),
    "r470-boost": ("stock-derived (R470)", "comparison", "R470 _nv000203rm = R580 _nv000243rm (step table): formats 2b, 2b2w, "
                   "3w, 4b, 6b; constants 0x3..0x6, 0xd, 0x10, 0x11"),
    "r470-cstep": ("stock-derived (R470)", "comparison", "R470 _nv000207rm = R580 _nv000249rm (quantiser table): formats "
                   "1w2b, 1w3b; constants 0x1..0x4, 0x50, 0x8100"),
    "r470-vdt50": ("stock-derived (R470)", "comparison", "R470 _nv000210rm and R580 _nv000251rm: the same 11 formats "
                   "(6b5d1b1w, ...), version 0x50 compare, the same split of the mode field (& 0xf, >> 4 & 7); R470 "
                   "dispatches the mode through a jump table, the mode handlers are not compared"),
    "r470-pp20": ("stock-derived (R470)", "comparison", "R470 _nv009415rm and R580 _nv000255rm: the same 12 formats "
                  "(2b8d3b2w, 4b1w5b1w2b4d, ...) and the bounds 0x6, 0x15, 0x9 of the 0x2X rule; R470 has none of R580's "
                  "version-family compares (0x10, 0x20, 0x30, 0x40)"),
    "r470-none": ("inference", "n/a", "no R470 reader found with the R580 reader's format strings (power sensors: R580 "
                  "_nv013039rm formats 22b1w2b, 1b3d1w are absent from R470); the R580 rule is applied unchecked"),
    # display
    "dcb": ("stock-derived", "merged", "nvdriver master rom_dcb::parse_header and Dcb4xDeviceEntry, display_outputs::enumerate"),
    "dcb-wfd": ("stock-derived", "pending", "#1407: DCB device type 8 (WFD)"),
    "connector": ("public layout", "merged", "DCB 4.x specification, nvdriver master DcbConnectorEntry"),
    "ccb40": ("stock-derived", "pending", "#1455, reports/ccb-entry-rea/README.md (_nv021796rm): CCB version <= 0x40"),
    "ccb41": ("stock-derived", "merged", "nvdriver master DcbI2cEntry::decode_v41; #1455 confirms in stock"),
    "family": ("inference", "n/a", "chip and generation from the PCI device id by catalogue.py: pci.ids 2025.06.09 "
               "(pci-ids.ucw.cz) chip labels; generation names and PMC_BOOT_42 ids of nvdriver master chip profiles "
               "(legacy_hal_data.rs, chip_arch.rs); unknown ids stay unknown"),
    "subsystem-0x54": ("public layout", "n/a", "envytools nvbios (bios.c) reads the subsystem vendor:device at image+0x54/+0x56; "
                       "Pascal/Volta images with an NPDE of 0x14 bytes hold 0000:0000 or 'PMID' there"),
    "subsystem-npde": ("inference", "n/a", "corpus observation 2026-12-14 (no driver or public source): in images whose first "
                       "NPDE is 0x14 bytes, NPDE+0x10/+0x12 equals the IFR header dword +0x0c in every image that has "
                       "both (307 of 307 distinct files) and the listed board vendor except on reference-id boards; on Maxwell images "
                       "with such an NPDE the dword is 0 and image+0x54 is used"),
    # 0.5.0 board stream. Status "read": the stock function was read (Ghidra, read-only) for vbios-lab 0.5.0 and is
    # recorded in docs/050-board.md; there is no nvdriver record of it.
    "bit-P-board": ("stock-derived", "read", "_nv037435rm (BIT token parser, 'P' version 2 read as a dword array): "
                    "+0x14, +0x3c, +0x40, +0x48, +0x4c, +0x50, +0x70, +0x94 stored and read by one getter each; names "
                    "from the NVIDIA BIT document BIT_PERF_PTRS version 2"),
    "gpio": ("stock-derived", "merged", "_nv059910rm (read): DCB header +0x0a pointer, header '4b1w', entries at "
             "ptr + header + i x entry size, version 0x40 '1d' / 0x41 '1d1w', function 0xff skips; nvdriver master "
             "rom_dcb::DcbGpioEntry and display_outputs (GPIO walk)"),
    "gpio-spec": ("public layout", "n/a", "NVIDIA DCB 4.x specification, GPIO Assignment Table 4.1: pin 5:0, I/O type 6, "
                  "init 7, function 15:8, output HW select 23:16, input HW select 28:24, GSYNC 29, PWM 31, lock pin "
                  "35:32, off / on data / enable 36..39"),
    "gpio-names": ("public layout", "n/a", "function names: NVIDIA DCB 4.x specification function list and envytools "
                   "nvbios/bios.h enum envy_bios_gpio_tag (the two disagree on some numbers: docs/050-board.md)"),
    "gpio3x": ("public layout", "n/a", "envytools nvbios/gpio.c and nouveau nvkm/subdev/bios/gpio.c: 16-bit entries"),
    "therm-device": ("stock-derived", "read", "_nv000264rm -> _nv013051rm (0x1X): header > 3; entry <= 3 bytes '3b', "
                     "else '3b2d1w1d'; class mapped by the byte table at 0x05d693a0; byte 1 = I2C device index for "
                     "stock types 9, 0xb..0xe; stock types 6, 7, 8, 0xa, 0xf fail the parse; byte 2 unused"),
    "therm-device-envy": ("public layout", "n/a", "envytools power.c THERMAL DEVICES 0x10: class 0x01 = GPU"),
    "therm-device2": ("stock-derived", "read", "_nv013052rm (0x2X): header >= 10 '6b2w', entry >= 12 '2b1w2d'"),
    "therm-channel": ("stock-derived", "read", "_nv000263rm (0x1X): header >= 4 (< 9: no channel), header bytes 4..8, "
                      "entries '5b': class 1 only, byte 1 thermal device index, byte 2 provider index, byte 3 low "
                      "nibble <= 4 and bit 7 clear; pending #1313 reads the same entry 0 fields"),
    "therm-channel2": ("stock-derived", "read", "_nv000263rm (0x2X): header >= 9 '5b2w', entry >= 14 '2b3d', types 1..4"),
    "therm-adjust": ("stock-derived", "read", "_nv000261rm: 0x1X, header >= 4, entries '1b2w' (channel index, two words)"),
    "therm-policy": ("stock-derived", "read", "_nv000267rm -> _nv013046rm (0x10): header >= 6 (fields by size), <= 16 "
                     "entries, entry >= 0x18 ('2b3w4d' / '5d' / '8d'); class 1 used, 0 and 2 skipped; dword 8 bits "
                     "28..30 type 1..4; _nv013096rm reads bytes 12, 13 and s16 at 14..22"),
    "therm-monitor": ("stock-derived", "read", "_nv000265rm: 0x1X, header >= 4, entry >= 2, entries '2b', class < 0xc"),
    "vpol": ("stock-derived", "read", "_nv000276rm: 0x1X header >= 4 (byte 4 unused), entry >= 9 '1b2d' / '1b4d' / "
             "'1b4d1w', types 1..5; 0x2X entry >= 5 '1b1d', type map [7, 5, 8, 1] (.rodata 0x05d698b0); pending #1313 "
             "names the types"),
    "ptopo": ("stock-derived", "read", "_nv000257rm -> _nv013044rm (0x1X) / _nv013045rm (0x2X): header bytes 4 / 5 = "
              "relationship entry size / count, relationships after the channels; channel '2b4d' / '2b5d' / '2b6d', "
              "relationship '2b1d' / '2b6d1b' / '2b11d'; <= 32 of each"),
    "pleak": ("stock-derived", "read", "_nv000253rm: header >= 5 (byte 4 & 7 stored), <= 32 entries; 0x1X entry >= 0x15 "
              "'1b2w4d' / '5d' / '6d', types 1, 2, 3, 5..8, type 1 dwords 5 / 9 / 13 are IEEE-754 floats; 0x2X entry "
              ">= 0x19 '1b6d', types 1..3"),
    "dcb43": ("stock-derived", "merged", "_nv000066rm (read): version 0x43 '4b8d1b4d', header > 0x34; nvdriver master "
              "rom_dcb::parse_header"),
    "init-I": ("public layout", "n/a", "NVIDIA BIT document BIT_NVINIT_PTRS; open-gpu-kernel-modules "
               "src/common/nvswitch/kernel/inc/rom_nvswitch.h NVSWITCH_BIT_NVINIT_PTRS (16-bit fields); nouveau "
               "bios/init.c init_script: script table = 16-bit pointers up to the first 0"),
    "init-len": ("stock-derived", "read", "_nv013017rm (devinit opcode decoder): reader format per opcode from the table "
                 "at 0x05d680c0 (opcode - 0x31, default 'b') and the variable length switch; BIT 'M' strap data count as "
                 "nouveau nvbios_ramcfg_count"),
    "init-len-public": ("public layout", "n/a", "opcode 0xb3 ZM_ALTERNATING16_I2CREG = 4 + 3 x byte 3 by NVIDIA "
                        "devinit.xml and envytools nvbios.c; the stock decoder does not frame it and _nv013060rm rejects it"),
    "init-names": ("public layout", "n/a", "opcode names: NVIDIA open-gpu-doc Devinit/devinit.xml"),
}

def cite(*keys):
    """The citations of `keys` as dicts, for an output record."""
    return [{"key": k, "layer": CITES[k][0], "status": CITES[k][1], "source": CITES[k][2]} for k in keys]

def section(status, keys, **fields):
    """A decoded section: status (decoded / unsupported / absent / refused / truncated), evidence keys, fields."""
    out = {"status": status, "evidence": list(keys)}
    out.update(fields)
    return out

def unsupported(keys, reason, **fields):
    return section("unsupported", keys, reason=reason, **fields)
