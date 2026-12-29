"""Take what identifies a board, a machine or a person out of ioctl recordings, and mark each place.

    python3 -I mask.py OUT-FOLDER RAW.jsonl ...  [--word TEXT ...] [--identity FILE] [--text FILE ...]

--text: program output and logs (vulkaninfo, the X log): UUIDs, the board's identity, names and paths become "MASK" in a copy in OUT-FOLDER.
A monitor's EDID is masked from its maker on, with its extension blocks: it names one monitor. Its maker, model, serial string and serial number are taken
from every EDID that the files show and masked wherever they stand (monitor.py). --monitor keeps them for the next call (one file of a session, private):
a later step names the monitor without reading its EDID again.

Every line of a recording is written again with the found bytes replaced by the text "MASK" and with "masked": {field: [[offset, bytes, reason], ...]}.
A masked word is not a value: whoever compares two recordings has to leave these bytes out. The text differs from any real value on purpose, so a reader
that does not know the marks sees a difference and not a false agreement (a word of 0 would look like a value).

Found and masked: the UUID (raw and as text) and the serial number that the recordings themselves show, the ECID and PDI words, the lists of processes, the lists
of LISTS,
absolute paths, and the names of this machine, its users and the recorded programs. All files are read before the first one is written, because a UUID All files are read before the first one is written, because a UUID can
stand in a request before the reply that names it. --identity gives the real serial number and UUID of the board (one line, "SERIAL, UUID", as
nvidia-smi prints them): each of their forms is masked too, wherever it stands. The result is checked: a file in which one of the found identities is left is deleted, exit 1.
"""
import argparse, json, os, pwd, re, struct, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import monitor  # noqa: E402

MASK = b"MASK"
EDID = monitor.EDID                                          # the first 8 bytes of a monitor's data
FIXED = {0x2080013f: [(28, 16, "serial")],            # GPU_GET_OEM_BOARD_INFO.serialNumber
         0x2080014a: [(12, 256, "uuid")],              # GPU_GET_GID_INFO.data
         0x275: [(8, 256, "uuid")],                    # GPU_GET_UUID_FROM_GPU_ID.gpuUuid
         0x274: [(0, 256, "uuid")],                    # GPU_GET_UUID_INFO.gpuUuid
         0x2080018d: [(0, None, "processes")], 0x2080018e: [(0, None, "processes")]}       # GPU_GET_PIDS, GPU_GET_PID_INFO
INDEXED = {0x20800102: 4, 0x20800101: 0}               # GPU_GET_INFO: pairs (index, data) from this offset; 0x20800101 has them in its list
UNIQUE = {0x01: "ecid", 0x02: "ecid", 0x1b: "ecid", 0x23: "pdi", 0x24: "pdi"}
LISTS = {0x202: "board", 0x2080016e: "processes", 0x20800610: "i2c", 0x402c0102: "i2c",      # whole lists: the name of the board, the video
         0x602: "dump", 0x20802402: "dump", 0x20800803: "nbsi", 0x20800806: "nbsi"}              # sessions of processes, bytes of chips
