# The power counter in the GPU (`vbios_power_counter`, `power_sensing`)

A graphics card measures its power in one of two ways, or in both:

- a **sensor chip** on the board (INA219, INA3221), which the GPU reads over I2C;
- a **counter** in the GPU. It counts the activity of the blocks and turns it into a power or a current. Stock calls it a power device of
  type 6 (Maxwell, BA12HW) or type 7 (Pascal, BA13HW); the names come from nvdriver.

The counter needs help from software. A factor follows the core voltage, and a leakage value follows the voltage, the temperature and
the leakage current of the one chip. Stock's PMU firmware writes both again when the voltage or the temperature changes.

## Which boards have what

`power_sensing` is a decoded section. Its field `kind` is `sensor chip`, `counter`, `both`, `none`, or `unknown` for an entry class
that has no meaning here. The section names each chip and each counter with its index in the Power Sensors table.

    vbios_census  group_by=["family", "power_sensing.kind"]
    vbios_select  where=["power_sensing.kind=counter", "family=GP107"]

The corpus (distinct images):

| Chips | Answer |
|---|---|
| GM107, GM108, GP107, GP108 | counter. Not every board of these chips: the Tesla M10 (GM107, no image in the corpus) has an INA3221 ([nvdriver #5273](https://github.com/nvdriver/nvdriver/pull/5273)) |
| GM200, GM204 | sensor chip |
| GM206 | sensor chip (61 images), counter (7, notebooks) |
| GP100, GP102, GP104, GP106, GV100 | both |
| Kepler | mixed: sensor chip on most desktop boards, counter on some GK106, GK107 and GK208 images |

The answer is what the VBIOS lists. It does not say which of the two stock uses for the power limit; the power topology does. Images
without a Power Sensors table have no `kind`. For table version 0x1X (Fermi, GK107) an entry counts when stock 470 reads it.

## The words (`vbios_power_counter`)

    vbios-lab power-counter FILE --mv MV --temperature C (--leakage-ma MA | --fuse ID=VALUE ...) [--json OUT]

Each reply row is a register, the bits that the rule sets (`mask`) and their value. `n` is the instance of the counter.

| Register | Content | Source in stock 580.178.04 |
|---|---|---|
| `0x020154 + 4n` | configuration: bit 31 start, bits 29 and 28 mode, window code | host: `_nv059271rm` (GM10x), `_nv059272rm` (GM20x), `_nv059273rm` (GP10x: bit 25 when one of the two extra words is not 0; the window code is not reduced by 6) |
| `0x0202e8 + 4n` | factor (bits 7:0), shift (bits 12:8) | host `_nv015562rm` makes the scale; PMU makes the factor |
| `0x0202f4 + 4n` | leakage, in mW or mA | PMU |
| `0x020050` | bit 20: counter enable | PMU |
| `0x020270 + 4n`, `0x0202b0 + 4n` | `0x00600000` (Maxwell) | PMU |
| `0x020358 + 4n`, `0x020364 + 4n` | two extra words from sensor bytes 13 to 20 (Pascal); 0 in every image of the corpus | `_nv059273rm`, PMU |
| `0x020170`, `190`, `1c0`, `1f0`, each `+ 4n` | limits, 0 = off | PMU |
| `0x020330 + 4n` | bits 19:0: the value to read, in mW or mA | PMU |

**The registers are not at the firmware's addresses.** The PMU code uses ports 0x1154, 0x12e8, 0x1330 and so on. The host sees them at
`0x020000 + (port - 0x1000)`, not at `0x10b000 + ...`; see [firmware.md](firmware.md#the-registers-behind-the-firmwares-addresses).

**Sensor entry (class 2, `_nv013043rm`).** Byte 1: type index (bits 3:0) and instance (7:4). Byte 2 bit 0: the value is a current. Byte 5:
window code. Byte 9 bits 7:4: mode. Bytes 11 and 12: the entries of the Power Leakage table for the leakage and for the scale. Dwords 13 and 17
hold the extra words of types 7 and 8.

**Formulas**, for reading. The tool uses the 20.12 fixed point of the PMU, so its words are the same:

    scale at 1 V = value * counter clock / reference clock / V0^2
    factor       = scale * V^2          (scale * V when the counter reports a current)
    leakage mA   = IDDQ * (V / k0)^k1 * k2^(T + k3) * efficiency;   mW = mA * V

**The leakage current (IDDQ)** is a value of one chip, from a fuse. On Maxwell it is VBIOS field 9, in steps of 50 mA. On Pascal the leakage equation
names a variable of the voltage tables: field 9, or the sum of fields 9 and 11, also in steps of 50 mA. Give `leakage_ma`, or the raw
fields in `fuses`. The reply does not repeat the value, but **the leakage word together with the voltage and the temperature gives it away**.
Without a value the reply has all other words and names the fields.

## Comparison

| What | With what | Result |
|---|---|---|
| scale, shift, leakage | the PMU firmware's own code, run offline: the images of GM10x, GM20x, GP100 and GP102 to GP108 | the same words (`tests/test_power_counter.py`, `regress/power-counter.json`; the leakage currents there are made up) |
| all words | a GTX 750 Ti under stock 580.178.04, 1,399 samples: idle, memory copies, compute load | configuration, constants, limits, shift: equal in all samples. Factor: that of a voltage step of the card in all samples. Leakage: inside the range of the temperature reading +-1 C in 1,396 samples, within 1 % of it in all |
| control: another leakage current, +10 % or -10 % | the same samples | at most 4 samples fit |
| configuration, enable bit, factor and shift of both counters | two Tesla P100 PCIe under stock 580.178.04, 70 samples, read by [apollo-mg](https://github.com/apollo-mg/Project-Apollo/blob/main/data/receipts/nvdriver-p100/RESULT_P100_POINTS.md) | equal. The factor is that of the voltage of rail 1 or of one step less. Leakage was not read |

## Limits

- All words: one card, a GTX 750 Ti. GP100: all but the leakage. GM20x, GP102 to GP108: the code was read and its arithmetic run; no card
  was compared.
- The counter's value was not compared with a power meter. Under load nvidia-smi of the 750 Ti shows the same number (33.3 W), so both can be wrong together.
  At idle the counter gave 0.5 W and nvidia-smi 1.0 W.
- GV100 lists a counter of type 9 and is refused: its configuration has other bits, and its equation has another type.
- Kepler counters are refused. Their type comes from the 580 reader, which does not accept most of them; stock 470 was not read.
- An offline derivation is not a permission to write the registers. Stock writes them from the PMU, in an order that the reply names.
