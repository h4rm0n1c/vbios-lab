#!/usr/bin/env python3
"""Take the methods out of the command memory that nv_ioctl_capture.c copied (NV_CAPTURE_PUSH).

    python3 -I pbscan.py COPIES-FOLDER RECORDING.jsonl ...   > methods.tsv

Runs on the recording machine: the copies never leave it. The output holds method numbers and counts; data words only for SET_OBJECT and for the
software methods of the card (SOFTWARE, below), so no inline data (pictures, shader code) goes out.

"gpfifo": the method is in a segment that a GPFIFO entry names (the entry points into a copy and the segment parses to its last word).
"scan":   the method is in a run of well-formed packets somewhere in a copy. Other memory can look like that: a weaker finding.
The class of a subchannel comes from SET_OBJECT in the copies of the same process; without one, from the usual numbering (0 3D, 1 compute),
and the class then ends in "?". Which 3D and compute class that is comes from the recorded allocations (of the process, else of the whole session), so
C397 and C3C0 on a V100 and B097 and B0C0 on a GM107. Not seen at all: methods that an MME macro sends from the GPU (the macro calls are counted).
"""
import json, struct, sys
from pathlib import Path

# byte method numbers that stock 580.178.04 hands to the driver: its handler _nv031677rm picks a table by class (.rodata 0x5e02d48, read statically).
# GM107, B097: 0128 _nv013595rm, 012c _nv013596rm, 02dc _nv013598rm, 02f0 _nv013594rm, 1014 _nv013600rm, 1280 _nv013601rm, 1528 _nv013608rm.
# GM107, B0C0: 0220 _nv013600rm, 1528 _nv013608rm.
SOFTWARE = {0xb097: {0x0128, 0x012c, 0x02dc, 0x02f0, 0x1014, 0x1280, 0x1528},
            0xb0c0: {0x0220, 0x1528},
            0xc397: {0x1528, 0x10b0, 0x10b4, 0x10b8, 0x10bc, 0x10c0, 0x10c8, 0x022c, 0x02dc, 0x1014, 0x1280, 0x0128, 0x012c, 0x02f0},
            0xc3c0: {0x1528, 0x022c, 0x0230, 0x0238, 0x023c, 0x0250, 0x0220}}
CONVENTION = {0: 0xc397, 1: 0xc3c0}
CLASSES = {0xc397, 0xc3c0, 0xc3b5, 0x902d, 0xa140, 0xc5c0, 0xc597, 0xc3b0, 0xc3b7, 0xb097, 0xb197, 0xb0c0, 0xb1c0, 0xb0b5}
MACRO = 0x3800                                   # CALL_MME_MACRO and above, on the 3D and compute classes
LOOSE_PACKETS = 4


def packet(words, at):
    """(end, sec_op, subchannel, [(byte method, data)]) of the packet at `at`, or None. A zero word is a no-operation with no method."""
    head = words[at]
    op, count, subch, method = head >> 29, head >> 16 & 0x1fff, head >> 13 & 7, (head & 0xfff) * 4
    if head == 0:
        return at + 1, 0, 0, []
    if op == 4:
        return at + 1, op, subch, [(method, count)]
    if op not in (1, 3, 5) or not count or head & 0x1000 or at + 1 + count > len(words):
        return None
    step = {1: lambda i: 4 * i, 3: lambda i: 0, 5: lambda i: 4 * bool(i)}[op]
    return at + 1 + count, op, subch, [(method + step(i), words[at + 1 + i]) for i in range(count)]


def segment(words):
    """The packets of a whole pushbuffer segment, or None if a word of it is not well-formed."""
    at, out = 0, []
    while at < len(words):
        if words[at] >> 29 == 7:                 # END_PB_SEGMENT
            break
        p = packet(words, at)
        if p is None:
            return None
        out.append((at, p[2], p[3]))
        at = p[0]
    return out if any(m for _a, _s, m in out) else None


def runs(words):
    """Runs of well-formed packets in any memory, each [(word offset, subchannel, methods)]."""
    at, run = 0, []
    while at < len(words):
        p = packet(words, at) if words[at] else None
        if p is None or not p[3]:
            if run:
                yield run
            run = []
            at += 1
        else:
            run.append((at, p[2], p[3]))
            at = p[0]
    if run:
        yield run


