"""Evidence layers and citations. Every decoded section names one or more keys of CITES.

Layers: "observed" (bytes of the file), "public layout" (NVIDIA documents, envytools, Nouveau),
"stock-derived" (a layout rule derived from a driver binary in nvdriver work; cited, not included),
"inference" (our conclusion).

Status words (the second field of each entry):
  merged      a stock-derived rule that is in nvdriver master;
  pending     a stock-derived rule in an open nvdriver pull request, not merged;
  n/a         no nvdriver status applies (public layout, observation or inference);
  read        a stock function read (Ghidra, read-only) for this vbios-lab release; no nvdriver record of it;
  reader      an R470 reader read statically for this release (layer "stock-derived (R470)");
  comparison  an R470 reader compared with the R580 reader the decoder follows (same formats and constants);
  contested   sources disagree; the text lists them.
"""
NV = "https://github.com/nvdriver/nvdriver"
CITES = {
    # containers
    "chain": ("stock-derived", "merged", "nvdriver master rom_validate::npde, rom_descriptors::parse_owned_gv100 (_nv060125rm); "
              "NPDE at the 16-byte aligned absolute position, 16-bit length, short-NPDE rule; lessons of #1470"),
    "chain-end": ("stock-derived", "pending", "#1468: the image extent is the end of the last image of the chain (NPDE length)"),
    "ifr": ("stock-derived", "merged", "_nv059939rm IFR (NVGI) decode in nvdriver master rom_prom/rom_descriptors; "
            "one decode for both sources in pending #1479"),
    "expansion": ("stock-derived", "merged", "OBJVBIOS +0x1250 = NPDE-corrected length of the first code-type-0 image "
                  "(_nv060125rm applies the NPDE override through _nv000307rm; _nv059933rm stores it), +0x124c = "
                  "offset of the code-type 0xe0 image less that legacy length (_nv059989rm); getters _nv060038rm / "
                  "_nv060069rm add +0x124c when stored > +0x1250; nvdriver master gr_level.rs vbios_expansion, "
                  "rom_tail.rs"),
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
    "bit-C-napll": ("stock-derived", "read", "_nv037435rm stores the word at +14 of a 16-byte 'C' version 1 token at OBJVBIOS+0x370 "
                    "(0x63d2427; format 2d4w). Its only getter _nv060051rm feeds _nv000300rm, which reads a clock domain (byte 0 & "
                    "0x1f) and frequencies in MHz per entry, so it is a clock table and not the DAC/CRTC FIFO table that NVIDIA's "
                    "public list puts at +14. The name noise-aware PLL table is inference: the public list has it next, and no "
                    "other clock table is left. In the 1,211 images of the 0.9.7 index the pointer is set in 511 and always leads "
                    "to version 0x10 or 0x20, header 11, entries of 7 or 9 bytes, 3 or 4 of them"),
    "pll-info": ("stock-derived", "read", "R580 _nv000280rm: version 0x40, header >= 5 bytes, entry >= 9 (1b1w1d1w; from 11 1b1w1d2w; from 16 "
                 "1b1w1d2w1b2w; this decoder needs 11), record size = header byte 4, >= 14 (4w6b; from 16 4w6b1w). Entry: PLL id, record pointer, the PLL's first "
                 "register (named from the value 0x137000 of the GPC PLL), highest and lowest reference clock, record count, two switch points. "
                 "The records follow each other. Checked with the limits that _nv019859rm used in 1,200 offline runs for a GM107: all 20 equal"),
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
    "bit-P-ext": ("stock-derived", "read", "_nv037435rm: 'P' version 2 +0x54, +0x58, +0x5c, +0x60, +0x64 stored and read by one "
                  "getter each (_nv060085rm for +0x54, _nv059988rm for +0x60, _nv059993rm for +0x64); names from envytools "
                  "power.c (PSTATE MEMORY CLK FREQ, FAN, FAN_MGMT, DI/DT, FAN TEST)"),
    "bit-V": ("stock-derived", "read", "_nv037435rm reads '3w' (version 1) or '3d' (version 2) into OBJVBIOS+0x308, +0x30c, +0x3a0; "
              "names from the NVIDIA BIT document BIT_VIRTUAL_PTRS"),
    "bit-d": ("public layout", "n/a", "NVIDIA BIT document BIT_DP_PTRS and nouveau nvkm/subdev/bios/dp.c: version 1, one 16-bit pointer"),
    "mclk-strap": ("stock-derived", "read", "_nv013090rm: version 0x10, header >= 6, '6b'; _nv013033rm: entry = '1w' selector and "
                   "kind (byte 1 & 0xf, only 3 used), then one word for each strap at entry + (strap + 1) x value size, & 0x3fff = MHz; the strap index is that of "
                   "_nv000237rm (virtual strap field 5 through the BIT M translation table)"),
    "fan-cooler": ("stock-derived", "read", "_nv013029rm: header >= 4, entry >= 0x16 '2b5d' / >= 0x1a '2b6d', types 1 and 2; bytes 2, 3 "
                   "and 23 divided by 100; bytes 4 and 10 through the GPIO function table _nv059995rm, 0xff = none; "
                   "+11 24 bits, +14, +16, +20 words; type 2 also +18 and byte 22"),
    "fan-policy": ("stock-derived", "read", "_nv013030rm: header >= 4, entry >= 0x21 '3b1w7d' / 0x35 '3b1w12d' / 0x36 '3b1w12d1b', type 1; "
                   "word 3 is the sampling period in ms in nvdriver master gv100_pmu_tables.rs; bytes 17..19 divided by 100; words at 21, 25, 29 multiplied by 8 (1/32 to 1/256 degC); bit 0 of byte 1 stored inverted"),
    "fan-public": ("public layout", "n/a", "names: envytools power.c envy_bios_parse_power_fan / _fan_mgmt and nouveau bios/fan.c; tach and "
                   "PWM function, RPM limits, hold time, cooler and channel index as in nvdriver master gv100_pmu_tables (GV100)"),
    "fan-test": ("stock-derived", "read", "_nv000201rm: version 0x1X, header > 3, entry > 4 '1b1d', type 1; _nv013324rm: byte 1 index (0xff none), "
                 "byte 2 at most 100, word 3 not 0 (unit not known)"),
    "fan-policy-use": ("stock-derived", "read", "fan control of the PMU firmware, read for GM107 (0x4ee7), GM200 (0x5a86), GP100 (0x5996), GP102 (0x75ea) and GV100 (0x6f98): "
                       "two temperature filters, curve, fan stop. GM107 has no fan stop. Flags bit 0 clear = duty, set = speed. mW: an inference, compared with a power channel"),
    "fan-cooler-use": ("stock-derived", "read", "PMU firmware of GM200 and GP102: tach formula, speed loop (type 2), fan at maximum after a thermal event; driver check _nv027031rm: "
                       "pwm_scale must be 1.0 and pwm_offset 0. The names of these two are an inference"),
    "therm-policy-use": ("stock-derived", "read", "thresholds and steps: driver _nv059162rm and the same function in the PMU firmware of GM200 (0x6c74), GP100 (0x6b93), GP102 (0x8ab0) "
                         "and GV100 (0x8452). Order of the thresholds: _nv059176rm. Type 4: GP102 0x8b12, mode table _nv058837rm, header bytes 0x1f and 0x20 of the power policy table. "
                         "power_step_mw: the unit is an inference (5,000 or 2,500 on all boards)"),
    "therm-policy-roles": ("inference", "n/a", "acoustic_policy_index and slowdown_policy_index: from the order of the capability bits in the reply that _nv059131rm writes. "
                           "platform_request_policy_index (_nv058140rm) and memory_policy_index (_nv059214rm) are read in the driver"),
    "didt": ("stock-derived", "read", "_nv000194rm: below version 0x20 bytes 2 and 3 are at most 5, always '5d5d' at the header end; "
             "0x20: entry 9 '1b2d', at most 32, type 0 left out. _nv033628rm (GM107) writes one control word and then all data "
             "words for each of five units; the same 30 writes in this order with these values are in the start of our GTX 750 Ti"),
    "napll": ("stock-derived", "read", "_nv000300rm / _nv013085rm: '7b1w2b', header >= 11; 0x10 entry >= 7 '1b2w2b': domain & 0x1f (0x10 = "
              "none), words 1 and 3 multiplied by 1000 to kHz; an entry is kept only when _nv000177rm gives the domain the "
              "internal id 0xd (GPC2CLK: domain 0 on GM107); 0x20 entry >= 9 '1b2d': PLL id (through _nv000176rm), then the two words that "
              "GM200 (_nv020150rm) copies into its PLL object, used by _nv020450rm as (offset + slope * mV) / 10000 (1,200 offline "
              "runs equal to separate code); above 0x20 a third layout"),
    "vstrap": ("stock-derived", "read", "_nv000354rm: 3-byte headers (version, entry size, count); field '1b1w': id, bits 4:0 / 9:5 low / "
               "high bit, 15:10 register entry; register '1b3d' read by _nv000919rm: bits 7:5 kind, 4:3 width. Field 0 "
               "returns 13500000, 14318180 or 27000000; _nv000237rm translates field 5 to the memory strap"),
    "dp-info": ("stock-derived", "read", "_nv049179rm: '9b', called only by _nv021843rm, which takes versions 0x40..0x42 only; output entries "
                "'1w' -> '1d1b6w2b'; levels behind them, "
                "row = byte 7 x output byte 17 + index, '4b' or for 0x42 '3b'"),
    "dp-public": ("public layout", "n/a", "names: nouveau nvkm/subdev/bios/dp.c (type, mask, flags, scripts, link compare, pc / dc / pe / tx_pu)"),
    "bit-P-names": ("public layout", "n/a", "names that envytools nvbios prints for BIT 'P' version 2 pointers"),
    "bit-i": ("public layout", "n/a", "envytools envy_bios_parse_bit_i; SKU at +0x30 as nvdriver master chip_sku_from_bit_i"),
    # tables
    "pstate40": ("stock-derived", "merged", "#1314, nvdriver master nvml_ctrl prom_pstate40_p0_mclk_khz: P-state Table 4.0, "
                 "P0 = id 0x0f, clock domain 3 low 14 bits = memory clock MHz on GM10x"),
    "perf40": ("public layout", "contested", "P-state table 0x40. pcie_speed_code / pcie_speed_gt_s: entry byte +0x0b & 3 as "
              "Nouveau nvkm/subdev/bios/perf.c nvbios_perfEp reads it (0 -> 5.0, 1/3 -> 2.5, 2 -> 8.0 GT/s). envytools "
              "nvbios.c reads the same byte differently (bit 0 -> 2.5, else bit 5 -> 5.0, else 8.0); where the two differ "
              "the row also has pcie_speed_envytools_gt_s. It is a table value, not the link capability of the board (some "
              "Fermi images hold code 2). clock_frequencies_mhz: sub-entry first u16 & 0x3fff (nvbios_perfSp, x 1000 kHz); "
              "Nouveau reads only the sub-entries in the chip's clock domain list and ignores the header presence mask "
              "(envytools marks those sub-entries disabled); envytools labels Pascal sub-entry 8 PCIe. Id 0xff entries "
              "are unused (clk/base.c nvkm_pstate_new): the fields are null"),
    "nvgpu-names": ("public source", "read", "field names from NVIDIA's nvgpu (L4T r28.5, include/nvgpu/bios.h): vbios_clock*_table_1x_*, vbios_pstate_*_5x, "
                    "vbios_memory_clock_header_1x, VBIOS_VFE_3X_EQU_ENTRY_*, vbios_voltage_policy_table_1x_*"),
    "vin10": ("stock-derived", "read", "_nv000181rm: header '5b1d', entry '3b' or '4b'; type 0 scale: intercept bits 27:18 x 1000 + bits 17:14 x 100 uV, slope "
              "bits 13:10 x 1000 + bits 9:0 uV for each code; type 1: signed gain bits 6:0, offset bits 11:7; sensor numbers from its map (version row 0). Names and "
              "units: nvgpu bios.h vin_descriptor_*_10, clk_vin.c. A card replaces the scale with its fuses"),
    "fct10": ("stock-derived", "read", "_nv000184rm: header '4b1w', entry '2b2w5d' to '2b2w9d' by size; type bits 3:0, only type 1 is used. Names and units: nvgpu "
              "bios.h vbios_fct_1x_entry, clk_freq_controller.c"),
    "bit-P-lpwr": ("stock-derived", "read", "BIT 'P' version 2 +0x74, +0x78, +0x7c, +0x80, +0x84, +0x8c: one getter for each (_nv000222rm, _nv000175rm, "
                   "_nv000174rm, _nv000220rm, _nv000224rm, _nv000216rm read the tables)"),
    "lpwr-index": ("stock-derived", "read", "_nv000222rm: header '4b1w', at most 5 rows; bytes 0 to 4 are row numbers. Names: nvgpu nvgpu_bios_lpwr_idx_table_1x_*"),
    "lpwr-pcie": ("stock-derived", "read", "_nv000175rm: entry '3d'. Bits 1 and 2 clear: stock switches L0s and L1 off in register 0x88150 (bits 7, 8); bit 8 and dword 1: "
                  "latency values for register 0x88a10 (PCI Express LTR format); dword 2: link width code and three fields of register 0x8b900, which has no public name"),
    "lpwr-pcie-host": ("stock-derived", "read", "_nv000174rm: entry '2w4b1d' or '2w4b1d1b'; _nv017669rm sends the rows to the PMU. Inference: words 0 and 1 are the PCI "
                       "device and vendor of a host bridge (8086:5904, 8086:590c, 8086:5af0 are Intel host bridges), bytes 4 to 7 lane presets and hints"),
    "lpwr-gr": ("stock-derived", "read", "_nv000220rm: header word +5 x 10 = idle time in us (_nv042846rm turns it into clock cycles); bit 0 clear: the row is not used. "
                "Names of bits 0 and 4: nvgpu NV_VBIOS_LPWR_GR_FEATURE_MASK_*"),
    "lpwr-ms": ("stock-derived", "read", "_nv000224rm: as lpwr-gr; entry '1d2w' and more. Names of bits 0, 2, 3, 5 and of the two currents: nvgpu NV_VBIOS_LPWR_MS_*"),
    "lpwr-gc6": ("stock-derived", "read", "_nv000216rm: bits 0 to 5 of the entry. Name of the table: nvgpu gc6_idx; bit 0 = on is an inference from the other tables"),
    "fll10": ("public layout", "contested", "FLL (NAFLL) table, BIT 'C' v2 dword at +0x10, version 0x10, 6-byte header, "
              "15-byte entries: nvgpu (github.com/OE4T/linux-tegra-4.9 commit 30a11c940a50, "
              "nvidia/nvgpu/drivers/gpu/nvgpu/include/nvgpu/bios.h fll_descriptor_header_10 / fll_descriptor_entry_10 / "
              "NV_FLL_DESC_*, FLL_TABLE; clk/clk_fll.c devinit_get_fll_device_table; clk/clk.h clock-domain mask 0x1f). "
              "nvgpu reads bytes +7..+8 as one u16 fll_params; the reader in nvdriver PR #332 (gp107_clock_fll.rs, "
              "Michael S. Tsirkin, not merged) refuses an entry whose byte +8 is not 0. No stock reader was read; the "
              "meaning of fll_params bits 6..15 is not established"),
    "pstate40-kepler": ("public layout", "n/a", "envytools nvbios.c P-state 4.0: for chipsets 0xe4..0x12f (GK104 to GM20x) "
                        "clock entry 3 is memclk, MHz in bits 0..13; the R470 reader is not identified"),
    "pstate40-gm20x": ("stock-derived", "pending", "#1406: the same domain 3 rule on GM20x"),
    "vpstate10": ("stock-derived", "merged", "nvdriver master nvml_ctrl prom_vpstate_v10_boost_khz, reports/vpstate10-rea/"
                  "byte16-to-0x400.md: header byte 16 selects vP-state 0x400, byte 17 slot 0x10; key 0 = row 0"),
    "vpstate10-row": ("stock-derived", "pending", "#1366: a non-zero byte 16 as a zero-based row index"),
    "vmap20": ("stock-derived", "merged", "#1374, nvdriver master vbios_voltage_map.rs (_nv000274rm)"),
    "vmap20-eval": ("stock-derived", "pending", "#1444, reports/vbios-voltage-map-rea/evaluation.md; caller-supplied inputs only"),
    "thermal": ("stock-derived", "merged", "#1375, nvdriver master thermal_vbios_table.rs (_nv059504rm)"),
    "pp3x": ("stock-derived", "pending", "#1413: Power Policy 3.x, header +0x0a TGP index, entry +2/+6/+10 min/rated/max. Class (stock "
             "_nv013040rm): entry byte 0x42 << 4 | byte 0 & 0xf, byte 0x42 only in entries of 0x43 bytes and more; 0 and 7 are "
             "skipped, and a class other than 1..6, 8..10, 0x10..0x13 rejects the table. Stock run offline on 7 Pascal images, "
             "control 0x2080a618: the same policies and limits"),
    "pp20": ("stock-derived", "pending", "research record on #1413 (comment 7681902037): Power Policy 0x2X, header +0x09 index, "
             "entry +2/+6/+0x0a; header < 7 or entry < 22 or class 10..15 rejects the table. Stock run offline with 49 different "
             "VBIOS images of GM107 boards, control 0x2080a61c: the same minimum, default and maximum for the 28 boards with an index; "
             "for the 21 notebook boards with index 0xff the driver has no power limit (status 0x56)"),
    "pp-unit": ("inference", "n/a", "limits in mW (no scaling in stock; envytools prints mW). Entry bit 4 = 0: _nv053486rm gives the MXM power value x 10 "
                "only to a policy with unit 0, so 0 is mW; 1 = mA is an inference from the values and from the current sensors behind those channels"),
    "pp-names": ("public source", "n/a", "NVIDIA nvgpu l4t-r28.5 (OE4T/linux-nvgpu 99947ce7) include/nvgpu/bios.h pwr_policy_3x_header_struct and "
                 "pwr_policy_3x_entry_struct, pmgr/pwrpolicy.c, gpmuifpmgr.h; stock _nv013040rm reads the same bytes at the same offsets and stores them "
                 "in the same order (policy_idxs, ext_limits, integral, filter). 0x2X sampling fields: nv_pmu_pmgr_pwr_channel_header, filled by _nv053368rm"),
    "pp-use": ("stock-derived", "read", "channel: _nv051516rm wants an entry of the power channels; class 1 bytes 14, 15: _nv015817rm takes each as a row of the "
               "relationship table and wants the policy of that row to have the same unit; classes 4 and 8: first and last row (_nv015687rm, _nv053497rm); "
               "class 2 byte 19: _nv053519rm wants an entry of the power leakage table; relationship byte 1: a policy (_nv051515rm), type 2 byte 3: a GPIO "
               "function with a PWM source (_nv051580rm), frequency in Hz (_nv051645rm); class 1 step_limits: refused unless each is <= the one before (_nv053518rm)"),
    "pp-added": ("stock-derived", "read", "_nv051720rm: board G411-0000, G411-0020 or G413-0000 with a BIT 'i' build number below 0x13ce95c: stock copies the "
                 "power target policy to the index after the last one and makes the copy the power target. Stock run offline on a GTX 1080 with build 0x13bf6b1: policy 15 is there"),
    "pp-scale": ("inference", "n/a", "4096 = 1.0 for weights, ratios and the class 3 scale: 3,308 of 4,346 weights in the collection are 4096, the others 0.6 to 3.0; class 1 "
                 "static_power (power that belongs to neither child policy) and the two rails of class 10: from the values, no consumer read"),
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
    "clock-ranges40": ("stock-derived", "read", "R580 _nv050460rm / _nv050458rm: BOOST row, clock step index and BOOST part 4 of a level; "
                       "_nv051079rm / _nv050414rm: only the virtual P-state of selector 0x10 goes up to a clock step; _nv013033rm: memory clock "
                       "of the strap. Stock run offline with 44 different VBIOS images of GM107 boards: controls 0x2080a06b (minimum and "
                       "maximum of each P-state) and 0x2080a026 (keys 0x200, 0x400, 0x800) give the same MHz. Kepler, GM108 and GM20x: "
                       "the same tables, not run"),
    "clock-offsets40": ("stock-derived", "read", "R580 _nv051011rm (GPC2CLK: the pair of the clock step index record, else the minimum clock of the P-state), "
                        "_nv050693rm (P0 of two board numbers below a build number; notebook boards), _nv015365rm (MCLK: the pair of the P-state "
                        "entry, else the clock itself and the distance to the next lower one). Stock run offline with 44 different VBIOS images of "
                        "GM107 boards: control 0x2080a06b gives the same offsets; the notebook rule: 4 of them again with the notebook flag of the "
                        "card set. Kepler, GM108 and GM20x: the same tables, not run"),
    "cstep-offset": ("stock-derived", "read", "R580 _nv000250rm: header +6 bit 0 and index records of 8 bytes or more '1w2b2w': signed MHz, "
                     "lowest and highest offset"),
    "clock-ranges50": ("stock-derived", "read", "R580 _nv013088rm, _nv000258rm (minimum and maximum of a row), _nv050866rm, _nv012441rm, _nv012460rm "
                       "(P0 maxima of 0x2080a0a8 with the factory delta), _nv019999rm (GP102 boards with the lower SYS2CLK program): "
                       "stock run offline for GP104 and GP102 gives the same MHz. GP100 and GV100: the table alone, not run"),
    "vdt50-settle": ("stock-derived", "read", "_nv000251rm: header >= 0x1d reads word +0x1b, shorter headers use byte 5 * 64; _nv060677rm (0x6b4254e) "
                     "passes the value * 1000 to the OBJTMR delay (_nv059553rm) after it sets the PWM; mode 3 steps the duty by byte 21 (0 = 1)"),
    "vdt50": ("stock-derived", "pending", "#1416 read_prom_vbios_volt_pwm_v50 (_nv000251rm, format 6b5d1b1w): +4 & 0xf "
              "mode (3 = PWM), +6 & 0xffffff PWM frequency Hz, +10 / +14 & 0x1fffff min / max uV, +18 / +22 base / "
              "offset scale uV (22-bit signed); refuses min < 400000, max > 1600000, min > max, scale 0"),
    "vdev10": ("stock-derived", "pending", "#1313 parse_volt_device_at, #332 gp107_voltage.rs: version 0x1X, entry >= 24; "
               "type 0x02 = PWM, +1 rail, +2 settle us, +4 & 0xffffff PWM Hz, +8 min uV & 0xffffff with operation "
               "(>> 24) + 1, +12 max uV, bit 24 hi-offset, +16 / +20 base / scale uV. Type 0x01 (_nv000275rm): byte +4 mask of the "
               "voltage select pins, +5 pins that are always set, code = (uV - base) / step; pins are DCB functions 04 05 06 1a 73..76 on "
               "rail 0 and bb..c2 on rail 1 (.data table of _nv059995rm)"),
    "vrail": ("stock-derived", "pending", "#1313 volt_rail_header (_nv000915rm): version 0x1X / 0x2X, header >= 5, +4 = 1 "
              "split rail; entry +0 boot uV; v1 +4 / +5 / +6 VFE indices (0xff none)"),
    "vrail-names": ("public source", "n/a", "NVIDIA nvgpu l4t-r28.5 (OE4T/linux-nvgpu 99947ce7) include/nvgpu/bios.h vbios_voltage_rail_table_1x_entry: bytes 4 to 10. Stock _nv000915rm "
                    "reads '1d3b' to '1d10b' by the entry size and stores 4, 5, 6, 8, 9 and 10 as equation indexes (0xff = none), 7 as a byte; 11 and 12 as bytes without a public name"),
    "vdev10-names": ("public source", "n/a", "NVIDIA nvgpu l4t-r28.5 (OE4T/linux-nvgpu 99947ce7) include/nvgpu/bios.h: byte 7 external device index, byte 19 voltage steps; 255 and 1 in "
                     "every entry of the collection"),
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
    "psens-names": ("public source", "n/a", "NVIDIA nvgpu l4t-r28.5 (OE4T/linux-nvgpu 99947ce7) include/nvgpu/bios.h pwr_sensors_2x_header and pwr_sensors_2x_entry, pmgr/pwrdev.c: "
                    "script pointer, and of an INA3221 the Mask/Enable register, the GPIO function and the correction of the current; stock's reply of control 0x2080a610 has "
                    "the same words (slope 0 becomes 1.0)"),
    "psens-class": ("stock-derived", "read", "R580 _nv013043rm switches on entry byte 0 & 0xf (0x6408f06): 0 = skipped, 1 = I2C "
                    "sensor (0x6409160), 2 = sensor type from byte +1 & 0xf (0x64093f8), 3 = own layout (0x6409280). Class 1 "
                    "switches again on the I2C device type: INA3221 has three shunt words (0x64091f9), INA219 one (0x640a3b0). "
                    "Shunt, config and device names hold for class 1 only"),
    "psens-counter": ("stock-derived", "read", "R580 _nv013043rm, class 2: +1 type index (bits 3:0, by a table) and instance (7:4), +2 bit 0 the "
                      "value is a current, +5 window, +9 bits 7:4 mode, +11 / +12 entry of the Power Leakage table for leakage / scale, dwords +13 / +17 "
                      "for types 7 and 8. The Therm HAL writes them (slot 392)"),
    "power-sensing": ("stock-derived", "read", "R580 _nv013043rm: class 1 = I2C sensor chip, class 2 = counter in the GPU. The answer is what the VBIOS lists"),
    "board-power": ("stock-derived", "read", "PMU firmware of 580.178.04, run offline: sensor rows and sums GM107 0x13b67, GM20x 0x17b88 and 0x17eda, GP100 0x128e1, "
                    "GP102 to GP108 0x1c6fb, GV100 0x18c54; estimates GM107 0x13b87, GP102 to GP108 0x1caaa (fixed) and 0x1caf0 (P-states)"),
    "board-power-shown": ("stock-derived", "read", "libnvidia-ml.so.580.178.04 0xfda90 (nvmlDeviceGetPowerUsage): not supported when control 0x2080a618 has version >= 0x30 "
                          "and byte 0x35 set, then when control 0x2080a612 has byte 0 != 1 or channel 0xff at 0x10. Byte 0x35 is Power Policy header byte 0x25 bit 0 "
                          "(_nv013040rm, _nv051701rm); _nv051722rm sets it for the GP107 boards G210-0000/0001 and G212-0500..0502 below a build number"),
    "power-counter": ("stock-derived", "read", "configuration _nv059271rm (GM10x), _nv059272rm (GM20x), _nv059273rm (GP10x); scale _nv015562rm and the "
                      "PMU firmware, run offline; compared with a GTX 750 Ti (docs/power-counter.md)"),
    "psens-config": ("public layout", "n/a", "envytools: u16 at +11 'config' of an INA3221 sensor entry; nouveau "
                     "nvkm/subdev/bios/iccsense.c: the config word follows the shunt words, so +7 for an INA219"),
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
                   "dispatches the mode through a jump table; the mode handlers are read in 0.5.0 (r470-vdt50-modes)"),
    "r470-pp20": ("stock-derived (R470)", "comparison", "R470 _nv009415rm and R580 _nv000255rm: the same 12 formats "
                  "(2b8d3b2w, 4b1w5b1w2b4d, ...) and the bounds 0x6, 0x15, 0x9 of the 0x2X rule; R470 has none of R580's "
                  "version-family compares (0x10, 0x20, 0x30, 0x40)"),
    "r470-none": ("inference", "n/a", "no R470 reader found with the R580 reader's format strings (power sensors: R580 "
                  "_nv013039rm formats 22b1w2b, 1b3d1w are absent from R470); the R580 rule is applied unchecked. 0.5.0: "
                  "the R470 readers of versions 0x1X and 0x2X were found by call graph (r470-psens10, r470-psens20); "
                  "this key remains for other versions"),
    # 0.5.0 clocks stream: Clock Programming, Clocks table entries, VFE, vP-state selectors (R580 580.178.04 readers)
    "clkprog10": ("stock-derived", "read", "R580 _nv000187rm reads 'C' v2 +0x0c version 0x10 with _nv013018rm or _nv013019rm "
                  "(chosen by a runtime flag, not derived) and 0x35 with _nv013019rm: header 8b (10b when header >= 10): "
                  "+1 header >= 8, +2 entry >= 5 (>= 13: format 1b1w2b2d), +3 count, +4 slave entry >= 3, +5 slave count, "
                  "+6 V/F entry >= 1 (018: >= 2), +7 V/F count < 4, +8 / +9 secondary V/F size / count (019, size >= 2); "
                  "entry stride entry + slaves x size + V/F count x (V/F size + secondary); +0 & 0xf type (0, 1 masters, "
                  "2 slave, 0xf skipped by 019, other types return 0x40), (+0 >> 4) & 7 source 0 / 1 / 2 (3..7 return "
                  "0x40 in both readers; 019 with V/F count > 1 returns at the first master), bit 7 kept for "
                  "masters, u16 +1 kept, PLL source keeps +3 / +4, source 2 keeps the dwords +5 / +9 when entry >= 13; "
                  "slave entry 1b1w: type 1 u16 & 0x3fff, type 0 low byte; V/F entry byte 0, byte 1 kept for source 2 (019)"),
    "clkprog-530": ("stock-derived", "pending", "#530 / #332 gp107_clock_programs.rs: type names MASTER_RATIO / MASTER_TABLE "
                    "/ SLAVE, source 0 PLL and 2 FLL, +4 V/F step MHz (PLL), V/F byte 0 = VFE equation index (0xff none); "
                    "#1316 reads type 0 slave ratios as percent of the master (XBAR 95, NVD 90, SYS 93 on GV100)"),
    "clkprog-1483": ("stock-derived", "pending", "#1483 gp107_clock_programs.rs (95be503e5, _nv013019rm, _nv020765rm): FLL "
                     "masters carry two dwords at +5 / +9 that stock keeps; #530 requires zeros there"),
    "clkdom-stock": ("stock-derived", "read", "R580 _nv000192rm: Clocks table 0x10 -> _nv013024rm (0x35 _nv013025rm, 0x40 / "
                     "0x50 others); header 5b1w, entry >= 9 (1b1w1d1w), < 0x20 entries, clocksHAL < 10 indexes the HAL "
                     "table _nv059905rm (0x184-byte rows: per slot internal id, +4 noise-aware); id -> API mask by "
                     "_nv021164rm; FIXED keeps u16 +3; MASTER / SLAVE keep +7 & 0xf, and +7 >> 4 and +8 bit 0 on "
                     "noise-aware slots only; SLAVE +3 & 0xf = 0xf rejected; another usage stops the read"),
    "clkdom-names": ("observed", "merged", "names of the RM API clock masks as nvdriver master uses them (rmapi/gpu.rs, "
                     "ctrl_ext2.rs: GPCCLK 0x1 ... PCIEGENCLK 0x200000); masks without a name there stay hex"),
    "vfe3x": ("stock-derived", "read", "R580 _nv000273rm: 'P'+0x20 version & 0xf0 == 0x30 -> _nv013056rm; header 7b / 9b / "
              "11b / 12b1w by size (+9 bit 0 wide indices, +10 equation count high byte, +11 value entry size, u16 +12 "
              "value count); variables _nv013100rm (entry 0x11 1b4d, 0x19..0x1c 1b6d, >= 0x1d 1b7d; types 0..12); "
              "equations 3b5d / 3b5d1b / 3b5d2b (types 0..7; 0, 4 and 5 skipped; output type +0x17 & 0xf checked for "
              "every entry before the type dispatch, 5 and 15 rejected; type 7 value count +0x0b bits 16..19: 1..3 "
              "select 3 / 6 / 10 coefficients, other counts are not rejected); value table 1b1d after the equations "
              "(type 1 u32, 2 u8, 3 u16)"),
    "vfe-names": ("inference", "n/a", "equation type 0 labelled 'skipped': stock _nv013056rm skips types 0, 4 and 5; "
                  "no source names type 0"),
    "vfe-530": ("stock-derived", "pending", "#530 / #332 gp107_clock_vfe.rs: names of variable types 1..6 (frequency, "
                "voltage, temperature, fuse, product, sum) and equation types 1..3 (quadratic, min/max, compare); "
                "temperature +9 channel, +10 / +11 hysteresis; fuse +9 / +10 field ids, +12 flags, +13 default, "
                "+17 / +21 scale and offset"),
    "vfe-f32": ("inference", "n/a", "VFE output ranges, quadratic coefficients and compare criteria read as IEEE-754 "
                "single: stock copies the dwords raw; corpus 2026-12-14: 113,330 of 113,330 range dwords are finite "
                "singles, unbounded ranges are -/+FLT_MAX, temperature 0..105, voltage 450000..1175000; fuse scale is "
                "not a single (0x1000 / 0x32000, the stock defaults)"),
    "vpstate10-slots": ("stock-derived", "read", "R580 _nv000272rm (vP-state 1.0): header byte -> vP-state slot (6..14 -> "
                        "0..8, 15 -> 0x11, 16 -> 0x12, 17 -> 0x10, 18..23 -> 9, 10, 0xb, 0xc, 0xd, 0x13); reads 16b "
                        "(header 0x10, 0x11), 18b (0x12, 0x13), 20b..23b (0x14..0x17), 24b; bytes not read: 16 = byte 15 "
                        "and 17 = byte 6 (header < 0x12), 18, 19, 21..23 = 0xff, 20 = 0 (as R470 _nv000226rm); 0 rows: "
                        "nothing read; slot -> API key by _nv058431rm (0x10 -> 0x800, 0x12 -> 0x400, ...; no key for "
                        "slots 0xb, 0xe, 0xf); entry 1b2w, domain values u16 MHz"),
    "vpstate10-public": ("public layout", "n/a", "NVIDIA open-gpu-doc virtual-P-state-table (commit 9fdf5c4): header +17 "
                         "'Index of Rated TDP vP-state (Base Clock)', entry +0 P-state (0xff skip), +1..+4 reserved, "
                         "domain frequency u16 MHz, 0 = no limit; GF11X..GM20X"),
    "vpstate20-slots": ("stock-derived", "read", "R580 _nv000271rm: vP-state 0x20 -> _nv013055rm (0x21 -> _nv013054rm, not "
                        "read): header >= 11; bytes 6..10 -> slots 0x11, 0x12, 0x10, 0xe, 0xf; 11 -> 0x13 (header > 11); "
                        "12..15 -> 5, 6, 0xc, 0xd (> 15); 16, 17 -> 0x14, 0x15 (> 17); 18 -> 0x16 (> 18); 19, 20 -> 0x17, "
                        "0x18 (> 20); 21, 22 -> 0x19, 0x1a (> 22); value = row index; row valid at levels 1..15"),
    "vpstate-ratedtdp": ("inference", "contested", "which 2.0 header byte is the rated TDP (base clock): stock puts byte 8 "
                         "in slot 0x10 (API key 0x800), the slot 1.0 fills from byte 17, which the public document and "
                         "envytools name Rated TDP; envytools names 2.0 +8 rated tdp and +6 boost; nvdriver master "
                         "comments name +6 RATED_TDP and +8 BOOST; corpus: the two rows are equal in 354 of 356 2.0 "
                         "tables, and in the other 2 (mobile GP104, GP107) the byte 6 row is the lower clock"),
    "vpstate-slot-names": ("public layout", "n/a", "envytools nvbios/power.c (f102b82) lines 902-933 (1.0 +6 d2 .. +0x16 "
                           "unk16) and 950-956 (2.0 +6 boost, +7 turbo boost, +8 rated tdp, +0xc vrhot, +0xd max batt, "
                           "+0xe / +0xf unk); checked against the stock slots: each name falls on the same slot in "
                           "both versions"),
    "pstate50-pcie": ("stock-derived", "pending", "#530 gp107_clock_pstate.rs: the last GP107 clock entry (PCIEGENCLK slot "
                      "of HAL 2) holds a PCIe rate code instead of MHz"),
    # Kepler 0.5.0: R470 readers reached from the R470 BIT parser _nv027646rm (the 'P' v2 dwords are stored in the VBIOS
    # object; one getter per pointer) through the getter slots and their callers; read statically, not compared with R580
    "r580-pstate40": ("stock-derived", "read", "P-state 4.0 domain identity, static reading of 580.178.04 nv-kernel object: "
                      "selector table at 0x05d68be0 (blocks type 1/3/4, stride 0xc4, 12-byte entries: key byte, id byte, "
                      "u16 zero, public mask, extra), _nv000177rm at 0x063eedb0 (direct slot index by key, stored key byte "
                      "must equal key, types 1/3/4 only, id/mask zero refused, status 0x1f), _nv000301rm at 0x063ef030 "
                      "(version 0x40, header >= 0x1b, order dwords at header 0x13..0x1a), _nv000185rm at 0x063f2640 (walks "
                      "min(clock count, 12/9/8) order nibbles, one object per resolved lookup, presence bit tested per "
                      "nibble value as mask >> nibble & 1 and only zeroes the object's class/presence byte, status 0x56 "
                      "for a selector without a block)"),
    "pstate40-domains": ("inference", "n/a", "the public domain list and OR from the r580-178.04 or r470 row mapping: "
                         "the r580 lookup produces only keys 0 and 1 for selector 1 (stored keys 0,1,3,4,5,6,7,8,10,11, "
                         "direct index by key); the r470 mapping is the existing kepler.py reader (selector -> clock "
                         "list by position); driver interpretation is always stated in the section"),
    "pstate40-names": ("source-named", "n/a", "domain names MCLK 0x10, GPC2CLK 0x1000, SYS2CLK 0x8000 as kepler.py cites "
                       "them (nvdriver master gsp_clk_offset.rs, gpu.rs GP100_*); other masks stay hex"),
    "r470-pstate40": ("stock-derived (R470)", "reader", "P+0x00: _nv000215rm accepts 0x40 (_nv009421rm), 0x50, 0x60; header "
                      "_nv000251rm (version 0x40, header >= 27, format 7b1d1b3w1b2d..); entry _nv009438rm (base >= 16, clock "
                      "entry >= 4, <= 16 clocks of 1w2b); header dword +7: low byte clock list selector (1, 3, 4), bits 8..23 "
                      "clock presence mask; clock k = API domain of the list (rodata, _nv000148rm), u16 & 0x3fff MHz x 1000 = "
                      "kHz, bits 14..15 flags (3 invalid); id <= 15: level 15 - id. List 3 (every Kepler image): entry 3 = "
                      "domain 0x10 (MCLK)"),
    "r470-vp10": ("stock-derived (R470)", "reader", "P+0x38: _nv000226rm: version 0x10, header >= 0x10 (16, 18, 20..24 bytes "
                  "read; absent bytes 16 = byte 15, 17 = byte 6, 18 / 19 / 21..23 = 0xff, 20 = 0), 0 rows = nothing (checked "
                  "before the base entry), base entry >= 5, sub-entry >= 2 (else no row, success); row +0 id (used when 1..15), +1 / +3 u16, clock u16 MHz x 1000 for k < "
                  "min(sub count, rows - 1); header bytes 6..23 are row indices for R470 slots (16 -> 0x12, 17 -> 0x10)"),
    "r470-psens10": ("stock-derived (R470)", "reader", "P+0x28 0x1X: _nv000213rm -> _nv009417rm: header >= 4 (byte 4 read when "
                     "header > 4), entry >= 11 (3b2d) or >= 19 (3b4d), <= 32 entries; +0 bit 0 flag; +1 = 0 skips the entry; "
                     "+2 DCB I2C device index, device type map 0x30, 0x4b..0x4e; INA219 / INA209: u16 +3 / +5 / +7, 1/256 "
                     "flag off; ADS1112 (0x30): u32 +3, value = u16 x 1000 unless bits 16..17 set, bits 18..20, 21..23; "
                     "u32 +15 passed on when entry >= 19. R470 is a Kepler-and-later driver: on Fermi images this is R470's "
                     "reading, not that of a Fermi driver"),
    "r470-psens20": ("stock-derived (R470)", "reader", "P+0x28 0x2X: _nv009418rm: the #1419 fields (+0 & 0xf class, +1 I2C "
                     "device, +2 bit 0 1/256 mOhm, INA3221 u16 +5 / +7 / +9 shunts, +11 config) with header >= 4, entry >= "
                     "13, <= 32 entries; class above 3 rejects the table; INA3221 entries > 20 bytes add u16 +13, byte +15, "
                     "u16 +17 (0 -> 0x1000), u16 +19"),
    "r470-pp10": ("stock-derived (R470)", "reader", "P+0x2c: _nv000212rm dispatches by version & 0xf0: 0x10 returns success "
                  "without reading, 0x20 _nv009415rm, 0x30 _nv009416rm, other versions an error"),
    "pp10": ("public layout", "n/a", "envytools power.c envy_bios_parse_power_budget: version 0x10 header +1 / +2 / +3; entry "
             "of 6 bytes u32 +2 avg, else +2 / +6 / +10 min / avg / peak, +0x12 unkn12"),
    "psens10-nouveau": ("public layout", "n/a", "nouveau nvkm/subdev/bios/iccsense.c version 0x10: +1 mode ((& 0xf8) = 0xf8), "
                        "+2 extdev, resistor byte +3 mOhm, +4 bit 6 disabled, config u16 after the resistors"),
    "r470-vdt50-modes": ("stock-derived (R470)", "reader", "P+0x0c 0x50 modes (_nv000210rm, & 0xf): 0 one entry per VID (bit 31 "
                         "valid, & 0x1fffff uV, bits 23..30 VID), 1 and 2 GPIO VID from the header (+6 mask byte, +10 / +14 & "
                         "0x1fffff min / max, +18 / +22 low 24 bits base / step, negative when bit 21 is set; VID range = (min "
                         "- base) / step .. (max - base) / step), 1 with one GPIO entry per VID bit (bit 31 valid, bits 23..30 "
                         "index), 3 PWM (#1416 fields)"),
    "r470-cooler": ("stock-derived (R470)", "reader", "P+0x18 (only 'P' version 2): _nv000178rm from the thermal set-up "
                    "_nv011574rm: version 0x10, header >= 4, <= 10 entries, entry read as 5 / 4 dwords (>= 20 / 16 bytes) or "
                    "2 dwords and a word; the cooler code (_nv019798rm) uses the first entry with +0 & 0xf = 1 and +1 & 7 = 1"),
    "cooler-envytools": ("public layout", "n/a", "envytools power.c envy_bios_parse_power_fan_calib (THERMAL COOLERS / FAN "
                         "CALIBRATION): +0 enable, +1 mode, +8 PWM frequency, +10 duty max, +12 duty offset"),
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
                       "both (312 of 312 distinct files in the 0.5.0 corpus, 2026-12-14; 307 of 307 at 0.3.0) and the listed "
                       "board vendor except on reference-id boards; on Maxwell images "
                       "with such an NPDE the dword is 0 and image+0x54 is used"),
    # 0.5.0 board stream. Status "read": the stock function was read (Ghidra, read-only) for vbios-lab 0.5.0 and is
    # recorded in docs/board.md; there is no nvdriver record of it.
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
                   "nvbios/bios.h enum envy_bios_gpio_tag (the two disagree on some numbers: docs/board.md)"),
    "gpio3x": ("public layout", "n/a", "envytools nvbios/gpio.c and nouveau nvkm/subdev/bios/gpio.c: 16-bit entries"),
    "therm-device": ("stock-derived", "read", "_nv000264rm -> _nv013051rm (0x1X): header > 3; entry <= 3 bytes '3b' "
                     "(stride 3), else '3b2d1w1d' (17 bytes read at each entry, also when the entry is 4..16 bytes); class mapped by the byte table at 0x05d693a0; byte 1 = I2C device index for "
                     "stock types 9, 0xb..0xe; stock types 6, 7, 8, 0xa, 0xf fail the parse; byte 2 unused"),
    "therm-device-envy": ("public layout", "n/a", "envytools power.c THERMAL DEVICES 0x10: class 0x01 = GPU"),
    "therm-device2": ("stock-derived", "read", "_nv013052rm (0x2X): header >= 10 '6b2w', entry >= 12 '2b1w2d'"),
    "therm-channel": ("stock-derived", "read", "_nv000263rm (0x1X): header >= 4 (< 9: no channel), header bytes 4..8, "
                      "entries '5b': class 1 only, byte 1 thermal device index, byte 2 provider index, byte 3 low "
                      "nibble <= 4 and bit 7 clear; pending #1313 reads the same entry 0 fields"),
    "therm-channel-names": ("public source", "n/a", "NVIDIA nvgpu l4t-r28.5 (OE4T/linux-nvgpu 99947ce7) include/nvgpu/bios.h therm_channel_1x_header: bytes 4 to 8 are the primary channels "
                            "gpu_avg, gpu_max, board, mem, pwr_supply; the types, location and target GPU of an entry: NVAPI header of the RTSS OverlayEditor (NVAPIInterface.h). "
                            "Stock takes the same five types, and its reply of control 0x2080853a has these values"),
    "therm-channel2": ("stock-derived", "read", "_nv000263rm (0x2X): header >= 9 '5b2w', entry >= 14 '2b3d', types 1..4"),
    "therm-adjust": ("stock-derived", "read", "_nv000261rm: 0x1X, header >= 4, entries '1b2w' (channel index, two words)"),
    "therm-policy": ("stock-derived", "read", "_nv000267rm -> _nv013046rm (0x10): header >= 6 (fields by size), <= 16 "
                     "entries, entry >= 0x18 ('2b3w4d' / '5d' / '8d'); class 1 used, 0 and 2 skipped; dword 8 bits "
                     "28..30 type 1..4; _nv013096rm reads bytes 12, 13 and s16 at 14..22"),
    "therm-units": ("stock-derived", "read", "GM107 _nv013046rm / _nv013096rm multiply the policy temperatures and the offsets by 8 (1/32 to "
                    "1/256 degC) and add the offsets to word2; the low word of dword 8 times 1,000,000 is a time in ns; "
                    "names rated / min / max are an inference from the values. Adjustment: _nv016161rm adds word3 as a signed number "
                    "after the scaling; nvdriver master nvml_ctrl.rs reads both words as signed 8.8 and adds word3 to a "
                    "temperature in 1/256 degC"),
    "mhz-2x": ("stock-derived", "read", "GM107 stock compares the core MHz of these tables with GPC2CLK; nouveau gk104 / gm107 clock domain "
               "'core' uses divider 2000 (twice the GPC clock)"),
    "cstep-step": ("stock-derived", "read", "_nv000249rm: entries '1w3b', +2 step code (0, 1, or a value times 1000), +3 bits 1:0 flags (1 and 2 "
                   "set a flag, 3 sets none). With header byte 6 bit 0 and index records of 8 bytes or more, _nv000250rm also "
                   "reads the words +4 and +6 of the index record of a P-state and domain"),
    "vmap20-header": ("public layout", "n/a", "nouveau bios/vmap.c: header +7 / +8 / +12 = entries max0 / max1 / max2; stock uses word 10 in place "
                      "of the fused speedo when it is not zero (vmap20-eval)"),
    "therm-monitor": ("stock-derived", "read", "_nv000265rm: 0x1X, header >= 4, entry >= 2, entries '2b', class < 0xc"),
    "vpol": ("stock-derived", "read", "_nv000276rm: 0x1X header >= 4 (byte 4 read when header >= 5, not used), entry >= 9 "
             "'1b2d' / '1b4d' / '1b4d1w', types 1..5; 0x2X header >= 4 (4 bytes read), entry >= 5 '1b1d', type map [7, 5, 8, 1] (.rodata 0x05d698b0); pending #1313 "
             "names the types"),
    "ptopo": ("stock-derived", "read", "_nv000257rm -> _nv013044rm (0x1X) / _nv013045rm (0x2X): header bytes 4 / 5 = "
              "relationship entry size / count, relationships after the channels; channel '2b4d' / '2b5d' / '2b6d', "
              "relationship '2b1d' / '2b6d1b' / '2b11d'; <= 32 of each; 0x2X channels: type 0 skipped, byte 1 in "
              "0..0x37 or 0xa4..0xff, selector (+0 >> 4) & 3 <= 1 for types 1, 2, 3, 5 only, dwords not read hold 0"),
    "ptopo-names": ("stock-derived", "read", "0x1X: _nv013044rm stores the three dwords as they are; the GM107 PMU (0x13b67) applies the slope and the "
                    "signed offset in mW to the power of the channel, result >= 0; a Tesla M10 agrees (nvdriver #5322); Kepler firmware not read; "
                    "fixed_voltage_uv: nvgpu pwrmonitor.c"),
    "ptopo-rails": ("public source", "n/a", "rail, channel and relationship names: NVAPI header of the RTSS OverlayEditor (NVAPIInterface.h, NV_GPU_POWER_CHANNEL_POWER_RAIL and the "
                    "power monitor structures), which was made from NVIDIA's Windows driver. Checked with the limits of the collection: the policies of the slot, of the "
                    "connectors and of the whole board work on channels with these names"),
    "ptopo-use": ("stock-derived", "read", "_nv013045rm: types 1 and 5 want a power sensor and one of its channels; selector 0 puts slope and offset in the current pair, 1 in the power pair; "
                  "type 4: P-state ID by _nv000178rm (15 - x) and 24 bits; 0xf5 is the total board channel (Pmgr+0xdd8) unless header byte 13 names one; the same values are in the "
                  "reply of control 0x2080a612"),
    "pleak": ("stock-derived", "read", "_nv000253rm: header >= 5 (byte 4 & 7 stored), <= 32 entries; 0x1X entry >= 0x15 "
              "'1b2w4d' / '5d' / '6d', types 1, 2, 3, 5..8, type 1 dwords 5 / 9 / 13 are IEEE-754 floats; 0x2X entry "
              ">= 0x19 '1b6d', types 1..3"),
    "pleak-type3": ("stock-derived", "read", "_nv015562rm: type 3 result = d9 x high half of d13 (target clock) / low half (reference clock) x (1 V / d5) "
                    "squared; that this is a power is an inference from the formula"),
    "dcb43": ("stock-derived", "merged", "_nv000066rm (read): version 0x43 '4b8d1b4d', header > 0x34; nvdriver master "
              "rom_dcb::parse_header"),
    "limits-power": ("stock-derived", "read", "control 0x2080a61c (_nv058595rm): minimum, default and maximum of the policy entry "
                     "that header byte +9 names. Stock run on 49 GM107 images: 28 equal; the 21 with index 0xff answer 0x56 (not supported)"),
    "limits-temperature": ("stock-derived", "read", "control 0x2080852a (_nv058653rm, reply built by _nv016327rm): minimum, default and maximum "
                           "of each used thermal policy = entry words +4, +2, +6. Stock run on GM107 images: 44 images, 67 policies, all equal (5 more images gave no answer: the offline start of another part stopped)"),
    "limits-protection": ("stock-derived", "read", "controls 0x20808540 / 0x20808546 (_nv016237rm): one register 0x20700 + 4 x event, enable bits 0x20798. Maxwell "
                          "(_nv059340rm): whole degC, event 3 = shutdown, lowest of 4..8 = slowdown. Pascal, GV100 (_nv059341rm): signed 1/256 degC in bits "
                          "3..16, sensor in bits 20..23 (_nv059358rm, _nv059359rm), lowest of events 3, 5, 6 = slowdown; shutdown = 0x20054 (_nv058936rm). A "
                          "hotspot reading loses the offset 0x204a0 (_nv059298rm; Therm+0x7044) or, on GV100, word +7 of the thermal policy header "
                          "(Therm+0x7320; _nv059219rm sets 15 degC for five board numbers). The init scripts write the registers; the values of a "
                          "GTX 750 Ti image equal the writes in a recording of that card, and those of GTX 1080, GTX 1070 and P106-090 equal published nvidia-smi output"),
    "display-id": ("stock-derived", "read", "_nv021849rm hands out the display IDs in this order: outputs without a CCB "
                   "port, else LVDS; port by port; DP on an external chip; virtual outputs. _nv023469rm: first free bit "
                   "from 0 for a CRT, from 8 for the rest. _nv021797rm makes the displays and reads the DP lane and rate "
                   "codes. Stock run on 49 GM107 images: display ID, resource and protocol equal for all 163 outputs, "
                   "and for 5 patched copies that use the other orders"),
    "init-I": ("public layout", "n/a", "NVIDIA BIT document BIT_NVINIT_PTRS; open-gpu-kernel-modules "
               "src/common/nvswitch/kernel/inc/rom_nvswitch.h NVSWITCH_BIT_NVINIT_PTRS (16-bit fields); nouveau "
               "bios/init.c init_script: script table = 16-bit pointers up to the first 0"),
    "init-len": ("stock-derived", "read", "_nv013017rm (devinit opcode decoder): reader format per opcode from the table "
                 "at 0x05d680c0 (opcode - 0x31, default 'b') and the variable length switch; BIT 'M' strap data count as "
                 "nouveau nvbios_ramcfg_count"),
    "init-len-public": ("public layout", "n/a", "opcode 0xb3 ZM_ALTERNATING16_I2CREG = 4 + 3 x byte 3 by NVIDIA "
                        "devinit.xml and envytools nvbios.c; the stock decoder does not frame it and _nv013060rm rejects it"),
    "init-boot": ("stock-derived", "n/a", "NVIDIA's devinit program in the image (BIT 'p' application 4), disassembled with envydis: opcode "
                  "table, handler of 0x3a (Pascal evaluates condition ids 8..10, GP100 8..17; Volta skips every block) and of 0xb2 (Volta: "
                  "HBM test port). Read by one reader; the lengths and the block ends also hold in all images of the collection"),
    "init-names": ("public layout", "n/a", "opcode names: NVIDIA open-gpu-doc Devinit/devinit.xml"),
}

