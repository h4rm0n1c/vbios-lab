# The joined model: items, links, grades

`model.sqlite` (unpacked by `setup.sh`; SQLite) has a snapshot of 27 Dec 2026 of stock driver 580.178.04, its firmware images, the registers,
the VBIOS reads and nvdriver at commit e018e0db51b3. `nvx-model` reads it, and `nvx-model build`
makes it again with the importers in this folder (README.md, "Building the model again").

## Tables
- `node(id, kind, name, grade, attrs, importer)`: one row for each importer that knows the item. `grade` is that of the name.
- `link(src, rel, dst, grade, proof, chips, importer)`: `proof` says where to look: function + offset, file + line, or a run.
- `built`: the importers. `stock_*` read the driver, `fw_*` its firmware images, `nvrs` the source of nvdriver.

## Grades
| grade | meaning | counts as |
|---|---|---|
| D | read from the file itself: code, table or data | proven |
| E | seen when stock's code ran offline | proven for that run |
| O | seen on a card, in a recording | proven for that card |
| P | a public name or source | proven |
| I | inferred | not proven; `--proven` leaves these links out |

A proven link says that the code does this. It does not say what a card does with it. A name of grade D can be a sentence: what two
readers, who did not see each other's answer, found in the whole body of the function.

## Items
`fn:IMAGE:NAME`, `obj:IMAGE:CLASS`, `field:IMAGE:CLASS+0xOFF`, `dmem:IMAGE:0xADDR`, `io:UNIT:0xPORT`, `icall:IMAGE:0xADDR` (indirect call), `img:IMAGE`,
`reg:0xADDR` (6 digits), `ctrl:0xID`, `cls:0xID`, `mthd:0xCLASS:0xMTHD`, `cmd:UNIT:0xUNIT:0xFUNC`, `slot:CLASS+0xOFF`, `vb:TABLE`, `irq:UNIT`.
IMAGE is `stock` (addresses as Ghidra shows them for nv-kernel.o_binary), `nvrs` or a firmware image, for example `pmu.gp102.0x114f698`: unit, first chip,
place of its record in the driver file. A field belongs to a class, not to one object.

## Links
The source acts on the target: `calls`, `may_call` (indirect, candidates), `reads` and `polls` (the value goes from target to source), `writes`,
`sends`, `handles`, `raises`, `fills`, `slot_of`, `points_to`, `part_of`, `starts`, `logs`, `same_as` (a function of nvdriver and the stock function that its
source names), `recorded`.

## The table of `nvx-model measure`
`>=`: the list may be incomplete. `reached`: ran offline or was used on a card. `not counted`: nobody looked. An unknown item is not a wrong one.
