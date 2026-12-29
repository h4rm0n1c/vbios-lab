# OBJVBIOS BIT field map — 2026-12-17

The JSON preserves the earlier confirmed rows and adds every dword index 0–80 for P v2's largest `81d` branch. Indices with no destination in the stock parser store sequence have `objvbios_offset: null` and evidence `I`; mapped stores are `D`. The `size_ladder` array is attached to the P v2 field-index-0 row; each entry has numeric `min_size` (bytes) and a format whose leading count is the number of dwords. Size `0x9c` selects `39d`.

P v2 payload dwords 0–4 map to `+0x3b4`, `+0x3f4`, `+0x3f0`, `+0x3b8`, `+0x3b0`. Names use `vbios-lab/vbioslab/bit.py` P v2 names where available; standard BIT names were cross-checked against `nvdriver/src/nvidia/src/gpu/rom_bit.rs`.

## Getter sweep

Read-only Ghidra batch decompilation covered 124 functions: all `_nv0600*` accessors from `0x063cb050` through `0x063d3d20`, plus every function symbol found in `0x063cc000..0x063d1000` (the range sweep reached `_nv037435rm` at `0x063d08f0`). Each mapped field row lists confirmed readers. `expansion_adjusted` records whether the getter compares the field against `OBJVBIOS+0x1250` and adds `OBJVBIOS+0x124c`; `null` means no reader was found in this sweep. The shared expansion metadata offsets `+0x124c` and `+0x1250` are not listed as table-field leads.

Getter leads read offsets absent from the field rows:

- `0x178`: _nv060136rm (0x063cf080)
- `0x2e8`: _nv060207rm (0x063ce230), _nv060208rm (0x063ce250), _nv060209rm (0x063ce210)
- `0x2f8`: _nv060086rm (0x063d3b90)
- `0x310`: _nv060003rm (0x063cb090)
- `0x314`: _nv060003rm (0x063cb090)
- `0x318`: _nv060003rm (0x063cb090)
- `0x31c`: _nv060003rm (0x063cb090)
- `0x320`: _nv060003rm (0x063cb090)
- `0x324`: _nv060003rm (0x063cb090)
- `0x348`: _nv060059rm (0x063cb110)
- `0x35c`: _nv060054rm (0x063cb130)
- `0x360`: _nv060053rm (0x063cca20)
- `0x3a4`: _nv060055rm (0x063cb210)
- `0x3a8`: _nv060055rm (0x063cb210)
- `0x3ac`: _nv060055rm (0x063cb210)
- `0x3c4`: _nv060100rm (0x063cc3e0)
- `0x51c`: _nv060090rm (0x063cf6f0)
- `0x52c`: _nv060037rm (0x063cca70)
- `0x530`: _nv060037rm (0x063cca70)
- `0x538`: _nv060037rm (0x063cca70)
- `0x54c`: _nv060005rm (0x063ce270)
- `0x564`: _nv060089rm (0x063ce280)
- `0x565`: _nv060089rm (0x063ce280)
- `0x566`: _nv060089rm (0x063ce280)
- `0x567`: _nv060089rm (0x063ce280)
- `0x568`: _nv060089rm (0x063ce280)
- `0x569`: _nv060089rm (0x063ce280)
- `0x56a`: _nv060089rm (0x063ce280)
- `0x56b`: _nv060089rm (0x063ce280)
- `0x56c`: _nv060089rm (0x063ce280)
- `0x56d`: _nv060089rm (0x063ce280)
- `0x56e`: _nv060089rm (0x063ce280)
- `0x56f`: _nv060089rm (0x063ce280)
- `0x570`: _nv060089rm (0x063ce280)
- `0x571`: _nv060089rm (0x063ce280)
- `0x574`: _nv060089rm (0x063ce280)
- `0x578`: _nv060089rm (0x063ce280)
- `0x579`: _nv060089rm (0x063ce280)
- `0x57a`: _nv060089rm (0x063ce280)
- `0x57b`: _nv060089rm (0x063ce280)
- `0x57c`: _nv060089rm (0x063ce280)
- `0x57d`: _nv060089rm (0x063ce280)
- `0x57e`: _nv060089rm (0x063ce280)
- `0x57f`: _nv060089rm (0x063ce280)
- `0x580`: _nv060089rm (0x063ce280)
- `0x581`: _nv060089rm (0x063ce280)
- `0x582`: _nv060089rm (0x063ce280)
- `0x583`: _nv060089rm (0x063ce280)
- `0x584`: _nv060089rm (0x063ce280)
- `0x585`: _nv060089rm (0x063ce280)
- `0x586`: _nv060089rm (0x063ce280)
- `0x587`: _nv060089rm (0x063ce280)
- `0x588`: _nv060089rm (0x063ce280)
- `0x589`: _nv060089rm (0x063ce280)
- `0x58c`: _nv060089rm (0x063ce280), _nv060138rm (0x063cec90)
- `0x90f`: _nv059933rm (0x063cce80)
- `0x921`: _nv060106rm (0x063cdf70)
- `0x929`: _nv059933rm (0x063cce80)
- `0x92b`: _nv059933rm (0x063cce80)
- `0x94c`: _nv059933rm (0x063cce80)
- `0x970`: _nv060032rm (0x063cefe0), _nv060107rm (0x063ccae0)
- `0x991`: _nv059933rm (0x063cce80)
- `0x994`: _nv059933rm (0x063cce80)
- `0xc9c`: _nv059933rm (0x063cce80)
- `0xd70`: _nv059933rm (0x063cce80)
- `0xf44`: _nv060031rm (0x063ce200)
- `0xf48`: _nv060034rm (0x063ce160), _nv060035rm (0x063ce1b0), _nv060052rm (0x063ce150)
- `0xfc0`: _nv060004rm (0x063cb050)
- `0x20c8`: _nv059933rm (0x063cce80), _nv060172rm (0x063ccb70)
- `0x20d8`: _nv060106rm (0x063cdf70), _nv060107rm (0x063ccae0)
- `0x20e8`: _nv060172rm (0x063ccb70)
- `0x2120`: _nv059933rm (0x063cce80)
- `0x6bdd`: _nv059933rm (0x063cce80)

