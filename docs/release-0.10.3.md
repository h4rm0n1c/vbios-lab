# vbios-lab 0.10.3 release notes

`vbios_profile` now answers four questions about a whole board, in one form from Kepler to Volta (the displays also for older chips). No tool was added or removed, and no field changed its name.

## New answers

- **`clock_ranges`** (Kepler to Volta): the minimum and maximum clock of each P-state, the named clocks (boost, rated and others), and for Kepler and Maxwell
  how far the driver lets an overclocking tool move each clock (`offsets`).
- **`limits`** (Kepler to Volta): minimum, default and maximum of the board power and of each temperature target. For Maxwell to Volta it also has the slowdown and
  the shutdown temperature, if the init scripts of the image write them. These two are in no table.
- **`memory_clocks`**: the timing row that each memory clock uses, for each memory clock of the P-states. For Kepler and Maxwell it also gives the highest clock that an offset permits.
  `offset_goes_above_table` says that the card can then run with timings that were made for a lower clock.
- **Displays** (`board_xref`): for each output the display ID that the driver uses (`display_id`), the output resource (`or_type`, `or_index`), the protocol and the
  DisplayPort limits.
- Table fields behind these answers: `offset_mhz` (clock steps), `memory_offset_mhz` (P-states), and `build_number` and `notebook` in BIT token `i`.

## Corrections

- `vbios_memprog` refused a memory clock above the timing table or between two of its rows. It now takes the row that the driver takes.
- Thermal policy: the names minimum, default and maximum were a guess from the values. The driver's own control confirms them.

## What is checked

NVIDIA's driver 580.178.04 ran offline with the VBIOS images of GM107 boards, and its replies were compared with ours. All are equal:

| Answer | Compared |
|---|---|
| Clock ranges, named clocks and offsets | 44 images |
| Power limits | 49 images |
| Temperature targets | 44 images, 67 policies |
| Display IDs | 49 images, 163 outputs, and 21 outputs of 5 changed copies |
| Timing row of a memory clock | 49 images, 1,274 clocks |

- Clock ranges of Pascal: one GP104 and one GP102, also offline. GP100, Volta, Kepler, GM108 and GM20x follow the same tables; the driver was not run for them.
- Slowdown and shutdown temperature: the recorded register writes of one GTX 750 Ti, and published `nvidia-smi` output of a GTX 1080, a GTX 1070 and a P106-090.
- `memory_clocks`: the rule was read in the driver for Maxwell and Pascal. For other generations the reply says that it is an assumption.

## Limits

- Named clocks of Pascal and Volta are the values of the table. They were not compared with the driver, and a factory overclock is not in them.
- The Tesla K80 (GK210) gets no memory clock: its place in the P-state table is not established.
- The fuses and the voltage curve of a card can lower a maximum clock. An image does not have them.
- On some GM20x and GM108 boards the card can replace the shutdown temperature. The reply then gives `shutdown_unless_card_c`.
- On some notebooks the system firmware removes a display. An image does not show this.

## What to rerun

- A `vbios_memprog` call that was refused because the clock is above the table or between two rows.
