# vbios-lab 0.10.1 release notes

The changes are in `nvx/nvx-exec` and in the MCP tool `stock_run`, which uses it, and one is in `vbios_select` and `vbios_census`. Each one comes from a run that went wrong in real work.

## Answers that could be wrong

- **A refusal after a failed start.** When some of the driver's initialisers failed, a control could answer "not supported" only for that reason.
  The reply now says `NOT EVIDENCE OF A REFUSAL`, with the objects that failed and those that the driver deleted during its start.
  It says the same when the driver has no VBIOS image, or one from a file that is cut off, and when `--stage` left out a part of the start.
- **`--assume REG=VALUE`, `--perturb`, `--set`.** REG is hexadecimal and VALUE was decimal without `0x`, so `e208=600` became 0x258.
  A value of more than one digit without `0x` is now an error that shows both ways to write it. The MCP tool `stock_run` had the same fault in `change`; it now
  refuses such a value (`change` and `assume`) before a run starts.
- **Memory that the driver never wrote.** The model fills new memory with 0xcccccccc, and the reply showed it like a value.
  It now reads `NEVER WRITTEN`. A word with only some such bytes gets a note.
  Bytes that the caller put in the buffer do not.
- **The last bytes of a reply.** When the size of a reply was not a multiple of 4, its last 1 to 3 bytes were not shown. RM control 0x2080014b (5 bytes)
  showed the version of an InfoROM object without the number after the point. These bytes now follow with their count.
- **Long replies.** After 24 words the reply was cut with `...`. It now shows as many words as `--max` (40), and says how many more there are.
- **No VBIOS.** When stock did not take the VBIOS image, only `--verbose` said so. The first line of each reply now says `NO VBIOS`.
- **A register in the PROM window.** With `--rom`, a value for such a register (`--perturb`, `--assume`) was accepted and not used. It is used now.
- **`--diff`** did not show the reply. It now shows the buffers of both runs when they differ.
- **`stock_run` with `mode: "vector"`:** `change` gave an error of the command line. It works now, and `before` is refused with the reason.
- **`has:inforom`** (`vbios_select`, `vbios_census`) found no image. It now finds those with a located InfoROM.
- **A damaged trace.** A cut-off `.gz` or `.xz` file, or a PCIDEV line that is not complete, now gives an error that names it.

Rerun a result of 0.10.0 if it was a refusal in a world with failed initialisers, if a value for a register was written without `0x`, if the size of
the reply is not a multiple of 4, if `--stage` left out a part of the start, or if it used `has:inforom`.

## New

- **`--rom FILE` without `--trace`:** the VBIOS of another GM107 card on the registers of the recorded GTX 750 Ti. The reply is labelled MIXED:
  a value that comes from the board's own registers is that of the recorded card. The PROM window shows the whole file, and register e208 has the
  place of the image in it. A file that is not of a GM107 card, has no image, or ends inside its first image is refused; one that ends later is
  marked INCOMPLETE. `stock_run` has the same as `rom`, and `assume`.
- **`--trace` reads the compact form** of our own recordings (`r OFFSET VALUE`, after one PCIDEV line), also `.xz`.
  `recordings/gm107-start/trace.txt.xz` now has that line.
- **Progress:** a start that takes longer than 15 seconds says on stderr what it does.
- **`objects --stage`,** and a list of the objects that the driver deleted during its start.
- All missing PCI facts of a trace come in one message.

## Compatibility

Worlds that 0.10.0 stored are not used; the first run builds a new one (about 5 minutes).
