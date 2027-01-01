# Clock tables (from 0.5.0)

Module `vbioslab/clocks.py` has these decoders. It reads tables and nothing else. It does not evaluate a VFE
equation, read a sensor or compute a clock or a voltage. `vbioslab/vfcurve.py` does the evaluation
([vf-curve.md](vf-curve.md)).

| Structure | Where | Versions | Inventory key |
|---|---|---|---|
| Clock Programming table | BIT 'C' v2 dword 3 | 0x10, 0x35 | `clock_programming` |
| FLL (NAFLL) table, public-source layout | BIT 'C' v2 dword 4 (+0x10) | 0x10, header 6, entry 15 | `fll_table` |
| Voltage sensors (ADCs, NVIDIA: VIN) | BIT 'C' v2 dword 5 (+0x14) | 0x10 | `voltage_sensors` |
| Frequency controllers | BIT 'C' v2 dword 6 (+0x18) | 0x10 | `frequency_controllers` |
| Clocks table, stock entry rules and domain identities | BIT 'C' v2 dword 2 | 0x10 | `clock_domains.stock` |
| Master / slave relationships | Clocks table and Clock Programming | 0x10 | `clock_programming.relationships` |
| VFE table: header, variables, equations, value table | BIT 'P' v2 +0x20 | 0x30..0x3f | `voltage_map` (replaces `power.vfe30` in `decode.py`) |
| vP-state header selectors | BIT 'P' v2 +0x38 | 0x10, 0x20 | `virtual_pstate.stock` |
| P-state 5.0 clock identities | BIT 'P' v2 +0x00 | 0x50 | `pstate.stock` |
| Clock ranges and named clocks, Kepler to Volta (`vbioslab/clockrange.py`) | the tables above, BOOST, clock steps | P-state 4.0 and 5.0 | `clock_ranges` |

The tables exist on Pascal and Volta only. Kepler and Maxwell have no BIT 'C' version 2 Clocks table and no
Clock Programming table. Their 'P' +0x20 table is the voltage map 0x20, not a VFE table. The vP-state 1.0
selectors apply to Kepler and Maxwell.

## Evidence

The keys are in `vbioslab/evidence.py`. Stock functions are in 580.178.04 (`nv-kernel.o`). They were read with
Ghidra in read-only mode for this release. There is no nvdriver record of them; this file is the record. In
`evidence.py` the stock-derived keys of this file without an nvdriver reference (`clkprog10`, `clkdom-stock`,
`vfe3x`, `vpstate10-slots`, `vpstate20-slots`) have the status `n/a`. It has the same meaning as the status `read`
(see "Layers" in the README).

| Key | Layer | Source |
|---|---|---|
| `clkprog10` | stock-derived | `_nv000187rm` dispatcher; `_nv013018rm` / `_nv013019rm` readers |
| `fll10` | public layout, contested | nvgpu `fll_descriptor_*_10` and `clk_fll.c`; nvdriver PR #332 `gp107_clock_fll.rs` differs on byte +8 |
| `vin10`, `fct10` | stock-derived | `_nv000181rm`, `_nv000184rm`; names and units: nvgpu `bios.h`, `clk_vin.c`, `clk_freq_controller.c` |
| `clkprog-530`, `clkprog-1483` | stock-derived, pending | nvdriver #530 / #332 and #1483 `gp107_clock_programs.rs` |
| `clkdom-stock` | stock-derived | `_nv000192rm`, `_nv013024rm`, HAL table `_nv059905rm`, id-to-mask map `_nv021164rm` |
| `clkdom-names` | observed | names of the RM API clock masks in nvdriver master (`rmapi/gpu.rs`, `ctrl_ext2.rs`) |
| `vfe3x` | stock-derived | `_nv000273rm`, `_nv013056rm` (header, equations, values), `_nv013100rm` (variables) |
| `vfe-530` | stock-derived, pending | #530 / #332 `gp107_clock_vfe.rs`: type names and parameter positions |
| `vfe-f32` | inference | the corpus check that ranges, coefficients and criteria are IEEE-754 singles |
| `vpstate10-slots`, `vpstate20-slots` | stock-derived | `_nv000272rm` (1.0), `_nv000271rm` / `_nv013055rm` (2.0), key map `_nv058431rm` |
| `vpstate10-public` | public layout | NVIDIA open-gpu-doc `virtual-P-state-table` (commit 9fdf5c4) |
| `vpstate-slot-names` | public layout | envytools `nvbios/power.c` (f102b82) lines 902-933 and 950-956 |
| `vpstate-ratedtdp` | inference, contested | which 2.0 byte is the rated TDP (see below) |
| `pstate50-pcie` | stock-derived, pending | #530 `gp107_clock_pstate.rs` |

