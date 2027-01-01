# vbios-lab 0.16.0

How NVIDIA's driver makes the power that `nvidia-smi` shows. The MCP server has 47 tools, one more than 0.15.0.

## New

- **`vbios_board_power`** (command `board-power`): readings of the power sensors and the P-state in, the power of the board and of each supply out, in the arithmetic of NVIDIA's own
  firmware. Without readings it says how each channel is made and which readings it needs. Compared with nvdriver's code for 815 images: 30,213 values, no difference.
- **Does `nvidia-smi` show the power?** `power_sensing.nvidia_smi_power` is `shown`, `not shown` or `not known`, with the reason. It follows the checks of NVIDIA's library. It also explains
  why a GTX 1050 or GT 1030 shows `N/A`: a bit in the VBIOS says so, or the driver sets this bit for older boards.
- **Boards with more than one sensor** have a `flag`, because one sensor alone gives only a part of the power.

See [board-power.md](board-power.md) for the rules, the comparison and the limits.

## Fields

- New in `power_sensing`: `nvidia_smi_power`, `nvidia_smi_reason`, `board_channel_index`, `board_power_sensors`, `flag`.
- New in the header of the Power Policy Table 3.x: `hide_board_power` (byte 0x25, bit 0). `unknown` has only the other bits of this byte.
- Nothing was renamed or removed.

An inventory of version 0.15.0 must be built again to have the new fields.
