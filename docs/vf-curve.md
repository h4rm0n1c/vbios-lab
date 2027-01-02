# Voltage/frequency evaluator (`vbios_vf_curve`)

`vbioslab/vfcurve.py` evaluates the VFE equations that the Clock Programming table names, and answers: what rail
voltage does this image ask for at a clock, and what clock at a voltage. It is offline arithmetic on one image. **A
curve voltage is what stock asks for. It is not a proof that a part is stable there.**

```python
import vfcurve
vfcurve.from_file("v100.rom", mhz=1380)                                   # fuse unread: a range
vfcurve.from_file("v100.rom", mhz=1380, fuses={"7": 1949}, temperature_c=35)
vfcurve.from_file("v100.rom", clocks={"GPCCLK": 1530, "XBARCLK": 1450})   # any clocks, also above stock
vfcurve.from_file("v100.rom", mv=800, pairs=[[750, 1305], [850, 1530]])   # fit the unread fuse
```

## What is computed

| Item | Rule | Basis |
|---|---|---|
| Equation | own value (quadratic, min/max, compare), limited to its out range; then the `next` equations are added one after the other, from the first. 32-bit floats; the answer is the whole part | [D] the evaluator in NVIDIA's PMU programs: GP100 `0x15700`, GP102 to GP108 `0x1fb2c`, GV100 `0x1bf6a`. [O] run offline: the same answers |
| Boot voltage (`boot`) | equation type 4: `limit(c0 + c1 * x + (c2 * x * x >> 8)) >> 4` uV in whole numbers, `x` = the speed fuse | [D] and [O] NVIDIA's start program in the VBIOS (BIT 'p' application 4; GP100 `0x79f`, GV100 `0x9fe`). The PMU program does not calculate this type. A Tesla V100 starts at 718.75 mV, as calculated. The value is before the step of the regulator |
| GPC curve | the `MASTER_RATIO` program's equation, MHz | same |
| Clock step | whole MHz, floored to FLL `ref / mdiv` (GV100: half of it, 7.5 MHz; Pascal 2x domains: 25.3125) | [D] `_nv012721rm` 0x633c0a0, `_nv014137rm` 0x633c1a0 quantise through an integer divider; the divider values are runtime fields, so taking them from the FLL table is [I], and so is the halving on GV100. [O] all points below lie on this grid |
| Slope limit | some boards have it: from the start voltage up, a point is at most `mhz_per_point` above the clock of the point before it. Applied before the clock step. The numbers are the two FLL values of the master clock program; for listed boards the driver sets them (`_nv020001rm`) | [D] PMU `0x276af`; NVIDIA's PMU program run offline gives the same points |
| Factory offset | the factory overclock of the VBIOS is added to a curve point after the clock step, in whole MHz, and the sum goes down to a clock step again. Ratio domains follow the GPC clock with its offset. The memory offset raises the top memory clock. Pascal only | [D] PMU `0x2482f`. Versions before 0.19 ignored it: the voltage for a clock was too high on a board with a factory overclock |
| Points of the curve | Pascal: every 10 mV, GV100: every 6.25 mV, from 450 mV | [D] ClockManager slot +0x660, used by `_nv020616rm`: GP100 to GP108 `_nv019795rm` returns 10000; GV100 `_nv019796rm` returns 6250, or 10000 when bit 3 of register 0x136e90 is set (not read here). A virtual call there can override the bit; what it asks was not traced. [O] the points below |
| Voltage for a clock | the first point whose curve reaches it, rounded up to the 6.25 mV step of the regulator. Example: point 710 mV, rail 712.5 mV | [D] `_nv012733rm` 0x6319090 takes the first V/F point that reaches the clock; [O] captures |
| Voltage step and grid | 6.25 mV from the voltage variable's low clamp | [O] stock V100 `voltStepuV` 6250 (nvdriver HANDOFF, live `0x2080b202`/`b205`); GP102 PWM period 160. The period is not in the VBIOS: a PWM device other than base 300000 uV, scale 1000000 uV is refused. A GPIO regulator (type 1) states its step itself; only 6.25 mV is accepted. Entries for other operations (`LPWR_SLEEP`, `IPC_VMIN`) do not set the rail and are not used |
| Fabric (ratio) clocks | master x ratio // 100, then the clock step | [D] `_nv012735rm` 0x631a770 (inverse `_nv012738rm` 0x631a6c0 rounds up). That the quantise method rounds down is [I] |
| Ratio and rounding | Pascal: the master is the curve value **after** the clock step. GV100: **before** it. `slave_rule` overrides | Pascal: [O] GP100 points below; GP102 to GP108 [I], taken over from GP100. GV100: [I], one capture: #689 (XBAR 1192.5 / SYS 1162.5 / NVD 1132.5 at GPC 1252.5). Stock RM code (`_nv012745rm` 0x6318a30) passes a V/F point's clock. Where the point is rounded was not traced. The other rule is reported wherever it differs |
| Memory and video clocks | the lowest table entry that covers the clock; its equation (uV), rounded up to the step | [O] points below |
| Limits | rail table `rel_limit_vfe`, `alt_rel_limit_vfe`, `ov_limit_vfe` equations; voltage device `max_uv` | indices: public layout. A stock V100 reports 1068.75 and 1125 mV, as computed |
| Minimum voltage | rail table `vmin_limit_vfe` equation, rounded up to the 6.25 mV step. The rail does not go below it; each domain's own demand stays in `domains` | index: entry byte 9, [D] `_nv000915rm`. [O] the points below. The rounding is from the GP100 points, not from stock code |

