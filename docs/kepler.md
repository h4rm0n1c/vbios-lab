# Kepler: tables read by the R470 readers (from 0.5.0)

Kepler GPUs are not supported by the 580 driver, so the stock reference for Kepler is 470.256.02 (R470). In 0.4.0,
vbios-lab compared R470 with R580 readers by format strings only. That method did not find the readers of the
P-state table, the Virtual P-state table or the Power Sensors table. 0.5.0 finds these readers from the R470 BIT
parser instead: the parser stores each BIT 'P' dword in the VBIOS object, one getter function returns each
pointer, and the callers of the getters are the table readers. The code is in `vbioslab/kepler.py`, and the
citations are the `r470-*` keys in `vbioslab/evidence.py`.

All of this is static reading of `nv-kernel.o_binary` (objdump, pyelftools). Nothing ran on hardware. Function
names are the symbol names in the object file. The keys found this way have the layer "stock-derived (R470)" and
the status `reader`; the 0.4.0 keys found by format strings have the status `comparison` (see "Layers" in the
README).

Counts in this file are of the corpus at 0.5.0. The README states the counting rule.

| BIT 'P' | Table | R470 reader |
|---|---|---|
| +0x00 | P-state | `_nv000215rm` dispatch (0x40, 0x50, 0x60); 0x40: `_nv009421rm`, header `_nv000251rm`, entry `_nv009438rm` |
| +0x0c | Voltage Device Table | `_nv000210rm` (0x30, 0x40, 0x50: family by `& 0xf0`, then the exact version; 0x50 modes 0 to 3) |
| +0x18 | thermal coolers | `_nv000178rm` ('P' version 2 only), called from the thermal set-up `_nv011574rm` |
| +0x28 | Power Sensors | `_nv000213rm` dispatch: 0x1X `_nv009417rm`, 0x2X `_nv009418rm` |
| +0x2c | Power Policy | `_nv000212rm` dispatch: 0x1X reads nothing, 0x2X `_nv009415rm`, 0x3X `_nv009416rm` |
| +0x38 | Virtual P-state 1.0 | `_nv000226rm` |

## What is new

### Power Sensors 0x1X (`power_sensors`, all generations): `r470-psens10`

These tables were previously reported as unsupported. The R470 reader decodes them as follows:

- **Header.** The header must be at least 4 bytes. Byte 4 is read when the header is longer, and is kept raw.
- **Entry size and count.** An entry must be at least 11 bytes. R470 reads 3 bytes and 2 dwords, or 3 bytes and
  4 dwords when the entry is 19 bytes or more. There can be at most 32 entries.
- **Entry bytes.**
  - +0 bit 0 is a flag.
  - When byte +1 is 0, R470 skips the entry (`skipped_by_r470`).
  - Byte +2 is the index into the DCB I2C devices table. The device is looked up with the #1419 rule.
- **Device types.** R470 recognises 0x30 (ADS1112) and 0x4b to 0x4e:
  - INA219 and INA209: u16 +3 is the shunt (`shunt_raw`; R470 turns the 1/256 mOhm flag off), u16 +5 is the
    config, and u16 +7 is not named.
  - ADS1112: u32 +3. `value` is u16 × 1000, or u16 unchanged when bit 16 or 17 is set. Bits 18 to 20 and 21 to
    23 are kept raw.
  - INA3221: no field is read in this version.
- **Dword at +15.** For entries of 19 bytes or more, the dword at +15 is passed on (`dword15`).

The field positions agree with nouveau `iccsense.c`, which is the public layout. R470 is a driver for Kepler and
later: on Fermi images this is R470's reading, not that of a Fermi driver.

### Power Sensors 0x2X on Kepler: `r470-psens20`

R470 reads the same fields as the #1419 rule. It adds two things:

- A class above 3 rejects the whole table (`r470_flag`).
- On INA3221 entries of more than 20 bytes, it also reads u16 +13, byte +15, u16 +17 (0 means 0x1000, shown as
  `word17_r470`) and u16 +19. These are kept raw.

### Power Policy 0x1X (`power_policy`, all generations): `r470-pp10`, `pp10`

R470 accepts version 0x1X and reads nothing. The table is decoded with the envytools POWER BUDGET layout (public
layout):

- a 6-byte entry has u32 +2, the average;
- a longer entry has min, average and peak at +2, +6 and +10, and `unkn12` at +0x12 when the entry is 0x16 bytes
  or more.

There is no TGP index. Every Kepler table of this version in our corpus has 0 entries. A header below 4 bytes or an
entry below 6 bytes does not fit that layout: the section is `unsupported` (a vbios-lab bound, not a stock rule).

### Virtual P-state 1.0 on Kepler: `r470-vp10`

R470 accepts a version 0x10 table when:

- the header is at least 0x10 bytes;
- the table has 0 rows (valid and empty; checked before the base entry size), or the base entry is at least 5
  bytes;
- with a sub-entry below 2 bytes, R470 reads no row and returns success (the section is decoded, with no rows and
  a note).

A table with 0 rows is valid and empty. Any sub-entry count is accepted, including 0. vbios-lab uses this rule on
Kepler only when the nvdriver master rule refuses the table. When the master rule decodes it, the R470 reading is
added under `r470`.

- **Header.** R470 reads 16, 18, 20, 21, 22, 23 or 24 header bytes, by header size, and fills the bytes past the
  header itself:
  - byte 16 takes the value of byte 15, and byte 17 the value of byte 6, when the header is 0x11 bytes or less;
  - bytes 18, 19, 21, 22 and 23 become 0xff;
  - byte 20 becomes 0.
- **Header bytes 6 to 23** are row indices (0xff means none) for R470 slots (`r470_slots`). Byte 15 goes to slot
  0x11, byte 16 to 0x12 and byte 17 to 0x10. The row index counts skipped rows. This is the same as the R580
  reading in #1361.
