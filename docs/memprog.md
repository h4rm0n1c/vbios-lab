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

## Control registers

Besides whole words, stock sets single bits of control registers from the table rows. `registers` gives these bits with their
mask; the other bits of the register keep the card's value or belong to the sequence. GDDR5 only.

How the map was made: in an offline run of stock, one bit of the clock table row, of its strap entry or of its tweak entry was changed
in the driver's copy of the VBIOS, the tables were loaded again and the switch script was built. This was done for each bit, for
the switch up and the switch down, on a GTX 750 Ti (GM107) and a Tesla P40 (GP102): 2,460 runs. `regress/memprog-control.json` holds the results that
the test compares.

| Table bits | Register bits (`0x..` = `0x10f` or `0x9a0`) |
|---|---|
| base 0x08 bit 0 | `0x..200` bit 11 |
| base 0x08 bits 3:2, strap 0x07 bit 7 | `0x..808` bit 5: 1 if the first is 0 or the second is 1 |
| base 0x11 bits 3:2 | `0x..65c` bits 7:4 and 3:0: slot of the row's memory script |
| base 0x11 bit 4, 5 (Pascal) | `0x..d34` bit 27, 31; inverted in `0x9a1f34`, `0x9a1f38` bit 16 |
| base 0x11 bit 6, 7 (Pascal) | `0x..338` bit 8, `0x..978` bit 7 |
| base 0x13 bits 1:0 (Pascal) | `0x..8e0` bits 7:4 and 3:0: slot of a script of the second list |
| strap 0x01 bit 0, 1 | `0x..614` bit 8, `0x..610` bit 8 |
| strap 0x01 bit 2, 3, 5 | inverted: `0x..808` bit 21 (GM107 also 29), `0x..200` bit 12, `0x..330` bit 7 |
| strap 0x01 bit 6, 7 | `0x..348` bit 3, `0x..344` bit 0 |
| strap 0x02 bits 1:0, bit 4 | `0x..604` bits 9:8, `0x..348` bit 7 |
| strap 0x02 bit 6 (GM107), bit 7 | inverted: `0x..824` bit 13, bits 25:24 |
| strap 0x03 bits 3:0 | `0x..870`, in each of the 8 half bytes |
| strap 0x03 bits 5:4 | `0x1373ec` bits 17:16; clears one of `0x..824` bits 9, 19, 7, 5 (values 0 to 3) |
| strap 0x03 bits 7:6 | clears one of `0x..824` bits 10, 31, 8, 6; `0x..800` bits 5:4 = bits 5:4 xor bits 7:6 |
| strap 0x04 | `0x..694` bytes 1 and 3; `0x..698` and `0x..69c` in each byte if strap 0x07 bits 3:2 are 0, else 0 there |
| strap 0x07 bit 1 | `0x..910`, `0x..914`: bit 24; inverted in bits 17 and 31 |
| strap 0x07 bit 4 (GM107), bit 7 | inverted: `0x..824` bit 14; `0x..808` bits 23 and 25 (GM107 also 28) |
| strap 0x07 bit 5 | `0x..978` bit 8, with the DRAM PLL and strap 0x07 bits 3:2 = 2 |
| strap 0x08 bit 1, bits 3:2, bit 5, bit 7 | `0x..830` bit 14, bits 13:12; `0x..200` bit 24; inverted in `0x..348` bit 8 |
| timing 0x2b, 0x2c bits 12:6 | `0x..24c` bits 30:24: the larger of the two (0x2b: 5 bits on GM107, 6 on Pascal) |
| timing 0x2c bits 5:0 | `0x..250` bits 9:4 |
| timing 0x2f bits 4:2, 7:5; 0x30 bits 2:0 | `0x..610`, `0x..614` bits 14:12, 18:16, 30:28; `0x100778` bits 2:0, 6:4, 10:8 |
| timing 0x30 bits 7:3 (R2P) | `0x..224` bits 20:16 |
| timing 0x32 bits 6:4 (Pascal) | `0x9a1f30` bits 11:9 |

**Use flags.** When stock loads the tables it sets a flag for a field if some used row has it above 0 (for inverted fields: has it 0).
Without the flag it does not touch the register bits. `kept` lists these bits for the board (`_nv045883rm`).

**Script slots.** The clock table header points to a list of 3 scripts, on Pascal also to a second list of 2; each of 817 images has exactly
these counts. Stock loads them into slots in the order of the rows, after the script of the clock that the card runs at, which stays in the
slot in use (`_nv045445rm`). The tool assumes a card that starts at its lowest clock in slot 0.

**Compared with the recorded switches** (last value of each register, 15 scripts of four boards, whole words and control bits together): 450 registers equal, 14 differ.
On the P40 and the 750 Ti, whose own VBIOS we have, none differs. The 14 are `0x9a0604`, `0x9a0610`, `0x9a0614` and `0x100778` of the GTX 1070 and
GTX 1070 Ti. The VBIOS images of those two cards are not known, and none of the images in our collection gives the recorded values.

**Table bits without an effect on these four switches.** Base 0x04 to 0x07; base 0x09 to 0x10 (config 0 and 1; stock stores them);
strap 0x05, 0x09 and 0x0a bits 3:0, 7:6 (stored); header 0x06 to 0x0f. They can have an effect at another clock, with another memory type or on another board.

## Comparison with captures

`regress/memprog-captures.json` holds 13 captured stock scripts of five boards (Tesla P40, GTX 750 Ti, GTX 1070,
GTX 1070 Ti, GTX 1080 Ti). All captured values of the whole-word rules and of the PLLs (207) are equal; the control bits are counted above.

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
