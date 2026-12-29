"""The object graph of a started world: which object is where, what its fields point to, and what stock called with it.

    nvx-exec py nvx_graph.py [--stage load] [--trace T --rom R ...]       (output: $NVX_OUT, default graph-CHIP.json)

[E], from stock's own data after its start; no name is a guess:
  - An NVOC object begins with a pointer to its class record (class id, size). The id has a name in NVIDIA's public headers.
  - An allocation without a class record gets the name of a field that leads to it: `Perf>3d38`. That is an identity, not a meaning.
  - `CLASS@off` is a pointer into the middle of an object. Where a base class or a member object starts, it has that name.
  - constant tables of the driver are `static:ADDRESS` (address in the driver file's section, not of a run).
The index builder (nv_receiver_index.py --graph) uses this as members and method tables of its types.
"""
import bisect, collections, json, os, re, struct
from pathlib import Path

import nvx_where
HEADERS = nvx_where.OGKM / "src/nvidia/generated"
STATIC_SPAN = 0x1000


def class_names():
    out = {}
    for path in HEADERS.glob("*_nvoc.h"):
        for name, value in re.findall(r"#define __nvoc_class_id_(\w+)\s+(0x[0-9a-f]+)", path.read_text(errors="replace")):
            out[int(value, 16)] = name
    return out


class Graph:
    def __init__(self, w, exec_module):
        import rmapi_binary_emulator as rbe
        self.w, self.E, self.X = w, w.E, exec_module
        self.sections = sorted((base, base + len(w.E.cpu.mem_read(base, 0) or b"") or 0, name) for name, base in rbe.BASES.items())
        ends = {a: b + 1 for a, b, _p in w.E.cpu.mem_regions()}
        self.sections = [(base, ends[base], name) for name, base in rbe.BASES.items() if base in ends]
        self.memory = {name: bytes(w.E.cpu.mem_read(a, b - a)) for a, b, name in self.sections if name != ".text"}
        self.allocs = sorted(w.allocs)
        self.starts = [a for a, _ in self.allocs]
        self.public, self.classes, self.rtti = {}, {}, {}
        # vbios-lab's name of a class goes first: the index uses it already.
        for row in json.loads((exec_module.VBIOSLAB / "vbioslab/nvoc_classes.json").read_text()):
            if row["name"] and row["id"]:
                self.public[row["id"]] = row["name"]
        for ident, name in class_names().items():
            self.public.setdefault(ident, name)
        self.objects, self.parts, self.types = {}, {}, {}  # address -> (class, size); type -> {"size", "members", "slots", "inner"}

    def static(self, address):
        return next((name for a, b, name in self.sections if a <= address < b), None)

    def word(self, address):
        name = self.static(address)
        if name and name != ".text":
            a = next(a for a, _b, n in self.sections if n == name)
            return int.from_bytes(self.memory[name][address - a:address - a + 8], "little")
        return None

    def record(self, address):
        """(class id, size, offset in the whole object) of an RTTI record, or None."""
        if address not in self.rtti:
            found = None
            definition = self.word(address) if self.static(address) in (".rodata", ".data") else None
            if definition and self.static(definition) in (".rodata", ".data"):
                size, ident = struct.unpack("<II", self.word(definition).to_bytes(8, "little"))
                destroy, offset = self.word(address + 8), self.word(address + 16)
                if ident and ident < 1 << 24 and 8 <= size < 1 << 24 and self.static(destroy or 0) == ".text" and offset is not None:
                    found = (ident, size, offset & 0xffffffff)
            self.rtti[address] = found
        return self.rtti[address]

    def extent(self, address):
        i = bisect.bisect_right(self.starts, address) - 1
        if i >= 0 and address < self.allocs[i][0] + self.allocs[i][1]:
            return self.allocs[i]
        return None

    def name_of(self, ident):
        return "OBJGPU" if ident == self.gpu_id else self.public.get(ident) or f"class_{ident:06x}"

    def find_objects(self):
        blobs = self.blobs = {}
        self.gpu_id = (self.record(self.E.q(self.w.gpu)) or (0,))[0]
        for start, size in self.allocs:
            if size > 1 << 24:
                continue
            blob = blobs[start] = bytes(self.E.cpu.mem_read(start, size & ~7))
            for at, (value,) in enumerate(struct.iter_unpack("<Q", blob)):
                if value and self.static(value) in (".rodata", ".data"):
                    rec = self.record(value)
                    if rec and at * 8 + rec[1] <= size + 15:  # rec[2]: a base class, at this offset in the whole object
                        (self.parts if rec[2] else self.objects).setdefault(start + at * 8, (self.name_of(rec[0]), rec[1]))
        self.order = sorted(self.objects)
        self.tops = []
        for a in self.order:
            if not self.tops or a >= self.tops[-1] + self.objects[self.tops[-1]][1]:
                self.tops.append(a)

    def type_at(self, address):
        """(type, offset in it) of a heap or static address."""
        if self.X.HEAP <= address < self.X.HEAP + 0xb000000:
            e = self.extent(address)
            if not e:
                return None
            if address in self.objects or address in self.parts:
                return (self.objects.get(address) or self.parts[address])[0], 0
            i = bisect.bisect_right(self.tops, address) - 1
            if i >= 0 and address < self.tops[i] + self.objects[self.tops[i]][1]:
                return self.objects[self.tops[i]][0], address - self.tops[i]
            if e[0] in self.blocks:
                name, base = self.blocks[e[0]]
                return name, address - base
            return None
        name = self.static(address)
        if name in (".rodata", ".data", ".bss"):
            a = next(a for a, _b, n in self.sections if n == name)
            return f"static:{name[1:]}+{address - a:x}", 0
        return None

    def parents(self):
        """{class: {class of the parent: live objects}} by the parent pointer in the Object part of each object."""
        out = {}
        for at, (name, _size) in {**self.objects, **self.parts}.items():
            parent = self.E.q(at + 0x10) if name == "Object" else 0
            if parent >= 0x1000:
                child, up = (a - self.record(self.E.q(a))[2] for a in (at, parent))
                if child in self.objects and up in self.objects:
                    row = out.setdefault(self.objects[child][0], {})
                    row[self.objects[up][0]] = row.get(self.objects[up][0], 0) + 1
        return out

    def build(self):
        self.find_objects()
        self.blocks = {}                       # allocation without a class record: start -> (name, base address)
        queue = collections.deque((a, *self.objects[a]) for a in self.tops)
        queue.extend((a, *v) for a, v in {**self.parts, **self.objects}.items() if a not in self.tops)
        seen_static = set()
        while queue:
            address, name, size = queue.popleft()
            row = self.types.setdefault(name, {"size": size, "count": 0, "members": {}, "slots": {}, "inner": {}})
            row["count"] += 1
            row["size"] = max(row["size"], size)
            if self.static(address):
                sec = next((a, n) for a, b, n in self.sections if a <= address < b)
                blob = self.memory[sec[1]][address - sec[0]:address - sec[0] + size]
            else:
                e = self.extent(address)
                blob = self.blobs.get(e[0], b"")[address - e[0]:address - e[0] + size]
            for at, (value,) in enumerate(struct.iter_unpack("<Q", blob[:len(blob) & ~7])):
                off = 8 * at
                if at and (address + off in self.objects or address + off in self.parts):
                    row["inner"].setdefault(off, set()).add(self.type_at(address + off)[0])
                if value < 0x1000:
                    continue
                if value in self.E.entry_names:
                    row["slots"].setdefault(off, set()).add(self.E.entry_names[value])
                    continue
                found = self.type_at(value)
                e = None if found else self.X.HEAP <= value < self.X.HEAP + 0xb000000 and self.extent(value)
                if e and e[0] in self.blobs:
                    new = f"{name}>{off:x}" if len(name) < 60 else f"block_{e[0] - self.X.HEAP:x}"
                    self.blocks[e[0]] = (new, value)
                    queue.append((value, new, e[0] + e[1] - value))
                    found = new, 0
                if found:
                    kind, delta = found
                    if kind.startswith("static:") and value not in seen_static:
                        seen_static.add(value)
                        queue.append((value, kind, STATIC_SPAN))
                    row["members"].setdefault(off, set()).add(f"{kind}@{delta:x}" if delta else kind)
        return self

    def calls(self):
        """What the start showed: argument classes at function entry, and targets of calls through a pointer."""
        arguments = {}
        for name, rows in self.w.seen.items():
            for k in range(6):
                kinds = collections.Counter()
                for row in rows:
                    found = self.type_at(row[k]) if row[k] >= 0x1000 else None
                    kinds[(f"{found[0]}@{found[1]:x}" if found[1] else found[0]) if found else "-" if row[k] < 0x1000 else "?"] += 1
                if set(kinds) - {"-", "?"}:
                    arguments.setdefault(name, {})[k] = dict(kinds)
        text = next(a for a, _b, n in self.sections if n == ".text")
        jumps = collections.defaultdict(set)
        for back, target in self.w.pairs:
            jumps[back - text].add(target)
        return arguments, {f"{k:x}": sorted(v) for k, v in jumps.items()}

    def results(self, allocator):
        """{"ALLOCATOR#return address": {class: blocks}}: what a block became by the end of the start."""
        text, out = next(a for a, _b, n in self.sections if n == ".text"), {}
        for address, back in self.w.sites.items():
            found = self.type_at(address)
            kind = "?" if not found else f"{found[0]}@{found[1]:x}" if found[1] else found[0]
            row = out.setdefault(f"{allocator}#{back - text:x}", {})
            row[kind] = row.get(kind, 0) + 1
        return out


