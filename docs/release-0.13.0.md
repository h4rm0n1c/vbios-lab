# vbios-lab 0.13.0 release notes

Power measurement: which boards have a sensor chip, which have a counter in the GPU, and what software must write to the counter. The firmware tools now
cover the PMU images of all chips from GM107 to GV100. One MCP tool was added: `vbios_power_counter`.

## New

- **`vbios_power_counter`** (command `power-counter`): VBIOS, core voltage, temperature and leakage fuse in; the register words of the power counter out, with the
  register to read and its unit. Maxwell and Pascal. Compared with 1,399 samples of a GTX 750 Ti under NVIDIA's driver: all fixed words are equal, and the
  leakage is within 1 % of the range that the temperature reading allows. The arithmetic gives the same words as NVIDIA's own firmware code for all Maxwell and Pascal
  images, run offline. See [power-counter.md](power-counter.md).
- **`power_sensing`: sensor chip, counter in the GPU, or both.** A normal decoded section, so `vbios_census` and `vbios_select` answer it for all images:
  `group_by=["family", "power_sensing.kind"]`. `vbios_profile` shows it too. All GM107, GM108, GP107 and GP108 images here list the counter only (a Tesla M10, which is not in the corpus, has a sensor chip).
- **PMU images of GM107, GM108, GM200, GM204, GM206, GP100, GP102, GP106, GP107 and GP108.** `fw_list`, `fw_disasm`, `fw_index`, `fw_xref`, `fw_layout` and
  `falcon-call` take them, next to GP104 and GV100. One table holds a profile for each of the five images. See [firmware.md](firmware.md#the-pmu-images).
- **The firmware's register addresses become those of the card.** PMU code uses 0x10b330 (port 0x1330); the card has this register at 0x020330. `falcon-call`, `fw_index`
  and `nv_register` give both, and `fw_xref(register="0x020330")` finds the code that reads or writes it. Each answer says how it is known (captured on a card,
  documented, or in the code). Without a source the answer is "unknown". See [firmware.md](firmware.md#the-registers-behind-the-firmwares-addresses).
- **Short field names.** A path in `vbios_census` and `vbios_select` may start at a decoded section: `power_sensing.kind` instead of `decoded.power_sensing.kind`.
- **A Tesla M10 agrees with `vbios_memprog`**: 41 of 41 words. See [memprog.md](memprog.md#comparison-with-cards).

## Changed

- **Power Sensors, class 2 (`power_sensors`).** The bytes of a counter entry have names now: instance, power or current, window code, mode, and the two entries of the
  Power Leakage table. Before, they were in `unknown`.
- **Power Topology 0x1X: the correction is one of power, not of current.** `current_slope` and `current_offset_ma` are now `power_slope` and `power_offset_mw`.
  The GM107 firmware applies them to the power of the channel, and a Tesla M10 agrees. The numbers are the same; only the names and the unit were wrong.
- **[generations.md](generations.md)**: two new rows (power counter registers, PMU ports) and four corrected ones. 119 rows.

## Limits

- One card was compared, a GTX 750 Ti. No GM20x or Pascal card was.
- The counter of GV100 (another type) and those of Kepler are refused.
- The leakage word together with the voltage and the temperature gives the fuse value of the chip away. Do not post the three together.
- `nvx-pmureq` (whole requests to the PMU) still has profiles for GP102 to GP108 and GV100 only.
- "Counter" or "both" is what the VBIOS lists. It does not say which one stock uses for the power limit.

## What to rerun

- The corpus inventory: an inventory of 0.12.0 is refused.
- The firmware index is built again at the first use.
