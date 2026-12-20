# vbios-lab 0.9.1 release notes

## Why this release

0.9.0 gave wrong or unusable answers that looked complete. Its first `fw_program_census` call returned 28.5 MB, which
made Claude Code drop the MCP connection. An independent audit then found answers where missing, partial or
mismatched evidence came back shaped like a complete negative answer. 0.9.1 corrects those answers and adds the checks
that would have stopped 0.9.0. Do not use 0.9.0 answers as evidence without re-checking them with 0.9.1.

## Corrected answers (0.9.0 could give a wrong answer)

- **Traces:** QEMU trace writes were not indexed; a lossy trace gave `found` counts (now `partial`, counts are lower
  bounds); a chip with no configured trace gave `not_found` (now `not_available`); a named trace was reported as
  unknown; an unknown trace or chip is now an error that lists the valid values.
- **Stock code:** register helpers reached by tail calls were missed; the stock HAL reverse search could be cache-partial
  without saying so; `stock_hal fields=` called bound function-pointer slots "not written"; `stock_callsites function=`
  counted slot candidates as calls (now three groups: proven, slot candidates, ownership conflicts, led by
  `attribution_status`; "proven" states the binding's call form and is only as sure as it; candidates and conflicts are
  "not shown to be calls", never "not calls", unless the receiver class was run, and then hedged on its call form;
  functions bound on the GPU object cannot have proven sites, and the reply says so); `caller=`/`slot=` with `object=`
  says per site whether the object's slot binding applies; a function with no HAL binding is `not_available`.
- **Firmware census:** Falcon I/O reads were never recorded; counts now define their units (program = distinct IMEM
  code; payload = code and data; programs <= payloads).
- **nv_register:** an envytools block placeholder (`PTIMER+0xff0`) was reported as a found name; a context-switch
  offset was reported as the register's NVIDIA name; nvdriver rows were token occurrences, not lines; nvdriver counts
  are hex-literal text matches and say so (with `small_address_warning` for addresses <= 0xff); reference lines,
  semantic candidates and ambiguous rows page with `nvdriver_offset`/`nvdriver_limit`; NVIDIA names are scoped to the
  chip family; a missing swref directory is `not_available`.
- **evidence_lookup:** a stale or partial index gave confident `not_found` (nvdriver is now searched directly at a stated
  commit; stale sources are `partial`); a lookup no longer rebuilds the index inside the call.
- **vbios_initregs_vs_trace:** the per-register summary hid classes (a register with matching and differing writes counted
  only as matching); it now keeps overlapping classes and every total is reproducible from the rows. GM107 against its
  trace: 624 registers with a matching write, of which 6 also have a differing write and 7 an ADD record; 8 registers with
  any differing write (0.9.0 summary: 2); 15 not statically comparable (0.9.0: 8). Earlier figures based on the 0.9.0
  summary should be restated.
- **nvrs_diff:** out-of-scope family comparisons (GP104 PMU via the GV100 table path) were counted as 133
  disagreements; they are now counted apart. The tool states the nvdriver commit it ran at and warns when it differs
  from the commit nv_register and evidence_lookup read.
- **Corpus:** the index version stamp is checked by every tool that reads the index (0.9.0 served old indexes silently);
  `nvgpu_hw` unknown chips are errors; `vbios_pairwise` no longer crashes on images without a BIT table.

## Large answers

Every reply has a 64 KiB budget (`max_reply_bytes` up to 1 MiB for one call). A reply over it is refused whole, never
cut; the refusal names narrower requests, the tool's own paging, and as the fallback `reply_part`, which returns the
whole reply in parts that hash to `result_sha256`. The census default reply is 4 KB (0.9.0: 28.5 MB).

## Setup and upgrade

New commands: `python3 -m vbioslab callsites-prepare [--status]` (the call-site index is never built inside a
lookup), `evidence-rebuild` before the first symbol/hex lookup. `nvrs_diff` over MCP needs `chip`; the whole corpus is a
command-line run named in the refusal. Upgrade: rebuild the corpus inventory (the refusal gives the exact command with
the old roots) and the call-site index; keep `nvrs-bridge/` and `github/`. See README "Upgrade an existing installation".

## How this release was qualified

- Frozen qualification harness (`tools/qualify`), same inputs for both trees: 0.9.1 159 PASS / 0 FAIL; 0.9.0 (same
  harness without the last two label checks) 88 PASS / 69 FAIL. It covers hermetic and sandboxed regress gates (no access to the user's cache), the real MCP transport for
  every tool (size, time, paging, TSV, unknown names, exact `reply_part` reconstruction), wrong-answer oracles C1-C11 and
  R1-R12, upgrade from 0.9.0 caches, and Rust toolchain isolation.
- Four independent consumer reviews through a real Claude Code MCP client; the fourth: ready with conditions, no
  blockers. Its two label conditions were fixed and verified through MCP by three focused verifiers (both behaviours
  VERIFIED; the residual wording issues they found are fixed in 8540045, 22efd1b and 47cd667).
- Measured inventory, 87 requests on both versions: no regressions; every refused reply rebuilt exactly.
- Upgrade exercise from a populated 0.9.0 installation on the final head.

## Known limitations (deferred)

- Some answers assembled over several calls (nvdriver paging, evidence_lookup offsets, census pages) have no whole-list
  hash, so completeness rests on counts.
- Very large answers repeat per-row data (one stock_callsites reply is 12.97 MB before parts).
- `fw_program_census` pages at a fixed 24 KiB and does not honour `max_reply_bytes`.
- Discoverability gaps (census `group_by` names, no `bit.p` census section, filters on some tools).
- First calls: census about 50 s, nvrs_diff for a large family about 35-50 s.
- nv_register: no small-value warning above 0xff (0x100, 0x200 ... are equally noisy); in TSV the text-match caveat is in
  the last column (source_notes); nvdriver counts are chip-independent (one git grep) and the reply does not say so.
- stock_callsites: a binding present on one chip only is not reflected in the headline candidate count.
- Empty-install messages use two wordings for a missing corpus index; the GitHub-partial warning can print
  "updated_at None".
