# Board tables: GPIO, thermal, fan, DI/DT, voltage policy, power topology and leakage, straps, DCB 4.3, init scripts (from 0.5.0)

Decoders added in 0.5.0 and their evidence. Every section carries evidence keys (`vbioslab/evidence.py`). The
status `read` means that the stock 580.178.04 function was read (Ghidra, read-only) for this release. No nvdriver
record of it exists; this file is the record (see "Layers" in the README). Field names come from NVIDIA public documents where those name the field;
otherwise fields are named by offset (`d8` = the dword at +8). Unknown fields stay raw as `[offset, width, value]`.

## 1. DCB GPIO Assignment Table (`gpio`, module `gpio.py`)

The pointer is DCB header +0x0a (16-bit), or the 32-bit field at +0x0c of a DCB 4.3 header.

| Item | Rule | Evidence |
|---|---|---|
| Header | version, header size, entry count, entry size; +4 u16 external GPIO master table pointer (header >= 6) | stock `_nv059910rm` reads `"4b1w"`; DCB 4.x spec |
| Entries | at pointer + header size + i x entry size; function 0xff = unused (counted, not listed) | `_nv059910rm` |
| 4.0 (4-byte) | pin bits 0..4; **no pin when bits 16..18 = 1** (stock); input bits 5..7, output bits 16..18, init bit 24, bits 25..26, off data / enable bits 27 / 28, on data / enable 29 / 30, PWM bit 31 | `_nv059910rm` (`"1d"`), envytools gpio.c |
| 4.1 (5-byte) | pin bits 0..5, **no pin when the I/O type bit 6 is set** (stock); init 7, function 15:8, output HW select 23:16, input HW select 28:24, GSYNC 29, PWM 31; byte 4: lock pin 3:0 (0xf = none), off data / off enable / on data / on enable bits 4..7 | `_nv059910rm` (`"1d1w"`), DCB 4.x spec Table 3 |
| 3.0 / 3.1 (2-byte) | line 0..4, function 5..10 (0x3f = unused), off / on state 11..12 / 13..14, PWM 15 | public layout only (envytools, nouveau) |
| Function names | `function_name` = DCB 4.x specification short name; `function_envytools` = envytools `bios.h` name | public layout |
| `hotplug_pins` | pin of the GPIO functions Hotplug A..G (0x07, 0x08, 0x51, 0x52, 0x5e, 0x5f, 0x60) | spec; nvdriver master `hpd_slot_for_gpio_func` |

Stock reads 6 bytes per 4.1 entry (`"1d1w"`) even when the entry is 5 bytes; byte 5 is not used. Entries of 6
bytes (TU106) keep byte 5 raw. Version 0x42 (open-gpu-kernel-modules `rom_nvswitch.h`, NVSwitch) is reported as
unsupported.

Function-name disagreements between the NVIDIA specification and envytools (both kept in the output):
0x0c "DAC 1 select" / `TVDAC_0`; 0x10 "Thermal and external power detect" / `ATX_POWER_BAD` (nouveau
`THERM_EXT_POWER_EVENT`); 0x28 "DAC 0 select" / none; 0x2d "RSET HDTV select" / `TVDAC_1`; 0x44 reserved /
`SLI_SENSE_1_ALT`; 0x47, 0x48 not in the specification / `HD_DONGLE_STRAP_0/1`; 0x4c "Power alert" /
`ATX_POWER_BAD_ALT` (nouveau `POWER_ALERT`); 0x79 "External power emergency" / `ATX_POWER_LOW`; 0x7a "NVVDD PSI"
/ `ATX_FORCE_LOW_PWR`; 0x82 reserved / `VID_PWM1`.

nvdriver master `rom_dcb::DcbGpioEntry::decode_v41` reads the same bits as stock but names byte 4 bits 0..3
`input_hw_enum` (specification: lock pin) and bit 29 `output_hw_enum` (specification: GSYNC); it does not read
the input HW select (bits 24..28).

## 2. Thermal tables (module `therm.py`)

On Pascal and Volta 'P'+0x10 (the older thermal table, decoded since 0.2.0) is zero. The thermal configuration
is in five tables that first appear on Kepler (GK110 and a few GK104 / GK107 images) and are on every Maxwell,
Pascal and Volta image: Thermal Device (+0x14), Thermal Channel (+0x48), Thermal Adjustment (+0x4c), Thermal
Policy (+0x50; also on most Kepler images) and, from GP102 on, Thermal Monitor (+0x94). The stock
BIT parser `_nv037435rm` stores these 'P' version 2 dwords (and +0x3c, +0x40, +0x70) and one getter per field
returns each, with the expansion adjustment (`bit-P-board`).

