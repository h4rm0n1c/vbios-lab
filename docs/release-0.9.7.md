# vbios-lab 0.9.7 release notes

## What was wrong

**1. `sethi` in the Falcon interpreter.** `sethi` sets the high 16 bits of a register. envydis prints its operand already
shifted (`sethi $r12 0x20000`), and the interpreter shifted it again. So the high half became 0, without any message. A
constant of 64 KiB or more that is built with `mov` and `sethi` was wrong: 0x2fb12 became 0xfb12. `sethi` with 0 was right.
Wrong since the interpreter exists (0.9.0).

**2. The order of the registers in `mpush` and `mpop`.** The interpreter saved `$r0` at the lowest address. Stock's own
firmware shows that it is at the highest. A `mpush` with its own `mpop` gives the same registers in both orders. Only code
that looks into the saved block, or that builds one by hand, got a wrong value. Wrong since 0.9.0.

**3. `sethi` in the static tools.** `fw_index`, `fw_xref` and `fw_program_census` took the operand of `sethi` as the whole
constant and lost the low half that `mov` had set. So `mov $r9 0x1178` with `sethi $r9 0x0` gave address 0. Wrong since
0.8.0 (`fw_index`, `fw_xref`) and 0.9.0 (`fw_program_census`).

**4. `fw_program_census`** also wrote the result of a three-operand `add`, `sub`, `and`, `or` or `xor` with an immediate
into its source register, and the destination kept its old value.

**5. Old register values in the static tools.** `fw_index`, `fw_xref` and `fw_program_census` kept the old value of a
register after some instructions that write it, for example `mulu`, `sar`, `pop` and `mpop`. `fw_program_census` also
took `mov b8` and `mov b16` as a copy of all 32 bits, took `clear b8` and `clear b16` as 0, and could give an address above
32 bits. Wrong since 0.8.0 (`fw_index`, `fw_xref`) and 0.9.0 (`fw_program_census`).

Two instructions that stopped a run are new: `mulu` and `muls` with one register and an immediate, and `ld`/`st` with `$sp`
and an index register.

## What to rerun

- **`falcon-call`** and **`memseq run`** (0.9.5, 0.9.6), and programs that use `vbioslab.falcon_exec` (0.9.0 to 0.9.6): rerun
  a result if the code that ran has a `sethi` with an operand other than 0. `fw_disasm` shows it. Firmware uses it for
  addresses above 64 KiB (code of tasks and callbacks), for register addresses with high bits and for masks. The same is
  true for code that reads or builds the block of a `mpush` or `mpop` itself, for example the first frame of a task, and
  for code with a `mpopadd` or compare and branch of the kinds under "Changes that a caller can see".
- **`fw_index`, `fw_xref`, `fw_program_census`** (up to 0.9.6): rerun results that name an address, a register or a
  constant, and results that say that an address is not used.
- The table comparison of `memseq` (`read`, `compare`) and all VBIOS tools do not use this code: nothing to rerun.

## How it is tested now

`tests/test_falcon_immediates.py` decodes the bytes itself and compares the result with the operation in envytools
`docs/hw/falcon`, with edge values. `xcld`, `xcwait`, `itlb`, `ptlb`, `vtlb` and `sleep` are not in it: they are tested
with rows written by hand. With the code of 0.9.6 it fails for `sethi`, `mpush`, `mpop`, `mpopadd`, compare and branch,
and the two forms that are new. The README lists what is tested and what is not ("Falcon instructions: what is tested").

## Changes that a caller can see

- The default of `mpush_reverse` in `falcon_exec.Falcon` is now `True`.
- An operand of `sethi` that is not a shifted 16-bit value stops the run. Rows written by hand in the old form
  (`sethi $r1 0x2`) must be changed to `sethi $r1 0x20000`.
- `mpopadd` and `mpopaddret` leave `$sp` a multiple of 4.
- A compare and branch stops the run for a byte compare with a 16-bit immediate, and for an immediate that is narrower
  than the compare and has its top bit set. A row written by hand gives the width of its immediate with `immediate_bits`,
  or by its size (4 or 6 bytes); without either, both widths must be allowed.
- `fw_index` and `fw_xref` list negative constants of `mov`, as 32-bit numbers. They give no constant for a `sethi` whose
  low half is not known.
- `clear b32` gives the value 0 in `fw_index` and `fw_xref`, so more addresses are resolved.
- The static tools give no value for a register after an instruction that can write it and whose result they do not
  compute, and for any register after `call`, `trap`, `iret`, `mpopret`, `mpopaddret` or an instruction without a name.
- `fw_program_census` now follows a read value through arithmetic in place, so it can list more
  `read_derived_data_accesses`.

## Upgrade from 0.9.6

1. **Corpus inventory: rebuild** (the version stamp changes). See README "Upgrade an existing installation".
2. The Falcon index (now `-v5`) and the program census rebuild by themselves.
3. The stock call-site index (schema 9), stock HAL and evidence caches are kept.
4. Restart the server (reconnect the client).

## Known limitations

- The interpreter is not compared with a card.
- No document says how a compare and branch extends its immediate. The run stops for every immediate that is narrower than
  the compare and has its top bit set, also where both extensions would give the same result, and for a byte compare with
  a 16-bit immediate; see the README.
