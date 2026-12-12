# Evidence layers

1. **Observed.** Bytes of the file. Pointers, sizes, hashes, table heads. Reproducible by anyone with the file.
2. **Public layout.** Names and field meanings from public sources: NVIDIA's BIOS Information Table document
   (https://nvidia.github.io/open-gpu-doc/BIOS-Information-Table/BIOS-Information-Table.html), envytools,
   Nouveau. These sources do not always agree. Example: BIT 'P' version 2 offset 0x20 is "Continuous Virtual
   Binning Table" in NVIDIA's document, "VOLT MAPPING TABLE" in envytools and the voltage map in Nouveau;
   offset 0x0c is "Power Control Table" against "VOLTAGE TABLE". vbios-lab prints the envytools names and
   keeps the others in this file.
3. **Stock-derived.** A layout rule derived from a driver binary by reverse engineering. vbios-lab includes none
   of that material. Where a field model follows such a rule it cites the public record of the derivation
   (nvdriver pull requests 1374 and 1375 for the voltage map and the thermal records).
4. **Inference.** Anything concluded from comparison: "this table follows the board", "this byte is a
   temperature". Always marked, never mixed into the layers above.
