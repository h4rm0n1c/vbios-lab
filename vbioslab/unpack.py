#!/usr/bin/env python3
"""VBIOS images in an NVIDIA firmware update program, also those that are stored as differences.

    vbios-lab unpack FILE [--out DIR]

The file is read as data and never run. Without --out the images are listed only. An update program that is itself packed
(installer, archive) must be unpacked first.

Container (little-endian): u32 size counted from the mark, mark "NVROM", 3 zero bytes, 14 bytes with the u16 entry count last.
Entry: u32 image size, u32 stored size, u8 type, u16 base entry (0xffff = none), u16 name length, u8 0, name, data. Without a
base the data is the image. With a base it is a list of changes to a copy of that entry: skip u8, count u8, bytes; or 0xff,
count u8, skip u16, bytes. A skip counts from the end of the change before. Read from the data of Dell package 38WWD (Tesla
P100); the two images that it stores as differences have correct checksums in every part."""
import argparse, hashlib, os, struct, sys

MARK, HEADER, ENTRY = b"NVROM\0\0\0", 0x16, 14

def apply_changes(base, changes, size):
    if size != len(base):
        raise ValueError("the image has 0x%x bytes and its base 0x%x" % (size, len(base)))
    out, at, i = bytearray(base), 0, 0
    while i < len(changes):
        long = changes[i] == 0xff
        if i + (4 if long else 2) > len(changes):
            raise ValueError("the list of changes ends in the middle of an entry")
        count = changes[i + 1]
        skip = struct.unpack_from("<H", changes, i + 2)[0] if long else changes[i]
        i += 4 if long else 2
        at += skip
        if i + count > len(changes) or at + count > size:
            raise ValueError("change at 0x%x is outside the image" % at)
        out[at:at + count] = changes[i:i + count]
        at += count; i += count
    return bytes(out)

def images(blob):
    """[{"name", "offset", "stored", "base", "data"}] of every container in blob. ValueError when a container is damaged."""
    rows, at = [], blob.find(MARK, 4)
    while at >= 0:
        size = struct.unpack_from("<I", blob, at - 4)[0]
        count = struct.unpack_from("<H", blob, at + HEADER - 2)[0] if at + HEADER <= len(blob) else 0
        if size >= HEADER and count and at + size <= len(blob):        # else the program's own empty record
            p, end, here = at + HEADER, at + size, []
            for k in range(count):
                if p + ENTRY > end: raise ValueError("entry %d is outside the container" % k)
                length, stored, _type, base, n, zero = struct.unpack_from("<IIBHHB", blob, p)
                start = p + ENTRY + n
                if zero or start + stored > end: raise ValueError("entry %d has a bad header at 0x%x" % (k, p))
                data = blob[start:start + stored]
                if base != 0xffff:
                    if base >= k: raise ValueError("entry %d: its base %d comes later" % (k, base))
                    data = apply_changes(here[base]["data"], data, length)
                elif length != stored: raise ValueError("entry %d: image 0x%x bytes, stored 0x%x" % (k, length, stored))
                here.append({"name": blob[p + ENTRY:start].decode("latin1"), "offset": start, "stored": stored,
                             "base": None if base == 0xffff else here[base]["name"], "data": data})
                p = start + stored
            if p != end: raise ValueError("the entries end at 0x%x and the container at 0x%x" % (p, end))
            rows += here
        at = blob.find(MARK, at + 1)
    return rows

def main(argv):
    parser = argparse.ArgumentParser(prog="vbios-lab unpack", description=__doc__.split("\n")[0])
    parser.add_argument("file"); parser.add_argument("--out")
    a = parser.parse_args(argv)
    with open(a.file, "rb") as f: blob = f.read()
    try: rows = images(blob)
    except ValueError as e: sys.exit("%s: %s" % (a.file, e))
    if not rows: sys.exit("%s: no NVROM container" % a.file)
    for r in rows:
        digest = hashlib.sha256(r["data"]).hexdigest()
        print("%s  %7d bytes  %s%s" % (digest, len(r["data"]), ascii(r["name"])[1:-1], "  (changes to %s)" % ascii(r["base"])[1:-1] if r["base"] else ""))
        if a.out:            # the file name comes from the hash, never from the package
            os.makedirs(a.out, exist_ok=True)
            path = os.path.join(a.out, digest[:16] + ".rom")
            if not os.path.exists(path):
                with open(path, "xb") as f: f.write(r["data"])
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