# memory configuration (0.5.0, memory.py). Status "read": read in 580.178.04 for vbios-lab; no nvdriver record yet.
CITES.update({
    "bit-M-v1": ("stock-derived", "read", "_nv037435rm 'M' version 1: formats 1w (size <= 4), 1w1b1w (5..8), 1w1b3w "
                 "(9..12), 1w1b5w (>= 13) (formats also in #1377 reports/bit-memory-display-tokens-rea/tokens.md); byte 2 "
                 "and word 3 stored in the slots of version 2's count and translation pointer, the information table "
                 "pointer cleared; names: NVIDIA BIT document BIT_MEMORY_PTRS version 1"),
    "bit-M-public": ("public layout", "n/a", "BIT 'M' version 2 +5 / +9 dwords: nouveau M0205.c / M0209.c (read when the "
                     "token is longer than 8 / 12 bytes), envytools mem.c TRAIN / TRAIN PATTERN; +0x0d: NVIDIA BIT document "
                     "memory partition information table, envytools UNK0D"),
    "mem-xlat": ("public layout", "n/a", "nouveau ramcfg.c nvbios_ramcfg_index: index = xlat[strap] (version 1 +3, "
                 "version 2 +1) when no information table entry matches; stock _nv000237rm uses the table only when the "
                 "information table read (_nv000180rm) fails, and refuses an index above the strap data count"),
    "mem-info": ("stock-derived", "read", "_nv000180rm (R470 _nv000152rm: the same formats): version 0x10, header "
                 "'5b' >= 5 bytes, byte 4 & 7 selection mode (0 by strap, 4 by another rule, 1..3 return 0x56, 5..7 return "
                 "success with no entry selected); entry formats 1d (4), 1d1b "
                 "(5), 1d1b1w (7..11), 1d1b1w5b (12), 1d1b1w5b1w (14), 1d1b1w5b1w2d (>= 22), other sizes refused; strap = "
                 "dword bits 7:4 | byte 4 bit 4, group = bits 11:8 | byte 4 bit 6, slot = byte 4 & 0xf; type 0xf skipped; "
                 "_nv000237rm returns the group of the matched entry of the slot asked for"),
    "mem-info-public": ("public layout", "n/a", "nouveau M0203.c / M0203.h (type byte 0 & 0xf, strap byte 0 >> 4, group "
                        "byte 1 & 0xf; DDR2 0, DDR3 1, GDDR3 2, GDDR5 3, HBM2 6, GDDR5X 8, GDDR6 9, skip 0xf), envytools "
                        "nvbios.c mem_type (same names)"),
    "mem-type-stock": ("stock-derived", "read", "_nv000180rm maps the type nibble to NV2080_CTRL_FB_INFO_RAM_TYPE "
                       "values (names: open-gpu-kernel-modules ctrl2080fb.h): 0 SDDR2, 1 SDDR3, 2 0x0b (no public name), 3 "
                       "GDDR5, 4 SDDR4, 5 HBM1, 6 HBM2, 7 LPDDR4, 8 GDDR5X, 9 GDDR6, 0xa GDDR6X, 0xb HBM4, 0xc HBM3, 0xd "
                       "GDDR7, 0xe invalid"),
    "mem-row-choice": ("stock-derived", "read", "R580 _nv045883rm keeps the used entries sorted by maximum, _nv045096rm takes the first one with "
                       "maximum > clock - 1 MHz, else the last one; the minimum is not read. Stock run offline with 49 different VBIOS "
                       "images of GM107 boards and strap index 0: the same row for 26 clocks each; 210 of the 1,274 choices above the table"),
    "mem-clock": ("stock-derived", "read", "_nv000234rm with _nv013082rm (header: 0x10 sizes 8, >= 12; 0x11 sizes "
                  "16, 21, 26..27, >= 28), _nv013080rm (base entry: 0x10 sizes 5, 9, 13, > 13; 0x11 sizes 17, 19, >= 20), "
                  "_nv013081rm (strap entry: 0x10 's' byte + 8..13 bytes, >= 9; 0x11 8..11, 12, >= 52 bytes; strap index "
                  "< strap entry count); timing index = strap entry byte 1 (0x10) or byte 0 (0x11), 0xff = none; entry "
                  "clock = maximum (0x11) or maximum + signed strap byte 0 (0x10), maximum 0 = unused. R470 _nv009433rm, "
                  "_nv009434rm, _nv009435rm (the same formats except the 52-byte strap entry and the 28-byte header)"),
    "mem-clock-public": ("public layout", "n/a", "NVIDIA open-gpu-doc Memory Clock Table (version 0x11: header +1 size, +2 "
                         "base, +3 strap entry size, +4 strap count, +5 entry count; base min / max MHz bits 13:0, +9 / +13 "
                         "read/write config 0 / 1; strap entry +0 MemTweak index, +1 bit 7 alignment mode, +8 bit 7 MRS7 "
                         "GDDR5, +10 bit 6 GDDR5X internal VrefC); nouveau rammap.c (versions 0x10 / 0x11)"),
    "mem-tweak": ("stock-derived", "read", "_nv000298rm (0x20: header >= 6, count byte 5, base entry 0x33 '11d1w5b', "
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
    "mem-strap": ("stock-derived", "read", "the strap is read on the board; a file does not hold it. Stock _nv006018rm installs the "
                  "getter by chip: GM107..GM206 _nv060176rm, 0x101000 bits 5:2 (also nouveau ramcfg.c); GP100..GP108 _nv060177rm, "
                  "0x10ebb0 bits 4:0 (also nvgpu gc6_sci_strap_r); GV100 _nv060178rm, 0x118fb0 bits 4:0. The information table entry "
                  "of that strap gives the type and group, the group indexes the Memory Clock Table strap entries: _nv000237rm. Selection "
                  "mode 4 takes the entry whose index is GP100 0x10e5c0 bits 4:0 (_nv060045rm) or GV100 0x205e4 bits 6:2 (_nv060046rm); a "
                  "32 GB V100 trace reads 0x205e4 = 0x19 and 0x9a0254 = the word of row 6"),
    "memprog-strap": ("stock-derived", "read", "_nv006018rm: strap getter by chip, see mem-strap"),
    "memprog-pll": ("stock-derived", "read", "_nv019852rm (reference and DRAM PLL search), _nv019859rm (sigma-delta and spread), limits from "
                    "the PLL info table, spread from memory map bytes 8, 17, 18; docs/memprog.md lists the captures"),
    "memprog-timing": ("stock-derived", "read", "_nv020814rm / _nv045800rm write the first eleven dwords of the Memory Tweak Table entry"),
    "memprog-mode": ("stock-derived", "read", "_nv020814rm and the functions it calls (_nv045776rm, _nv044293rm, _nv045791rm: MR0, MR1, MR6, MR8), _nv000298rm: from CL, WL, WR, timing bytes 46 and 47, strap byte 6"),
    "memprog-x5": ("stock-derived", "read", "GDDR5X: _nv044294rm gives 0x..2a0 bits 31:27 (13 in the fast mode, else 26) and 0x..2a8 bits 31:30 and 15 fixed values, and "
                   "writes timing dwords 13, 14, 15 to 0x..390, 0x..394, 0x..508; the fast mode is bit 7 of clock table byte 0x11. MR0 with WR above 19: (WR - 20) / 2. Found in stock "
                   "run offline with a GTX 1080 VBIOS (881 changed tables), equal to a recorded GTX 1080 Ti switch"),
    "memprog-gpio": ("stock-derived", "read", "stock run offline: strap byte 0x02 bit 2 moves the DCB GPIO line of function 0x18 (FBVDDQ), bit 3 that of 0x2e (FBVREF); register 0xd610 + 4 * pin, "
                     "bit 12 data, bit 13 output off"),
    "memprog-top-byte": ("stock-derived", "read", "_nv044293rm: above 500 MHz for GDDR5 / GDDR5X, MemorySystem+0x5e0: _nv044290rm (GM107, GM108) or "
                         "_nv044291rm (GM20x, GP10x) changes bits 31:24 of dword 3 if the clock is not above the limit of the Memory Information Table entry"),
    "memprog-limit": ("stock-derived", "read", "_nv000180rm: bytes 5 and 6, bits 12:0, of the Memory Information Table entry, in MHz; "
                      "_nv020814rm sets 0x..338 bits 11:10 when it is not 0 and below the target clock"),
    "memprog-flag": ("stock-derived", "read", "_nv000234rm, _nv020814rm: 0x10fd40 / 0x9a0d40 bit 5 = strap entry byte 8 bit 6"),
    "memprog-control": ("stock-derived", "read", "bits of the Memory Clock Table and Memory Tweak Table rows that _nv020814rm, _nv045800rm and _nv045801rm "
                        "put in the control registers; _nv045883rm sets the use flag of each field, _nv045445rm gives the script slots; "
                        "each bit changed in turn in stock's own memory and the script built again (docs/memprog.md)"),
    "mem-config": ("inference", "n/a", "configurations grouped by strap index; a signature hashes the strap entry and "
                   "the referenced tweak entry of every clock entry"),
    "r470-memory": ("stock-derived (R470)", "comparison", "R470 readers with the R580 formats: _nv000152rm (information "
                    "table), _nv009433rm / _nv009434rm / _nv009435rm (Memory Clock Table), _nv000248rm / _nv009436rm "
                    "(Memory Tweak Table)"),
})

CITES.update({
    "vfe-eval": ("inference", "n/a", "VFE equation semantics (clamp, then add the next equation; compare 0 ==, 1 >=, 2 >): "
                 "the table layout of vfe3x; how equations combine is not read from stock code (the PMU evaluates them); "
                 "checked by stock V/F points (docs/vf-curve.md)"),
    "vfe-grid": ("observed", "n/a", "6.25 mV voltage step and whole-MHz clock points: stock PMU captures (nvdriver #534, "
                 "GTX 1080 Ti field report); _nv012733rm (0x6319090), _nv012721rm (0x633c0a0), _nv014137rm (0x633c1a0)"),
    "vfe-ratio": ("stock-derived", "n/a", "slave ratio _nv012735rm (0x631a770) and _nv012738rm (0x631a6c0); ratio before "
                  "rounding is inference from the #689 capture"),
    "mapvolt-step": ("stock-derived", "read", "R580 _nv051013rm (0x6a00160): target lowered by 500 kHz, first clock step of the "
                     "P-state and domain at or above it, else the last; step byte 4 = voltage map entry (_nv000249rm). "
                     "P-state word +2 bit 11: minimum entry (_nv000258rm)"),
    "mapvolt-rail": ("stock-derived", "read", "R580 _nv060790rm / _nv060793rm / _nv060789rm: the rail is the highest held request, "
                     "rounded up on the regulator. Board corrections of the limit entries: _nv060909rm (GM107, boards 2010-0050 "
                     "and 2010-0051), _nv060910rm (GM20x, board G600-0000)"),
    "vfe-limits": ("public layout", "n/a", "voltage rail limit equation indices (public layout) and the PWM device maximum; "
                   "a stock V100 reports reliability 1068.75 mV and overvoltage 1125 mV (nvdriver HANDOFF, live "
                   "0x2080b202)"),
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
