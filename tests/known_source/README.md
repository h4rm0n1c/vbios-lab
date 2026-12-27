# Known-source Falcon validation group

This optional test group (`tests/test_known_source.py`) validates the Falcon interpreter against
public known-intent programs and documentation. It keeps three claims separate:

1. **Assembly agreement** — Nouveau's fuc sources (vendored, unmodified, MIT subset: PMU, GR, CE)
   preprocessed and assembled with envyas match the kernel's prebuilt `*.fuc*.h` arrays byte for byte.
   This is evidence about **encodings only** (18/18 buildable images at Linux v6.19; the excluded
   `g98.fuc0s` SEC file is GPL-2.0-or-later and not assemblable by envyas f102b823: missing
   `cprecmac`).
2. **Execution versus source/doc expectation** — routines from Nouveau source whose result follows
   from the source (multiply helper, tick conversions, table walk, queue pointer arithmetic) and
   small envyas snippets whose expected result is quoted from `envytools/docs/hw/falcon/*.rst`.
   Known disagreements are kept as `expectedFailure` tests and listed in the worker report.
3. **Decode agreement with envydis** — envydis decodes the 18 prebuilt code arrays completely (only
   trailing zero alignment bytes may remain as one partial instruction) and its printed operand
   spellings for predicates and negative immediates are checked.

Run (needs a configured envytools with `build/envydis/envyas` and `build/envydis/envydis`):

```
VBIOSLAB_ENVYTOOLS=/path/to/envytools python3 -m unittest tests.test_known_source -v
```

or as part of `python3 -m unittest discover -s tests`. Without envytools or without the vendored
sources the classes skip with a named reason.

For validation that must prove this optional group ran, set
`VBIOSLAB_REQUIRE_OPTIONAL=envytools`. A missing or unbuilt `envyas`/`envydis` tree, missing vendored
source/snippet inputs, or another setup skip then fails the known-source class with a clear error.
Ordinary installations retain the named-skip behavior. Example full-suite command:

```
VBIOSLAB_ENVYTOOLS=/path/to/envytools VBIOSLAB_REQUIRE_OPTIONAL=envytools \
  python3 -m unittest discover -s tests -q
```

## What this group does NOT cover (no independent ground truth)

- **v6-only forms**: `fa/7`, `fe/5`, `f9/3`, `fuc6op` opcodes and GP104 PMU behaviour. Nouveau's open
  firmware sources in this tree target fuc3/fuc4/fuc5 only; no v6 source or hardware trace is used.
- **DMEM tagging / virtual DMEM**: `fa/7`, `fe/5`, `f9/3` semantics are not in envytools docs; the
  interpreter's `inferred_fuc6_dmem_vm` candidates remain inferred, not validated here.
- **Secure mode / crypto coprocessor**: envytools `docs/hw/falcon/crypt.rst` is mostly
  "todo: write me", and the only open SEC source is GPL and not assemblable here.
- **Interrupts/traps in a real system**: interrupt delivery, vector routing, `sleep`/`iret`,
  peripheral timing and I/O values require hardware or an engine model; the test snippets only check
  the architectural flag operations documented in `intr.rst`/`isa.rst`/`proc.rst`, and the
  interpreter deliberately stops on enabling delivery.
- **Unaligned DMEM** (`data.rst` says unsupported/botched), `mpush`/`mpop` register order (no
  documentation; `tests/test_falcon_immediates.py` takes it from stock's firmware), and the `bra bW $rN imm e/ne` form (table only, no prose) are documentation gaps,
  reported as such and not asserted as expected behaviour.
- No independent second assembler or second Falcon executor is used; an execution disagreement is
  decided against envytools' ISA documentation only where documentation determines the result.
