# vbios-lab 0.15.0

More depth for Maxwell, Pascal and Volta: the voltage curve of the P100, the memory switch with GDDR5X, and a meaning for most fields of the power,
temperature, fan, clock and voltage tables. The MCP server has the same 46 tools.

## Corrected: run these again

- **`vbios_vf_curve` on GP102 to GP108.** Versions up to 0.14.0 put the points of the core clock curve 6.25 mV apart. NVIDIA's driver puts them 10 mV apart on Pascal and
  6.25 mV apart on GV100. A core voltage from an earlier version can be one or two steps (6.25 or 12.5 mV) too low.
- **Step of the voltage regulator** (`mv` input of the same tool): steps count from the start voltage of the regulator, not from 0. Before, a regulator with an unusual start got a wrong step or a refusal.
- **`nvx-exec` memory switches on Pascal** work again. `nvx/check_memory_switch.py` builds the three switches of a public Tesla P40 recording and compares them word for word.

## New

- **P100 voltage curve.** Checked with the operating points that NVIDIA's driver sent to two Tesla P100: all 27 voltages above the minimum voltage are equal, with one fuse value for each card.
  The tool also gives the minimum voltage of each rail, and for boards with two rails the window between them. It reports this window and does not apply it ([vf-curve.md](vf-curve.md)).
- **Memory switch** (`vbios_memprog`): GDDR5X, 27 more control registers, and the two voltage lines of the memory. Each word has a mask; `kept` lists the bits that the driver leaves alone.
  In 13 recorded scripts of five real cards, 489 registers are equal and 6 differ. The 6 are of a GTX 1070 and a GTX 1070 Ti whose VBIOS we do not have ([memprog.md](memprog.md)).
- **Power tables:** names for the fields of the power policy, topology, sensor and voltage rail tables, and the power limit of each supply (`limits.supply_limits`).
  Compared with the driver's replies for ten boards: equal ([power-policy.md](power-policy.md), [board.md](board.md)).
- **Temperature and fan:** at which temperature a policy lowers the power limit, by how much, and when it stops; the temperature filter, the fan stop and the speed loop ([thermal-fan.md](thermal-fan.md)).
- **Eight new tables** on Pascal and Volta: what each P-state can switch off (`lpwr_*`, [low-power.md](low-power.md)), the voltage sensors on the chip, and the loops that correct the voltage ([clocks.md](clocks.md)).

## Fields with a new name

A program that reads the JSON of `decoded` must use the new names. The values did not change, if the table does not say so.

| Table | Before | Now |
|---|---|---|
| `power_topology.channels` | `byte1` | `rail`, `rail_name` |
| | `d2`, `d6`, `d10` | `voltage_uv_not_used`, `current_slope` (a factor, 1.0 for 4096), `current_offset_ma`; table 1.0 has power names, see [board.md](board.md) |
| | `d14`, `index_a`, `index_b` | `relationship_range` (sum), `sensor_index` and `provider_index` (sensor), `pstates` (estimate) |
| | `d18`, `d22_bit0`, `sel` | removed; `pstates` has the part with a meaning |
| `power_topology.relationships` | `byte1`, `d2` | `channel_index`, `weight` (a factor) |
| | `byte_d2`, `d2_bit8`, `dwords`, `byte26_low3` | `total_phases`, `static_phases`, `primary`, `coefficients`, `regulator_type`, `balance_policy_relationship(s)` |
| `power_topology.header` | `v2` | `total_board_channel_index` |
| `power_policy.entries` | `flag_bit4` | `limit_unit` (`mA` for 1, `mW` for 0) |
| `thermal_policy.entries` | `byte1` | `thermal_channel_index` |
| | `word2`, `word4`, `word6` | removed; `limit_rated_c`, `limit_min_c` and `limit_max_c` have the values |
| | `d8_low16`, `d8_bits16_19`, `d8_bits20_23`, `d8_bit31` | `sampling_ms`, `steps_down`, `steps_up`, `power_policy` |
| | `s16_14_22` | removed; `offsets_c` and `thresholds_c` have the values |
| | `d24_low16`, other `d24_*`, `byte12`, `byte13` | `power_step_mw`, `unknown` |
| `thermal_policy.header` | `byte4`, `byte5`, `byte6`, `word7`, `word7_c`, `byte9`, `byte10_bits` | `acoustic_policy_index`, `platform_request_policy_index`, `memory_policy_index`, `hotspot_offset_c`, `slowdown_policy_index`, `unknown` |
| `thermal_channel.entries` | `byte3_low`, `byte3_bit4`, `byte3_bits5_6`, `byte3_bit7`, `byte4` | `channel_type`, `location`, `target_gpu`, `flags` |
| `thermal_channel.header` | `unknown` | `primary_channels` |
| `fan_policy.entries` | `bit0_clear` | `controls` (text) |
| `fan_cooler.entries` | `tach_rate` | `tach_pulses_per_revolution` |
| `clock_programming.entries` | `flag_bit7` | `ov_oc_enabled` |
| `voltage_policy.entries` | `byte0`, `pair`, `index_a`, `index_b`, `word5` | `name`, `voltage_domain`, `master_domain`, `slave_domain`, `slave_minus_master_*`, `intermediate_settle_us` |
| `voltage_device.entries` | `byte7` | `ext_device_index` (`null` for 255) |
| `voltage_map.variables` | `flags.bit0` | `flags.default_when_version_differs` |
| `bit.P` | `public_pointers` 0x74 to 0x8c | `fields.lpwr_*_table_ptr` |
| `voltage_map.equation_type_counts` | `type 4` | `quadratic, fixed point` |

## Limits

- No card ran with the calculated memory or voltage values. They say what NVIDIA's driver writes, not that a card is stable with it.
- The memory switch does not have HBM, and [memprog.md](memprog.md) lists the registers that are missing.
- On Kepler the new names of the topology fields come from the same table version on later chips; the Kepler firmware was not read for them.
- An inventory of version 0.14.0 must be built again.
