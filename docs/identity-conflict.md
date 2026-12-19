# Identity conflicts

A VBIOS image names its board by PCI device id, and vbios-lab infers a chip and generation from that id. That is the
**claimed** identity. Some images in the corpus carry a device id of one generation and the structures of an older
one (for example a Pascal device id on a ROM built with Fermi- or Kepler-era tables). `identity_conflict` flags them.
It never changes the claim: `family_inferred` and `generation_inferred` stay as the PCI id gives them. It is a separate
structural warning with its evidence.

## The rule

An image has a conflict when all of these hold (`vbioslab/identity.py`):

- Its claimed generation has a structural profile: Kepler, Maxwell 1, Maxwell 2 or Pascal. A profile exists only
  where the corpus has at least 20 images of that generation with a consistent layout. Tesla, Fermi, Curie, Volta,
  Turing and unknown claims are never flagged: their samples are too few, absent or mixed.
- The BIT directory checksum is valid, the image chain starts with a complete code-type-0 image at offset 0 of length
  0xf000, and a P-state table was observed. A decoded P-state section must agree with the observed version byte; the
  older v0x35 table, which the decoder marks unsupported, is accepted as evidence.
- The signature `(P-state table header version, BIT 'P' token version, BIT 'P' token size)` is not one of the
  claimed generation's profile signatures and is one of a known strictly older generation's layouts.

BIOS version numbers and build strings are shown as supporting observation and are never used to classify.
The thresholds and signature sets come from one corpus; the rule is as good as that corpus, and it cannot bound a
genuine early engineering image of a generation that the corpus does not hold.

## Where it appears and what it changes

- Inventory records carry `identity_conflict` (`null` or an object with `status`, `claimed_family`, `claimed_generation`, `structural_generation`
  and `evidence`). `inventory --update` recomputes it on reused records.
- `profile`, `vbios_profile`: `identity.identity_conflict`; the text profile prints a `CONFLICT` line.
- `vbios_find`, `vbios_select`, `select`, `pairwise`, the envytools adapter and the per-image population rows carry
  the flag. `find` and `select` give the conflict count over all matches, also beyond `limit`.
- **Excluded by default**, with the excluded count reported: `vbios_census`, `coverage` (`vbios_coverage`),
  `population` and the population studies, `nvrs-diff` (`nvrs_diff`) and the firmware census
  (`fw_vbios_ucodes` with `census`). Opt in with `--include-identity-conflicts` on the command line or
  `include_identity_conflicts=true` in the MCP tool. For census, give a condition `identity_conflict=true` (or
  `false`). `select` and `find` filter with `identity_conflict=true|false`.
- `provenance` reports identity conflicts as their own category.
- The population studies keep their separate exclusion of relabelled files (P-state table older than the generation
  expects).

## Limits

The flag says the structure and the PCI id disagree. It does not say which is right, who changed the image or why.
