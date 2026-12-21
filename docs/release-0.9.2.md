# vbios-lab 0.9.2 release notes

## What this release adds

- **`fw_layout`: NVIDIA LS layout descriptors.** It decodes the legacy (652-byte `nvfw_ls_desc`), v1 and v2 (fixed
  and extended) descriptor forms of the stock 580.178.04 firmware and of linux-firmware split descriptors. The layout
  is identified from the structure. It is never assumed. Each reply states `layout_basis`:
  - `stock record table`: the stock object's own record says which layout it is;
  - `independently verified`: a known split descriptor (by SHA-256) whose loader in nouveau is cited;
  - `auto`: exactly one layout fits the bytes;
  - `caller`: the caller named the layout, and the reply says what could not be checked.

  `auto` refuses when more than one layout fits (for example an all-zero record or a full fixed array). A layout
  named by the caller that the bytes contradict is refused. Controls: the 17 linux-firmware split descriptors and the
  4 stock records. The public GV11B PMU descriptor, not used to design the checks, decodes as legacy, and v1/v2 are
  refused.
- **Overlay matcher** (`vbioslab/ls_layout.py`, a library, not an MCP tool) with shuffled and size-matched negative
  controls.
- **`fw_vbios_ucodes` pages** its table (default 20 rows, at most 64). `fw_info` no longer reports a GSP layout hint
  for records without descriptor fields, and `fw_disasm` points LS layout records at `fw_layout`.

## Cache names include the schema

0.9.0 and 0.9.1 wrote the stock call-site index to the same file name with different schemas, so running one version
could replace the other version's index without either server noticing. Caches that more than one version shares now
carry their schema in the name: the call-site index (`<sha>.schema8.json`), the stock HAL form manifest, the GitHub
cache and the stock symbol map. A file with the same schema under the old name is adopted by copy. A file with another
schema is never rewritten.

To keep a production server apart from development checkouts, point it at its own caches with `VBIOSLAB_INDEX` and
`VBIOSLAB_CALLSITES_CACHE`.

## Tests

The call-site retrieval tests no longer depend on what the user's cache holds. When the user's index is not prepared,
they skip with a named reason, and synthetic-index tests always cover refusal and paging.

## Upgrade from 0.9.1

1. **Corpus inventory: rebuild** (the version stamp changes). Use the command in README "Upgrade an existing
   installation", over all roots.
2. **Stock call-site index: no rebuild.** A schema-8 index written by 0.9.1 is adopted by copy on first use.
3. The program census, stock HAL and evidence caches are kept or rebuild themselves as in 0.9.1.

## How this release was qualified

The frozen harness (`tools/qualify/qualify.py`) ran over the real MCP server on the committed candidate 2778752: 191
PASS and 1 FAIL. The FAIL was the envytools gate tree, which had `envydis` but not `envyas` built (an environment fault,
not a code fault). After `envyas` was built, the hermetic part passed 5/5: 742 tests without a configuration, 827 with
the stock object and sources configured, no access to the user's cache or configuration, and toolchain isolation. The
release commit changes only the version and these notes.

## Correction to the 0.9.1 notes

docs/release-0.9.1.md says the measured inventory sent "87 requests on both versions". It sent 87 requests to 0.9.1 and
83 to 0.9.0: 4 inputs exist only in 0.9.1.

## Known limitations

The items deferred at 0.9.1 remain deferred. The Falcon execution work is not in this release.