DRIVER_EDID = {0x20810106, 0xa0830103}            # the virtual head answers that carry it
TEXT_UUID = re.compile(rb"(?:GPU-|MIG-)?[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
PATH = re.compile(rb"(?<![\x21-\x7e])/[A-Za-z0-9_.+@-][\x20-\x7e]{2,}")
TEXT_PATH = re.compile(rb"(?<![\x21-\x7e])/[A-Za-z0-9_.+@-][\x21-\x7e]+")     # in text a path ends at a space
FIELDS = ("in", "out", "pin", "pout")
UVM_REGISTER_GPU = "0x25"


def u32(data, at):
    return struct.unpack_from("<I", data, at)[0] if len(data) >= at + 4 else 0


def fields(row):
    """(name, bytes, setter) of each part of a record that holds memory of the program."""
    for name in FIELDS:
        if row.get(name):
            yield name, bytes.fromhex(row[name]), lambda b, n=name: row.__setitem__(n, b.hex())
    for i, part in enumerate(row.get("nested") or []):
        for name in ("in", "out"):
            if part.get(name):
                yield f"nested.{i}.{name}", bytes.fromhex(part[name]), lambda b, p=part, n=name: p.__setitem__(n, b.hex())
    for i, part in enumerate(row.get("blind") or []):              # memory at an address that no list describes
        for name in ("in", "out"):
            if part.get(name):
                yield f"blind.{i}.{name}", bytes.fromhex(part[name]), lambda b, p=part, n=name: p.__setitem__(n, b.hex())


def command(row):
    return u32(bytes.fromhex(row["in"]), 8) if row.get("nr") == "0x2a" and "uvm" not in row.get("dev", "") else None


def rows(path):
    for number, line in enumerate(Path(path).read_text(errors="replace").splitlines(), 1):
        try:
            row = json.loads(line)
            for _name, _data, _set in fields(row):
                pass
        except (ValueError, TypeError, AttributeError, KeyError):
            yield number, None                          # the last line of a program that was stopped
            continue
        yield number, row


def uuid_forms(raw):
    text = "-".join(raw.hex()[a:b] for a, b in ((0, 8), (8, 12), (12, 16), (16, 20), (20, 32))).encode()
    return {raw, raw[:8], raw[8:], text, text.upper()}


def forms(text):
    """{bytes: name of the form} of a serial number or UUID as a board or a driver could write it."""
    text, out = text.strip(), {}
    if TEXT_UUID.fullmatch(text.encode()):
        plain = text[-36:].replace("-", "")
        out.update({v: "raw" for v in uuid_forms(bytes.fromhex(plain)) if len(v) <= 16})
        out.update({text[-36:].lower().encode(): "text", text[-36:].upper().encode(): "text", plain.lower().encode(): "text", plain.upper().encode(): "text"})
        packed = bytes.fromhex(plain)
    elif len(text) >= 8 and text.isascii() and text.isalnum():
        packed = text.encode()
        out[packed] = "text"
        out[packed[-8:]] = "last 8 characters"
        out[text.encode("utf-16-le")] = "wide text"
        if text.isdigit():
            number = int(text)
            size = (number.bit_length() + 7) // 8
            if size >= 4:
                out[number.to_bytes(size, "little")] = out[number.to_bytes(size, "big")] = "number"
            even = text if len(text) % 2 == 0 else "0" + text
            out[bytes.fromhex(even)] = out[bytes.fromhex((text + "0")[:len(even)])] = "two digits in a byte"
    else:
        return {}
    for shift in range(4):                              # 32-bit words with the bytes turned round
        part = packed[shift:shift + (len(packed) - shift) // 4 * 4]
        if len(part) >= 8:
            out.setdefault(b"".join(part[i:i + 4][::-1] for i in range(0, len(part), 4)), "turned words")
    return {k: v for k, v in out.items() if len(set(k)) > 2}


def identity_forms(path):
    """{bytes: reason} of the file that --identity names. A board without a serial number says so in brackets."""
    out = {}
    for item in re.split(r"[,\n]", Path(path).read_text()):
        reason = "uuid" if TEXT_UUID.fullmatch(item.strip().encode()) else "serial"
        out.update(dict.fromkeys(forms(item), reason))
    return out


def identities(paths):
    """{bytes: reason} that the recordings show about the board."""
    found = {}
    for path in paths:
        for _n, row in rows(path):
            if row is None:
                continue
            number, data = command(row), {n: d for n, d, _s in fields(row)}
            for name in ("pin", "pout"):
                body = data.get(name, b"")
                if number in (0x2080014a, 0x275, 0x274):
                    at = FIXED[number][0][0]
                    raw = body[at:at + 16]
                    if any(raw) and not raw.startswith((b"GPU-", b"MIG-")) and not TEXT_UUID.match(raw):
                        found.update(dict.fromkeys(uuid_forms(raw), "uuid"))
                if number == 0x2080013f:
                    serial = body[28:44].split(b"\0")[0]
                    if len(serial) >= 5:
                        found[serial] = "serial"
            if "uvm" in row.get("dev", "") and row.get("nr") == UVM_REGISTER_GPU and any(data.get("in", b"")[:16]):
                found.update(dict.fromkeys(uuid_forms(data["in"][:16]), "uuid"))
            for body in data.values():
                for m in TEXT_UUID.finditer(body):
                    found.update(dict.fromkeys(uuid_forms(bytes.fromhex(m[0].decode()[-36:].replace("-", ""))), "uuid"))
    return {k: v for k, v in found.items() if any(k)}


def names(words):
    """Names of this machine, its people and the given programs."""
    out = {os.uname().nodename.encode(): "machine", os.uname().nodename.split(".")[0].encode(): "machine"}
    for user in pwd.getpwall():
        if user.pw_uid >= 1000 and user.pw_uid < 60000:
            out.update({user.pw_name.encode(): "user", user.pw_dir.encode(): "path"})
    out.update({w.encode(): "program" for w in words})
    return {k: v for k, v in out.items() if len(k) >= 4 and k not in (b"root", b"nvidia")}


def drivers_own(number, name):
    """Is this field the reply that carries the driver's own virtual monitor? Told apart by the request, not by the bytes."""
    return number in DRIVER_EDID and (name == "pout" or name.startswith("nested.") and name.endswith(".out"))


def monitors(paths, items):
    """Adds to items what the files (recordings and texts) show of a monitor; returns the driver's own EDIDs, which are left out."""
    own, recordings = set(), [p for p in paths if p.suffix == ".jsonl"]
    for path in recordings:
        for _n, row in rows(path):
            if row is not None:
                for name, data, _set in fields(row):
                    if drivers_own(command(row), name):
                        own.update(bytes(e[:128]) for _at, e in monitor.edids(data))
    for path in paths:
        if path.suffix != ".jsonl":
            monitor.collect(path.read_bytes(), items, own)
            continue
        for _n, row in rows(path):
            if row is not None:
                for name, data, _set in fields(row):
                    if not drivers_own(command(row), name):
                        monitor.collect(data, items, own)
    return own


def monitor_left(path, items, own=(), recording=False):
    """The number of places in a file that still show a monitor."""
    if not recording and path.suffix != ".jsonl":
        return len(monitor.spans(path.read_bytes(), items, own))
    return sum(len(monitor.spans(data, items, own)) for _n, row in rows(path) if row is not None
               for name, data, _set in fields(row) if not drivers_own(command(row), name))


def load_monitor(path):
    return {(bytes.fromhex(v), kind) for v, kind in json.loads(path.read_text())} if path and path.exists() else set()


def spans(number, name, data, wanted, items=(), own=()):
    """[(offset, bytes, reason)] of one field."""
    out, reply = [], name in ("pin", "pout")
    if reply and number in FIXED:
        out += [(at, len(data) - at if n is None else n, why) for at, n, why in FIXED[number]]
    if number in INDEXED and (reply if INDEXED[number] else name.startswith("nested")):
        for at in range(INDEXED[number], len(data) - 7, 8):
            why = UNIQUE.get(u32(data, at) & 0xffffff)
            if why and at // 8 < (u32(data, 0) if INDEXED[number] else len(data) // 8):
                out.append((at + 4, 4, why))
    if number in LISTS and name.startswith("nested"):
        out.append((0, len(data), LISTS[number]))
    for secret, why in wanted.items():
        at = data.find(secret)
        while at >= 0:
            out.append((at, len(secret), why))
            at = data.find(secret, at + 1)
    if not drivers_own(number, name):                          # the driver's own virtual monitor: no person's, and an answer we need
        out += [(at + 8, 128 * monitor.blocks(data, at) - 8, "edid") for at, _edid in monitor.edids(data)]
        out += [(at, n, "monitor") for at, n in monitor.spans(data, items, own)]
    out += [(m.start(), len(m[0]), "path") for m in PATH.finditer(data) if not m[0].startswith(b"/dev/nvidia")]
    return out


def mask(data, found):
    """(bytes, marks): whole words of 4 bytes; empty ones stay as they are, they tell nothing."""
    data, words = bytearray(data), {}
    for at, n, why in found:
        for word in range(at & ~3, min(at + n, len(data)), 4):
            if any(data[word:word + 4]):
                words.setdefault(word, why)
    marks = []
    for word in sorted(words):
        n = min(4, len(data) - word)
        data[word:word + n] = MASK[:n]
        if marks and marks[-1][0] + marks[-1][1] == word and marks[-1][2] == words[word]:
            marks[-1][1] += n
        else:
            marks.append([word, n, words[word]])
    return bytes(data), marks


def mask_text(data, wanted, items=(), own=()):
    """A program's text with identities, names and paths replaced."""
    for at, n in reversed(monitor.spans(data, items, own)):
        data = data[:at] + MASK + data[at + n:]
    data = TEXT_UUID.sub(MASK, data)
    for secret in sorted(wanted, key=len, reverse=True):
        if secret.isascii() and secret.decode().isprintable():
            data = data.replace(secret, MASK)
    return TEXT_PATH.sub(lambda m: m[0] if m[0].startswith(b"/dev/nvidia") else MASK, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("raw", type=Path, nargs="*")
    parser.add_argument("--text", type=Path, nargs="+", default=[])
    parser.add_argument("--word", action="append", default=[])
    parser.add_argument("--identity", type=Path)
    parser.add_argument("--monitor", type=Path)
    args = parser.parse_args()
    if any(p.parent.resolve() == args.out.resolve() for p in args.raw + args.text):
        sys.exit("the masked files need their own folder")
    board = {**identities(args.raw), **(identity_forms(args.identity) if args.identity else {})}
    wanted, bad = {**names(args.word), **board}, 0
    items = load_monitor(args.monitor)
    own = monitors(args.raw + args.text, items)
    if args.monitor:
        args.monitor.write_text(json.dumps(sorted([v.hex(), kind] for v, kind in items)))
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for path in args.text:
        target = args.out / path.name
        target.write_bytes(mask_text(path.read_bytes(), wanted, items, own))
        if monitor_left(target, items, own):
            target.unlink()
            print(f"{path.name}: a monitor's identity was left, file deleted")
            bad = 1
    for path in args.raw:
        target, count, lost, total = args.out / (path.name + ".part"), {}, 0, 0        # it gets its name after the check
        with open(target, "w") as f:
            for _n, row in rows(path):
                if row is None:
                    lost += 1
                    continue
                total += 1
                number, marks = command(row), {}
                for name, data, put in list(fields(row)):
                    new, found = mask(data, spans(number, name, data, wanted, items, own))
                    if found:
                        put(new)
                        marks[name] = found
                        for _at, n, why in found:
                            count[why] = count.get(why, 0) + n
                if marks:
                    row["masked"] = marks
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
        left = sum(any(s in data for s in wanted) for _n, row in rows(target) for _name, data, _s in fields(row))
        print(f"{path.name}: {total} records, {lost} unreadable lines left out, masked bytes: " + (", ".join(f"{k} {v}" for k, v in sorted(count.items())) or "none"))
        left += monitor_left(target, items, own, recording=True)
        if left:
            target.unlink()
            print(f"{path.name}: an identity was left in {left} places, file deleted")
            bad = 1
        else:
            target.rename(args.out / path.name)
    sys.exit(bad)


if __name__ == "__main__":
    main()
