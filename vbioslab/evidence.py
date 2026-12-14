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
    "bit-P-names": ("public layout", "n/a", "names that envytools nvbios prints for BIT 'P' version 2 pointers"),
    "bit-i": ("public layout", "n/a", "envytools envy_bios_parse_bit_i; SKU at +0x30 as nvdriver master chip_sku_from_bit_i"),
    # tables
    "pstate40": ("stock-derived", "merged", "#1314, nvdriver master nvml_ctrl prom_pstate40_p0_mclk_khz: P-state Table 4.0, "
                 "P0 = id 0x0f, clock domain 3 low 14 bits = memory clock MHz on GM10x"),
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
