# Memory switch register words (`vbios_memprog`)

`vbioslab/memprog.py` computes, from a VBIOS image, the register words that stock 580.178.04 writes when it changes the
memory clock of a GDDR5 board. Inputs are the strap value of the board and the target clock.

    vbios-lab memprog FILE --strap N --mhz M [--json OUT]

Families: GM107, GM108, GM200, GM204, GM206, GP102, GP104, GP106, GP107, GP108. All other images are refused.

## Rules

| Output | Source |
|---|---|
| timing registers `0x..290`, 294, 298, 29c, 2a0, 2a4, 2a8, 2ac, 2cc, 2e8, 248 | dwords 0 to 10 of the Memory Tweak Table (0x20) entry that byte 0 of the strap entry names, in the Memory Clock Table (0x11) range that holds the clock |
| MR0 bits 11:0 | `WL & 7`, `(CL - 5) << 3 & 0x78`, `(WR - 4) << 8 & 0xf00` |
| MR8 bits 1:0 | `CL > 20`, `WR > 19` |
| MR6 bits 11:4 | strap entry byte 6 |
| MR1 bits 5:0 | bits 3:2 and 1:0: timing bytes 46 and 47, bits 1:0. Bits 5:4: timing byte 46 bits 7:6 if bits 2:0 of byte 3 of the Memory Information Table entry are 2 (`_nv000180rm`, `_nv000298rm`), else bits 5:4 |
| `0x..d40` bit 5 | strap entry byte 8 bit 6 |
| `0x..338` bits 11:10 | 3 if the clock is above the limit in the Memory Information Table entry (bytes 5 and 6, bits 12:0, MHz; 0 = no limit), else 0 |
| `0x132024`, `0x132030`, `0x132034` | reference PLL: limits from PLL info entry 0x0c; spread on, direction and amount from memory map bytes 17 (bits 0, 1) and 18 |
| `0x132004` | DRAM PLL: limits from PLL info entry 0x04; used above the VCO maximum of the reference PLL |

`0x..` is `0x10f` on Maxwell and `0x9a0` on Pascal. PLL output: `f_ref = ref * (N + 0.5 + SDM / 8192) / (M * P)` and
`f_mem = f_ref * N_dram / M_dram`.

The strap is not in the file. Stock reads it from `0x101000` bits 5:2 on GM107 to GM206, and from `0x10ebb0` bits 4:0 on
GP100 to GP108 (`_nv006018rm`). The two registers can differ: a GP107 board reads 0 in the first and 7 in the second,
and its timings are those of strap 7.

## Comparison with captures

`regress/memprog-captures.json` holds 13 captured stock scripts of five boards (Tesla P40, GTX 750 Ti, GTX 1070,
GTX 1070 Ti, GTX 1080 Ti). All 207 captured values of the derived registers are equal.

- The rules were found on the P40 and, for the PLLs, on the P40, GTX 1070 and GTX 1070 Ti. The GTX 750 Ti (PLL and timing words)
  is an independent test. The PLL words of the GTX 1080 Ti were computed before the comparison.
- The straps of the P40 and the 750 Ti are read in the traces. For the other three boards the strap is the one that fits all
  scripts of the board, so their timing rows are weaker evidence. Their images are not from the captured boards.
- MR1 bits 5:4: only the P40 image has the value 2 in the information entry; the other four boards have 3. Both cases match.
- `0x..338` bits 11:10: only the GTX 1070 image has a limit (3800 MHz) for its strap, and only its 4004 MHz script sets the bits.
- GDDR5X at 5505 MHz: MR0 and bit 28 of `0x..2a0` differ from the GDDR5 rules. They are left out.

## Comparison with cards

Other people read the registers of their cards under stock 580.178.04, with the strap, and compared them with the calculated words. All values are equal
([nvdriver #5106](https://github.com/nvdriver/nvdriver/issues/5106)).

| Card | Chip | Strap | Equal words |
|---|---|---|---|
| Quadro K2200 | GM107 | 4 | all that both have, P0 |
| Tesla M10 | GM107 | 7 | 20 at 405 MHz, 21 at 2600 MHz |
| Quadro M2200 | GM206 | 1 | 20 at 405 MHz, 21 at 2754 MHz |
| Quadro P4000 | GP104 | 2 | 20 at 405 MHz, 21 at 3802 MHz |
| Tesla P4 | GP104 | 0 | 20 at 405 MHz, 21 at 3003 MHz |

The P4 was compared with this tool. The M2200, the P4000 and the M10 were compared with the Rust version of the same rules in nvdriver #5226, which gives the same answers as
this tool for 529,246 requests on 802 images.

The M10 values come from one card, and the VBIOS of the same version from two others.

## Limits

- The words are an offline derivation. No board was run with words from this tool.
- Stock writes a register only when its value changes, so a captured script can lack a word.
- `not_derived` lists what the rows leave out: order, polls and training, the control registers whose other bits come from
  the current value, and voltage.
- 51 GM107 images of the corpus, and no other Maxwell or Pascal image, have two table entries for 0 to 162 MHz with different timings. The tool takes
  the first, as stock does (`_nv045096rm`).
- A clock above the table uses the last row, as in stock, and the reply says `above_table: true`. Before 0.10.3 the tool refused such a
  clock, and a clock between two rows. See [memory.md](memory.md) for the rule.
- Four GP106 and GP107 images have two Memory Information Table entries with different groups for strap 1. Stock expects one entry
  and reports an error (0x4a, `_nv000180rm`), so the tool refuses that strap.
- `_nv020814rm` can skip the `0x..338` limit rule by a flag of ClockManager. The tool does not model that flag.
- A clock inside a Memory Clock Table range is not shown to be stable.
- Refused: a clock between the reference PLL maximum and the DRAM PLL minimum, and boards with an integer-only reference PLL.
  No capture shows those paths.
