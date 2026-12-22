# vbios-lab 0.9.3 release notes

## Correction: `fw_index` and `fw_xref` addresses on stock LS images

In 0.9.2 and earlier, `fw_index` and `fw_xref` reported the target of a call or an absolute branch as the encoded IMEM
address, but labelled and compared it as a payload offset. The four stock LS images start with a bootloader, so the
two differ:

| Image | payload offset = IMEM address + |
|---|---|
| PMU: GP104 `0x114f698`, GV100 `0x114f6f8` | 0x100 |
| SEC2: GP104 `0x1153af0`, GV100 `0x1153b38` | 0x200 |

**Wrong in 0.9.2 on these images:** function starts, call and absolute branch targets, the `function` given for each
register access, and the cross-reference of an address given as a payload offset.

**Not affected:** the register, the payload offset and the instruction of an access; relative branches; `fw_disasm`
listings; `fw_layout`; all VBIOS tools.

Check a result only if it used a function start, a call target or a "containing function" from these two tools.

Now targets are converted with the image's own layout descriptor. `fw_xref` and `fw_disasm` accept `space=imem`. An
address with two possible readings reports the other one. When no descriptor gives the base (VBIOS and GSP images), the
reply says that the base is unknown.

## Input that is refused

`fw_index` and `fw_xref` refuse RISC-V images, stock records that are not code (signatures, descriptors), an LS layout
with a non-zero `app_imem_offset`, and a range with `space=imem`. 0.9.2 answered some of these with a normal-looking
reply.

## What this release adds

- **P-state 4.0 entries** (`vbios_profile`, `operating_points.pstate.entries`): PCIe speed and clock frequencies. The
  two public readers of the PCIe field disagree; both values are given when they differ. This is a table reading, not a
  link capability or a running clock.
- **FLL table** (`vbios_profile`, `fll_table`): the NAFLL parameters K, M and P, from the public layout.
- **Library only, no MCP tool:** an experimental Falcon executor and `fw_dmem`. No result of the executor has been
  compared with hardware.

## Fixes

- The envydis `CB` marker was counted as a code byte. `fw_program_census` gains reachable code in 9 of 70 programs and
  loses none.
- `vbios_profile` lists a null section as `absent`, not `present`.

## Upgrade from 0.9.2

1. **Corpus inventory: rebuild** (the version stamp changes). Use the command in README "Upgrade an existing
   installation", over all roots.
2. `fw_index` and program census caches have new names and rebuild themselves.
3. The stock call-site index, stock HAL and evidence caches are kept.

## Known limitations

- `isa` selects the fuc5 or fuc6 instruction names. The default is fuc5. On the LS images 13 to 18 rows have other names
  with fuc6; starts and edges are the same.
- Calls through a register are listed as unresolved.
- `fw_dmem` lists its dispatch tables as incomplete.
