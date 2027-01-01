# Memory configuration (from 0.5.0)

`vbioslab/memory.py` decodes the memory configuration of an image, Fermi to Volta: the BIT 'M' token, the tables it
points to, and the two memory tables behind BIT 'P'. Every inventory record has a `decoded.memory` section; `profile`
prints it, and `profile --strap N` shows the configuration that a strap value would index.

## What is decoded

| Section | Table | Versions | Pointer |
|---|---|---|---|
| `token` | BIT 'M' | 1, 2 (3: unsupported) | BIT directory |
| `strap_xlat` | strap translation table | no header | 'M' v1 +3, v2 +1 |
| `info` | Memory Information Table (nouveau M0203, envytools MEM TYPE) | 0x10 | 'M' v2 +3 |
| `clock` | Memory Clock Table (nouveau rammap / ramcfg, envytools "timing mapping") | 0x10, 0x11 | 'P' v2 +0x04 |
| `tweak` | Memory Tweak Table (nouveau timing, envytools "timing table") | 0x10, 0x20 | 'P' v2 +0x08, 'P' v1 +0x04 |
| `train` | training table (nouveau M0205, envytools MEM TRAIN) | 0x10 | 'M' v2 +5 |
| `train_pattern` | training patterns (nouveau M0209, envytools MEM TRAIN PATTERN) | 0x10 | 'M' v2 +9 |
| `partition` | memory partition information table (envytools UNK0D), header only | 0x10 | 'M' v2 +0x0d |
| `configurations` | the strap-indexed view of the tables above | | |

Pointers go through the expansion-ROM adjustment (`expansion`), as every other table pointer does.

Each section has a status: decoded, absent (no pointer, or a pointer outside the file), unsupported (a version not
listed), refused (a header or entry size that the stock reader does not accept), truncated (the file ends inside the
table; the complete entries are kept).

## Fields and evidence

Evidence keys are in `vbioslab/evidence.py`. The status `read` marks a stock-derived rule read in 580.178.04
for this release that has no nvdriver record yet (see "Layers" in the README). The function is named in the
citation, and this file is the record.

### BIT 'M' token

