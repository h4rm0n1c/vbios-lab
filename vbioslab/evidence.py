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
}

# memory configuration (0.5.0, memory.py). "unpublished": read in 580.178.04 for vbios-lab; no nvdriver record yet.
CITES.update({
    "bit-M-v1": ("stock-derived", "unpublished", "_nv037435rm 'M' version 1: formats 1w (size <= 4), 1w1b1w (5..8), 1w1b3w "
                 "(9..12), 1w1b5w (>= 13) (formats also in #1377 reports/bit-memory-display-tokens-rea/tokens.md); byte 2 "
                 "and word 3 stored in the slots of version 2's count and translation pointer, the information table "
                 "pointer cleared; names: NVIDIA BIT document BIT_MEMORY_PTRS version 1"),
    "bit-M-public": ("public layout", "n/a", "BIT 'M' version 2 +5 / +9 dwords: nouveau M0205.c / M0209.c (read when the "
                     "token is longer than 8 / 12 bytes), envytools mem.c TRAIN / TRAIN PATTERN; +0x0d: NVIDIA BIT document "
                     "memory partition information table, envytools UNK0D"),
    "mem-xlat": ("public layout", "n/a", "nouveau ramcfg.c nvbios_ramcfg_index: index = xlat[strap] (version 1 +3, "
                 "version 2 +1) when no information table entry matches; stock _nv000237rm uses the table only when the "
                 "information table read (_nv000180rm) fails, and refuses an index above the strap data count"),
    "mem-info": ("stock-derived", "unpublished", "_nv000180rm (R470 _nv000152rm: the same formats): version 0x10, header "
                 "'5b' >= 5 bytes, byte 4 & 7 selection mode (0 by strap, 4 by another rule); entry formats 1d (4), 1d1b "
                 "(5), 1d1b1w (7..11), 1d1b1w5b (12), 1d1b1w5b1w (14), 1d1b1w5b1w2d (>= 22), other sizes refused; strap = "
                 "dword bits 7:4 | byte 4 bit 4, group = bits 11:8 | byte 4 bit 6, slot = byte 4 & 0xf; type 0xf skipped; "
                 "_nv000237rm returns the group of the matched entry of the slot asked for"),
    "mem-info-public": ("public layout", "n/a", "nouveau M0203.c / M0203.h (type byte 0 & 0xf, strap byte 0 >> 4, group "
                        "byte 1 & 0xf; DDR2 0, DDR3 1, GDDR3 2, GDDR5 3, HBM2 6, GDDR5X 8, GDDR6 9, skip 0xf), envytools "
                        "nvbios.c mem_type (same names)"),
    "mem-type-stock": ("stock-derived", "unpublished", "_nv000180rm maps the type nibble to NV2080_CTRL_FB_INFO_RAM_TYPE "
                       "values (names: open-gpu-kernel-modules ctrl2080fb.h): 0 SDDR2, 1 SDDR3, 2 0x0b (no public name), 3 "
                       "GDDR5, 4 SDDR4, 5 HBM1, 6 HBM2, 7 LPDDR4, 8 GDDR5X, 9 GDDR6, 0xa GDDR6X, 0xb HBM4, 0xc HBM3, 0xd "
                       "GDDR7, 0xe invalid"),
    "mem-clock": ("stock-derived", "unpublished", "_nv000234rm with _nv013082rm (header: 0x10 sizes 8, >= 12; 0x11 sizes "
                  "16, 21, 26..27, >= 28), _nv013080rm (base entry: 0x10 sizes 5, 9, 13, > 13; 0x11 sizes 17, 19, >= 20), "
                  "_nv013081rm (strap entry: 0x10 's' byte + 8..13 bytes, >= 9; 0x11 8..11, 12, >= 52 bytes; strap index "
                  "< strap entry count); timing index = strap entry byte 1 (0x10) or byte 0 (0x11), 0xff = none; entry "
                  "clock = maximum (0x11) or maximum + signed strap byte 0 (0x10), maximum 0 = unused. R470 _nv009433rm, "
                  "_nv009434rm, _nv009435rm (the same formats except the 52-byte strap entry and the 28-byte header)"),
    "mem-clock-public": ("public layout", "n/a", "NVIDIA open-gpu-doc Memory Clock Table (version 0x11: header +1 size, +2 "
                         "base, +3 strap entry size, +4 strap count, +5 entry count; base min / max MHz bits 13:0, +9 / +13 "
                         "read/write config 0 / 1; strap entry +0 MemTweak index, +1 bit 7 alignment mode, +8 bit 7 MRS7 "
                         "GDDR5, +10 bit 6 GDDR5X internal VrefC); nouveau rammap.c (versions 0x10 / 0x11)"),
    "mem-tweak": ("stock-derived", "unpublished", "_nv000298rm (0x20: header >= 6, count byte 5, base entry 0x33 '11d1w5b', "
                  "0x40 '11d1w6b3d', 0x44 or >= 0x45 '11d1w6b4d', other sizes refused; extended entries '3d', size >= 12; "
                  "bytes 0x2f..0x33 split as the NVIDIA document) and _nv013083rm (0x10: header >= 6, count byte 2, entry "
                  "size byte 3 >= 25, '3b3w16b'). R470 _nv000248rm, _nv009436rm (the same formats)"),
    "mem-tweak-public": ("public layout", "n/a", "NVIDIA open-gpu-doc Memory Tweak Table (version 0x20: CONFIG0..5 fields, "
                         "drive strength, voltage 0..5, R2P, RDCRC, TIMING22 at 0x38); nouveau timing.c (version 0x10 "
                         "field names WR, WTR, CL, RC, RFC, RAS, RP, RCDRD, RCDWR, RRD, ODT, CWL)"),
    "mem-train": ("public layout", "n/a", "nouveau M0205.c, M0209.c, ramgk104.c gk104_ram_train_type (sub-entry by strap "
                  "index = M0209 entry; M0209 +2 & 7: 1 direct, 2 remapped through entry +3); envytools mem.c"),
    "mem-partition": ("public layout", "n/a", "envytools mem.c UNK0D header (+1 header, +2 entry size, +3 count); NVIDIA "
                      "BIT document name"),
    "mem-strap": ("public layout", "n/a", "nouveau ramcfg.c / fb base.c: the strap is register 0x101000 bits 5:2, read on "
                  "the board; the information table entry of that strap gives the type and group, the group indexes the "
                  "Memory Clock Table strap entries. A file does not hold the strap. Stock: _nv000237rm (5-bit strap)"),
    "mem-config": ("inference", "n/a", "configurations grouped by strap index; a signature hashes the strap entry and "
                   "the referenced tweak entry of every clock entry"),
    "r470-memory": ("stock-derived (R470)", "comparison", "R470 readers with the R580 formats: _nv000152rm (information "
                    "table), _nv009433rm / _nv009434rm / _nv009435rm (Memory Clock Table), _nv000248rm / _nv009436rm "
                    "(Memory Tweak Table)"),
})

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