NVIDIA's open-gpu-kernel-modules (621.73.04) has nothing usable here. The clk and vfe control headers are
empty stubs, and VBIOS perf tables are parsed in firmware that is not in that tree.

## Voltage sensors (0x10): `voltage_sensors`

Small ADCs on the chip measure the voltage at each part (`sensor`: SYS, GPC0 to GPC5, SRAM and more). The NAFLL clocks follow this voltage. The header has the nominal scale:

| Chips | `intercept_uv` | `slope_uv_per_code` |
|---|---|---|
| GP100 | 400,000 | 9,000 |
| other Pascal | 450,000 | 10,000 |
| GV100 | `gain` and `offset`, both 0 | |

Voltage = intercept + slope x code. Each card has its own scale in fuses, and the driver uses that one when it is there. The fuse values are not in the VBIOS. `voltage_domain` is the rail (1 = the
second rail, on 26 boards for the SRAM sensor). In an offline start with a GTX 1060 VBIOS, the objects of the driver held this scale.

## Frequency controllers (0x10): `frequency_controllers`

A loop compares the real frequency of an NAFLL with its target and corrects the voltage (`type` PI: proportional and integral). `sampling_period_ms`: how often. `frequency_of`: which of the
measured clocks counts. `frequency_cap_mhz`: a limit for the loop while the voltage is above the
minimum (`frequency_cap_below_vmin_mhz`: below it); the names are from nvgpu, and that it limits the error is an *inference*. Only rows with type 1 are used; the other rows are not in the list. On most boards all gains are 0: the loop is
there and corrects nothing. Bytes 34 and on (two indexes with a word each) have no name.

## FLL table (0x10): `fll_table`

This is a public-source layout. No stock reader was read, so it does not show what the stock driver (580 or other)
does with these bytes. The section repeats this in `layout_note`.

Source: nvgpu, github.com/OE4T/linux-tegra-4.9 commit `30a11c940a50`, under
`nvidia/nvgpu/drivers/gpu/nvgpu/`: `include/nvgpu/bios.h` (`fll_descriptor_header_10`,
`fll_descriptor_entry_10`, `NV_FLL_DESC_*`, `FLL_TABLE`), `clk/clk_fll.c` (`devinit_get_fll_device_table`) and
`clk/clk.h` (`NV_PERF_DOMAIN_4X_CLOCK_DOMAIN_MASK` = 0x1f).

**Header** (6 bytes): version (+0), header size (+1), entry size (+2), entry count (+3), u16
`max_min_freq_mhz` (+4).

**Entry** (15 bytes):

| Offset | Key | Note |
|---|---|---|
| +0 | `device_type` | 0: unused slot (`used: false`); only `index` and `raw` beside it |
| +1 | `clock_domain_raw`, `clock_domain` | `clock_domain` is the raw byte & 0x1f; no domain name is assigned |
| +2 | `fll_id` | |
| +3 | `lut_params` (u16) | `lut_vselect` bits 0..1, `lut_hysteresis_threshold` bits 2..5 |
| +5, +6 | `vin_index_logic`, `vin_index_sram` | raw indices; 0xff is not resolved to anything |
| +7 | `fll_params` (u16) | `mdiv` bits 0..4, `skip_pldiv_below_dvco_min` bit 5, `fll_params_remaining` = the other bits in place |
| +9 | `min_freq_vfe_idx` | |
| +10 | `freq_ctrl_idx` | nvgpu does not use the stored value |
| +11 | `ref_freq_mhz` (u16) | |
| +13 | `ffr_cutoff_freq_mhz` (u16) | |

`raw` holds the bytes of every slot, and `header.raw` the header. `pointer` is the dword as stored and `rel` the
table's image offset after the expansion adjustment. The table holds no frequency formula and no P divider.

**Status.** `absent`: no BIT 'C' version 2 token, or its dword at +0x10 is missing or 0 (every image before Pascal in
the corpus, and Pascal images with a version 1 'C' token). `unsupported`: another table version. `refused`: a header
size other than 6, an entry size other than 15, or more than 32 entries. `truncated`: the file ends inside the table;
whole entries before the end are kept.

**Differences between readers.**

