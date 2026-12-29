# vbios-lab 0.9.8 release notes

The faults were found by following every byte of one GM107 image (EVGA GTX 750 Ti) through the stock driver 580.178.04.
Counts are for the 1,211 different images of the 0.9.7 index.

## What was wrong

**1. Shunt resistors for power sensors that have none.** `vbios_profile` read each entry of the Power Sensors table with
the layout of the INA3221. Stock does this only for class 1. An entry of class 2 (a sensor inside the GPU) got shunts, an
I2C device and a config word that do not exist: 20 / 0 / 48 mOhm on the GTX 750 Ti. Now these names are given for class 1 only
(570 images).

**2. The INA219 has one shunt, not three.** 0.9.7 took the config word and one more word as shunts. 130 entries were wrong,
and 56 images had the message "shunt above 100 mOhm" without a reason.

**3. BIT 'C' version 1, word +0x0e.** It was called the FIFO table. It is the noise-aware PLL table: stock reads clock
domains and MHz from it (511 images have it). `fifo_table_ptr` is gone; `noise_aware_pll_table_ptr` is new.

**4. `vbios_objvbios`, BIT 'C' version 1.** Three rows had a wrong field or offset and five rows were missing. The PLL pointer
is at OBJVBIOS+0x36c, not +0x370. See [objvbios-map.md](objvbios-map.md).

**5. `vbios_locate` named the wrong table.** For an address in a table without a decoder it gave the next lower table
that has one. It now uses every known pointer, and `in_table` gives the table that holds the address by its declared
size.

## What to rerun

- Results that name a shunt, an I2C device or a config word of a power sensor, unless the sensor is an INA3221.
- Results that use `fifo_table_ptr` of a 'C' version 1 token, or `vbios_objvbios` for such a token.
- `vbios_locate` answers that name a table with a large offset ("+ 0x24" and more).

## New

- **Eight tables**: `pstate_memory_clock`, `fan_cooler`, `fan_policy`, `fan_test`, `didt`, `noise_aware_pll`,
  `virtual_straps`, `dp_info`. Layouts, stock readers and limits: [board.md](board.md) section 8.
- **Units and meanings**, next to the raw values, which keep their names:

| Section | New fields |
|---|---|
| `thermal_policy` | `limit_rated_c`, `limit_min_c`, `limit_max_c`, `offsets_c`, `sampling_ms` |
| `thermal_adjustment` | `scale`, `offset_c` |
| `power_topology` (0x1X) | `fixed_voltage_uv`, `current_slope`, `current_offset_ma` |
| `power_leakage` types 3 and 7 | `reference`: type 3 is a value that stock scales with clock and voltage (probably a power), not leakage |
| `voltage.table` | `settle_us` (the wait after a voltage change), `pwm_duty_step` |
| `voltage_map` | `limit_entries`, `speedo_override` |
| `operating_points.cstep` | `step_code`, `step_flags` |
| `memory_tables.clock` | `script_list_ptr`, `script_count`, `script_index` (or `script_ptr` with a 16-byte header) |
| `memory_tables.train_pattern` | `values` (the same number as `modulo`) |
| `bit.M` version 2 | `train_table_ptr`, `train_pattern_table_ptr`, `partition_table_ptr` |

- The boost and CSTEP tables say that the MHz of clock domain 0 is twice the GPC clock on Kepler and Maxwell.

## Changes that a caller can see

- The pointers P+0x54, +0x58, +0x5c, +0x60 and +0x64 moved from `bit.P.public_pointers` to named fields.
- Sensor entries of class 2 and 3 have no `shunt_*`, `config` or `i2c_device_index`.
- The three BIT 'M' words above moved from `unknown` to `fields`.

## Upgrade from 0.9.7

1. **Corpus inventory: rebuild** (the version stamp changes). See README "Upgrade an existing installation".
2. The call-site index, the stock HAL cache, the Falcon index and the evidence caches are kept.
3. Restart the server (reconnect the client).

## Known limitations

- The meanings were read in the paths that stock takes for GM107. The layouts decode on all images with the same version
  byte, but for other chips the use of a field was not checked. The DI/DT registers are given for GM107 and GM108 only.
- The names rated / min / max of the thermal limits, "power" for leakage type 3, the meaning of fan policy flags bit 0,
  and the name of the noise-aware PLL table are inferences. The evidence texts say so.
- `dp_info` decodes versions 0x40 to 0x42. 89 images have 0x20, 0x21 or 0x30, which stock 580 does not read.
- `virtual_straps` and `pstate_memory_clock` need the strap value of the board. The file does not hold it.
