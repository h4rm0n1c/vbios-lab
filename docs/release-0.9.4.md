# vbios-lab 0.9.4 release notes

## What this release adds

- **`vbios_vf_curve`** (new tool, 39 in total): the rail voltage that an image asks for at a clock, or the clock at a
  voltage, for GV100 and GP102..GP108. Fuse values that decide the result are inputs. An input that was not read makes
  the answer a range, not a guess. With measured pairs it lists every fuse value that reproduces them. This is what the
  image asks for, not a measurement of a board. Rules, checks and limits: [vf-curve.md](vf-curve.md).
- **`stock_register_refs`** (index schema 9). New references: a constant that reaches the accessor on every known path
  (`all_paths`), and a constant given to a helper that forwards it (`via_wrapper`; the helper forwards it on at least
  one of its paths). Weaker leads are separate and are not references: `non_constant_candidates` (the constant part of
  a computed address) and `use_not_established` (a constant at an indirect call, or anywhere in a function).
- **`stock_nvoc_class`** lists similar class names when a name is unknown (`OBJPMU` gives `Pmu`, `KernelPmu`).

## Correction

Up to 0.9.3 `non_constant_candidates` of `stock_register_refs` was always empty, also when such rows existed. An empty
list from an older version says nothing.

## What did not improve

On 22 held-out register and function pairs, 0.9.3 found 10 as references and 0.9.4 also finds 10. The new leads name
the function for 9 of the other 12. A lead is a place to look, not a proof.

## Upgrade from 0.9.3

1. **Corpus inventory: rebuild** (the version stamp changes). See README "Upgrade an existing installation".
2. **Stock call-site index: rebuild** with `python3 -m vbioslab callsites-prepare` (schema 9; about 5 minutes, twice as
   long as schema 8). The schema 8 file stays, so 0.9.3 continues to work beside this version.
3. Firmware, stock HAL and evidence caches are kept.

## Known limitations

- The address register of an accessor is taken as a BAR0 address. The aperture is not checked.
- Targets of indirect calls are not resolved. Register addresses in tables that a function reads are not found.
- `vbios_vf_curve` answers `not_available` for other chips and unknown table types.
