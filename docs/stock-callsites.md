# Stock indirect call sites

`stock_callsites` indexes memory-indirect `call` and tail `jmp` instructions in the configured stock 580.178.04
object's `.text`. It also recognizes the stock object's relocation-backed retpoline sequence: a register load
from memory followed by a call to the matching `__x86_indirect_thunk_*` symbol. For that form, the reported
Ghidra address is the thunk call and `source_instruction` identifies the load. The index stores each caller
symbol, Ghidra address, base register, signed displacement and instruction kind. Its JSON cache is keyed by the
complete object SHA-256 and the index schema, as `<sha256>.schema<N>.json`, and can be redirected with
`VBIOSLAB_CALLSITES_CACHE`. The schema is part of the file name, so a version never reads or overwrites another
version's index; a same-schema index at the old `<sha256>.json` name is adopted by copy (the old file is kept),
and a file of another schema is left untouched.

Lookups never build the index. Building scans every `.text` function: on 580.178.04 it took 152 s (146.8 s in the
scanner, 61,392,622 bytes written), against about 1.1 to 1.7 s for a warm lookup, which loads that file. Prepare it
once with `python3 -m vbioslab callsites-prepare`; it also runs the `stock_hal` binders that `function=` lookups
need (243 s cold for the 45 objects missing from a typical cache). `--status` reports readiness and builds nothing; like a full run, it exits 1 when something is not prepared.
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
indirect sites (the sites inside it, not its callers) and can add the same object binding annotation.

Every answer carries `evidence_status`, `scope`, `counts` and `direct_calls`. The index holds indirect sites only, so
direct `call`/`jmp` to a function never appears (`direct_calls.included: false`). `counts` gives the number of sites,
distinct callers, sites whose receiver class is resolved and unresolved, and sites per displacement, with `what`
saying what they count. Addresses and displacements are hex strings in every mode (in the 0.9.1 candidate `function`
rows had decimal integers).

A `function` answer keeps every site at a displacement where the function is bound, in three groups, each with its
own counts and `what`; there is no list that mixes them:

- `callsites_proven`: the scanner resolved the receiver to the object bound there. Only this group attributes a
  site to the function, and only as surely as that binding's `form_status`.
- `callsites_slot_candidates`: the receiver class is not resolved. These are calls through the slot on an object of
  unproven type, possibly bound to another function: candidates, not shown to be calls of the function (neither
  confirmed nor excluded). A receiver that is the GPU object itself is never resolved, so a GPU-slot function has no
  proven sites. A function with no stock_hal binding is `not_available`. Replies lead with `attribution_status`.
- `callsites_ownership_conflict`: the receiver was resolved to a class that is not an object bound there (a call on
  another object), or the bound object is an unnamed seed whose class is not known, so ownership is not established.
  Each row's `ownership` says which.

`counts.sites_at_bound_slots` is the sum of the three. For `_nv037826rm` (bound at 0x28 of 15 classes and at 0x128
of OBJGPIO): 0 proven, 4,831 slot candidates in 2,339 callers (4,359 at 0x28, 472 at 0x128) and 4 ownership conflicts
at 0x128, whose receivers the scanner resolved to ConfidentialCompute, OBJUVM, GraphicsManager and KernelDisplay;
4,835 sites in all. The 0.9.1 candidate e0a0b21 listed all 4,835 as one list of sites of the function. For
`_nv030444rm` (GPU slot 0x2e0, GM107 only): 0 proven, 117 slot candidates in 95 callers, 0 conflicts; on other
chips that GPU slot holds another function.

An unknown `function` or `caller` name is an error listing close names (checked against the stock symbol map and
the index callers); when the symbol map is not available, a `caller` answer says `name_check: not done`.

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

`stock_register_refs(address)` and the `nv_register` result's `stock_static` section report four separate
things. Only the first counts as a reader or writer.

| Field | What it establishes [D] |
|---|---|
| `references` (`readers`, `writers`) | The address argument of an accessor call is this constant. `address_evidence`: `constant` (same basic block), `all_paths` (every known path through the function agrees; jump-table and callback targets are treated as unknown), `via_wrapper` (argument of a function that passes its own unchanged argument register to an accessor, on at least one of its paths), `linear_predecessor_candidate` (weaker, makes the answer `partial`). |
| `non_constant_candidates` | The accessor argument is computed and this address (0x1000 and up) is its constant part, as in `0xdf08 + 4*i`. Not asserted equal to the address. |
| `use_not_established.indirect_call_argument` | The constant is in RCX or RDX at an indirect call whose target is not known. |
| `use_not_established.constant_in_function` | The function forms the constant (MOV, LEA, ADD). It may be a size or any other number. At most 50 names are listed; `constant_in_function_total` counts all. |

The accessors are `_nv053907rm`, `_nv053912rm` and `_nv053913rm` (address in ECX) and the forwarding wrappers found
from the code (`register_wrappers` in the index). Not seen: other and indirect accessors, inlined MMIO, addresses
read from objects or tables, and unit-relative offsets added to a base elsewhere. An accessor call whose first
argument is an aperture other than BAR0 would be listed with its aperture-relative value; that is not checked. Schema 9 also sees `xor ecx,ecx`, so it lists
23 accesses at address 0: 22 reads and one write (`_nv018546rm`) whose aperture was not identified.

Up to 0.9.3 `non_constant_candidates` was always empty: the filter skipped every non-constant row before the
branch that listed them. Schema 9 and this correction change which callers that list returns.