Not applied: power, thermal and reliability arbitration, the fuse-version fallback to the
default value, and any clock not requested (the shared rail must also meet it).

**Boards with two rails** (GP100, some GP104 and GP107): each program has one equation per rail, in rail order [I]. `rail`
selects the rail; a clock needs both. Rail 1 feeds the on-chip memories (its voltage sensor is `SRAM`). The voltage policy
table says how far it may be from rail 0: 0 to 181.25 mV above it on all 26 boards (`rail_1_minus_rail_0_mv`; the sign is an
inference, and the P100 points below agree with it). So a higher rail 0 also moves rail 1. The tool gives this range and does not change a value. In the corpus both rails of these boards ask for the same GPC voltage. Two Tesla P100 do so too, above their
minimum voltage. Each rail has its own minimum-voltage equation. On the P100 rail 1's is about 5 mV higher, so at the
minimum voltage rail 1 is one step higher than rail 0, or equal, depending on the temperature.

## Boards where the driver changes the equations

Stock 580.178.04 replaces some VFE equations for listed boards, after it reads the VBIOS. The tool does the same:

| Boards | Function | Change |
|---|---|---|
| GP107: some GTX 1050 and 1050 Ti boards | `_nv051030rm` | range, c0 and c2 of 12 or 13 equations |
| GP104, GP106: some notebook boards | `_nv051029rm` | a new equation 0x94 (uses the speed fuse), added to equations 0x7a and 0x92 |
| GV100: G500-0200 with an early VBIOS | `_nv051031rm` | equation 4: range minimum and c1 become 0 |

The board is matched by project, SKU, chip SKU and the build number of the VBIOS (`vbioslab/board_rules.json`). For
such a board the reply is the answer with the driver's values. `answer_uses` says so, and
`answer_with_raw_vbios_values` holds the answer from the VBIOS alone. For all other images the reply does not change.

`_nv051029rm` never stores a c2 value for its new equation, so stock uses what that memory held before. The tool takes 0.

The profile section `driver_changes` shows every value that a rule replaces, also outside the voltage curve
(GM107 to GV100): the `vbios` value and the `driver` value. A `vbios` value of null has a reason: the tool does not
decode that field. Registry keys, fuses and other conditions at run time are not evaluated; `condition` states them.
Where the meaning of a value is not established, `state` says so.

**Clock programs.** From 0.19 the same is done for the clock programs: `_nv020001rm` gives some GTX 10 boards a slope limit for the
curve, and some boards another voltage equation for the memory clock. The curve answer uses both.

## Unread inputs

Only values that can change the result are asked for (a variable clamped to one value, or multiplied by zero, is
not). An unread fuse is sampled over its legal clamp (33 values, ends included) and temperature over 0..105 C in 5 C
steps; the reply gives `[min, max]`. With two unread fuses the narrower one gets 5 values. A fuse with no clamp is
ranged only where every use of it is a linear equation with a clamped result; otherwise the domain is reported
`not_available`. Fuse values are in VFE units (after the variable's scale and offset). One `temperature_c` is used
for every temperature channel.

**Fit.** `pairs` are fitted to exactly one unread fuse over every whole value of its clamp, and, without
`temperature_c`, every whole degree. All values that reproduce every pair are returned. `free_tests` = distinct
pairs - pairs every value reproduces - unknowns. `curve_point`: the MHz is the curve's value at that voltage (a V/F
point read back). `lowest_voltage_for`: the voltage is the lowest step that reaches the MHz (a voltage reported for a
requested clock).