## Remaining limits

This is not yet the complete parser map: BIT `I` v1/v2, `S` v1/v2/v3, `M` v1, and delegated `D`, `d`, `p`, `u`, and other token handlers remain incomplete. The getter sweep covers the specified address neighborhood and `_nv0600*` accessor cluster; it is not an exhaustive decompilation of the full binary.

## BIT C v2 stock-store correction — 2026-12-18

Read-only Ghidra disassembly of `_nv037435rm` shows the C v2 unpack branch and common store sequence at 0x063d222b–0x063d2284 [D]. It writes payload dword 0 to OBJVBIOS+0x36c and skips payload dword 1 (+4). Qword loads from RBP+0xd4, +0xdc, +0xe4, +0xec and +0xf4 are stored at OBJVBIOS+0x374, +0x37c, +0x384, +0x38c and +0x394. Their upper dwords land at +0x378, +0x380, +0x388, +0x390 and +0x398. Thus payload dwords 2 onward map contiguously from OBJVBIOS+0x374.

Stock selects these C v2 unpack counts: 6d for 24–27 bytes, 7d for 28–31, 8d for 32–43, 11d for 44–47, and 12d for 48+ bytes. Each format uses the same store sequence, restricted to its unpacked dword count. The map now represents each field dword separately, including dword 1 as unstored (`objvbios_offset: null`).

The C v1 rows of that date were wrong; see the next section.

The older 52,897/52,897 corpus check compared map values against `bit.py` by field name and did not independently validate stock destinations. The revised regression verifies the C v2 stock destination layout in addition to 51,117 named field comparisons across 1,210 images.

## BIT C v1 correction (0.9.8, 2026-12-29)

The names of the C v1 rows came from counting the letters of the format, not from the offset in the token. In
`_nv037435rm` (0x063d2405 to 0x063d2427) [D] a 16-byte token (`2d4w`) stores the word at +8 (PLL information) at
OBJVBIOS+0x36c and the word at +14 at OBJVBIOS+0x370. Stock reads the words at +10 and +12 and the script pointer, but no
proven field holds them: `objvbios_offset` is null [I]. The word at +14 is the noise-aware PLL table: its only getter
`_nv060051rm` feeds `_nv000300rm`, which reads clock domains and MHz. Before 0.9.8 `vbios_objvbios` gave the PLL pointer at
+0x370 and called the word at +14 `fifo_table_ptr`.
