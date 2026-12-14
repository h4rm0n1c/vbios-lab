# vbios-lab

Tools for **comparing** NVIDIA VBIOS images: what structures a set of images has, which of them differ, and how,
and what the structures whose layout is established say about each board.
It is a research instrument. It does not replace [envytools](https://github.com/envytools/envytools), which
decodes far more; it uses envytools as one of its sources and as a reference.

Version 0.4.0. Python 3 standard library only, plus matplotlib for the one figure. Tested with Python 3.13 and
matplotlib 3.10.

## What it has found so far

The first study with it (64, later 82, Maxwell images) is nvdriver issue
[#1376](https://github.com/nvdriver/nvdriver/issues/1376). The figure below is from that study (version 0.1.0):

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
- Version 0.3.0 on 856 distinct files (732 legacy images; Pascal 320, Volta 8): in 177 of the 181 Pascal
  images with a non-zero Factory OC section 1 [0], section 2 [0] minus section 1 [0] is the board's reference
  base clock within 1 MHz (GPC2; the other four differ by 26 to 76 MHz), which supports the pending #1451
  reading. Pascal and Volta images keep the board subsystem in a 0x14-byte NPDE (307 of 307 agree with the IFR
  header). Seven files with Pascal device ids carry Fermi-era tables.
- Version 0.4.0 on 1,212 distinct files (1,051 legacy images; Kepler 253, Tesla-era 29) adds Kepler. Each Kepler
  decode says whether R470's reader of that table matches R580's (evidence `r470-*`) or was not checked
  (`r470_note`). 44 of the new images are
  copies that Apple system firmware carries for the GPUs of its Macs.
- An early version of the tool itself miscounted variants by hashing a fixed 32-byte window; the extent rule
  and a regression test come from that mistake.

## How it is built

```
vbioslab/container.py          IFR (NVGI) prefix, PCI ROM image chain, pointer adjustment, InfoROM location
vbioslab/bit.py                BIT header and token directory; decoders of tokens 'B', 'C', 'M', 'U', 'P', 'i'
vbioslab/tables.py             decoders of tables behind BIT 'P' (by version); voltage-map evaluation
vbioslab/perf.py               Clocks table ('C' v2), P-state 5.0, vP-state 2.x, Factory OC reading, Boost, CSTEP
vbioslab/power.py              Voltage Device 5.0 / 1.x, Voltage Rail, VFE 0x30, voltage map 0x10, Power Sensors, INA3221
vbioslab/display.py            DCB 4.x devices, connector table, CCB I2C / DP AUX ports
vbioslab/decode.py             all decoders for one image; the list of what is not decoded
vbioslab/evidence.py           evidence layers and the citation of every decoded section
vbioslab/catalogue.py          PCI device id -> chip and generation (public PCI ID list; nvdriver chip profiles)
vbioslab/inventory.py          file -> record (structure, hashes, decoded sections)
vbioslab/views.py              one-row summary and flat field map of a record
vbioslab/profile.py            board profile of one file
vbioslab/population.py         inventory -> roms.tsv, tables.tsv, decoded.tsv, distributions.tsv, variants.png
vbioslab/popstudies.py         the population studies of nvdriver #1530 to #1534 (population --out)
vbioslab/pairwise.py           raw and decoded comparison of two images
vbioslab/coverage.py           counts by generation, chip, board, table version, source; duplicates
vbioslab/provenance.py         inventory against acquisition manifests
vbioslab/selection.py          the select command (condition language, no eval)
vbioslab/envytools_adapter.py  nvbios text -> board-structure table
vbioslab/corpuslib.py          public table names; the extent rule; inventory loading and identity
vbioslab/synth.py              synthetic test images (invented values)
```

There is nothing to install: run it from a checkout.

## What it does

```
python3 -m vbioslab inventory OUT.json FILE_OR_DIR [...] [--files-from LIST] [--update]   one record per file
python3 -m vbioslab profile FILE [--json OUT] [--voltage-eval SPEEDO:FUSE_VERSION:TEMPERATURE]
python3 -m vbioslab population INVENTORY.json OUTDIR [--no-figure]
python3 -m vbioslab population INVENTORY.json --out DIR [--manifest TSV ...] [--study 1|2|3|4|5|all] [--no-figure]
python3 -m vbioslab pairwise INVENTORY.json SHA_A SHA_B        two images: raw tables and decoded fields
python3 -m vbioslab envytools INVENTORY.json ENVY_DIR OUT.tsv  board structure from nvbios text output
python3 -m vbioslab synth OUT.rom [--full] [--nvgi] [--ccb41] [--pp30] [--pascal]
python3 -m vbioslab coverage INVENTORY.json [--manifest TSV ...] [--out DIR]   counts, duplicates, wrapper variants
python3 -m vbioslab provenance INVENTORY.json --manifest TSV [...] [--all]    manifest consistency
python3 -m vbioslab select INVENTORY.json CONDITION [...]                      images by decoded fields
```

- **inventory** reads each file by content, not by name. It finds the image (at offset 0, behind an IFR
  "NVGI" prefix by the stock IFR decode, or behind any other prefix), walks the image chain as the driver
  does, locates the checksum-valid BIT header, lists the tokens and every BIT 'P' pointer, and decodes every
  structure whose layout is established (table below). The output is JSON with schema id
  `vbios-lab/inventory/2`. Identity is the SHA-256 of the whole file; copies of one file count once.
- **profile** prints one board: identity (full SHA-256, PCI ids, BIOS version from 'B'), containers and image
  chain, BIT tokens, P-states and virtual P-states, memory token, power policy limits, thermal records,
  voltage map summary, DCB outputs with their CCB ports, InfoROM location, PERF TEST SPEC, and the list of what
  is not decoded. Every section names its evidence; the citations are printed at the end and stored in the
  JSON. `--voltage-eval` evaluates the voltage map with caller-supplied inputs only (see Limits).
- **population** writes one row per image (`roms.tsv`), one row per image and 'P' table with the two
  extents and their hashes (`tables.tsv`), one row per image of selected decoded values (`decoded.tsv`), and
  per inferred family the distribution of each decoded value (`distributions.tsv`: TGP limits, P0 memory
  clock, BIOS versions, DCB output counts and types, CCB port maps, InfoROM presence, ...). The output is
  sorted and does not depend on the order of the inventory.
- **pairwise** compares two images. Raw: for each 'P' table, identical / differing byte offsets / different
  extent. Decoded: for every decoded section, the fields whose values differ. Pointers and offsets are counted
  apart, so a table that only moved is not reported as a different value. Images are selected by full SHA-256
  or by a prefix that matches exactly one image; an ambiguous prefix is an error.
- **inventory --update** (or `--cache`) reuses the records of an existing OUT.json made by the same tool
  version: a file whose path, size and mtime are unchanged keeps its record; a file with the full SHA-256 of a
  cached record gets a copy of it. The output equals a fresh run. `--files-from LIST` reads paths from a file.
- **coverage** counts distinct files and distinct legacy images (first image of the chain) by generation, chip,
  board (device and version-aware subsystem), decoded table version and status, and source. The source of a
  file comes from acquisition manifests (TSV with `path` and `sha256` columns; `source_url`/`url` host, else
  `source`); a manifest without those columns is refused with the reason. It also counts file duplicates (one
  SHA-256, several paths) and wrapper variants (one first-image SHA-256, several files); `--out` writes
  `coverage.tsv` and `duplicates.tsv`.
- **provenance** checks an inventory against its manifests: NVIDIA files no manifest names (by path or
  SHA-256), rows whose file is missing or has another SHA-256, rows marked failed, a listed BIOS version that
  differs from BIT 'B' (OEM system BIOS versions are counted apart as not comparable), and a listed chip (the
  `chip` column, or a chip named in `listed_model`) that differs from the catalogue chip of the device id.
- **select** prints the full SHA-256 and path of every image for which all conditions hold, for use with
  `profile` and `pairwise`. Conditions: `KEY=VALUE`, `!=`, `>`, `>=`, `<`, `<=`, `~` (contains),
  `KEY in A,B,C`, `has:SECTION`, `version:SECTION=0x10`, and `!` in front of any of them. KEY is a summary
  field (`chip`, `generation`, `device`, `subsystem`, `bios_version`, `tgp_rated_mw`, ...) or a dotted path
  into the record (`decoded.pstate.header.entry_count`). Nothing is evaluated as code.
- **envytools** takes the text output of `nvbios` and extracts DCB outputs, connectors, I2C ports, GPIO tags and
  init-script register targets. The text of an image must be named by the full SHA-256 of the file.

## Decoded structures and their evidence

"merged": the layout rule is in nvdriver master. "pending": it is in an open nvdriver pull request or a
research record posted on one, not merged. Unknown versions are reported as `unsupported` with the version;
fields without an established meaning stay raw as `[offset, width, value]`.

| Structure | Versions decoded | Evidence | Status |
|---|---|---|---|
| IFR (NVGI) prefix | IFR 1, 2, 3 (RFRD) | stock `_nv059939rm` decode, nvdriver master `rom_prom`/`rom_descriptors`; #1479 | merged (consolidation pending) |
| Image chain | PCIR / NPDS / RGIS, NPDE 0x100/0x101 | master `rom_validate::npde`, `parse_owned_gv100`; lessons of #1470 | merged |
| Image extent (chain end) | | #1468 | pending |
| Pointer adjustment past image 0 | | master `prom_expansion_rom_delta` (`_nv060069rm`) | merged |
| BIT header | checksum-valid header | master `rom_bit::locate_validated` | merged |
| BIT token directory | 6- and 8-byte entries | master `rom_bit::read_bit_token` | merged |
| BIT 'B' BIOSDATA | 0, 1, 2 | #1380 | merged |
| BIT 'C' clock pointers | 1 (14, 16 bytes), 2 (24+ bytes) | #1379 | merged |
| BIT 'M' memory pointers | 2 (13+ bytes) | #1377 | merged |
| BIT 'U' display pointers | 1 | #1377 (public document only) | merged |
| BIT 'P' pointers | 1, 2 (voltage/thermal exchanged) | #1369; voltage map #1374 | merged |
| BIT 'P' power pointers (dwords 10, 11) | 2 | #1414 | pending |
| BIT 'P' PERF TEST SPEC pointer (dword 17) | 2 | #1415 | pending |
| BIT 'i' version bytes, chip SKU | 2 | envytools; master `chip_sku_from_bit_i` | public layout |
| P-state Table | 0x40: P0 = id 0x0f, domain 3 = memory clock | #1314 (GM10x); #1406 (GM20x) | merged; GM20x pending |
| Virtual P-state Table | 0x10 (base 5, 2 x 1): byte 16 selects 0x400, key 0 = row 0 | master `prom_vpstate_v10_boost_khz` | merged |
| Virtual P-state non-zero selector as row | 0x10 | #1366 | pending |
| Voltage map | 0x20 (modes 0 to 3, 22-bit limits) | #1374 | merged |
| Voltage-map evaluation | 0x20, caller inputs only | #1444 | pending |
| Thermal records | 0x20 and above | #1375 | merged |
| Power Policy (TGP limits) | 0x2X | research record on #1413 (comment 7681902037) | pending |
| Power Policy (TGP limits) | 0x3X | #1413 | pending |
| PERF TEST SPEC | header 13, 14+ (positional fields) | #1415 | pending |
| Factory OC (BIT 'P' +0x98) | 0x10 structure ([flag, value] sections) | #1451: no stock derivation | pending, observed |
| DCB 4.x devices | 0x40 to 0x42, entry 8 bytes | master `rom_dcb`, `display_outputs` | merged |
| DCB device type 8 (WFD) | | #1407 | pending |
| DCB connector table | 4-byte entries | DCB 4.x specification, master `DcbConnectorEntry` | public layout |
| CCB ports | version <= 0x40 (access 5 / 6, port 3:0, speed 7:4) | #1455 (stock `_nv021796rm`) | pending |
| CCB ports | version > 0x40 (I2C 4:0, AUX 9:5) | master `decode_v41`; #1455 | merged |
| InfoROM location | code-type 0x70 images, ISBN record type RI | stock `_nv037083rm`, issue #1454 | pending |
| P-state Table | 0x50: header, entries, clock entries; nominal and max MHz; P0 = first level 0x0f; P0 MCLK = max(nominal, max) | master `read_prom_vbios_p0_clocks` (#636, #786) | merged |
| P-state Table 5.0 min MHz, boot level (+7), P-state = 0xf - level | 0x50 | #530 | pending |
| Clocks table ('C' v2 dword 2) | 0x10, 0x35: header, clocksHAL -> domain 0 (GPC2CLK / GPCCLK, kHz per MHz), MCLK index | master `read_prom_vbios_p0_clocks` | merged (code, no REA record) |
| Clocks table entries | usage, programming range, MASTER OC delta range, SLAVE master; clocksHAL 2 domain names | #530, #1451 fixtures | pending |
| Virtual P-state Table | 0x20, 0x21: header, rows (MHz bits 0..13), +7 TURBO_BOOST = vP-state 0x400, level and range rules | #797 (stock REA), #786 | merged |
| Virtual P-state 2.x +6 / +8 / +11 | RATED_TDP, BOOST, CUDA_MAX | master code comments (no stock record; envytools differs) | merged code |
| Factory OC reading | 0x10: flag 1 = used; section 2 [0] base, [1] boost; section 1 [0] GPC delta; MCLK slot by the Clocks table | #1451 (no stock derivation); corpus relation in Limits | pending, observed |
| Voltage Device Table ('P'+0x0c) | 0x50 header: mode, PWM Hz, min / max, base / scale (22-bit signed); entries kept as count only | #1416 (`_nv000251rm`) | pending |
| Voltage Device ('P'+0x6c) | 0x1X, entry >= 24: type, rail, settle, PWM Hz, min / max / base / scale, operation | #1313, #332 | pending |
| Voltage Rail ('P'+0x68) | 0x1X / 0x2X: split rail flag, boot uV; v1 VFE indices | #1313 (`_nv000915rm`) | pending |
| VFE table ('P'+0x20) | 0x30: header, variable types, equation type / variable / next / output; parameters positional | #332; master GV100 reader (one capture) | pending; merged (observed) |
| Voltage map | 0x1X: min / max (& 0x1fffff), three coefficients | merged report `vbios-voltage-map-rea/parser.md`; envytools header | merged |
| Power Sensors ('P'+0x28) | >= 0x20: class, I2C device index, shunts (mOhm or 1/256 mOhm), config word | #1419 (`_nv013039rm`); envytools for the config name | pending |
| External power monitor | DCB I2C devices table: type (0x4e INA3221), address, port select; port table logical port; CCB entry | #1419 (`_nv060134rm`) | pending |
| Boost table ('P'+0x30) | 0x11: rows (level, domain index, min / max MHz), sub-entries | envytools; #1361 (GM107 level / domain word) | public layout; pending |
| CSTEP table ('P'+0x34) | 0x10: index records (level, domain, entry range), entries (MHz, voltage-map entry) | envytools; #1361 | public layout; pending |
| Voltage Device Table ('P'+0x0c), GPIO mode | 0x50, mode 2: VID GPIO mask, base, step, min / max, VID levels | envytools | public layout |
| P-state Table 4.0 memory clock on Kepler | 0x40: clock entry 3 | envytools (chipsets 0xe4..0x12f) | public layout |
| Kepler: R470 readers | see "Kepler" below | static comparison of 470.256.02 with 580.178.04 | `r470` |

Not decoded (the reason is in `decode.NOT_DECODED` and in every profile): memory timing tables and the 'M'
memory tables (no nvdriver reader; the strap translation that picks an entry is not established), Voltage
Device 5.0 entries and non-PWM modes, voltage policy / power topology / power leakage / thermal channel (only a
GV100 capture or #1313), VFE parameters, the Clock Programming table, Power Policy 0x4X, Power Sensors 0x10,
thermal tables of Pascal and later, DCB GPIO tables and init scripts (read through the envytools command), DCB
4.3, BIT 'M' versions 1 and 3, and the contents of an InfoROM.

## Kepler

Kepler images (GK104, GK106, GK107, GK110 / GK110B, GK208 / GK208B, GK210 by the catalogue; PMC_BOOT_42
architecture 0x0e / 0x0f / 0x10 from the R470 chip table in nvdriver #1238) have the same BIT token set as
Maxwell, and most tables behind 'P' have the same versions. The stock reference for Kepler is NVIDIA's R470
(470.256.02), not R580. For each table, the R470 reader was found by its format strings and compared with the
R580 reader that the decoder follows (evidence keys `r470-*`, layer "stock-derived (R470)"). A Kepler section
whose R470 reader was not found or not compared carries `r470_note`.

| Table ('P' offset) | Kepler | Maxwell1 | Maxwell2 | R470 reader against R580 |
|---|---|---|---|---|
| 'P' token size | 68, 72, 80, 84, 88, 100, 104 | 104 | 104 | |
| 'C' / 'p' tokens | C1 14 or 16 bytes; p1 | C1 16; p2 | C1 16; p2 | not compared |
| P-state (+0x00) | 0x40, header 29 / 30, base entry 21 / 25 / 26 | 0x40, header 33, base 32 | 0x40, header 35 | not found; memory clock in entry 3 by envytools (not on GK210, which envytools does not know) |
| Voltage Device Table (+0x0c) | 0x50, header 26 / 27 / 29; mode 2 GPIO from the header (172), 3 PWM (42), 0 GPIO entries (23), 1 (2, not decoded) | 0x50 PWM | 0x50 PWM or mode 2 | `_nv000210rm`: same formats, same mode field; mode handlers not compared |
| Thermal (+0x10) | 0x24 | 0x24 | 0x24 | `_nv039875rm` = `_nv059504rm` |
| +0x18 | 0x10 table present (entry 16 or 20 bytes) | absent | absent | not decoded |
| Voltage map (+0x20) | 0x20, header 10 / 12 / 13, entry 34 / 38 | 0x20, header 13 | 0x20, header 15 | `_nv000229rm` = `_nv000274rm` |
| Power Sensors (+0x28) | 0x20, header 4, entry 13 / 17 / 21; 0x10 on 30 early GK107 (unsupported) | 0x20, header 8 | 0x20, header 8 | no R470 reader with the R580 formats |
| Power Policy (+0x2c) | 0x20, header 31 or 13; 0x10 on 30 early GK107 (unsupported) | 0x20 / 0x30 | 0x30 | `_nv009415rm`: same formats and 0x2X bounds |
| Boost (+0x30) / CSTEP (+0x34) | 0x11 / 0x10 (CSTEP header 6 or 7) | same | same | `_nv000203rm` / `_nv000207rm` = R580 |
| Virtual P-state (+0x38) | 0x10, header 0x12..0x17; 24 early GK107 tables have no clock entry (refused, as nvdriver) | 0x10, 0x17 | 0x10, 0x17 or 0x18 | not found |
| PERF TEST SPEC (+0x44) | 0x10, header 13 or 14 | header 14 | header 14 | `_nv000206rm` = `_nv000248rm` |
| DCB / CCB | 4.0 / 4.0 | 4.0 / 4.0 | 4.1 / 4.1 | not compared |

Corpus (2026-12-14): 250 Kepler files, 237 legacy images (GK104 88, GK106 45, GK107 39, GK110 43, GK180 1,
GK208 19, GK210 2); 10 OEM carves hold only an EFI or continuation image and have no legacy image. One GK110-id
file carries a 'P' version 1 token with P-state 0x35 (flagged by `structure_note`).

"=" means the same format strings and the same compare constants. This shows that R470 carries the same reader;
it is not a derivation of every branch.

## Two things that must not be confused

**Known extent and upper-bound extent.** For a few tables the size follows from the table's own header and a
layout rule; that is the *known* extent (`sized_bytes`, `sized_sha256`, computed only for the table version the
rule belongs to). For every table the tool also takes the bytes from the table to the next referenced
structure; that is an *upper bound* (`extent_bytes`, `extent_sha256`) and can include padding. A fixed-size
window is never used: it reads into the next table.

**A different hash is not a different meaning.** Hashes count byte contents. The decoded sections are the
normalised comparison, and pairwise reports moved tables (position fields) apart from changed values.

## Layers

Every value belongs to one layer, and each decoded section names its evidence keys (`vbioslab/evidence.py`):

| Layer | Meaning |
|---|---|
| `observed` | bytes read from the file |
| public layout | names and fields from public sources (NVIDIA documents, envytools, Nouveau) |
| stock-derived | layout rules derived from a driver binary in nvdriver work; cited (merged or pending), not included |
| `inference` | our conclusion (family from the PCI id, units of the power limits, the InfoROM translation) |
| envytools | what `nvbios` printed (record the envytools revision with the run) |

A public name is not a statement about what any driver does with the table. See docs/layers.md.

## Subsystem

`subsystem_at_0x54` is the raw dword at image+0x54 (where envytools reads the subsystem). It is the board's
subsystem vendor:device on Maxwell and older images and on Pascal images with a short NPDE, but reads
`0000:0000` or `PMID` in Pascal and Volta images whose first NPDE is 0x14 bytes long. `subsystem` takes the
structure version into account:

| Image | Location | Evidence |
|---|---|---|
| first NPDE 0x14 bytes or longer, dword +0x10 not zero | NPDE+0x10 (vendor), +0x12 (device) | inference: corpus observation |
| otherwise, image+0x54 not `0000:0000` and not `PMID` | image+0x54, +0x56 | public layout (envytools) |
| otherwise | unknown, with the reason | |

The NPDE location is not in any driver code or public document we have; it is our observation that NPDE+0x10
equals the subsystem dword of the IFR header (file offset 0x0c) in all 307 corpus files that have both, and the
listed board vendor except on boards that carry NVIDIA's reference id. Maxwell images with a 0x14-byte NPDE hold
zero there and fall back to image+0x54. When the file has an IFR header, `subsystem.ifr_header` and
`agrees_with_ifr_header` give the cross-check.

## Coordinates

Pointers stored in the ROM are image-relative. The inventory keeps them as stored (`ptr`) and as resolved
image-relative offsets (`rel`, after the adjustment for code-type-3 images). File offsets are `prefix_bytes +
rel`. The same image behind an IFR prefix, behind another prefix or at offset 0 gives the same decoded
sections; only file offsets and the container fields differ.

## Schema 2 (from 0.2.0)

`vbios-lab/inventory/2` replaces `/1`. Inventories of schema 1 are refused by the other commands; re-run
`inventory`. Changes:

- The image chain is walked as the driver walks it (NPDE at the aligned absolute position, 16-bit NPDE length,
  short-NPDE rule, NPDE revision check, the walk going on past a PCIR "last" bit when the NPDE says so), not
  found by scanning for `55 AA`. `chain[].last` follows those rules; `images[]` has new fields (`rel`, `ds`,
  `npde`, `pcir_last`, `isbn_rel`, `sha256`).
- New: `file_kind` (image-at-0, raw-ifr, other-prefix), `ifr`, `chain_end_rel`, `chain_notes`, `expansion`,
  `bit.checksum_valid`, BIT token `rel`, 'P' table `rel`, and `decoded`.
- BIT token pointers are 32-bit when the token size is 8 or more.
- 'P' table `head` is 4 bytes (was 8); `raw` (table bytes) is gone: outputs hold hashes and decoded fields only.
- Known extents are computed only for the table version of their rule.
- `pairwise` takes full hashes or unambiguous prefixes; the envytools command needs files named by the full hash.

0.4.0 keeps schema 2 and adds `r470_note`, the `vdt50-gpio` fields of Voltage Device Table modes 2 and 0 and the
Kepler memory clock of P-state 4.0. `coverage` counts a legacy image only when the chain starts with code type 0.
The catalogue adds the older devices found in Apple system firmware (G84, G96, GT216, GF108M, C79, MCP7A, MCP89).

0.3.0 keeps schema 2: no field changes its meaning, so there is no migration. It adds fields: `subsystem`
(version-aware; `subsystem_at_0x54` stays the raw dword), `mtime_ns`, `inferred.generation`, `pci_ids_label`,
`pci_ids_name`, `catalogue_source`, `nvdriver_boot42`, `structure_note`, and the decoded sections
`clock_domains`, `voltage`, `voltage_device`, `voltage_rail`, `power_sensors`, `boost`, `cstep` (and new
versions inside `pstate`, `virtual_pstate`, `voltage_map`, `factory_oc`). `inferred.family` is now a chip name
from the catalogue (`GP104`, not the range label `GP102/GP104`) or `unknown`. Re-run `inventory` to get them;
`--update` does not reuse records of another tool version.

## Examples (synthetic image; all values invented)

```
$ python3 -m vbioslab synth /tmp/s.rom --full --nvgi
$ python3 -m vbioslab profile /tmp/s.rom
sha256    2e0f4679952d2a00237afb966406da65fcd6ebff39f01844d39ef2cdb95416b1  (15872 bytes)
device    10de:1380 (GeForce GTX 750 Ti)  chip GM107 Maxwell1 (inference: catalogue)
subsystem 1234:5678 at image+0x54; IFR header 1234:5678 [subsystem-0x54: public layout, n/a]
BIOS      12.34.56.78.9A (BIT 'B')  string 12.34.56.78.9A (observed)
container raw-ifr, image at file 0x600, IFR version 1 ok [chain: stock-derived, merged, ...]
  image rel 0x000000 type 0x00    8192 bytes checksum True
  image rel 0x002000 type 0x03     512 bytes checksum not checked
  ...
P-states  decoded version 0x40 [bit-P: stock-derived, merged, pstate40: stock-derived, merged]
  id 0x0f (P0)  clock words [900, 1000, 1100, 17618]  memory clock 1234 MHz
power     decoded version 0x20 [bit-P-power: stock-derived, pending, pp20: stock-derived, pending, ...]
  3 entries, TGP index 2; TGP limits (mW): {'min': 25000, 'rated': 41000, 'max': 41000, 'class': 1}
display   DCB decoded version 0x40 [ccb40: stock-derived, pending, ...]
  entry 0: TMDS ccb 0 heads 0x3 connector 0 (type 0x30 DVI-I) or 0x1 loc 0
  entry 1: DP ccb 1 heads 0x3 connector 1 (type 0x46 DisplayPort) or 0x2 loc 0
  CCB version 0x40: 0:i2c0 1:aux1
InfoROM   located: area rel 0x291e (file 0x2f1e), size 0x400, JFFS at file offset True; seen ['ISBN BV', 'ISBN RI'] [...]
```

```
$ python3 -m vbioslab synth /tmp/p.rom --pascal
$ python3 -m vbioslab profile /tmp/p.rom
sha256    0882488beff2011f5974ffe76c0e68341cbb5c38e604247f92715f2ae009570f  (8192 bytes)
device    10de:1c82 (GeForce GTX 1050 Ti)  chip GP107 Pascal (inference: catalogue)
subsystem 4321:abcd at npde+0x10 [subsystem-npde: inference, n/a]
...
clocks    Clocks table decoded version 0x10 [bit-C: stock-derived, merged, clkdom: stock-derived, merged, ...]
  clocksHAL 2: domain 0 GPC2CLK (kHz = MHz x 500), MCLK index 2
  0: MASTER GPC2CLK OC delta -300..2000 MHz
  ...
P-states  decoded version 0x50 [bit-P: stock-derived, merged, pstate50: stock-derived, merged, ...]
  level 0x0f (P0)  nominal/min/max MHz GPC2CLK:1100/300/3500 XBAR2CLK:500/100/900 MCLK:3500/3500/3600 ...
  P0: {'domain0': 'GPC2CLK', ..., 'gpc_max_khz': 1750000, 'mclk_index': 2, 'mclk_mhz': 3600, ...}
vP-states decoded version 0x20 [bit-P-vpstate: stock-derived, merged, vpstate2x: stock-derived, merged, ...]
  turbo_boost: row 2 3100 MHz = 1550000 kHz GPC2CLK [vpstate2x: stock-derived, merged]
sensors   decoded version 0x20 [bit-P-power: stock-derived, pending, psens: stock-derived, pending, ...]
  0: class 1 I2C device 0, shunts [5.0, 5.0, 2.0] mOhm; INA3221 at 0x40, port 2
factory OC decoded version 0x10 [foc: observed, pending, foc-1451: observed, pending, foc-reference: inference, pending]
  #1451 reading (pending): {'gpc_delta_khz': 200000, 'factory_base_khz': 3000000, 'factory_boost_khz': 3300000, ...}
```

```
$ python3 -m vbioslab synth /tmp/a.rom; python3 -m vbioslab synth /tmp/b.rom --pp30 --ccb41
$ python3 -m vbioslab inventory /tmp/inv.json /tmp/a.rom /tmp/b.rom
$ python3 -m vbioslab pairwise /tmp/inv.json 1cfa4dea 4f2b0b4f
P+0x2c POWER BUDGET: 27 of 256 bytes differ (first offsets [0, 2, 9, 10, 11, 66, 68, 72])
display (decoded): 3 of 64 fields differ
    ccb.ports.0.access: 5 | <absent>
    ...
power_policy (decoded): 8 of 38 fields differ
    header.entry_size: 35 | 46
    ...
thermal (decoded): identical (11 fields)
$ python3 -m vbioslab population /tmp/inv.json /tmp/pop --no-figure
$ grep tgp_rated /tmp/pop/distributions.tsv
GM107	2	tgp_rated_mw	41000	2
```

```
$ python3 -m vbioslab synth /tmp/x/a.rom; cp /tmp/x/a.rom /tmp/x/a-copy.rom
$ python3 -m vbioslab synth /tmp/x/b.rom --pascal --nvgi; python3 -m vbioslab synth /tmp/x/c.rom --pp30
$ python3 -m vbioslab inventory /tmp/inv.json /tmp/x
4 files; 4 with an NVIDIA PCI ROM image; 3 distinct; 0 unreadable
$ python3 -m vbioslab inventory /tmp/inv.json /tmp/x --update
4 files; 4 with an NVIDIA PCI ROM image; 3 distinct; 0 unreadable; reused 4 by path/size/mtime, 0 by SHA-256, read 0
$ python3 -m vbioslab coverage /tmp/inv.json
total                                 files  legacy images
  all                                      3      3

board: 2 (device, subsystem) pairs; the 2 with most files (all with --out)
  10de:1380 1234:5678                      2      2
  10de:1c82 4321:abcd                      1      1

chip                                  files  legacy images
  Maxwell1/GM107                           2      2
  Pascal/GP107                             1      1
...
$ python3 -m vbioslab select /tmp/inv.json chip in GM107,GP107 has:voltage_map '!version:power_policy=0x30'
1cfa4dea7365fb3538f941008ae99bc6208ef462baf73b946a052e58952a792f	/tmp/x/a-copy.rom
1 images
$ python3 -m vbioslab select /tmp/inv.json generation=Pascal 'foc_base_minus_delta_khz>=2800000' 'power_monitors~INA3221'
fc31689f767858aa7d030a8103fd839790b99d49e9cb54245d83b1da9986bbc6	/tmp/x/b.rom
1 images
```

## What is not here

No firmware image, no table dump, no driver binary. `.gitignore` refuses the usual image and archive
extensions and inventory files. The tests use synthetic images whose values are all invented
(`vbioslab/synth.py`). `results/` holds hashes, sizes and identifiers only.

## Support and limits

- Tested on Kepler (GK104, GK110, GK208), Maxwell (GM107, GM108, GM200, GM204, GM206), Pascal (GP102 to GP108)
  and Volta (GV100) images and read without errors on G70 to Fermi and one Turing image. Decoders return
  `unsupported` for versions they do not know (G9x P-state 0x35, Power Policy 0x1X, ...).
- Chip names are inferred from PCI device ids through an explicit catalogue (`vbioslab/catalogue.py`: the device
  rows of pci.ids 2025.06.09 for Kepler to Turing and the older ids of our corpus; nvdriver's chip profiles for
  the generation names). An id that is not in the catalogue is `unknown`; no numeric range is used. The decode
  does not use the BIOS version string or the BIT 'i' version bytes to find structures, so community-edited
  images still decode.
- Board subsystem ids: see "Subsystem". Two Pascal images and one Curie image of our corpus have none (both
  locations read zero).
- Truncated and malformed files become records (incomplete chain, `truncated` or `refused` sections, or an
  `error` field); they are not dropped. No read goes past the end of the file.
- The memory clock of P-state 4.0 domain 3 is given for GM10x (merged) and GM20x (pending) only. P-state 5.0
  clocks are named through the Clocks table (clocksHAL); without a decoded Clocks table they stay unnamed.
- P-state 5.0 max and vP-state 2.x clocks follow nvdriver (bits 14..27 and 0..13); envytools reads other bits
  (the third u16, and u16 at +3 of a 10-byte slot) and gets other values. Both are reported in the cross-check
  note, not mixed.
- Factory OC: the #1451 reading is pending and has no stock derivation. In our corpus, section 2 [0] minus
  section 1 [0] equals the reference base clock of the board's device id within 1 MHz in 177 of 181 images
  (GPC2 MHz: 1080 Ti 2960, 1080 / 1070 Ti 3214, 1070 / 1060 3011, 1050 2707, 1050 Ti 2581, GT 1030 2455),
  which supports reading section 1 [0] as the GPC delta.
- Voltage Device Table 5.0: #1416 accepts PWM mode 3 only. Modes 2 (GPIO VID, levels from the header) and 0
  (GPIO VID, one entry per VID) are decoded by the envytools layout and keep `nvdriver_1416` = refused; mode 1 is
  refused.
- Kepler: the memory clock of P-state 4.0 entry 3 rests on envytools only (the R470 P-state reader was not
  found) and is not given for GK210; see "Kepler" for which rules are checked against R470.
- Power Sensors: on 67 Kepler files a shunt word of an I2C sensor has bit 14 set (e.g. 0x400a). nouveau reads
  that bit as "channel disabled" (per #1419); that is not established, so the value stays raw and is flagged as
  above 100 mOhm.
- `vid_pwm_uv` (power.py) is the #1416 arithmetic on caller-supplied PWM period and duty; nothing reads a
  register.
- `inferred.structure_note` marks an image whose P-state version differs from that of its catalogue generation
  (seven files with Pascal device ids carry 0x40 tables and BIT 'B' 70.xx versions).
- Power limits are in mW by inference (stock applies no scaling). An index of 0xff means no TGP policy.
- The voltage-map evaluation is the stock arithmetic (#1444) on caller-supplied speedo, fuse version and
  temperature. It infers none of them, selects no entry for any clock, and is not a physical limit.
- The InfoROM location is image-relative and file offset; the driver's translation into the PROM window is not
  derived (the 4 KiB alignment and the JFFS check are observations).
- DCB, CCB and connectors are decoded natively; GPIO, I2C devices and init scripts only through envytools.

## Reproducing a population study

1. Assemble images yourself (see docs/acquisition.md; no downloader is provided for sites that forbid it).
2. `python3 -m vbioslab inventory inv.json DIR` then `python3 -m vbioslab population inv.json out/`.
3. Optional: build envytools, run `nvbios` on the PCI image of each file (the file without its first
   `prefix_bytes` bytes) into `DIR/<full SHA-256 of the file>.txt`, then
   `python3 -m vbioslab envytools inv.json DIR out/board.tsv`.

Run Python with `-I` on directories of untrusted files (`python3 -I vbioslab/inventory.py ...`).

## Population studies

`population INVENTORY.json --out DIR` writes the tables and figures of the five studies published as nvdriver
issues. The corpus of the published studies is private and is not distributed; run the command on your own files.

| Study | Issue | What it counts |
|---|---|---|
| 1 | [#1530](https://github.com/nvdriver/nvdriver/issues/1530) | method; per generation: BIT header and tokens, 'P' sizes, table versions and statuses, header and entry sizes within one version |
| 2 | [#1531](https://github.com/nvdriver/nvdriver/issues/1531) | per generation and product class: boost, P0 memory clock, Voltage Device Table header, Power Policy TGP limits, factory OC table |
| 3 | [#1532](https://github.com/nvdriver/nvdriver/issues/1532) | Power Sensors: class-1 device types, fixed-point flag, INA3221 shunt values, zero or out-of-range channel values |
| 4 | [#1533](https://github.com/nvdriver/nvdriver/issues/1533) | consecutive BIOS versions of one board identity: which decoded sections change |
| 5 | [#1534](https://github.com/nvdriver/nvdriver/issues/1534) | per file: InfoROM RI record and declared size, IFR prefix, chain image types, wrapper variants, what copies leave out |

```
python3 -m vbioslab inventory inv.json --files-from files.txt
python3 -m vbioslab population inv.json --manifest study.tsv --out out/ --study all
```

The output is `out/method.md` (sample and exclusions) and, per study, `out/studyN/tables.md`, TSV files and the
figure (studies 1 to 4). The rules are those of the method section of #1530: one file per legacy image (x86 first
image; board image before update package before OEM system-firmware copy, then the lowest file SHA-256); files
without an x86 first image and relabelled files (a P-state table version of an older generation than the device
id's) are left out; studies 2 to 5 leave out the extreme-OC stratum; study 5 counts distinct files. Vendor, model,
origin and stratum cannot be read from a ROM, so they come from a study manifest: a TSV with a `sha256` column
(SHA-256 of the whole file) and these optional columns:

| Column | Values | Used for |
|---|---|---|
| `origin` | `board-image`, `update-package`, `oem-system-firmware` (empty: unspecified, ranked last) | the file used per legacy image; study 5 |
| `stratum` | `retail`, `extreme-oc` (empty: retail) | BIOSes made for extreme overclocking, left out of studies 2 to 5 |
| `vendor` (or `listed_manufacturer`) | listed board vendor | board identity (study 4); listed-as-NVIDIA boards (study 2) |
| `model` (or `listed_model`) | listed model text | the mobile classifier |

Several rows can name one file: the best-ranked origin, `extreme-oc` if any row says so, and the first non-empty
vendor and model count. The full rules are in the docstring of `vbioslab/popstudies.py`. Without a manifest every
file is retail with an unspecified origin and no vendor.

## Sharing results

`inventory` and `profile` output holds local paths, file hashes and offsets. The whole-file hash of a real board
dump can be unique to one board. Do not post raw output, ROM files or dumps. Post decoded values, PCI IDs and the
VBIOS version. The `population --out` tables name images only by a legacy-image hash prefix.

## Tests

`python3 -m unittest discover -s tests`

## Licence

MIT for the code in this repository. envytools is a separate MIT project and is not included.
