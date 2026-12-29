"""Build replay/requests.tsv: every recorded program request once, with its sender. Imported by nvx_replay.py (`collect`)."""
import collections, json, os, re, struct, sys, tempfile
from pathlib import Path

# Recordings with bytes: (name, sender, program, folders under BASE, file name pattern). `from_stock` tells which driver answered.
REC_FULL = "recordings/gm107"  # masked by capture/mask.py; lists, whole UVM blocks, mmaps
CAPTURES = [
    ("cuda-750ti", "CUDA", "cuda-basic", [], "*.jsonl"),
    ("cuda-perf-750ti", "CUDA", "gm107-perf", [REC_FULL], "cuda-*.jsonl"),
    ("cuda-old-750ti", "CUDA", "cuda-basic", [REC_FULL], "old-*.jsonl"),
    ("smi-750ti", "nvidia-smi", "nvidia-smi", [REC_FULL], "smi*.jsonl"),
    # Public: two runs of native-hello on stock 580.178.04, eight V100-SXM2.
    ("cuda-v100", "CUDA", "native-hello", ["reports/native-hello-original-580"], "rea-ioctl-[np]*-*.json"),
]
# A recording of another chip than the GM107. Its requests go to a list of their own (requests-CHIP.tsv): they are never counted with the others.
# The second value is the PCI place (GPU id) of the card that the offline world is made from; the list names it as the card of the other recordings.
OWN_CHIP = {"cuda-v100": ("GV100", 0xb300)}
LISTED_GPU = 0xa00
# Recordings that kept only the number, the size and the status.
GOLDEN = "captures/golden/stock-620.73.04.json"                       # RTX 4060 Laptop, stock 620.73.04
GRAPHICS = "reports/graphics-rea/R0-graphics-delta.md"                # the same card: Vulkan and OpenGL programs
SENDER = {"cuda-basic": "CUDA", "nvidia-smi": "nvidia-smi", "nvidia-smi-L": "nvidia-smi", "vulkaninfo-full": "Vulkan",
          "vulkaninfo-summary": "Vulkan", "vkcube-display": "Vulkan", "eglinfo": "OpenGL", "gl-vk-probe": "OpenGL"}
COLUMNS = ["kind", "number", "size", "input", "senders", "sources", "times", "target_class", "handles", "pointers", "bytes_known",
           "driver", "chip", "status", "output", "output_varies", "input_unknown", "output_unknown", "lists", "sender_times"]
NUMBERS = {0x2a: "control", 0x2b: "alloc", 0x4e: "map", 0x29: "free"}
# Replies that identify a board or a person's machine: serial number, UUID, PCI place, process ids. The bytes are not kept.
PRIVATE = {0x2080014a, 0x2080013f, 0x20800156, 0x205, 0x275, 0x204, 0x215, 0x216, 0x20801801, 0x20800403, 0x2080018d, 0x101}
# Lists that the public headers give as lists of object handles: each of their words that is not 0 is a handle.
HANDLE_LISTS = {(0x80170d, 8)}  # NV0080_CTRL_FIFO_GET_CHANNELLIST_PARAMS.pChannelHandleList (ctrl0080fifo.h)
VARIANTS = 24  # distinct inputs kept of one request of one program; the summary says how many were seen


def pointers(data):
    """Offsets of the 8-byte words that are an address of the program: Linux puts the program at 0x55.. or 0x56.. and its libraries,
    stack and maps at 0x7e.. or 0x7f... Two class numbers side by side (0x0000506f_0000a06f) are not in these ranges."""
    return [o for o in range(0, len(data) - 7, 8) if struct.unpack_from("<Q", data, o)[0] >> 40 in (0x55, 0x56, 0x7e, 0x7f)]


def clean(data, secrets):
    """(bytes, pointer offsets, spans of identities): addresses of the program and known identities become zero.
    A span is (offset, length). Zeros made here are unknown bytes, not a value: the caller must keep the places."""
    at, spans = pointers(data), []
    data = bytearray(data)
    for o in at:
        data[o:o + 8] = bytes(8)
    for secret in secrets:
        i = data.find(secret)
        while i >= 0:
            data[i:i + len(secret)] = bytes(len(secret))
            spans.append((i, len(secret)))
            i = data.find(secret)
    return bytes(data), at, sorted(spans)


def spans_text(spans):
    return ",".join(f"{at:#x}:{n}" for at, n in spans)


