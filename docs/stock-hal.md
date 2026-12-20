# Stock HAL bindings

The `stock_hal` MCP tool executes selected 580.178.04 binders in Unicorn and returns the functions installed in each eight-byte object slot, grouped by chip tag. It also reports non-pointer bytes written by the binder. An answer is direct stock evidence (`[D]`) only when every binder ran on a verified call form; on an unverified or inferred form it is `[I]` (see [Labels](#labels)). Unknown external functions return zero and the runner's memory helpers are implemented in Python.

Configure these paths with environment variables or `~/.config/vbios-lab/config.json`:

```json
{
  "stock_object": "/path/to/nv-kernel.o_binary",
  "unicorn_python": "/path/to/unicorn-venv/bin/python3",
  "nvdriver": "/path/to/nvdriver"
}
```

The server uses the configured Unicorn Python with `-I`; `nvdriver/tools/_pf_hal_channel_elf.py` loads and relocates the stock ELF object. Results cache at `~/.cache/vbios-lab/stockhal/`. An entry is keyed by the binder list, the form of each binder, the stock object SHA-256, the SHA-256 of `binder_forms.json` and a cache format version, and the entry records the same facts. A cache written by an earlier version, or under a different data file, is never read, so a stored result is not shown with provenance it was not produced with. `VBIOSLAB_STOCKHAL_CACHE` can select another cache directory for tests or isolated runs.

### Rechecking 0.7.0 results

Rerun a 0.7.0 query if it used a caller-supplied or discovered form that may differ from the recorded form, applied a binder to an object of another class, needed a sequence the old interface could not express, or may have returned a cached result. Under 0.8.0 compare the answer: `form_status: verified` with an unchanged answer confirms it; a form refusal names the recorded form and call site. With the correct class, a verified binder whose recorded form was its only completing form is unaffected by the form correction, as established by the binder call-form audit. The 0.7.0 cache format is not read.

## Binder call forms

A stock binder is a function that sets an object's per-chip function pointers or properties. The binders do not share one argument order, and a binder called in the wrong order, or the binder of another class called on the object, still runs and completes. It leaves other values, often zeros. So the call forms of selected binders are recorded as data, with where each verified form was read from, in `vbioslab/binder_forms.json`.

The forms are `obj_gpu` = `(object, GpuHalspecOwner)`, `obj_rm_gpu` = `(object, RmHalspecOwner, GpuHalspecOwner)` and `obj_gpu_rm` = `(object, GpuHalspecOwner, RmHalspecOwner)`. A row has the binder, its class, the form, and `status`:

- `verified`: `provenance` gives the create function and call site (address and offset) where the arguments were read, the register each argument came from, the SHA-256 of the stock object it was read on, and who verified it and when.
- `unverified`: the form is recorded but its call site was not read (for example the forms `discover_seed` chose for MemorySystem). The row says why.

### The data file

`vbioslab/binder_forms.json` is `{"schema": 1, "note": ..., "rows": [...]}`. A row has `binder`, `classes` (a list of
class names, or `null` when the class is not recorded), `role` (`hal` or `property`), `form`, `status`
(`verified` or `unverified`) and, for a verified row, `provenance` with `create_function`,
`create_function_address`, `call_site`, `call_site_offset`, `call_kind`, `argument_sources` (the register each
argument came from), `checked_on_object_sha256`, `verified_by`, `verified_on` and `method`; for an unverified row,
`reason`. The file is validated when it is loaded: a wrong type, an unknown form, status or role, a duplicate
binder, a verified row without complete provenance or without its class, an unverified row without a reason,
or a provenance hash that is not a SHA-256 stops the load with the row named. The provenance is derived facts
(function names, addresses, registers); it holds no code.

`stock_hal` uses the recorded form and says how sure it is in every answer:

| `form_status` | Meaning |
|---|---|
| `verified` | every binder ran on a verified form; `form_basis` names the call sites |
| `unverified` | a recorded but unverified form, or a form the caller named for a binder with no row; `form_warning` is set |
| `inferred` | at least one binder had no recorded form and discovery picked one by chip variation (slot and written property bytes). This is a heuristic, not a reading of the stock code |

One resolver (`stockhal.plan`) applies the same rules on every path: the library, the command line, the MCP tool, and class names, seed names, single binders and sequences alike. A binder with a verified row runs on that form, and a `form` that differs is refused, even when the binder is reached through a class name (`Pmu` with `_nv006035rm` verified as `obj_gpu` refuses `obj_rm_gpu`). Any other binder runs on the `form` the caller names, else on its recorded unverified form, else (class names only) on the form discovery picks while the verified binders stay fixed; a binder with none of these is refused. `on_class` names the class of the object the caller means to bind; a binder whose class is recorded (its row, else the NVOC `hal_binders` lists) for another class is refused, for example Perf's `_nv005850rm` on a Therm object. When a class cannot be checked the answer says so in `class_check`. `binder` can be a comma-separated list that runs in order on one object, each on its own form, for example `_nv006048rm,_nv005859rm` for Therm; binders of different classes cannot share an object.

Which answers carry what: the default answer, `slot`, `diff` and `fields` answers carry `form`, `form_status`, `form_basis`, `classes` (and `forms`, `class_check`, `form_warning` when they apply). A `function` answer is built from cached runs and has no single form: each binding names the `form` it was run on and its `form_status`, and the top-level `form_status` is `mixed`.

### Labels

Each label has one meaning in `stock_hal` (default, `slot`, `diff`, `fields` and `function` answers), `stock_gpu_hal_slot`, `stock_gpu_children` and `stock_callsites function=`:

| Label | Meaning |
|---|---|
| `executed` / `not_executed` | whether the run for one chip completed in Unicorn; a `not_executed` chip has no bindings, so it is never "no difference" or "all different" |
| `form_status` | how the call form (argument order) was chosen: `verified`, `unverified` or `inferred` (table above). It never describes which chips or objects were covered |
| `evidence_status` | coverage of the answer: `found`, `not_found` (searched completely; `scope`), `not_available` (no chip executed; `not_executed` gives why) or `partial` (`not_executed` or `coverage` says what is missing) |
| `[D]` | the bindings or bytes came from executing stock binders whose call forms are all verified |
| `[I]` | the execution used at least one unverified or inferred call form; a wrong form can complete and leave other values |

`stock_gpu_hal_slot` and `stock_gpu_children` run the GPU binder `_nv005978rm`, whose row is `unverified`, so they carry `form_status: unverified` and `[I]`, the same as `stock_hal binder=_nv005978rm`. Before 0.9.1 they said `[D]`.

### Function answers and chip coverage

A `function` answer reads completed cached runs only. It searches the seeded objects and every NVOC class with `hal_binders`, and reports which requested chips have a run: `coverage` gives `objects_searched`, `objects_complete`, and the incomplete objects grouped as `partial` (object -> requested tags with no run), `uncached` (no run on any requested tag), `needs_discovery` (no call form chosen yet) and `not_runnable` (object -> the resolver's refusal); a binding whose object misses chips carries `not_run_tags`. When anything is missing `evidence_status` is `partial`: the function may be bound on a chip or object that has no run. `run_missing: true` runs the missing objects and chips first (one process per object; measured about 2 s per object for 12 chips, about 6 s when the form must be discovered; results are cached) and reports each run in `runs`. Before 0.9.1 an object with a run on one chip was counted as cached and the answer listed only that chip.

A `diff` is refused when either chip was not executed.

`python3 vbioslab/stockhal.py x --audit-discovery` (with the configured Unicorn Python) runs the discovery heuristic (the same scoring, without requiring function pointers) on each verified binder and compares its pick with the recorded form. Forms `obj_gpu` and `obj_gpu_rm` are the same call for a two-argument binder, so they tie and discovery takes the first.

Seeded objects are `ClockManager`, `OBJVOLT`, `Pmgr`, `OBJGPIO` and `Pmu` (all verified rows), and `MemorySystem`, `KernelMemorySystem`, `MemoryManager`, `OBJFBFLCN` and `GPU` (recorded forms, `unverified`). Every binder with a row (also Therm and Perf) can be queried directly by name. The data file holds 12 verified and 9 unverified rows. ClockManager invokes `_nv005865rm`, `_nv005866rm` and `_nv005867rm` in order on the same object. The verified rows, read from the create-function call sites in Ghidra:

| Binder | Class | Call form | Create function and call site |
|---|---|---|---|
| `_nv005865rm`, `_nv005866rm`, `_nv005867rm` | ClockManager | `(object, GpuHalspecOwner)` | `_nv005674rm` at `06cb2738`, `06cb2740`, tail jump at `06cb274e` |
| `_nv005847rm` | OBJVOLT | `(object, RmHalspecOwner, GpuHalspecOwner)` | `_nv006703rm` at `06df4df2` |
| `_nv006021rm` | OBJVOLT | `(object, GpuHalspecOwner)` | `_nv006703rm` at `06df4d67` |
| `_nv005741rm` | Pmgr | `(object, RmHalspecOwner, GpuHalspecOwner)` | `_nv006722rm` at `06deb7c9` |
| `_nv005721rm` | OBJGPIO | `(object, RmHalspecOwner, GpuHalspecOwner)` | `_nv006646rm` at `06df7c99` |
| `_nv006035rm` | Pmu | `(object, GpuHalspecOwner)` | `_nv005743rm`, tail jump at `06dfbb2f` |
| `_nv006048rm` | Therm | `(object, GpuHalspecOwner)` | `_nv006791rm` at `06e184d7` |
| `_nv005859rm` | Therm (property binder) | `(object, RmHalspecOwner, GpuHalspecOwner)` | `_nv006791rm` at `06e18562` |
| `_nv006027rm` | Perf | `(object, GpuHalspecOwner)` | `_nv006712rm` at `06ddd1dc` |
| `_nv005850rm` | Perf (property binder) | `(object, GpuHalspecOwner, RmHalspecOwner)` | `_nv003391rm` at `06ddd069` (reversed order) |

The two owner descriptors are anonymous in the stock object (`0x05ec6fc0` and `0x05ec7040`). Every create function looks both up the same way. The 2-argument HAL binders take the first (`0x05ec6fc0`), so it is the GPU owner; the other is the RM owner. Ghidra's decompile of some create functions omits the third argument at the call expression, so read the registers, not the decompile.

Examples:

```json
{"object":"ClockManager","tags":["GP104"],"slot":"0x418"}
{"function":"_nv020507rm"}
{"object":"ClockManager","diff":["GM204","GP104"]}
```

The first answer gives each requested tag's function at the slot; a slot the executed binders did not write is
`not_found` with `scope` (the binders and the executed tags searched): it means those binders did not write it, not
what the object holds there. In the default answer every per-tag slot table (`tags.<TAG>.slots`) is keyed by hex
offset (`"0x120"`) in numeric order, the notation of the `slots` list and of every other slot field (the 0.9.1 candidate
e0a0b21 used decimal string keys in string order). Tags come in requested order and each tag's record as
`slots`, `properties`, then other keys sorted, whether the run came from the bind cache or was just executed, so
the same answer has the same `result_sha256` either way (the candidate's order, and hash, depended on the cache). A `function` query scans cached runs of the seeded objects and NVOC classes and reports each `(object, slot, tags)` binding with its chip coverage. A `diff` query returns only slots whose functions differ, including a missing binding on one side. By default, slot tables cover all 12 supported tags: GM107, GM108, GM200, GM204, GM206, GP100, GP102, GP104, GP106, GP107, GP108 and GV100.

`regress/clockmanager-c-evaluator-slots.txt` holds the slot table of nvdriver's C evaluator for ClockManager (2,568 entries), an independent cross-check; the `stock-hal-clockmanager` regression case compares it with the executed binders. The committed test suite covers table and diff behavior without requiring local configuration; a real ClockManager test runs when all three paths are configured.
