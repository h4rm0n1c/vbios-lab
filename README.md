# vbios-lab

Tools for **comparing** NVIDIA VBIOS images: what structures a set of images has, which of them differ, and how,
and what the structures whose layout is established say about each board.
It is a research instrument. It does not replace [envytools](https://github.com/envytools/envytools), which
decodes far more; it uses envytools as one of its sources and as a reference.

The folder [nvx/](nvx/README.md) goes one step further: what does NVIDIA's driver **do** with a value? It runs the driver's own code offline, and holds
a map from the bytes of a GM107 VBIOS to the registers that they reach.

Version 0.19.0. Python 3 standard library only for the decoders, plus matplotlib and numpy for figures and optional
Capstone for `stock_callsites`. Tested with Python 3.13 and matplotlib 3.10.

## 0.19.0

- **`memorder`** now also covers GM200, GM204 and GM206 (GTX 900 series): equal to NVIDIA's driver, run offline, in all 246 switches. For a server board without a display give `"display": 0`.
- **Corrected:** `vbios_vf_curve` ignored the factory overclock of the VBIOS and the slope limit of some GTX 10 boards, so the voltage for a clock was wrong on those. Please run those again. `memorder` has five corrections for GM107 and notebook boards.

Changes: [docs/release-0.19.0.md](docs/release-0.19.0.md). An inventory must be built again.

## 0.18.0

NVIDIA's driver replaces some values of the VBIOS for listed boards. **`vbios_profile`** now shows them in `driver_changes`, the VBIOS value next to the driver's value, and
**`vbios_vf_curve`** uses them. The curve calculates like NVIDIA's own PMU program, and gives the boot voltage of Pascal and Volta boards. Changes: [docs/release-0.18.0.md](docs/release-0.18.0.md). An inventory must be built again.

## 0.17.1

Corrections only. **`vbios_memprog`** now gives seven values only where NVIDIA's driver writes them, and **`vbios_power_counter`** sets one configuration bit as the driver does on
Pascal. The voltage, clock and power rules were compared with two real Tesla P100 cards, read by [apollo-mg](https://github.com/apollo-mg/). Changes: [docs/release-0.17.1.md](docs/release-0.17.1.md). An inventory must be built again.

## 0.17.0

- **`memorder`**, a new command: the whole memory clock switch of a Pascal board or a GTX 750 Ti, in the order of NVIDIA's driver: each register write, wait and poll, with
  its reason. Equal to the script of NVIDIA's own code, run offline, in all 1,613 switches of 34 pairs of board and memory strap, and on a GTX 750 Ti.
- **Corrected:** `vbios_memprog` gave a wrong top byte of the timing word `0x..29c` for memory with a clock limit, which includes many boards with Micron or Hynix memory. Please run
  those again. It now also refuses a clock whose timing entry is empty, as the driver does.

Rules, comparison and limits: [docs/memorder.md](docs/memorder.md); changes: [docs/release-0.17.0.md](docs/release-0.17.0.md).

## 0.16.0

**`vbios_board_power`** makes the board power from sensor readings as NVIDIA's driver does, and says whether `nvidia-smi` shows it or `[N/A]`, with the reason: for example why a GTX 1050
shows `N/A`. Boards whose power needs more than one sensor are flagged. Maxwell, Pascal and Volta. Rules, comparison and limits:
[docs/board-power.md](docs/board-power.md); changes: [docs/release-0.16.0.md](docs/release-0.16.0.md). An inventory must be built again.

## 0.15.0

- **Corrected:** `vbios_vf_curve` used the wrong distance between curve points on GP102 to GP108, so a core voltage could be one or two steps too low. Please run those again.
- **P100 voltage curve**, checked with the operating points of two cards, and the minimum voltage of each rail.
- **Memory switch:** GDDR5X, 27 more control registers and the two voltage lines of the memory.
- **Power, temperature, fan, clock and voltage tables:** most fields have a name and a meaning now, proven with NVIDIA's own code. Eight new tables: what each P-state can
  switch off, the voltage sensors on the chip, and the loops that correct the voltage.
- **Some fields have new names.** The list of old and new names, and the limits, are in [docs/release-0.15.0.md](docs/release-0.15.0.md). An inventory must be built again.

## 0.14.0

- **Startup scripts:** decoded by the rules of the program that runs them at boot, which is in the image itself. All 9 Volta
  images are complete (opcode 0xb2 has a proven length, so the option `public_lengths` is gone). On Pascal the writes in
  blocks with condition ids 8 to 17 are now listed, with the condition. `initregs` shows the program's opcode table.
- **HBM2 memory row:** `profile --row N` (MCP `row`) for boards with selection mode 4; each row tells which HBM it is for.
- **New commands:** `compare FILE_A FILE_B` shows the settings and startup writes that differ between two boards.
  `unpack FILE` lists or writes the images in an NVIDIA update program, also those that are stored as differences.
- **Voltage regulator with select pins:** code range and GPIO pins, also of the second rail. Before, a wrong PWM
  frequency was shown for these.

## 0.13.0

Power measurement. **Which boards have a sensor chip, a power counter in the GPU, or both** is now a normal field for the whole corpus (`power_sensing.kind`), and
`vbios_power_counter` computes the register words of the counter from the VBIOS, the voltage, the temperature and the leakage fuse (Maxwell, Pascal;
compared with 1,399 samples of a GTX 750 Ti). The firmware tools take the PMU images of all chips from GM107 to GV100, and translate the firmware's
register addresses to those of the card: 0x10b330 is 0x020330. Details and limits: [docs/release-0.13.0.md](docs/release-0.13.0.md).
Upgrading from 0.12.0 needs a corpus inventory rebuild.

## 0.12.0

New: a table of what stays the same between GPU generations, from Kepler to Volta, for 117 VBIOS tables, register groups, Falcon interfaces and driver replies
([docs/generations.md](docs/generations.md)). The Kepler clock and voltage rules are now checked on one card, a GT 710. `nvx-exec` can also run the 470 driver
for Kepler; **this is partial: the driver's start does not complete** ([nvx/README.md](nvx/README.md#kepler-the-470-driver---driver-47025602-partial)).
No decoder changed. Details: [docs/release-0.12.0.md](docs/release-0.12.0.md). Upgrading from 0.11.0 needs a corpus inventory rebuild.

## 0.11.0

The driver now also runs offline for Pascal boards: `nvx-exec` and `stock_run` take a GP102, GP104 or GP106 VBIOS that you give, on the public recording of a
Tesla P40, and `nvx-pascal` compares four tables with the driver's answers ([nvx/README.md](nvx/README.md#pascal-the-driver-with-a-vbios-that-you-choose)).
**GP107 (GTX 1050, GTX 1050 Ti) does not work yet**: 13 initialisers of the driver's start fail, and each reply says so. The class of a Power Policy 3.x entry is
corrected. Details and what to rerun: [docs/release-0.11.0.md](docs/release-0.11.0.md). Upgrading from 0.10.3 needs a corpus inventory rebuild.

## 0.10.3

`vbios_profile` answers four questions about a whole board, in one form from Kepler to Volta: which clocks it can run in each P-state (`clock_ranges`), its power
and temperature limits (`limits`), which timing row each memory clock uses (`memory_clocks`), and which display ID and output resource the driver gives each
output (`board_xref`, also for older chips). The answers were compared with NVIDIA's driver, run offline with up to 49 GM107 images. Details and limits:
[docs/release-0.10.3.md](docs/release-0.10.3.md). Upgrading from 0.10.2 needs a corpus inventory rebuild.

## 0.10.2

`vbios_vf_curve` now answers for Kepler and Maxwell, for GPIO voltage regulators and for boards with two voltage rails. The table of PLL limits is decoded
completely, also its short form on Tesla, Fermi and Kepler; some of its field names changed. Details and what to rerun:
[docs/release-0.10.2.md](docs/release-0.10.2.md). Upgrading from 0.10.1 needs a corpus inventory rebuild.

## 0.10.1

Corrects `nvx-exec`, the offline run of the driver's code. It could give a wrong "not supported" without a warning, and it read some values and
some recordings wrongly or not at all. New: the VBIOS of another GM107 card on the recorded card (`--rom FILE`). The decoders did not change.
Details and what to rerun: [docs/release-0.10.1.md](docs/release-0.10.1.md). Upgrading from 0.10.0 needs a corpus inventory rebuild.

## 0.10.0

Takes in the project nvx-tools, with its history, as the folder [nvx/](nvx/README.md), and adds five MCP tools for it. Two of them answer without any file
of NVIDIA: `driver_model` (what is connected with a function, a register, a PMU command) and `vbios_explain` (what stock does with a byte of a GM107 VBIOS).
Three need `nvx/setup.sh`: `stock_run`, `pmu_handler` and `research_job`. The decoders are those of 0.9.8 and give the same answers.
Details: [docs/release-0.10.0.md](docs/release-0.10.0.md). Upgrading from 0.9.8 needs a corpus inventory rebuild.

| Part | What it is | What it needs |
|---|---|---|
| `vbioslab/` | the decoders and lookups; tested against all images of a corpus before each release | your images; for some tools NVIDIA's driver file |
| `nvx/` | research tools that still grow, with lighter tests; each answer has a grade and says what it cannot prove | nothing for the two lookups; else `nvx/setup.sh` |

## 0.9.8

Corrects wrong answers about the board: shunt resistors for power sensors that have none, two shunts too many for the INA219,
the noise-aware PLL table that was called the FIFO table, and `vbios_locate` naming the wrong table. Decodes eight more tables
(fan, DI/DT, memory clock per strap, virtual straps, DisplayPort) and gives units to thermal, power and clock values. What to
rerun is in [docs/release-0.9.8.md](docs/release-0.9.8.md). Upgrading from 0.9.7 needs a corpus inventory rebuild.

## 0.9.7

Corrects the Falcon interpreter behind `falcon-call` and `memseq run`: `sethi` lost the high half of its operand, and
`mpush` saved the registers in the wrong order. Corrects the same reading of `sethi` in `fw_index`, `fw_xref` and
`fw_program_census`. Rerun earlier results of these; what to rerun is in
[docs/release-0.9.7.md](docs/release-0.9.7.md). Upgrading from 0.9.6 needs a corpus inventory rebuild.

## 0.9.6

Fixes the memory use of a long-running server: `stock_gpu_hal_slot` and `stock_gpu_children` run stock code in a worker
process that exits and cache what it returned, and two caches have a limit. No new tool and no decoder change. Upgrading
from 0.9.5 needs a corpus inventory rebuild. Details: [docs/release-0.9.6.md](docs/release-0.9.6.md).

## 0.9.5

Adds `vbios_memprog` (the register words of stock's GDDR5 memory switch, from the image) and two commands: `memseq` (read,
compare and run PMU memory scripts offline) and `falcon-call` (run stock PMU or SEC2 functions offline). Upgrading from 0.9.4
needs a corpus inventory rebuild. Details: [docs/release-0.9.5.md](docs/release-0.9.5.md).

## 0.9.4

Adds `vbios_vf_curve`: the voltage an image asks for at a clock, or the reverse, for GV100 and GP102..GP108.
`stock_register_refs` finds constants on all paths and through forwarding helpers, and lists weaker leads apart from
references. Upgrading from 0.9.3 needs a corpus inventory rebuild and a call-site index rebuild. Details:
[docs/release-0.9.4.md](docs/release-0.9.4.md).

## 0.9.3

Corrects `fw_index` and `fw_xref`: on the stock LS images they mixed IMEM addresses with payload offsets, so function
starts, call targets and the function named for each access were wrong by 0x100 (PMU) or 0x200 (SEC2). They now refuse
input that they cannot decode. Adds the P-state 4.0 PCIe speed and clock frequencies and the FLL table to
`vbios_profile`. Upgrading from 0.9.2 needs a corpus inventory rebuild. Which older results to check, and details:
[docs/release-0.9.3.md](docs/release-0.9.3.md).

## 0.9.2

Adds `fw_layout`, which decodes NVIDIA LS layout descriptors and states how each layout was identified (it never
assumes one), and gives caches that several versions share schema-aware names, so one version can no longer replace
another's call-site index. Upgrading from 0.9.1 needs a corpus inventory rebuild; the call-site index is adopted by
copy. Details: [docs/release-0.9.2.md](docs/release-0.9.2.md).

## 0.9.1

A correctness release. 0.9.0 could return wrong or unusable answers that looked complete: missing, partial or
mismatched evidence came back shaped like a complete negative answer, and its first `fw_program_census` call returned
28.5 MB. 0.9.1 corrects those answers across the trace, stock-code, firmware, register, evidence and corpus tools; keeps
every reply under a 64 KiB budget, with any refused reply retrievable whole and hash-checked through `reply_part`;
and checks every corpus index's version stamp. Do not use 0.9.0 answers as evidence without re-checking them with
0.9.1. Details, figures to restate (for example the GM107 init-script summary) and known limitations:
[docs/release-0.9.1.md](docs/release-0.9.1.md).

### First-time setup (in order)

1. Write `~/.config/vbios-lab/config.json` (README "Local sources" lists the keys; every input is optional).
2. Build the corpus inventory over every directory that holds your images (about 1-2 minutes for 86,000 files):
   `python3 -m vbioslab inventory ~/.cache/vbios-lab/corpus-inventory.json DIR...`. It records its roots.
3. If a stock object is configured: `python3 -m vbioslab callsites-prepare` (about 6 minutes: the call-site index, then
   the stock HAL binder runs that `stock_callsites function=` needs). `--status` reports readiness without building and
   exits 1 while anything is unprepared.
4. Before the first symbol, hex or issue `evidence_lookup`: `python3 -m vbioslab evidence-rebuild` (about 1.5
   minutes). Without it those lookups answer for nvdriver and report research, vbios-lab and GitHub `not_available`
   naming the command; text lookups and nvdriver need no index. GitHub evidence needs `python3 -m vbioslab evidence-refresh`
   (MCP tool `evidence_refresh`; network and `gh`); run `evidence-rebuild` after it.
5. The `nvrs_*` tools need the nvrs bridge, built once with `cargo` from the nvdriver checkout and its pinned toolchain
   (`rust-toolchain.toml`); a tool that cannot build it says so and gives the command.

First calls build caches: `fw_program_census` about 50 s, `nv_register` 10-30 s; later calls take seconds.

### Upgrade an existing installation

Stop every vbios-lab MCP server first. Rebuild what this version reads differently, and carry forward what is still
valid. Measured on the 0.9.0 -> 0.9.1 upgrade (86,336 files): about 12 minutes; the kept old tree is about 1-2.6 GB.

```sh
cp -a ~/.cache/vbios-lab ~/.cache/vbios-lab.before-0.9.1        # keep the old tree for comparison (delete it later)
python3 -c 'import json,sys; h=json.load(open(sys.argv[1])); r=h["records"]; print(len(r), "files;", len({x["sha256"] for x in r if x.get("nvidia")}), "distinct NVIDIA images")' ~/.cache/vbios-lab.before-0.9.1/corpus-inventory.json
```

Run every `python3 -m vbioslab ...` command below (and in the server's messages) from the vbios-lab checkout.
`evidence-index/` keeps every superseded index (11-18 MB each); old ones can be deleted.

1. **Corpus inventory: rebuild.** `vbios_find`, `vbios_census`, `vbios_select`, `fw_program_census` (whenever its
   sources include `vbios`, which they do by default),
   `nvrs_diff` and `vbios_pairwise` refuse an inventory written by another version. The refusal gives the exact
   command with the old index's roots and counts, for example
   `python3 -m vbioslab inventory ~/.cache/vbios-lab/corpus-inventory.json /data/roms-a /data/roms-b`. Rebuild over
   **all** roots (an omitted root gives a valid but incomplete inventory) and compare the printed counts with the old
   ones above; account for any source-tree change. `VBIOSLAB_ALLOW_INDEX_MISMATCH=1` uses an old index knowingly; replies
   then carry `version_match: false` and a warning.
2. **Stock call-site index: rebuild** with `python3 -m vbioslab callsites-prepare` (about 6 minutes). Until then the
   call-site tools answer `not_available` naming this command (never "no call sites").
3. **Keep as they are:** `nvrs-bridge/` (keyed by the nvdriver commit; rebuilding needs cargo and the pinned
   toolchain) and `github/` (restoring it needs the network). Do not move them away.
4. **Rebuild explicitly:** the evidence index (`python3 -m vbioslab evidence-rebuild`, about 1.5 minutes; also after
   any GitHub refresh). A lookup never rebuilds it; an existing 0.9.0 index keeps serving until rebuilt, with the
   sources it no longer covers reported `partial`. The program census and stock HAL caches rebuild automatically when
   their key changes.

Check a few representative queries (`index.version_match: true`) before deleting `vbios-lab.before-0.9.1`.

## 0.9.0

Adds P-state 4.0 domain identity and Falcon program census/exploration. The inventory schema remains
`vbios-lab/inventory/2`; the tool version changes to 0.9.0, so an inventory update rereads every image before
reusing records. Existing summary output gains `pstate40_selector`, `pstate40_order_linear`,
`pstate40_presence_mask`, `pstate40_domain_status` and related domain fields; the decoded P-state record gains
`domains` and Kepler also carries `domains_r470`.

- **P-state 4.0 domain identity:** `python3 -m vbioslab pstate40-domains FILE [--interpretation r580-178.04|r470] [--json]` reports header selector/order/presence, domain identities, status and provenance. R580 178.04 static interpretation and R470 reader interpretation are separate. `VBIOSLAB_PSTATE40_INTERPRETATION` selects the default rule. Evidence labels mean: `r580-pstate40` = stock static rule; `pstate40-domains` = inference; `pstate40-names` = driver-source names (`source-named`), not observed names.
- **Falcon program census:** `python3 -m vbioslab program-census [--source vbios|stock|firmware] [--index INVENTORY.json] [--out CENSUS.json]` and the new MCP tool `fw_program_census` build a deduplicated inventory of Falcon programs across the VBIOS index, supported stock descriptors and the Linux firmware tree, with families, static reachability and sites. It is static analysis and does not run the interpreter below. `VBIOSLAB_FIRMWARE_ROOT` (default `/lib/firmware/nvidia`) and `--firmware-root` select the firmware tree; `VBIOSLAB_PROGRAM_CACHE` (default `~/.cache/vbios-lab/program-census`) holds its cache, and `--no-cache` bypasses it.
- **Falcon register names:** `register` and `nv_register` add `falcon_names` for the PMU/PDAEMON block at `0x10a000+offset`; batch output adds `falcon_name_layer`. `vbioslab/falcon_registers.py` keeps attributed names from public/community sources separate from the envytools `name`, and retains conflicts without replacing the existing name.
- **Experimental Falcon interpreter (`falcon_exec`):** a new, bounded library capability that consumes envydis-decoded FUC5/FUC6 instruction rows and runs a supported subset, including arithmetic/logical, comparison/flag, branch/call/return, local DMEM, and selected I/O and code-page/TLB forms. It is invoked with `vbioslab.falcon_exec.Falcon(rows, ...).run(start=..., budget=...)`; the `falcon-call` command runs stock PMU/SEC2 functions on it (docs/firmware.md); it is not an MCP tool. This is not a complete ISA emulator. Execution stops on unknown operations by default. FUC6 DMEM inference candidates `tag-only`, `tag-translate`, and `tag-invalidate-translate`, plus `gv100_trace_inputs=True`, are opt-ins. Trace inputs require an inference candidate and retain provenance to `nvdriver/reports/original-mmiotrace-b3-first/b3-bar0.txt`; the trace itself is not distributed in this release.
- **Evidence boundary:** 18/18 Nouveau sources assemble word-identically to committed headers; that verifies encoding only. Execution semantics are document-derived from envytools/`isa.rst` and cited source fixtures. The `ieX`/`ta` acceptance without pending interrupt and `ret` from a manually pushed address are interpreter strictness relaxations, not hardware findings. `$flags` bits 18/22 take names from envydis where `isa.rst` marks them `???`. No interpreter execution has been observed on hardware; trace-supplied values are the only hardware observations used.
- **Dependencies and tests:** Python standard library suffices for core use. Known-source assembly checks need built envytools `envyas` and `envydis`; corpus and stock-object tests need their respective optional local sources. By default, unavailable optional inputs produce named skips. For a validation run that must prove envytools is available, set `VBIOSLAB_REQUIRE_OPTIONAL=envytools`; an unavailable or unbuilt tree then fails with a clear test error. For example: `VBIOSLAB_ENVYTOOLS=/path/to/envytools VBIOSLAB_REQUIRE_OPTIONAL=envytools python3 -m unittest discover -s tests -q`.
- **Vendored Nouveau provenance:** selected Linux v6.19 FUC sources and open-source firmware arrays (stored as C headers) are inventoried in `tests/known_source/LICENSES.tsv` and attributed in `tests/known_source/ATTRIBUTION.md`. Source notices are retained (two two-line CE `#include` wrappers carry no notice of their own; they include MIT-licensed sources); generated headers and the hand-written `os.h` files use SPDX MIT. Preserve copyright and permission notices in copies and substantial portions in repository and release archives. GPL FUC material is excluded.

**Rechecking:** because the tool-version stamp changes, `--update` performs a full inventory reread. Recheck clients that consume inventory/profile/census/select responses because P-state 4.0 fields are additive. Recheck exploratory Falcon consumers because unknown operations stop by default and inferred execution requires an explicit opt-in. Static consumer/provenance reporting is the next 0.9.x investigation, outside this release.

## 0.8.1

One correction to `fw_disasm` (MCP and library, both `source` values). Present in 0.7.0 and 0.8.0.

- **Falcon disassembly at an offset printed wrong addresses.** envydis reads its base (`-b`) and length (`-l`)
  options as hexadecimal, and the tool passed them as decimal text. For a start offset of 10 or more, the printed
  instruction addresses and every PC-relative branch or call target were shifted: offset `0x3921` (decimal 14625)
  was listed from `0x14625`, with the branch at that address shown going to `0x14778` and not `0x3a74`. Offsets 0
  to 9 were correct. The instruction bytes, the mnemonics and operands that are not PC-relative, and the `offset`
  field of the answer were correct at every offset. The length was never made too short by this (the same digits
  read as hexadecimal are never a smaller number), so no instruction was dropped. `fw_index` and `fw_xref` decode a
  whole image from offset 0 and were not affected. RISC-V disassembly does not use envydis and was not affected.
  **Rechecking earlier results:** rerun any 0.7.0 or 0.8.0 Falcon `fw_disasm` answer whose `offset` was `0xa` or
  more, if you used its printed addresses or branch targets.

## 0.8.0

0.7.0 connected the decoders to the stock driver, nvdriver and recorded evidence. 0.8.0 makes the stock queries
say how sure they are (which call form a binder ran on, and why), adds the queries that were missing around them,
and adds one structural warning to the corpus tools. MCP tools that read the stock object, nvdriver, envytools
or traces need that source configured (see "Local sources") and report what is missing.
The 0.7.0 notes below are as tagged; two items that were added to them after the tag (`stock_callsites` and the
thermal records of `nvrs_vbios`) are listed here.

- **Binder call forms (`stock_hal`):** the recorded stock HAL binders have their argument order
  recorded, in `vbioslab/binder_forms.json`: 12 binders verified at the stock create-function call sites (ClockManager,
  OBJVOLT, Pmgr, OBJGPIO, Pmu, Therm, Perf) and 9 recorded but unverified (MemorySystem, KernelMemorySystem,
  MemoryManager, OBJFBFLCN and GPU; one MemorySystem-seed row has unknown class). Default, slot, diff and fields
  answers carry `form`, `form_status`, `form_basis` and `classes`; a function answer has no single form and reports
  form provenance per binding. A verified binder refuses a different `form`. A direct binder with no row needs a
  caller-supplied form and is reported unverified; a class-target binder with no row and no supplied form can go to
  discovery, whose pick is `inferred`. `on_class` refuses a binder recorded for another class. One resolver serves the
  library, the command line and the MCP tool. The cache key includes the forms and the data file, and the file is
  validated when it loads. See docs/stock-hal.md.
  **Rechecking 0.7.0 results:** rerun queries where a caller-supplied or discovered form may differ from the recorded
  form, a binder may have been applied to an object of another class, a required sequence could not be expressed, or
  a cached result may be involved. Under 0.8.0 compare the answer: `form_status: verified` with an unchanged answer
  confirms it; a form refusal names the recorded form and call site. Binders whose only completing form was the recorded
  one are unaffected by the form correction when queried on the correct class: the binder call-form audit found that
  this was their only completing form. The 0.7.0 cache format is not read.
- **Stock prerequisites (`vbioslab/stock_prerequisites.json`):** 14 recorded prerequisites, leads and open failures for stock functions
  (objects, fields, OS inputs, call order and unresolved cases), each marked `reported` (8) or `open` (6, with what is unresolved). None
  is marked `verified`. It is a data file; no query tool reads it, while a regression case checks its row format. See docs/stock-prerequisites.md.
- **Stock evidence queries:** `stock_control` (RM control id, handler or class to handler and parameters; `dossier`
  adds source files and cached open pull requests), `stock_address` (Ghidra address to ELF section and file
  offset), `stock_callsites` (indirect call sites with receiver provenance where established),
  `stock_field_writers` (candidate field stores) and `stock_register_refs` (static register-helper arguments).
  Unresolved callsites remain labeled unresolved (docs/stock-callsites.md). `stock_fields` (22 recorded object fields with their stock functions,
  merged with the OBJVBIOS map; docs/stock-fields.md). A displacement or offset match is a candidate, never a type.
- **Falcon firmware index (`fw_index`, `fw_xref`):** a cached full-image index of a Falcon image selected from stock
  firmware (call and branch
  graph, function starts, DMEM accesses, immediate loads, data words equal to function starts) and queries by
  address or DMEM range. Static: unresolved operands are kept, not guessed. See docs/firmware.md.
- **BIT 'C' PLL limits:** the `pll_info` section decodes the version 0x40 PLL-info table of BIT 'C' v1 (VCO and
  input limits, M/N/P ranges, register, reference clock, second range with its switch points), also the short 11-byte
  entries of Tesla, Fermi and Kepler; other versions are reported `unsupported`. `pll_memory_limits` and
  `pll_reference_limits` appear in the one-row summary. The OBJVBIOS map for BIT 'C' v2 was corrected to the
  stock store layout (docs/objvbios-map.md).
- **Traces:** traces may be gzip-compressed (a `.gz` path is decompressed automatically) or QEMU VFIO (`"format": "qemu-vfio"`); `nv_register` reports `first_read` and, with
  `query="all_access"`, the ordered accesses.
- **nvgpu hardware headers (`nvgpu_hw`, `nv_names_check`):** NVIDIA's public nvgpu register and value macros by
  name, address or value, and a cross-check of Rust/C constants against them. The headers are fetched separately
  (`tools/fetch_nvgpu_hw.py`) and are not part of this repository. See docs/nvgpu-hw.md.
- **nvdriver thermal records (`nvrs_vbios` command `thermal-table`):** nvdriver's thermal table reader, compared by
  `nvrs_diff`.
- **Evidence index:** a stale index is served with a warning, and the sources it no longer covers are reported
  `partial`; `evidence-rebuild` refreshes it.
- **Identity conflicts (`identity_conflict`):** a structural warning for two evidenced contradictions between a PCI
  id and an image: a Pascal id on a P-state 0x40 / BIT 'P' v2 size 0x30 or 0x44 layout (seven images in the
  corpus) and a Kepler id on a P-state 0x35 / BIT 'P' v1 size 0x19 layout (one image). Nothing else is examined,
  and an unflagged image is not thereby shown to be genuine. The claimed identity is not changed. Census excludes flagged images by default and selects them with an `identity_conflict` condition. Coverage,
  population, population studies, `nvrs_diff` and firmware census exclude flagged images by default, report how
  many, and take `--include-identity-conflicts` / `include_identity_conflicts`; `find` and `select` mark each row and count all
  matches. See docs/identity-conflict.md for the dated corpus measurement and reproducible per-generation counts.
- **Documentation:** docs/mcp-tools.md lists every MCP tool with its inputs and a reply summary; evidence and limits are noted where they apply.
  `tests/test_docs.py` checks registered tool and input names and data-file mentions; it does not validate their prose descriptions.
- **Known-answer regressions (`regress`):** 18 cases (13 at 0.7.0). New: the BIT 'C' stock store, GM200 PLL
  limits, clock-domain traversal through stock, the binder call-form table with its refusals, and the
  prerequisites row format. The last two need no private input.

Changes to existing output:
- `stock_hal`: default, slot, diff and fields answers carry form provenance; function answers carry it per binding.
  A request that disagrees with a verified form, names the wrong class, or directly calls an unrecorded binder
  without naming its form is refused where it used to run. Results cached by 0.7.0 are not
  read.
- Corpus counts exclude the eight identity-conflict images by default. Measured on 2026-12-19 over the private corpus
  index (86,332 files, 1,402 with an NVIDIA PCI ROM image, 1,210 distinct) rebuilt with this release: 1,210
  distinct images before the exclusion and 1,202 after. By inferred generation: Pascal 354 to 347, Kepler 276 to
  275, every other generation unchanged (Maxwell 2 290, Maxwell 1 182, Fermi 57, Tesla 29, Volta 9, Curie 1,
  unknown 12). The eight are the images counted as relabelled in "Corpus counts" below, now selected by this structural rule. Counts dated to an earlier release stay as printed.
- MCP errors for a missing corpus index, stock object or Unicorn Python name the setting that supplies it.

The inventory schema stays `vbios-lab/inventory/2`; records gain `identity_conflict`. The tool version changes, so
the first inventory run reads every file again.

## 0.7.0

0.6.0 decoded VBIOS images. 0.7.0 connects those decodes to the stock 580.178.04 driver, to nvdriver's own code and
to recorded evidence, so that a question about one structure can be followed through the other sources without
rebuilding the relationships by hand. All new sources are optional local configuration (see "Local sources");
without them the tools report what is missing.

- **Stock HAL bindings (`stock_hal`):** runs stock binders in Unicorn for each supported chip (GM107..GV100) and
  returns the function bound to each object slot, the bytes the binder writes, slot and function queries and a
  two-chip diff. Seeded objects: ClockManager, OBJVOLT, Pmgr, OBJGPIO, Pmu, MemorySystem, KernelMemorySystem,
  MemoryManager, OBJFBFLCN and the GPU object. `chip_sensitivity` warns when every selected chip bound
  identically, the symptom of a binder run with the wrong argument order. The ClockManager table equals nvdriver's
  C evaluator on all 2,568 entries.
- **NVOC construction (`stock_nvoc_class`, `stock_gpu_children`, `stock_gpu_hal_slot`, `stock_nvoc_vtable_slot`):**
  the stock class table (id, name, descriptor, constructor, parents, OBJGPU offset, HAL binders) and the per-chip
  GPU child lists from the stock GPU binder executed in Unicorn. Each child carries its OBJGPU offset and HAL
  binders, so a receiver read as `gpu+OFFSET` in a decompile maps to an object and its slot table. See
  docs/nvoc.md.
- **Firmware (`fw_list`, `fw_info`, `fw_disasm`, `fw_vbios_ucodes`):** stock packed firmware per chip (through
  nvdriver's extractors), the VBIOS falcon ucode table (BIT 'p') per image and as a corpus census, FWSEC checked
  through nvdriver's parser, and bounded falcon (envydis) and RISC-V (LLVM) disassembly.
- **nvdriver's own transforms (`nvrs_vbios`, `nvrs_diff`):** nvdriver's Rust code for devinit, ROM acceptance,
  GV100 PMU board-object groups and voltage devices, built against a configured nvdriver source and run on an
  image; `nvrs_diff` compares its results with vbios-lab's decodes in one coordinate space over the corpus.
- **Semantic register references (`regrefs`, `nv_register` field `nvdriver_semantic`):** finds nvdriver code that
  programs a register through a constant, `BASE + OFFSET`, a constant array, a stride family
  (`BASE + k*STRIDE (+ OFF)`) or a single-expression helper, with the index bound and where it came from.
- **Reverse evidence lookup (`evidence_lookup`, `evidence_refresh`):** for an address, stock symbol, offset, issue
  or table name, the mentions in nvdriver, local research notes, vbios-lab and a cached copy of the GitHub issues
  and pull requests. Stock symbols and Ghidra addresses are normalised through the configured stock object. The
  GitHub refresh uses read-only `gh api --method GET` calls only.
- **Known-answer regressions (`regress`):** 13 facts-only cases taken from real investigation failures (image
  bases, the bridge input, stock pointer expansion, objvbios/BIT agreement, initregs against envytools, the
  firmware census, computed register references, the GV100 gating trace, a Power Policy class, stock HAL and NVOC
  results). Cases whose sources are not configured are skipped with the reason.
- **Agent access:** `vbios_pairwise` and `vbios_coverage` are MCP tools. The MCP server loads tools from
  `vbioslab/tools_*.py`. Chip arguments accept names (`GP104`) or tags (`0x1f`).

Changes to existing output:
- Pointer resolution uses stock's OBJVBIOS fields: `+0x1250` is the NPDE-corrected length of image 0 and
  `+0x124c` the 0xe0-image offset rule. Over the corpus none of 63,689 resolved pointers moves; the stored
  expansion values change on 336 images. The previous UEFI-skip rule stays available as `uefi_skip_expansion` for
  nvdriver's devinit model.
- `nv_register` takes its local sources from configuration only; unconfigured sources are named in the result.

The inventory schema stays `vbios-lab/inventory/2`. The tool version changes, so the first inventory run reads
every file again.

## 0.6.0

- **MCP server:** `python3 vbioslab/mcp_server.py` serves the decoders to agents over stdio, read-only (see "As an
  MCP server"). It adds the tools below.
- **Stock OBJVBIOS map (`vbios_objvbios`, `objvbios`):** for an OBJVBIOS offset seen in a 580.178.04 decompile, the
  BIT field the parser `_nv037435rm` stores there, the getters that read it and whether they apply the expansion
  adjustment; for an image, the value stock holds and where its getter points. The map covers BIT 'B', 'C', 'M',
  'P' v1 and v2 (all 81 v2 dwords and the size ladder) and 'V'. On 1,210 corpus images its stored values agree with
  the BIT decode in all 51,117 named comparable fields. See docs/objvbios-map.md.
- **Init-script register operands (`initregs`, `vbios_initregs`):** the static register, mask and data of each
  init-script opcode, the BIT 'I' condition table, the conditions in force along each call path, strap indices and
  copy sources. Scripts are still never executed. On a Tesla P40 image the registers are a subset of envytools
  nvbios's (919 of 927; the other 8 are in blocks that stock's interpreter skips).
- **Register cross-reference (`register`, `nv_register`):** for a register address, the envytools rnndb name (field
  decode with a value), NVIDIA's swref names, nvdriver references, and accesses in stock BAR0 traces with the
  trace's stage and stock symbols. `vbios_initregs_vs_trace` compares an image's init-script writes with a trace.
  These need local sources (envytools, nvdriver); see "Local sources".
- **Attributed Falcon names:** for addresses in the PMU/PDAEMON Falcon block (`0x10a000+offset`), the result field
  `falcon_names` adds names from explicit public/community sources (envytools, NVIDIA headers, libtegra/Switchbrew,
  nvdriver) with source, licence, version, location, applicability, confidence, evidence status, fields and
  conflicts. It is separate from the envytools rnndb `name`, never overwrites it, and keeps conflicting names and
  bitfields side by side; `0x26c` is reported as unidentified. Unlike `name`, it needs no configured source.
- **Opcode 0xb2:** optional `public_lengths` frames it at 22 bytes as envytools does; marked inference, off by
  default. With it all 9 Volta scripts that stopped at 0xb2 reach a clean end. (0.14.0: the option is gone, see there.)

Changes to existing output:
- Expansion-ROM adjustment: a stored pointer moves only when it is strictly greater than the end of image 0, as in
  stock's getters (`_nv060038rm`). No corpus pointer is on the boundary.
- The image base is the container's `prefix_bytes`, not only the IFR base. Files with a prefix and no IFR header
  (81 corpus images) had wrong file offsets in `vbios_locate` and `vbios_read` before this release.

The inventory schema stays `vbios-lab/inventory/2`.

## 0.5.0

- **Memory configuration:** BIT 'M' versions 1 and 2, the Memory Information, Memory Clock and Memory Tweak tables,
  the training, training-pattern and partition tables, and the configurations that a strap value can select
  (`profile --strap N`). See docs/memory.md.
- **Clock tables:** the Clock Programming table, the stock entry rules of the Clocks table, VFE 3.x (header,
  variables, equations, value table) and the selectors of the vP-state 1.0 and 2.0 headers. See docs/clocks.md.
- **Kepler:** readers found from the R470 BIT parser for P-state 4.0, Virtual P-state 1.0, Power Sensors 0x1X and
  0x2X, Power Policy 0x1X, the Voltage Device Table 0x50 modes and the thermal coolers table ('P'+0x18). See
  docs/kepler.md.
- **Board tables:** the DCB GPIO table, five thermal tables (device, channel, adjustment, policy, monitor), voltage
  policy, power topology and power leakage, the DCB 4.3 header, a cross-reference of DCB outputs, connectors, CCB
  ports and hotplug GPIO pins, and init-script framing (`initscripts`). See docs/board.md.
- **Population studies:** `population INVENTORY.json --out DIR [--study 1..5|all]` writes the tables of nvdriver
  #1530 to #1534 (see "Population studies").
- New evidence statuses for stock functions read for this release (see "Layers").

The inventory schema stays `vbios-lab/inventory/2` (see "Schema 2").

## What it has found so far

**Corpus counts.** A file counts once by the SHA-256 of the whole file. A legacy image is the first image of the
chain when its code type is 0 (x86); it counts once by its SHA-256. A relabelled image has a P-state table version
of an older generation than the generation of its device id. At 0.5.0 the private corpus has 1,212 distinct NVIDIA
files and 1,051 legacy images. 8 legacy images are relabelled: 7 with Pascal device ids carry 70.xx Fermi-style
builds, and 1 with a GTX 780 device id carries a G92 build. This leaves 1,043 legacy images. The population
studies use the Fermi to Volta ones: 1,012 legacy images. Kepler has 252 (without the relabelled GTX 780 id).
Counts in this README and in docs/ are of legacy images at 0.5.0 unless they say "files" or name another release.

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
- At 0.3.0 (a smaller corpus than now): in 177 of the 181 Pascal images with a non-zero Factory OC section 1 [0],
  section 2 [0] minus section 1 [0] is the board's reference base clock within 1 MHz (GPC2; the other four differ
  by 26 to 76 MHz), which supports the pending #1451 reading. Pascal and Volta images keep the board subsystem in
  a 0x14-byte NPDE (307 of 307 files agreed with the IFR header at that release; 312 of 312 at 0.5.0). Files with
  Pascal device ids that carry Fermi-era tables were found then; they are the relabelled images of "Corpus
  counts".
- 0.4.0 added Kepler. Each Kepler decode says whether R470's reader of that table matches R580's (evidence
  `r470-*`) or was not checked (`r470_note`). 44 of the files added at that release are copies that Apple system
  firmware carries for the GPUs of its Macs.
- 0.5.0 read the R470 readers that 0.4.0 did not find. R470 reads Voltage Device Table 0x50 mode 1 as GPIO VID,
  not PWM as envytools prints it (2 GK107 images; the header limits agree with R470's reading). R470 confirms
  envytools' P-state 4.0 memory clock entry (entry 3) on every Kepler image.
- The vP-state 2.0 header byte of the rated TDP is contested: stock puts byte 8 in the rated-TDP slot, nvdriver
  master comments name byte 6. The two rows hold the same clock in 336 of 338 legacy images; vbios-lab reports
  both rows and does not choose (docs/clocks.md).
- An early version of the tool itself miscounted variants by hashing a fixed 32-byte window; the extent rule
  and a regression test come from that mistake.

## Known-answer regressions

`python3 -m vbioslab regress` runs the checked-in, facts-only cases in
`regress/cases.json`. Each result reports `PASS`, `FAIL` or `SKIP`, expected
and actual values, the research record that supports the expectation, and
runtime. A missing configured source produces `SKIP` with the configuration
reason. Any `FAIL` makes the command exit 1. Select cases with
`--only CASE [CASE ...]`; list the ids with `--list`.

The cases keep real instrument failures from coming back: the IFR-prefixed
image fed to the Rust bridge, image bases taken from the IFR header only,
initregs counted against envytools, and the 161 GV100 trace writes that nvdriver
programs only through computed addresses (`regress/computed-register-refs.tsv`;
all must resolve through `regrefs`). `regress/gv100-gating-tables.tsv` holds the nvdriver GV100 gating-table rows the `gating-trace` case checks, and
`regress/clockmanager-c-evaluator-slots.txt` the 2,568 ClockManager slot entries of nvdriver's C evaluator. The `.tsv` fixtures hold register addresses,
nvdriver table values and code locations only, never image bytes. Caches use the
normal locations; set `VBIOSLAB_REGRESS_CACHE=DIR` when those are read-only.

Current cases: `p40-bit-c-clocks-table-stock-store`, `p40-memory-clock-pointer`, `prefix-without-ifr`,
`objvbios-vs-bit`, `initregs-vs-nvbios-p40`, `nvrs-devinit-gv100`, `fw-census`, `stock-expansion-agreement`,
`semantic-refs`, `gating-trace`, `power-policy-0x2a`, `stock-hal-clockmanager`, `nvoc-children`,
`stock-hal-memsys-form`, `gm200-pll-census`, `stock-clock-domain-traversal`, `binder-forms-table` and
`stock-prerequisites-schema`. The last two need no private input: they pin the verified binder call forms and the
refusals around them, and the row format of `stock_prerequisites.json`. In a checkout with nothing configured they
pass and the other 16 skip.

## How it is built

```
vbioslab/container.py          IFR (NVGI) prefix, PCI ROM image chain, pointer adjustment, InfoROM location
vbioslab/bit.py                BIT header and token directory; decoders of tokens 'B', 'C', 'M', 'U', 'P', 'i'
vbioslab/tables.py             decoders of tables behind BIT 'P' (by version); voltage-map evaluation
vbioslab/perf.py               Clocks table ('C' v2), P-state 5.0, vP-state 2.x, Factory OC reading, Boost, CSTEP
vbioslab/power.py              Voltage Device 5.0 / 1.x, Voltage Rail, voltage map 0x10, Power Sensors, INA3221
vbioslab/clocks.py             Clock Programming, Clocks table stock rules, VFE 3.x, vP-state selectors (docs/clocks.md)
vbioslab/kepler.py             R470 readings: P-state 4.0, vP-state 1.0, Power Sensors and Policy 0x1X, VDT modes, coolers
vbioslab/fw_dmem.py            LS image DMEM placement, operand references, dispatch tables (library; docs/firmware.md)
vbioslab/falcon_exec.py        experimental Falcon executor (library only; falcon_unknown.py: unknown inputs)
vbioslab/falcon_call.py        falcon-call command: run stock PMU/SEC2 functions from a given state [E]
vbioslab/domain_identity.py    P-state 4.0 domain identity (selector table, order field, public domain list; r580-178.04 and r470)
vbioslab/memory.py             BIT 'M', memory information / clock / tweak / training tables, strap view (docs/memory.md)
vbioslab/display.py            DCB 4.x devices, connector table, CCB I2C / DP AUX ports
vbioslab/dcb43.py              DCB 4.3 header; outputs, connectors, CCB ports and hotplug GPIO pins (board_xref)
vbioslab/gpio.py               DCB GPIO Assignment Table
vbioslab/therm.py              Thermal Device, Channel, Adjustment, Policy and Monitor tables
vbioslab/pwrtables.py          Voltage Policy, Power Topology, Power Leakage
vbioslab/initscript.py         BIT 'I' script framing/comparison and static privileged-register operands
vbioslab/decode.py             all decoders for one image; the list of what is not decoded
vbioslab/evidence.py           evidence layers and the citation of every decoded section
vbioslab/catalogue.py          PCI device id -> chip and generation (public PCI ID list; nvdriver chip profiles)
vbioslab/inventory.py          file -> record (structure, hashes, decoded sections)
vbioslab/views.py              one-row summary and flat field map of a record
vbioslab/profile.py            board profile of one file
vbioslab/population.py         inventory -> roms.tsv, tables.tsv, decoded.tsv, distributions.tsv, variants.png
vbioslab/popstudies.py         the population studies of nvdriver #1530 to #1534 (population --out)
vbioslab/pairwise.py           raw and decoded comparison of two images
vbioslab/compare.py            settings and startup writes that differ between two boards
vbioslab/unpack.py             images in an NVIDIA update program (NVROM container)
vbioslab/coverage.py           counts by generation, chip, board, table version, source; duplicates
vbioslab/provenance.py         inventory against acquisition manifests
vbioslab/selection.py          the select command (condition language, no eval)
vbioslab/envytools_adapter.py  nvbios text -> board-structure table
vbioslab/corpuslib.py          public table names; the extent rule; inventory loading and identity
vbioslab/nvrs.py               cached bridge to nvdriver's nv-rs-core Rust VBIOS transforms
vbioslab/nvrs_diff.py          corpus differential report (docs/nvrs-bridge.md)
vbioslab/__main__.py           CLI command dispatch and usage
vbioslab/devinit_layouts.py    static devinit opcode operand layouts
vbioslab/evidence_index.py     local evidence search and explicit GitHub refresh (docs/evidence-lookup.md)
vbioslab/firmware.py           stock firmware and VBIOS Falcon inspection (docs/firmware.md)
vbioslab/nvoc.py               stock NVOC class, child and HAL slot queries (docs/nvoc.md)
vbioslab/objvbios.py           stock OBJVBIOS field map (docs/objvbios-map.md)
vbioslab/registers.py          register names, nvdriver references and BAR0 traces
vbioslab/falcon_registers.py   attributed public/community Falcon register names (separate from rnndb)
vbioslab/semantic.py           computed nvdriver register references
vbioslab/regress.py            known-answer regression runner
vbioslab/memseq.py             PMU memory scripts: read, label, compare, run offline (command only, docs/memseq.md)
vbioslab/memprog.py            memory switch register words and their MCP tool (tools_memprog.py, docs/memprog.md)
vbioslab/memorder.py           the memory switch script, step by step (command only, docs/memorder.md)
vbioslab/power_counter.py      power counter words, sensor chip or counter, and the MCP tool (tools_power_counter.py, docs/power-counter.md)
vbioslab/board_power.py        board power from sensor readings, and if nvidia-smi shows it, and the MCP tool (tools_board_power.py, docs/board-power.md)
vbioslab/pmu_images.py         one profile per PMU firmware image, and the registers behind its ports (docs/firmware.md)
vbioslab/vfcurve.py            voltage/frequency evaluator and its MCP tool (tools_vfcurve.py, docs/vf-curve.md)
vbioslab/mapvolt.py            the same for Kepler and Maxwell: clock steps, P-states and voltage map 0x20
vbioslab/stockhal.py           bounded stock object execution and HAL binding cache (docs/stock-hal.md)
vbioslab/stock_fields.py        stock object field registry (docs/stock-fields.md)
vbioslab/nvgpu_hw.py            nvgpu hardware header index and name checks (docs/nvgpu-hw.md)
vbioslab/tools_callsites.py     stock call site, field writer and register helper index (docs/stock-callsites.md)
vbioslab/tools_nvgpu_hw.py      nvgpu header MCP tools
vbioslab/synth.py              synthetic test ROM writer
vbioslab/tools_evidence.py     evidence lookup and refresh MCP tools
vbioslab/tools_firmware.py     firmware inspection MCP tools
vbioslab/program_census.py     Falcon code-section census, reachable decoder, families and query API
vbioslab/tools_program_census.py Falcon census MCP tool
vbioslab/tools_nvoc.py         NVOC inspection MCP tools
vbioslab/tools_nvx.py          MCP tools of the research tools in nvx/
vbioslab/nvx_jobs.py           runs their commands as jobs that outlive a request
nvx/                           the research tools, their data and recordings (nvx/README.md)
```

There is nothing to install: run it from a checkout.

Data files in `vbioslab/` (facts and layouts derived from the stock driver and public sources; no ROM bytes, no
driver code): `objvbios_map.json` (docs/objvbios-map.md), `nvoc_classes.json` (docs/nvoc.md), `binder_forms.json`
(docs/stock-hal.md), `stock_prerequisites.json` (docs/stock-prerequisites.md) and `stock_fields.json`
(docs/stock-fields.md). The known-answer fixtures are in `regress/`.

## As an MCP server

`python3 vbioslab/mcp_server.py` serves the decoders over MCP (stdio, standard library only), so an agent asks the
instrument instead of parsing bytes by hand. It never writes its inputs; each tool's description states whether it
writes caches, runs other programs or uses the network, and every reply carries a `vbios_lab` provenance object and
stays within a size budget (docs/mcp-tools.md, "Reading a reply"); a reply over the budget is retrieved whole in
parts with the `reply_part` argument every tool takes (docs/mcp-tools.md, "Retrieving large results"). Tools:

- `vbios_find`: corpus images by text, device id, chip, generation or BIOS version.
- `vbios_profile`: one image; by default identity, containers (IFR base, expansion-ROM delta), BIT tokens and
  every table pointer in stored, image and file coordinates; `sections` for full decoded sections, `strap` for
  memory configurations. Section `driver_changes` lists the values that stock 580.178.04 replaces for this board
  (GM107 to GV100), each with the VBIOS value and the driver value. The rules are in `vbioslab/board_rules.json`.
- `vbios_locate`: one address between `pointer` (as stored in the ROM), `image` and `file` coordinates, with the
  IFR prefix and the expansion-ROM delta applied as stock does (`_nv060069rm`), and the decoded table at or below it.
- `vbios_read`: up to 256 bytes at an address, in the same coordinates.
- `vbios_memprog`: the timing, mode register, control, PLL and voltage line words of stock's GDDR5 and GDDR5X memory switch for one strap and clock,
  derived from the image (Maxwell, Pascal). Not a proof that a clock is safe. See [docs/memprog.md](docs/memprog.md).
- `vbios_board_power`: the board power and the power of each supply from sensor readings, as NVIDIA's driver makes them, and whether `nvidia-smi`
  shows it (Maxwell, Pascal, Volta). See [docs/board-power.md](docs/board-power.md).
- `vbios_power_counter`: the register words of the power counter in the GPU for one voltage, temperature and leakage current, and the register to
  read (Maxwell, Pascal). See [docs/power-counter.md](docs/power-counter.md).
- `vbios_vf_curve`: the rail voltage an image asks for at a clock, or the clock it asks for at a voltage, also for
  clocks above stock, against the VBIOS voltage limits (Kepler, Maxwell, Pascal, GV100). Unread fuses and temperature give
  ranges; measured pairs can fit a fuse. A curve voltage is not a proof of stability. Where the driver replaces
  equations for the board, the reply uses the driver's values and also gives the answer from the VBIOS alone.
  See [docs/vf-curve.md](docs/vf-curve.md).
- `vbios_census`, `vbios_select`: distinct corpus images by `select` conditions, counted by any fields.
  Census excludes structural identity conflicts by default and reports the excluded count; add
  `identity_conflict=true` to inspect those images explicitly. Find and select return aggregate conflict counts,
  including matches beyond the result limit, and mark each returned row.
- `vbios_cite`: the evidence behind a decode (layer, nvdriver status, stock function or PR).
- `stock_nvoc_class`: stock NVOC class metadata, including descriptor, constructor, parents, stage and GPU child offset; use `GPU+0xOFFSET` for reverse lookup.
- `stock_gpu_children`: stock GPU child-presence list for selected chip tags.
- `stock_gpu_hal_slot`: per-chip function bound at a GPU HAL byte offset.
- `stock_nvoc_vtable_slot`: recorded engine-stage method for a class and byte offset in the GV100 spine.
- `evidence_lookup`: reverse-search configured nvdriver/research/vbios-lab sources and cached GitHub issues,
  pull requests, comments and reviews by stock function, normalized hex value, offset, or issue/PR number.
- `evidence_refresh`: explicitly paginate the configured GitHub repository through authenticated `gh` and update
  the local lookup cache; lookup itself is offline.
- `vbios_pairwise`, `vbios_coverage`: the `pairwise` and `coverage` commands (their text output).
- `vbios_objvbios`: an OBJVBIOS offset seen in a stock decompile (or a stock getter, or a field name) to the BIT
  token field stock's parser stores there, the getters that read it and whether they apply the expansion
  adjustment; with an image, the value stock holds and where its getter points. Map: `vbioslab/objvbios_map.json`
  (read-only Ghidra reading, notes in docs/objvbios-map.md); on 1210 corpus images its stored values agree with
  the BIT decode in all 51,117 named comparable fields.
- `stock_fields`: stock-derived object-field facts by class, offset and chip (`vbioslab/stock_fields.json`, merged with
  the OBJVBIOS map); see [docs/stock-fields.md](docs/stock-fields.md).
- `stock_address`: a Ghidra address of the stock object to its ELF section, section offset and file offset, or the
  reverse, with nearby relocations.
- `stock_control`: stock RM control ID to handler, owner class and parameter metadata, decoded by nvdriver's own tool and cached per stock object hash.
- `stock_hal`: per-chip function bindings for recorded stock HAL objects, executed in Unicorn. Query an object and
  slot, fields, find object/slot bindings for a function, or compare two tags. Requires the stock object, Unicorn
  Python and nvdriver tool paths; see [docs/stock-hal.md](docs/stock-hal.md).
- `stock_callsites`: indirect `call [register+disp]` and `jmp [register+disp]` sites in the stock object's `.text`.
  Query `slot`, `function`, or `caller`; `object` adds stock HAL's per-chip binding where applicable. Receiver
  classes are resolved only through recognized GPU pointer chains; other sites include an unresolved reason.
  Direct calls are not indexed, and `function` counts are sites through the bound slots, not shown to be calls of the function; replies lead with `attribution_status`.
  It and the next two tools need the index from `python3 -m vbioslab callsites-prepare` ("Local sources").
- `stock_field_writers`: candidate stores overlapping an object offset, including indexed element forms and
  immediate values when present. It does not establish the base register's object type.
- `stock_register_refs`: register addresses passed to known stock access helpers, with reader/writer functions
  where the address argument is a local MOV-propagated constant. `nv_register` includes these in `stock_static`.
- `nv_register`: register addresses (chip given, or taken from an image) to the envytools rnndb name (with a
  field decode when a value is given; names on older chips when rnndb has none for this one), NVIDIA's swref
  names split into the requested chip's family and other chips/devices, each with its header's address space,
  nvdriver master references (one row per line with hex literals equal to the address, in every file under `src`
  and `kernel-open`, test and vector files there included and counted per file class; `include_tools_tests` adds
  the top-level tools/tests), the nvdriver commit of each source, and accesses in the stock BAR0 traces
  (`registers.py`). Lost events are grouped into contiguous spans. An unknown chip is an error listing the valid
  chips; a chip with no configured trace reports traces `not_available`. Names need an envytools build; see
  "Local sources". Details: [docs/mcp-tools.md](docs/mcp-tools.md#nv_register).
  The result field `nvdriver_semantic` (also `python3 -m vbioslab regrefs ADDRESS...`) adds candidate references that a literal search
  misses: constants whose value is the address (`FBPA_CONFIG3 = FBPA_BROADCAST_BASE + 0x029c`), `BASE + OFFSET`
  with constant or literal offsets, elements of constant address arrays (`NAFLLS[i] + NAFLL_OFF_SW_FREQ_REQ`), and
  mechanically detected stride families: `BASE + EXPR * STRIDE` / `BASE + STRIDE * EXPR` with an optional further
  `+ OFFSET`, local aliases assigned inside a function, and small helper functions returning such an expression
  (`port_reg(port, off)`). A family matches when `(A - BASE - OFFSET)` is a non-negative multiple of `STRIDE`, `k=N`,
  within 64 instances by default or a nearby literal/evaluable loop range or literal array length; hits are labelled
  `BASE + k*STRIDE + OFF, k=N` and calls carry the helper name. On the 175 GV100 stock-written rows adjudicated as
  code-referenced, 164 now resolve; 11 stay out because their base needs a runtime value (NVDEC/SEC2 falcon bases from
  a struct field or function parameter). 155 of the other 1,753 zero-reference rows also newly match, as text-analysis
  hits with some false positives (output-buffer arithmetic, runtime bounds such as function arguments, pushbuffer
  method encoding). It is text analysis at one nvdriver revision (cached per commit): a constant equal to an address
  is not proof of register use, and computed addresses needing runtime values are not found.
- `nvgpu_hw`: NVIDIA nvgpu header macros by name, per-chip register address, or unit/value.
- `nv_names_check`: conservative Rust/C constant cross-check against nvgpu, with source/header citations and separate ambiguous and unknown results.
- `vbios_initregs`: static devinit operands with pagination (`offset` / `next_offset`, default page size 200), TSV,
  script completeness, read/write summaries, call-path conditions, strap indices and the opcode table of the boot program.
- `vbios_initregs_vs_trace`: compares static write records with observed stock BAR0 events, reporting per-record
  status and trace segments, lost-event context, and per-register and per-block summaries that keep every status of
  a register's rows (`register_status_sets`). Static operands, trace observations and comparison inference are
  separate response fields.
- `nvrs_vbios`: run selected nvdriver Rust transforms (`devinit`, `rom`, `pmu-groups`, `volt-devices`, `thermal-table`) on one
  image. Each result carries its nvdriver commit and evidence note, separately from vbios-lab's decoders.
- `nvrs_diff`: compare shared decoded fields over the corpus; returns per-field and family agreement counts plus
  every disagreement, with image SHA-12 and both values. Out-of-scope comparisons (`pmu.*` off GV100) are counted
  apart as `out_of_scope`, never as agreements or disagreements.
- `fw_list`, `fw_info`, `fw_disasm`, `fw_vbios_ucodes`, `fw_layout`: inspect stock 580.178.04 packed firmware, VBIOS BIT 'p' Falcon tables, and NVIDIA LS layout descriptors. VBIOS ucode tables are paginated; disassembly reads a source range of at most 512 bytes. See [docs/firmware.md](docs/firmware.md).
- `fw_index`, `fw_xref`: a cached full-image Falcon index (call and branch graph, function starts, DMEM accesses, immediate loads, data words equal to function starts) and queries on it by address or DMEM range. Static; unresolved operands are kept, not guessed. See [docs/firmware.md](docs/firmware.md).
- `fw_program_census`: deduplicates descriptor-delimited Falcon code across the configured VBIOS inventory, stock records and Linux firmware. It records provenance, reachable coverage, sites and similarity families; query filters find programs/sites by program ID, family, opcode form, I/O register or high-address part. See [docs/firmware.md](docs/firmware.md).

From `nvx/` (research; read [nvx/README.md](nvx/README.md) for what each one cannot prove):

- `driver_model`: what is known about a function, register, PMU command, RM control, object field or VBIOS field of stock 580.178.04: its links, each with a
  grade and the place to check; also what it acts on, what acts on it, and the shortest chain between two items.
- `vbios_explain`: a byte, field, register or stock function to what it means in a GM107 VBIOS: which functions use it and which registers its value reaches.
- `stock_run`: one function or RM control of the stock driver, run offline: what it returns, reads and writes; also with other register values, or as a test vector.
- `pmu_handler`: which request bytes a PMU command handler reads, or every path of one PMU function.
- `research_job`: start, read, stop or list the long jobs: comparisons of an nvdriver tree with the stock driver, the VBIOS map, the firmware list.

Every MCP tool is listed with its inputs and reply summary in [docs/mcp-tools.md](docs/mcp-tools.md); tool-specific pages describe evidence labels and limits.

### Local sources

`nv_register` and the trace comparison read sources that are not part of vbios-lab. Set them with environment
variables or in `~/.config/vbios-lab/config.json` (`VBIOSLAB_CONFIG` names another file):

```json
{"envytools": "~/src/envytools", "nvdriver": "~/src/nvdriver", "nvdriver_src": "~/src/nvdriver", "stock_object": "~/path/to/580.178.04/nv-kernel.o_binary", "swref": "~/src/open-gpu-kernel-modules/src/common/inc/swref/published"}
```

- `envytools` (`VBIOSLAB_ENVYTOOLS`): an envytools source tree built with `cmake` (`build/rnn/lookup` and
  `build/rnndb-generated`).
- `nvdriver` (`VBIOSLAB_NVDRIVER`, revision `VBIOSLAB_NVDRIVER_REV`, default `origin/master`): for references and the
  traces stored in it (`reports/original-mmiotrace-b3-first/b3-bar0.txt`, a stock 580.178.04 V100-SXM2 capture, with
  its segment map).
- `nvdriver_src` (`VBIOSLAB_NVDRIVER_SRC`): source checkout containing `src/nvidia/Cargo.toml`; the Rust bridge
  builds from this tree and records its HEAD in each response. See [docs/nvrs-bridge.md](docs/nvrs-bridge.md).
- `stock_object` (`VBIOSLAB_STOCK_OBJECT`): 580.178.04 `nv-kernel.o_binary`; the firmware extractor verifies its SHA-256 before reading descriptors. See [docs/firmware.md](docs/firmware.md).
- `swref` (`VBIOSLAB_SWREF`): NVIDIA's published register headers.
- `nvgpu_hw` (`VBIOSLAB_NVGPU_HW`): a separately fetched, commit-pinned tree of NVIDIA nvgpu hardware headers. Configure its root in this file or the `nvgpu_hw` key in `~/.config/vbios-lab/config.json`; the fetch helper writes only below the reference root you pass it. `nvgpu_hw` searches definitions by name, register address, or numeric value. `nv_names_check` compares Rust/C source constants against these headers and keeps unknown names separate from conflicts.
  Fetch a pinned snapshot with `python3 tools/fetch_nvgpu_hw.py COMMIT /path/to/reference`, then set `"nvgpu_hw": "/path/to/reference/nvgpu-hw/COMMIT"` in the local config. The helper records the source commit, verifies the upstream license notice, and writes SHA256SUMS beside the headers.
- `traces` (`VBIOSLAB_TRACES`): more traces, `[{"name", "chip", "path"}]` or `{"git": "REV:PATH"}` in nvdriver. Path traces ending in `.gz` are decompressed automatically; set `"format": "qemu-vfio"` for QEMU `vfio_region_read/write (...:region0+offset, N) = value` logs. `nv_register` labels rows with chip and trace id, reports `first_read`, and `query="all_access"` includes ordered accesses. `registers.trace_first_reads(trace_id)` returns the complete offset → first-read map.

A source that is not configured is reported in the reply (`name_error`, `error`); nothing else fails.

`stock_hal` uses `stock_object` (`VBIOSLAB_STOCK_OBJECT`), `unicorn_python` (`VBIOSLAB_UNICORN_PYTHON`) and
`nvdriver` (`VBIOSLAB_NVDRIVER`). Unlike the stdlib-only MCP server itself, the binder child process uses the
configured Unicorn Python. Its cached tables are stored under `~/.cache/vbios-lab/stockhal/`.

**Setup step for `stock_callsites`, `stock_field_writers`, `stock_register_refs` (and `nv_register`'s
`stock_static`).** These lookups read a callsite index of the stock object and never build it, because a build
scans every `.text` function (152 s measured for 580.178.04, beyond an MCP request's time). Prepare it once per
stock object and vbios-lab index schema, outside the MCP server:

```sh
python3 -m vbioslab callsites-prepare            # build what is missing (cold: about 2.5 min index + 4 min bindings)
python3 -m vbioslab callsites-prepare --status   # readiness only; builds and runs nothing
```

It builds the index under `~/.cache/vbios-lab/callsites/` (`VBIOSLAB_CALLSITES_CACHE`) when absent, then runs the
`stock_hal` binders of every object and chip without a cached run (the bindings `stock_callsites function=` inverts;
without them its answers are `partial`). Both steps reuse what is cached, so a warm run takes seconds. It prints a
JSON readiness report: the index path, stock object and SHA-256, schema, build time, size and row counts, and the
`stock_hal` coverage per object; exit status 1 (also with `--status`) means something is still not prepared. Without the index, the
lookups reply `evidence_status: not_available` with the reason (no index, or one of another schema), `prepare` (this
command) and `index` (what the cache holds); that is not an answer that no call sites exist. A running server reads
the index on its next call; no restart is needed.

Other configuration keys and environment overrides used by the tools:

- `VBIOSLAB_CONFIG` selects the JSON config file. `VBIOSLAB_INDEX` selects the corpus index.
- Evidence lookup uses `nvdriver_rev`, `research_dirs` and `github_repo` config keys, with `VBIOSLAB_NVDRIVER_REV` and `VBIOSLAB_GITHUB_REPO` overrides. Its caches can be moved with `VBIOSLAB_GITHUB_CACHE`, `VBIOSLAB_EVIDENCE_INDEX_CACHE` and `VBIOSLAB_SYMBOL_CACHE`.
- The firmware helper can use `llvm_objcopy` and `llvm_objdump` config keys or `VBIOSLAB_LLVM_OBJCOPY` and `VBIOSLAB_LLVM_OBJDUMP`. It also uses `VBIOSLAB_NVDRIVER_SRC` / `nvdriver_src` and `VBIOSLAB_STOCK_OBJECT` / `stock_object`.
- `VBIOSLAB_STOCKHAL_CACHE` selects the stock HAL cache directory. `VBIOSLAB_REGRESS_CACHE` redirects regression caches for read-only home caches.

The corpus index is an inventory JSON (`inventory OUT.json DIR...`, about a minute for 1,200 files), read from
`VBIOSLAB_INDEX` (default `~/.cache/vbios-lab/corpus-inventory.json`).

### Reverse evidence lookup

Use `python3 -m vbioslab evidence QUERY...` to find where accumulated knowledge mentions a stock function,
register/control/class value, OBJVBIOS offset, BIT/table name, or issue/PR. Results retain source lines and
`[D]`/`[O]`/`[I]`/`[A]`/`[E]`/`[T]` tags and group hits by source. GitHub search reads a local cache only;
refresh it explicitly with `python3 -m vbioslab evidence-refresh [--repo OWNER/REPO]`. Configure `nvdriver`,
`nvdriver_rev`, `research_dirs`, and `github_repo` in the standard config file. See
[docs/evidence-lookup.md](docs/evidence-lookup.md) for configuration and cache details. Stale indexes are
served with a warning, and the sources they no longer cover are reported `partial`; refresh them with `python3 -m vbioslab evidence-rebuild` or use
`python3 -m vbioslab evidence QUERY... --rebuild`.

## What it does

```
python3 -m vbioslab inventory OUT.json FILE_OR_DIR [...] [--files-from LIST] [--update]   one record per file
python3 -m vbioslab profile FILE [--json OUT] [--voltage-eval SPEEDO:FUSE_VERSION:TEMPERATURE] [--strap N | --row N]
python3 -m vbioslab population INVENTORY.json OUTDIR [--include-identity-conflicts] [--no-figure]
python3 -m vbioslab population INVENTORY.json --out DIR [--manifest TSV ...] [--study 1|2|3|4|5|all] [--include-identity-conflicts] [--no-figure]
python3 -m vbioslab pairwise INVENTORY.json SHA_A SHA_B        two images: raw tables and decoded fields
python3 -m vbioslab compare FILE_A FILE_B [--json]             two boards: settings and startup writes that differ
python3 -m vbioslab unpack FILE [--out DIR]                    images in an NVIDIA update program
python3 -m vbioslab envytools INVENTORY.json ENVY_DIR OUT.tsv  board structure from nvbios text output
python3 -m vbioslab synth OUT.rom [--full] [--nvgi] [--ccb41] [--pp30] [--pascal] [--power] [--kepler] [--board]
python3 -m vbioslab coverage INVENTORY.json [--manifest TSV ...] [--out DIR] [--include-identity-conflicts]   counts, duplicates, wrapper variants
python3 -m vbioslab provenance INVENTORY.json --manifest TSV [...] [--all]    manifest consistency
python3 -m vbioslab select INVENTORY.json CONDITION [...]                      images by decoded fields
python3 -m vbioslab initscripts FILE_A [FILE_B]                                init-script framing; two files: comparison
python3 -m vbioslab initregs FILE [--tsv]                                     static register operands; JSON or TSV
python3 -m vbioslab register CHIP ADDRESS [VALUE]                             register names and stock trace references
python3 -m vbioslab regrefs ADDRESS...                                        computed nvdriver register references
python3 -m vbioslab objvbios OFFSET|FUNCTION|NAME [FILE]                      stock OBJVBIOS field map
python3 -m vbioslab nvrs-diff [--chip CHIP] [--out DIR]                       compare Rust transforms over the corpus
python3 -m vbioslab nvoc class ID|NAME | children [--tags CHIP ...] | slot OFFSET [--tags CHIP ...]
python3 -m vbioslab nvoc vtable CLASS_ID SLOT                                 recorded class stage method
python3 -m vbioslab regress [--only CASE ...] [--list]                        checked-in known-answer cases
python3 -m vbioslab evidence QUERY... [--limit N]                             local evidence search
python3 -m vbioslab evidence-refresh [--repo OWNER/REPO]                      explicit authenticated GitHub refresh
python3 -m vbioslab pstate40-domains FILE [--interpretation r580-178.04|r470] [--json]   P-state 4.0 domain identity
```

- **inventory** reads each file by content, not by name. It finds the image (at offset 0, behind an IFR
  "NVGI" prefix by the stock IFR decode, or behind any other prefix), walks the image chain as the driver
  does, locates the checksum-valid BIT header, lists the tokens and every BIT 'P' pointer, and decodes every
  structure whose layout is established (table below). The output is JSON with schema id
  `vbios-lab/inventory/2`. Identity is the SHA-256 of the whole file; copies of one file count once.
- **profile** prints one board: identity (full SHA-256, PCI ids, BIOS version from 'B'), containers and image
  chain, BIT tokens, Clocks table, P-states and virtual P-states, memory tables, power policy limits, thermal
  records, voltage map summary, DCB outputs with their CCB ports, InfoROM location, PERF TEST SPEC, and the list
  of what is not decoded. Every section names its evidence; the citations are printed at the end and stored in
  the JSON. The Clock Programming table, the board tables of 0.5.0 (GPIO, thermal device to monitor, voltage
  policy, power topology and leakage, `board_xref`), the thermal coolers table and the init scripts are in the
  inventory record (`decoded`) only; `initscripts` prints the init scripts. `--voltage-eval` evaluates the voltage map with caller-supplied inputs only (see Limits).
  `--strap N` (N = 0 to 31) adds `memory_selected`: the memory configuration that hardware strap value N would
  index, labelled "selected for strap N given by the user". The file does not hold the strap; without `--strap`
  nothing is reported as selected.
- **population** writes one row per image (`roms.tsv`), one row per image and 'P' table with the two
  extents and their hashes (`tables.tsv`), one row per image of selected decoded values (`decoded.tsv`), and
  per inferred family the distribution of each decoded value (`distributions.tsv`: TGP limits, P0 memory
  clock, BIOS versions, DCB output counts and types, CCB port maps, InfoROM presence, ...). The output is
  sorted and does not depend on the order of the inventory. Conflicts are excluded by default and recorded in
  `summary.json`; use `--include-identity-conflicts` to count them explicitly. With `--out DIR` it runs the population
  studies; the same option controls their input, and the common `method.md` records the included/excluded count. `--study N`
  (1 to 5, or `all`, the default) selects one (see "Population studies").
- **pairwise** compares two images. Raw: for each 'P' table, identical / differing byte offsets / different
  extent. Decoded: for every decoded section, the fields whose values differ. Pointers and offsets are counted
  apart, so a table that only moved is not reported as a different value. Images are selected by full SHA-256
  or by a prefix that matches exactly one image; an ambiguous prefix is an error. An image with an identity conflict is
  marked (`identity_conflict=true`); pairwise never excludes.
- **inventory --update** (or `--cache`) reuses the records of an existing OUT.json made by the same tool
  version: a file whose path, size and mtime are unchanged keeps its record; a file with the full SHA-256 of a
  cached record gets a copy of it. The output equals a fresh run. `--files-from LIST` reads paths from a file.
- **coverage** counts distinct files and distinct legacy images (first image of the chain) by generation, chip,
  board (device and version-aware subsystem), decoded table version and status, and source. The source of a
  file comes from acquisition manifests (TSV with `path` and `sha256` columns; `source_url`/`url` host, else
  `source`); a manifest without those columns is refused with the reason. It also counts file duplicates (one
  SHA-256, several paths) and wrapper variants (one first-image SHA-256, several files); `--out` writes
  `coverage.tsv` and `duplicates.tsv`. Identity conflicts are excluded by default with their count and opt-in
  instruction recorded in the output; `--include-identity-conflicts` includes them. MCP coverage follows the same
  policy.
- **provenance** checks an inventory against its manifests: NVIDIA files no manifest names (by path or
  SHA-256), rows whose file is missing or has another SHA-256, rows marked failed, a listed BIOS version that
  differs from BIT 'B' (OEM system BIOS versions are counted apart as not comparable), and a listed chip (the
  `chip` column, or a chip named in `listed_model`) that differs from the catalogue chip of the device id. Identity conflicts are listed as their own category.
- **select** prints the full SHA-256 and path of every image for which all conditions hold, for use with
  `profile` and `pairwise`. Conditions: `KEY=VALUE`, `!=`, `>`, `>=`, `<`, `<=`, `~` (contains),
  `KEY in A,B,C`, `has:SECTION`, `version:SECTION=0x10`, and `!` in front of any of them. KEY is a summary
  field (`chip`, `generation`, `device`, `subsystem`, `bios_version`, `tgp_rated_mw`, ...) or a dotted path
  into the record (`decoded.pstate.header.entry_count`), including `identity_conflict=true|false`. Each line ends with
  `identity_conflict=true|false`, and a count of flagged images goes to stderr; select does not exclude them. Nothing is evaluated as code.
- **envytools** takes the text output of `nvbios` and extracts DCB outputs, connectors, I2C ports, GPIO tags and
  init-script register targets. The text of an image must be named by the full SHA-256 of the file. The output carries an
  `identity_conflict` column.
- **pstate40-domains** prints the domain-identity layer of one file's P-state 4.0 header under a named driver interpretation: the raw header representation (header size, dword at +7, order bytes at 0x13..0x1a, selector, presence mask, order nibbles), the walked order (`min(clock count, block size)`), per walked position the clock index, internal id, public domain mask, presence and extra word, the public list and OR over all walked domains and over the present ones only, and a status for every case the rule cannot handle (selector with no block, header below the minimum, lookup failures such as the 580 selector-1 sparse block, clock count above the block). `--interpretation r580-178.04` (the default; static reading of 580.178.04) and `r470` (the R470 reader of kepler.py) are kept apart and never merged; `interpretation` is always in the output. The same section is `decoded.pstate.domains` in the inventory/profile (with `domains_r470` added on Kepler images), and its fields `pstate40_*` are in the one-row summary, so `vbios_census` can group by `pstate40_selector`, `pstate40_order_linear`, `pstate40_presence_mask`, `pstate40_domain_status`, ... An inventory written before the layer gets the r580-178.04 layer computed from the image's own header when census/select asks for a `pstate40_*` field. See docs/kepler.md ("P-state 4.0 domain identity").
- **initscripts** frames the init scripts of one file (BIT 'I' script table, the main scripts and the scripts
  they call): script offsets, byte and opcode counts, end reason, a hash of the opcode sequence. With two files it
  compares the main scripts by index: same sequence or not, change counts, the first differing opcodes (names
  only) and the per-opcode count difference. **initregs** lists static privileged-register operands, roles,
  masks/data, per-script completeness and gating conditions. Neither command executes a script or evaluates
  conditions; framing follows the driver and the devinit program in the image. See docs/board.md.

## Decoded structures and their evidence

The Status column gives the evidence status of the rule; "Layers" defines every value. "public layout" and
"inference" mark rows that rest on that layer only. Unknown versions are reported as `unsupported` with the
version; fields without an established meaning stay raw as `[offset, width, value]`. The topic files in docs/
give the full rules of the 0.5.0 rows.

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
| BIT 'M' memory pointers | 2 (13+ bytes): +1, +3; +5, +9, +0x0d | #1377; nouveau, envytools and NVIDIA BIT document for +5, +9, +0x0d | merged; public layout |
| BIT 'M' version 1 (`memory.token`) | 1 (format by token size) | stock `_nv037435rm`; NVIDIA BIT document names | read |
| BIT 'U' display pointers | 1 | #1377 (public document only) | merged |
| BIT 'P' pointers | 1, 2 (voltage/thermal exchanged) | #1369; voltage map #1374 | merged |
| BIT 'P' power pointers (dwords 10, 11) | 2 | #1414 | pending |
| BIT 'P' PERF TEST SPEC pointer (dword 17) | 2 | #1415 | pending |
| BIT 'P' board pointers (+0x14, +0x3c, +0x40, +0x48, +0x4c, +0x50, +0x70, +0x94) | 2 | stock `_nv037435rm`; NVIDIA BIT document names | read |
| BIT 'P' +0x54, +0x58, +0x5c, +0x60, +0x64: memory clock per strap, fan cooler / policy, DI/DT, fan test | 0x10 (DI/DT also 0x20); fan curve, temperature filter, fan stop and speed loop in [docs/thermal-fan.md](docs/thermal-fan.md) | stock readers, docs/board.md section 8; names envytools, nouveau | read |
| Noise-aware PLL table ('C' v1 +0x0e) | 0x10, 0x20 | stock `_nv000300rm`; the name is an inference | read |
| Virtual straps (BIT 'V') | 1, 2 | stock `_nv000354rm`, `_nv000919rm` | read |
| DisplayPort info (BIT 'd') | 0x40 to 0x42 | stock `_nv049179rm`; names nouveau | read |
| BIT 'I' pointers, init-script table | 16-bit pointers | NVIDIA BIT document, `rom_nvswitch.h`, nouveau | public layout |
| BIT 'i' version bytes, chip SKU | 2 | envytools; master `chip_sku_from_bit_i` | public layout |
| P-state Table | 0x40: P0 = id 0x0f, domain 3 = memory clock | #1314 (GM10x); #1406 (GM20x) | merged; GM20x pending |
| Virtual P-state Table | 0x10 (base 5, 2 x 1): byte 16 selects 0x400, key 0 = row 0 | master `prom_vpstate_v10_boost_khz` | merged |
| Virtual P-state non-zero selector as row | 0x10 | #1366 | pending |
| Voltage map | 0x20 (modes 0 to 3, 22-bit limits) | #1374 | merged |
| Voltage-map evaluation | 0x20, caller inputs only | #1444 | pending |
| Thermal records | 0x20 and above | #1375 | merged |
| Power Policy ('P'+0x2c) | 0x2X, 0x3X: every policy with its channel, limits, filter and relationships; what is not known is in `unknown` ([docs/power-policy.md](docs/power-policy.md)) | stock `_nv000255rm`, `_nv013040rm`; NVIDIA nvgpu headers | read; public source |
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
| FLL (NAFLL) table ('C' v2 +0x10) | 0x10, header 6, 15-byte entries: device type, domain, id, LUT and FLL parameters, VIN indices, frequencies | nvgpu (public layout; no stock reader read; docs/clocks.md) | public layout, contested |
| Clocks table entries | usage, programming range, MASTER OC delta range, SLAVE master; clocksHAL 2 domain names | #530, #1451 fixtures | pending |
| Virtual P-state Table | 0x20, 0x21: header, rows (MHz bits 0..13), +7 TURBO_BOOST = vP-state 0x400, level and range rules | #797 (stock REA), #786 | merged |
| Virtual P-state 2.x +6 / +8 / +11 | RATED_TDP, BOOST, CUDA_MAX | master code comments (no stock record; envytools differs) | merged code |
| Factory OC reading | 0x10: flag 1 = used; section 2 [0] base, [1] boost; section 1 [0] GPC delta; MCLK slot by the Clocks table | #1451 (no stock derivation); corpus relation in Limits | pending, observed |
| Voltage Device Table ('P'+0x0c) | 0x50 header: mode, PWM Hz, min / max, base / scale (22-bit signed); entries kept as count only | #1416 (`_nv000251rm`) | pending |
| Voltage Device ('P'+0x6c) | 0x1X, entry >= 24: type, rail, settle, PWM Hz, min / max / base / scale, operation | #1313, #332 | pending |
| Voltage Rail ('P'+0x68) | 0x1X / 0x2X: split rail flag, boot uV; v1: equation of each limit, of the minimum voltage and of the boot voltage | #1313 (`_nv000915rm`) | pending |
| Voltage sensors and frequency controllers ('C' v2 +0x14, +0x18) | 0x10: the ADCs and their nominal scale; the loops that correct the voltage ([docs/clocks.md](docs/clocks.md)) | stock `_nv000181rm`, `_nv000184rm`; names nvgpu | read; public source |
| Idle and PCIe power tables ('P' +0x74 to +0x84, +0x8c) | 0x10 (PCIe also 0x11): what each P-state may switch off ([docs/low-power.md](docs/low-power.md)) | stock `_nv000222rm`, `_nv000175rm`, `_nv000174rm`, `_nv000220rm`, `_nv000224rm`, `_nv000216rm`; names nvgpu | read; public source |
| VFE table ('P'+0x20) | 0x3X: header, variables (types 0..12), equations (types 0..7), value table; ranges, coefficients and criteria also as IEEE-754 singles | stock `_nv000273rm`, `_nv013056rm`, `_nv013100rm`; #530 / #332 names; corpus check of the singles | read; pending; inference |
| Voltage map | 0x1X: min / max (& 0x1fffff), three coefficients | merged report `vbios-voltage-map-rea/parser.md`; envytools header | merged |
| Power Sensors ('P'+0x28) | >= 0x20: class; class 1 only: I2C device index, shunts (INA3221 three, INA219 one; mOhm or 1/256 mOhm), config word, Mask/Enable word, GPIO function, slope and offset of the current | #1419 (`_nv013039rm`); envytools for the config name | pending |
| External power monitor | DCB I2C devices table: type (0x4e INA3221), address, port select; port table logical port; CCB entry | #1419 (`_nv060134rm`) | pending |
| Boost table ('P'+0x30) | 0x11: rows (level, domain index, min / max MHz), sub-entries | envytools; #1361 (GM107 level / domain word) | public layout; pending |
| CSTEP table ('P'+0x34) | 0x10: index records (level, domain, entry range), entries (MHz, voltage-map entry) | envytools; #1361 | public layout; pending |
| Voltage Device Table ('P'+0x0c), GPIO modes | 0x50, mode 2: VID GPIO mask, base, step, min / max, VID levels; mode 0: one entry per VID | envytools | public layout |
| P-state Table 4.0 memory clock on Kepler | 0x40: clock entry 3 | envytools (chipsets 0xe4..0x12f) | public layout |
| Clock Programming table ('C' v2 dword 3) | 0x10, 0x35: header, master and slave entries, V/F entries; master / slave relationships | stock `_nv000187rm`, `_nv013018rm`, `_nv013019rm`; #530 names, #1483 FLL dwords | read; pending |
| Clocks table stock entry rules | 0x10: HAL rows (domain identities), FIXED, MASTER and SLAVE entry fields | stock `_nv000192rm`, `_nv013024rm`, `_nv059905rm`, `_nv021164rm` | read |
| vP-state header selectors | 0x10, 0x20: header byte -> vP-state slot -> API key; envytools names; rated-TDP byte | stock `_nv000272rm`, `_nv013055rm`, `_nv058431rm`; NVIDIA vP-state document; envytools | read; public layout; contested |
| P-state Table 5.0 clock identities | 0x50: clock entry named by its Clocks table slot; PCIEGENCLK rate code | stock HAL table; #530 | read; pending |
| Memory Information Table ('M' v2 +3) | 0x10: type, strap, group, slot; stock RAM type | stock `_nv000180rm`; nouveau M0203; `ctrl2080fb.h` names | read; public layout |
| Strap translation table ('M' v1 +3, v2 +1) | no header | nouveau `nvbios_ramcfg_index`; stock `_nv000237rm` | public layout |
| Memory Clock Table ('P'+0x04) | 0x10, 0x11: base entries (min / max MHz), strap entries (tweak index) | stock `_nv013080rm` to `_nv013082rm`; NVIDIA document; nouveau rammap | read; public layout |
| Memory Tweak Table ('P'+0x08; 'P' v1 +0x04) | 0x10, 0x20: CONFIG0 to CONFIG5 fields, named bytes | stock `_nv000298rm`, `_nv013083rm`; NVIDIA document; nouveau timing | read; public layout |
| Training, training-pattern and partition tables ('M' v2 +5, +9, +0x0d) | 0x10; pattern data and partition entries as hashes | nouveau M0205 / M0209; envytools | public layout |
| Memory configurations | one row per strap index; `profile --strap N` | nouveau and stock `_nv000237rm` rules; signature | public layout; inference |
| Kepler: R470 readers found by format strings | see "Kepler" below | static comparison of 470.256.02 with 580.178.04 | comparison |
| Kepler: P-state 4.0 | 0x40: clock list selector, presence mask; list 3 entry 3 = MCLK | R470 `_nv000215rm`, `_nv009421rm` | reader |
| Kepler: Virtual P-state 1.0 | 0x10: R470 bounds, slots and rows; used when the nvdriver rule refuses the table | R470 `_nv000226rm` | reader |
| Power Sensors 0x1X (all generations) | INA219 / INA209 shunt and config, ADS1112 value | R470 `_nv009417rm`; nouveau `iccsense.c` | reader; public layout |
| Kepler: Power Sensors 0x2X | class above 3 rejects the table; INA3221 words +13 to +19 raw | R470 `_nv009418rm` | reader |
| Power Policy 0x1X (all generations) | entries min / avg / peak; no TGP index | R470 `_nv000212rm` (reads nothing); envytools POWER BUDGET | reader; public layout |
| Kepler: Voltage Device Table 0x50 modes | mode 1 (GPIO VID), mode 0 entry valid bit, mode 2 arithmetic | R470 `_nv000210rm` | reader |
| Kepler: thermal coolers ('P'+0x18) | 0x10: entries, the entry the cooler code uses | R470 `_nv000178rm`; envytools names | reader; public layout |
| DCB GPIO Assignment Table | 0x40, 0x41; 2-byte 3.x entries by the public layout; hotplug pins | stock `_nv059910rm`, master `DcbGpioEntry`; DCB 4.x specification; envytools | merged; public layout |
| Thermal Device ('P'+0x14) | 0x1X; 0x2X positional | stock `_nv000264rm`, `_nv013051rm`, `_nv013052rm` | read |
| Thermal Channel ('P'+0x48) | 0x1X with channel type, location and the primary channels; 0x2X positional | stock `_nv000263rm` | read |
| Thermal Adjustment ('P'+0x4c) | 0x1X | stock `_nv000261rm` | read |
| Thermal Policy ('P'+0x50) | 0x10: limits, the thresholds and steps of the control loop, and what each policy changes ([docs/thermal-fan.md](docs/thermal-fan.md)) | stock `_nv000267rm`, `_nv013046rm` | read |
| Thermal Monitor ('P'+0x94) | 0x1X | stock `_nv000265rm` | read |
| Voltage Policy ('P'+0x70) | 0x1X, 0x2X | stock `_nv000276rm` | read |
| Power Topology ('P'+0x3c) | 0x1X, 0x2X: supply or rail of each channel, how it is measured, and what it is the sum of | stock `_nv000257rm`, `_nv013044rm`, `_nv013045rm` | read |
| Power Leakage ('P'+0x40) | 0x1X, 0x2X | stock `_nv000253rm` | read |
| DCB 4.3 header | 0x43 (32-bit pointers); fields of 0x40 to 0x42 headers | stock `_nv000066rm`, master `rom_dcb::parse_header` | merged |
| Board cross-reference (`board_xref`) | per DCB output: connector, CCB port, hotplug lines and their GPIO pins | the DCB, connector and GPIO rows above; DCB 4.x specification (hotplug lines) | merged; public layout |
| Init-script framing | stock-framed opcode stream; static privileged-register operands available separately | stock `_nv013017rm`, `_nv013060rm`; generated operand meanings from `devinit.xml` | read; public layout |

Not decoded (the reason is in `decode.NOT_DECODED` and in every profile):

- memory-table fields that no source names, and the board's strap (a hardware value, not in the file; see
  `profile --strap N`);
- Voltage Device 5.0 entries and non-PWM modes (#1416 reads the header only);
- the number formats of VFE output ranges, coefficients, criteria and fuse scales (stock copies the dwords raw);
- Clock Programming: the FLL dwords, and which of the two stock 0x10 readers runs;
- the deep idle table ('P' +0x88; stock has no reader), the idle sequence table ('P' +0x90) and the clock table 'C' +0x1c;
- P-state 5.0 base byte +1 and header +6; vP-state 2.x clock bits 14..27 and 28..31; vP-state 0x21;
- Boost and CSTEP on Pascal and later, and versions other than 0x11 / 0x10;
- Power Policy 0x4X;
- Voltage Device Table 0x50 mode 1 GPIO pins (entry bytes 0, 1);
- Power Sensors 0x20: bytes that no source names are in `unknown`;
- BIT 'M' version 3;
- the contents of an InfoROM (JFFS objects);
- Thermal Device 0x2X and Thermal Channel 0x2X (positional only), Thermal Policy 0x20 / 0x30;
- init-script operands beyond the static privileged-register view, the boot-script segment ('I' +0x18), macros,
  and condition-table rows beyond the highest id referenced in stock-framed scripts;
- DCB 4.3 sub-tables (read with the 4.x layouts; no image with DCB 4.3 is known).

## Kepler

Kepler images (GK104, GK106, GK107, GK110 / GK110B, GK208 / GK208B, GK210 by the catalogue; PMC_BOOT_42
architecture 0x0e / 0x0f / 0x10 from the R470 chip table in nvdriver #1238) have the same BIT token set as
Maxwell, and most tables behind 'P' have the same versions. The stock reference for Kepler is NVIDIA's R470
(470.256.02), not R580. The evidence keys are `r470-*`, with the layer "stock-derived (R470)":

- 0.4.0 found R470 readers by their format strings and compared them with the R580 reader that the decoder
  follows (status `comparison`).
- 0.5.0 found the other readers from the R470 BIT parser: it stores each BIT 'P' dword, one getter returns each
  pointer, and the callers of the getters are the table readers (status `reader`). See docs/kepler.md.

A Kepler section whose R470 reader was not found or not compared carries `r470_note`.

| Table ('P' offset) | Kepler | Maxwell1 | Maxwell2 | R470 reader |
|---|---|---|---|---|
| 'P' token size | 68, 72, 80, 84, 88, 100, 104 | 104 | 104 | |
| 'C' / 'p' tokens | C1 14 or 16 bytes; p1 | C1 16; p2 | C1 16; p2 | not compared |
| P-state (+0x00) | 0x40, header 29 / 30, base entry 21 / 25 / 26 | 0x40, header 33, base 32 | 0x40, header 35 | `_nv000215rm` / `_nv009421rm` (reader): clock list 3 on every Kepler image, entry 3 = MCLK, as envytools. `p0_memory_clock_mhz` is not given on GK210, which envytools does not know; `pstate.r470` names its MCLK entry |
| Voltage Device Table (+0x0c) | 0x50, header 26 / 27 / 29; mode 2 GPIO from the header (169), 3 PWM (42), 0 GPIO entries (39), 1 GPIO VID (2) | 0x50 PWM | 0x50 PWM or mode 2 | `_nv000210rm`: same formats, same mode field (comparison); mode handlers (reader) |
| Thermal (+0x10) | 0x24 | 0x24 | 0x24 | `_nv039875rm` = `_nv059504rm` |
| Thermal coolers (+0x18) | 0x10 (entry 16 or 20 bytes) | absent | absent | `_nv000178rm` (reader) |
| Voltage map (+0x20) | 0x20, header 10 / 12 / 13, entry 34 / 38 | 0x20, header 13 | 0x20, header 15 | `_nv000229rm` = `_nv000274rm` |
| Power Sensors (+0x28) | 0x20, header 4, entry 13 / 17 / 21 (198); 0x10 (header 5, entry 19) on 42 early GK107 | 0x20, header 8 | 0x20, header 8 | 0x2X `_nv009418rm`, 0x1X `_nv009417rm` (reader) |
| Power Policy (+0x2c) | 0x20, header 31 or 13 (198); 0x10 (header 29, no entries) on 42 early GK107 | 0x20 / 0x30 | 0x30 | 0x2X `_nv009415rm`: same formats and bounds (comparison); 0x1X: `_nv000212rm` reads nothing (reader) |
| Boost (+0x30) / CSTEP (+0x34) | 0x11 / 0x10 (CSTEP header 6 or 7) | same | same | `_nv000203rm` / `_nv000207rm` = R580 |
| Virtual P-state (+0x38) | 0x10, header 0x10 (1) or 0x12..0x17; 25 early GK107 tables fail the nvdriver rule and are decoded by the R470 rule | 0x10, 0x17 | 0x10, 0x17 or 0x18 | `_nv000226rm` (reader) |
| PERF TEST SPEC (+0x44) | 0x10, header 13 or 14 | header 14 | header 14 | `_nv000206rm` = `_nv000248rm` |
| Memory ('M', 'P'+0x04, +0x08) | decoded (252) | decoded | decoded | information, clock and tweak readers match R580 by format strings (comparison) |
| Board tables (+0x14, +0x3c, +0x40, +0x48, +0x4c, +0x50) | thermal device, channel, adjustment (49); thermal policy (209); power topology (198); power leakage (198, of which 19 refused) | all | all | not compared (`r470_note`) |
| DCB / CCB | 4.0 / 4.0 | 4.0 / 4.0 | 4.1 / 4.1 | not compared |

Counts in brackets are of Kepler legacy images at 0.5.0. Corpus: 252 Kepler legacy images (GK104 92, GK106 45,
GK107 51, GK110 42, GK180 1, GK208 19, GK210 2). Some OEM carves hold only an EFI or continuation image and have no
legacy image. One file with a GK110 (GTX 780) device id carries a G92 build: a 'P' version 1 token with P-state
0x35 (flagged by `structure_note`). It is the relabelled image of "Corpus counts" and is not in the 252.

R580 refuses the leakage type 4 entries of 19 Kepler images (GK106 14, GK107 5), so those tables are refused.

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
| stock-derived | layout rules derived from a driver binary (R580, 580.178.04); cited, not included |
| stock-derived (R470) | the same for Kepler, from NVIDIA's R470 driver (470.256.02) |
| `inference` | our conclusion (family from the PCI id, units of the power limits, the InfoROM translation) |
| `source-named` | a name taken from driver source code (nvdriver), not observed in the file or on hardware |
| envytools | what `nvbios` printed (record the envytools revision with the run) |

Each evidence key also has a status. These are all the status values in `vbioslab/evidence.py`:

| Status | Used with | Meaning |
|---|---|---|
| `merged` | stock-derived, public layout, observed | the rule (or the code that reads the value) is in nvdriver master |
| `pending` | stock-derived, observed, inference | the rule is in an open nvdriver pull request or a research record posted on one; it can still change |
| `read` | stock-derived | the stock function was read (read-only, statically) for vbios-lab 0.5.0; there is no nvdriver record yet. The citation names the function, and the topic file in docs/ is the record |
| `comparison` | stock-derived (R470) | the R470 reader was found by its format strings and compared with the cited R580 reader |
| `reader` | stock-derived (R470) | the R470 reader was found from the R470 BIT parser and read for 0.5.0; it was not compared with an R580 reader |
| `contested` | inference | the sources disagree; the output reports both readings and vbios-lab does not choose |
| `n/a` | public layout, inference | no nvdriver status applies |

The `evidence.py` docstring defines the same words. A public name is not a statement about what any driver does
with the table. See docs/layers.md for every key.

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
equals the subsystem dword of the IFR header (file offset 0x0c) in every corpus file that has both (312 of 312
files at 0.5.0), and the listed board vendor except on boards that carry NVIDIA's reference id. Maxwell images with a 0x14-byte NPDE hold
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

0.5.0 keeps schema 2. Re-run `inventory` to get the new fields; `--update` does not reuse records of another tool
version. Changes:

- New decoded sections: `clock_programming`, `memory`, `gpio`, `board_xref`, `init_scripts`, `thermal_device`,
  `thermal_channel`, `thermal_adjustment`, `thermal_policy`, `thermal_monitor`, `voltage_policy`,
  `power_topology`, `power_leakage`, and on Kepler images `thermal_cooler`.
- New fields inside sections: `clock_domains.stock`, `pstate.stock`, `virtual_pstate.stock` (with `byte6_vs_byte8` on 2.0);
  on Kepler `pstate.r470`, `virtual_pstate.r470`, `voltage.r470`, `r470_rejects`; `display.header.fields`.
- The BIT 'P' version 2 pointers +0x14, +0x3c, +0x40, +0x48, +0x4c, +0x50, +0x70 and +0x94 move from
  `bit.P.public_pointers` to named fields of `bit.P.fields` (`thermal_device_table_ptr`, ...).
- The VFE table ('P'+0x20, 0x30 to 0x3f) in `voltage_map` follows the stock reader (evidence `vfe3x`, was `vfe30`).
- Power Sensors 0x1X and Power Policy 0x1X are decoded (they were `unsupported`). On Kepler, Virtual P-state 1.0
  tables that the nvdriver rule refuses are decoded by the R470 rule, and Voltage Device Table mode 1 is decoded.
  Sections with an R470 reader lose `r470_note`.
- `coverage` counts the new sections.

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
display (decoded): 3 of 78 fields differ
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
$ mkdir -p /tmp/x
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
1cfa4dea7365fb3538f941008ae99bc6208ef462baf73b946a052e58952a792f	/tmp/x/a-copy.rom	identity_conflict=false
1 images
$ python3 -m vbioslab select /tmp/inv.json generation=Pascal 'foc_base_minus_delta_khz>=2800000' 'power_monitors~INA3221'
fc31689f767858aa7d030a8103fd839790b99d49e9cb54245d83b1da9986bbc6	/tmp/x/b.rom	identity_conflict=false
1 images
```

## What is not here

No firmware image, no table dump, no driver binary. `.gitignore` refuses the usual image and archive
extensions and inventory files. The tests use synthetic images whose values are all invented
(`vbioslab/synth.py`). `results/` holds hashes, sizes and identifiers only.

## Falcon instructions: what is tested

`vbioslab.falcon_exec` runs the Falcon instructions that `falcon-call` and `memseq run` need. This section says how far to
trust it. No instruction is compared with a card here: these are tests against documents and against stock's own code.

**Tested on the bytes.** `tests/test_falcon_immediates.py` decodes the instruction bytes itself, applies the operation of
envytools `docs/hw/falcon`, and compares registers, all flags, `$sp`, the program counter, special registers and each memory or
port access. It never uses the text of envydis for the expected value. Values are edge values (0, 1, the sign bits and limits of 8,
16 and 32 bits) and random ones; operand registers may be the same register. It runs for `fuc3`, `fuc4`, `fuc5` and `fuc6` where
the form exists. Sized instructions are tested for 8, 16 and 32 bits.

| instruction | tested operands |
|---|---|
| `adc` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |
| `add` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R`; `sp,I16`; `sp,I8`; `sp,R` |
| `and` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |
| `bclr` | `$flags bit`; `R,I8`; `R,R` |
| `bra` | `$r`; `R,I16 e/ne`; `R,I8 e/ne`; `condition, I16`; `condition, I8` |
| `bset` | `$flags bit`; `R,I8`; `R,R` |
| `btgl` | `$flags bit`; `R,I8`; `R,R` |
| `call` | `$r`; `I16` |
| `clear` | `R` |
| `cmp` | `R,I16`; `R,I8`; `R,R` |
| `cmps` | `R,I16`; `R,I8`; `R,R` |
| `cmpu` | `R,I16`; `R,I8`; `R,R` |
| `div` | `R,R,I16`; `R,R,I8`; `R,R,R` |
| `extr` | `R,R,I16`; `R,R,I8` |
| `extrs` | `R,R,I16`; `R,R,I8` |
| `hswap` | `R`; `R,R` |
| `ins` | `R,R,I16`; `R,R,I8` |
| `iord` | `I[R+I8]`; `I[R+R]` |
| `iords` | `I[R+I8]`; `I[R+R]` |
| `iowr` | `I[R+I8]`; `I[R]` |
| `iowrs` | `I[R+I8]`; `I[R]` |
| `lbra` | `I24` |
| `lcall` | `I24` |
| `ld` | `D[R+I8]`; `D[R+R]`; `D[R]`; `D[sp+I8]`; `D[sp+R]` |
| `mod` | `R,R,I16`; `R,R,I8`; `R,R,R` |
| `mov` | `$special,R`; `R,$special`; `R,I16`; `R,I24`; `R,I32`; `R,I8`; `R,R` |
| `mpop` | `R` |
| `mpopadd` | `I16`; `I8` |
| `mpopaddret` | `I16`; `I8` |
| `mpopret` | `R` |
| `mpush` | `R` |
| `muls` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |
| `mulu` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |
| `neg` | `R`; `R,R` |
| `not` | `R`; `R,R` |
| `or` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |
| `pop` | `R` |
| `push` | `R` |
| `ret` | none |
| `sar` | `R,I8`; `R,R`; `R,R,I8`; `R,R,R` |
| `sbb` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |
| `setf` | `R` |
| `sethi` | `R,I16`; `R,I8` |
| `sext` | `R,I8`; `R,R`; `R,R,I8`; `R,R,R` |
| `shl` | `R,I8`; `R,R`; `R,R,I8`; `R,R,R` |
| `shlc` | `R,I8`; `R,R`; `R,R,I8`; `R,R,R` |
| `shr` | `R,I8`; `R,R`; `R,R,I8`; `R,R,R` |
| `shrc` | `R,I8`; `R,R`; `R,R,I8`; `R,R,R` |
| `st` | `D[R+I8]`; `D[R+R]`; `D[R]`; `D[sp+I8]`; `D[sp+R]` |
| `sub` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |
| `xbit` | `R,$flags bit`; `R,R,I8`; `R,R,R` |
| `xor` | `R,I16`; `R,I8`; `R,R`; `R,R,I16`; `R,R,I8`; `R,R,R` |

`I8` to `I32` are immediates, `R` a register, `$flags bit` one named bit. For the forms that only `fuc5` and later have, the
documents give the operation but not the encoding; there the field positions come from envydis.

**Tested with rows written by hand, not on the bytes** (`tests/test_falcon_exec.py`): `xcld`, `xcwait`, `itlb`, `ptlb`, `vtlb`,
`sleep` on a flag that is clear. `xdwait` does nothing. `xdld` and `xdst` stop.

**Order of `mpush`.** The documents do not name `mpush` and `mpop`. That `$r0` is at the highest address comes from stock's PMU
firmware, which builds the first frame of a task by hand (`test_order_of_mpush`).

**Refused, because nothing we have gives the answer:**

- `bra b16/b32 R,I8 e/ne` with an immediate of 0x80 or more, and `bra b32 R,I16 e/ne` with one of 0x8000 or more: no
  document says how the immediate is extended. Stock's compiler never uses the 8-bit form for such a value in a 16-bit or
  32-bit compare, so the hardware may sign-extend it.
- `bra b8 R,I16 e/ne`: a form without a clear meaning.

**Refused, although a document gives a result:**

- Memory accesses that are not aligned (`data.rst`).
- `extr` and `extrs` with a bit field that leaves the register, and `extr`, `extrs` and `ins` with an immediate that has
  bits above bit 9 (`arith.rst`).

**Not tested, because nothing we have gives the answer:** time, interrupts, the scheduler and anything a port does by
itself.

**Refused.** The run stops with a reason at: `iret`, `exit`, `xdfence`, `trap`, `setp bit,R`, `setp R,R`, `bset/bclr/btgl $flags,R`, `xbit R,$flags,R`, `xbit R,$flags ie/is/ta`, `extr R,R,R`, `extrs R,R,R`, `mov R,$pc`, `mov R,$tstatus`, `cimov` (and the other crypt forms), `fa/7`, `fe/5`, `f9/3`.

## Support and limits

- Tested on Kepler (GK104 to GK210), Maxwell (GM107, GM108, GM200, GM204, GM206), Pascal (GP100 to GP108) and
  Volta (GV100) images and read without errors on G70 to Fermi and one Turing image. Decoders return
  `unsupported` for versions they do not know (G9x P-state 0x35, Power Policy 0x4X, BIT 'M' version 3, ...).
- Chip names are inferred from PCI device ids through an explicit catalogue (`vbioslab/catalogue.py`: the device
  rows of pci.ids 2025.06.09 for Kepler to Turing and the older ids of our corpus; nvdriver's chip profiles for
  the generation names). An id that is not in the catalogue is `unknown`; no numeric range is used. The decode
  does not use the BIOS version string or the BIT 'i' version bytes to find structures, so community-edited
  images still decode.
- Board subsystem ids: see "Subsystem". Eight legacy images of our corpus have none (Kepler 3, Pascal 2,
  Tesla 2, Curie 1).
- Truncated and malformed files become records (incomplete chain, `truncated` or `refused` sections, or an
  `error` field); they are not dropped. No read goes past the end of the file.
- P-state 4.0 entries carry `pcie_speed_gt_s` and `clock_frequencies_mhz` (evidence `perf40`): public-layout
  readings of the table, not the board's link capability or running clocks. They are null in unused (id 0xff)
  entries. An inventory built before these keys existed lacks them; rebuild it.
- The memory clock of P-state 4.0 domain 3 is given for GM10x (merged), GM20x (pending) and Kepler (below) only.
  P-state 5.0
  clocks are named through the Clocks table (clocksHAL); without a decoded Clocks table they stay unnamed.
- P-state 5.0 max and vP-state 2.x clocks follow nvdriver (bits 14..27 and 0..13); envytools reads other bits
  (the third u16, and u16 at +3 of a 10-byte slot) and gets other values. Both are reported in the cross-check
  note, not mixed.
- Factory OC: the #1451 reading is pending and has no stock derivation. At 0.3.0, section 2 [0] minus
  section 1 [0] equalled the reference base clock of the board's device id within 1 MHz in 177 of 181 images
  (GPC2 MHz: 1080 Ti 2960, 1080 / 1070 Ti 3214, 1070 / 1060 3011, 1050 2707, 1050 Ti 2581, GT 1030 2455),
  which supports reading section 1 [0] as the GPC delta.
- Voltage Device Table 5.0: #1416 accepts PWM mode 3 only. Modes 2 (GPIO VID, levels from the header) and 0
  (GPIO VID, one entry per VID) are decoded by the envytools layout and keep `nvdriver_1416` = refused. Mode 1
  (GPIO VID) is decoded by the R470 reading on Kepler images and refused on other generations.
- Kepler: the memory clock of P-state 4.0 entry 3 follows envytools, and the R470 reader confirms entry 3 as MCLK
  on every Kepler image. `p0_memory_clock_mhz` is not given for GK210; `pstate.r470` names its MCLK entry. See
  "Kepler" for which rules are checked against R470.
- Power Sensors 0x1X and Power Policy 0x1X follow R470 (a Kepler-and-later driver) and the public layout. On Fermi
  images no Fermi driver was read. On two GF110 images R470 would skip INA219 rails that envytools and nouveau use
  (docs/kepler.md).
- Power Sensors: on 67 Kepler legacy images a shunt word of an I2C sensor has bit 14 set (e.g. 0x400a). nouveau reads
  that bit as "channel disabled" (per #1419); that is not established, so the value stays raw and is flagged as
  above 100 mOhm.
- `vid_pwm_uv` (power.py) is the #1416 arithmetic on caller-supplied PWM period and duty; nothing reads a
  register.
- `inferred.structure_note` marks an image whose P-state version differs from that of its catalogue generation.
  `identity_conflict` flags two contradictions that this corpus evidences, and nothing else: a Pascal PCI id on an
  image with a P-state 0x40 table and a BIT 'P' v2 token of size 0x30 or 0x44 (Pascal images carry P-state 0x50; seven
  images, GP106 and GP107 ids), and a Kepler PCI id on an image with a P-state 0x35 table and a BIT 'P' v1 token of
  size 0x19 (one image, a GK110 id). Both need a checksum-valid BIT directory and a complete 0xf000-byte code-type-0
  image at offset zero. The corpus holds 19 other Pascal-id images of that outer shape (16 with BIT 'P' size 0x9c,
  3 with 0xc4); they carry the Pascal table and are not flagged. It is not a classifier: no other generation or
  layout is examined, and the absence of the flag does not say an image is genuine. The PCI-id identity remains
  visible as the claim; the conflict is reported separately. Census, coverage, population, NVRS difference and
  firmware census exclude flagged images by default and report how to include them. BIOS version numbering is
  supporting observation only. See docs/identity-conflict.md.
- Power limits are in mW, or in mA where `limit_unit` says so. The units are an inference: stock applies no scaling. An index of 0xff means no TGP policy.
- The voltage-map evaluation is the stock arithmetic (#1444) on caller-supplied speedo, fuse version and
  temperature. It infers none of them, selects no entry for any clock, and is not a physical limit.
- The InfoROM location is image-relative and file offset; the driver's translation into the PROM window is not
  derived (the 4 KiB alignment and the JFFS check are observations).
- DCB, CCB, connectors and the GPIO table are decoded natively. Init scripts are framed natively without execution;
  `initregs` adds static privileged-register operands and condition-table rows. The boot-script segment,
  macros and condition-table tail are not walked; 0xb6 stops script framing. The DCB I2C devices table is
  read only for the power monitor of a Power Sensors entry. I2C devices and GPIO tags otherwise come through the
  envytools command.
- Board tables (thermal, voltage policy, power topology and leakage): positions only; no physical units or type
  names are derived. On Kepler their rules are R580's (`r470_note`).
- Memory: the board's strap or row is not in the file; `--strap` and `--row` are the user's values. Tweak values have
  no units (docs/memory.md).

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

The studies use Fermi to Volta legacy images (study 2: Kepler to Volta). In our corpus at 0.5.0 that is 1,012
legacy images (see "Corpus counts"). `--study N` writes one study; `--study all` (the default) writes all five.

**Versions.** The published tables of #1530 to #1534 were made with v0.4.0. To reproduce #1530 to #1533 exactly,
use v0.4.0: make the inventory with v0.4.0. v0.4.0 has no `population --out`, but the command reads any schema 2
inventory. #1534 and the corrected Volta values of #1531 are reproduced by this command from the first commit of
0.5.0 (1412742). The new Kepler decoders of 0.5.0 change some Kepler counts: for example, Power Sensors and Power
Policy 0x1X are decoded, and 25 GK107 Virtual P-state 1.0 tables are decoded by the R470 rule.

## Sharing results

`inventory` and `profile` output holds local paths, file hashes and offsets. The whole-file hash of a real board
dump can be unique to one board. Do not post raw output, ROM files or dumps. Post decoded values, PCI IDs and the
VBIOS version. The `population --out` tables name images only by a legacy-image hash prefix.

## Tests

`python3 -m unittest discover -s tests`

## Thanks

- [apollo-mg](https://github.com/apollo-mg/) read the registers of two Tesla P100 cards at several clocks for this project ([measurements](https://github.com/apollo-mg/Project-Apollo/blob/main/data/receipts/nvdriver-p100/RESULT_P100_POINTS.md)). They showed an error in the
  power counter, which 0.17.1 corrects, and they confirm the P100 rules for voltage, fabric clocks and memory on real cards.
- [erSitzt](https://github.com/erSitzt) ran the memory switch calculator of nvdriver with the VBIOS of a Tesla M10. That test led to most of the GM107 corrections of 0.19.0.
- [SAFry76](https://github.com/SAFry76) compared that calculator with a recording of a real Tesla M10.
- The authors of nvdriver, envytools and nouveau, and all who published traces and VBIOS images.

## Licence

MIT for the code in this repository. envytools is a separate MIT project and is not included.