- nvgpu also accepts a header of fewer than 6 bytes (no `max_min_freq_mhz`). vbios-lab refuses it: no image of the
  census has one.
- nvgpu reads +7..+8 as `fll_params`. The reader in nvdriver PR #332 (`gp107_clock_fll.rs`, Michael S. Tsirkin)
  refuses an entry whose byte +8 is not 0. In the census, 23 of 89 GP107 images hold `fll_params` 0xfff0. What bits
  6..15 encode is not established.
- In `devinit_get_fll_device_table` the `continue` for a disabled entry also skips the advance to the next entry, so
  as written that reader takes nothing after the first unused slot. vbios-lab lists every slot by index. In the
  census no used slot follows an unused one.
- Unused slots hold non-zero filler (for example `0000ff0000ffff0000ffff00000000`); it is not decoded.

**Census** (1,211 distinct NVIDIA images, 2026-12-22): 357 tables decode (GP100 1, GP102 51, GP104 138, GP106 52,
GP107 89, GP108 17, GV100 9); the other 854 images are `absent`. The corpus holds no Turing or later image.

## Clock Programming (0x10, 0x35)

The stock dispatcher sends version 0x10 to `_nv013018rm` or `_nv013019rm`, depending on a runtime flag that was
not derived. It sends version 0x35 to `_nv013019rm`. Both readers use the same header and entry layout.

**Header.**

| Offset | Field | Stock rule |
|---|---|---|
| +1 | header size | >= 8 |
| +2 | entry size | >= 5; at 13 or more the entry has two dwords at +5 and +9 |
| +3 | entry count | |
| +4 | slave entry size | >= 3 |
| +5 | slave entry count | |
| +6 | V/F entry size | >= 1; `_nv013018rm` needs >= 2 |
| +7 | V/F entry count | < 4 |
| +8, +9 | secondary V/F entry size and count | header >= 10, size >= 2; `_nv013019rm` only |

The entry stride is entry + slaves x slave size + V/F count x (V/F size + secondary entries).

**Entry.**

