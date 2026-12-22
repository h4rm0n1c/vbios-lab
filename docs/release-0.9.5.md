# vbios-lab 0.9.5 release notes

## What this release adds

- **`vbios_memprog`** (new tool, 40 in total; command `memprog`): the register words that stock's memory switch writes for one strap
  value and memory clock, derived from the image. It covers the timing registers, mode register fields, the clock limit bits of
  `0x..338`, and the PLL and spread words of GDDR5 boards from GM107 to GP108 (GDDR5X without MR0). Each row has a mask: the
  other bits are not derived. Compared with 13 captured scripts of five boards: 207 of 207 values are equal. See [memprog.md](memprog.md).
- **`memseq`** (command): reads the PMU memory scripts from a trace, a listing, a Rust source or JSON. It checks them, compares
  their order, labels their words with `memprog`, and runs them on the stock GP10x interpreter offline. See [memseq.md](memseq.md).
- **`falcon-call`** (command): runs chosen functions of a stock PMU or SEC2 image offline from a state that the caller gives.
  See [firmware.md](firmware.md).

## Evidence

`vbios_memprog` is a derivation. `memseq run` and `falcon-call` are offline execution with invented register replies. None of
them shows that a clock is stable, that memory training passes, or that a word is safe on a board. No board was run with words
from this release.

The strap is not in the image. For three of the five boards in the comparison the strap was found from the timings, so their
timing rows are weaker evidence than those of the P40 and the GTX 750 Ti.

## Upgrade from 0.9.4

1. **Corpus inventory: rebuild** (the version stamp changes). See README "Upgrade an existing installation".
2. The stock call-site index (schema 9), firmware, stock HAL and evidence caches are kept.

## Known limitations

- Order, training, voltage steps and most control registers are not derived; `not_derived` in the reply lists them.
- Volta and later, HBM2 boards (GP100, GV100) and DDR3 boards are refused by `vbios_memprog`.
- `memseq run` has one interpreter image (GP10x). The PMU of Maxwell boards was not run.
- In a trace, a script that older words complete is marked `+oldN`. Check it before you use it as a capture.
