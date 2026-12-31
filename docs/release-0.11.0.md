# vbios-lab 0.11.0 release notes

The offline run of NVIDIA's driver now also works for Pascal boards, with a VBIOS that you give. No MCP tool was added or removed; `stock_run` takes more chips.

## New

- **Pascal offline.** `nvx-exec run --chip GP102|GP104|GP106 --rom FILE` and the MCP tool `stock_run` (`chip`, `rom`) start the driver's own code with the VBIOS of
  your board, on the public recording of a Tesla P40. No Pascal card is needed. Each reply for another board than a P40 says `MIXED`, and what comes from the
  recording and what from the VBIOS. Setup and limits: [nvx/README.md](../nvx/README.md#pascal-the-driver-with-a-vbios-that-you-choose).
- **`nvx-pascal ROM...`** compares four tables, as `vbios-lab` decodes them, with what the driver answers from the same file: power policy, temperature policy,
  thermal channels and INA3221 sensors.

## Not working yet: GP107 (GTX 1050, GTX 1050 Ti)

With a GTX 1050 Ti VBIOS, 13 initialisers of the driver's start fail, and the cause is not known. The chip can be selected for work on the cause. Each reply says
`GP107 DOES NOT WORK YET`, and `nvx-pascal` never calls its tables equal. Do not use these replies as evidence.

## Corrections

- **Power Policy 3.x:** the class of an entry is now the one that the driver takes. Entries of class 0 and 7 are marked `skipped_by_stock`,
  because the driver skips them. No board limit changed on our 1,211 images, but three Kepler images now give no TGP instead of 0.
- **No firmware bytes in replies.** `fw_vbios_ucodes`, `fw_list` and `fw_info` with `source=vbios` returned the data memory of some firmware images. They do not
  give these bytes any more.

## What is checked

The driver 580.178.04 ran offline with six Pascal images: Tesla P40, GTX 1080 Ti, Tesla P4, GTX 1080, GTX 1060 6GB and a GTX 1060 laptop. All 24 tables are equal.

## Limits

- The registers and the fuses are those of a Tesla P40. A value that the driver takes from a register of your board can be different.
- On a board with a fan, the driver's `Fan` initialiser fails, because the P40 has none.
- GP100 and the GM20x chips have no public recording, so they do not run. GV100 runs only with its own recording and VBIOS.

## What to rerun

- The corpus inventory: an inventory of 0.10.3 is refused.
- Work that used the class of a Power Policy 3.x entry, or that counted entries of class 0 or 7.
