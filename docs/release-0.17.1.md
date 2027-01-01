# vbios-lab 0.17.1

Corrections only. The MCP server has the same 47 tools as 0.17.0.

## Corrected

- **`vbios_memprog`**: seven values were given on boards where the driver leaves the register as it is, or were missing where it writes them. Now:

  | register bits | the driver writes them |
  |---|---|
  | `0x..808` bit 21 | always |
  | `0x..808` bit 5 | if bits 3:2 of row byte 8 are not 0 |
  | `0x..694` | if the delay is not 0, and always below the range of the DRAM PLL |
  | `0x..344` bits 11:4 | if a used row has strap byte 6 |
  | `0x1373ec` bits 17:16 | if the used rows differ in bits 7:4 of strap byte 3 |
  | `0x..250` bits 3:0, `0x..33c` bits 8:4 | if the board has EDC (BIT 'i' byte 0x25 bit 6) |

  The words were compared with the end of all 1,149 switch scripts that the driver built offline: 62,336 of 62,456 are equal. The others are the script slot in `0x..65c` and bit 0 of
  `0x..390`, which do not come from the clock row alone.
- **`vbios_power_counter`**, Pascal: bit 25 of `0x020154 + 4n` is set only if one of the two extra words is not 0. The registers that [apollo-mg](https://github.com/apollo-mg/) read on two Tesla P100 cards showed the error.
- **`memorder`**: a GDDR5X board no longer needs the register `0x..344` for strap byte 6. The steps are the same.

## Compared with two Tesla P100 cards

Thanks to [apollo-mg](https://github.com/apollo-mg/), who read the registers of two Tesla P100 PCIe cards at several clocks for this project. The rules for the voltage rails, the minimum voltage, the fabric clocks and the memory row agree with
them. At load the voltage is 0 to 3 steps of 6.25 mV above the calculated value, as on the cards compared before: the firmware adds
them on its own, and the tool does not compute them. See [vf-curve.md](vf-curve.md).

## Fields

Nothing was renamed or removed. An inventory of version 0.17.0 must be built again, because it carries the version number.
