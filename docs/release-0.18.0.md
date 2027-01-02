# vbios-lab 0.18.0

NVIDIA's driver does not use every value of a VBIOS as it is: for listed boards it replaces some. This version shows these values, and the
voltage curve uses them. The MCP server has the same 47 tools as 0.17.1.

## New

- **`vbios_profile`, section `driver_changes`**: the values that the driver 580.178.04 sets over the VBIOS for this board, each with the VBIOS value (`vbios`) and the
  driver's value (`driver`). 37 functions of the driver with 46 board lists, GM107 to GV100; 330 images of our collection have at least one. The lists and values are in `vbioslab/board_rules.json`.
  Where the meaning of a value is not established, `state` says so. Registry keys, fuses and other conditions at run time are not evaluated; `condition` states them.
- **`vbios_vf_curve`** uses the equations of the driver where it replaces them: some GTX 1050 and GTX 1050 Ti boards, some notebook boards with GP104 and GP106, and
  a V100 board with an early VBIOS. `answer_uses` says so, and `answer_with_raw_vbios_values` holds the answer from the VBIOS alone.
- **`vbios_vf_curve`, field `boot`**: the boot voltage of Pascal and Volta boards (equation type 4, `QUADRATIC_FXP`). NVIDIA's start program in the VBIOS calculates it, not the PMU program.

## Corrected

- **`vbios_vf_curve`** now calculates like NVIDIA's PMU program: 32-bit floats, chained equations added one after the other, and the whole part of the answer. The program was run offline:
  531,940 answers over 358 images follow its rules without a difference. In three requests for each of these images one value changed: a voltage limit, by 0.001 mV, on three images.
- **`memorder`**: the script slots of a memory clock switch come in the order of the clock, also if the rows of the VBIOS do not (the result for our images does not change). A partition mask that is not possible is refused.
- The voltage map correction of the GTX TITAN X board G600-0000 (`_nv060910rm`) now has the build limit that the driver has.

## Fields

Nothing was renamed or removed. New: `driver_changes` in the profile; `boot`, `answer_uses` and `answer_with_raw_vbios_values` in `vbios_vf_curve`; `type4_raw` in an equation
of type 4. An inventory of version 0.17.1 must be built again, because it carries the version number.