def export(w, exec_module, path):
    g = Graph(w, exec_module).build()
    arguments, jumps = g.calls()
    data = {"about": exec_module.label(w), "chip": w.chip, "functions run": sorted(w.seen), "not ran": w.not_ran,
            "types": {n: {"size": r["size"], "count": r["count"], "members": {f"{o:x}": sorted(v) for o, v in r["members"].items()},
                          "slots": {f"{o:x}": sorted(v) for o, v in r["slots"].items()},
                          "inner": {f"{o:x}": sorted(v) for o, v in r["inner"].items()}} for n, r in g.types.items()},
            "arguments": arguments, "returns": jumps, "results": g.results(exec_module.ALLOCATOR)}
    Path(path).write_text(json.dumps(data, separators=(",", ":")))
    named = [n for n in g.types if ">" not in n and not n.startswith(("static:", "block_"))]
    print(f"{w.chip}: {len(g.objects)} objects of {len(named)} classes ({sum(n.startswith('class_') for n in named)} without a public name), "
          f"{sum('>' in n or n.startswith('block_') for n in g.types)} other blocks, {sum(n.startswith('static:') for n in g.types)} constant tables; "
          f"{sum(len(r['members']) for r in g.types.values())} pointer fields, {sum(len(r['slots']) for r in g.types.values())} method fields; "
          f"{len(w.seen)} functions ran, {len(arguments)} with a known argument class, {len(jumps)} return addresses -> {path}")


if "w" in globals() and "X" in globals():
    export(w, X, os.environ.get("NVX_OUT") or f"graph-{w.chip.lower()}.json")  # noqa: F821
