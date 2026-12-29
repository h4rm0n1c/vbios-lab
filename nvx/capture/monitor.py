"""What names one monitor, taken from every EDID that a recording session shows, and every place where it stands. Used by mask.py and idcheck.py.

Taken: the maker (code and the vendor name that stock puts before the model, pnp_580.py), the model name, the serial and text strings, the serial number and the
product code, from the base block and from extension blocks; also the values of "Monitor Name / Manufacturer / Serial ..." lines and the name before
"(DFP-0)". An EDID is found as bytes and as text: hex with or without spaces (also xrandr's and the X log's dumps over several lines) and base64.
An item is found as it is and inside such dumps; a number also as little-endian bytes.
The driver's own virtual monitor is told apart in two ways. By the request that carries it: mask.py does not ask here about the reply of 0x20810106 and
0xa0830103, and hands those EDIDs in as `own`. And by its maker, NVD (NVIDIA sells no monitor): the V100's virtual head also shows it as "NVIDIA VGX (DFP-0)"
in the X log and in another request, where its name teaches nothing.
"""
import base64, binascii, re

from pnp_580 import VENDORS

EDID = b"\x00" + b"\xff" * 6 + b"\x00"
KEEP = {b"nvidia", b"nvd", b"mask", b"unknown", b"n/a", b"none"}  # never an identity on its own
NVIDIAS = b"\x3a\xc4"                                             # the maker NVD, bytes 8 and 9 of an EDID
NO_SERIAL = {0, 0x01010101, 0xffffffff}

# A line of a dump may start with a log prefix or with the offset of a hex dump, and may end with its column of characters.
PREFIX = (rb"(?:\[[ \t]*\d+\.\d+\][ \t]*)?(?:\S+ kernel:[ \t]*)?(?:\([A-Z=*+!-]{2}\)[ \t]*)?(?:[A-Za-z]+\([\w-]+\):)?[ \t]*"
          rb"(?:(?:[0-9a-fA-F]{4,8}:|[0-7]{7}(?=[ \t])|[0-9a-fA-F]{8}(?=  ))[ \t]*)?")
TRAILER = rb"(?:[ \t]{2,}\|?[^\r\n]{1,20})?"
SEPARATOR = rb"(?:[ \t,:]+|(?:" + TRAILER + rb")?[ \t]*\r?\n(?:\*\r?\n)?" + PREFIX + rb")?"      # "*": od and hexdump leave out repeated lines
FIRST = re.compile(rb"(?<![0-9A-Za-z])(?:0x)?([0-9a-fA-F]{2})")
NEXT = re.compile(SEPARATOR + rb"(?:0x)?([0-9a-fA-F]{2})(?![g-wyzG-WYZ])")
BASE64 = re.compile(rb"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{16,}={0,2}(?:\r?\n" + PREFIX + rb"[A-Za-z0-9+/]{4,}={0,2}(?![A-Za-z0-9+/=]))*")

LABEL = re.compile(rb"(?i)\b(Monitor[ _]?Name|Manufacturer|Maker|Serial Number String|32-bit Serial Number|Serial No\.?|Serial#|Model(?=[ \t]*:[ \t]*[0-9a-f]{1,4}[ \t]+Serial#)"
                   rb"|Product ID)[ \t]*:[ \t]*([^\r\n\x00\t]*?)(?=[ \t]{2}|[\t\r\n\x00]|$)")
CONNECTED = re.compile(rb"([^:,\"'=\x00-\x1f\x7f-\xff]{2,95}) \((?:DFP|CRT|TV|DP|HDMI|DVI-[DIA]|VGA|LVDS)-\d[\d.]*\)")


def blocks(data, at=0):
    return 1 + (data[at + 126] if len(data) > at + 126 else 0)


def add(items, value, kind):
    value = value.strip()
    if len(value) >= 2 and value.lower() not in KEEP and not value.lower().startswith(b"nvidia ") and b"MASK" not in value and (len(set(value)) > 1 or kind == "code"):
        items.add((value, kind))


def add_serial(items, number):
    if number in NO_SERIAL:
        return
    for text in (b"0x%08x" % number, b"%08x" % number, b"%d" % number, b"%x" % number):
        if len(text) >= 5:
            add(items, text, "number")
    for order in ("little", "big"):
        raw = number.to_bytes(4, order)
        if number >= 0x10000 and len(set(raw)) >= 3:
            items.add((raw, "raw"))


def add_product(items, code):
    """Only as NVKMS writes it, "0x%04x": four bare hex digits are any method number. The X log's "Model:" value is masked where it stands."""
    if 0x100 <= code < 0xffff:
        add(items, b"0x%04x" % code, "number")


def value_of(label):
    """The value of a labelled line that names a monitor, or b"" for an empty or placeholder one."""
    value = label[2].strip()
    return b"" if b"MASK" in value or value.lower() in KEEP or re.fullmatch(rb"(0x0*[01]?|0+|0x01010101|16843009)", value) else value


def add_maker(items, code):
    if re.fullmatch(rb"[A-Z]{3}", code):
        add(items, code, "code")
        add(items, VENDORS.get(code.decode(), "").encode(), "text")


def printable(data):
    return re.match(rb"[\x20-\x7e]*", data)[0].strip()


