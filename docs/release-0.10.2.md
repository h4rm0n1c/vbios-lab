# vbios-lab 0.10.2 release notes

The changes are in the voltage/frequency tool `vbios_vf_curve` and in two tables of `vbios_profile`. No tool was added or removed.

## New answers

- **`vbios_vf_curve` for Kepler and Maxwell.** The voltage that an image asks for at a core clock, from its clock steps, P-states and voltage map 0x20.
  Without the chip's speed fuse the reply is a range; with `fuses={"speedo": N}` it is a value, or a range over the temperature.
  New input `pstate`. On our images 615 of 632 answer; the others have no such tables.
- **GPIO voltage regulators** (Pascal and Volta), and **boards with two voltage rails** (new input `rail`). These images were refused before.
  Of 339 distinct Pascal and Volta images 338 answer now; GP100 is still refused.
- **PLL limits table** (`pll_info`): 11-byte entries of Tesla, Fermi and Kepler, which were refused. Each entry now shows the register of the PLL
  and the highest and the lowest reference clock. 16-byte entries (Maxwell and later) also show the number of limit records, the second record, and the two
  clocks between which the PLL changes from one record to the other. A record that the file does not hold is named as missing.
- **Noise-aware PLL table, version 0x20** (GM20x): the id of the PLL, and the slope and offset of its voltage-dependent step.
- **BIT token `i`:** `board_project`, the board number.

## Corrections

- An image that the index holds as two or more identical files could not be opened by its SHA-256 (108 images). It opens now.
- `vbios_vf_curve`: the PCIe generation was listed as a clock in MHz; it is now `pcie_generation_max`. A fuse value outside the clamp of the VBIOS is named.
  A refusal names the chip that has no rules, or says that the file is too short.
- `vbios_census` and `vbios_select`: a condition that no image can answer is an error now and not a count of 0: `chip>=GM107`, an order on a text field, or a
  comparison with a list. The error for an unknown field lists the names that exist at that place.
- `vbios_census` and `vbios_select`: `bit.M.version=2` matched no image, although `group_by` showed the version. It now gives the same count as `version:bit.M=2`.
- `vbios_census`: `group_by` shows quantities (clocks, sizes) as decimal numbers. Versions, ids and masks stay hexadecimal.
- `vbios_profile`: the reply for a file that is too short says so in `incomplete_file`.

## What is checked

- Voltages for Maxwell: one GTX 750 Ti under NVIDIA's driver, four clocks, all equal. The arithmetic of the voltage map equals the driver's code, run offline.
  No other board was checked on hardware, and no Kepler voltage. For Kepler the rules that choose and combine the requests are those of the 580 driver for Maxwell.
- PLL limits: equal to the limits that the driver's own code used for a GM107, run offline.
- Two rails: no such board was checked on hardware. `docs/vf-curve.md` says which rule is not applied.

## Changed names

In `pll_info`: `raw_3_4` and `raw_5_8` are now `register` (their bytes were split at the wrong place) and `reference_max_mhz`; `raw_9` with the first byte of
`raw_10_13` is `reference_min_mhz`; the header's `raw_byte4` is `record_size`. In the version 0x20 noise-aware table `clock_domain` is `pll_id`, because the value is
the id of the PLL limits table and not a clock domain.

## What to rerun

- A result that used one of the names above.
- A search in which a Kepler, Fermi or Tesla image had no PLL limits, or a Pascal image was refused by `vbios_vf_curve`.

Voltages and clocks that 0.10.1 gave for Pascal and Volta did not change.
