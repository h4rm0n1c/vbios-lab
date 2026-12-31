# Falcon firmware inspection

The firmware MCP module is read-only. `fw_list` and `fw_info` return descriptor
metadata, sizes, and SHA-256 hashes. `fw_disasm` returns disassembly text for a
caller-selected source range of at most 512 bytes.

## MCP tools

- `fw_list(source="stock", chip=...)` with a chip from GM107 to GP108 lists its PMU image ([below](#the-pmu-images)).
- `fw_list(source="stock", chip="GV100"|"GP104")` inventories packed stock
  firmware carried by the configured 580.178.04 kernel object. The existing
  `tools/extract_gv100_firmware.py` performs object hash validation and selects
  the stock descriptors; its NVRSFW01 container is staged in the system temporary directory.
- `fw_list(source="stock", chip="TU102"|"TU116"|"GA100"|"GA102")` reads the
  corresponding 580.178.04 GSP-RM bootloader and SEC2 booter payloads checked
  into configured `nvdriver_src`. It reports RISC-V descriptor offsets or
  booter signature/load-header locations from `gpu/gsp_ucode.rs` and the
  extractor's `nvfw_bin_hdr` layout.
- `fw_list(source="vbios", image=...)` lists BIT 'p' Falcon images in one ROM.
- `fw_info(source="stock", chip=..., image=...)` selects a stock record by
  descriptor hex or a unique name and adds related bundle/layout/signature
  records where the extractor records those relationships. `fw_info(source="vbios", image=..., ucode=...)` returns
  each Falcon descriptor and its IMEM/DMEM fields; optional `ucode` selects a
  table row by index, app name/id, or descriptor pointer.
- `fw_disasm(source="stock"|"vbios", chip=..., image=..., offset=0,
  length=64)` disassembles a bounded image-relative range of at most 512 source bytes. Falcon ISA variant is
  included in the response (`fuc5`, `fuc6`, or `riscv64`). LS layout records are metadata; use `fw_layout`.
- `fw_layout(source="stock", chip=..., descriptor=...)` decodes stock `nvfw_ls_desc_v2` PMU and
  `nvfw_ls_desc_v1` SEC2 records through the existing stock extraction API. With `source="split"`, pass
  `descriptor_file` and `layout="legacy"`, `"v1"`, or `"v2"` for Linux-firmware descriptors. The reply includes
  header fields, IMEM rows, IMEM/DMEM counts, `evidence_status` and descriptor provenance. DMEM tuple rows are
  not present in these formats.
- `fw_vbios_ucodes(image=..., offset=0, limit=20)` reports one bounded table page (`limit` max 64), with
  `page.next_offset` when more rows remain. Set `census=true` to
  count application IDs, targets, images, and distinct payload hashes by chip
  family over the configured corpus index. A payload hash covers code and DMEM data (V1: the payload as stored,
  compressed when stored so), so it is not a `fw_program_census` program (code bytes alone); `count_definitions`
  in the reply states both units. For the same chip, application and images, programs <= distinct payloads. The census excludes images flagged
  `identity_conflict` (docs/identity-conflict.md) by default and reports how many;
  `include_identity_conflicts=true` (MCP) includes them.
- `fw_index(chip="GP104", image=...)` builds and caches a full linear Falcon
  index in the system temporary directory (under `vbios-lab-firmware/index/`), keyed by decoded-image SHA-256 and ISA. For GP104 it
  explicitly defaults to `fuc5` (the bounded `fw_disasm` default remains
  `fuc6`); pass `isa="fuc6"` to select the other decoder. The index records
  direct calls/branches, call-target function starts, literal DMEM accesses
  resolved from a base loaded by `mov` or `sethi` in the same straight-line block, unresolved
  dynamic accesses with their original memory expression and any known base,
  immediate loads and their next direct call, and aligned
  data words equal to function starts' IMEM addresses. All PC values are hex byte offsets into
  the decoded image ("Address spaces"). This is a static index: dynamic dispatch and arbitrary
  pointer aliases remain unresolved.
- `fw_xref(chip=..., image=..., address=...)` queries direct references,
  literal DMEM accesses, immediate loads and candidate data words for an
  address. Give `start` and `end` instead to list DMEM accesses whose known base value lies in the
  half-open address range; unresolved accesses can appear when their base is known.

Configure `stock_object`, `nvdriver_src`, `envytools`, and `VBIOSLAB_INDEX` as
for the other local-source tools. Missing local sources produce actionable tool
errors; synthetic parser tests do not need any of them.

## The PMU images

One table (`vbioslab/pmu_images.py`) holds a profile for each PMU image of stock 580.178.04. `fw_list`, `fw_disasm`, `fw_index`, `fw_xref`, `fw_layout` and
`falcon-call` use it; `falcon-call` takes the image of the chip when you name none.

| Chips | Image | Layout record | ISA |
|---|---|---|---|
| GM107, GM108 | `0x114f638` | `0x114f620` | fuc5 |
| GM200, GM204, GM206 | `0x114f668` | `0x114f650` | fuc5 |
| GP100 | `0x114f6c8` | `0x114f6b0` | fuc5 |
| GP102, GP104, GP106, GP107, GP108 | `0x114f698` | `0x114f680` | fuc5 |
| GV100 | `0x114f6f8` | `0x114f6e0` | fuc6 |

Stock chooses the image with slot 0x318 of its Pmu HAL. A test checks each profile against the driver object. The repository has no image.
Not covered: SEC2 of other chips than GP104 and GV100, and the request runner `nvx-pmureq`, which has profiles for GP102 to GP108 and GV100 only.

## The registers behind the firmware's addresses

PMU code reaches registers through I/O ports. Ports 0 to 0xfff are the PMU's own registers: `0x10a000 + port`. Ports 0x1000 to 0x17ff are the thermal and power
block, and the host sees them at **`0x020000 + (port - 0x1000)`**. `0x10b330` in a listing is therefore `0x020330` on the card. An external address
`0x14RRRRRR` is register `0xRRRRRR`.

`fw_xref(register=...)`, `fw_index`, `falcon-call` and `nv_register` give the translation with a `basis`:

- `captured`: read on a card beside the running firmware (GTX 750 Ti: 11 ports; the same address at 0x10bxxx answered 0xbadf1100);
- `documented`: envytools `docs/hw/pm/pdaemon`, `io.rst` and `therm.rst` (GF119 and later);
- `code`: the external form;
- `unknown`: no source. The register is then empty. This is also the answer when the code computes a port from something that is not constant.

## Address spaces

On an LS image the payload is the bootloader followed by the application, and the descriptor's `app_start_offset`
gives the application's position: **IMEM = payload - app_start_offset**. It is 0x100 in the stock GV100 and GP104
PMU images, 0x200 in the Maxwell PMU images and 0x200 in the SEC2 images. The bootloader, below that offset, has its own address: IMEM = payload -
`bootloader_start_offset` + `bootloader_imem_offset`. Tools and library modules do not all use the same space:

| Where | Instruction addresses | `call` / `lcall` / `lbra` operands |
|---|---|---|
| `fw_disasm` | payload offsets (`offset` may be given as IMEM with `space="imem"`) | IMEM (as encoded in the listing) |
| `fw_index`, `fw_xref` | payload offsets | converted to payload offsets where the load address is known |
| `fw_layout` overlay rows | relative to the application | |
| `fw_program_census` | relative to the delimited code section (IMEM for LS application code) | IMEM |
| `vbioslab.fw_dmem` | both: `imem` and `payload_off`, derived from the descriptor | IMEM; `*_payload_off` added where given |
| `falcon-call` | IMEM; `p:0x...` gives a payload offset | IMEM |
| `vbioslab.falcon_exec` | those of the rows the caller passes; pass IMEM-addressed rows | |

**Where the load address is known.** Only for the four stock LS images (GP104 `0x114f698`, `0x1153af0`; GV100
`0x114f6f8`, `0x1153b38`), from their layout descriptors. Replies carry `address_space` (`status`, the descriptor
fields, the rule and the evidence) and `address_note`. For every other record and for the VBIOS Devinit image
`status` is `unknown`: operands are used unconverted, as payload offsets, `space="imem"` is refused, and function
starts and cross-references are right only if that code loads at IMEM 0.

**Inputs and replies.** `fw_xref address` and `fw_disasm offset` are payload offsets unless `space="imem"`. An IMEM
address given to `fw_xref` or `fw_disasm` is taken as the application's. If it is also in the bootloader's range the
reply gives that payload offset as `other_reading`. An IMEM address outside the image is refused, as is `space="imem"`
with `start` and `end`, which are DMEM addresses. A payload address outside the image gets no `code_address`.
`fw_xref` replies give `code_address` in both spaces, `pc_imem` on every hit, `target_imem` on references and
`function_imem` on accesses. `fw_index` gives payload offsets only, with the rule in `address_space`. `data_words`
hold IMEM words (`value`) and name the function's payload offset (`target`). When the address is a function start,
`constants_loaded_as_imem` lists immediates equal to its IMEM address (candidate function pointers).

**Function starts** are payload 0, the application's first byte and entry, and every call target inside the payload.
The listing is linear from offset 0, so bytes that are not code can leave no instruction row at a real target;
those starts are kept and listed in `starts_not_decoded` (3, 2, 20 and 25 of them on GP104 PMU, GV100 PMU, GP104
SEC2 and GV100 SEC2). Instructions and accesses just after such a start can be missing or misread. Data decoded as
code can also give a call that does not exist.

`tools/qualify/fw_address.py` recomputes the starts from `fw_layout` and `fw_disasm` and compares them with
`fw_index`. Before 0.9.3 `fw_index` treated IMEM operands as payload offsets, so `functions`, each access's
`function` and cross-references by function were wrong on the four LS images: rerun earlier results. The index
cache name carries the format (`-v5`) and a digest of the address space, so earlier caches are not read. Before 0.9.7
(`-v4`) a constant built with `mov` and `sethi` was wrong in `constants` and in the addresses made from it.

One `bra` encoding is absolute (envydis `abt`; bytes `f4`/`f5`, then `x & 0x3f == 0x20`) but prints like the others. The
index recognises it by its bytes and converts it. In the four stock images it occurs only in data decoded as code.

`fw_index` and `fw_xref` refuse RISC-V records and records that are not code. For GP104 `fw_index` decodes as `fuc5` and
`fw_disasm` as `fuc6`; on the four stock LS images both give the same instruction boundaries, starts and edges, and 13
to 18 rows print with other names (for example `$s15` and `$xdbase1`).

## Library modules without MCP tools

- `vbioslab.ls_layout`: the layout decoder behind `fw_layout`; its overlay matcher has no tool.
- `vbioslab.fw_dmem`: static DMEM analysis of an LS image: overlay placement table, operand-level DMEM references by
  linear forward taint, and candidate dispatch tables. `fw_dmem.analyze(image_bytes, layout=ls_layout.stock(chip,
  descriptor))`. Placement is refused when it is not unique and monotonic; it is refused on both stock SEC2 images
  (non-monotonic). The dispatch table list is never complete (`complete: false`): a table needs 3 records and two
  adjacent tables are read as one. `unlisted_dispatcher_operands` names the addresses a table-taking dispatcher also
  receives. GP104 PMU: 5 tables listed; 0xd300 (one record) is missing and 0xc930 (two records) is joined to 0xc900,
  which therefore shows 6 records although its call sites pass a count of 4 in `$r12`. GV100 PMU is the same with
  0xe400 and 0xd730 in 0xd700. The `$r12` reading is an observation on these two images; the module does not use it.
- `vbioslab.falcon_exec`, `vbioslab.falcon_unknown`: the experimental executor. Its results are exploratory evidence
  from documented instruction semantics, not hardware behaviour. No tool loads it.
- `python3 -m vbioslab falcon-call` (`vbioslab.falcon_call`): runs chosen functions of a stock PMU or SEC2 LS image
  on `falcon_exec`, from registers, DMEM, I/O and BAR0 replies that the caller gives (`--help`). It is a command, not
  an MCP tool: its reply is [E], an interpreter's result for the given state, and must not read as hardware behaviour.
  An unset register, flag, DMEM byte, port or register stops the run; `outcome` is `returned`, `reached`,
  `firmware_exit`, `step_limit` or `stopped` with the reason, and only `returned` carries a result. The reply lists
  what the run assumed: every value read from the image's initial DMEM, each stub, and each supplied reply.
  Semantics: envytools `docs/hw/falcon` defines most instructions; `lcall`, `lbra`, compare-and-branch and the
  `mpush`/`mpopret` family are not in it and are checked by running the GV100 image's own 64-bit multiply, divide and
  shift against Python. The register order inside an `mpush` block cannot be seen this way; it comes from the task
  frame that stock's PMU firmware builds by hand ($r0 at the highest address; before 0.9.7 the order was the opposite
  one). Everything else that runs is named in `instructions_without_a_semantic_check`. Not modelled: interrupts, the scheduler, overlay loading,
  other tasks.

## Evidence labels and field limits

Stock descriptor selection, source-object identity, packed sizes, compression
flags, and stored hashes are from
`nvdriver/tools/extract_gv100_firmware.py` (`main`, `descriptor`,
`pack_container`) and the script's required 580.178.04 object SHA-256. This is
stock-derived static extraction; it does not claim that stock loaded every
selected candidate on every device. Bundle/tag role names are labels from the
extractor's comments and are not all independently confirmed as runtime loads.

GSP records come from the `580.178.04` payload files named by
`nvdriver/src/nvidia/src/gpu/gsp_ucode.rs`; their role and descriptor/signature
offsets follow that module's comments and `tools/extract_gsp_boot_ucode.py`
container layouts. They are version-pinned source payloads rather than byte
selections from the proprietary `stock_object` (the extractor notes that the
closed object strips the GSP bindata symbols).

BIT 'p' and Falcon table layout fields are marked public-layout and follow
envytools `nvbios/p.c`: BIT 'p' v2 dword 0 points to Falcon table v1; each record
has application ID, target ID and descriptor pointer; V1 descriptor fields are
the twelve dwords at offsets 0x00..0x2c. App 5 / target 0 V2 descriptors use
nvdriver `ga10x_gsp.rs::parse_fwsec_v2`: flagged header, 60-byte descriptor,
IMEM/DMEM ranges and interface offset. The stock parser says signatures are
embedded in that image. V3 FWSEC descriptors, where present, use the
stock-derived `ga10x_gsp.rs::parse_fwsec` layout and expose their separate
signature range and firmware IDs. Container address resolution uses
`vbioslab/container.py` and token discovery uses `vbioslab/bit.py`. On GV100,
Devinit descriptor selection and payload bounds are additionally checked by
`nvdriver/src/nvidia/src/gpu/vbios_devinit.rs::parse_devinit_from_rom` through
the existing Rust bridge. Public app names currently include PRE_OS (1) and
DEVINIT (4), and target PMU (1). FWSEC (5) comes from the NV driver's
`ga10x_gsp.rs` consumer because envytools does not name that application ID;
unknown IDs stay numeric with an UNKNOWN label.

The tool exposes the data present in the Falcon descriptors and extractor
manifest. It does not infer secondary image tables or boot vectors from
unrelated records. Falcon v5/v6 code uses envydis (`fuc5`/`fuc6`); RISC-V code
uses LLVM's `llvm-objcopy` and `llvm-objdump` to wrap the requested byte range
as an ELF section and disassemble it as RISC-V 64-bit. Configure
`llvm_objcopy` and `llvm_objdump` paths if the versioned `llvm-objcopy-19` and
`llvm-objdump-19` executables are not on `PATH`.

The census deduplicates corpus entries by the existing `corpuslib.unique`
identity rule and separates missing BIT, BIT without 'p', BIT 'p' v1 and
Falcon-table images. It reports table shapes, populated and empty descriptor
counts, descriptor versions, payload availability, and how many table pointers
use the expansion delta. It counts only app IDs present in BIT 'p'; it does
not claim this is the full set of firmware uploaded by a running stock driver.

## Reusable program census

`fw_program_census` builds an inventory across the configured VBIOS index, supported stock descriptors, and `/lib/firmware/nvidia` (or a configured firmware root: `--firmware-root` or `VBIOSLAB_FIRMWARE_ROOT`). Results are cached under `VBIOSLAB_PROGRAM_CACHE` (default `~/.cache/vbios-lab/program-census`); `--no-cache` bypasses the cache. The CLI is `python3 -m vbioslab program-census [--source vbios|stock|firmware]`; repeat `--source` to select multiple inputs, use `--index` for an inventory path, `--chip` to select stock chips, `--firmware-root` to select Linux firmware, and `--out` for JSON output. `--program-id`, `--family`, `--opcode-form`, `--io-register`, and `--high-part` query the census and return matching programs and sites.

Program IDs are short prefixes of SHA-256 over the extracted code section; that digest is the program's identity, so payloads that differ only in DMEM data, compression, descriptor or image are one program (`fw_vbios_ucodes` census counts those as different payloads). Whole-image hashes and payload bytes are not returned. BIT 'p' V1 code is delimited by `imem_load_size`, with `dmem_offset` / `dmem_load_size` delimiting following data; V2/V3 code is the parser's `imem_load_size` segment (V3 signatures are outside it). Stock code uses record-specific paired-loader, image, or code-size fields. The bootloader parser recognizes recurring GR `*_bl.bin` shapes and labels inferred boundaries as heuristic. Each context exposes segmentation confidence and its boundary fields.

Reachability is recursive descent from descriptor entry points, following direct calls/branches and fallthrough; unknown indirect control flow is unresolved. Constant propagation is a small Falcon register analysis that intersects constants at CFG joins and kills register constants across calls. Opcode forms are normalized mnemonics, not semantic instruction equivalence. Similarity families are connected components of reachable normalized five-form Jaccard similarity at 0.65, constrained to equal ISA and engine sets. Identical code is one program (a duplicate); a multi-program family means shared ancestry under that heuristic; different families are independent only under this test, not a claim of historical independence.

Cache entries contain output metadata/sites only, keyed by source metadata, code-section digests, algorithm/schema version and envydis build identity. Source statistics are returned after the requested inputs are collected. If a requested prerequisite is unavailable (for example, the VBIOS index, stock object, or built envydis), the census call fails with a named error before producing statistics. Once collection succeeds, envydis failures are listed per program instead of being counted as decoded.