def of_block(items, block):
    """The descriptors and DisplayID data blocks of one 128-byte block of an EDID."""
    if block.startswith(EDID):
        word = int.from_bytes(block[8:10], "big")
        add_maker(items, bytes(64 + (word >> shift & 31) for shift in (10, 5, 0)))
        add_product(items, int.from_bytes(block[10:12], "little"))
        add_serial(items, int.from_bytes(block[12:16], "little"))
        if len(set(block[8:12])) >= 3:
            items.add((bytes(block[8:12]), "raw"))
        places = (54, 72, 90, 108)
    elif block[:1] == b"\x70":                                        # DisplayID: version, length, ..., then tag, revision, length, payload
        at, end = 5, min(5 + (block[2] if len(block) > 2 else 0), len(block))
        while at + 3 <= end:
            tag, size = block[at], block[at + 2]
            body = block[at + 3:at + 3 + size]
            if tag in (0x00, 0x20) and len(body) >= 12:               # product identification
                add_maker(items, bytes(body[:3]))
                add_product(items, int.from_bytes(body[3:5], "little"))
                add_serial(items, int.from_bytes(body[5:9], "little"))
                add(items, printable(body[12:12 + body[11]]), "text")
            elif tag in (0x0a, 0x0b):                                 # serial number and other strings
                add(items, printable(body), "text")
            at += 3 + size
        places = ()
    else:
        places = [m.start() for m in re.finditer(rb"(?=\x00\x00\x00[\xfc\xfe\xff]\x00)", block)]
    names = []
    for at in places:
        descriptor = block[at:at + 18]
        if len(descriptor) == 18 and descriptor[:3] == b"\0\0\0" and descriptor[3] in (0xfc, 0xfe, 0xff):
            text = printable(descriptor[5:])
            add(items, text, "text")
            names += [descriptor[5:].split(b"\n")[0].split(b"\0")[0]] if descriptor[3] == 0xfc else []
    if len(names) > 1:                                                # a long name in two descriptors: stock joins them
        add(items, printable(b"".join(names)), "text")


def dumps(data):
    """(bytes, [(start, end) in data of each byte]) of each run of hex pairs."""
    at = 0
    while first := FIRST.search(data, at):
        values, places, at = [first[1]], [first.span(1)], first.end()
        while more := NEXT.match(data, at):
            values.append(more[1])
            places.append(more.span(1))
            at = more.end()
        if len(values) >= 4:
            yield bytes(int(v, 16) for v in values), places


def encoded(data):
    """(bytes, start, end) of each run of base64."""
    for m in BASE64.finditer(data):
        text = b"".join(re.sub(PREFIX, b"", line, count=1) if n else line for n, line in enumerate(m[0].split(b"\n")))
        text = re.sub(rb"[^A-Za-z0-9+/]", b"", text)
        try:
            yield base64.b64decode(text[:len(text) // 4 * 4]), m.start(), m.end()
        except binascii.Error:
            pass


def edids(data):
    """(offset, bytes) of each EDID that stands in data as bytes."""
    at = data.find(EDID)
    while at >= 0:
        yield at, data[at:at + 128 * blocks(data, at)]
        at = data.find(EDID, at + 8)


def a_persons(edid, own):
    """Is this an EDID that names a monitor: not the driver's own, and not masked already?"""
    return bytes(edid[:128]) not in own and edid[8:10] != NVIDIAS and b"MASK" not in edid[4:12]


def views(data):
    yield data
    for raw, _places in dumps(data):
        yield raw
    for raw, _start, _end in encoded(data):
        yield raw


def collect(data, items, own=()):
    """Adds to items what data shows of a monitor. own: EDIDs that are the driver's."""
    for view in views(data):
        for _at, edid in edids(view):
            if a_persons(edid, own):
                for n in range(0, len(edid), 128):
                    of_block(items, edid[n:n + 128])
        for m in LABEL.finditer(view):
            label, value = m[1].lower(), value_of(m)
            if label in (b"model", b"product id") or value.isdigit() and len(value) < 5:       # too short to be looked for everywhere
                continue
            add(items, value, "code" if label in (b"manufacturer", b"maker") and len(value) <= 6 else "text")
        for m in CONNECTED.finditer(view):
            add(items, m[1], "text")


def pattern(value, kind):
    """The item with the borders and the case that it needs: a short one is not looked for inside a word."""
    out = re.escape(value)
    if kind == "raw":
        return re.compile(out)
    if kind != "text" or len(value) < 6:
        out = rb"(?<![A-Za-z0-9])" + out + rb"(?![A-Za-z0-9]|-\d)"          # "HDMI-0" is a connector, also when a monitor calls itself "HDMI"
    return re.compile(out, re.IGNORECASE if kind == "number" or (kind == "text" and len(value) >= 4) else 0)


def spans(data, items, own=()):
    """[(offset, bytes)] of data that show a monitor's identity."""
    out, patterns = [], [pattern(*item) for item in sorted(items)]

    def inside(view):
        out_ = [m.span() for p in patterns for m in p.finditer(view)]
        out_ += [m.span(2) for m in LABEL.finditer(view) if value_of(m)]
        for at, edid in edids(view):
            word = at + 8 & ~3
            if a_persons(edid, own) and b"MASK" not in view[word:at + 12] and any(view[at + 8:at + len(edid)]):
                out_.append((at + 8, at + len(edid)))
        return out_

    out += inside(data)
    for raw, places in dumps(data):
        for start, end in inside(raw):
            last = places[end - 1][1]
            column = re.compile(rb"[ \t]{2,}[^\r\n]*").match(data, last)       # the characters of the same line of a hex dump
            out.append((places[start][0], column.end() if column and end - start > 16 else last))
    for raw, start, end in encoded(data):
        if inside(raw):
            out.append((start, end))
    merged = []
    for start, end in sorted(out):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end - start) for start, end in merged]
