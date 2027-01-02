# The memory switch script (`memorder`)

`vbioslab/memorder.py` gives the script that stock 580.178.04 builds to change the memory clock: every step, in order,
with its value, its waits and its polls. Each step says why it is there (`why`), which stock function emits it (`from`)
and in which phase it is (`phase`). The register words come from `memprog` ([memprog.md](memprog.md)).

    vbios-lab memorder FILE --strap N --to MHZ [--from MHZ] [--regs JSON] [--trained] [--json OUT]

Families: GM107, GM200, GM204, GM206 (GDDR5), GP102, GP104, GP106, GP107 (GDDR5 and GDDR5X). All others are refused. Nothing here writes to a card, and
nothing here says that a clock is safe.

## Inputs

- The image, the strap and the target clock.
- `--regs`: JSON `{"0x9a0200": value, ...}` with the values that the registers have **before** the switch. The same
  object can carry driver state (names below). Stock compares with what its builder read or computed, not with what an
  earlier step of the script wrote.
- `--from`: the present clock. It is needed only when register `0x1373f4` is not given (it names the present PLL).
- `--trained`: the training patterns were loaded since the last switch.

A register that is not given is never invented. The step that needs it has the known bits, a `mask` and
`needs: [register]`. A step that stock emits only under a condition on such a register has `only_if`.

### Driver state