- Version 2: byte 0 strap data count, word 1 translation table, word 3 information table (`bit-M`, stock-derived,
  #1377). Dwords 5 and 9: training and training-pattern tables (`bit-M-public`: nouveau M0205.c / M0209.c, envytools).
  Offset 0x0d: partition table, 16 bits for tokens of 15 to 28 bytes and 32 bits from 29 bytes. This is the width
  that stock reads. NVIDIA's document gives 32 bits; envytools reads 16.
- Version 1: the stock reader `_nv037435rm` chooses the format by token size: 1w (up to 4 bytes), 1w1b1w (5 to 8),
  1w1b3w (9 to 12), 1w1b5w (13 or more). Field names come from NVIDIA's BIT document: memory reset script, strap data
  count, translation table, data VREF on, DQS on, DLCELL on and DLCELL off scripts (`bit-M-v1`). In this release the
  `bit` section's 'M' entry stays unsupported for version 1. The `memory.token` section decodes it.
- Version 3: unsupported. Stock needs at least 33 bytes and the layout is not derived. No Fermi to Volta image has it.

### Memory Information Table (version 0x10)

- Header: +1 header size (stock: 5 or more), +2 entry size, +3 entry count, +4 & 7 selection mode (`mem-info`,
  stock `_nv000180rm`).
- Entry sizes that stock accepts: 4, 5, 7 to 12, 14, and 22 or more. Stock refuses other sizes; the decoder refuses
  them too.
- Entry fields:
  - `type_nibble` = byte 0 & 0xf.
  - `strap` = byte 0 >> 4 and `group` = byte 1 & 0xf (nouveau M0203.c, `mem-info-public`).
  - Stock adds byte 4 bit 4 to the strap (`stock_strap`) and byte 4 bit 6 to the group (`stock_group`), and reads
    byte 4 & 0xf as the slot of the entry (`slot`).
  - Other bytes stay raw.
- Type names:
  - `type`: nouveau / envytools names (DDR2, DDR3, GDDR3, GDDR5, HBM2, GDDR5X, GDDR6, skip). Other nibbles have no
    public name.
  - `stock_type` / `stock_type_name`: the NV2080_CTRL_FB_INFO_RAM_TYPE value that `_nv000180rm` maps the nibble to.
    Names come from open-gpu-kernel-modules ctrl2080fb.h (`mem-type-stock`). Examples: nibble 4 is SDDR4 and
    nibble 0xd is GDDR7. Nibble 2 maps to 0x0b, which has no public name.
- Stock and nouveau both skip type 0xf entries when they select. nouveau does not skip them when it matches the strap.

### Memory Clock Table (versions 0x10, 0x11)

- Header: +1 header size, +2 base entry size, +3 strap entry size, +4 strap entries per entry, +5 entry count. These
  positions are in NVIDIA's Memory Clock Table document and in nouveau rammap.c (`mem-clock-public`).
- Accepted sizes are those of the stock readers `_nv013082rm`, `_nv013080rm` and `_nv013081rm` (`mem-clock`):
  - header: 8 or 12+ (0x10); 16, 21, 26, 27 or 28+ (0x11);
  - base entry: 5, 9, 13 or more than 13 (0x10); 17, 19 or 20+ (0x11);
  - strap entry: 9+ (0x10); 8+ (0x11).
- Base entry fields:
  - `min_mhz` / `max_mhz`: bits 13:0 of the words at +0 / +2 (NVIDIA). Any bit 14 or 15 is reported in
    `frequency_high_bits`.
  - `unused`: a maximum of 0. Stock skips such an entry.
  - Version 0x11: `config0` / `config1` subfields with NVIDIA's names (read settings, write settings, timing
    settings 0).
- Strap entry (nouveau ramcfg), one per strap index:
  - `timing_index`: byte 1 (0x10) or byte 0 (0x11). 0xff means no tweak entry. This is the stock reading and
    nouveau's.
  - Version 0x10: byte 0 is a signed value that stock adds to the maximum (`max_mhz_delta`). It is 0 in every corpus
    image.
  - Version 0x11: NVIDIA's alignment mode (+1 bit 7), MRS7 GDDR5 (+8 bit 7) and GDDR5X internal VrefC (+10 bit 6).
  - The rest stays raw, with a hash of the entry.
  - Base +17, +18: script index and clock spread (on, down, amount). Pascal base +19: index into the second script list.
  - What the single bits of a version 0x11 row do in a memory switch is in [memprog.md](memprog.md), "Control registers". The decoder
    still gives the bytes in `unknown`, because they are raw there.
- Header: for 0x11 headers of 21 bytes or more, a pointer at +16 to a list of memory scripts and its count at +20; for 26 bytes or more a
  second list at +21 / +25. `flags`, `fbvdd_settle_time`, `cfg_power_value`, `fbvddq_high` and `fbvddq_low` (+6 to +15) have names from NVIDIA's nvgpu
  and no known unit. Bytes 4 to 7 of a row repeat the pointer of its script (`script_ptr`). In the top one or two rows of most GM20x images it is 0; stock uses the index in byte 17, not this pointer.

### Which row a memory clock uses (`memory_clocks`, module `memclock.py`)

The driver keeps the used rows sorted by maximum. For a wanted clock it takes the first row with a maximum above the clock
minus 1 MHz (`_nv045096rm`, `mem-row-choice`). It does not read the minimum of a row. If the clock is above all rows, it takes
the last row and gives no error.

The section `memory_clocks` applies this to the board:

- `pstates`: for each P-state the memory clock, the row, the range of the row and the timing entry of each strap index.
  `above_table` marks a clock that no row reaches.
  A strap can move the maximum of a row. If the strap indices then use different rows, `row_by_strap_index` and
  `above_table_by_strap_index` give the answer for each. None of 1,080 images has this.
