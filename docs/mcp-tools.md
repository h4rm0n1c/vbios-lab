# MCP tools

`python3 vbioslab/mcp_server.py` serves the tools below over stdio (JSON-RPC 2.0, standard library only). No
tool writes the images, sources or objects it reads, but some write caches, start other programs or use the
network: each tool's description ends with its effects (`Effects: pure read`, `cache write`, `subprocess`,
`builds a tool on first use`, `network`) and its MCP annotations follow from them (`readOnlyHint` only for pure
reads, `openWorldHint` only for network use). The effects and every input's description live in
`vbioslab/tool_catalogue.py`, a closed list: `tests/test_rec_structure.py` fails when a registered tool or input
is missing from it. The server's own tool list (`tools/list`) is the source of truth for names and input
schemas; `tests/test_docs.py` checks registered tool and input names against this page and the README.

## Reading a reply

- **Shape.** A tool reply is one text item holding compact JSON (no indentation). Its last key, `vbios_lab`,
  says what answered: `version`, `commit` (12 hex, null outside a git checkout), `dirty` (uncommitted changes
  under `vbioslab/`), `code` (digest of every file in `vbioslab/`) and `config` (digest of the config file and
  every `VBIOSLAB_*` variable). `changed_since_start` appears when code or config changed on disk after the
  server started; the answer may then come from mixed code, so restart the server. A tool whose answer is not a
  JSON object has it under `result`.
- **Evidence status.** A reply or row that can be empty, zero or null because of scope or missing input carries
  `evidence_status`: `found`; `not_found` with the `scope` searched (the only negative answer); `not_available`
  with a `reason` (missing, unconfigured, uncached or failed input); `partial` with its `coverage`. Unknown names
  are errors that list the valid values. Tools build these with `vbioslab/reply.py`.