| name | default | what it is |
|---|---|---|
| `fbp_mask` | not known | frame buffer partitions that are on. One training poll for each |
| `last_train_khz` | 0 | clock of the last load of training patterns (ClockManager+0x151c) |
| `retrain_once` | 0 | MemorySystem+0x8cd6 |
| `slot_at_load` | 0 | `0x..65c` bits 7:4 when the driver filled the script slots |
| `load_mhz` | lowest clock | clock at that time. 0: the driver could not read it |
| `train_config_dll`, `train_config_data` | 0 | registry `RMFBTrainingCMOS`, `RMFBTrainingCML` |
| `display` | 1 | the driver has a display object. 0: it has none, see [Display](#display) |
| `stop_delay_us` | 0 | registry `RmIsoHubMCLKSwitch` |
| `boundary_khz` | 750000 | ClockManager+0x7e0 selects 750000 or 1200000 |
| `fast_l2` | 0x15511554 | value of `0x17e298` in the fast mode |
| `edc_4c0` | 0xa | value for `0x..4c0` |

## Names

`B` = Memory Clock Table base entry, `S` = strap entry, `T` = Memory Tweak entry, as in [memprog.md](memprog.md).
A "use flag" is true when at least one used row has the field (`_nv045883rm`). "Fast" = `B[0x11]` bit 7.
"EDC" = board flag 0x8000. "Kind" = `S[7]` bits 3:2 (2 = training with data).

## Phases, conditions and waits

The order below is the order of the script. Times are constants of stock's code unless a source is named.

| phase | what happens | conditions | waits |
|---|---|---|---|
| `stop_framebuffer` | tell the display side ([Display](#display)), `op20` stop; early MR1; VREF line; `0x..200` bits 11 and 29 off; periodic training off | VREF before the switch if `S[2]` bit 3 is 0 and the card has the line. MR1 bits only with their use flags; on GDDR5 the early write can turn bit 7 off but not on (`_nv044288rm`) | registry delay if `stop_delay_us`; 20000 ns after a VREF change |
| `self_refresh_in` | refresh off, `0x..348` bit 8, self refresh entry, command `0x..090`, `0x..698`/`69c` = 0 | `0x..348` only if it changes: bit 8 from `S[8]` bit 7. Micron GDDR5 on Pascal with the value 5 in bits 23:20 of the Memory Information entry (`_nv045277rm`): also bit 3 off, if the target row has it off | 1000 ns after refresh off, after `0x..310`, after the command |
| `prepare_clock` | `0x..824`, `0x..d40`, delay taps, byte delays | byte delays here only if the target is the reference PLL. `S[2]` bit 7, kind, `0x..978` bit 23 pick bits of `824` | none |
| `switch_clock` | leave or enter the DRAM PLL, program the PLLs, memory voltage | path by present PLL (`0x1373f4`) and target PLL. Reference PLL programmed only if `0x131c24`/`30`/`34`/`2c` differ from the target. Voltage only if the used rows differ in `S[2]` bit 2. `0x132040` if `S[2]` bit 6 or `S[7]` bit 4 and the target is the reference PLL | PLL lock polls 64 us. DRAM PLL power up 5000 ns. Voltage settle: clock table header byte 7 in us (0 = 64 us), plus 20 us when `0x132040` is written |
| | `0x132040` bit 16 off | first step, if the bit is on (`_nv020814rm`) | |
| | memory voltage: `0x..e00` bit 0 on and `0x..824` down to the mask in clock table header bytes 8 to 11; both back after the settle time | only if the mask is not 0 and the voltage line changes (`_nv045229rm`). 0 on all desktop and server images that we have; not 0 on notebook boards | |
| `after_clock` | script slot `0x..65c`, `0x..698`/`69c`/`694`/`60c`, clear `824` switch bits | `0x..670` if `S[2]` bit 7 and `S[7]` bit 6. `0x..ed4` pulse if header byte 6 bit 2 and no voltage step ran | 300 ns, GP107 500 ns. 10000 ns with `0x..670` |
| `timing` | `0x..82c`, `830`, `808`, timing words, `200`, `604`/`610`/`614`, FB hub copies, data rate pads | each field with its use flag. Pads and `0x..590` only GDDR5X. `0x..250` low bits only EDC. Hub flush if `0x100770` bit 2 changes | hub flush poll 200 us |
| `self_refresh_out` | command `0x..090`, refresh on, `0x..390` | | 2000 ns (25 clocks of the Memory Information Table in us, plus 1 us; coded as a constant) |
| `after_refresh` | `0x..338`, `33c`, `4c0`; one-shot pattern load | one-shot: `S[8]` bit 4, DRAM PLL target, patterns loaded, target above 101 % of `last_train_khz`, kind 2. GM107, GM200, GM206: only the first such switch after the load, at any clock. `338` clock limit from the Memory Information Table. `33c` only EDC | training poll 500 us per partition, then 1000 ns |
| `mode_registers` | MR0, MR8, MR1, MR4, MR6/7, `0x..348` | MR0 and MR8 if a used row has CL. Others with their use flags or board flags | 1000 ns after MR0/MR8; 2000 ns after a GDDR5X MR1 with bit 7 |
| `restore` | VREF line, end of self refresh | VREF after the switch if `S[2]` bit 3 is 1 | 20000 ns VREF, 1000 ns |
| `training` | `0x..978`, training commands, pattern offsets | kind picks the branch. Vendor steps by board flags | polls 500 us; 1000 ns around pattern writes |
| `start_framebuffer` | `800` or EDC replay on, periodic training, `op20` start, `op34(0xb)`, `200` bit 11, L2 setting | periodic training if `S[7]` bit 1. Vendor commands by board flags | 1000 ns after `0x..340`, only if it changes; 4 ns in the vendor commands |

Script slots: when the driver loads, the script of the present clock keeps the slot that `0x..65c` shows; each other
used row takes the first free slot (`_nv045445rm`), in the order of the clock: `_nv045883rm` sorts the rows before.
The second list (`0x..8e0`) has its slots in the order of the clock only (`_nv045446rm`).

## Display

Stock tells the display side before the frame buffer stops and after it runs again (`_nv056276rm`, `_nv056274rm`). The steps
depend on one thing: does the driver have a display object (`OBJGPU+0x1f70`) for this card.

- No display object: `op34(0xa)` before and `op34(0xb)` after.
- Display object: `op0b(0x62c040)`, `op22(0xa)`, `op0b(0x616340)`, `op22(0xb)`, `op34(0xc)` before, and after it `op34(0xd)` and a
  write of `0x62c000` (`_nv035165rm`: one value for each display head; `0x0f0f0f00` for four heads, which is what the tool gives).

These are the same on Maxwell and Pascal. They do not depend on a monitor. The driver takes the display version from register
`0x610018` (`0x02040000` GM107, `0x02050000` GM200 and GM204, `0x02060000` GM206, `0x02080000` GP102, GP104 and GP106); if the version does not
fit the chip, the write of `0x62c000` is missing. An offline run needs the right value there.

The driver makes no display object if the display fuse `0x021c04` bit 0 is 1, or if `0x1373a0` bit 3 is 1: a Tesla M10, P4 or P40.
The notebook image 10de:13b4 of our collection has none either. So for a server board give `"display": 0`. The chip name alone does not tell it.

## Maxwell

Addresses are `0x10fxxx` (partitions `0x11x000`). It is the same builder; these parts differ:

- `0x10f824`: one write before the clock change (`_nv045936rm`: bits 13, 14, 24, 25 follow strap bits), and its
  other half after it, for both PLL targets. No byte delays, no 808 / 824 block after the DRAM PLL, no 300 ns wait.
- The DRAM PLL is turned off by bit 0 of `0x132000` (`_nv012780rm`). The reference PLL has no `0x13202c`.
- `0x10f338` bits 8, 9 are set for the DRAM PLL only (`_nv045941rm`).
- No `0x..390`/`394`/`508`/`b00`/`2f4`/`1f30`/`ec8`/`8e0` steps. Bits of `808`, `978`, `100770`, `100778` from
  `memprog`: taken from the table and the output, their test in stock's code was not read.
- `0x10fec4` gets timing bytes 0x31 and 0x32 (`_nv045967rm`). On Pascal these go to other registers.
- `0x10f808` bit 29 is the inverse of strap byte 1 bit 2, with no use flag (`_nv045832rm`).
- Training patterns: the first switch to the DRAM PLL after the driver loaded them has the one-shot steps (flag MemorySystem+0x8cd4).
  On Pascal and GM204 a later switch has them again if its clock is more than 1 % higher (`_nv044393rm`). On GM107, GM200 and
  GM206 it has not (`_nv044392rm` is empty).

## What was compared

`nvx/check_memory_order.py` runs stock's own builder offline, records the registers that it read, builds the same
switch with `memorder` and compares step by step. Targets: 405, 810, the second and the top clock, each from several
start states, with new and old patterns. Boards: Tesla P40, Tesla P4, GTX 1050 Ti, 1060, 1070, 1070 Ti, 1080,
1080 Ti, and the recorded GTX 750 Ti (GM107, strap 6; start states: boot and after a switch). The three recorded P40 scripts (`regress/memseq-p40.json`) are part of it.
Three switches recorded on a real GTX 750 Ti (405, 2700, 405 MHz) are in `regress/memorder-scripts.json`. They are equal too.

The Pascal boards ran with memory strap 0 only at first. A check with 15 other image and strap pairs, with Micron
and Hynix memory, then differed in 229 of 719 switches. Three rules were missing: the top byte of `0x..29c`, MR1
bit 7 in the early write, and `0x..348` bit 3. They were read in stock's code and added. The 15 pairs are now part of
the check.

After that, 19 pairs that had not been compared before were chosen at random and run once: 894 switches equal,
none different. Stock built no script for 37 more. In 25 of them the board has no row for the clock, which the tool also
refused. In 12 the row has an empty timing entry, which the tool did not refuse then; it does now.

For version 0.19 stock's builder also ran for these boards, and all steps are equal:

| image | strap | display | switches |
|---|---|---|---|
| GTX 970 (GM204) | 2, 3, 5 | yes | 123 |
| GTX 960 (GM206) | 6, 7 | yes | 82 |
| GTX 980 Ti (GM200) | 2 | yes | 41 |
| ASUS GTX 750 Ti (GM107), two register states | 6 | yes | 82 |
| the same with the display fuse set, as on a Tesla M10 | 6 | no | 41 |
| the same with changed timing bytes 0x31, 0x32 and strap byte 1 bit 2 | 6 | yes | 41 |
| notebook 10de:13b4 (GM107) | 6 | no | 41 |
| GTX 1060, GTX 1080, GTX 1080 Ti | 0 | yes | 147 |

On the last row the recorded Tesla P40 has no display, so stock's own functions made the display object and its four heads in the finished world.

There is no recording of a GM20x card. Those runs start with the register values of the recorded GTX 750 Ti with the chip ids and the display version of the other board, so this shows
that the tool builds what the driver builds, not what a real GTX 900 card has in its registers. The GM20x start needs changes in the offline runner that
are not in this repository; five of the scripts are in the regression file.

    nvx/check_memory_order.py --roms DIR [--board NAME ...] [--json OUT]

`tests/test_memorder.py` needs no driver. It compares with stock's output kept in
`regress/memorder-scripts.json` (scripts and register values, no image bytes); the images come from the corpus.

## How sure the conditions are

Most conditions were read in the decompiled driver. These were not, or only in part:

- The reference PLL skip reads `0x131c24` to `0x131c34`. The compare was read (`_nv020072rm`); the source of the
  values was found by changing them in the offline run.
- `0x132000` bit 1 reads as clear when the present PLL is not the DRAM PLL: taken from the register accesses.
- The write of `0x..290` and of the CL dependent registers assume their use flags; `0x..224` assumes no write of the
  row value on GDDR5.
- The 2000 ns of `self_refresh_out` and the other fixed waits are coded as numbers.
- `0x..348` bits 2 and 6 and the values of `0x..8e0` and `0x..65c` on GDDR5X come from `memprog` and the output.

## Limits

- GM20x: no recording of a real card. Kepler and HBM are not covered.
- A display that is in use: stock can add steps that wait for the vertical blank. They were not read.
- A board with more than one Memory Information entry for the strap is refused.
- No compared run executes these parts, so they rest on reading alone: the registry delay and training overrides;
  `0x132040` other than bit 16 off; the DRAM PLL power up; `0x132020` bit 4; the `0x..ed4` pulse; `0x..870`; the hub flush; strap byte 1
  bits 0 and 1 (`614`, `610`, `1373f8`); every vendor sequence (board flags 0x400, 0x2000, 0x802000, 0x400000,
  0x5000000); `0x..4c0`; the pattern offset writes in `training` (`0xb20`, `0xc20`); the "register not given" forms.
- `needs` covers registers and `fbp_mask`. The other driver state has the defaults above.
