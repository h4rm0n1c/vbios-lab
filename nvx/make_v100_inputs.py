#!/usr/bin/env python3
"""make_v100_inputs.py OUT [ROM]: upstream's V100 trace (b3-bar0.txt) in the mmiotrace format that `nvx-exec --trace` reads, and the VBIOS
that stock read from the PROM in this trace. Bytes that the trace does not have are 0 in the ROM and listed in rom-gaps.json.

Card: upstream's Tesla V100-SXM2-32GB 10de:1db5, subsystem 10de:1249, VBIOS 88.00.43.00.03. Its complete PROM image exists at
upstream (target/physical/prom-b3.bin, 524,288 bytes, sha256 840004a281a4fe20f79c619d3b0c71f98d5080604c4044b651582826f8fdc898 by
reports/physical-prom-b3.json) and is not published. With it as v100-b3.rom, the gaps are gone.

Registers to set with --assume, because their first read is in a part of the trace with lost events. [I], forced by the same trace:
  502608 + 8000 * GPC (TPC and ROP counts of a GPC): the TPC-number writes 504608... show 7, 7, 7, 6, 7, 6 TPCs, 40 in total;
    500914 = 307 or 306 and 500910 = 40028 (trace lines 157093 to 157110) have the same counts; fuses 21c44 = 1, 21c4c = 1.
  10a0a4 bit 9: stock writes 2 and waits for this bit; it went on (24754 polls the next register), so the bit was set. The other
    bits are not known; stock tests bit 9 only.
OTHER-CARD.rom: ROM without its 0xa00 bytes of container, the VBIOS 88.00.48.00.02 of another card (V100-PCIE-32GB, sha256 df2063e981f4...),
  to see all start code run. Its GPIO table has a "power is connected" input on pin 0c (0d640), which stock reads;
  the table of the traced card has no such pin."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nvx_where  # noqa: E402
SOURCE = nvx_where.NVDRIVER / "reports/original-mmiotrace-b3-first/b3-bar0.txt"
BASE, PROM = 0xec000000, 0x300000  # BAR0 of this card: original-mmiotrace-b3-first-summary.json
out = Path(sys.argv[1])
# The other BARs of the same boot: "bars" of the same summary, and 088014 to 088020 of the trace.
rom, lines = {}, ["PCIDEV b300 10de1db5 d3 ec000000 39a00000000c 0 39a80000000c 0 0 0 1000000 800000000 0 2000000 0 0 0"]
for line in open(SOURCE):
    w = line.split()
    if len(w) == 4 and w[0] in ("R", "W"):
        off, value = int(w[1], 16), int(w[2], 16)
        lines.append(f"{w[0]} 4 {w[3]} 1 {BASE + off:#x} {value:#x} 0x0 0")
        if w[0] == "R" and PROM <= off < PROM + 0x80000:
            if rom.setdefault(off - PROM, value) != value:
                raise SystemExit(f"PROM {off:#x} has two values")
(out / "v100-b3.mmiotrace").write_text("\n".join(lines) + "\n")
size = 0x80000  # the PROM window of 512 KiB; the InfoROM is in it, from 0x41000
data, gaps, at = bytearray(size), [], 0
for off, value in rom.items():
    data[off:off + 4] = value.to_bytes(4, "little")
while at < size:
    if at in rom:
        at += 4
        continue
    start = at
    while at < size and at not in rom:
        at += 4
    gaps.append((start, at))
(out / "v100-b3.rom").write_bytes(data)
(out / "rom-gaps.json").write_text(json.dumps(gaps))
print(len(lines) - 1, "accesses;", len(rom), "PROM words;", [f"{a:#x}-{b:#x}" for a, b in gaps if a < 0x40000])
if len(sys.argv) > 2:
    (out / "OTHER-CARD.rom").write_bytes(Path(sys.argv[2]).read_bytes()[0xa00:])