| Table | Stock parser | Decoded |
|---|---|---|
| Thermal Device 0x1X | `_nv000264rm` -> `_nv013051rm` | header > 3; entry <= 3 bytes: `"3b"` (stride 3), else `"3b2d1w1d"` (17 bytes read at each entry; with an entry of 4..16 bytes the read runs into the next entry, as stock does, and the section has a `note`). Byte 0 class -> stock type by the byte table at 0x05d693a0 (01..05 -> 1..5, 20, 21 -> 6, 7, 40..46 -> 8..0xe, 60 -> 0xf, 70..73 -> 0x10..0x13, others: entry skipped). Byte 1: I2C device index for stock types 9, 0xb..0xe; stored for 2, 0x10, 0x12; flags (bits 0..2) for type 1 with 17-byte entries. Byte 2 is not used. Stock types 6, 7, 8, 0xa, 0xf fail the whole parse (status refused). |
| Thermal Device 0x2X | `_nv013052rm` | header >= 10 (`"6b2w"`: byte 4, byte 5 flags bits 0..2, words 6, 8); entry >= 12 (`"2b1w2d"`): class 1, 2, 3, 4, 7 -> stock types 0x14..0x17, 0x1a. Positional only. |
| Thermal Channel 0x1X | `_nv000263rm` | header >= 4; header < 9: stock reads no channel (refused); header bytes 4..8: `primary_channels`, the first channel of each of the five types (255 = none); entries `"5b"`: class 1 only (others skipped), byte 1 thermal device index (cross-checked: `device_class`), byte 2 provider index, byte 3: bits 3:0 `channel_type` (GPU_AVG, GPU_MAX, BOARD, MEMORY, PWR_SUPPLY), bit 4 `location`, bits 6:5 `target_gpu`, bit 7 must be 0; byte 4 `flags`, bits not known. Names: two public headers (evidence `therm-channel-names`). `nvx-pascal` compares them with control 0x2080853a. |
| Thermal Channel 0x2X | `_nv000263rm` | header >= 9 (`"5b2w"`), entry >= 14 (`"2b3d"`), types 1..4; flag bit 0 = dword 6 used, bit 1 = dword 10 as two s16. |
| Thermal Adjustment 0x1X | `_nv000261rm` | header >= 4; entries `"1b2w"`: channel index, then `scale` (+1) and `offset_c` (+3), both signed 8.8. The scale is 1.0 in every image; stock adds the offset as a signed number after the scaling (`_nv016161rm`); nvdriver master reads both as 8.8 and adds the offset to a temperature. Offsets here: 0 to 17 degC. |
| Thermal Policy 0x10 | `_nv000267rm` -> `_nv013046rm` | header >= 6, fields by size (byte 4, 5, 6, word 7, byte 9, byte 10 bits 0..1); <= 16 entries; entry >= 0x18 (`"2b3w4d"`, `"5d"` from 0x1c, `"8d"` from 0x28). Class 1 used, 0 and 2 skipped, others fail. Policy types 1 to 4; 0 and 5 to 7 fail. Every temperature is in 1/32 degC. What each field does: [thermal-fan.md](thermal-fan.md). The names are stock's: control 0x2080852a gives +4, +2, +6 as minimum, default and maximum (`limits`, section 9). |
| Thermal Policy 0x20 / 0x30 | `_nv013047rm` / `_nv013048rm` | located; unsupported (no corpus table). |
| Thermal Monitor 0x1X | `_nv000265rm` | header >= 4, entry >= 2; `"2b"`: class (< 0xc: stock type class + 1; else skipped), byte 1. |

envytools prints the Thermal Device entries (`class_id`, `i2c_device` = byte 1, `flags` = byte 2) and only the
header of the other tables. Stock does not use byte 2 of a device entry.

## 3. Voltage Policy (`voltage_policy`, P+0x70, module `pwrtables.py`)

Stock `_nv000276rm`. 0x1X: header >= 4; header byte 4 is read but not used (the parser stores 0 before the
re-read); 0x2X reads 4 header bytes, so byte 4 is not read; entry >= 9: `"1b2d"`, 0x11..0x12 `"1b4d"`, >= 0x13 `"1b4d1w"`. Type = byte 0, 1..5 used, others
skipped. Type 1: byte 0 of +1. Type 4: byte 0 of +1, low 16 bits of +5, dwords +9, +13. Types 2 and 3: bytes 0, 1
of +1 as a pair; bytes 2, 3 of +1 as two indices (0xff -> 0xffff), or with entries >= 0x13 extended by the bytes
of the word at +17 (no 0xff rule); type 2 adds the low 16 bits of +5. Names (NVIDIA nvgpu): type 1 `voltage_domain`; types 2 and 3
`master_domain`, `slave_domain` and the equations of the least and largest difference between them; type 2 `intermediate_settle_us`.
`slave_minus_master_mv` is the value of both equations. Type 3 becomes type 2 when the registry key
`RMConvertSplitRailSingleStepToMultiStepWAR` is 1. Type 5: +1 is a mask. 0x2X: entry >= 5 `"1b1d"`, types mapped
by `[7, 5, 8, 1]` (.rodata 0x05d698b0); types >= 4 map to 0xff. Types 4 and 5 and the 0x2X types have no public name.

