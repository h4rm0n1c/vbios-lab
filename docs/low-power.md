# Idle and PCI Express power tables

What a card may switch off in each P-state. Six tables behind BIT 'P', on Pascal and Volta only. Older chips have no such pointers.

`profile` gives the short answer in `lpwr_index.by_pstate`: one row for each P-state, with what it allows. An example (GTX 1060):

| P-state | PCIe L0s, L1 | latency limit | graphics engine | memory |
|---|---|---|---|---|
| P8, P5 | allowed | 102.4 us | off when idle | sleeps when idle |
| P2, P0 | not allowed | 30.7 us | stays on | stays on |

## The tables

Each P-state names one row of the index (`lpwr_index`, byte 2 of its entry). The index names one row in each other table; `null` = none.

| Section | Pointer | Fields | Source |
|---|---|---|---|
| `lpwr_index` | 'P' +0x74 | `pcie`, `graphics`, `memory`, `deep_idle`, `gc6`: row numbers. Stock does not read `deep_idle` | driver `_nv000222rm`; names: nvgpu |
| `lpwr_pcie` | 'P' +0x78 | `aspm_l0s`, `aspm_l1`; `ltr_override` and the two latencies; `link_width` (lanes; `null` = no change) | driver `_nv000175rm` and the registers it writes |
| `lpwr_pcie_host` | 'P' +0x7c | settings for one host bridge in each row | driver `_nv000174rm`; meaning: *inference* |
| `lpwr_graphics` | 'P' +0x80 | `enabled`, `rail_gating`, `idle_threshold_us` | driver `_nv000220rm`; names: nvgpu |
| `lpwr_memory` | 'P' +0x84 | `enabled`, `self_refresh`, `clock_gating`, `rail_gating`, two `dynamic_current` values | driver `_nv000224rm`; names: nvgpu |
| `lpwr_gc6` | 'P' +0x8c | `enabled` (GC6: the GPU is off and the memory keeps its data) | driver `_nv000216rm`; bit 0 = on is an *inference* |

- **Latency limits** (`ltr_snoop_ns`, `ltr_no_snoop_ns`): how long the card can wait for an answer from the computer. Format of PCI Express LTR: value x 32^scale ns. Stock writes them to register
  0x88a10 when `ltr_override` is true.
- **`register_0x8b900`**: three fields that stock copies to this register. It has no public name.
- **`idle_threshold_us`**: how long the engine must be idle. Stock multiplies the word by 10 and turns microseconds into clock cycles. Its own defaults are the same: 100 us, or 70,000 us on some chips.
- **`host_bridge`**: three rows name the Intel host bridges 8086:5904, 8086:590c and 8086:5af0. The four bytes `presets` look like the lane presets and hints of PCI Express 3. The PMU firmware uses them.
- **`dynamic_current_*`**: no unit in any source.
- A row with `enabled: false`: stock does not read its other bits (`lpwr_graphics`, `lpwr_memory`).

## How this was checked

The driver started offline with the VBIOS of a GTX 1060. Its own objects then held the same values as `vbios-lab` gives: 5 rows in each of the six tables, and the nominal scale of the voltage sensors
([clocks.md](clocks.md)). All 347 Pascal boards with these tables agree with the meaning: no P0, P2 or P3 row lets the graphics engine or the memory sleep, and each P5 and P8 row does.

Not decoded: 'P' +0x88 (deep idle; stock has no reader) and 'P' +0x90 (idle sequence; read by stock, no names).
