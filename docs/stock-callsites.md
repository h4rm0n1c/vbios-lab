# Stock indirect call sites

`stock_callsites` indexes memory-indirect `call` and tail `jmp` instructions in the configured stock 580.178.04
object's `.text`. It also recognizes the stock object's relocation-backed retpoline sequence: a register load
from memory followed by a call to the matching `__x86_indirect_thunk_*` symbol. For that form, the reported
Ghidra address is the thunk call and `source_instruction` identifies the load. The index stores each caller
symbol, Ghidra address, base register, signed displacement and instruction kind. Its JSON cache is keyed by the
complete object SHA-256 and can be redirected with
`VBIOSLAB_CALLSITES_CACHE`.

Lookups never build the index. Building scans every `.text` function: on 580.178.04 it took 152 s (146.8 s in the
scanner, 61,392,622 bytes written), against about 1.1 to 1.7 s for a warm lookup, which loads that file. Prepare it
once with `python3 -m vbioslab callsites-prepare`; it also runs the `stock_hal` binders that `function=` lookups
need (243 s cold for the 45 objects missing from a typical cache). `--status` reports readiness and builds nothing.
A lookup without the index answers `evidence_status: not_available` with `reason`, `prepare` and `index`; the index
records when, from which object and in how many seconds it was built (`built`).

Queries select exactly one of:

```json
{"slot":"0xef8","object":"MemorySystem"}
{"function":"_nv044284rm"}
{"caller":"_nv045880rm","object":"MemorySystem"}
```

`slot` returns every instruction with that displacement. With `object`, the response annotates those rows with
the functions installed in that object's slot for each supported chip. `function` asks `stock_hal` for all seeded
object/slot/chip bindings, then returns call sites with matching displacements. `caller` lists that function's
indirect sites and can add the same object binding annotation.

A displacement match is a candidate [I]: it does not prove that the instruction's base register points to the
queried object's type. Binding information describes the seeded stock HAL object and chip, independently of
whether a particular call site's receiver has that type. The instruction scan uses Capstone; install Capstone in
the vbios-lab Python if it is absent. The stock object, its ELF parser and the calibrated evidence-index symbol
map are required for a cache miss.

`stock_field_writers(offset, width?)` uses that same pass to list candidate stores whose `[base+displacement]`
byte range covers the requested offset. It records instruction address, function, mnemonic, store width,
base/index registers and immediate value when present. Indexed addressing is marked `indexed element`. These
are candidate writes: displacement alone does not prove the base register's object type. The combined JSON
index is cached once per stock object SHA-256.

Each indirect call row now includes `receiver`. It resolves a class only for a same-function GPU source proved by
NVOC HAL-binder arg0 or the control-handler subdevice chain `[arg0+0x158] -> [subdevice+0xe0]`, followed by
`[GPU+gpu_offset]`; this includes relocation-backed call and tail-jump thunks. A class at a GPU offset is taken
from `nvoc_classes.json`. Jump-target blocks discard earlier linear state unless the function's known source is
re-established. Other sites carry `class: null` and an unresolved reason; this is a conservative subset, not a
complete receiver analysis.

`stock_register_refs(address)` and the `nv_register` result's `stock_static` section expose known register-access
helpers whose ECX register argument is a local MOV-propagated constant. Indexed LEA arguments preserve their
static offset and dynamic index in `non_constant_candidates` (for example the `0xdf08 + 4*i` PMGR family).
Helper symbols and access direction are explicitly listed in `tools_callsites.py`; calls through other wrappers,
unknown register expressions and cross-basic-block values remain unclassified.