## 4. Power Topology (`power_topology`, P+0x3c)

Which supply or rail each power channel measures, and how. The policies of the Power Policy table work on these channels ([power-policy.md](power-policy.md)).

Stock `_nv000257rm` -> `_nv013044rm` (0x1X) / `_nv013045rm` (0x2X). Header byte 4 = **relationship entry size**, byte 5 = relationship count; the
relationship entries follow the channel entries. Channel entry >= 0x12 (`"2b4d"`; 0x2X: `"2b5d"` from 0x16, `"2b6d"` from 0x1a); <= 32 channels and
relationships; relationship size >= 6 (`"2b1d"`; 0x2X: `"2b6d1b"` from 0x1b, `"2b11d"` from 0x2e). The names of rails, kinds and relationships are those of a
public header that was made from NVIDIA's Windows driver (evidence `ptopo-rails`).

| Channel field | Bytes | Meaning |
|---|---|---|
| `type`, `kind` | 0 bits 3:0 | 0 skipped, 1 sensor, 2 summation, 3 estimation, 4 P-state estimation (0x2X), 5 sensor aligned to the client (0x2X). Stock 0x2X also builds 6 and 7; no image has them |
| `rail`, `rail_name` | 1 | supply or rail. 0x2X: 0x00 to 0x37 or 0xa4 to 0xff. 0xf5 `INPUT_TOTAL_BOARD` is the channel of the whole board (`total_board_channel_index`) |
| `fixed_voltage_uv` | 2 | voltage for the calculation. 0x2X uses it for types 3, 4 and 7 only; for the others it is `voltage_uv_not_used` |
| `power_slope`, `power_offset_mw` or `current_slope`, `current_offset_ma` | 6, 10 | correction, slope 4096 = 1.0. 0x1X: the power. 0x2X: byte 0 bits 5:4 = 0 the current, 1 the power. An estimation has the offset only: this is its value |
| `sensor_index`, `provider_index` | 14, 15 | types 1, 5: entry of Power Sensors and its input |
| `relationship_range` | 14, 15 | type 2: first and last relationship. The channel is the sum of them |
| `pstates` | 14, 18 | type 4: two P-states, each with a power in mW, or with an `index` if byte 22 bit 0 is 1 |

| Relationship field | Bytes | Meaning |
|---|---|---|
| `type`, `kind`, `channel_index` | 0, 1 | channel that the relationship reads |
| `weight` | 2 | type 1: signed, 4096 = 1.0. -1.0 subtracts a channel |
| `total_phases`, `static_phases`, `balance_policy_relationships` | 2 to 5 | type 2: phases of the regulator, and first and last policy relationship that moves phases between two supplies |
| `balance_policy_relationship`, `primary` | 2, 3 bit 0 | type 3: policy relationship with the PWM that divides the power, and which of the two sides |
| `coefficients`, `regulator_type` | 2 to 25, 26 | type 4: loss of a regulator, six signed numbers |

Types 6 and 7 (0x2X) have raw names. Type 7 channels read a third table (header byte 14 = entry size >= 9, byte 15 = count) after the relationships
(`"1b2d"`). A 0x2X entry below 0x16 bytes does not have bytes 18 and up; stock uses 0 (`short_entry`).

Example, a Tesla P40: the slot limit of 66 W works on channel 3, `INPUT_PEX12V`, which is input 0 of an INA3221. The connector limit of 240 W works on channel 4,
`INPUT_EXT12V_8PIN0`, the sum of inputs 1 and 2. The board limit of 250 W works on channel 0, the sum of these three inputs.

`nvx-pascal` compares the whole table with the driver's answer to control 0x2080a612 ("power topology").
Result on 1 January 2027: equal for the boards in the table of [nvx/README.md](../nvx/README.md), and for a made 0x2X table (`topology2` in `tests/power_tables.py`) with
19 channels and 10 relationships of types 1 to 4, also signs and slopes that no board has. Without a PMU that runs, stock leaves the monitor off: the run sets the enable byte
(Pmgr + 0x5a1) by hand. For the made table the driver's own start of the monitor fails (status 0x1f); the reply has its channels and relationships all the same. Channel type 7 and relationship types 6
and 7 were not run.

