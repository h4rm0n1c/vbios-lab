# Stock HAL bindings

The `stock_hal` MCP tool executes selected 580.178.04 binders in Unicorn and returns the functions installed in each eight-byte object slot, grouped by chip tag. It also reports non-pointer bytes written by the binder. This is direct execution evidence (`executed stock binder in Unicorn [D]`), with unknown external functions returning zero and the runner's memory helpers implemented in Python.

Configure these paths with environment variables or `~/.config/vbios-lab/config.json`:

```json
{
  "stock_object": "/path/to/nv-kernel.o_binary",
  "unicorn_python": "/path/to/unicorn-venv/bin/python3",
  "nvdriver": "/path/to/nvdriver"
}
```

The server uses the configured Unicorn Python with `-I`; `nvdriver/tools/_pf_hal_channel_elf.py` loads and relocates the stock ELF object. Results cache at `~/.cache/vbios-lab/stockhal/`, keyed by the binder, argument form and stock object SHA-256. `VBIOSLAB_STOCKHAL_CACHE` can select another cache directory for tests or isolated runs.

Seeded objects are `ClockManager`, `OBJVOLT`, `Pmgr`, `OBJGPIO` and `Pmu`; `_nv006021rm` and `_nv006048rm` are also available as direct binder queries. ClockManager invokes `_nv005865rm`, `_nv005866rm` and `_nv005867rm` in order on the same object. Binder argument forms were checked at their Ghidra create-function call sites:

| Object or binder | Call form | Ghidra call site |
|---|---|---|
| ClockManager binders | `(object, GpuHalspecOwner)` | `_nv005674rm` at `06cb2738`, `06cb2740`, tail-call sequence at `06cb274e` |
| OBJVOLT `_nv005847rm` | `(object, RmHalspecOwner, GpuHalspecOwner)` | `_nv006703rm` at `06df4df2` |
| Pmgr `_nv005741rm` | `(object, RmHalspecOwner, GpuHalspecOwner)` | `_nv006722rm` at `06deb7c9`; binder prototype and `_nv005726rm` argument order |
| OBJGPIO `_nv005721rm` | `(object, RmHalspecOwner, GpuHalspecOwner)` | `_nv006646rm` at `06df7c99`; binder prototype and `_nv005726rm` argument order |
| Pmu `_nv006035rm` | `(object, GpuHalspecOwner)` | `_nv005743rm` at `06dfbb2f` (tail call) |
| `_nv006021rm` | `(object, GpuHalspecOwner)` | `_nv006703rm` at `06df4d67` |
| `_nv006048rm` | `(object, GpuHalspecOwner)` | `_nv006791rm` at `06e184d7` |

Ghidra's decompile for the Pmgr and GPIO create functions omits the third argument at the call expression, while each binder decompiles with three parameters and passes `(param_3, param_2)` to `_nv005726rm`. The runner's create-path setup supplies the RM owner as the second argument and GPU owner as the third; that three-argument form executes successfully. ClockManager, Pmu and `_nv006021rm`/`_nv006048rm` use the explicit two-argument `(object, GPU owner)` form. OBJVOLT's create call explicitly passes three registers: object in RDI, RM owner in RSI, GPU owner in RDX.

Examples:

```json
{"object":"ClockManager","tags":["GP104"],"slot":"0x418"}
{"function":"_nv020507rm"}
{"object":"ClockManager","diff":["GM204","GP104"]}
```

The first answer gives each requested tag's function at the slot. A `function` query scans the seeded binders and reports each `(object, slot, tags)` binding. A `diff` query returns only slots whose functions differ, including a missing binding on one side. By default, slot tables cover all 12 supported tags: GM107, GM108, GM200, GM204, GM206, GP100, GP102, GP104, GP106, GP107, GP108 and GV100.

`/tmp/pascal-mclk-inputs/cm_slots.txt` is an independent C-evaluator cross-check for ClockManager. The committed test suite covers table and diff behavior without requiring local configuration; a real ClockManager test runs when all three paths are configured.
