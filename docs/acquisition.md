# Assembling a corpus

vbios-lab ships no images. Sources that worked for us, and their terms as we found them:

- Your own card: read the ROM through sysfs (`/sys/bus/pci/devices/<bdf>/rom`).
- Laptop system firmware from the manufacturer's support site: the discrete GPU's option ROM is a module of
  the firmware. Unpack offline with UEFITool/UEFIExtract and search the extracted sections for a PCI ROM
  (`55 aa`, `PCIR`, vendor `10de`). Never run the vendor's update program.
- Public collections whose robots.txt permits access to the listing and download pages.

Not used: sites whose robots.txt or terms forbid automated collection. Download from those by hand, if at all.

Record for every file: source URL, date, SHA-256, and how it was extracted.
