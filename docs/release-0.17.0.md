# vbios-lab 0.17.0

The order of a memory clock switch, and a correction of the memory words. The MCP server has the same 47 tools as 0.16.0.

## Corrected

- **`vbios_memprog`, word `0x..29c`:** if the Memory Information Table entry of the memory has a clock limit, the driver sets bits 31:24 to a fixed value above 500 MHz and up to
  this limit: 0, or `0x22` on GM107 and GM108. All versions before this one gave the value of the timing table. The other words are not changed.
  550 of 2,213 pairs of image and strap in the corpus have a limit (355 with Hynix memory, 195 with Micron). Please run such boards again.
- **Empty timing entries:** some boards have a clock range without timings (all bytes 0). The driver does not switch to such a clock, and `vbios_memprog` now refuses it. Before, it
  gave the zeros as words. Of 2,213 pairs of image and strap, 36 have such a range.

## New

- **`memorder`** (command only): `python3 -m vbioslab memorder FILE --strap N --to MHZ` gives every step of the switch: register writes, waits, polls, training, with the reason and
  the driver function. GP102, GP104, GP106 and GP107 with GDDR5 or GDDR5X, and GM107.
- **How it was checked:** NVIDIA's driver 580.178.04 built the same switches offline. All steps are equal in 1,613 switches of 34 pairs of image and memory strap (Samsung, Micron and
  Hynix memory) and in those of a GTX 750 Ti. 19 of these pairs were chosen at random after the rules were ready.

See [memorder.md](memorder.md) for the rules, the comparison and the limits. No switch from this tool was run on a card.

## Fields

Nothing was renamed or removed. An inventory of version 0.16.0 must be built again, because it carries the version number.