- **Reply size.** Every `tools/call` reply line is limited to 65,536 bytes by default. A larger answer is not cut:
  the reply is an error of type `reply_too_large` with `reply_bytes`, `budget_bytes` (both measure the whole
  JSON-RPC response line; `result_bytes` is the reply value alone as compact JSON without `vbios_lab`, the bytes
  `result_sha256` hashes; `byte_counts` says so in the reply), how to narrow the request
  (`narrow`), which paging arguments the tool has (`paging`) and, as the fallback, `reply_id` and `next_request`
  (the exact request that starts reading the refused reply whole in parts, see
  [Retrieving large results](#retrieving-large-results)). Every tool also
  takes `max_reply_bytes` (4,096 to 1,048,576) to raise the limit for one call. Why 64 KiB: it is below Claude
  Code's default limit of 25,000 tokens per tool result (about 75 KB of JSON), so a client never cuts an answer
  itself, and above every focused answer measured in a 34-call first-call battery on the configured corpus
  (largest 43,840 bytes, `fw_list chip=GV100`). Whole-object answers exceed it, for example
  `vbios_profile sections=[memory_tables]` (82 KB), `stock_fields` without arguments (67 KB),
  `stock_hal object=ClockManager` (139 KB) and `stock_callsites function=_nv037826rm`
  (12.9 MB); each is retrieved whole with `reply_part`.
- **Errors.** A tool failure is a reply with `isError: true` whose text is `{"error": {"type", "message", ...},
  "vbios_lab": ...}`; `invalid_argument` names the valid arguments or values before the tool runs. Protocol
  errors use JSON-RPC codes: -32700 unparseable line, -32600 not a request, -32601 unknown method, -32602 unknown
  tool or bad `arguments`. Nothing a request sends ends the server, including a decoder's `sys.exit`.

- **Images** are given as a file path, or as a SHA-256 prefix (at least 8 hex digits) of an image in the corpus
  index. A prefix needs the index; a path does not.
- **Numbers**: addresses and offsets are integers or strings (`"0x3f4"`). Replies give hex strings.
- **Evidence labels.** `[D]` direct evidence from the stock 580.178.04 driver: static reading, or Unicorn execution
  of binders whose call forms are all verified (an execution on an unverified or inferred call form is `[I]`; see
  [stock-hal.md](stock-hal.md#labels));
  `[O]` recorded observation (a trace line or a file's bytes), `[E]` emulator-side observation, `[I]` inference. The VBIOS decoders use evidence keys instead; see
  [layers.md](layers.md) and `vbios_cite`. A candidate match is never a proof of a type or an owner; where a tool
  can only offer candidates its reply says so.
- **Errors.** A tool that needs an input you have not configured returns an MCP error that names the missing
  input and the setting that supplies it (`VBIOSLAB_STOCK_OBJECT` / `stock_object`, `VBIOSLAB_UNICORN_PYTHON` /
  `unicorn_python`, `VBIOSLAB_NVDRIVER_SRC` / `nvdriver_src`, `VBIOSLAB_INDEX`, ...). Tools that report an
  unconfigured optional source inside a normal reply (`nv_register`, `nvgpu_hw`, `nv_names_check`,
  `evidence_lookup`, `evidence_refresh`) say so in an `error`, `warnings` or `*_error` field.
- **Inputs by tier.** *Corpus index*: needs `VBIOSLAB_INDEX` (an inventory JSON built from your own images,
  `python3 -m vbioslab inventory OUT.json DIR...`). *Image only*: works on a file path with nothing configured.
  *Local sources*: need the configured sources named in the README section "Local sources".

| Tier | Tools |
|---|---|
| Image only (a path works unconfigured) | `vbios_profile`, `vbios_locate`, `vbios_read`, `vbios_vf_curve`, `vbios_memprog`, `vbios_board_power`, `vbios_power_counter`, `vbios_initregs`, `vbios_objvbios` with `image` |
| Corpus index | `vbios_find`, `vbios_census`, `vbios_select`, `vbios_pairwise`, `vbios_coverage`, `nvrs_diff`, `fw_vbios_ucodes` with `census`, and every image tool given a SHA-256 prefix |
| Stock object and Unicorn Python | `stock_hal`, `stock_gpu_children`, `stock_gpu_hal_slot` |
| Stock object (and nvdriver tools) | `stock_control`, `stock_address`, `stock_callsites`, `stock_field_writers`, `stock_register_refs`, `fw_index`, `fw_xref`, `fw_list`/`fw_info`/`fw_disasm` with `source=stock` |
| nvdriver / envytools / swref / traces | `nv_register`, `vbios_initregs_vs_trace`, `evidence_lookup`, `nvrs_vbios`, `fw_disasm` |
| nvgpu headers | `nvgpu_hw`, `nv_names_check` |
| `nvx/setup.sh` (the stock object; for GM107 also the GTX 750 Ti image) | `stock_run`, `pmu_handler`, `research_job` |
| Nothing | `driver_model`, `vbios_explain`, `vbios_cite`, `stock_fields`, `stock_nvoc_class`, `stock_nvoc_vtable_slot`, `vbios_objvbios` without `image` |

## Retrieving large results

A reply over the budget is refused, never cut. First ask for less: the error's `narrow` hint (filters such as
`object`, `chip`, `slot`, `path`, `sections`) and the tool's own paging (`limit`/`offset` on `vbios_initregs`,
`vbios_initregs_vs_trace`, `stock_gpu_children`, `evidence_lookup`, `fw_program_census`, `research_job`; `page` on
`stock_field_writers`) are the primary routes, and the error message names them first. As the fallback for every
tool and shape, the refused reply itself can be read whole, with nothing left out, in parts:

1. The refusal (`reply_too_large`) carries `reply_id`, `result_sha256`, `result_bytes`, `hash_scope`,
   `expires_in_seconds` and `next_request`. `result_sha256` binds this route only: repeating the call with
   `max_reply_bytes` runs the tool again, and fields that measure time (for example `evidence_lookup`
   `index.lookup_seconds`) can differ, so the repeat need not hash to `result_sha256`. The first request is
   the same call (same tool, same arguments, same `max_reply_bytes` if you gave one) plus
   `"reply_part": {"id": REPLY_ID, "path": ""}`. Send it.
2. That reply is an **outline** of the whole answer: `value` is the answer with its largest parts replaced by stubs
   `{"$part": POINTER, "type": "list"|"object"|"string", "items": N, "bytes": B}`; everything else in `value` is
   the tool's own data. `next_requests` lists one exact request per stub.
3. Each of those requests (`"reply_part": {"id": REPLY_ID, "path": POINTER, "offset": 0}`) returns a **page**:
   `items` (list elements, or `[key, value]` pairs of an object in the reply's key order) or `text` (characters of
   a string), as many whole items as fit, with `reply_part.total`, `offset`, `returned`, `next_offset` and `order`.
   While `next_offset` is not null the reply has `next_request` for the next page. `limit` caps a page's items.
4. Put each stub's items back in its place. An item that is over the budget on its own is refused with
   `reply_part_too_large`, which names the item (`offset`, `key` for an object member, `value_type`, `total`);
   its `next_request` is that item's outline and its `then` continues the page after it.

POINTER is a JSON Pointer (RFC 6901) into the refused reply without `vbios_lab`: `""` is the whole reply,
`/callsites/7` the eighth call site, `/tags/GM107/slots` a key's value; in a key `~1` stands for `/` and `~0` for
`~`. An outline of any pointer (`{"id", "path": POINTER}`) works too, for example to look inside one item.

**What the parts are read from.** At the refusal the server keeps the whole reply as a snapshot in its own memory
(nothing is written to disk) under `reply_id`. Part requests read only that snapshot: they never run the tool again,
so parts 2..N cost no tool time and every part of one id comes from one answer. Every part carries `id`,
`result_sha256` (SHA-256 of the whole reply's compact JSON) and `value_sha256` (of the value at the pointer), so a
client can check that what it joined is the refused reply. A part request is refused, never answered from another
reply, when:

- the id is unknown, expired or dropped (`reply_part_expired`): snapshots are kept 900 s from the refusal, at most
  8 of them and 32 MiB of compact JSON together (about 7 times that in memory), oldest dropped first, and none
  survives a server restart. The error's `rerun_request` is the original call, which gives a new `reply_id`. A
  reply over 32 MiB is not kept; its refusal says so and offers only the narrower routes.
- the id belongs to another call (`reply_part_mismatch`, naming that call's tool and arguments).
- an input the snapshot was made from changed since (`reply_part_stale`, naming what changed, with
  `rerun_request`): the files of `vbioslab/`, the config file, the corpus index, the stock object, the configured
  traces, the git HEAD of the configured nvdriver, nvdriver_src, swref and envytools checkouts, files named in the
  arguments (images, paths, trace, index_path, firmware_root), the stock HAL bind cache for `stock_hal`,
  `stock_callsites`, `stock_gpu_children` and `stock_gpu_hal_slot`, and the evidence caches for `evidence_*`.
  Other caches and uncommitted files inside the checkouts are not checked.

Example, `stock_callsites` with `slot` `0x28` on the configured 580.178.04 object (1,295,122 bytes, over even the
maximum budget, and no narrower argument exists): the refusal names `{"slot":"0x28","reply_part":{"id":"…",
"path":""}}`; the outline stubs `/callsites` (4,359 sites); 21 pages of about 64 KB follow, 23 calls in all, and the
joined reply is byte-identical to the unpaged result.

## VBIOS decoding (corpus index or image path)

### `vbios_find`
Inputs: `text` (path, board or BIOS-version text), `device` (`10de:1381`, `0x1381` or `1381`; another form is an
error), `chip`, `generation`, `bios_version`, `limit` (default 25; 0 returns counts only; a negative limit is an
error), `identity_conflict` (`true` keeps only images with an identity conflict, `false` drops them; unset
keeps both). Returns `count`, `identity_conflict_count` (over all matches, not only the returned rows) and up to
`limit` images with SHA-256, path, device id, inferred chip and generation, board name, BIOS version, file kind and
the `identity_conflict` flag. A `warning` is added when any match is flagged. Find does not exclude flagged images
by default; census does. With no match, `unmatched_conditions` lists each filter that matches no image alone
with the values that exist (at most 20, most frequent first). Evidence: identity fields are `[O]` or `inference`
(chip and generation come from the PCI id). Needs the corpus index; see "Corpus replies" below. See [identity-conflict.md](identity-conflict.md).

### `vbios_profile`
Inputs: `image`; `sections` (names to return in full); `strap` (memory configuration); `row` (the same
for boards with selection mode 4, [memory.md](memory.md)); `path` (one subtree,
for example `memory_tables.clock`; a bad step lists the keys). Section `driver_changes` holds the values that
stock 580.178.04 sets over the VBIOS for this board ([vf-curve.md](vf-curve.md), "Boards where the driver changes
the equations"). Returns identity, containers (IFR base, image
chain, expansion-ROM delta, stock's `+0x1250` / `+0x124c` pair and whether it agrees with the profile),
BIT tokens, every table pointer in stored, image and file coordinates, and the list of sections with their
status (`absent` for a section that is null for this image, for example `pstate40_domains` on a P-state 5.0 image), and `census_names` (the profile sections that `vbios_census`/`vbios_select` know under another name, e.g.
`memory_tables` is `memory` there). Every decoded table is a section, including `power_topology`,
`voltage_policy`, `power_leakage`, `pstate_memory_clock`, `fan_cooler`, `fan_policy`, `fan_test`, `didt`, `noise_aware_pll`,
`virtual_straps`, `dp_info`, `init_scripts`, `gpio`, `clock_programming`, `clock_ranges` (minimum and maximum clock of each P-state), `limits` (power and temperature limits, [board.md](board.md)), `memory_clocks` (the timing row that each memory clock uses, [memory.md](memory.md)), `power_sensing` (sensor chip, counter in the GPU or both, [power-counter.md](power-counter.md)), `fll_table` (public-source layout, [clocks.md](clocks.md)), `voltage_sensors`, `frequency_controllers`, the `lpwr_*` tables (what each P-state may switch off, [low-power.md](low-power.md)) and the `thermal_*` tables. An unknown
name in `sections` is an error listing the valid names. An image named by SHA-256 prefix adds `image_ref` (the
index it was resolved through). The identity block carries `identity_conflict` (null, or the claimed family, the structural generation and
the evidence; see [identity-conflict.md](identity-conflict.md)). Each decoded section carries evidence keys. Limit: sections for tables whose layout is not
established are reported `unsupported` with the reason, not guessed. See README "Decoded structures and their
evidence".

### `vbios_locate`
Inputs: `image`, `offset`, `space` (`pointer`, `image` or `file`; default `pointer`). Returns the offset in
all three coordinates (IFR prefix and expansion-ROM delta applied as stock does), whether it lies in the
file, the PCI image holding it, the tables that start at it (`tables_at`), the decoded table that holds it
(`in_table`: section, offset and the size that its header declares; `null` when no decoded header covers the address) and
the nearest table start below it (`nearest_table_below`; the address can be past the end of that table). Tables of
BIT 'P' without a decoder count too (`bit.P.public_pointers.0x24 (VENTURA)`). Pointer values are adjusted only when strictly
greater than the end of image 0.

### `vbios_read`
Inputs: `image`, `offset`, `length` (default 64, at most 256), `space` (default `image`). Returns the file and
image offsets and up to 256 bytes as hex. It reads the file you name; it does not decode.

### `vbios_memprog`
Inputs: `image`, `strap` (0 to 31, read on the board), `mhz` (memory clock). Returns `registers` (address, mask, value,
source), `frequency`, `strap_register` and `not_derived`. GM107 to GM206 and GP102 to GP108 with GDDR5 or GDDR5X; other images give `evidence_status` `not_available` with a `reason`. Rules, comparison and limits:
[memprog.md](memprog.md).

### `vbios_board_power`
Inputs: `image`; `readings` of the power sensors, `{"0.0": mW}` or `{"0.0": {"mw": N, "ma": N, "mv": N}}` with the names `SENSOR.INPUT`; `pstate` (P0 to P15) for boards with an estimate for
each P-state. Returns `nvidia_smi_power` with `nvidia_smi_reason`, `board_power`, each of the `channels` with `made_of` and its value or `no_value` with a reason, and `inputs`: the readings that
exist and if the board power needs them. Without `readings` nothing is missing but the values. `flag`: the board power needs more than one sensor. Maxwell, Pascal and Volta; other chips give
`evidence_status` `not_available` with a `reason`. Rules, comparison and limits: [board-power.md](board-power.md).

### `vbios_power_counter`
Inputs: `image`, `mv` (core voltage), `temperature_c`, and `leakage_ma` or `fuses` (`{"9": N}`: raw values of the fuse fields). Returns for each
power counter of the image `registers` (address, mask, value, source), `value_register` with its unit, and the `leakage_fuse_fields`; without a
leakage current all other words. Maxwell and Pascal; other chips give `evidence_status` `not_available` with a `reason`. The reply does not repeat the
leakage current, but the leakage word with the voltage and the temperature gives it away. Rules, comparison and limits: [power-counter.md](power-counter.md).

### `vbios_vf_curve`
The voltage an image asks for at a clock, or the clock it asks for at a voltage. Kepler, Maxwell, Pascal and
GV100; other chips and unknown table types give `evidence_status` `not_available` with a `reason`. Rules, proof and limits:
[vf-curve.md](vf-curve.md). Where stock replaces equations for the board, the reply uses the driver's values,
says so in `answer_uses` and gives `answer_with_raw_vbios_values`.

Inputs: `image`; at most one of `mhz` (GPC domain), `mv` or `clocks` (`{domain: MHz}`, each independent); none gives
a short curve. Optional: `fuses` (`{fuse id: value}`), `temperature_c`, `pairs` (measured `[mV, MHz]` or
`[mV, MHz, domain]`), `pair_kind` (`curve_point` or `lowest_voltage_for`), `slave_rule` (`ratio_before_rounding` or
`ratio_after_rounding`), `rail` (0 or 1, for boards with two voltage rails). Domain units are the image's (`GPC2CLK`
is twice the GPC clock).

Pascal and GV100 replies also give `minimum_mv`, the rail's minimum voltage (null with `minimum_not_available` when the image
states none). `rail.rail_mv` is never below it; `rail.set_by` then names `minimum voltage` and `rail.domains_ask_mv` gives what the
requested clocks need by themselves. A point below it has `below_minimum_voltage`.

Kepler and Maxwell images take `mhz` or `clocks` for `GPC2CLK` only, `pstate` (a P-state id with clock steps; 15 is P0
and the default) and `fuses` `{"speedo": N}`, N = 1..4095 (also `speedo_version`). `pairs` fit the speed fuse and need `temperature_c`.
Their reply: `limits_mv`, `boost_table_max_mhz` (the highest core clock of this P-state; null: not in the image) and, for each point,
`voltage_map_entry` and `rail_mv`. A point has these only when they apply: `set_by` (the P-state minimum sets the rail), `above_limit`,
`above_regulator` (the regulator cannot give the request) and `above_boost_table_max`;
`..._for_some_values` when it is so only for a part of the unread values. With `mv`: the highest clock step that fits
under the voltage and that the regulator can give; `lower_steps_that_need_more_mhz` lists the steps below it that do not fit. A P-state with a minimum
voltage also gives `pstate_minimum`. Without `speedo` every fuse value 1..4095 is searched, and without
`temperature_c` every 5 degrees C of 0..105. `speedo_has_no_effect` says why the fuse is not used. In `fit`, `why_none` gives the reason for each pair that no
fuse value gives.

Reply for Pascal and Volta: a value that depends on an unread input is `[min, max]`. With `clocks` or `mhz`: per domain `rail_mv`,
`limits` (`inside limits`, `above ...`, `limit unknown ...`), `extrapolation` and `above_stock_p0`; `rail` has the
highest requirement and `set_by`. `fit` lists every fuse value that reproduces the pairs, `pairs`, `unknowns` and
`free_tests`; no value gives `not_found`. A fuse value outside the clamp of the VBIOS is named in
`inputs.outside_clamp`; the result is then that of the nearest end. `PCIEGENCLK` is a PCIe generation and not a clock: `mv` gives it as `pcie_generation_max`. `evidence_status` `partial` means a requested domain is left out of `rail`.

### `vbios_census`, `vbios_select`
Inputs: `where` (select conditions: `field=value`, `field in A,B`, `has:SECTION`, `version:SECTION>=N`, `version:SECTION in A,B`),
plus `group_by` and `limit` (`vbios_census`) or `limit` (`vbios_select`). `has:` is true when the section was decoded, or for `inforom` located. `vbios_census` returns the count
of distinct images that match, grouped by the named fields, with `more_groups` for the groups cut by
`limit`. `vbios_select` returns the matching images' SHA-256 and path, `identity_conflict` per row and
`identity_conflict_count` over all matches. `vbios_census` excludes identity-conflict images unless a condition
names `identity_conflict`, and reports `excluded_identity_conflicts` and a `warning`; add `identity_conflict=true`
to inspect them. Both replies carry `identity_conflicts`: the policy applied and the count with and without
identity-conflict images for the same conditions, so a census count and a select count can be compared. A field
name that resolves on no image and a `has:`/`version:` section that no image has are errors in both tools, with
close and valid names. `device` values are normalised (`0x1381` and `1381` mean `10de:1381`); `subsystem` needs
`vendor:id`. A `=`, `in` or `~` condition that matches no image alone is listed in `unmatched_conditions` with the
values that exist. `limit` 0 returns counts only. Counts are of
distinct files by SHA-256. Needs the corpus index. P-state 4.0 domain-identity fields can be used in
`where` and `group_by`: `pstate40_selector`, `pstate40_presence_mask`, `pstate40_order_linear`,
`pstate40_order_walked`, `pstate40_domain_status`, `pstate40_domain_interpretation`,
`pstate40_public_or`, `pstate40_present_or`, `pstate40_present_clear`, `pstate40_lookup_failed`
(for an index older than the layer they are computed from each image's own P-state 4.0 header under
`r580-178.04`; see docs/kepler.md). Example: `group_by=["pstate40_selector", "pstate40_order_linear",
"pstate40_presence_mask"]`. A path may start at a decoded section: `power_sensing.kind` is `decoded.power_sensing.kind`.
Example: `group_by=["family", "power_sensing.kind"]` counts the boards with a sensor chip, a counter in the GPU, or both.

### Corpus replies
`vbios_find`, `vbios_census`, `vbios_select`, `vbios_coverage` and `fw_vbios_ucodes` with `census` carry `index`:
the inventory path, the tool stamp that wrote it and this server's, `version_match`, build time (the file
modification time when the header has none, said in `built_basis`), record and distinct-image counts and the corpus
roots (derived from record paths when the header has none). They carry `evidence_status` (`found` or `not_found`)
with a `scope`. An index written by another vbios-lab version is refused, because its decoded fields are those of
that version (a field added or corrected later reads as absent); rebuild it, or set
`VBIOSLAB_ALLOW_INDEX_MISMATCH=1` to use it knowingly, which adds `index.warning` to every reply.

### `vbios_cite`
Input: `keys` (evidence keys; none lists all keys). Returns each key's layer, nvdriver status and the stock
function or PR behind it. An unknown key is an error that lists the valid keys. See [layers.md](layers.md).

### `vbios_initregs`
Inputs: `image`; filters `role`, `register`, `block`, `kind`; paging `offset` and `limit` (default 25, at most 200);
`format` (`json` or `tsv`). Returns the static register, mask and data operands of the
image's init scripts with the conditions in force, strap indices and copy sources, `matched`, `truncated`,
`next_offset`, `complete`, `evidence_layers` and `boot_interpreter` (the opcode table of NVIDIA's devinit program in
the image, as `opcode:format`, and the script opcodes that it does not know). Scripts are never executed. See
[board.md](board.md).

### `vbios_initregs_vs_trace`
Inputs: `image`, `chip`, `trace`, `format`, `offset`, `limit`. Compares static write records with observed stock
BAR0 trace events. Each row keeps `static_firmware_evidence`, `observed_trace` and `inference` apart. A trace with lost
events is incomplete: absence there is not evidence. Needs a configured trace (nvdriver or `traces`). Rows are paged:
`limit` (1 to 500, default 25) rows from `offset` (default 0); the reply gives `rows_total` and `next_offset`
(GM107 against its trace has 1,082 rows). `rows_sha256` is the SHA-256 of the compact JSON of all rows in order
(every page carries the same value; `rows_sha256_scheme` states it), so joined pages can be checked.

There is one row per static record, so a register written by several records has several rows. The summary keeps
every status: `row_counts` counts rows per status; `registers_with_status` counts, per status, the registers with at
least one row of it (a register is counted under each of its statuses, so these do not sum to `registers_total`);
`register_status_sets` counts each register once under the exact set of its rows' statuses (for example
`written_diff+written_match`), and these sum to `registers_total`; `by_block_status_sets` is the same per 4 KiB
block; `register_overlaps` counts registers with both a matching and a differing write, with only matching rows, and
with a differing write and no match; `mixed_registers` lists every register whose rows have more than one status. `status_legend` defines each status: `written_match` means some observed write satisfied the record's operand,
not necessarily the first (compare `first_observed_write` with `first_matching_write`). In the 0.9.1 candidate (e0a0b21) a
`register_counts` summary gave each register one status by an unstated priority (match, then diff, then the others),
which hid differing writes and the not-comparable ADD records; it is removed. GM107 (image fd7bf204b922789a) against
trace.20Y2jOXn: 679 registers, 608 with only matching rows, 624 with at least one matching row, 8 with a differing
write (6 of them also with a matching row), 15 with a not-statically-comparable record (copy 6, NV_COPY 2, ADD 7).

### `vbios_objvbios`
Inputs: `query` (an OBJVBIOS offset such as `0x3f4`, a stock getter such as `_nv060038rm`, or a vbios-lab
field name); `image`. Returns the BIT token, version and field that stock's parser stores at that offset,
payload offset and width, and the getters that read it, with whether they apply the expansion adjustment.
With `image` it adds the value stock would hold and where its getter points. Limit: the map covers BIT 'B',
'C', 'M', 'P' v1/v2 and 'V'; other offsets return no rows. See [objvbios-map.md](objvbios-map.md).

### `vbios_pairwise`, `vbios_coverage`
`vbios_pairwise` inputs: `image_a`, `image_b`. `vbios_coverage` input: `include_identity_conflicts` (default
false: conflicts are excluded and counted in the output). Both return `status` and
`output`, the text the `pairwise` and `coverage` commands print. Needs the corpus index.

## Stock objects and the stock driver

Stock-object tools in this section read the configured 580.178.04 `nv-kernel.o_binary` and return `[D]` facts unless noted. `stock_fields` reads the bundled registry and needs no local source.

### `stock_fields`
Inputs: `object`, `offset`, `chip`. Returns the recorded object-field registry rows
(`vbioslab/stock_fields.json`) for the class, offset and chip, merged with the BIT-sourced OBJVBIOS rows of
the objvbios map. Each row has width, name, meaning, evidence tag, citation, chips and status. A row whose
tag is `I` is inference. Needs nothing configured. See [stock-fields.md](stock-fields.md).

### `stock_hal`
Inputs: `object`, `binder`, `tags`, `slot`, `function`, `form`, `on_class`, `compact`, `fields`, `diff`,
`run_missing`. At least one of `object`, `binder` or `function` is required.
Runs stock HAL binders in Unicorn per chip tag and returns the function bound at each slot, the bytes the binder writes, slot and function queries and a two-chip diff. Default, slot, diff and fields answers carry `form_status`, `form_basis` and `classes`; a function answer has no single form and reports form provenance per binding. `compact` with `fields` omits slot and property tables. A `function` answer reads cached runs only and says per object which requested chips have a run (`evidence_status: partial`, `coverage`, and `not_run_tags` on a binding whose object misses chips); `run_missing: true` runs the missing objects and chips first (measured about 2 s per object, 6 s when a form must be discovered; cached afterwards). Every answer carries `evidence_status`. Refusals: a `form` that differs from a verified row; a direct binder with no recorded form and no `form` argument; a binder of another class than `on_class`; binders of different classes in one list; a class/seed run whose selected form produces no function pointers ("not executed"); a `diff` where either chip was not executed; `form`, `on_class`, `slot`, `diff` or `fields` with `function`. Needs `stock_object`, `unicorn_python` and
`nvdriver`. See [stock-hal.md](stock-hal.md).

### `stock_control`
Inputs: `query` (RM control id, handler symbol or owner class), `dossier`. Returns the control's handler,
owner class and parameter metadata, decoded by nvdriver's `decode_rmapi_tables.py` and cached per stock
object hash, decoder script hash and name headers; `decoder_revision` is the nvdriver revision that produced
the cached table. With `dossier`, adds the nvdriver source files that mention each handler (needs `nvdriver_src`
and ripgrep; `source_locations_status`, `source_locations_note` and `source_search_errors` say when the search did
not run or failed), open pull requests whose cached diff mentions the control (`open_prs_status`; partial when
open pull requests have no cached diff, `github_cache_error` when the cache is missing or unreadable), and the
age of the GitHub cache. No live GitHub request is made.

### `stock_address`
Inputs: `address` (a Ghidra address) or `section` with `offset`. Returns the ELF section, section offset and
file offset, with the relocation entries in the next 16 bytes, or the reverse. Needs `stock_object`, nvdriver's
tools and the evidence index's image base.

### `stock_callsites`, `stock_field_writers`, `stock_register_refs`
`stock_callsites` inputs: one of `slot`, `function`, `caller`; optional `object`. Indirect `call [reg+disp]`
and tail `jmp` sites; a displacement match is a candidate `[I]`, and a receiver class is given only where a
recognised GPU pointer chain proves it. Direct calls are not indexed (`direct_calls` in every reply says so).
Every reply carries `evidence_status`, `scope` and `counts` (sites, distinct callers, resolved and unresolved
receivers, sites per displacement, and `what` they count); `instruction`, `source_instruction` and `displacement`
are hex strings in every mode. `function` returns every site at a displacement where the function is bound, in three
groups with their own counts: `callsites_proven` (receiver resolved to the object bound there),
`callsites_slot_candidates` (receiver unresolved: calls through that slot on any object, not shown to be calls of the function)
and `callsites_ownership_conflict` (receiver resolved to another class, or not established as the bound object; each
row's `ownership` says which). Only the proven group is attribution; `counts.sites_at_bound_slots` is their sum.
`caller` lists the sites inside that function, not its callers. An unknown `function` or `caller` name is an error
with close names. `stock_field_writers` inputs: `offset` (required), `width`, `caller`,
`address`, `limit`, `page`. Candidate stores to `[base+disp]` overlapping the offset; the base object's type
is not proven. `limit` defaults to 100 (maximum 1000); `page` accepts `limit` and `offset`, and the response
reports the page and total so every writer can be reached. `stock_register_refs` input: `address`. It searches
helpers whose register-address argument is established; other helper arguments stay unclassified. Replies
identify found, not found, or partial coverage, with `scope` (the helpers searched) and `not_searched` (what is outside
the search); this is the same wording as `nv_register`'s `stock_static`, and `not_found` does not mean the stock driver
never accesses the register. Need the stock object and Capstone. See
[stock-callsites.md](stock-callsites.md).

Setup: the three tools (and `nv_register`'s `stock_static`) read a callsite index that a lookup never builds, as a
cold build takes minutes. Run `python3 -m vbioslab callsites-prepare` once per stock object (`--status` reports
readiness without building). Without the index the reply is `not_available` with `reason`, `prepare` (the command)
and `index` (path, object SHA-256, schema, and `found` when the file there is of another schema). A `function`
answer that is `partial` because `stock_hal` bindings are missing also carries `prepare`: the same command runs them.

### `stock_nvoc_class`, `stock_gpu_children`, `stock_gpu_hal_slot`, `stock_nvoc_vtable_slot`
`stock_nvoc_class`: `class_id` (id, name, or `GPU+0xOFFSET`); returns the class row (descriptor,
constructor, parents, stage bodies, GPU child offset) from `nvoc_classes.json`; an unknown id returns
`known: false`. `stock_gpu_children`: `tags`, `offset`, `limit` (default 100, at most 1000); executes the GPU
binder and the child-list function per chip and returns a per-tag summary and one row per (tag, child) with class
id, name, instance count and descriptor, paged (`total_rows`, `next_offset`). `stock_gpu_hal_slot`: `slot`, `tags`; the
function the GPU binder installs at an aligned byte offset. Both carry the GPU binder's `form_status`
(`unverified` today), so they are labelled `[I]` like `stock_hal binder=_nv005978rm`. `stock_nvoc_vtable_slot`: `class_id`, `slot`;
the recorded engine-stage wrapper/body in the GV100 spine only. The last covers stage methods only: an
empty match means the slot is not recorded. The two executing tools need `stock_object` and
`unicorn_python`. They run the emulator in a worker process that exits, one chip at a time, and cache each
chip's result under `gpu-hal/` in the stock HAL cache directory, keyed by the stock object, chip, binder and
the code that ran it; a repeated question starts no emulator and a failed run is not stored. A worker is stopped
after 600 s (`VBIOSLAB_GPU_RUN_TIMEOUT`). See [nvoc.md](nvoc.md).

## Firmware (`fw_*`)

All return metadata and SHA-256 hashes, never firmware bytes. See [firmware.md](firmware.md).

### `fw_list`
Inputs: `source` (`stock` or `vbios`), `chip`, `image`. Stock packed firmware descriptors for GV100/GP104, the
checked-in GSP boot/booter payloads for TU102/TU116/GA100/GA102, or the BIT 'p' Falcon images in one VBIOS.

### `fw_info`
Inputs: `image` (descriptor hex or name, or a VBIOS), `source`, `chip`, `ucode`. Descriptor metadata of one
stock image, or the Falcon ucode table of a VBIOS. The reply separates stock-derived nvdriver fields from the
public BIT 'p' layout.

### `fw_disasm`
Inputs: `image`, `source`, `chip`, `offset`, `length`, `space` (`payload`, the default, or `imem`, for `offset`;
`imem` works on the four stock LS images only). At most 512 source bytes are disassembled and returned as text. Falcon code goes
through envytools `envydis`, RISC-V through LLVM `objdump`; the ISA is returned. Needs the configured envytools
tree (built with `cmake`) or `llvm_objdump`. The reply's `offset` and printed PCs are relative to the image payload.
Printed `call` / `lcall` / `lbra` targets are Falcon IMEM addresses; `address_space` and `address_note` give the
relation, or say that it is unknown ([firmware.md](firmware.md), "Address spaces").

### `fw_vbios_ucodes`
Inputs: `image` or `census`, `include_identity_conflicts` (census only; conflicts are excluded by default and
counted), `offset`, `limit` (default 20, maximum 64). The BIT 'p' ucode table of one image (app and target ids, sizes, hashes,
IMEM/DMEM descriptor fields), paginated with `offset` and `limit`, or with `census` the counts of app ids and distinct payloads by family over the
corpus, with `index` provenance. `count_definitions` defines the units: a payload is a distinct `payload_sha256`
(V1: the payload as stored, code and DMEM data, compressed when stored so; V2/V3: IMEM code then DMEM data); a
`fw_program_census` program is a distinct SHA-256 of the IMEM code alone. For the same chip, application and
images there are at most as many programs as payloads. `image` together with `census` is an error (the census does not select by image).

### `fw_layout`
Inputs: `source` (`stock` or `split`), `chip`, `descriptor` or `image`, `descriptor_file`, `layout` (`auto`,
`legacy`, `v1`, `v2`). Decodes NVIDIA LS descriptor header fields, IMEM overlay rows and DMEM counts. Stock
records use the existing nvdriver firmware extractor; split descriptors use the supplied Linux-firmware file.
`layout` defaults to `auto`, which selects a layout only when exactly one of `legacy`, `v1` and `v2` matches
the record's structure (length, overlay counts, IMEM table bounds, unused row slots, non-empty rows) and
otherwise raises `ValueError` naming the candidates; an explicit layout is refused when the record contradicts
it. Replies include `layout_basis` (stock record table, `auto: ...`, `caller: ...` with what was and was not
verified, or `independently verified: ...` with the nouveau loader citation for a known Linux-firmware split
descriptor), `evidence_status` and descriptor provenance. A known descriptor is refused when a forced layout or
the structure contradicts its established loader. Use this for LS layout records; `fw_disasm` refuses them because
they are metadata, not executable images.

### `fw_index`, `fw_xref`
`fw_index` inputs: `chip`, `image` (both required), `isa` (`fuc5` or `fuc6`; GP104 defaults to `fuc5`).
Builds or reads the sha256-cached full-image Falcon index: direct call and branch graph, function starts,
DMEM accesses with literal bases resolved within a basic block (unresolved expressions are kept), immediate
loads and data words equal to function starts. PCs, targets and function starts are payload byte offsets. `fw_xref`
inputs: `chip`, `image`, `isa`, and `address` (with `space`: `payload`, the default, or `imem`) or `start` and
`end` (DMEM): references, constants and data words at an address, or DMEM accesses in `[start, end)`; or `register` alone (PMU images): the code that
reads or writes a register, given as the card's address, as the firmware's port or as 0x10a000 + port ([firmware.md](firmware.md#the-registers-behind-the-firmwares-addresses)). Both need the
stock object. Every reply carries `address_space` and `address_note`: call targets are converted from IMEM with
the LS descriptor on the stock PMU and SEC2 LS images; for other images the load address is `unknown` and operands are used
unconverted ([firmware.md](firmware.md), "Address spaces").

## nvdriver, registers and evidence

### `nv_register`
Inputs: `address` or `addresses` (at most 256); `chip` or `image`; `value`; `sources` (subset of `name`,
`nvdriver`, `traces`, `stock_static`); `trace`; `query` (`all`, `first_read`, `all_access`); `include_tools_tests`;
`nvdriver_offset` and `nvdriver_limit` (1 to 1000, default 40); `format` (`json` or `tsv`). `stock_static` is
selected explicitly in `sources`; other sources are only run when selected. Each selected source reports `found`,
`not_found` (with scope), `not_available` (with reason) or `partial` (with coverage). For 0x10b000 to 0x10b7ff on a chip from GM107 to GV100, `pmu_port` gives the
register that the host sees elsewhere.

- **Chip.** Valid chips are the union of the envytools rnndb chipset variants (`build/rnndb-generated/nvchipsets.xml`),
  the NVIDIA swref chip directories (`maxwell/gm107` -> `GM107`) and the chips of configured traces. Any other chip
  is an error that lists all three. A chip that is valid but not an rnndb variant (for example GA102) gets
  `name_evidence_status: not_available`: envytools `lookup` would decode the address with no chip variant. Without
  the rnndb list (envytools not configured or not built) a chip in neither other list is accepted unchecked and the
  reply says so in `chip_check` (`not_available` with reason).
- **Names.** `name` and `block` are the envytools rnndb name (with a field decode when `value` is given); names on
  older chips are `name_on_other_chips` and are not claims about this chip. When rnndb has no register at the
  address, `lookup` prints the enclosing block plus an offset (`PTIMER+0xff0`); that is not a name: `name` is null,
  `block` gives the block and `name_evidence_status` is `not_found` with that in `name_evidence_scope`. `nvidia_names` splits NVIDIA swref
  names at the numeric address into `requested_family` (headers in the requested chip's family directory;
  `same_chip` marks its own chip directory) and `other_chips_and_devices` (other GPU families, NVSwitch, PCIe
  bridges, display classes, `nv_ref.h`); `nvidia_names_evidence_status` describes BAR0 register names
  (`inside_device_range`) in `requested_family` only, as does `requested_family_register_evidence_status`. Other
  defines in `requested_family` at the value (PCI config offsets, context-switch image offsets) have
  `requested_family_other_symbols_evidence_status` and `requested_family_other_symbols_count`. Each
  name carries `family_dir`, `chip_dir`, `device_class` and `address_space`: `inside_device_range` (the header
  declares a `/* RW--D */` device range holding the address, given in `device_range`),
  `outside_declared_device_ranges` (an offset in another space, such as PCI configuration space or a
  unit-relative offset) or `not_stated_by_header`. Only `inside_device_range` is a BAR0 register name. For the
  PMU/PDAEMON Falcon block (`0x10a000+offset`), `falcon_names` is a separate attributed name layer from
  public/community sources, with source, licence, version, applicability, confidence, evidence status, fields and
  conflicts; it never overwrites `name`, needs no configured source, and reports `0x26c` as unidentified.
- **nvdriver hex-literal text matches** (`nvdriver`; register use or not, and noise for small addresses, which carry
  `small_address_warning`): `git grep` for hex literals at one nvdriver commit (`rev`) over
  every text file under `src/` and `kernel-open/`. This includes the test, fixture, vector and documentation files
  inside `src/`; only the top-level `tools/` and `tests/` directories need `include_tools_tests`. One row per source
  line: `count` is lines, `occurrences` the literal tokens equal to the address (a line with `0x0` four times is
  one row with `occurrences: 4`), `literals` their spellings. `text` is at most 220 characters; a longer line has
  `text_truncated: true` and its full length in `text_chars`. `by_file_class` counts lines, occurrences and files
  per class (`file_classes` defines them: `tools_tests`, `vectors`, `docs`, `src`); `files` counts lines per
  file. Rows are paged: `next_offset` and `more` give the next request. A literal equal to the address is a text
  match, not a register access: at nvdriver e4159100, `0x0` has 14,444 lines (60,678 occurrences), 12,616 of them
  in vector and test files.
- **nvdriver semantic candidates** (`nvdriver_semantic`): `result_kind: candidates`. `candidates` are lines where a
  named constant, `NAME + OFFSET` or a stride/helper family evaluates to the address (`candidate_count` counts
  distinct path/line/via triples, `candidate_lines` distinct lines); `ambiguous` are uses of names with several
  values, `ambiguous_count` all of them (not capped). Candidates and ambiguous rows are paged with
  `nvdriver_offset`/`nvdriver_limit`; `next_offset` covers both.
  This is text analysis: a constant that merely equals the address (status codes, zero values) is a candidate too.
  Paths containing `/tests/` or `_tests` are left out unless `include_tools_tests`.
- **nvdriver revisions** (`nvdriver_revisions`): the nvdriver commit behind each nvdriver-backed source of the
  reply (literal index, semantic index, git-stored traces and their segment maps), with `consistent: false` and a
  `warning` when they differ.
- **Stock static** (`stock_static`): calls in the configured stock object to the three register-access helpers
  whose argument register is established (`_nv053907rm` read; `_nv053912rm`, `_nv053913rm` write; ECX) where that
  argument is a constant equal to the address after same-basic-block MOV/LEA propagation. `not_searched` lists what
  is outside that scope; `not_found` does not mean the stock driver never accesses the register. When a trace in
  the same reply shows accesses, `observed_in_traces` says so. `not_available` with a reason when the stock object
  or the callsite index is missing.
- **Traces**: per configured trace of the chip, reads, writes, `first_read`, first and last access, writes in order
  and lost-event spans; `query=all_access` returns ordered accesses. When no configured trace covers the chip, the
  status is `not_available` with the configured traces in `reason` (nothing was searched); a named `trace` of
  another chip is an error. No access in a trace with lost events is `partial` with `coverage`.
- **TSV** (`format=tsv`): `tsv` has one row per register and trace with every source's status column
  (`not_requested` when the source was not selected) and `source_notes` (reasons, scopes, limits); list data is in
  side tables `nvdriver_lines_tsv` (the requested page), `nvdriver_semantic_tsv`, `trace_writes_tsv`,
  `trace_accesses_tsv` and `trace_segments_tsv`, present when their source was selected. Empty cells are null or
  not requested; nested values are JSON; backslash, tab, CR and LF are escaped. `tsv_layout` repeats this.

### `evidence_lookup`, `evidence_refresh`
`evidence_lookup` inputs: `query`, `limit` (1 to 200 hits per source, default 20; outside that range is an
error), `offset` (default 0). Each source reports `count`, `returned`, `offset` and `next_offset` (null when no
hits remain), and `paging` repeats the applied limit; ask again with `offset=next_offset` to read every hit. Searches nvdriver, research notes, vbios-lab and the cached copy
of GitHub issues and pull requests for a stock symbol, address, offset, control, class, table name or issue
number; results are grouped by source with their evidence tags and `warnings` for unconfigured or stale
sources. It is offline. `evidence_refresh` input: `repo`; paginates the configured GitHub repository with
read-only `gh api --method GET` calls and needs an authenticated `gh`. See
[evidence-lookup.md](evidence-lookup.md).

### `nvrs_vbios`, `nvrs_diff`
`nvrs_vbios` inputs: `image`, `commands` (`devinit`, `rom`, `pmu-groups`, `volt-devices`, `thermal-table`). Without `commands` only `devinit` runs (0.9.1; 0.9.0 ran all five, up to about 1.2 MB); each result names its command.
Runs nvdriver's own Rust transforms built from the configured `nvdriver_src`; each result carries the nvdriver
commit and a separate evidence note and never replaces vbios-lab's decode. `nvrs_diff` inputs: `chip`, `include_identity_conflicts` (default false; the excluded count is in the reply).
Compares shared decoded fields over the corpus and returns agreement counts and every disagreement with image
SHA-12 and both values; it returns no ROM bytes. Every count (`totals`, `fields`, `families`, `family_fields`,
`tables`) keeps out-of-scope rows apart from `agree`/`disagree`: a `pmu.*` value on a family other than GV100 comes
from nvdriver's `gv100_pmu_tables.rs` and is counted as `out_of_scope` (those whose values differ also as
`out_of_scope_values_differ`, listed in `out_of_scope_differences` with classification "out-of-scope family
comparison"). `disagreements` holds in-scope rows only; `count_legend` defines each count. Needs a Rust toolchain for the first build. See
[nvrs-bridge.md](nvrs-bridge.md).

### `nvgpu_hw`, `nv_names_check`
`nvgpu_hw` inputs: one of `name`, `address`, `value`; filters `chip`, `unit`; `limit` (default 100). Searches
the configured NVIDIA nvgpu hardware headers; every match gives chip, unit, header, line, kind (register,
field or value), value and expression. `nv_names_check` inputs: `paths` (required), `chips`. Compares Rust and
C numeric constants in the paths with those headers and returns `source_constants` (how many it read),
`findings` (conflicts), `ambiguous` and `unknown_count` with `unknown_sample` (the first 100) apart. Both need `nvgpu_hw` configured. See [nvgpu-hw.md](nvgpu-hw.md).

### `fw_program_census`
Inputs: `view`, `program_id`, `family`, `section`, `family`/`engine`/`chip`/`opcode_form`/`io_register`/`high_part` filters, `limit`, `offset`, `sources`, `index_path`, `chips`, and `firmware_root`. No arguments returns compact aggregate totals, per-source counts, and discovery guidance; this overview is designed to stay below 4 KiB serialized. Explicit views are `programs` (allowlisted summaries and filters), `families` (counts only), `family` (paged member IDs), `program` (allowlisted identity and section counts), `program` with `section` (paged section rows), `sites` (paged cross-program site summaries), `decode_failures`, and `source_errors`. Each collection page has `offset`, `limit`, `returned`, `total`, and `next_offset`. Empty strings are treated as absent; unknown views and sections return an error naming valid values, and ambiguous program ID prefixes are rejected.

Every summary field is allowlisted. Detail pages are capped at 24 KiB measured as the serialized JSON-RPC response, including the escaped text content; `max_reply_bytes` does not raise this cap (each page says so in `budget_note`). A program is a distinct SHA-256 of Falcon IMEM code bytes alone, not a `fw_vbios_ucodes` payload (code with DMEM data as stored); the overview and the `programs`/`program` views carry `count_definitions`. `decode_failures` counts programs that could not be disassembled at all; undecodable instructions inside a decoded program appear as `??`/`???` opcode forms and `unnamed_sites`, counted by `totals.programs_with_unknown_opcode_forms`. A page may return fewer rows with `budget_shortened: true`; its `page.next_offset` advances by the number actually returned. If one row alone exceeds the cap it is returned as a clipped object with `_clipped`, `original_bytes`, `original_sha256`, `omitted_fields`, and a preview. Fetch full records with `python3 -m vbioslab program-census` or the `program_census` library API. The MCP binding caches one active corpus per server process, keyed by the selected sources, index path, stock chips, firmware root, environment configuration, and decoder stamp; matching pages reuse it instead of reparsing the disk cache or rebuilding the census. Filtered program lists and matching site lists are memoized for page traversal. Family and program sections are sliced before per-row projection.

**Analysis limitation:** in this census version `io_accesses` counts only extracted sites. I/O reads (`iord`/`iords`) are not extracted, so an absent `io_register` match is not evidence that the Falcon does not read that register. Reachable-code coverage is low (median about 13%); an empty filtered result is not negative evidence, including for writes. The binding adds these limitations to I/O-filter replies, site replies, per-program I/O counts, and empty filtered results. This known extraction defect is not repaired by the MCP binding; the opcode histogram may show read instructions that have no corresponding `io_accesses` entry.

## Research tools (`nvx/`)

These run the commands of [nvx/](../nvx/README.md) and return the lines that they print. A reply has `output` (the lines), `lines` (how many there are),
`next_offset`, `state` (`running`, `done`, `failed`, or `lost`: stopped, or the machine restarted) and `exit_code`. A comparison that ran to its end and found differences is `done` with exit code 1 and a `note`. The lookups also give `grades`, the runs give `limits`: what the answer does not prove.

**Jobs.** The server answers one call at a time, so no call waits longer than 45 seconds. A command that needs more goes on by itself, and the reply has
`evidence_status: partial` and a `job`. Ask `research_job` with `action=status` and that id. The same happens when an answer has more lines than `limit`.

**Without setup.** `driver_model` and `vbios_explain` need nothing: the first question unpacks the model (about 200 MB) into `~/.cache/vbios-lab/nvx`. The other
three reply `not_available` with the missing files and the command until `nvx/setup.sh` ran. `NVX_DEPS` names another folder than `nvx/deps`.

### `driver_model`
Inputs: `item` (required), `view` (`show`, `effects`, `causes`, `path`), `to` (only with `path`), `depth` (1 to 6), `relations`, `chip`, `proven`, `limit`. The links
of an item in the model of the stock driver, its firmware, the registers, one VBIOS and nvdriver. Each line has the relation, the other item, the grade and the evidence.
Ids: `reg:0x002140`, `fn:stock:_nv028265rm`, `cmd:pmu:0x0d:0x00`; a part of a name works when only one item has it, else the reply is `partial` with `candidates`.
`proven` leaves out inference. When nothing or more than one item fits, `asked` repeats the question. `path` can take minutes, and does not go through items that more than 200 others use. See [FORMAT.md](../nvx/model/FORMAT.md).

### `vbios_explain`
Inputs: `what` (required: a ROM offset, `rom:0x..`, `reg:0x..`, a field id or a stock function), `limit`. The field that holds the byte, its meaning, the stock
functions that use it, and both directions: where the value comes from and which object fields and registers it reaches. The map is of one image (EVGA GTX 750 Ti
3842-3751, 166,912 bytes) and one start of the driver. The offsets of another image differ: find the field with `vbios_locate` first, then ask by field id.

### `stock_run`
Inputs: `function` (required: `_nv......rm` or an RM control id), `args`, `chip` (`GM107`, `GV100`, `GP102`, `GP104`, `GP106`, `GP107`), `mode` (`run`, `vector`), `before`, `change`, `stage`, `rom`, `assume`, `limit`.
Starts the stock driver offline in a world made from a recorded trace, calls the function and prints its return value, register reads and writes in order, the object
fields that it wrote, and which reads had no recorded value. `change` (`{"0x2140": "0x1"}`) runs it twice and prints the difference. The first run on a chip builds
the world (about 5 minutes for GM107, 10 for GV100, then kept in `~/.cache/nvx`); a second call in that time gets the id of the running job. All results are `[E]`.
`rom` puts the VBIOS file of another GM107 card on the registers of the recorded one; the reply is labelled MIXED.
`assume` (`{"0x21c04": "0x1"}`) gives a value to a register that the trace does not have.

**Pascal** (`chip` `GP102`, `GP104`, `GP106`; not with `mode: "vector"`): the world is the public Tesla P40 recording with the VBIOS of `rom`, which every chip
but a P40's needs. For another board than a P40 the chip and PCI ids are written in and the reply says MIXED, with what comes from the P40 and what from the VBIOS. It needs
`deps/p40/trace.txt.gz` ([nvx/README.md](../nvx/README.md#pascal-the-driver-with-a-vbios-that-you-choose)). A reply that rests on a failed initialiser says `NOT A NORMAL ANSWER`.
**`GP107` (GTX 1050, GTX 1050 Ti) does not work yet**: the chip is accepted for work on the tool, and each reply says `GP107 DOES NOT WORK YET`. Do not use it as evidence.

The whole start is the evidence for a refusal: leave `stage` out. `stage: "attach"` with `before` is the fast way (about 15 seconds) for a control that needs only
a few objects, but you must name their initialisers. For the InfoROM controls:

    {"function": "0x2080014b", "args": ["buf=0x44424f,0"], "rom": "K2200.rom", "stage": "attach",
     "before": ["_nv060116rm gpu OBJVBIOS", "_nv059940rm gpu OBJVBIOS", "_nv037356rm gpu OBJINFOROM"]}

A buffer is a list of little-endian 32-bit words. 0x2080014b takes a tag of three letters (`OBD` = 4f 42 44 = 0x44424f) and answers with the version in byte 3
and the number after the point in byte 4: `[0x0]=0x144424f, [0x4]=0x1 (1 byte)` is version 1.1.

### `pmu_handler`
Inputs: `what` (required), `view` (`request`, `facts`), `request`, `set_bytes`, `explore`, `limit`. `request`: the firmware's handler of UNIT/FUNCTION runs with the
given request; the reply lists the request bytes that it read, compared, copied by DMA or wrote. `facts`: every path of one PMU function, checked against random runs;
needs the firmware list (`research_job` with `kind=firmware_census`, once). All results are `[E]`.

### `research_job`
Inputs: `action` (required: `start`, `status`, `stop`, `list`), `job`, `kind`, `tree`, `chip`, `ref`, `harness`, `firmware`, `offset`, `limit`. One long job runs at a time; the
results stay in `~/.cache/vbios-lab/jobs` for 14 days (`folder` in the reply). The kinds:

| `kind` | What it does | Inputs |
|---|---|---|
| `compare_controls` | runs the RM controls of an nvdriver tree and of the stock driver, and lists the different replies (9 minutes with the V100 VBIOS of nvx/README.md, else more than 30) | `tree`, `chip` |
| `replay_requests` | the same for requests that CUDA, Vulkan, OpenGL and nvidia-smi were recorded to send | `tree`, `chip`, `ref` (what got worse since) |
| `compare_graphics` | compares the register writes of nvdriver's graphics setup with those of the stock driver | `tree`, `ref`, `harness`, `firmware` |
| `vbios_map` | records the driver's start again and makes the VBIOS map from it (30 minutes, 1 GB) | none; needs the index of nvx/README.md |
| `firmware_census` | lists the firmware images of the driver file (3 minutes) | none |

`tree` is a folder with nvdriver's source: its code is built and run, so give only a tree that you trust. A difference is a question, not a fault of nvdriver.