def load(folder, recordings):
    """(copies, va, skipped, usual): copies = [dict(pid, name, addr, handle, offset, words)], va = [(pid, start, end, copy, byte of the copy at start)]."""
    copies, gpu_maps, skipped, classes = [], [], [], set()
    for path in recordings:
        for line in Path(path).read_text(errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("nr") == "0x2b" and row.get("rc") == 0 and len(row.get("in", "")) >= 32:       # RM_ALLOC: the class at 12
                classes.add((row.get("pid"), struct.unpack_from("<I", bytes.fromhex(row["in"]), 12)[0]))
            if row.get("call") == "snapshot":
                if "file" not in row:
                    skipped.append(row)
                    continue
                data = (Path(folder) / row["file"]).read_bytes()
                copies.append(dict(row, words=memoryview(data[:len(data) // 4 * 4]).cast("I")))
            elif row.get("nr") == "0x57" and row.get("rc") == 0:          # RM_MAP_MEMORY_DMA: where the GPU sees a memory object
                out = bytes.fromhex(row["out"])
                if len(out) >= 60 and not struct.unpack_from("<I", out, 56)[0]:
                    memory, offset, length = struct.unpack_from("<I", out, 12)[0], *struct.unpack_from("<QQ", out, 16)
                    gpu_maps.append((row["pid"], memory, offset, length, struct.unpack_from("<Q", out, 48)[0]))
    va = []
    for c in copies:
        size = len(c["words"]) * 4
        va.append((c["pid"], int(c["addr"], 16), int(c["addr"], 16) + size, c, 0))        # CUDA: the GPU address is the program's
        for pid, memory, offset, length, gpu in gpu_maps:
            if pid == c["pid"] and memory == c["handle"]:
                start, end = max(offset, c["offset"]), min(offset + length, c["offset"] + size)
                if start < end:
                    va.append((pid, gpu + start - offset, gpu + end - offset, c, start - c["offset"]))
    return copies, va, skipped, usual(classes)


def usual(classes):
    """{(pid, subchannel): class} of the usual numbering, from the (pid, class) pairs that were allocated; pid None: the whole session."""
    out = {}
    for subch, low in enumerate((0x97, 0xc0)):
        for pid in {None, *(p for p, _c in classes)}:
            found = {c for p, c in classes if (pid is None or p == pid) and c in CLASSES and c & 0xff == low and c >= 0xb000}
            if len(found) == 1:
                out[(pid, subch)] = found.pop()
    return out


def gpfifo_segments(copies, va):
    """{(pid, copy name, first word, words): packets} of the segments that an 8-byte GPFIFO entry names."""
    by_pid = {}
    for pid, start, end, copy, byte in va:
        by_pid.setdefault(pid, []).append((start, end, copy, byte))
    out = {}
    for c in copies:
        w, regions = c["words"], by_pid[c["pid"]]
        low, high = min(r[0] for r in regions), max(r[1] for r in regions)
        for i in range(0, len(w) - 1, 2):
            entry0, entry1 = w[i], w[i + 1]
            length = entry1 >> 10 & 0x1fffff
            address = (entry1 & 0xff) << 32 | entry0 & ~3
            if not length or entry0 & 2 or not low <= address < high:
                continue
            for start, end, copy, byte in regions:
                if start <= address and address + 4 * length <= end:
                    first = (byte + address - start) // 4
                    key = (c["pid"], copy["name"] if "name" in copy else copy["file"], first, length)
                    if key not in out:
                        packets = segment(copy["words"][first:first + length])
                        if packets:
                            out[key] = packets
                    break
    return out


def scan(copies, va, convention=None):
    """{(pid, confidence, class text, method): [count, set of data]} and the number of macro calls."""
    segments = gpfifo_segments(copies, va)
    loose = {}
    for c in copies:
        for run in runs(c["words"]):
            if len(run) >= LOOSE_PACKETS or any(m == [(0, d)] and d & 0xffff in CLASSES for _a, _s, m in run for _m, d in m[:1]):
                for at, subch, methods in run:
                    loose[(c["pid"], c["file"], at)] = (subch, methods)
    bound = {}
    every = [(pid, p[1], p[2]) for (pid, *_), packets in segments.items() for p in packets] + [(k[0], *v) for k, v in loose.items()]
    for pid, subch, methods in every:
        for method, data in methods:
            if method == 0 and data & 0xffff in CLASSES:
                bound.setdefault((pid, subch), set()).add(data & 0xffff)
    found, covered, macros = {}, set(), 0

    def add(pid, how, subch, methods):
        nonlocal macros
        classes = bound.get((pid, subch))
        usually = (convention or {}).get((pid, subch), (convention or {}).get((None, subch), CONVENTION.get(subch)))
        cls = next(iter(classes)) if classes and len(classes) == 1 else usually
        text = "host" if cls is None else f"{cls:04x}" + ("" if classes and len(classes) == 1 else "?")
        for method, data in methods:
            if method < 0x100 and method:        # methods of the channel itself, the same for every subchannel
                name = "host"
            else:
                name = text
            if cls in SOFTWARE and method >= MACRO:
                macros += 1
            entry = found.setdefault((pid, how, name, method), [0, set()])
            entry[0] += 1
            if method == 0 or method in SOFTWARE.get(cls, ()):
                entry[1].add(data)

    for (pid, name, first, _length), packets in segments.items():
        for at, subch, methods in packets:
            if (pid, name, first + at) not in covered:
                covered.add((pid, name, first + at))
                add(pid, "gpfifo", subch, methods)
    for (pid, name, at), (subch, methods) in loose.items():
        if (pid, name, at) not in covered:
            add(pid, "scan", subch, methods)
    return found, macros, len(segments)


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    copies, va, skipped, convention = load(argv[0], argv[1:])
    found, macros, segments = scan(copies, va, convention)
    print(f"# copies {len(copies)}, bytes {sum(4 * len(c['words']) for c in copies)}, not read {len(skipped)}, gpfifo segments {segments}, macro calls {macros}")
    for s in skipped:
        print(f"# not read: pid {s['pid']} class {s['class']:#x} length {s['length']}: {s['skipped']}")
    print("pid\thow\tclass\tmethod\tsoftware\tcount\tdata")
    for (pid, how, cls, method), (count, data) in sorted(found.items()):
        number = int(cls[:4], 16) if cls != "host" else None
        software = "yes" if method in SOFTWARE.get(number, ()) else ""
        values = ",".join(f"{d:x}" for d in sorted(data)[:8]) + (",..." if len(data) > 8 else "")
        print(f"{pid}\t{how}\t{cls}\t{method:04x}\t{software}\t{count}\t{values}")


if __name__ == "__main__":
    main(sys.argv[1:])