## Above stock

No request is refused or clamped for being above stock. `above_stock_p0` compares with the P0 maximum. A clock that
the clamped curve does not reach is computed from the polynomial without its frequency caps and voltage clamp, up to
the voltage device maximum, and marked `extrapolation`; where that never reaches it, `rail_mv` is null. The
polynomial is concave and turns down, so such a result is weak. A memory or video clock above the top entry has no
voltage in the VBIOS; the top entry's is given and marked. At a voltage above the curve's range the reply is the
clamped curve, which is what stock would ask.

## Checked against hardware

**GV100** (two V100-PCIE-32GB cards, stock, nvdriver #534 captures; image sha256 `df2063e981f4`):

- 14 GPC curve points, all reproduced with one fuse value per card at 35 C (card 0: 1971..1977, card 1: 1949). The
  fuse values are fitted, not read.
- 8 more points of other equations (memory 877 MHz, video 810/1080/1325 MHz), reproduced by the same fuse values.
  All 11 points of a card fit one temperature: 31..39 C (card 0), 32 C (card 1). A stock live test of the same cards
  that day logged 34..37 C; no temperature was recorded with the curve capture itself in the notes read.
- No XBAR/SYS/NVD point was checked except #689, whose fuse is not read.

**GP100** (two Tesla P100 PCIe 16 GB under the stock driver; source: `gp100_ladder.rs` in the public nvdriver branch
`gp100-pmu` of dcr000, the operating points the driver sent to the PMU; tables of VBIOS 86.00.41.00.06, sha256
`b689edac7f83`; the cards have other builds of that VBIOS):

- All 27 voltages above the minimum voltage (13 and 14 points, 693.75 to 831.25 mV, both rails) with one fuse value per
  card: 2054 and 1931. With 6.25 mV points no fuse value does that. The fuse values are fitted, not read.
- The minimum voltages of both rails, with the same two fuse values: card B 712.5 and 718.75 mV (33 to 39 C), card A
  681.25 and 687.5 mV (32 to 38 C), and 681.25 mV on both rails (39 to 43 C).
- At 38 C, one fuse value gives all 23 points of card B complete: both rails and the three fabric clocks.
- The three fabric clocks of all points above 1900 MHz: card B 23 of 23 at 40 C; card A 23 of 24 when each point may
  have its own temperature (the source states none). The one that differs, 2379 MHz, is one clock step off in one domain.
- The firmware adds 0 to 3 voltage steps to these values on its own while a load runs. That is not computed.

Two more P100 PCIe cards (VBIOS 86.00.4D.00.01, a later build), read in their registers under stock 580.178.04 by
[apollo-mg](https://github.com/apollo-mg/Project-Apollo/blob/main/data/receipts/nvdriver-p100/RESULT_P100_POINTS.md): idle and five
clocks under load, 29 to 49 C, 70 samples. The tables are those of 86.00.41.00.06, because no image of the later build is at hand.

- Rail 0 comes from the factor in `0x0202e8` ([power-counter.md](power-counter.md)), rail 1 from the PWM (`0x02034c` / `0x020348`). In all
  70 samples rail 1 is equal to rail 0 or one step higher.
- Idle is the minimum voltage of each rail. Under load every sample is 0 to 3 steps above the table, as on the two
  cards above. One fuse value per card does all this: 8 and 7 of the 483 possible values fit. With at most 2 steps none fits.
- `0x132a58` is the graphics clock, `0x136458` XBAR2CLK, `0x136258` domain 0x2000 and `0x136e58` SYS2CLK: bits 15:4 x 12.65625 MHz. Above
  1000 MHz the three are 99, 97 and 90 % of one curve step in all 40 samples; that step is the graphics clock's or the next one.
  At low clocks they stay at a floor (772, 772 and 835 MHz), which the tool does not compute.

**Minimum voltage on other chips.** A stock V100-SXM2 with VBIOS 88.00.13.00.02 reported `vminLimit` 625 mV. Its table
gives 625 mV at 27 to 34 C when fuse 14 is set, and 668.75 mV or more when it is not; the temperature was not recorded.
A stock Tesla P40 set 650 mV at its idle clocks (public trace in nvdriver #1186), which is the fixed value of its table. That
fits, but it is no proof: for the slowest fuse values its fabric clock also needs 650 mV. Most GP10x tables state one fixed value.

**GP102** (one GTX 1080 Ti, VBIOS 86.02.39.00.9E, stock PMU firmware under nvdriver, nvdriver
`FIELD-REPORT-gtx-1080ti-gp102.md`): 11 GPC, memory and video points, one fuse value (1984..1993 at 24 C, 1977..1989 at
25 C; over all temperatures 1966..1993 at 24..30 C). The report gives 24..25 C for a neighbouring stock run, not for
these points. One of the 11 (GPC2CLK 278 at 450 mV, the bottom step) constrains nothing. These are fitted as
`lowest_voltage_for`; as curve points they do not all fit. Only one point (GPC2CLK 1215 at 593.75 mV) tests the curve; it
fits 10 mV points and 6.25 mV points. Up to version 0.14.0 this tool used 6.25 mV points on GP102 to GP108, which was wrong.

**Not checked:** GP104, GP106, GP107, GP108 and the P40 (no stock voltage/clock pair was found in the captures
searched), every GP10x XBAR/SYS clock, and every clock above stock.

On the corpus (366 distinct GP10x, GP100 and GV100 images): 359 answer, all 3 GP100 images among them. 7 are refused
(5 GP107, 2 GP106): their clock programming table does not decode.

## Kepler and Maxwell (`vbioslab/mapvolt.py`)

These images have no VFE equations. The same tool answers from four tables: voltage map 0x20, clock steps (CSTEP 1.0),
P-states 4.0 and the voltage device 5.0.

| Item | Rule | Basis |
|---|---|---|
| Clock step | the first step of the P-state at or above the target minus 0.5 MHz, else the last one | [D] `_nv051013rm` 0x6a00160 |
| Request of a step | step byte 4 names a voltage map entry; its value is the chain of entries | [D] `_nv000249rm`; the arithmetic is `vmap20_evaluate` |
| P-state minimum | P-state word +2, bit 11 set: the low byte names an entry | [D] `_nv000258rm` |
| Rail | the highest request, rounded up to a regulator level | [D] `_nv060789rm` 0x6b38d40, `_nv060793rm` |
| Levels | PWM: base + n x scale / period, period = 108 MHz / frequency; GPIO: the levels of the table | [D] mode 3; public layout and the 470 driver for modes 0 to 2 |
| Limits | header entries `max0`, `max1`, `max2`. They stop a rise of the clocks; they do not lower the rail | [D] `_nv060928rm` 0x6b366d0 |
| Board corrections | stock replaces values of two limit entries on boards 2010-0050 and 2010-0051 (GM107) and G600-0000 (GM200) | [D] `_nv060909rm`, `_nv060910rm`; the board number is in BIT token `i` at +0x34 |

The chip's speed fuse (`speedo`) is not in the VBIOS. Without it the reply is the range that the map entries state
themselves, which holds for every fuse value and temperature. With `fuses={"speedo": N}` the reply is one value, or a
range over the temperature. `pairs` with `temperature_c` fit the fuse over 1 to 4095.

An entry of mode 2 depends on a switch that stock sets at run time; its range is given, not a value.

**Checked:** one GTX 750 Ti under stock (speed fuse 1609, 28 to 32 C): 810 MHz in P8 gives 962.5 mV; 2039, 2248 and
2300 MHz in P0 give 1050, 1150 and 1200 mV. These are the PWM duties 58, 72, 88 and 96 that stock wrote. The three P0
values alone fit the fuse to 1606..1612. The map arithmetic equals stock's own code, run offline, on 40 distinct
Maxwell tables. One GT 710 (GK208) under stock 470.256.02, read at its voltage select pins: 900 mV at idle (270 MHz,
32 C) and 1100 mV under load (1908 MHz, 38 C). Both agree with the tables, the second one with the speed fuse of the
card. **Not checked:** every other board. The Kepler table readers were compared with the 470 driver, but how that
driver selects and combines the requests was not read: the rules are those of the 580 driver for Maxwell.

On the corpus (632 distinct images): 615 answer; 16 have no BIT 'P' tables and 1 has no core clock steps.
