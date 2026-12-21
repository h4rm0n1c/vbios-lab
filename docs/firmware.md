# Falcon firmware inspection

The firmware MCP module is read-only. `fw_list` and `fw_info` return descriptor
metadata, sizes, and SHA-256 hashes. `fw_disasm` returns disassembly text for a
caller-selected source range of at most 512 bytes.

## MCP tools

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
  data words equal to function starts. All PC values are hex byte offsets into
  the decoded image. This is a static index: dynamic dispatch and arbitrary
  pointer aliases remain unresolved.
- `fw_xref(chip=..., image=..., address=...)` queries direct references,
  literal DMEM accesses, immediate loads and candidate data words for an
  address. Give `start` and `end` instead to list DMEM accesses whose known base value lies in the
  half-open address range; unresolved accesses can appear when their base is known.

Configure `stock_object`, `nvdriver_src`, `envytools`, and `VBIOSLAB_INDEX` as
for the other local-source tools. Missing local sources produce actionable tool
errors; synthetic parser tests do not need any of them.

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
