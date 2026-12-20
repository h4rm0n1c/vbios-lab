# Stock NVOC construction and HAL queries

The inventory is `vbioslab/nvoc_classes.json`: one row per class with `id`, `name`, `gpu_offset` (the child's byte
offset in OBJGPU), `descriptor` and `descriptor_size`, `constructor`, `parent` and `parent2`, `stage` (stage
wrapper and body functions), `gv100_instances` and `hal_binders`. Rows were read from the stock object; `[D]`.

`python3 -m vbioslab nvoc class 0x824313` returns the generated GPU-child
inventory row: class name, `NVOC_CLASS_DEF` symbol and size, object constructor,
parent-class descriptor symbols, class stage wrappers/bodies, and GPU child
field offset. The bundled inventory has 95 rows from the 580.178.04
first-open-spine analysis. The descriptors are the stock class-definition
objects; `parent` and `parent2` are the descriptor symbols stored in its
inheritance metadata.

`python3 -m vbioslab nvoc children --tags GP102 GP104` runs stock's
`_nv005978rm` GPU HAL binder, reads the function selected at GPU `+0x2e0`,
then runs that stock child-list function in the existing `stockhal.Runner`.
Each returned record has a class ID, instance count and stock class descriptor
address. Classes absent from the packaged 95-row inventory still appear by ID.
The output labels executed rows `[D]` and includes the chosen function and
count. Results are cached by stock-object SHA-256 beneath
`VBIOSLAB_STOCKHAL_CACHE` (or the stockhal cache directory).

`python3 -m vbioslab nvoc slot 0x2e0 --tags GP102 GP104` queries an aligned
GPU-object HAL slot with the same per-chip stock binder. `stockhal` also exposes
this binder as the `GPU` object, so `python3 vbioslab/stockhal.py` and
the existing `stock_hal` MCP tool can query its complete slot map.

`python3 -m vbioslab nvoc vtable 0x894574 0x1c8` resolves an engine-stage
wrapper/body recorded for that class in the GV100 spine. This static inventory
covers the engine-stage slots it recorded; it does not claim to enumerate all
virtual methods of every class or chip-specific vtable.

The current NVOC MCP tools are `stock_nvoc_class`, `stock_nvoc_vtable_slot`,
`stock_gpu_children`, and `stock_gpu_hal_slot`. `stock_nvoc_vtable_slot` is
limited to recorded GV100 stage methods; the GPU tools require the
configured 580.178.04 stock object and Unicorn Python. Child-table reads are
read-only emulation; the runner stubs unresolved external routines as already
documented in `stockhal.py`.

## First blocked question: Spi and Pmgr

The exact set of stock chip tags in this release is listed below. Every row was
executed (`[D]`) through the stock GPU HAL binder and the selected slot `+0x2e0`
child-list function. Both target class IDs occur with a non-zero instance
count in every list.

| Chip | GPU `+0x2e0` function | child records | Spi `0x824313` | Pmgr `0x894574` |
|---|---|---:|---|---|
| GM107 | `_nv030444rm` | 69 | present `[D]` | present `[D]` |
| GM108 | `_nv030445rm` | 61 | present `[D]` | present `[D]` |
| GM200 | `_nv030446rm` | 71 | present `[D]` | present `[D]` |
| GM204 | `_nv030446rm` | 71 | present `[D]` | present `[D]` |
| GM206 | `_nv030447rm` | 71 | present `[D]` | present `[D]` |
| GP100 | `_nv030448rm` | 74 | present `[D]` | present `[D]` |
| GP102 | `_nv030449rm` | 72 | present `[D]` | present `[D]` |
| GP104 | `_nv030449rm` | 72 | present `[D]` | present `[D]` |
| GP106 | `_nv030450rm` | 72 | present `[D]` | present `[D]` |
| GP107 | `_nv030450rm` | 72 | present `[D]` | present `[D]` |
| GP108 | `_nv030451rm` | 71 | present `[D]` | present `[D]` |
| GV100 | `_nv030452rm` | 75 | present `[D]` | present `[D]` |

Therefore `_nv030241rm`'s presence-list gate does not exclude Spi or Pmgr on
these tags. It says both are eligible for the subsequent per-class creation
attempt; it does not claim those constructors succeeded in a particular GPU
initialization.

For reference, Spi's static class metadata is descriptor `_nv003265rm`
(size `0x468`), constructor `_nv006401rm`, parent descriptors
`_nv002840rm` / `_nv005632rm`, and GPU field `+0x20f0`. Its GV100
ConstructEngine wrapper/body is `_nv004755rm` → `_nv057297rm`; it has no
separate HAL binder in the spine inventory. Pmgr is descriptor `_nv003195rm`
(size `0x2a18`), constructor `_nv006344rm`, parent descriptors
`_nv002770rm` / `_nv005562rm`, GPU field `+0x22e8`, with ConstructEngine
`_nv004555rm` → `_nv051507rm` and HAL binders `_nv005997rm`, `_nv006028rm`.
These metadata rows are static analysis (`[I]`); the child presence and the
GPU-slot functions above are emulation of the GPU binder `_nv005978rm`. The command line labels them `[D]`;
the MCP tools `stock_gpu_children` and `stock_gpu_hal_slot` label them `[I]` with `form_status: unverified`,
because that binder's call form is recorded but not verified (see stock-hal.md, Labels).