The PMU of GM107 multiplies the power of a 0x1X channel by the slope, rounds to nearest, adds the offset in mW and turns a result below 0 into 0 (0x13b67).
A Tesla M10 agrees: -460 mW for each of two inputs, +6 W for the board ([nvdriver #5322](https://github.com/nvdriver/nvdriver/pull/5322)). The firmware of
Kepler, which has the same table version, was not read for this.

## 5. Power Leakage (`power_leakage`, P+0x40)

Stock `_nv000253rm`. Header >= 5, byte 4 & 7 stored (use not traced), <= 32 entries. 0x1X: entry >= 0x15
(`"1b2w4d"`, `"5d"` from 0x19, `"6d"` from 0x1d), type = byte 0 & 0xf: 0 skipped; 1: words 1, 3, **dwords 5, 9,
13 are IEEE-754 floats** (stock converts them to unsigned 20.12 fixed point), dword 17; 2: the same fields raw;
3, 7: d5, d9, halves of d13 (7: low byte of d17); 5, 8: words, d5..d17, halves of d21 (8: low half of d25); 6: d5.
Types 4 and 9..15 fail the parse. 0x2X: entry >= 0x19 `"1b6d"`, types 1..3.

**Type 3 is not leakage.** Stock scales a value with clock and voltage (`_nv015562rm`): value (+9) x target clock (+15) / reference clock
(+13) x (1 V / reference voltage (+5)) squared. `reference` gives these four numbers. That the value is
a power was an inference from the formula. From 0.13.0 it is read: on Maxwell and Pascal types 3 (scale), 2 and 5 (leakage) feed the
power counter in the GPU, in mW or mA ([power-counter.md](power-counter.md)). Type 7 has the same four fields; its use was not read.

## 6. DCB 4.3 header (`display`, module `dcb43.py`)

Stock `_nv000066rm` (and nvdriver master `rom_dcb::parse_header`): version 0x43 reads `"4b8d1b4d"`: version,
header size (must be > 0x34), entry count, entry size, then 32-bit CCB, signature, GPIO, input devices, personal
cinema, spread spectrum, I2C devices and connector pointers, the flags byte at +0x24, and 32-bit HDTV, switched
outputs and two patch pointers (names of the last two from `rom_nvswitch.h` `display_patch` / `connector_patch`).
Versions 0x40..0x42 keep the 16-bit layout (`"4b1w1d6w1b"` plus `1w` / `2w` / `2w2d` by header size); the header
fields are now reported under `display.header.fields`. Device entries, connector and CCB tables of a 4.3 DCB are
read with the 4.x layouts: no image with DCB 4.3 is known, so this is not checked.

`board_xref` lists, per DCB output: connector index and type, CCB index and its I2C / AUX port, the connector's
hotplug lines (A..G from the connector entry) and the GPIO pin of each line (`gpio.hotplug_pins`).

It also gives what stock makes of each output:

| Field | Meaning | Stock code |
|---|---|---|
| `display_id` | the display ID mask that all display controls of the driver use for this output | `_nv021849rm`, `_nv023469rm` |
| `or_type`, `or_index` | the output resource: DAC or SOR, and its number (lowest bit of `or_mask`) | control 0x73028b |
| `protocol`, `protocol_code` | RGB_CRT, LVDS_CUSTOM, SINGLE_TMDS_A / _B, DUAL_TMDS, DP_A / DP_B with the published number | control 0x73028b |
| `dp_max_lanes`, `dp_max_link_mbps` | DisplayPort limits of the board entry. Boards up to Kepler hold a lane mask (15 = 4 lanes), later ones a count | `_nv021797rm`; the mask: nouveau |

**Order of the display IDs.** A CRT gets the first free bit from 0, every other output the first free bit from 8. Stock
goes through the outputs in this order: (1) outputs without a CCB port (index 15), in DCB order; if there are none (a
CRT does not count), the LVDS outputs; (2) port by port, in DCB order within a port; (3) DisplayPort on an external
chip, port by port; (4) virtual outputs. So the ID follows the port, not the place in the DCB. Stock makes no display for
a WFD output or an output with `location` 1: `display_id` is null. Driver 580 does not support chips before Maxwell. For these,
`display_id_note` says that the rule is an assumption.

Two things that a VBIOS image cannot tell are not applied: on some notebooks stock removes internal panels that the
system firmware does not list (`_nv060138rm`), and on some HP machines it removes LVDS entries (`_nv021802rm`).

Checked against stock run offline: 49 GM107 images, 163 outputs, all equal. The orders that no image uses were checked
with five patched copies: a TMDS output or a CRT without a port, LVDS with and without such an output, and DisplayPort
on an external chip (location 2). All equal. With a sixth copy, a TMDS output with location 1, stock made no display at
all, also not for the other outputs; the reason is not known. Of 1,011 images with outputs from all generations, only
WFD outputs have location 1.

## 7. Initialization scripts (`init_scripts`, module `initscript.py`, command `initscripts`)

BIT 'I' (16-bit pointers; names from the NVIDIA BIT document and `rom_nvswitch.h` `NVSWITCH_BIT_NVINIT_PTRS`).
The script table is a list of 16-bit script pointers up to the first zero (nouveau `init_script`; stock
`_nv000283rm` walks it the same way). Each main script, and every script reached by SUB_DIRECT (0x5b), SUB (0x6b),
JUMP_DIRECT (0x5c) or JUMP (0x6a), is framed opcode by opcode.

- **Never executed.** The walker reads an opcode byte and its count fields only; it never evaluates conditions or
  follows a condition. `initscripts` reports script offsets, byte and opcode counts, the end reason, a SHA-256 of
  the opcode sequence and the names of stop opcodes. `initregs` separately lists static privileged-register
  operands named in scripts, including opcode offset, role, register address, static mask/data and whether an
  earlier condition opcode could skip it. It does not evaluate that condition. Strap-indexed operands retain all
  inline strap values. The generated `devinit_layouts.py` table records operand meanings and is regenerated from
  NVIDIA's `devinit.xml` with `tools/gen_devinit_operands.py`; the XML is not read at runtime. Fields for VGA I/O,
  indexed CRTC/SR, I2C, TMDS, DP AUX and PLL IDs are excluded and counted separately as `other_operands`.
  `layout_mismatch` names any framed opcode whose fixed-part size disagrees with STOCK_FMT; no operands are
  emitted for that opcode. `offset` is relative to the PCI image; `file_offset` includes any prefix such as NVGI.
- The MCP `vbios_initregs` tool paginates records with `offset` / `next_offset`, defaults to `limit=200`, and accepts
  `format="tsv"`. Replies include per-script completeness and stop locations, a top-level `complete`, and separate
  read-only and write-only counts and 4 KiB block counts alongside combined counts. `call_path_conditions` records
  condition-table rows along SUB/SUB_DIRECT/JUMP paths (including INIT_NOT negation); in-script conditions remain
  separate. No condition is evaluated. Strap-indexed values include their strap indices. Condition-table rows at or
  above 16 MiB BAR0 are flagged `suspect_register`; `condition_table_bound` reports the bounded range used.
- Copy writes (0x90 and 0x96) use role `copy` and retain source-register and devinit.xml shift/mask operands. They do
  not claim a value observed in hardware.
- **Condition table.** BIT 'I' word 3 points to 12-byte `{register, mask, value}` rows. `INIT_CONDITION` (0x75),
  `INIT_POLL_NV` (0x56) and `INIT_POLL_NV_COND` (0xb1) reference rows by condition id; each reference emits a
  `read for condition` operand, and `kind: condition_table` emits every row from zero through the highest id
  referenced by a stock-framed script, including gaps. The range follows the highest referenced id because BIT
  'I' has no table length. Every row is bounded by the first PCI image and file length; truncated/unavailable
  ranges are indicated by `summary.condition_table_status`. The I/O condition table names VGA ports, so it is
  excluded. Stock evidence: R580 `_nv013060rm` at `0x063d64c0` dispatches these opcodes to `_nv037447rm` at
  `0x063d6040`; the helper takes the table base from interpreter state `+0x6c`, indexes a `3d` (12-byte) row,
  reads its register and compares `(read & mask) == value`.
- **Lengths** come from the stock decoder `_nv013017rm`: the per-opcode reader format table at 0x05d680c0 (opcodes
  0x31..0xb5, default `"b"`), plus its variable part (for example 0x4c: 3 x byte 3; 0x8f: byte 6 x strap count x 4;
  0xaf: (byte 1 + 1) x byte 2 x 4; 0xa0: 8 x byte 3). The interpreter `_nv013060rm` advances by the format size
  plus that extra. Strap count = BIT 'M' memory strap data count (nouveau `nvbios_ramcfg_count`).
- 0x3a GENERIC_CONDITION in the driver: 3 bytes for condition ids 0, 1, 2 and 7; otherwise it skips byte 2 more
  bytes (as nouveau does for an unknown condition).
- Opcodes in the decoder's default format are accepted as one byte only when NVIDIA `devinit.xml` gives them no
  parameters (0x8b..0x8e, 0x9e, 0xab, 0xad, 0xae). 0xb3 ZM_ALTERNATING16_I2CREG is framed by the public layout
  (`devinit.xml` and envytools agree: 4 + 3 x byte 3); stock does not frame it.
- **The interpreter that runs at boot.** From Maxwell 2 on, the scripts do not run in the driver but in NVIDIA's devinit
  program, which is plain code in the image (BIT 'p', application 4). Its data has an opcode table: for each opcode the
  operand format and the handler. `initregs` gives this table as `boot_interpreter`. All 125 distinct programs of the
  collection (649 images, GM204 to GV100) decode. Their 45 opcodes have the same fixed length as the driver's table, with
  two differences of form (0x4e, 0x5e and 0xb4 on Volta read a part of the same operands later), and no script of
  these images has an opcode that its own program does not know.
- **0x3a GENERIC_CONDITION at boot.** The driver knows the ids 0, 1, 2 and 7 and skips the block of any other. The boot program of
  Pascal knows other ids. `initregs` therefore goes into these blocks when the opcodes fill the block exactly and end in RESUME
  (all blocks of the collection do), and gives the condition as `generic_id` and `test`:

  | Id | The block runs if |
  |---|---|
  | 8 | the fuse words 0x21c38 + 4n are 0 for all n below [0x22430] |
  | 9 | the same for 0x21d70 and [0x22438] |
  | 10 | the same for 0x21dbc and [0x22430] |
  | 11..17 (GP100 scripts only) | the HBM code in the fuses (bit 0 of the 17 words 0x21f30 down to 0x21ef0, & 0x7f) is 0x02, 0x41, 0x51, 0x11, 0x52, 0x12, 0x00 |

  The program of Volta skips every block, and no Volta script has one.
- **0xb2 (Volta)** is an access to the HBM test port, and only the boot program knows it. Operands: mask dword (bit = group
  of the memory row), instruction, bit count, item count; each item has a flag byte (bit 7 = all stacks, else bits 5:0
  = stacks), a second byte and the data in dwords. Length: 8 + items x (2 + 4 x ceil(bits / 32)), 22 bytes in all images we have.
  They use instruction 0x12 with 72 bits: the program reads the lane repair of each HBM channel and writes it
  to the lane registers from 0x9011b4. For instruction 0x0b it writes the data to the HBM.
- A script ends at INIT_DONE (0x71) or where the interpreter returns (0x6c, 0x66..0x68). Any other opcode
  without an established length stops the walk; the script and the section are then `partial` and
  `stop_opcodes` names the opcode. Jumps do not end the linear walk (envytools does the same).
- **Bounds** (vbios-lab limits, not stock rules): each distinct script start is walked once (a start shared by
  several main scripts or calls is reused); at most 256 main and 256 called scripts, 20000 opcodes per script and
  200000 opcodes per image. A script cut by a limit is partial; when the image budget is used up the section has
  `opcode_budget`.
- `stock_interpreter_rejects` lists framed opcodes for which `_nv013060rm` returns an error (0xffff, or 0x56 for
  0x34, 0x4a, 0x4b, 0x79). On Pascal and later the scripts run in the PMU devinit firmware, not in this
  interpreter (inference from the opcodes the interpreter rejects, which Pascal and Volta scripts use).

`python3 -m vbioslab initscripts A [B]` prints the framing of one image, or of two images and their comparison:
main scripts by index, same sequence or not, difflib change counts, the first differing opcodes (names only) and
the per-opcode count difference.

`python3 -m vbioslab initregs FILE` prints JSON records and a summary (write count, distinct registers, 4 KiB
blocks, role counts, excluded-operand count, condition-table status and layout mismatches). Add `--tsv` for one
row per operand; both formats include image-relative `offset` and absolute `file_offset`.

MCP `vbios_initregs_vs_trace(image, chip, trace?)` compares every static write record with observed stock BAR0
events. It reports written-match, written-diff, read-only and not-seen rows, the first matching write's trace
segment, lost-event context for not-seen registers, and per-register and per-block summaries that keep every
status a register's rows have (see `vbios_initregs_vs_trace` in [mcp-tools.md](mcp-tools.md)). JSON separates
static firmware evidence, observed trace programming and inference. Masked writes compare bits controlled by
`R=(R&mask)|data`; strap-indexed rows identify the matching strap value when one appears in the trace.

Stock framing intentionally skips the bytes inside an unknown `GENERIC_CONDITION`. This can differ from envytools
`nvbios`, which continues decoding opcodes there: on the Dell Tesla P40, its linear decode shows a
`ZM_REG_SEQUENCE` at image offset `0x91d6` after `3a 0a 1f`, and another at `0x9204` after `3a 09 1f`, while
STOCK_FMT framing skips those blocks. Those sequences are not reported as operands because the stock-framed
walker never visits them.

On that Dell Tesla P40 ROM, envytools `nvbios` (run after removing the first `0xa00` bytes) lists 927 distinct
register addresses. `initregs` covers 919; its set is a subset with no extras. The eight remaining envytools
addresses are `0x21970` through `0x21984` (six sequential dwords) and `0x219cc`, `0x219d0`. They are in the two
`ZM_REG_SEQUENCE` blocks named above; the first block's other four dwords already occur elsewhere in the stock
framing. `COPY_NV_REG` and `COPY_ZM_REG` source addresses are included as read operands, matching the source and
destination references printed by `nvbios`.

Opcode-length disagreements with envytools and nouveau (stock followed):

| Opcode | Stock | envytools / nouveau | devinit.xml |
|---|---|---|---|
| 0x59 | IO_RESTRICT_PROG_WM, 15 + 4 x byte 6 | 7 (PLL_INDIRECT) | as stock |
| 0x34 | 12 + 2 x byte 7 | same (nouveau) | 10 + 2n |
| 0x3a | 3, or 3 + byte 2 for an unknown condition | 3 + byte 2 always (nouveau) | 3 + block |
| 0xa0 | 5 + 8 x byte 3 | not known | 5 + 4n |
| 0xa3 | 8 + 2 x byte 3 | not known | 5 + 2n |
| 0x66..0x68, 0x6c | end of script | 1 byte, continue | 0x6c ends |
| 0xb2 | rejected (error); boot program of Volta: 8 + items x (2 + data) | 22 (envytools, "TO CONFIRM") | not listed |
| 0xb6 | rejected (error) | 6 (envytools, "TO CONFIRM") | not listed |

## 8. Tables decoded from 0.9.8 (module `boardext.py`)

| Section | Pointer | Stock reader | Decoded |
|---|---|---|---|
| `pstate_memory_clock` | P+0x54 | `_nv013090rm`, `_nv013033rm` | 0x10: per P-state the memory clock in MHz for each strap (bits 13:0). Only kind 3 is used by stock. The strap is read on the board, after translation by the BIT M strap table |
| `fan_cooler` | P+0x58 | `_nv013029rm` | 0x10: duty limits, tach and PWM GPIO function, PWM Hz, RPM limits, hold time, speed loop ([thermal-fan.md](thermal-fan.md)) |
| `fan_policy` | P+0x5c | `_nv013030rm` | 0x10: cooler, sampling time, filters, three points of temperature (1/32 degC), duty and RPM, fan stop, thermal channel ([thermal-fan.md](thermal-fan.md)) |
| `fan_test` | P+0x64 | `_nv000201rm`, `_nv013324rm` | 0x1X: cooler, duty |
| `didt` | P+0x60 | `_nv000194rm`, `_nv033628rm` | 0x10: five control words and five data words. Stock writes one control word and then **all** five data words for each of five units (SM, TEX 0..3): `writes`, in this order, on GM107 / GM108. Bytes 2 and 3 count words, so the table is header + 4 x (byte 2 + byte 3) bytes. 0x20: entries of a type and two dwords |
| `noise_aware_pll` | C+0x0e (version 1, 16-byte token) | `_nv000300rm`, `_nv013085rm` | 0x10: clock domain and two frequencies in MHz; stock uses an entry only for GPC2CLK (domain 0 on GM107); 0x20: id of the PLL limits table, slope and offset (signed) of the scale with which that PLL follows the voltage (GM20x). The table name is an inference |
| `virtual_straps` | V+0, V+2, V+4 (dwords in version 2) | `_nv000354rm`, `_nv000919rm` | each strap field: register, low and high bit; each register: kind, width, index register. Field 0 = crystal, field 5 = memory strap. The value itself is on the board, not in the file |
| `dp_info` | d+0 | `_nv049179rm` | 0x40..0x42 (the only versions that stock takes: `_nv021843rm`): output type, mask, scripts, link compare pointer, level set; level rows (post cursor, drive current, pre-emphasis, TX pull-up). Names from nouveau |

The voltage device table 0x10 (Pascal, Volta) has two regulator types. Type 2 is a PWM: `pwm_frequency_hz`. Type 1 has voltage
select pins and no PWM: `vid` gives the pin mask, the codes of the lowest and highest voltage (voltage = base + code x step, the
step can be negative) and the GPIO function of each pin. Rail 0 uses VSEL0..7; rail 1 uses functions 0xbb..0xc2. Stock:
`_nv000275rm`, `_nv059995rm`. Example: both rails of the P100 SXM2 have type 1, 487.5 to 1200 mV in steps of 6.25 mV.

The voltage device table (P+0x0c, 0x50) also gives `settle_us`: stock waits this time after it changes the voltage
(word +0x1b; byte 5 x 64 with a header below 0x1d bytes).

## 9. Board limits (`limits`, module `limits.py`)

`limits` gives the power limit and the temperature limits of a board in one form from Kepler to Volta. Other generations get `absent`.

| Field | Meaning | Stock 580.178.04 |
|---|---|---|
| `power_mw` | `min`, `default`, `max` of the policy entry that the power policy header names (byte +9 in version 2.x, byte +10 in version 3.x); these are the numbers of a power-limit slider | control 0x2080a61c (`_nv058595rm`) |
| `supply_limits` | the limit of each supply or rail: every policy in use with a limit below 1,000 W or 1,000 A, with the `rail` that its power channel measures (slot, each connector, core rail), and `min`, `rated`, `max` in `_mw` or `_ma` | the tables of [power-policy.md](power-policy.md) and section 4; unit: inference |
| `power_note`, `temperature_note`, `protection_note` | why a limit is missing. With index 0xff (most notebooks) stock answers "not supported" | the same control: 0x56 |
| `temperature_c` | per used thermal policy: `min`, `default`, `max` target | control 0x2080852a (`_nv058653rm`, `_nv059230rm`, reply `_nv016327rm`) |
| `slowdown_c`, `shutdown_c` | the temperature at which the card slows down for protection, and at which it switches off (Maxwell to Volta); `nvidia-smi` shows them as GPU Slowdown Temp and GPU Shutdown Temp | control 0x20808546 |

The `default` temperature is the target that the driver holds. A second policy with three equal values is a fixed limit that a user cannot move.

**Slowdown and shutdown** are in no table. The init scripts write one register per thermal event (0x20700 + 4 x event)
and the enable bits (0x20798), and stock reads them back.

- **Maxwell:** whole degC in the low byte. Event 3 is the shutdown temperature; the lowest of the enabled events 4 to 8 is
  the slowdown temperature. The scripts first write values for the hotspot and then take a number of the board off. On
  GM20x and some GM108 boards the script then replaces event 3 with a value of the card if a condition holds. For these
  boards `shutdown_c` is null, and `shutdown_unless_card_c` has the value for the other case.
- **Pascal and Volta:** a signed number of 1/256 degC in bits 3..16, and a sensor number in bits 20..23. The shutdown
  temperature has its own register, 0x20054. The slowdown temperature is the lowest of events 3, 5 and 6. If the sensor is a
  hotspot, stock takes an offset off, so that the number compares with the GPU temperature. On GP100 to GP108 the offset
  is register 0x204a0, which an init script writes too, and the shutdown register needs none. On GV100 the offset is
  word +7 of the thermal policy header (1/32 degC), for both; for the board numbers G500-0200, G500-0201, G503-0200,
  G503-0201 and G503-0202 with a build number below 0x01573ccf it is 15 degC.

A register that a script writes only under a condition, or in a way that depends on the card, gives no value. Compared with
published output of stock's `nvidia-smi`: GTX 1080 and GTX 1070 slowdown 96, shutdown 99; P106-090 98 and 101. For a GTX 750 Ti
(96 and 101) the registers are those that a recording of that card shows. There was no offline run of stock: the
control needs a running PMU.

Checked against stock run offline with GM107 images: power on 49 images (28 with a limit, all equal; 21 with index 0xff, all
"not supported"), temperature on 44 images, 67 policies, all equal (5 more images gave no answer: the offline start of another part stopped). The other generations use the same table versions; they were not run. On the
Kepler to Volta images of the corpus every row has min <= default <= max, except the power entry of three Kepler images,
which holds zeros.

## Comparison with envytools nvbios

Where envytools decodes the same structure (GPIO entries; Thermal Device entries; the init-script table and the
opcode sequence of every script it prints) the fields agree except in these classes, all of which follow stock:

- GPIO pin: stock gives no pin for a 4.1 entry with the I/O type bit set (lock pin) and for a 4.0 entry whose
  bits 16..18 are 1; envytools prints the line number.
- GENERIC_CONDITION with an id that no interpreter knows: the block is skipped here (3 + byte 2); envytools reads 3 bytes
  and walks into it. `condition_blocks_skipped` counts these per script.
- 0xb6 (Turing): envytools frames it (6 bytes, "related to"); the stock interpreter rejects it and the walk here stops.
- GPIO 3.0 behind a DCB 3.0 header is read by envytools; vbios-lab does not decode DCB 3.0 (no GPIO section).

## Known limits

- Thermal Device / Channel 0x2X are positional; Thermal Policy 0x20 / 0x30 are not decoded; no corpus image has
  them.
- Units are given only for the fields named in sections 2, 4, 5 and 8. Voltage-policy fields have none.
- Section 8 was read in the paths that stock takes for GM107, and the images of every generation decode with it. For chips other
  than GM107 the use of a field was not checked. The DI/DT registers are given for GM107 / GM108 only.
- DCB 4.3: header from stock; sub-tables behind its 32-bit pointers use the 4.x layouts unchecked.
- Init scripts: the walker frames opcodes and does not execute/evaluate scripts; `initregs` adds
  static privileged-register operands and the referenced condition-table range. The boot-script segment
  ('I' +0x18), macros, and the performance settings script ('P'+0x1c) are not walked. Condition-table length is
  inferred from the highest condition id in framed scripts. 0xb6 remains unknown.
- Kepler: every rule above is R580's; each Kepler section carries `r470_note` (not `board_xref`, which is an
  inference cross-reference). R580 rejects the Kepler leakage
  type 4 entries (GK106 / GK107), so those tables are refused.
