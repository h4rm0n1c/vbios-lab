"""PCI ROM containers: IFR (NVGI) prefix, image chain, pointer adjustment, InfoROM location.

All offsets in the output are named by frame: "file" (offset in the file as stored) or "rel" (offset from
the start of the first image, which is the frame of every pointer stored in the ROM). Every read is
bounded by the file; a field that does not fit is None.
"""
import hashlib, struct

def u8(b, o):  return b[o] if 0 <= o < len(b) else None
def u16(b, o): return struct.unpack_from("<H", b, o)[0] if 0 <= o and o + 2 <= len(b) else None
def u32(b, o): return struct.unpack_from("<I", b, o)[0] if 0 <= o and o + 4 <= len(b) else None
def s32(b, o):
    v = u32(b, o)
    return None if v is None else v - (1 << 32) if v & 0x80000000 else v

IMAGE_SIGS = (0xaa55, 0x4e56, 0xbb77)          # rom_validate::is_image_signature
DS_SIGS = (b"PCIR", b"NPDS", b"RGIS")
NVGI, RFRD, ISBN = 0x4947564e, 0x44524652, b"ISBN"
MAX_IMAGES = 32

def ifr(b):
    """_nv059939rm: the image base behind an NVGI prefix. {"present": False} without one."""
    if u32(b, 0) != NVGI:
        return {"present": False}
    hdr = u32(b, 4)
    if hdr is None:
        return {"present": True, "status": "truncated"}
    ver = (hdr >> 8) & 0xff
    out = {"present": True, "version": ver}
    if ver in (1, 2):
        base = u32(b, ((hdr >> 16) & 0x7fff) + 4)
    elif ver == 3:
        ptr = u32(b, 8)
        d = None if ptr is None else u32(b, ptr & 0xfffff)
        if d is None or u32(b, d + 0x1000) is None:
            return dict(out, status="truncated")
        if u32(b, d + 0x1000) != RFRD:
            return dict(out, status="no RFRD (stock 0x25)")
        base = u32(b, d + 0x1008)
    else:
        return dict(out, status="unsupported version (stock 0x56)")
    if base is None:
        return dict(out, status="truncated")
    if base & 3:
        return dict(out, status="misaligned base (stock 0x1e)", base=base)
    return dict(out, status="ok", base=base)

def is_image(b, o):
    p = u16(b, o + 0x18)
    return u16(b, o) in IMAGE_SIGS and p is not None and b[o + p:o + p + 4] in DS_SIGS

def locate_base(b):
    """(file offset of the first image, file kind, IFR record). Image at 0; else the IFR base if an image is
    there; else (other prefix) the first 55AA + PCIR with vendor 10de. None when there is no image."""
    f = ifr(b)
    if is_image(b, 0):
        return 0, "image-at-0", f
    if f.get("status") == "ok" and is_image(b, f["base"]):
        return f["base"], "raw-ifr", f
    o = b.find(b"\x55\xaa")
    while o >= 0:
        p = u16(b, o + 0x18)
        if p is not None and b[o + p:o + p + 4] == b"PCIR" and u16(b, o + p + 4) == 0x10de:
            return o, ("raw-ifr" if f["present"] else "other-prefix"), f
        o = b.find(b"\x55\xaa", o + 1)
    return None, "no-image", f

def npde(b, h, blocks, last, base=0):
    """rom_validate::npde: (next blocks, last, flags, record). The NPDE is at (h + pcir_len + 0xf) & ~0xf with h
    counted from the start of the first image (the frame of the PROM view and of #1470's check); for an IFR base,
    which is 16-byte aligned in every known file, the file frame gives the same position."""
    pl = u16(b, h + 0xa)
    e = base + ((h - base + (pl or 0) + 0xf) & ~0xf)
    if b[e:e + 4] != b"NPDE" or u16(b, e + 4) not in (0x100, 0x101):
        return blocks, last, 0, None
    ln, nb = u16(b, e + 6), u16(b, e + 8)
    if ln is None or nb is None:
        return blocks, last, 0, {"offset": e, "truncated": True}
    rec, flags = {"offset": e, "rev": u16(b, e + 4), "len": ln, "blocks": nb}, 0
    if ln < 0xb:
        if nb < blocks:       # short NPDE: fewer blocks than the PCIR means the chain goes on
            last = 0
    else:
        ind = u8(b, e + 0xa)
        if ind is None:
            return blocks, last, 0, dict(rec, truncated=True)
        last = ind >> 7
        if ln != 0xb:
            flags = u8(b, e + 0xb) or 0
    rec.update(last=bool(last), flags=flags)
    return nb, last, flags, rec

