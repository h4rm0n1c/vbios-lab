# vbios-lab 0.12.0 release notes

What stays the same between the GPU generations, and first checks of the Kepler rules on a card. No MCP tool was added or removed, and no decoder changed.

## New

- **[docs/generations.md](generations.md): what stays the same from Kepler to Volta.** 117 rows: VBIOS tables, register groups, Falcon interfaces and replies of
  the driver. 38 are the same on each generation, 38 have small differences and 41 are different. Each row says what differs, how well the layout and the meaning
  are proven, which stock function or run shows it, and where nvdriver has it. Use it before you write code for one chip: it shows which code can be shared.
- **Kepler clocks and voltage, checked on a card.** One GT 710 (GK208) under stock 470.256.02:
  - Clocks: the driver reports the clocks of the VBIOS for all 8 domains, at idle and under load.
  - Voltage: the select pins are those that `vbios_vf_curve` computes, 900 mV at 270 MHz and 1100 mV at 1908 MHz. The second value needs the speed fuse of the card.
- **The 470 driver offline, partial.** `nvx-exec --driver 470.256.02` runs the driver's own code for Kepler on a recording that you give (`--trace`). The video memory
  size and the clocks agree with the GT 710. See [nvx/README.md](../nvx/README.md#kepler-the-470-driver---driver-47025602-partial).
- **More cards agree with `vbios_memprog`.** Quadro M2200 (the first GM20x card), Quadro P4000, Tesla P4 and Quadro K2200: all words are equal.
  See [docs/memprog.md](memprog.md#comparison-with-cards).

## Not working yet: the complete start of the 470 driver

The driver's start stops with a fault while it handles a reply of the PMU. Requests are then answered from what the start built until there. Most controls were not tried.
Compare an answer with a card before you use it. You need the driver file of 470.256.02 and a recording of a Kepler card; the repository has neither.

## Limits

- One GT 710 does not prove the other Kepler chips. The voltage itself was not measured, only the pins that select it. Boards with a PWM regulator are not checked.
- How the 470 driver combines the voltage requests was not read. The rules are those of the 580 driver for Maxwell.
- In the table, "assumed" means that nobody followed the value to the code that uses it. The register rows do not use a Pascal recording.
- The nvdriver column of the table describes master `b88fb4f77` of 31 December 2026. It ages quickly.

## What to rerun

- The corpus inventory: an inventory of 0.11.0 is refused. The decoded values are the same.