def reply_of(answers):
    """(status, reply, unknown spans or "all", whether the status varies) of the recorded answers of one request:
    a Counter of (status, reply, unknown spans or "all"). A word that is not the same in all of them is unknown too."""
    status = answers.most_common(1)[0][0][0]
    same = [a for a, _ in answers.most_common() if a[0] == status]
    varies = len({a[0] for a in answers}) > 1
    if any(a[2] == "all" for a in same):
        return status, b"", "all", varies
    size = max(len(a[1]) for a in same)
    replies = [a[1].ljust(size, b"\0") for a in same]
    spans = {span for a in same for span in a[2]}
    spans |= {(o, 4) for o in range(0, size, 4) if len({r[o:o + 4] for r in replies}) > 1}
    reply = bytearray(replies[0])
    for at, n in spans:
        reply[at:at + n] = bytes(len(reply[at:at + n]))
    return status, bytes(reply).rstrip(b"\0"), sorted(spans), varies


def from_stock(path):
    return any(mark in str(path) for mark in ("stock", "C2flags", "rec-gm107", "original-580"))


def moved(data, card):
    """`data` with the words that name the PCI place `card` exchanged for the listed one (nvx_paths.moved, for one card)."""
    data = bytearray(data)
    for at in range(0, len(data) - 3, 4):
        if u32(data, at) == card:
            struct.pack_into("<I", data, at, LISTED_GPU)
    return bytes(data)