- `table_top_mhz`: the highest maximum; if the strap indices differ, the lowest of them.
- `highest_with_offset_mhz`: the P0 clock with the highest offset that the driver reports (`offsets` in `clock_ranges`).
- `offset_goes_above_table`: true if that clock is above the table. Then the card runs with the timings of the last row, which
  were made for a lower clock. On 391 of 434 different Maxwell images with an offset the driver permits this. If the offset depends on the memory
  strap, `offset_note` says so and these two fields are missing.

Stock gave the same row when it ran offline with 49 VBIOS images of GM107 boards (1,274 clocks, 210 of them above the table).
The rule was read in the code for Maxwell and Pascal. For other generations the section says in `note` that it is an assumption.

### Memory Tweak Table (versions 0x10, 0x20)

- Version 0x20 header: +2 base entry size, +3 extended entry size, +4 extended entries per entry, +5 entry count.
  This is stock `_nv000298rm`, NVIDIA's Memory Tweak Table document and nouveau timing.c (`mem-tweak`,
  `mem-tweak-public`).
  - Accepted base entry sizes: 0x33, 0x40, 0x44, or 0x45 and more. Extended entries must be 12 bytes or more.
  - Entry fields:
    - CONFIG0 to CONFIG5 split into NVIDIA's named fields (RC, RFC, RAS, RP, CL, WL, ...).
    - Byte 0x2f: drive strength, voltage 0, voltage 1.
    - Byte 0x30: voltage 2, R2P.
    - Byte 0x31: voltage 3, voltage 4.
    - Byte 0x32: voltage 5.
    - Byte 0x33: RDCRC.
    - Dword 0x38: TIMING22 (RFCSBA, RFCSBR).
    - Dwords 6 to 10, the word at 0x2c, byte 0x2e and the reserved bits stay raw.
    - Extended entries: three dwords, the first masked to 24 bits (as stock reads it).
- Version 0x10 header: +2 entry count, +3 entry size. Stock (`_nv013083rm`) refuses entries shorter than 25 bytes.
  - Bytes 0, 1, 2, 3, 5, 7, 9, 0x0a, 0x0b, 0x0c and 0x13 carry nouveau's names: WR, WTR, CL, RC, RFC, RAS, RP, RCDRD,
    RCDWR, RRD, CWL. ODT is byte 0x0e & 7.
  - The other bytes stay raw.
- Values are counts as the table holds them. The decoder implies no unit and does not convert them.

### Training tables, partition table

- `train`: +1 header size, +2 entry size, +3 sub-entry size, +4 sub-entries, +5 entries, +6 training clock MHz
  (nouveau M0205T.freq; envytools "Training clock"). Entry type = byte 0 & 0xf. Sub-entry k is the training-pattern
  entry for strap index k (nouveau ramgk104.c).
- `train_pattern`: +1 header size, +2 entry size, +3 data size, +4 entries.
  - Per entry: bits per value, modulo, mode (+2 & 7: 1 direct, 2 indexed through entry +3).
  - The pattern data is reported by hash only.
- `partition`: header only (+1 header size, +2 entry size, +3 count), and a hash of the entries.

Both are public layout only (`mem-train`, `mem-partition`). No stock reader was identified.

## Strap selection

A board selects one memory configuration with a hardware strap. nouveau reads it from register 0x101000, bits 5:2,
on the board. A file does not hold the strap. vbios-lab never reads hardware.

`configurations` lists every configuration that a file carries:
- one row per strap index (ramcfg index);
- the strap values that reach the row;
- their memory types and slots;
- per Memory Clock Table entry: the tweak entry index and hashes of the strap entry and the tweak entry;
- a signature over all of these (`mem-config`, inference).

`distinct_indices` and `distinct_signatures` count the rows and the distinct contents. `mixed_types` is true when the
rows differ in memory type. The section has the note "available configurations".

