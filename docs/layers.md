# Evidence layers

1. **Observed.** Bytes of the file. Pointers, sizes, hashes, table heads. Reproducible by anyone with the file.
2. **Public layout.** Names and field meanings from public sources: NVIDIA's BIOS Information Table document
   (https://nvidia.github.io/open-gpu-doc/BIOS-Information-Table/BIOS-Information-Table.html), the DCB 4.x
   specification (open-gpu-doc), envytools, Nouveau. These sources do not always agree. Example: BIT 'P'
   version 2 offset 0x20 is "Continuous Virtual Binning Table" in NVIDIA's document, "VOLT MAPPING TABLE" in
   envytools and the voltage map in Nouveau; offset 0x0c is "Power Control Table" against "VOLTAGE TABLE".
   vbios-lab prints the envytools names and keeps the others in this file.
3. **Stock-derived.** A layout rule derived from a driver binary by reverse engineering in nvdriver work.
   vbios-lab includes none of that material. Each decoder re-implements the rule in a few lines and cites the
   public record of the derivation. A rule in nvdriver master is "merged"; a rule in an open pull request (or a
   research record posted on one) is "pending" and can still change. From 0.5.0, a rule can also come from a
   stock function that was read for vbios-lab and has no nvdriver record yet ("read"); the topic file in docs/
   is then the record. Kepler rules from NVIDIA's R470 driver have the layer "stock-derived (R470)". The README
   ("Layers") lists every status value.
4. **Source-named.** A name taken from driver source code (currently the P-state 4.0 domain names, layer
   `pstate40-names`), not observed in the file or on hardware.
5. **Inference.** Anything concluded from comparison or naming: "this table follows the board", "this value is
   in mW", "this byte is a temperature", the chip from the PCI id (catalogue), the subsystem location in a 0x14-byte NPDE. Always marked, never mixed into the
   layers above.

## Citations

Every decoded section of an inventory record or a profile has an `evidence` list of keys. The keys, their
layer and their status are defined in `vbioslab/evidence.py`; a profile prints the citations it used.

| Key | Layer | Status | Source |
|---|---|---|---|
| chain | stock-derived | merged | nvdriver master `rom_validate::npde`, `rom_descriptors::parse_owned_gv100`; #1470 corpus-check lessons |
| chain-end | stock-derived | pending | nvdriver #1468 |
| ifr | stock-derived | merged | `_nv059939rm` in master `rom_prom` / `rom_descriptors`; one decode in #1479 |
| expansion | stock-derived | merged | master `nvml_ctrl::prom_expansion_rom_delta` (`_nv060069rm`) |
| isbn | stock-derived | pending | `_nv037083rm`, issue #1454 |
| isbn-translation | inference | | the IFR offset added to the located area gives a 4 KiB aligned JFFS area in 20 known cases |
| bit-locate, bit-token | stock-derived | merged | master `rom_bit::locate_validated`, `read_bit_token` |
| bit-B, bios-version | stock-derived | merged | #1380, `reports/bit-biosdata-token-rea/versions.md`; `read_prom_bios_version` |
| bit-C | stock-derived | merged | #1379, `reports/bit-clock-token-rea/versions.md` |
| bit-C-napll | stock-derived; the table name is an inference | read | `_nv037435rm`, `_nv060051rm`, `_nv000300rm` |
| bit-M | stock-derived | merged | #1377, `reports/bit-memory-display-tokens-rea/tokens.md` |
| bit-U | public layout | merged | #1377 (NVIDIA BIT document; stock's BIT parser has no case for 'U') |
| bit-P, bit-P-vmap | stock-derived | merged | #1369, #1374, `reports/bit-perf-token-rea/voltage-thermal-pointers.md` |
| bit-P-power | stock-derived | pending | #1414, `reports/bit-perf-token-rea/power-pointers.md` |
| bit-P-pts | stock-derived | pending | #1415 |
| bit-P-vpstate | stock-derived | merged | master `nvml_ctrl::prom_perf_tables` |
| bit-P-names, bit-i | public layout | | envytools |
| fll10 | public layout | contested | FLL (NAFLL) table, BIT 'C' v2 +0x10: nvgpu (OE4T/linux-tegra-4.9 `30a11c940a50`) `fll_descriptor_entry_10`; nvdriver PR #332 refuses a non-zero byte +8. No stock reader read; docs/clocks.md |
| pstate40 / pstate40-gm20x | stock-derived | merged / pending | #1314 / #1406 |
| perf40 | public layout | contested | PCIe speed (entry byte +0x0b) and sub-entry clock frequencies of P-state Table 4.0, read as Nouveau `nvbios_perfEp` / `nvbios_perfSp`; envytools reads the PCIe byte differently and such rows also carry `pcie_speed_envytools_gt_s`. Table values, not link capability |
| r580-pstate40 | stock-derived | read | static reading of 580.178.04: selector table `0x05d68be0`, `_nv000177rm` `0x063eedb0`, `_nv000301rm` `0x063ef030`, `_nv000185rm` `0x063f2640`; docs/kepler.md "P-state 4.0 domain identity" |
| pstate40-domains | inference | | the public domain list / OR derived from the row mapping; the driver interpretation (`r580-178.04` or `r470`) is stated in the section and the two are never merged |
| pstate40-names | source-named | | MCLK 0x10, GPC2CLK 0x1000, SYS2CLK 0x8000 names cited by kepler.py from nvdriver source; other masks stay hex |
| vpstate10 / vpstate10-row | stock-derived | merged / pending | master `prom_vpstate_v10_boost_khz`, `reports/vpstate10-rea/byte16-to-0x400.md` / #1366 |
| vmap20 / vmap20-eval | stock-derived | merged / pending | #1374 / #1444 (`reports/vbios-voltage-map-rea/evaluation.md`) |
| thermal | stock-derived | merged | #1375, `reports/vbios-thermal-table-rea/reader.md` |
| pp20, pp3x | stock-derived | pending | research record on #1413 (comment 7681902037), #1413 |
| pp-unit | inference | | power limits in mW |
| pts | stock-derived | pending | #1415, `reports/perf-test-spec-rea/README.md` |
| foc | observed | pending | #1451 (one board's table and stock nvidia-smi values) |
| foc-1451 / foc-reference | observed / inference | pending | #1451 reading; corpus: section 2 [0] - section 1 [0] = reference base |
| clkdom / clkdom-entry / clkdom-hal2 | stock-derived | merged / pending / pending | master `read_prom_vbios_p0_clocks`; #530, #1451 |
| pstate50 / pstate50-min | stock-derived | merged / pending | master `read_prom_vbios_p0_clocks` (#636, #786); #530 |
| vpstate2x / vpstate2x-code | stock-derived | merged | #797 stock REA (+7 TURBO_BOOST), #786; master code comments (+6, +8, +11) |
| boost, cstep / boost-1361, cstep-1361 | public layout / stock-derived | n/a / pending | envytools power.c; #1361 (GM107) |
| vdt50 | stock-derived | pending | #1416 (`_nv000251rm`) |
| vdev10, vrail | stock-derived | pending | #1313, #332 |
| vfe30 / vfe30-gv100 | stock-derived / observed | pending / merged | #332; master gv100_pmu_tables (one capture) |
| vmap10 | stock-derived | merged | reports/vbios-voltage-map-rea/parser.md |
| psens, ina3221 / psens-config | stock-derived / public layout | pending / n/a | #1419; envytools |
| vdt50-gpio, pstate40-kepler | public layout | | envytools nvbios.c (VDT 0x50 GPIO mode; P-state 4.0 memclk entry for chipsets 0xe4..0x12f) |
| r470-vmap20, r470-thermal, r470-pts, r470-boost, r470-cstep, r470-vdt50, r470-pp20 | stock-derived (R470) | comparison | the R470 reader found by format strings and compared with the cited R580 reader |
| r470-none | inference | | no R470 reader with the R580 formats (power sensors); the R580 rule is applied unchecked |
| bit-P-public | public layout | | NVIDIA BIT document slot list (+0x30, +0x34, +0x68, +0x6c) |
| dcb, dcb-wfd | stock-derived | merged, pending | master `rom_dcb`, `display_outputs`; #1407 |
| connector | public layout | merged | DCB 4.x specification, master `DcbConnectorEntry` |
| ccb40, ccb41 | stock-derived | pending, merged | #1455 (`reports/ccb-entry-rea/README.md`), master `decode_v41` |
| family | inference | | catalogue.py: pci.ids 2025.06.09 chip labels; nvdriver chip profiles (generation names, PMC_BOOT_42 ids) |
| subsystem-0x54 | public layout | | envytools reads the subsystem at image+0x54 |
| subsystem-npde | inference | | corpus observation: NPDE (0x14 bytes) +0x10 equals the IFR header subsystem in every file that has both (307 of 307 at 0.3.0, 312 of 312 at 0.5.0) |

Keys added in 0.5.0 (the full source text is in `vbioslab/evidence.py`; the rules are in the topic files):

| Keys | Layer | Status | Topic |
|---|---|---|---|
| clkprog10, clkdom-stock, vfe3x, vpstate10-slots, vpstate20-slots | stock-derived | read | docs/clocks.md |
| clkprog-530, clkprog-1483, vfe-530, pstate50-pcie | stock-derived | pending | docs/clocks.md |
| clkdom-names | observed | merged | docs/clocks.md |
| vfe-f32, vfe-names / vpstate-ratedtdp | inference | n/a / contested | docs/clocks.md |
| vpstate10-public, vpstate-slot-names | public layout | n/a | docs/clocks.md |
| r470-pstate40, r470-vp10, r470-psens10, r470-psens20, r470-pp10, r470-vdt50-modes, r470-cooler | stock-derived (R470) | reader | docs/kepler.md |
| r470-memory | stock-derived (R470) | comparison | docs/memory.md |
| pp10, psens10-nouveau, cooler-envytools | public layout | n/a | docs/kepler.md |
| bit-M-v1, mem-info, mem-type-stock, mem-clock, mem-tweak | stock-derived | read | docs/memory.md |
| bit-M-public, mem-xlat, mem-info-public, mem-clock-public, mem-tweak-public, mem-train, mem-partition, mem-strap | public layout | n/a | docs/memory.md |
| mem-config | inference | n/a | docs/memory.md |
| bit-P-board, therm-device, therm-device2, therm-channel, therm-channel2, therm-adjust, therm-policy, therm-monitor, vpol, ptopo, pleak, init-len | stock-derived | read | docs/board.md |
| ptopo-rails, ptopo-use, psens-names, therm-channel-names, vrail-names, vdev10-names | public source | n/a | names of power channels, sensors, thermal channels and voltage fields: NVIDIA nvgpu headers and a public header made from NVIDIA's Windows driver; docs/board.md |
| gpio, dcb43 | stock-derived | merged | docs/board.md |
| therm-units, cstep-step, mhz-2x, vdt50-settle, psens-class, pleak-type3 | stock-derived (inferences named in the text) | read | docs/board.md, docs/release-0.9.8.md |
| vmap20-header | public layout | n/a | nouveau bios/vmap.c |
| bit-P-ext, bit-V, mclk-strap, fan-cooler, fan-policy, fan-test, didt, napll, vstrap, dp-info | stock-derived | read | docs/board.md section 8 |
| bit-d, fan-public, dp-public, ptopo-names | public layout | n/a | docs/board.md section 8 |
| gpio-spec, gpio-names, gpio3x, therm-device-envy, init-I, init-len-public, init-names | public layout | n/a | docs/board.md |

nvdriver references are to https://github.com/nvdriver/nvdriver (pull requests and paths in its tree).
