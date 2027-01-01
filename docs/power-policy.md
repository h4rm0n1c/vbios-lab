# Power Policy table (`power_policy`, in a profile `power`)

BIT 'P' + 0x2c. Versions 0x2X (Kepler to Maxwell) and 0x3X (Maxwell to Volta). `vbioslab/pwrpolicy.py` decodes the whole table: the limits,
the power channel that each limit works on, the policies that share one limit, the filters, and the two tables behind the policies.

Three sources, in this order:

- **Stock**: driver 580.178.04, readers `_nv000255rm` (0x2X) and `_nv013040rm` (0x3X), and the functions that use the stored values.
- **Names**: NVIDIA's public nvgpu driver, `include/nvgpu/bios.h` and `pmgr/pwrpolicy.c` (OE4T/linux-nvgpu 99947ce7, l4t-r28.5), where stock uses the same bytes for the same purpose.
- **Inference**: from the values of 1,213 different images. The table below marks these with *inference*.

Bytes that are not zero and have no name are in `unknown` as `[offset, width, value]`.

## Header

| Field | 0x2X | 0x3X | Meaning |
|---|---|---|---|
| `tgp_index` | 9 | 0x0a | policy with the limit that a user can change; its limits are `tgp_mw` |
| `rtp_index`, `mxm_index`, `d_notifier_index` | 10, 13, 14 | 0x0b, 0x0c, 0x0d | policy of this role; 255 = none |
| `power_target_index`, `power_target_floor_index`, `smbus_index` | | 0x1f, 0x20, 0x21 | as above |
| `sampling_period_ms`, `sample_count`, `low_power_sampling_period_ms` | 4, 6, 11 | | sampling of the power channels |
| `base_sample_period`, `min_client_sample_period`, `low_sampling_multiplier` | | 4, 6, 0x1e | sampling of the policies |
| `relationship_entry_size`, `relationship_count` | 7, 8 | 8, 9 | the table behind the policies |
| `violation_entry_size`, `violation_count` | | 0x22, 0x23 | the table behind the relationships |
| `external_power_limits` D2 to D5 | 0x0f | 0x0e | limits for the D-notifier levels |

## Policy

| Field | Bytes | Meaning |
|---|---|---|
| `class` | 0 bits 3:0, 0x42 | kind of policy, see below. Stock skips 0 and 7 |
| `limit_unit` | 0 bit 4 | 0 = mW, 1 = mA (*inference*) |
| `channel_index` | 1 | entry of the Power Topology table that is measured |
| `min`, `rated`, `max` | 2, 6, 10 | limits |
| `step_limits` | 0x1a; class 1 of 0x3X also 0x2e, 0x32, 0x4b, 0x4f | stock refuses class 1 unless each is equal to or below the one before |
| `battery_limit` | 0x1e | limit on battery; no field = no limit (stock stores 0xffffffff) |
| `full_deflection_limit` | 0x22 bit 0 | classes 2, 3, 6, 10 |
| `integral` | 0x22 bit 1, 0x23 to 0x28 | number of past and next samples, lowest and highest ratio to the limit (4096 = 1.0) |
| `sample_multiplier` | 0x29 | sample period of this policy in base periods |
| `filter` | 0x22 bits 5:2, 0x2a | 1 block, 2 moving average, 3 IIR, with size or divisor |

| Class | Fields | Meaning |
|---|---|---|
| 1 | `relationships`, `child_policies` | total board limit. Two rows of the relationship table name the two policies that share it |
| 1 | `second_relationship_range` (byte 0 bit 5) | first and last row of more policies |
| 1 | `static_power`, or `static_channel_index` (byte 0 bit 6) | power that belongs to neither of the two policies, as a value or as a channel (*inference*) |
| 2 | `scales_raw`, `leakage_index` | limit of one rail; entry of the Power Leakage table |
| 3 | `scale` | limit by a clock change; 4096 = 1.0 (*inference*) |
| 4, 8 | `relationship_range` | first and last row: the policies that this limit divides its power over |
| 5 | `threshold_index`, `low_threshold_index`, `low_threshold_value` | limit by a hardware slowdown threshold |
| 10 | `scales_raw`, `rails` | as class 2 for up to two rails (*inference*): channel and leakage entry of each |

Only classes 1 to 6, 8 and 10 occur in the images we have. Stock also builds 9 and 0x10 to 0x13; their limits are decoded, their own bytes are in `unknown`.

### A policy that is not in the VBIOS

`added_by_stock` = `{"policy": N, "copy_of": I}`: on boards G411-0000, G411-0020 and G413-0000 (GTX 1070 and GTX 1080 reference designs) with a build number below
0x13ce95c, stock copies the power target policy I to the index after the last policy and then uses N as the power target (`_nv051720rm`). 20 GTX 1080 images in the collection have this.

## Relationships and violations

A relationship row in use has a type (byte 0 bits 3:0) and a policy index (byte 1).

- Type 1: `weight` (bytes 2 and 3, 4096 = 1.0). In the collection, 3,308 of 4,346 weights are 1.0. The others are 0.6 to 3.0.
- Type 2: a policy that works on a PWM output: `gpio_function`, `percent_1`, `percent_2`, `pwm_frequency_hz`.
- Type 3: no image has it; `raw`.

Violation rows: type 1 is the only one. The meaning of the fields is not known; they have the names of their bytes.

## Checks against stock

`nvx-pascal` compares all these fields with the driver's answer to control 0x2080a618 ("power policy fields"). The expected values are stock's.
The tables of `tests/power_tables.py` have their own value in each field, also for cases that no board has. Stock's replies to them are in `regress/power-tables-stock.json`, and the
tests compare the decoder with these replies: a change of a byte that stock repeats is seen.
Result on 1 January 2027: equal for the made 0x2X and 0x3X table (18 items of the 0x3X one: header, policies, relationships, violations) and for the boards
in the table of [nvx/README.md](../nvx/README.md). The first run on a GTX 1080 was different: this is how `added_by_stock` was found.

Not in that answer, so read from stock's code only: filter size or divisor, `percent_1`, `percent_2`, the sampling fields of 0x2X.

## Not known

Class 2 and 10 byte 0x12 (stock wants it to be not zero), the two `scales_raw`, flag bit 5 of classes 2, 3, 6 and 10, header bytes 0x24, 0x26, 0x27 and bits 1 to 7 of 0x25 (bit 0 is `hide_board_power`, [board-power.md](board-power.md)), and the violation fields.
