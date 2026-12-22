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
| Equation | own value (quadratic, min/max, compare), clamped to its out range, then the `next` equation is added | table layout from `vfe3x`; how equations combine is not read in stock code (PMU firmware). Checked by the points below |
| GPC curve | the `MASTER_RATIO` program's equation, MHz | same |
| Clock step | whole MHz, floored to FLL `ref / mdiv` (GV100: half of it, 7.5 MHz; GP10x 2x domains: 25.3125) | [D] `_nv012721rm` 0x633c0a0, `_nv014137rm` 0x633c1a0 quantise through an integer divider; the divider values are runtime fields, so taking them from the FLL table is [I], and so is the halving on GV100. [O] all points below lie on this grid |
| Voltage for a clock | lowest 6.25 mV step whose curve reaches it | [D] `_nv012733rm` 0x6319090 takes the first V/F point that reaches the clock; [O] captures |
| Voltage step and grid | 6.25 mV from the voltage variable's low clamp | [O] stock V100 `voltStepuV` 6250 (nvdriver HANDOFF, live `0x2080b202`/`b205`); GP102 PWM period 160. The period is not in the VBIOS: a PWM device other than base 300000 uV, scale 1000000 uV is refused |
| Fabric (ratio) clocks | master x ratio // 100, then the clock step | [D] `_nv012735rm` 0x631a770 (inverse `_nv012738rm` 0x631a6c0 rounds up). That the quantise method rounds down is [I] |
| Ratio before rounding | the master is the curve value **before** the step (default) | [I], one capture: #689 (XBAR 1192.5 / SYS 1162.5 / NVD 1132.5 at GPC 1252.5). Stock RM code (`_nv012745rm` 0x6318a30) passes a V/F point's clock; if that point is already rounded, the rule is wrong there. Not traced. The other rule is reported wherever it differs |
| Memory and video clocks | the lowest table entry that covers the clock; its equation (uV), rounded up to the step | [O] points below |
| Limits | rail table `rel_limit_vfe`, `alt_rel_limit_vfe`, `ov_limit_vfe` equations; voltage device `max_uv` | indices: public layout. A stock V100 reports 1068.75 and 1125 mV, as computed. No minimum-voltage limit is read; that stock V100 also reports `vminLimit` 625 mV, so a lower answer would be raised to it |

Not applied: power, thermal and reliability arbitration, minimum-voltage floors, the fuse-version fallback to the
default value, and any clock not requested (the shared rail must also meet it).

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

**GP102** (one GTX 1080 Ti, VBIOS 86.02.39.00.9E, stock PMU firmware under nvdriver, nvdriver
`FIELD-REPORT-gtx-1080ti-gp102.md`): 11 GPC, memory and video points, one fuse value (1984..1993 at 24 C, 1977..1989 at
25 C; over all temperatures 1966..1993 at 24..30 C). The report gives 24..25 C for a neighbouring stock run, not for
these points. One of the 11 (GPC2CLK 278 at 450 mV, the bottom step) constrains nothing. These are fitted as
`lowest_voltage_for`; as curve points they do not all fit.

**Not checked:** GP104, GP106, GP107, GP108 and the P40 (no stock voltage/clock pair was found in the captures
searched), every GP10x XBAR/SYS clock, and every clock above stock. GP100 and other chips are refused.

On the corpus (364 distinct GP10x/GV100 images): 298 answer, 66 are refused (58 another voltage device, 7 no Clock
Programming table, 1 GP100).