def from_evidence(files, folder, card):
    """REA evidence files as masked recordings in `folder`, in the form of nv_ioctl_capture.c; the place of the card is the listed one."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "capture"))
    import from_frida
    from_frida.write_masked(folder, [(p.stem, p) for p in files])
    out = []
    for p in files:
        path, rows = folder / f"{p.stem}.jsonl", []
        for row in records(path):
            for name in ("pin", "pout"):
                if card and row.get(name):
                    row[name] = moved(bytes.fromhex(row[name]), card).hex()
            rows.append(json.dumps(row))
        path.write_text("".join(f"{r}\n" for r in rows))
        out.append(path)
    return out


def unmarked(data, marks):
    """(data with zeros in the words that capture/mask.py took out, their spans). No value stands there."""
    data, spans = bytearray(data), []
    for at, n, _why in marks or []:
        data[at:at + n] = bytes(len(data[at:at + n]))
        spans.append((at, n))
    return bytes(data), spans


def note_handle(row, made):
    """Keep the value that this request proposes as an object handle: NV_ESC_RM_ALLOC (also a refused one), _ALLOC_MEMORY and
    _DUP_OBJECT all have it at byte 8. `made` says that a word is a handle where no allocation gave its class."""
    if "uvm" not in row.get("dev", "") and int(row["nr"], 16) in (0x27, 0x2b, 0x34):
        if handle := u32(bytes.fromhex(row["in"]), 8):
            made.add(handle)


def embedded(row, classes, made=()):
    """([(offset of the pointer, bytes sent, bytes received)] of the lists behind pointers that the recorder saved,
    {(offset of the pointer, offset in the sent list): (class of the object or None if the recording does not show it, raw handle)}).
    The sent bytes of a handle are 0 here: it differs in every run. The raw handle stays in memory; nothing writes it."""
    out, handles, masked = [], {}, row.get("masked") or {}
    command = u32(bytes.fromhex(row["in"]), 8)
    for number, part in enumerate(row.get("nested") or []):
        sent = bytearray(unmarked(bytes.fromhex(part.get("in") or ""), masked.get(f"nested.{number}.in"))[0])
        back = unmarked(bytes.fromhex(part.get("out") or ""), masked.get(f"nested.{number}.out"))[0]
        for o in range(0, len(sent) - 3, 4):
            handle = u32(sent, o)
            if handle and (handle in classes or handle in made or (command, part["at"]) in HANDLE_LISTS):
                handles[part["at"], o] = classes.get(handle), handle
                sent[o:o + 4] = bytes(4)
        out.append((part["at"], bytes(sent), back))
    return sorted(out), handles


def echoed(lists, handles, base):
    """(offset, 4) of each handle that a list gives back, in a reply of `base` bytes of block and then the lists."""
    out = []
    for at, _sent, back in lists:
        out += [(base + o, 4) for (where, o), (_cls, raw) in sorted(handles.items()) if where == at and u32(back, o) == raw]
        base += len(back)
    return out


def cut(row):
    """True if the record says that it lacks bytes of the request."""
    return bool(row.get("top_size") is not None or row.get("param_truncated") or any(part.get("cut") for part in row.get("nested") or []))


def events(path):
    """The records that are no ioctl ("call": mmap, munmap, mremap, poll, ...), in the order of the file. Old recordings have none."""
    for line in open(path, errors="replace"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if "call" in row:
            yield row


def list_marks(row, command, base):
    """Places of the lists, in a reply of `base` bytes of block and then the lists, that are no value: the masked words, and the whole
    list of GPU_GET_ID_INFO, which is the name of the board."""
    out, masked = [], row.get("masked") or {}
    for number, part in sorted(enumerate(row.get("nested") or []), key=lambda item: item[1]["at"]):
        length = len(part.get("out") or "") // 2
        out += [(base + at, n) for at, n, _why in masked.get(f"nested.{number}.out") or []]
        if command == 0x202:
            out.append((base, length))
        base += length
    return out


def lists_text(lists, handles):
    """The `lists` column: offset:hex of each sent list, then, where it holds handles, :offset=class,... ("?": class not known)."""
    items = []
    for at, sent, _back in lists:
        named = ",".join(f"{o:#x}={'?' if cls is None else hex(cls)}" for (where, o), (cls, _raw) in sorted(handles.items()) if where == at)
        items.append(f"{at:#x}:{sent.hex()}" + (f":{named}" if named else ""))
    return ";".join(items)


def parse_lists(text):
    """[(offset of the pointer, bytes sent, {offset of a handle: class or None})] of the `lists` column."""
    out = []
    for item in filter(None, (text or "").split(";")):
        at, sent, *named = item.split(":")
        handles = (part.split("=") for part in "".join(named).split(",") if part)
        out.append((int(at, 16), bytes.fromhex(sent), {int(o, 16): None if cls == "?" else int(cls, 16) for o, cls in handles}))
    return out


def u32(data, at):
    return struct.unpack_from("<I", data, at)[0] if len(data) >= at + 4 else 0


def records(path):
    for line in open(path, errors="replace"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if "nr" in row and row.get("in") is not None:
            yield row


def secrets_of(paths, read=records):
    """Raw and text forms of the UUIDs that the recordings hold."""
    found = set()
    for path in paths:
        for row in read(path):
            if row["nr"] == "0x2a" and "uvm" not in row.get("dev", "") and u32(bytes.fromhex(row["in"]), 8) == 0x2080014a:
                out = bytes.fromhex(row.get("pout") or "")
                if len(out) >= 28 and any(out[12:28]):
                    raw = out[12:28]
                    text = "-".join(raw.hex()[a:b] for a, b in ((0, 8), (8, 12), (12, 16), (16, 20), (20, 32)))
                    found |= {raw, text.encode()}
    return found


CHANNEL_LIST = 0x80170d
DONOR = "old-hello.jsonl"  # native-hello in REC_FULL, the program of the cuda-750ti recordings


def identities(path):
    """One per request of a recording: what the program sent, without what differs between two runs (handles become their class,
    addresses of the program a mark). Two runs of one program agree in it as long as they did the same."""
    classes = {}
    for r in records(path):
        nr, uvm = int(r["nr"], 16), "uvm" in r.get("dev", "")
        top, back = bytes.fromhex(r["in"]), bytes.fromhex(r.get("out") or r["in"])
        kind = "uvm" if uvm else NUMBERS.get(nr, "ioctl")
        number, target, data = nr, 0, b""
        if kind == "control":
            number, target = u32(top, 8), classes.get(u32(top, 4), 0 if u32(top, 4) != u32(top, 0) else 0x41)
            data = bytearray(bytes.fromhex(r.get("pin") or ""))
            for o in range(0, len(data) - 3, 4):
                if u32(data, o) in classes:
                    data[o:o + 4] = b"HNDL"
            for o in pointers(data):
                data[o:o + 8] = b"ADDRESS!"
        elif kind == "alloc":
            number, target = u32(top, 12), classes.get(u32(top, 4), 0)
            if u32(back, 40 if len(back) >= 48 else 28) == 0:
                classes[u32(back, 8)] = number or 0x41
        yield (kind, number, target, bytes(data))


def covered(run, donor):
    """How many channel list requests of `run` are also in `donor`: the n-th of both, with the same bytes, after the same requests in
    the same order. Both are lists of identities()."""
    mine, theirs = ([i for i, k in enumerate(seq) if k[:2] == ("control", CHANNEL_LIST)] for seq in (run, donor))
    return sum(run[:i + 1] == donor[:j + 1] for i, j in zip(mine, theirs))


class Instances:
    """Which channel group or channel of a recorded program a request is about: "grpN" or "chN", N the order of its allocation in that program.
    An object under a channel stands for its channel. Handles differ from run to run; this order does not."""

    def __init__(self):
        self.label, self.made = {}, collections.Counter()

    def alloc(self, handle, parent, cls):
        """A successful allocation."""
        kind = "grp" if cls == 0xa06c else "ch" if cls >= 0x906f and cls & 0xff == 0x6f else None
        if kind:
            self.made[kind] += 1
            self.label[handle] = f"{kind}{self.made[kind]}"
        elif self.label.get(parent, "").startswith("ch"):
            self.label[handle] = self.label[parent]
        else:
            self.label.pop(handle, None)

    def of(self, handles):
        """The labels of these handles, joined with "+"; "" if none has one."""
        return "+".join(dict.fromkeys(self.label[h] for h in handles if h in self.label))


def capture(base, name, sender, program, folders, pattern="*.jsonl"):
    files = sorted(p for folder in folders for p in (base / folder).rglob(pattern)
                   if p.suffix == ".json" or '"pin"' in p.open(errors="replace").read(200000))
    # The same recording is kept in several places; one copy counts.
    unique, seen = [], set()
    for p in files:
        key = p.read_bytes()
        if hash(key) not in seen:
            seen.add(hash(key))
            unique.append(p)
    if unique and unique[0].suffix == ".json":
        with tempfile.TemporaryDirectory(prefix="nvx-evidence-") as folder:
            read = from_evidence(unique, Path(folder), OWN_CHIP.get(name, (None, 0))[1])
            return (unique, *count_requests(base, list(zip(unique, read))))
    return (unique, *count_requests(base, [(p, p) for p in unique]))


def count_requests(base, files, nth=False):
    """(count, rows) of capture(). `files`: (file under `base` that says who answered, recording to read).
    With `nth`: a request about another channel or channel group is another row; each row has its label (Instances) in "nth"."""
    secrets, rows, count = secrets_of([p for _source, p in files]), {}, 0
    for source, path in files:
        stock = from_stock(source.relative_to(base))
        classes, made, instances = {}, set(), Instances()
        for r in records(path):
            note_handle(r, made)
            nr, uvm = int(r["nr"], 16), "uvm" in r.get("dev", "")
            top, out = bytes.fromhex(r["in"]), bytes.fromhex(r.get("out") or r["in"])
            kind = "uvm" if uvm else NUMBERS.get(nr, "ioctl")
            count += 1
            number, data, target, answer = nr, top, 0, (None, b"")
            lists, named, echoes, marked, masked = [], {}, [], [], r.get("masked") or {}
            label = ""
            if kind == "control":
                number, target = u32(top, 8), classes.get(u32(top, 4), 0 if u32(top, 4) != u32(top, 0) else 0x41)
                data, hidden_in = unmarked(bytes.fromhex(r.get("pin") or ""), masked.get("pin"))
                reply, marked = unmarked(bytes.fromhex(r.get("pout") or ""), masked.get("pout"))
                answer = (u32(out, 28), reply)
                lists, named = embedded(r, classes, made)
                lists = [(at, clean(sent, secrets)[0], clean(back, secrets)[0]) for at, sent, back in lists]
            elif kind == "alloc":
                number, target = u32(top, 12) or 0x41, classes.get(u32(top, 4), 0)
                if u32(top, 4) == u32(top, 0):
                    target = 0x41 if u32(top, 0) else 0
                status = u32(out, 40 if len(out) >= 48 else 28)
                if status == 0:
                    classes[u32(out, 8)] = number
                    instances.alloc(u32(out, 8), u32(top, 4), number)
                answer = (status, b"")
            elif kind == "map":
                target, answer = classes.get(u32(top, 8), 0), (u32(out, 40), b"")
            elif kind == "free":
                target, answer = classes.get(u32(top, 8), 0), (u32(out, 12), b"")
            handles = {}
            # A UVM block is kept whole; UVM_MAP_EXTERNAL_ALLOCATION names its objects after byte 0x2400.
            for o in range(0, (len(data) if uvm else min(len(data), 0x400)) - 3, 4):
                h = u32(data, o)
                if h in classes:
                    handles[o] = classes[h]
            if nth and kind == "control":
                label = instances.of([u32(top, 4), *(u32(data, o) for o in handles), *(raw for _cls, raw in named.values())])
            data, at, hidden = clean(data, secrets)
            if kind == "control":
                hidden = sorted({*hidden, *hidden_in})
            data = bytearray(data)
            if lists:  # the lists stand for the pointers; the reply of such a request is its block followed by the lists
                for o, _sent, _back in lists:
                    data[o:o + 8] = bytes(len(data[o:o + 8]))
                at = [o for o in at if o not in {where for where, _s, _b in lists}]
                block = bytearray(answer[1].ljust(len(data), b"\0"))
                for o, _sent, _back in lists:
                    block[o:o + 8] = bytes(len(block[o:o + 8]))
                echoes = echoed(lists, named, len(block))
                marked = [*marked, *list_marks(r, number, len(block))]
                block = bytearray(bytes(block) + b"".join(back for _o, _sent, back in lists))
                for o, n in echoes:
                    block[o:o + n] = bytes(n)
                answer = (answer[0], bytes(block))
            text = lists_text(lists, named)
            for o in handles:  # handles differ in every run; the class of the object is what counts
                data[o:o + 4] = bytes(4)
            if kind == "alloc":
                data, handles, at, hidden = data[12:16], {}, [], []
            elif kind == "free":
                data, handles, at, hidden = b"", {}, [], []
            data = bytes(data)
            key = (kind, number, len(data), data.rstrip(b"\0") + b"|" + repr(sorted(handles.items())).encode(), text, *((label,) if nth else ()))
            row = rows.setdefault(key, dict(times=0, targets=collections.Counter(), handles=handles, pointers=at, hidden=hidden,
                                            answers=collections.Counter(), lists=text, cut=True, **({"nth": label} if nth else {})))
            row["cut"] &= cut(r)  # one whole record of the request is enough
            row["times"] += 1
            row["targets"][target] += 1
            if stock and answer[0] is not None:
                if number in PRIVATE and kind == "control":
                    reply, unknown = b"", "all"
                else:
                    reply, addresses, unknown = clean(answer[1], secrets)
                    own = [(o, 4) for o in range(0, len(reply) - 3, 4) if u32(reply, o) in classes]  # handles differ in every run
                    if answer[0]:  # a refused call keeps no unknown places, so its reply must not keep a handle
                        reply = unmarked(reply, [(o, n, "handle") for o, n in own])[0]
                    unknown = tuple(sorted({*unknown, *own, *echoes, *marked, *((o, 8) for o in addresses)}))
                row["answers"][answer[0], reply.rstrip(b"\0"), unknown if answer[0] == 0 else ()] += 1
    return count, rows


def collect(base, tree, library, chip="GM107"):
    """(rows, notes). `library` is the list of requests that were read from the code of a library. With another chip: only the requests of
    the recordings of that chip (OWN_CHIP); the rows with numbers only and those of the libraries stay in the GM107 list."""
    table, notes = {}, []

    def add(kind, number, size, data, sender, source, times, **more):
        row = table.setdefault((kind, number, size, data, more.get("handles", ""), more.get("lists", "")),
                               dict(senders=set(), sources=set(), times=0, by=collections.Counter(), more={}))
        row["by"][sender] += times
        row["senders"].add(sender)
        row["sources"].add(source)
        row["times"] += times
        for k, v in more.items():
            row["more"].setdefault(k, v)
    for name, sender, program, folders, pattern in CAPTURES:
        if OWN_CHIP.get(name, ("GM107",))[0] != chip:
            continue
        files, count, rows = capture(base, name, sender, program, folders, pattern)
        kept = collections.Counter()
        dropped = 0
        for (kind, number, size, data, lists), r in sorted(rows.items(), key=lambda kv: (not kv[1]["answers"], -kv[1]["times"])):
            kept[kind, number] += 1
            if kept[kind, number] > VARIANTS:
                dropped += 1
                continue
            data = data[:data.rindex(b"|")]
            status, reply, unknown, varies = reply_of(r["answers"]) if r["answers"] else (None, b"", [], False)
            add(kind, number, size, data, sender, name, r["times"], lists=lists, target_class=f"{r['targets'].most_common(1)[0][0]:#x}",
                handles=",".join(f"{o:#x}:{c:#x}" for o, c in r["handles"].items()), pointers=",".join(map(hex, r["pointers"])),
                bytes_known="cut" if r["cut"] else "yes", driver="stock 580.178.04" if status is not None else "nvdriver", chip=chip,
                status=f"{status:#x}" if status is not None else "", output=reply.hex(), output_varies="yes" if varies else "",
                input_unknown=spans_text(r["hidden"]), output_unknown=unknown if unknown == "all" else spans_text(unknown))
        board = "a GTX 750 Ti (GM107)" if chip == "GM107" else f"a Tesla V100-SXM2 ({chip})"
        notes.append(f"{name}: {len(files)} recordings of {program} on {board}, {count} requests, "
                     f"{len(rows)} different, {dropped} left out (more than {VARIANTS} variants of one request)")
    if chip != "GM107":
        return ordered(table), notes
    # A run without the list sent the same request as the donor if all that it sent up to there is the same: it counts as that row.
    donor = base / REC_FULL / "out" / DONOR
    if donor.exists():
        _name, sender, _program, folders, pattern = CAPTURES[0]
        theirs = list(identities(donor))
        old = capture(base, *CAPTURES[0])[0]
        n = sum(covered(list(identities(path)), theirs) for path in old)
        same = [(k, r) for k, r in table.items() if k[:2] == ("control", CHANNEL_LIST)]
        without = [r for k, r in same if not k[5] and CAPTURES[0][0] in r["sources"]]
        with_list = [r for k, r in same if k[5] and CAPTURES[2][0] in r["sources"]]
        if n:
            assert len(without) == len(with_list) == 1, "more than one channel list request: match them one by one"
            for row, sign in ((without[0], -1), (with_list[0], 1)):
                row["times"] += sign * n
                row["by"][sender] += sign * n
            with_list[0]["sources"].add(CAPTURES[0][0])
        notes.append(f"{CAPTURES[0][0]}: {n} channel list requests without a list count as the request of {DONOR}, which has one")
    golden = json.loads((tree / GOLDEN).read_text())
    for program, steps in golden["workloads"].items():
        n = 0
        for s in steps:
            kind = s["kind"]
            if kind == "free":
                continue
            kind = "uvm" if s.get("node") == "uvm" else kind
            number = s.get("cmd", s.get("class", s.get("nr")))
            n += 1
            add(kind, number, s.get("size", 0) if kind == "control" else 0, b"", SENDER[program], f"golden:{program}", 1, bytes_known="no",
                driver="stock 620.73.04", chip="AD107", status=f"{s['status']:#x}" if isinstance(s["status"], int) else s["status"])
        notes.append(f"golden:{program}: {n} requests on an RTX 4060 Laptop (AD107), stock 620.73.04, numbers only")
    program, seen = None, collections.Counter()
    for line in (tree / GRAPHICS).read_text().splitlines():
        if line.startswith("## "):
            program = line[3:].split()[0]
        m = re.search(r"`(control cmd|alloc class|ioctl node)=(\S+)(?: (?:size|nr)=(\d+))?`[^|]*\|[^|]*\| (\d+)", line)
        if not m or program not in SENDER:
            continue
        kind, number, size, times = m[1].split()[0], m[2], int(m[3] or 0), int(m[4])
        if kind == "ioctl":
            kind, number, size = ("uvm" if number == "uvm" else "ioctl"), size, 0
        else:
            number = int(number, 16)
        seen[program] += 1
        add(kind, number, size if kind == "control" else 0, b"", SENDER[program], f"graphics:{program}", times, bytes_known="no",
            driver="stock 620.73.04", chip="AD107", status="0x0")
    notes += [f"graphics:{p}: {n} requests that CUDA does not make, the same card, numbers only" for p, n in seen.items()]
    n = 0
    for line in library.read_text().splitlines():
        if line and line[0] != "#":
            sender, tag, data = line.split("\t")
            data = bytes.fromhex(data)
            n += 1
            add("control", int(tag.split("/")[0], 16), len(data), data.rstrip(b"\0"), sender, "library:" + tag.split("/")[1], 0, bytes_known="code")
    notes.append(f"library: {n} requests of controls that a library holds: read from its code (gl@ADDRESS) or made up (each index once); not recorded")
    return ordered(table), notes


def ordered(table):
    """The rows of the list, in the order of COLUMNS."""
    out = []
    for (kind, number, size, data, _, _lists), r in sorted(table.items(), key=lambda kv: kv[0]):
        m = r["more"]
        out.append([kind, f"{number:#010x}" if kind == "control" else f"{number:#x}", str(size), data.hex(), ",".join(sorted(r["senders"])),
                    ",".join(sorted(r["sources"])), str(r["times"]), *(m.get(c, "") for c in COLUMNS[7:-1]),
                    ",".join(f"{sender}:{n}" for sender, n in sorted(r["by"].items()))])
    return out