- **Rows.** A row is used when byte +0 (the P-state id) is 1 to 15. u16 +1 and u16 +3 are kept as `word1` and
  `word3`; envytools calls them reqPower and reqSlowdownPower, in units of 10 mW.
- **Clocks.** Each clock u16 is in MHz and R470 multiplies it by 1000 (`clocks_khz`). R470 reads
  min(sub-entry count, rows - 1) clocks per row.

### P-state 4.0 on Kepler: `r470-pstate40`

- **Size bounds.** The header must be at least 27 bytes, the base entry at least 16 bytes and the clock entry at
  least 4 bytes. There can be at most 16 clocks.
- **Header dword +7.** The low byte selects a clock list, and bits 8 to 23 are a presence mask. Clock entry k has
  the API clock domain at position k of the list. R470 reads the lists from rodata through `_nv000148rm`.
- **Kepler.** Every Kepler image uses list 3. In list 3, entry 3 is domain 0x10 (MCLK), so R470 confirms the
  envytools memclk entry for Kepler. Fermi images use list 1, where entry 3 is 0x1000 (GPC2CLK by the nvdriver
  master naming) and MCLK is entry 5.
- **Clock value.** u16 & 0x3fff is MHz, and R470 multiplies it by 1000. Bits 14 and 15 are flags; the value 3 is
  invalid.

The section gets `r470`: the selector, the mask, the clock domains, `memory_clock_entry` and the R470 size bounds.

### Voltage Device Table 0x50 modes on Kepler: `r470-vdt50-modes`

R470 takes the mode from the low nibble of byte 4.

- **Mode 1 is GPIO VID, not PWM.** It is now decoded. The header fields are as in mode 2:
  - +6 mask byte;
  - +10 and +14, & 0x1fffff: min and max;
  - +18 and +22, low 24 bits: base and step, negative when bit 21 is set.

  The VID range is (min - base) / step to (max - base) / step. There is one GPIO entry per VID bit: bit 31 means
  valid, and bits 23 to 30 are the index. Bytes 0 and 1 name the GPIO; their meaning is not established.
  envytools prints this mode as PWM, because it reads byte 4 bit 0 as a PWM flag.
- **Mode 0.** R470 uses only entries with bit 31 set (`valid_r470`).
- **Mode 2.** The R470 arithmetic is added under `r470`. A `flag` marks a value that differs from the envytools
  reading. No real image has one.

### BIT 'P' +0x18, thermal coolers (`thermal_cooler`, Kepler): `r470-cooler`, `cooler-envytools`

- **Bounds.** The version must be 0x10. The header must be at least 4 bytes, and there can be at most 10 entries.
- **Entries.** R470 reads 5 dwords per entry (entries of 20 bytes or more), 4 dwords (16 to 19 bytes), or 2 dwords
  and a word.
- **Selection.** The cooler code `_nv019798rm` uses the first entry where byte 0 & 0xf is 1 and byte 1 & 7 is 1
  (`r470_selected_entry`). The words are kept raw. envytools names +8 PWM frequency, +10 duty max and +12 duty
  offset.

### Rejections noted

R470 rejects some versions:

- P-state versions other than 0x40, 0x50 and 0x60 (one GK110 image has 0x35);
- VDT versions other than 0x30, 0x40 and 0x50 (the same image has 0x20). R470 dispatches on `version & 0xf0` and
  then compares the exact version, so 0x51..0x5F are rejected too.

These sections get `r470_rejects`.

## Comparison with envytools (Kepler and Fermi images of the corpus)

The comparison found agreement on these fields:

- cooler selection and fields;
- Power Policy 0x10 entries;
- Power Sensors 0x10 mode byte, I2C device, INA shunt and config;
- vP 1.0 rows, ids, +1 and +3, clocks, and 14 header slots;
- P-state MCLK entry.

It found these disagreements:

- **VDT mode 1 (2 GK107 images).** envytools prints "Mode PWM, frequency 1 kHz, base 306250 µV". R470 reads GPIO
  VID. The header values support R470's reading: min 712500 = base + 65 × 6250, and max 1150000 = base + 135 × 6250.
- **VDT mode 0 (4 GK104 images).** Two zero entries with bit 31 clear are printed by envytools. R470 skips them.
- **Power Sensors 0x10 on GF110 (2 images).** INA219 rails have byte +1 = 0. envytools and nouveau use them, and
  R470 would skip them. No Fermi driver was read, so this is open for Fermi.
- **vP 1.0 with a 16-byte header (1 GK107 image).** envytools prints no turbo boost or rated TDP entry. R470
  substitutes byte 15 and byte 6. In this image no row is used, so the difference has no effect.

## Limits

- R470 is read statically. Every rule above is "what the reader does". Field meanings beyond positions are
  inference or public layout, as cited.
- These meanings are not established:
  - the Power Sensors 0x1X INA u16 +7, the ADS1112 bit fields and `dword15`;
  - the INA3221 extra words of 0x2X;
  - the vP `word1` and `word3` (envytools names only);
  - the R470 slot ids against API vP-state ids (the slot table is internal);
  - the cooler words;
  - the VDT mode 1 GPIO bytes.
- The meaning of shunt bit 14 (nouveau: disabled) is not settled: R470 stores the u16 unchanged at read time.
- The R470 cooler reader changes dword 2 for images where a VBIOS object field (0x9b0) is at most 0x5dab4d. That
  field is not identified, and vbios-lab keeps the raw words.
- Power Policy 0x1X has no stock reading at all. Its fields are envytools'.
- On Fermi images, the 0x1X Power Sensors and Power Policy decoders use the R470 reading or the public layout. No
  Fermi driver was read.