- `+0 & 0xf` is the type. 0 is `MASTER_RATIO`, 1 `MASTER_TABLE` and 2 `SLAVE` (names from #530). 0xf is
  `DISABLED`: `_nv013019rm` skips it and `_nv013018rm` rejects it. Both readers reject any other value (0x40): the
  entry gets `flag` and the table is refused.
- `(+0 >> 4) & 7` is the source. 0 is `PLL`, 1 `ONE_SOURCE` and 2 `FLL` (names from #530 and nvgpu). Both
  readers reject sources 3..7 (0x40): the entry gets `source_flag` and the table is refused. With a V/F count above
  1, `_nv013019rm` returns at the first master entry, so an entry after it refuses the table only for
  `_nv013018rm`; such an entry is flagged and the table is not refused.
- Bit 7 of a master entry is `ov_oc_enabled`: an offset of clock or voltage is permitted (name: nvgpu `FLAGS0_OVOC_ENABLED`).
- Byte +3 of a PLL entry is `pll_index`; byte 1 of a V/F entry is `fll_gain_vfe_equation` (names: nvgpu).
- u16 at +1 is `max_mhz`.
- With a PLL source, stock keeps bytes +3 and +4. #530 uses +4 as the V/F step in MHz (`pll_step_mhz`).
- With the FLL source and an entry of 13 bytes or more, stock keeps the dwords at +5 and +9 (`fll_data`, #1483).
  On other sources these bytes stay raw.

**Sub-entries of master entries.**

- Slave entries are format 1b1w. Byte 0 is the Clocks table index. In a `MASTER_TABLE` entry the rest is
  `u16 & 0x3fff` MHz. In a `MASTER_RATIO` entry it is one byte, `ratio`. #1316 reads the ratio as a percent of
  the master clock.
- In a V/F entry, byte 0 is the VFE equation index (0xff is none, #530). Byte 1 stays raw: `_nv013019rm` keeps it
  for FLL entries only.

**`layout`.** This section answers the variant that #1483 reports. It lists the FLL entries that carry non-zero
dwords, and the non-FLL entries with non-zero bytes 5..12. It also says whether #530's check (zeros at 5..13)
would fail.

**`stock_notes`.** These mark the cases where the two stock readers differ:

- With a V/F count above 1, `_nv013019rm` returns at the first master entry.
- With a V/F entry of one byte, `_nv013018rm` refuses the table.

## Clocks table (0x10): `clock_domains.stock`

`_nv013024rm` reads the header as 5b1w and each entry (>= 9 bytes) as 1b1w1d1w. A table has fewer than 0x20
entries, and the clocksHAL is below 10. The clocksHAL selects a row of the stock HAL table, which gives each
slot an internal domain id and a noise-aware byte. `_nv021164rm` turns the id into the RM API mask.

**HAL rows.** The full table is `clocks.HAL_DOMAINS`. These are the rows that occur in the corpus:

- **HAL 1 (GP100):** GPC2CLK, XBAR2CLK, 0x2000, MCLK, SYS2CLK, HUB2CLK, NVDCLK, PWRCLK, 0x40, PCIEGENCLK.
- **HAL 2 (GP102..GP108):** GPC2CLK, XBAR2CLK, MCLK, SYS2CLK, HUB2CLK, NVDCLK, PWRCLK, 0x40, PCIEGENCLK.
- **HAL 3 (GV100):** GPCCLK, XBARCLK, MCLK, SYSCLK, 0x8, NVDCLK, PWRCLK, 0x40, PCIEGENCLK, HOSTCLK.

Masks without a name in nvdriver master stay hex.

**Per-entry fields.**

- A FIXED entry keeps the u16 at +3 (`fixed_u16`).
- MASTER and SLAVE entries keep `+7 & 0xf` (`byte7_low`).
- On noise-aware slots only, they also keep `+7 >> 4` (`byte7_high`) and `+8` bit 0 (`byte8_bit0`).
- A SLAVE whose master index is 0xf is rejected.
- Any other usage value stops the stock read (`stops_at`).

`fixed_u16` is MHz, except on PCIEGENCLK, where it is a PCIe generation. This is inference from the corpus:

- PWRCLK holds 540 in all 356 files with a Clocks table 0x10 (338 legacy images), the PWRCLK value nvdriver master
  records from stock.
- NVDCLK holds 600, GP100 MCLK holds 715 and HOSTCLK holds 0.
- PCIEGENCLK holds 3, the value nvdriver master records for "Gen3".

`byte7_low` takes one distinct value per domain: 1 GPC, 2 XBAR, 3 MCLK, 4 SYS, 5 HUB, 6 0x40. On noise-aware
slots `byte7_high` equals it. The meaning of these bytes is not established.

**Relationships.** `clock_programming.relationships` lists, for each master, its slaves and the programs in its
programming range, with each program's slave entries by domain name. It flags overlapping ranges and slave
entries that name domains that are not slaves of that master. No image in the corpus has either flag.

## VFE (0x3X)

**Header.** Stock reads 7b, 9b, 11b or 12b1w, by header size:

- Bit 0 of +9 selects 16-bit equation indices. +10 is then the high byte of the equation count.
- +11 is the value entry size, and u16 +12 is the value count.
- Variables follow the header, then equations, then the value table.

**Variables** (`_nv013100rm`). The entry is 0x11, 0x19..0x1c or 0x1d+ bytes. Every variable has a raw out-range
pair at +1 and +5. Types 0..12 are known; a higher type rejects the table.

| Type | Name (#530) | Fields |
|---|---|---|
| 1 | frequency | +10 when bit 0 of +9 is set |
| 2 | voltage | none |
| 3 | temperature | +9 channel, +10 / +11 hysteresis (stock stores `<< 5`), +12 bit 0 |
| 4 | fuse | +9 / +10 fuse ids, +11 expected version, +12 flags, +13 default, +17 / +21 scale and offset |
| 5, 6 | product, sum | two variable indices at +9 / +10 |
| 7..12 | not named | raw parameters |

In the fuse flags, bit 2 means the expected version is stored inverted, and bit 1 means signed. With 17-byte
entries, stock supplies the scale and offset itself: 0x1000, or 0x32000 for fuse ids 9 and 11.

**Equations** (`_nv013056rm`). The entry is 0x17, 0x18 or 0x19+ bytes.

- +0 is the type, +1 the variable, +2 the next equation, +3 / +7 the out range.
- `+0x17 & 0xf` is the output type. Stock checks it for every entry before the type dispatch, so also for the
  skipped types 0, 4 and 5: 5 and 15 reject the table.

| Type | Name | Fields |
|---|---|---|
| 1 | quadratic | 3 coefficients |
| 2 | min/max | two equation indices; bit 16 is max |
| 3 | compare | function `(d1 >> 16) & 0xf` (0..2), true and false indices, criteria at +0x0b (16-bit when `+0x17` bit 4 is set) |
| 0 | skipped | skipped by stock (the label is ours: `vfe-names`, inference) |
| 4, 5 | | skipped by stock |
| 6 | | one equation index |
| 7 | | a value-table index and a count of 1..3, which gives 3, 6 or 10 coefficients; stock does not reject another count (`stock_notes`) |

A type above 7 rejects the table. With 16-bit indices, each index takes its high byte from the next dword, and
`next` takes its high byte from +0x18.

**Value table.** Entries are 1b1d. Type 1 is u32, 2 is u8, 3 is u16.

**Number formats** (`vfe-f32`, inference). Stock copies all of these dwords raw, so the number formats are not
established. The decoder therefore adds `*_f32` views of ranges, quadratic coefficients and criteria:

- All 113,330 range dwords in the corpus are finite IEEE-754 singles. Unbounded ranges are -/+FLT_MAX.
- Temperature variables have the range 0..105 and voltage variables 450000..1175000.
- Fuse scales are not singles. They are 0x1000 and 0x32000, the same values stock supplies itself, and they look
  like fixed point with 12 fraction bits.
- By range, equation output type 1 looks like MHz and type 2 like uV. This is only an observation; the decoder
  does not use it.

`flag_332` marks tables that #332 refuses (variable type > 6, equation type > 5). None in the corpus do.

## Virtual P-state selectors

**Version 1.0** (`_nv000272rm`). Header bytes 6..23 fill vP-state slots: 6..14 go to 0..8, 15 to 0x11, 16 to
0x12, 17 to 0x10, and 18..23 to 9, 10, 0xb, 0xc, 0xd, 0x13. Stock reads 16, 18, 20, 21, 22, 23 or 24 header bytes
by header size and fills the bytes it does not read, as R470 does (docs/kepler.md): with a header below 0x12, slot
0x10 comes from byte 6 and slot 0x12 from byte 15; bytes 18, 19 and 21..23 are 0xff and byte 20 (slot 0xb) is 0.
So a header of 0x13 bytes gives byte 18 as 0xff. Every one of the 18 slots is reported; a value stock supplies has
`stock_default`. `rated_tdp_selector` is the slot 0x10 value (byte 6 with a header below 0x12). The value goes
through a key lookup, so it is not a row index.

The public document names byte 17 "Rated TDP vP-state (Base Clock)". It calls entry bytes 1..4 reserved; stock
reads them as two u16 (`words_raw`). The domain values are u16 MHz, all 16 bits (`domain_mhz`).

**Version 2.0** (`_nv013055rm`). Header bytes 6, 7, 8, 9, 10 go to slots 0x11, 0x12, 0x10, 0xe and 0xf. Bytes
11..22 go to further slots when the header is long enough. The value is the row index. A row is valid at levels
1..15. Stock takes the clock entry size from +4 and the count from +5, and copies the clock dword's bits 0..13
and 14..27.

**Slot to API key** (`_nv058431rm`). Slot 0x10 is key 0x800, 0x11 is 0x200 and 0x12 is 0x400. The other keys are
in `clocks.SLOT_KEY`. No key reaches slots 0xb, 0xe and 0xf; their `vpstate_key` is None.

**envytools names.** Each selector gives its envytools name. Every envytools name falls on the same stock slot in
1.0 and 2.0: vrhot 5, max_batt 6, boost 0x11, turbo_boost 0x12, rated_tdp 0x10, unk15 0xc and unk16 0xd.

**Rated TDP is contested** (`vpstate-ratedtdp`). The sources disagree on which 2.0 byte is the rated TDP:

- Stock, the public 1.0 document and envytools make 2.0 byte 8 the rated-TDP slot (0x10, key 0x800).
- nvdriver master comments say byte 6 is `RATED_TDP` and byte 8 is `BOOST`.
- In 354 of 356 files (336 of 338 legacy images) the two rows hold the same clock. In the other two (GP104 mobile,
  GP107 mobile) the byte 6 row is the lower clock.

`byte6_vs_byte8` reports both rows. vbios-lab does not choose.

## P-state 5.0

`pstate.stock.clock_domains` names each clock entry by the stock HAL identity of the same Clocks table slot. The
PCIEGENCLK entry holds a PCIe rate code (#530).

## Known limits

- No stock P-state 5.0 reader was identified. Its header +6 / +8..9, base bytes and clock bits 14..15 / 28..31
  stay raw.
- vP-state 0x21 goes to `_nv013054rm`, which was not read. Only 0x20 gets selectors.
- The vP-state 2.0 second clock field (bits 14..27) is a stock-copied position with no meaning.
- The flag that chooses between the two Clock Programming 0x10 readers is not derived. The decoder reports both
  readers' rules.
- These meanings are not established: PLL byte +3, flag bit 7, V/F byte 1, the FLL dwords, `byte7_low` /
  `byte7_high` / `byte8_bit0`, VFE output types, compare functions, and variable types 7..12.
- Clocks table 0x35 (Turing, `_nv013025rm`) gets no stock detail.
- vP-state 1.0 tables that fail the nvdriver (5, 2, 1) layout rule of `tables.vpstate10` are decoded on Kepler by the
  R470 rule (docs/kepler.md) and get selectors: 25 GK107 legacy images. The 27 Fermi legacy images that fail the rule
  are refused and get no selectors. Stock accepts header sizes from 0x10.

## Clock ranges

`clock_ranges` answers one question for Kepler to Volta: which clocks can this board run in each P-state? The reply has
`pstates` (`P0`: `{clock: [minimum, maximum]}`), `named` (boost, turbo_boost, rated_tdp and the other virtual P-states that the
header names, each with its API key) and `rule`. MHz are those of the tables. A clock name with a 2 is twice the clock that
`nvidia-smi` shows.

| Tables | Rule | Compared with stock 580.178.04 |
|---|---|---|
| P-state 4.0 (Kepler, Maxwell) | GPC2CLK: the minimum of the BOOST row, and the highest clock step of the P-state at or below its maximum. SYS2CLK: a percentage of it, inside the limits of BOOST part 4. MCLK: the P-state table, or the value of the memory strap in `pstate_memory_clock` if that is not 0. Named clocks: the virtual P-state; only the row of `rated_tdp` goes up to the next clock step | Controls 0x2080a06b and 0x2080a026, run offline with 44 different VBIOS images of GM107 boards. Kepler, GM108 and GM20x use the same tables; they were not run |
| P-state 5.0, GP102 to GP108 | The table. In P0 the factory delta moves GPC2CLK, and SYS2CLK follows by the ratio in the clock program. Each result goes down to a step of 405/16 MHz | Control 0x2080a0a8, run offline for a GP104 and a GP102 |
| P-state 5.0, GP100 and GV100 | The table alone | Not run |

The memory strap is a value of the card. If the straps of a P-state have different memory clocks, MCLK shows the lowest and the
highest, and `mclk_by_memory_strap` lists the clock of each strap.

For P-state 4.0 the section also has `offsets`: how far an overclocking tool may move a clock of a P-state, as the driver
reports it (`P0`: `{clock: [lowest, highest]}`, signed MHz). A 2 in the clock name means twice the clock here too.

- **GPC2CLK:** the pair of the clock step index record (`offset_mhz` in `cstep`) if the table has pairs, else plus and minus the
  minimum clock of the P-state. The driver has two exceptions for P0. Boards `2010-0050` and `2010-0051` (GTX 750 and GTX 750 Ti)
  with a build number below 0x0111ab34 get plus and minus 2000. A notebook board whose pair is 0 gets plus and minus 270. The
  driver also reads a fuse of the card for this; the image has only the notebook bit (`notebook` in BIT `i`).
- **MCLK:** the pair of the P-state entry (`memory_offset_mhz`) if the entry has one, else from the clock of the next lower P-state
  up to twice the clock. The lowest P-state can go down by 75 %. If this depends on the memory strap, MCLK is not in `offsets`.

An offset of 0 is a limit of the driver, not of the hardware. Control 0x2080a06b, run offline with 44 different VBIOS images of
GM107 boards, gives the same offsets. Kepler, GM108 and GM20x use the same tables; they were not run.

`notes` lists what is missing or assumed: no MCLK on GK210 (Tesla K80; its memory clock word is not established), a notebook offset
that needs a fuse, an MCLK offset that depends on the memory strap, and for P-state 5.0 that the named clocks are the values of the
table. These were not compared with the driver, and the factory delta of a board is not in them. It also names each clock that is outside
the range of its P-state.

A table that the image points to but that does not read (a cut file) gives `refused`. It does not count as a missing table.

The voltage curve and the fuses of a card can lower a maximum. These are not in the image, so the section does not use them.
`vbios_vf_curve` shows the voltage of a clock for a given fuse. A board without the necessary tables gets the status `refused` with
the name of the table.