def chain(b, base):
    """The image chain from `base`, as stock walks it (_nv060125rm). Returns (images, notes)."""
    out, notes, off, ck_end = [], [], base, 0
    for _ in range(MAX_IMAGES):
        if u16(b, off) not in IMAGE_SIGS:
            notes.append("no image signature at file 0x%x" % off); break
        hr = u16(b, off + 0x18)
        h = off + (hr or 0)
        if hr is None or b[h:h + 4] not in DS_SIGS or u8(b, h + 0x17) is None:
            notes.append("no data structure for the image at file 0x%x" % off); break
        blocks, last, code = u16(b, h + 0x10), u8(b, h + 0x15) >> 7, u8(b, h + 0x14)
        nb, last, flags, np = npde(b, h, blocks, last, base)
        img = {"offset": off, "rel": off - base, "signature": "%04x" % u16(b, off), "ds": b[h:h + 4].decode(),
               "vendor": u16(b, h + 4), "device": u16(b, h + 6), "class": [u8(b, h + 0xd), u8(b, h + 0xe), u8(b, h + 0xf)],
               "pcir_len": u16(b, h + 0xa), "pcir_blocks": blocks, "pcir_last": bool(u8(b, h + 0x15) >> 7),
               "code_type": code, "npde": np, "length": nb * 512, "last": bool(last)}
        img["complete"] = nb > 0 and off + nb * 512 <= len(b)
        img["sha256"] = hashlib.sha256(b[off:off + nb * 512] if img["complete"] else b[off:]).hexdigest()
        if code != 3 and not flags & 4 and ck_end <= off:      # stock's checksum rule
            end = off + blocks * 512
            img["checksum_zero"] = (sum(b[off:end]) & 0xff) == 0 if blocks and end <= len(b) else None
            ck_end = end
        else:
            img["checksum_zero"] = "not checked"
        if code == 0x70:
            ext = hr + (u16(b, h + 0xa) or 0)
            if b[off + ext:off + ext + 4] != ISBN:
                ext = u16(b, off + 0x16)
                if ext is None or b[off + ext:off + ext + 4] != ISBN:
                    ext = None
            img["isbn_rel"] = None if ext is None else off + ext - base
        out.append(img)
        if last:
            break
        if nb == 0:
            notes.append("zero-length image at file 0x%x" % off); break
        off += nb * 512
    else:
        notes.append("more than %d images" % MAX_IMAGES)
    return out, notes

def expansion(b, base):
    """Stock OBJVBIOS (+0x1250, +0x124c), image-relative: +0x1250 is the NPDE-corrected length of the first
    code-type 0 image (_nv060125rm applies the NPDE override through _nv000307rm; _nv059933rm stores it) and
    +0x124c is the offset of the code-type 0xe0 image less the legacy length, from the first point the walk
    holds both (_nv059989rm). Getters _nv060038rm and _nv060069rm add +0x124c when the stored pointer is
    strictly greater than +0x1250."""
    images, _notes = chain(b, base)
    return stock_expansion_fields(images)

def uefi_skip_expansion(b, base):
    """The nvdriver devinit/nvml models' UEFI-skip expansion (prom_expansion_rom_delta): (image 0 end, delta),
    image-relative. PCIR lengths and the PCIR last bit, at most four images, 55AA signatures only. This is a
    separate stock path, not the OBJVBIOS (+0x1250, +0x124c) pair of `expansion`."""
    off, end0, delta = 0, 0, 0
    for _ in range(4):
        if u16(b, base + off) != 0xaa55:
            break
        p = u16(b, base + off + 0x18)
        if p is None:
            break
        pc = base + off + p
        if b[pc:pc + 4] != b"PCIR" or u8(b, pc + 0x15) is None:
            break
        ln = (u16(b, pc + 0x10) or 0) * 512
        if not ln:
            break
        if off == 0:
            end0 = ln
        elif b[pc + 0x14] == 3:
            delta += ln
        if b[pc + 0x15] & 0x80:
            break
        off += ln
    return end0, delta

def stock_expansion_fields(images):
    """(+0x1250, +0x124c) of stock's OBJVBIOS from an image chain (container images: rel, length, code_type).
    +0x1250: length of the first code-type 0 image. +0x124c (_nv059989rm; nvdriver gr_level.rs vbios_expansion):
    offset of the code-type 0xe0 image less the legacy length, from the first point the walk holds both; else 0."""
    legacy = extended = f1250 = f124c = None
    for i in images or []:
        if i["code_type"] == 0xe0:
            extended = i["rel"]
        elif i["code_type"] == 0:
            legacy = i["length"]
            f1250 = i["length"] if f1250 is None else f1250
        if f124c is None and extended is not None and legacy is not None:
            f124c = (extended - legacy) & 0xffffffff
    return f1250 or 0, f124c or 0

def stock_getter(value, fields):
    """What an expansion-adjusting stock getter (_nv060038rm) returns for a stored value."""
    f1250, f124c = fields
    return (value + f124c) & 0xffffffff if value and f1250 < value else value

def resolve(ptr, exp):
    """Image-relative offset of a pointer stored in the ROM, after the expansion adjustment. Stock getters
    (_nv060038rm, _nv060069rm) shift only a pointer strictly past image 0: `if (+0x1250 < ptr) ptr += +0x124c`.
    `exp` is stock's (+0x1250, +0x124c) pair from `expansion`, or the nvdriver devinit/nvml pair from
    `uefi_skip_expansion`."""
    end0, delta = exp
    return ptr + delta if end0 and ptr > end0 else ptr

def inforom(b, base, images):
    """The InfoROM area of the first code-type 0x70 image whose ISBN record is of type RI. A BV record
    does not end the walk. Offsets are image-relative and file; the PROM-window translation is not applied."""
    seen = []
    for img in images:
        if img["code_type"] != 0x70:
            continue
        r = img.get("isbn_rel")
        if r is None:
            seen.append("0x70 image without ISBN at rel 0x%x" % img["rel"]); continue
        kind = b[base + r + 10:base + r + 12]
        if len(kind) < 2:
            seen.append("ISBN record ends in the file"); continue
        if kind != b"RI":
            seen.append("ISBN %s" % kind.decode("latin-1")); continue
        d = u32(b, base + r + 4)
        S = None if d is None else r + d
        size = None if S is None else u32(b, base + S + 10)
        if size is None:
            return {"status": "truncated", "isbn_rel": r, "seen": seen}
        area = S + 0x10
        out = {"status": "located", "isbn_rel": r, "area_rel": area, "area_file": base + area,
               "size": (size - 0x10) & 0xffffffff, "seen": seen + ["ISBN RI"]}
        out["jffs_at_area_file"] = b[base + area:base + area + 4] == b"JFFS"
        out["area_file_4k_aligned"] = (base + area) & 0xfff == 0
        return out
    return {"status": "absent", "seen": seen or ["no 0x70 image"]}
