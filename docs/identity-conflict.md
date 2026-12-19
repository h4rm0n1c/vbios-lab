# Identity conflicts

A VBIOS image names its board by PCI device id, and vbios-lab infers a chip and generation from that id. That is the
**claimed** identity. `identity_conflict` flags images whose structures contradict the claim in one of two ways
that this corpus evidences. It never changes the claim: `family_inferred` and `generation_inferred` stay as the PCI
id gives them. The flag is a separate structural warning with its evidence.

**This flags two evidenced kinds of contradiction in one corpus. It is not a classifier. An image that is not
flagged is not thereby shown to be genuine.**

## What is flagged

| Claim | Structure observed | Corpus evidence |
|---|---|---|
| Pascal PCI id | P-state table version 0x40 and a BIT 'P' v2 token of size 0x30 or 0x44 (Pascal images carry version 0x50) | 7 images: 5 GP107 ids, 2 GP106 ids |
| Kepler PCI id | P-state table version 0x35 (not decoded by vbios-lab) and a BIT 'P' v1 token of size 0x19 (Kepler images carry version 0x40) | 1 image: a GK110 id |

Both also need, in `vbioslab/identity.py`: a checksum-valid BIT directory; a file whose first image is at offset zero,
of code type 0, complete, 0xf000 bytes long; and an observed P-state table. For the Pascal case the P-state section
must be decoded and agree with the observed version byte; for the Kepler case it must be marked unsupported.

At the time of release (2026-12-19, private corpus of 1,210 distinct images) the flagged images are, by SHA-256
prefix, claimed id and structure: `3bebaaa35de9` GP107 (P 0x44), `8355707c295c`, `2d175b31993b`, `4113749d5d0b`,
`16a346c9a5ac` GP107 (P 0x30), `956a83578de7`, `8f7d31cf0348` GP106 (P 0x30), and `e7d67564879a` GK110 (P-state
0x35, BIT 'P' v1). The same outer shape holds 19 other Pascal-id images, with P-state 0x50 and BIT 'P' size 0x9c (16) or
0xc4 (3); they are OEM, mobile and Max-Q boards and are not flagged.

## What is not examined

Every other claim and layout: other generations, raw-IFR files, other image shapes or lengths, incomplete chains, failed
BIT checksums, images with no decoded P-state table (20 Kepler images and 1 Maxwell 1 image have none), and layouts the
corpus does not hold. There is no per-generation profile, no threshold and no other rule. BIOS version numbers and
build strings are supporting observation and are never used to classify. A genuine early or engineering image of a
claimed generation that carries one of the two layouts would be flagged; the corpus holds none.

## Where it appears and what it changes

- Inventory records carry `identity_conflict` (`null` or an object with `status`, `claimed_family`,
  `claimed_generation`, `structural_generation`, `structure_signature`, `evidence` and `reason`). `inventory --update`
  recomputes it on reused records. `profile`, `select` and the summary recompute it from the record, not from a stored
  copy.
- `profile`, `vbios_profile`: `identity.identity_conflict`; the text profile prints a `CONFLICT` line with the claimed
  chip and generation.
- `vbios_find`, `vbios_select`, `select`, `pairwise`, the envytools adapter and the per-image population rows carry
  the flag. `find` and `select` give the conflict count over all matches, also beyond `limit`. `provenance` lists
  conflicts as their own category.
- **Excluded by default**, with the excluded count reported: `vbios_census`, `coverage` (`vbios_coverage`),
  `population` and the population studies, `nvrs-diff` (`nvrs_diff`) and the firmware census
  (`fw_vbios_ucodes` with `census`). Opt in with `--include-identity-conflicts` on the command line or
  `include_identity_conflicts=true` in the MCP tool. For census, give a condition `identity_conflict=true` (or
  `false`). `select` and `find` filter with `identity_conflict=true|false`. A file with several paths counts once.
- The population studies keep their separate exclusion of relabelled files (a P-state table older than the generation
  expects).

## Limits

The flag says the structure and the PCI id disagree. It does not say which is right, who changed the image or why.
