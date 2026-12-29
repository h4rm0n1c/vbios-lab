#!/usr/bin/env python3
"""make_gm107_inputs.py GTX750TI.rom: put your VBIOS file back into the register trace of the GTX 750 Ti and write it in the form that nvx-exec reads.

The published trace has the mark PROM in place of each VBIOS word, FW in place of each word of firmware that stock wrote through a port, and KEY in
place of each word of the key fuses (HDCP). FW and KEY become 0: no tool here needs them. The ROM must be the one of the traced card, EVGA 3842-3751: the digest is checked."""
import gzip, hashlib, lzma, shutil, sys
from pathlib import Path

import nvx_where as where

HERE = Path(__file__).resolve().parent
SHA = "6c9672475620452426d2bc538cc5a05cec39eb0e52b5e28bc0a7dd87d9ee1733"
rom = Path(sys.argv[1]).read_bytes()
if hashlib.sha256(rom).hexdigest() != SHA:
    sys.exit(f"{sys.argv[1]} is not the VBIOS of the traced card: 166,912 bytes, sha256 {SHA}")
where.GM107.parent.mkdir(parents=True, exist_ok=True)
with lzma.open(HERE / "recordings/gm107-start/trace.txt.xz", "rt") as f, open(where.GM107, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, compresslevel=6) as o:
    for line in f:
        if line.startswith("PCIDEV"):  # it describes the card for nvx-exec --trace; here serial.log does
            continue
        kind, at, value = line.split()
        if value == "PROM":
            i = int(at, 16) - 0x300000
            value = f"{int.from_bytes(rom[i:i + 4], 'little'):x}" if i + 4 <= len(rom) else "ffffffff"
        value = "0x" + ("0" if value in ("FW", "KEY") else value)
        place = f"(0000:0a:00.0:region0+0x{at}, "
        o.write((f"vfio_region_read  {place}4) = {value}\n" if kind == "r" else f"vfio_region_write  {place}{value}, 4)\n").encode())
shutil.copy(HERE / "recordings/gm107-start/serial.log", where.GM107.parent / "serial.log")
where.GM107_ROM.write_bytes(rom)
print(f"{where.GM107}: done")
