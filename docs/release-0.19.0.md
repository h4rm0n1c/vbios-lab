# vbios-lab 0.19.0

The memory clock switch now covers the GM20x chips and server boards without a display, and the voltage curve uses the factory overclock. The MCP server has the same 47 tools as 0.18.0.

## New

- **`memorder` for GM200, GM204 and GM206.** All 246 switches of a GTX 970, a GTX 960 and a GTX 980 Ti (six pairs of image and memory strap) are equal, step for step, to the script of NVIDIA's driver
  580.178.04, run offline. There is no recording of a real GM20x card: the runs start with the register values of a GTX 750 Ti.
- **`memorder`, state `display`.** NVIDIA's driver tells the display side before and after the switch. It uses other steps on a card without a display, for example a Tesla M10, P4 or P40.
  Before, the tool gave the display steps for the GTX 750 Ti only, because the recorded GTX 10 card was a Tesla P40. Now they depend on `display`: 1 is the default, give 0 for a card without one.

## Corrected

- **`vbios_vf_curve` ignored the factory overclock** of the VBIOS. On a GTX 10 board with a factory overclock the voltage for a clock was too high, and the clock for a voltage too low. `factory_offset_mhz` shows the offset.
- **`vbios_vf_curve` uses the slope limit** that some GTX 10 boards have: from a start voltage up, a curve point can rise only a fixed number of MHz above the point before it. The driver sets it for listed boards (`_nv020001rm`),
  and gives some of them another voltage equation for the memory clock. `slope_limit` shows the numbers.
- **`memorder` on GM107:** the training patterns are loaded only by the first switch after the driver loads them (GM107, GM200 and GM206), `0x10fec4` from timing bytes 0x31 and 0x32, and bit 29 of `0x10f808` without a use flag.
- **`memorder` on notebook boards:** the pads `0x..824` and `0x..e00` change while the memory voltage changes, if the clock table header has a mask for it.
- **`memorder`:** `0x132040` bit 16 goes off at the start of the clock change if it is on, and the wait after memory register MR4 comes only if the register changes.
- **`memprog`:** bit 29 of `0x..808` on Maxwell is given without a use flag.
- **`driver_changes`:** the meaning of three values is now known: the slope limit, the slow sample of the power policy on GM204, and the current slope of a power channel on GV100. Two were in the wrong table.

## Thanks

[erSitzt](https://github.com/erSitzt) ran the nvdriver version of the calculator with the VBIOS of a Tesla M10. That test led to most of the GM107 corrections.
[SAFry76](https://github.com/SAFry76) compared it with a recording of a real Tesla M10. That showed a mistake in the training steps before this release.

## Fields

Nothing was renamed or removed. New: `slope_limit` and `factory_offset_mhz` in `vbios_vf_curve`, `display` in the state of `memorder`. An inventory of version 0.18.0 must be built again, because it carries the version number.
