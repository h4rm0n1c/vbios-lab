# vbios-lab

Tools for **comparing** NVIDIA VBIOS images: what structures a set of images has, which of them differ, and how.
It is a research instrument. It does not replace [envytools](https://github.com/envytools/envytools), which
decodes far more; it uses envytools as one of its sources.

Version 0.1.0 (preview). Python 3 standard library only, plus matplotlib for the figure. Tested with Python 3.13 and matplotlib 3.10.

## What it has found so far

The first study with it (64, later 82, Maxwell images) is nvdriver issue
[#1376](https://github.com/nvdriver/nvdriver/issues/1376). The figure below is from that study:

![Distinct byte contents of each BIT 'P' table across 56 GM107 images](results/maxwell-2026-12/variants.png)

- All 56 GM107 images share one structure (the same 19 BIT tokens, the same 'P' layout); the contents differ.
  One table is byte-identical in every image; the most varied one has 23 contents in 14 bytes.
- Four of eight GM206/GM200 images have a virtual P-state table with a 24-byte header, which nvdriver's
  decoder refused ([comment on nvdriver #1366](https://github.com/nvdriver/nvdriver/pull/1366#issuecomment-7644937648)).
- In 82 Maxwell images the rows selected by virtual P-state header bytes 15 and 17 always hold the same clock,
  so no image in the sample can test which byte feeds which state.
- Voltage-map mode 2 and the thermal end id 0xfe occur in none of the images.
- Comparing NVIDIA's public BIT document with real token bytes showed several nvdriver BIT token decoders
  reading the wrong layout (nvdriver #1369).
- An early version of the tool itself miscounted variants by hashing a fixed 32-byte window; the extent rule
  and a regression test come from that mistake.

The field models for the voltage map and the thermal records follow the layout rules published with nvdriver
[#1374](https://github.com/nvdriver/nvdriver/pull/1374) and [#1375](https://github.com/nvdriver/nvdriver/pull/1375).

## How it is built

```
vbioslab/inventory.py          file -> record (PCI ROM chain, BIT tokens, 'P' pointers, sized tables)
vbioslab/corpuslib.py          public table names; the extent rule
vbioslab/population.py         inventory -> roms.tsv, tables.tsv, variants.png
vbioslab/pairwise.py           raw and field-level comparison of two images
vbioslab/envytools_adapter.py  nvbios text -> board-structure table
vbioslab/synth.py              the synthetic test image (invented values)
```

There is nothing to install: run it from a checkout.

## What it does

```
python3 -m vbioslab inventory OUT.json FILE_OR_DIR [...]       one structural record per file
python3 -m vbioslab population INVENTORY.json OUTDIR           roms.tsv, tables.tsv, variants.png
python3 -m vbioslab pairwise INVENTORY.json SHA_A SHA_B        two images, table by table
python3 -m vbioslab envytools INVENTORY.json ENVY_DIR OUT.tsv  board structure from nvbios text output
python3 -m vbioslab synth OUT.rom                              the synthetic test image
```

- **inventory** reads each file by content, not by name: the PCI ROM image chain (PCIR and NPDE), any container
  prefix before the first image, checksums, the BIT header and tokens, and every pointer of the BIT 'P'
  version 2 token. The output is JSON with a schema id (`vbios-lab/inventory/1`).
- **population** writes one row per image and one row per image and table, with two hashes per table (below),
  and a figure of how many distinct contents each table has.
- **pairwise** compares two images. For each table it reports the raw difference, and for tables with a field
  model (voltage map, thermal records, virtual P-state) the fields that differ.
- **envytools** takes the text output of `nvbios` and extracts DCB outputs, connectors, I2C ports, GPIO tags and
  init-script register targets, so that they can be compared between images.

## Two things that must not be confused

**Known extent and upper-bound extent.** For a few tables the size follows from the table's own header and a
layout rule; that is the *known* extent (`sized_bytes`, `sized_sha256`). For every table the tool also takes
the bytes from the pointer to the next referenced structure; that is an *upper bound* (`extent_bytes`,
`extent_sha256`) and can include padding. A fixed-size window is never used: it reads into the next table.

**A different hash is not a different meaning.** Hashes count byte contents. The field models are the only
normalised comparison, and they exist for three tables.

## Layers

Every value in the output belongs to one layer, and the layer is named in the output:

| Layer | Meaning |
|---|---|
| `observed` | bytes read from the file |
| `inferred` | names from the PCI id list and from public table layouts |
| envytools | what `nvbios` printed (record the envytools revision with the run) |
| stock-derived | layout rules derived from a driver binary; cited, not included (see docs/layers.md) |

A public name is not a statement about what any driver does with the table.

## What is not here

No firmware image, no table dump, no driver binary. `.gitignore` refuses the usual image and archive
extensions. The tests use one synthetic image whose values are all invented (`vbioslab/synth.py`).
`results/` holds hashes, sizes and identifiers only.

## Support and limits

- Tested on Maxwell images (GM107, GM108, GM200, GM204, GM206). The chain and BIT reading also works on the
  G70 to Kepler images we tried; the 'P' table names and size rules are for BIT 'P' version 2 as Maxwell uses it.
- Chip names are inferred from PCI device ids. The structural decode (PCI ROM chain, BIT tokens, 'P' tables)
  does not use the BIOS version string or the BIT 'i' version bytes. Community-edited images whose version
  bytes stop envytools from recognising the chipset still decode here; a test covers an edited version, a
  1536-byte prefix and an x86 image followed by three EFI images.
- DCB, GPIO, I2C and init scripts are read through envytools, not natively.
- Truncated and malformed files become records (incomplete chain, no tables, or an `error` field); they are
  not dropped.
- Field models: voltage map version 0x20, thermal records, virtual P-state 1.0. Nothing is evaluated.

## Reproducing a population study

1. Assemble images yourself (see docs/acquisition.md; no downloader is provided for sites that forbid it).
2. `python3 -m vbioslab inventory inv.json DIR` then `python3 -m vbioslab population inv.json out/`.
3. Optional: build envytools, run `nvbios` on each image into a directory named by the first 16 hex digits of
   the file's SHA-256, then `python3 -m vbioslab envytools inv.json DIR out/board.tsv`.

## Tests

`python3 -m unittest discover -s tests`

## Licence

MIT for the code in this repository. envytools is a separate MIT project and is not included.
