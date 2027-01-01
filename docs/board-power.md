# Board power (`vbios_board_power`, `power_sensing`)

Two questions about one card, answered from its VBIOS:

1. Does `nvidia-smi` show the power of this board, or `[N/A]`, and why?
2. Given the readings of the power sensors, which power does NVIDIA's driver report for the board and for each supply?

It holds for Maxwell, Pascal and Volta with driver 580.178.04.

    vbios-lab board-power FILE [--reading SENSOR.INPUT=MW[,MA,MV] ...] [--pstate P0] [--json OUT]

Example, an EVGA GTX 980 Ti (one row of eight):

    GM200: nvidia-smi power shown: channel 4 is the board power
    note: the board power needs 2 sensors (0, 1): one of them alone gives only a part
    * channel  4 INPUT_TOTAL_BOARD    channel 0 + channel 1 + channel 2 + channel 3 = needs a reading of sensor 0, input 2

## Is the power shown?

`nvmlDeviceGetPowerUsage`, which `nvidia-smi` uses, makes these checks in this order. The first one that fails gives `[N/A]`.

| Check | In the VBIOS |
|---|---|
| The Power Policy reply (control 0x2080a618) has version 0x30 or newer **and** its byte 0x35 is set | `hide_board_power`: byte 0x25, bit 0 of the Power Policy Table 3.x header |
| | or the driver sets it: GP107 boards G210-0000 and G210-0001 with a build number below 0x01582e61, and G212-0500 to G212-0502 below 0x015d3b1b |
| The Power Topology reply (control 0x2080a612) is valid and names a board channel | `total_board_channel_index`: the header names it, or it is the last channel with rail 0xf5 |

The decoded section `power_sensing` has the answer for each image: `nvidia_smi_power` is `shown`, `not shown` or `not known`, and `nvidia_smi_reason` says why.

    vbios_census  group_by=["family", "power_sensing.nvidia_smi_power"]
    vbios_select  where=["power_sensing.flag~sensors", "generation=Maxwell2"]

The corpus (distinct images):

| Chips | Shown | Not shown |
|---|---|---|
| GM107 | 51 (GTX 750, GTX 750 Ti, Quadro K2200) | 107 notebooks: no board channel |
| GM108 | 0 | 23: no board channel |
| GM200, GM204 | 222 | 0 |
| GM206 | 61 | 7 notebooks: no board channel |
| GP100, GP102, GP104, GP106 | 244 | 0 |
| GP107 | 0 | 60 desktop boards: hidden (1 by the VBIOS, 59 by the driver); 29: no board channel |
| GP108 | 0 | 12: hidden by the VBIOS; 5: no board channel |
| GV100 | 9 | 0 |

8 images without one of the two tables are `not known`.

Real cards agree: a GTX 750 Ti and a Tesla M10 show their power, a Quadro M2200 shows `[N/A]`
([nvdriver #5280](https://github.com/nvdriver/nvdriver/issues/5280)), and GTX 1050 Ti cards show `N/A / 75W` in many public logs.

## More than one sensor

`board_power_sensors` lists the entries of the Power Sensors table that the board channel is made of. If there is more than one, `flag` says so. A program that reads only the
first sensor then shows a part of the power. In the corpus this is one Maxwell to Volta image, an EVGA GTX 980 Ti, and 47 Kepler images (GK104, GK110), where each supply often has its own INA219.

## The values

A channel is one input of a sensor, a sum of channels with a weight for each, or an estimate that the VBIOS holds for a supply without a sensor.

| Channel type | Value before slope and offset |
|---|---|
| 1, sensor | the reading |
| 2, sum | the sum of weight x value, for the power and for the current |
| 3, fixed estimate | 0 mW, 0 mA at the voltage of the row; so only the offset counts |
| 4, estimate for P-states | two P-states, the slower first. The first power is for that P-state and all slower ones, the second for the P-states up to the faster one. A faster P-state gets 0. The current is rounded to whole amperes |

- **Table 1.0:** slope and offset act on the power. **Table 2.0:** they act on the current, and the power is the voltage times the new current. A row without slope and offset keeps the power as it is.
- Slopes and weights are 20.12 fixed point and round to nearest. A result below 0 is 0.
- In table 2.0 a sum without current has no power.

`channels` has each channel with `made_of` (words) and its value, or `no_value` with the reason. `inputs` lists the readings by name (`0.1` is input 1 of sensor 0) and says which ones the
board power needs. In a table 2.0 a sum needs `ma` of each part too, and a channel with a slope or an offset needs `ma` and `mv`.

## Comparison

| What | With | Result |
|---|---|---|
| sensor rows, sums, estimates | the PMU firmware of 580.178.04, run offline | equal (`tests/test_board_power.py`) |
| table 1.0 with a sum and an offset | six replies of driver 580.196.07 for two Tesla M10 | equal |
| all channels of 815 images, with three sets of readings in P0, P5 and P8 | nvdriver's own code for the same rules (master `94a85d25`) | 30,213 values, no difference; both refuse the same channels |

15 more images (GTX 970M and 980M class) have no counterpart there: that version of nvdriver does not read their table.

## Limits

- The values are for given readings. How the driver makes a reading from the registers of the sensor chip is not part of this.
- Not read in the firmware, so refused: a sum of a sum, channel types 5 to 7, relationship types other than `weight`, and a slope on the power in a table 2.0. In this corpus no board channel of Maxwell, Pascal or Volta needs them.
- The estimates were read for GM107 and for GP102 to GP108. No image of another chip has one.
- At idle a GTX 750 Ti shows a constant 1.00 W while its counter reads 0.51 W. The reason is not known.
- Kepler: NVIDIA's driver for these cards is another one (470), and it was not read for this.
