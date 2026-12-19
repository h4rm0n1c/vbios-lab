# Stock object field registry

`vbioslab/stock_fields.json` records facts about the fields of stock 580.178.04 objects, each tied to the stock
functions that read or write it. The `stock_fields` MCP tool and `vbioslab.stock_fields.lookup` query it.

```json
{"object": "OBJVBIOS", "offset": "0x510"}
{"object": "KernelGmmu", "chip": "GP104"}
```

## Row format

| Field | Meaning |
|---|---|
| `object` | the stock class name (matched case-insensitively) |
| `offset`, `width` | byte offset in the object and width in bytes |
| `name`, `meaning` | a name for the field and what it holds. Where the name is the open-source driver's, the citation says so |
| `evidence_tag` | `D` direct evidence from stock code, including static reads and direct execution, `E` emulator-side observation, `I` inference. Every current row is `D` or `I`; the loader accepts `D`, `E` and `I` |
| `citation` | the stock functions and addresses that read or write the field, and any emulated observation. Function names and addresses, never code |
| `chips` | the chip tags the evidence covers, or `all` |
| `status` | the evidence status of [layers.md](layers.md) (`read` for every row now) |

A row with tag `I` names a field whose offset is established by stock accesses but whose name follows the
open-source driver's header order; read it as a lead. An observation from an emulated run is labelled as
such in the citation and is not a statement of what stock always does.

## OBJVBIOS rows

OBJVBIOS fields that a BIT token fills are not stored here. `stock_fields` merges them from
`objvbios_map.json` (see [objvbios-map.md](objvbios-map.md)), which is the source of truth for them; those rows
carry `source: objvbios_map`.

## Limits

The registry holds 22 rows over six classes (OBJVBIOS, OBJDCB, OBJINFOROM, OBJGPU, KernelFifo, KernelGmmu),
recorded for particular investigations. An empty result means the field is not recorded, not that it does not
exist. The `all` value covers every chip tag.