The index of a strap value follows nouveau's `nvbios_ramcfg_index` and stock's `_nv000237rm` (`mem-strap`, `mem-xlat`):
1. Memory Information Table, selection mode 0: the group of the entry whose strap equals the value. Type 0xf entries
   are skipped. When entries in several slots match, the slot-0 entry is used; the others are listed.
2. Selection mode 4 (the PCIe boards of GP100, all GV100 images we have): stock takes the entry whose index equals a
   register field (`_nv000180rm`): GP100 0x10e5c0 bits 4:0 (`_nv060045rm`), GV100 0x205e4 bits 6:2 (`_nv060046rm`).
   Give that value with `--row N`; with `--strap` no index is reported, and nouveau's strap rule is shown beside it.
   Check on a card: a public trace of a 32 GB V100 reads 0x205e4 = 0x19 (row 6) and 0x9a0254 = 0x010f014a, the word
   of row 6 in the VBIOS that the same trace reads from the card. Two P100 PCIe cards read 0x10e5c0 = 0 and 2
   (apollo-mg, VBIOS 86.00.4D.00.01): both are HBM2 rows in use in the table of 86.00.41.00.06, and the cards differ.
   How the value gets there: NVIDIA's devinit program in the image finds the row at boot and writes its group to the
   register (opcode 0x9e; the group equals the index in every used row of the 12 HBM2 images). On GV100 it reads the DEVICE_ID
   of the HBM and takes the row with the same maker, density, stack height and part number (`hbm` in each row); if none
   is equal and the HBM is a GEN2 part, the first row whose part number is equal in the bits of `part_mask`. So the row
   tells which HBM is on the board. These bit positions are from the program; the field names are the usual ones of the HBM
   standard, whose text was not checked. GP100 uses the HBM code in its fuses in the same step (not followed to the end).
   The SXM2 P100 (10de:15f9) uses mode 0.
   Modes 1..3: stock refuses the table (0x56). Modes 5..7: stock returns success and selects no entry. No index is
   reported for these modes.
3. No information table: the byte of the translation table at the strap value (16 entries, nouveau's 4-bit strap).
4. No table at all: the strap value itself.

Stock refuses an index above the 'M' strap data count. The decoder reports such an index as a note.

`vbios-lab profile FILE --strap N` (N = 0 to 31) adds `memory_selected`, labelled "selected for strap N given by the
user". It contains:
- the matching information-table entries;
- the index;
- for every Memory Clock Table entry, the decoded strap entry and tweak entry;
- `nouveau_index` (the first entry with the 4-bit strap, type 0xf not skipped) and `nouveau_differs` when the two
  rules disagree.

Without `--strap`, nothing is reported as selected.

## Comparison with envytools nvbios (Fermi to Volta images of the corpus at 0.5.0)

Counts in this section are of the images that the envytools comparison covered. They are not corpus totals.

These agree completely:
- information-table positions, counts and type names (18,496 entries);
- training-pattern bits, modulo and indirection;
- every 'M' pointer;
- Memory Clock Table ranges and timing indices (3,805 entries);
- version 0x10 tweak fields;
- CONFIG0 to CONFIG5 of correctly placed 0x20 tables.

Every disagreement is explained:

| Disagreement | Images | Which side the evidence supports |
|---|---|---|
| Tweak 0x20 entry count: envytools reads byte 3 (the extended entry size, 12), vbios-lab byte 5 | 823 (Kepler to Volta) | byte 5: stock `_nv000298rm`, NVIDIA document, nouveau timing.c |
| Memory Clock and Tweak tables of images with an EFI image before the table: envytools does not apply the expansion-ROM adjustment and reads unrelated bytes | 307 (Pascal, Volta) | vbios-lab: stock `prom_expansion_rom_delta` (`expansion`, merged) |
| Training table with more than 8 sub-entries: envytools keeps 8, fails and prints zeros | Maxwell, Pascal, Kepler tables of 10 to 16 sub-entries | vbios-lab / nouveau (entry stride = entry + sub-entries x size). No stock reader identified |
| Strap to sub-entry: envytools uses (strap & 0x1c) >> 2 directly as the information-table entry and the clock-table sub-entry | rule only; 156 images have a group that differs from the strap | nouveau (bits 5:2, group of the matching entry) and stock `_nv000237rm` |
| Tweak 0x10 byte 9: envytools calls it RCD, nouveau RP | names only | no stock name; vbios-lab prints nouveau's |
| Six GF100 images: envytools prints nothing with `-p perf` | 6 | with `-p mem` only, every memory table agrees |

## Other disagreements between public sources and stock

- Tweak 0x20 bytes 0x31 and 0x32:
  - nouveau splits the 16-bit word at 0x31 into fields 0x0078 and 0x0780.
  - NVIDIA's document and stock read byte 0x31 bits 2:0 / 6:4 (voltage 3 / 4) and byte 0x32 bits 2:0 (voltage 5).
    Bits 3 and 7 of byte 0x31 are separate.
  - Byte 0x31 bit 7 is set in 1,677 entries and bit 3 in 6 (GK107, GK208, GM107, GM108, GP108 images). nouveau's
    two fields then differ from NVIDIA's voltage 4 and voltage 5.
- Information-table type nibble 4 (two GT 1030 images): nouveau has no type for it and envytools prints "Unknown ram
  type". Stock maps it to SDDR4.
- Memory Clock Table frequencies: NVIDIA's document defines bits 13:0. nouveau and envytools read 16 bits; stock
  reads 16 bits with no mask. Bits 14 and 15 are 0 in every corpus image.
- `bit.py` names BIT 'P' version 1 +0x04 `memory_clock_table_ptr`. NVIDIA's document, nouveau and envytools call it
  the Memory Tweak Table, and memory.py reads it as one. This concerns pre-Fermi images only.

## Kepler and GK210

The R470 readers match the R580 readers by format strings (`r470-memory`):
- `_nv000152rm`: information table;
- `_nv009433rm`, `_nv009434rm`, `_nv009435rm`: Memory Clock Table, without the 52-byte strap entry and the 28-byte
  header formats;
- `_nv000248rm`, `_nv009436rm`: Memory Tweak Table.

GK210 (Tesla K80, two images) has the same memory-table layout as GK110 and GK180:
- 'M' version 2 of 17 bytes, strap data count 8;
- information table 0x10: 7-byte header, 16 entries of 7 bytes, selection mode 0;
- Memory Clock Table 0x11: header 21, base entry 19, 8 strap entries of 11 bytes, 4 entries;
- Memory Tweak Table 0x20: base entry 51 bytes, 12 entries;
- training tables 0x10: 7 entries of 8 sub-entries, training clock 2000 MHz; patterns: 8 entries of 96 bytes;
- partition table: 2 entries of 2 bytes.

The K80 images use 8 strap indices with 7 distinct configurations, all GDDR5. Straps 14 and 15 reach the same groups
as straps 6 and 7.

## Known limits

- The board's strap is not in the file. `--strap` is the user's value. The decoder does not guess it.
- Selection mode 4 (HBM2 boards): the row register is not in the file. `--row` is the user's value.
- Slots: stock reads an entry per slot of a strap (GK104 / GK106 boards carry slot-1 entries). Which slot a board
  uses is not derived. The selected view takes slot 0 and lists the rest.
- Stock's requirement that the number of matched entries equals a per-GPU count cannot be checked from a file.
- Fields that no source names stay raw:
  - tweak dwords 6 to 10, 0x2c, 0x2e;
  - most strap-entry bytes;
  - Memory Clock Table header bytes from 6 on;
  - information-table bytes 2 to 3 and from 5 on.
- No units are given for tweak values.
- Training data and partition entries are reported by hash only. No stock reader of these tables was identified.
- BIT 'M' version 3 is not decoded.
- Turing and later are not in scope. The one Turing image has 'P' memory pointers outside its file.
