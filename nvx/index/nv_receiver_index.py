#!/usr/bin/env python3
"""Build the receiver index: which NVOC class each function argument and memory access belongs to.

    python3 nv_receiver_index.py --vbios-lab DIR --out FILE.sqlite [--jobs N]

Needs capstone and a prepared vbios-lab checkout (stock object, nvdriver ELF parser, HAL runs). Run it once per
stock object, outside the MCP bridge; nv_analysis.py only reads the result. It writes FILE.sqlite and whatever
vbios-lab adds to its own HAL cache.

Method (static inference, label [I]):
 1. Seeds: argument 0 of every function the executed GPU HAL binder installs is OBJGPU; argument 0 of an RM control
    handler is an object of the class that exports it (stock control tables).
 2. The object whose +0x4120 is passed to a stock register helper is OBJGPU (the BAR0 aperture lives there).
 3. A load from OBJGPU at a known child offset gives that child's class. A control object holds its GpuResource at an
    offset learned per class (only if every use agrees), and GpuResource+0xe0 is the OBJGPU.
 4. A class passed as an argument types the callee's parameter, for direct calls and for HAL slots of a receiver whose
    class is already known. A parameter or a function result passed to a typed parameter gets that class.
 5. A parameter takes part only if the callee dereferences it, or hands it to a parameter that does: other argument
    registers hold leftovers at a call.
 6. A class is sure when every step is; a parameter with callers of unknown class, and no other evidence, stays a
    candidate. Results get a class only from the function's own return paths, except OBJGPU getters.
 7. With --graph (nvx_graph.py: the objects of a driver that ran its whole start offline), every class has the pointer
    fields and method tables that its live objects had, base classes and members have their own class, and `CLASS@off` is
    a pointer into the middle of one. An argument class that only the run showed is a candidate, never sure.
 8. Two different classes for one parameter or result: no class, recorded as a conflict, nothing derived from it.
"""
import argparse
import bisect
import collections
import hashlib
import inspect
import json
import os
import pickle
import re
import sqlite3
import struct
import sys
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import Pool
from pathlib import Path

SCHEMA = 1
GPU = "OBJGPU"
RESOURCE = "GpuResource"
CONTROL = "ctrl:"                             # prefix of the classes that export RM controls
APERTURE = 0x4120
RET = -1                                    # idx of a function result in the param table
CAST = "_nv005245rm"                        # dynamicCast(object, class definition): the object as that class, or NULL
APERTURE_HELPERS = ("_nv053907rm", "_nv053912rm", "_nv053913rm")    # tools_callsites._REGISTER_ARGUMENTS
ROOT_PARAM = re.compile(r"^\[*(p\d)")
NVGPU_CHIPS = ("gm20b", "gp106", "gv100")   # the nvgpu headers of the stock object's generations
_JOB = {}


class Graph:
    """The exported object graphs of one or more started worlds, merged."""

    def __init__(self, paths):
        self.members, self.slots, self.inner, self.size, self.dropped = {}, {}, {}, {}, 0
        self.arguments, self.returns, self.ran, chips = {}, collections.defaultdict(lambda: collections.defaultdict(set)), set(), []
        fields = {"members": collections.defaultdict(lambda: collections.defaultdict(set)),
                  "inner": collections.defaultdict(lambda: collections.defaultdict(set))}
        kinds = collections.defaultdict(lambda: collections.defaultdict(set))
        self.fields, self.swept, late = collections.defaultdict(dict), {}, collections.defaultdict(lambda: collections.defaultdict(set))
        for path in paths:
            data = json.loads(Path(path).read_text())
            chip, sweep = data["chip"], "fields" in data
            if chip not in chips:
                chips.append(chip)
            self.ran |= set(data["ran"] if sweep else data["functions run"])
            for at, rows in data.get("fields", {}).items():
                for place, width, write in rows:
                    self.fields[int(at, 16)].setdefault((place, width, write), set()).add(chip)
            for name, row in data.get("types", {}).items():
                # A block without a class record is the same type in another world only if the same field leads to it.
                self.size[name] = max(self.size.get(name, 0), row["size"])
                for part, table in fields.items():
                    for off, targets in row[part].items():
                        table[name][int(off, 16)].update(targets)
                for off, functions in row["slots"].items():
                    self.slots.setdefault(name, {}).setdefault(int(off, 16), {})[chip] = functions
            for name, row in data["arguments"].items():
                for k, seen in row.items():
                    (late if sweep else kinds)[name][int(k)].update(seen)
            for name, row in data.get("results", {}).items():
                late[name]["ret"].update(row)
            for back, targets in data["returns"].items():
                for target in targets:
                    self.returns[int(back, 16)][target].add(chip)
        for part, table in fields.items():
            out = getattr(self, part)
            for name, row in table.items():
                out[name] = {off: next(iter(t)) for off, t in row.items() if len(t) == 1}
                self.dropped += len(row) - len(out[name])
        for table, out in ((kinds, self.arguments), (late, self.swept)):
            for name, row in table.items():
                for k, seen in row.items():
                    if len(seen - {"-"}) == 1 and not next(iter(seen - {"-"})).startswith(("?", "static:")):
                        out[(name, k if k == "ret" else "p%d" % k)] = next(iter(seen - {"-"}))
        self.chips = chips


def split_view(cls):
    name, at, off = cls.partition("@")
    return name, int(off, 16) if at else 0


def split_load(base):
    """'[p0+20c8]' -> ('p0', 0x20c8, indexed)."""
    inner = base[1:-1]
    indexed = inner.endswith("*8")
    if indexed:
        inner = inner[:-2]
    cut = max(inner.rfind("+"), inner.rfind("-"))
    return inner[:cut], int(inner[cut:], 16), indexed


def _scan_chunk(chunk):
    from nv_receiver_scan import Scanner
    scanner, text = Scanner(), _JOB["text"]
    out = []
    for start, size, name in chunk:
        parts = []
        for table, keys in (_JOB["relocs"], _JOB["data"]):
            lo, hi = bisect.bisect_left(keys, start), bisect.bisect_left(keys, start + size)
            parts.append({k: table[k] for k in keys[lo:hi]})
        out.append((name, start, scanner.scan(text[start:start + size], start, *parts)))
    return out


def scan_object(path, jobs):
    from _pf_hal_channel_elf import parse_elf64_rm_object
    elf = parse_elf64_rm_object(Path(path), verify_digest=False)
    index, _ = elf["sections"][".text"]
    functions = {}
    for s in elf["symbols"]:
        if s["name"] and s["st_type"] == 2 and s["st_shndx"] == index and s["st_size"]:
            key = (s["st_value"], s["st_size"])
            if key not in functions or s["name"].startswith("_nv"):
                functions[key] = s["name"]
    at = {start: name for (start, _size), name in functions.items()}
    relocs, data = {}, {}
    sections = {elf["sections"][name][0]: name[1:] for name in (".rodata", ".data", ".bss") if name in elf["sections"]}
    for off, sym, kind, addend in elf["iter_relocations"](".rela.text"):
        s = elf["symbols"][sym]
        if kind in (1, 10, 11):                             # an absolute address: R_X86_64_64, _32, _32S
            data[off] = "%s+%x" % ({**sections, index: "text"}.get(s["st_shndx"], "external " + s["name"]), s["st_value"] + addend)
        if kind in (2, 4):                                  # R_X86_64_PC32, R_X86_64_PLT32
            name = s["name"] or (at.get(s["st_value"] + addend + 4) if s["st_shndx"] == index else None)
            if s["st_shndx"] in sections:
                data[off] = "%s+%x" % (sections[s["st_shndx"]], s["st_value"] + addend + 4)
            elif name:
                relocs[off] = name
    _JOB.update(text=elf["section_bytes"](".text"), relocs=(relocs, sorted(relocs)), data=(data, sorted(data)))
    todo = [(start, size, name) for (start, size), name in sorted(functions.items())]
    with Pool(jobs) as pool:
        parts = pool.imap(_scan_chunk, [todo[i:i + 400] for i in range(0, len(todo), 400)])
        return {name: (start, facts) for part in parts for name, start, facts in part}


def used_params(scan):
    """Parameters a function dereferences, or hands to a parameter that is dereferenced."""
    used, passes = set(), collections.defaultdict(set)
    for name, (_start, facts) in scan.items():
        for row in facts["mem"]:
            m = ROOT_PARAM.match(row[1])
            if m:
                used.add((name, m.group(1)))
        for call in facts["calls"]:
            for k, value in enumerate(call[3]):
                if value and call[1]:
                    m = ROOT_PARAM.match(value[0])
                    if m and call[1] in scan:
                        passes[(call[1], "p%d" % k)].add((name, m.group(1)))
    work = list(used)
    while work:
        for caller in passes.get(work.pop(), ()):
            if caller not in used:
                used.add(caller)
                work.append(caller)
    return used


class Types:
    """Fixed point of the propagation rules, restarted without the keys found in conflict.

    Keys are (function, "p0".."p5") and (function, "ret").
    """

    def __init__(self, scan, children, slots, seeds, graph=None):
        self.scan, self.slots, self.seeds = scan, slots, seeds
        self.members = {name: dict(row) for name, row in graph.members.items()} if graph else {}
        self.inner = graph.inner if graph else {}
        self.members.setdefault(GPU, {}).update(children)
        self.members.setdefault(RESOURCE, {})[0xe0] = GPU
        self.used = used_params(scan)
        self.seeds = {k: v for k, v in seeds.items() if not v[1].startswith("executed") or k[1] == "ret" or k in self.used}
        self.calls = {name: rows for name, (_start, facts) in scan.items() if (rows := self._usable(facts["calls"]))}
        self.conflicts, self.blocked = {}, set()
        self._run()
        learned = self._learn_resources()
        if learned:
            for owner, row in learned.items():
                self.members.setdefault(owner, {}).update(row)
            self._run()

    def _run(self):
        while True:
            self.type = {k: cls for k, (cls, _rule) in self.seeds.items() if k not in self.conflicts}
            self.why = {k: (self.seeds[k][1], None, None, None) for k in self.type}
            self.sites = {}
            if self._solve():
                continue
            self._weigh()
            blocked = {k for k in self.type if k not in self.seeds and self._too_open(k)}
            if not blocked:
                return
            self.blocked |= blocked

    def _weigh(self):
        """Fill self.open (sites that pass or use something without a known class) and self.sure.

        A key is sure if it is a seed, holds the register aperture, reaches a sure parameter, or gets a sure class at
        every one of its call sites. Callers of unknown class leave it a candidate: the function may be generic.
        """
        self.open, sources = collections.Counter(), collections.defaultdict(set)
        self.sure = {k for k in self.seeds if k in self.type and not self.seeds[k][1].startswith("executed")}
        for name, calls in self.scan.items():
            for _addr, symbol, _value, args in calls[1]["calls"]:
                for k, value in enumerate(args):
                    target = (symbol, "p%d" % k)
                    if symbol is None or value and value[0] == "0":
                        continue
                    cls = self.passed(name, value) if value and value[0][0] in "p[R" else None
                    if target in self.type and cls is None:
                        self.open[target] += 1
                    if value and value[1] == 0 and value[0][:2] == "R:" and target in self.used:
                        for own in self.keys(name, value[0]):
                            self.open[own] += own in self.type and target not in self.type
        for name, calls in self.calls.items():
            for call in calls:
                _addr, symbol, _value, usable, aperture = call
                own = self.key(name, aperture) if aperture else None
                if own in self.type:
                    self.sure.add(own)
                for target in self.call_targets(name, call):
                    for k, base, off in usable:
                        key, own = (target, "p%d" % k), None if off else self.key(name, base)
                        if key not in self.type or not self.passed(name, (base, off)):
                            continue
                        if own and own[1] != "ret":
                            sources[own].add(key)                    # it reaches a typed parameter
                        if not self.open[key]:
                            sources[key].add(self.root(name, base))
        for name, (_start, facts) in self.scan.items():
            if (name, "ret") in self.type:
                sources[(name, "ret")] |= {self.root(name, r[0]) for r in facts["rets"] if r and r[0][0] in "p[R"}
        grown = True
        while grown:
            grown = {k for k, found in sources.items() if k in self.type and k not in self.sure and found & self.sure}
            self.sure |= grown

    def _too_open(self, key):
        """Generic functions: an allocator's result or a list helper's argument has no class of its own."""
        cls, rule = self.type[key], self.why[key][0]
        if "#" in key[0]:        # the result of one call, not of the function
            return False
        if key[1] == "ret" and rule != "returns":
            return cls != GPU or self.open[key] > self.sites[key]
        return cls.startswith(CONTROL) and self.open[key] > 0

    def root(self, name, base):
        """The parameter or function result a value was loaded from."""
        m = re.match(r"\[*(p\d|R:[^+\]]+)", base)
        return self.key(name, m.group(1)) if m else None

    def _learn_resources(self):
        """control class -> {offset of its GpuResource pointer: RESOURCE}, where every typed use of
        [[arg0+X]+e0] in the handlers of that class is an OBJGPU, with at least 3 uses and one X."""
        votes = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
        for name, calls in self.calls.items():
            owner = self.type.get((name, "p0"), "")
            if not owner.startswith(CONTROL):
                continue
            for _addr, symbol, _value, usable, _aperture in calls:
                for k, base, off in usable:
                    m = not off and re.fullmatch(r"\[\[p0\+([0-9a-f]+)\]\+e0\]", base)
                    cls = self.type.get((symbol, "p%d" % k)) if symbol and m else None
                    if cls:
                        votes[owner][int(m.group(1), 16)][cls] += 1
        return {owner: {next(iter(by)): RESOURCE} for owner, by in votes.items()
                if len(by) == 1 and set(next(iter(by.values()))) == {GPU} and next(iter(by.values()))[GPU] >= 3}

    def _usable(self, calls):
        """(address, symbol, value, ((k, base, offset), ...), aperture base): only arguments that can carry a class."""
        out = []
        for addr, symbol, value, args in calls:
            usable = tuple((k, *v) for k, v in enumerate(args) if v and v[0][0] in "p[R" and (v[1] == 0 or self.inner)
                           and (symbol is None or (symbol, "p%d" % k) in self.used))
            first = args[0]
            aperture = first[0] if symbol in APERTURE_HELPERS and first and first[1] == APERTURE else None
            if aperture or (usable and (symbol or value)):
                out.append((addr, symbol, value, usable, aperture))
        return out

    @staticmethod
    def keys(name, base):
        """The parameter or function results a value is: a result belongs to its call and to the called function."""
        if base[0] == "p" and len(base) == 2:
            return [(name, base)]
        if base[:2] != "R:":
            return []
        function = base[2:].partition("#")[0]
        return [(base[2:], "ret"), (function, "ret")] if "#" in base else [(function, "ret")]

    def key(self, name, base):
        """The key of a value that has a type, else the most exact one; None for a load. The result of one call has the
        type of that call; the type of the function holds where the call has none."""
        keys = self.keys(name, base)
        return next((k for k in keys if k in self.type), keys[0] if keys else None)

    def at(self, cls, off):
        """The class of a pointer that is `off` bytes after a pointer to cls: a base class or member object, or a view."""
        if not off or not cls:
            return cls
        name, start = split_view(cls)
        off += start
        return self.inner.get(name, {}).get(off) or ("%s@%x" % (name, off) if off > 0 else name if not off else None)

    def place(self, cls, off):
        """(class, offset) of a field seen from a pointer to cls: views are counted from the start of their class."""
        name, start = split_view(cls) if cls else (cls, 0)
        return name, off + start

    def passed(self, name, value):
        return self.at(self.of(name, value[0]), value[1])

    def of(self, name, base):
        if base[0] == "[":
            inner, off, _indexed = split_load(base)
            cls = self.of(name, inner)
            if not cls:
                return None
            cls, off = self.place(cls, off)
            return self.members.get(cls, {}).get(off)
        key = self.key(name, base)
        return self.type.get(key) if key else None

    def call_targets(self, name, call):
        if call[1]:
            return (call[1],)
        slot = self.slot_of(name, call)
        return self.slots.get(slot[0], {}).get(slot[1], ()) if slot else ()

    def slot_of(self, name, call):
        value = call[2]
        if value and value[1] == 0 and value[0][0] == "[":
            inner, off, indexed = split_load(value[0])
            cls = self.of(name, inner)
            if cls and not indexed:
                return self.place(cls, off)
        return None

    def _solve(self):
        """True when new conflicts were found."""
        while True:
            votes, example = collections.defaultdict(collections.Counter), {}

            def vote(key, cls, rule, addr, other, value):
                """value: what `other` passes ("caller" rules) or the parameter it receives ("passed to")."""
                votes[key][cls] += 1
                example.setdefault((key, cls), (rule, addr, other, value))

            for name, calls in self.calls.items():
                for call in calls:
                    addr, symbol, _value, usable, aperture = call
                    for own in self.keys(name, aperture) if aperture else ():
                        vote(own, GPU, "register aperture", addr, symbol, aperture)
                    for target in self.call_targets(name, call):
                        for k, base, off in usable:
                            key = (target, "p%d" % k)
                            if symbol is None and key not in self.used:
                                continue
                            cls = self.passed(name, (base, off))
                            if cls:
                                vote(key, cls, "caller" if symbol else "hal caller", addr, name, base)
                            for own in self.keys(name, base) if not off and key in self.type else ():
                                vote(own, self.type[key], "passed to", addr, target, key[1])
            for name, (_start, facts) in self.scan.items():
                kinds = {self.of(name, r[0]) if r and not r[1] else None for r in facts["rets"] if not r or r[0] != "0"}
                if len(kinds) == 1 and None not in kinds:
                    vote((name, "ret"), kinds.pop(), "returns", None, name, None)
            bad = {k: dict(v) for k, v in votes.items() if k not in self.conflicts
                   and (len(v) > 1 or self.type.get(k, next(iter(v))) not in v)}
            if bad:
                for k, v in bad.items():
                    if k in self.type and self.type[k] not in v:
                        v[self.type[k]] = 0                 # the seed's class
                self.conflicts.update(bad)
                return True
            changed = False
            for key, v in votes.items():
                if key in self.conflicts or key in self.blocked:
                    continue
                cls = next(iter(v))
                if key not in self.type:
                    self.type[key], self.why[key], changed = cls, example[(key, cls)], True
                self.sites[key] = sum(v.values())
            if not changed:
                return False


def child_loads(scan, children):
    """param -> distinct 8-byte loads at OBJGPU child offsets: independent of the propagation, used to check it."""
    out = collections.defaultdict(set)
    for name, (_start, facts) in scan.items():
        for _addr, base, off, size, access in facts["mem"]:
            if len(base) == 2 and base[0] == "p" and size == 8 and access == "r" and off in children:
                out[(name, base)].add(off)
    return out


def hal_slots(lab):
    """class -> slot -> function names over all chips, and each class's call-form status."""
    import mcp_server
    import stockhal
    import nvoc
    names = {r["name"] for r in nvoc._CLASS_ROWS if r.get("hal_binders") and r.get("name")}
    names |= {n for n in stockhal.SEEDS if not n.startswith("_nv")}
    slots, forms = {}, {}
    for name in sorted(names):
        try:
            row = mcp_server.t_stock_hal(object=name)
        except (RuntimeError, ValueError) as exc:
            forms[name] = "not run: " + str(exc)[:200]
            continue
        cls = GPU if name == "GPU" else name
        forms[cls] = row.get("form_status")
        table = slots[cls] = collections.defaultdict(dict)
        for tag, rec in row["tags"].items():
            for slot, fn in rec.get("slots", {}).items():
                if fn:
                    table[int(slot, 0)][tag] = fn
    return slots, forms


def known_names(ogkm, jobs):
    """Names vbios-lab and the public headers give to constants, one row list per table of the index."""
    import nvgpu_hw
    import registers
    import stockhal
    import tools_callsites
    import tools_nvoc
    chips = collections.defaultdict(list)
    page = tools_nvoc.stock_gpu_children(limit=1000)
    if page["next_offset"] is not None:
        raise SystemExit("stock_gpu_children returned more than one page")
    for row in page["rows"]:
        for i in range(int(row["instances"]) if row.get("name") else 0):       # an array of pointers per instance
            chips[(int(row["gpu_offset"], 0) + 8 * i, row["name"])].append(row["tag"])
    refs = [r for r in tools_callsites._index()["register_refs"] if r["status"] == "constant"]
    addresses = sorted({r["address"] for r in refs})

    def register_name(job):                                 # one envytools process each
        tag, address = job
        name = registers.name(tag, address)
        if isinstance(name, dict):
            raise SystemExit("register names: " + name["error"])
        return (address, tag, name) if name and not registers.range_placeholder(tag, address, name) else None

    with ThreadPoolExecutor(jobs) as pool:
        named = [r for r in pool.map(register_name, [(t, a) for t in stockhal.ALL_TAGS for a in addresses]) if r]
    for address in addresses:                               # NVIDIA's own names; envytools has wrong ones (0x254c)
        found = {m["name"].removesuffix("_r") for m in nvgpu_hw.lookup(address=hex(address), limit=100)["matches"]
                 if m["kind"] == "register" and m["macro"] == "r" and m["chip"] in NVGPU_CHIPS}
        if found:
            named.append((address, "nvgpu", " or ".join(sorted(found))))
    defines, statuses, classes = {}, [], {}
    source = Path(ogkm).expanduser() / "src" if ogkm else None
    if source and not source.is_dir():
        raise SystemExit(f"no src directory in {ogkm}")
    for header in sorted((source / "nvidia/generated").glob("*.h")) if source else ():
        for name, value in re.findall(r"#define\s+__nvoc_class_id_(\w+)\s+(0x[0-9a-f]+)", header.read_text(errors="replace")):
            classes[int(value, 16)] = name
    for header in sorted((source / "common/sdk/nvidia/inc").rglob("*.h")) if source else ():
        text = header.read_text(errors="replace")
        for name, value in re.findall(r"^#define\s+(NV\w+_CTRL_CMD_\w+)\s+\(?(0x[0-9a-fA-F]+)U?\)?", text, re.M):
            defines.setdefault(int(value, 16), name)
        if header.name == "nvstatuscodes.h":
            statuses = [(int(v, 16), n) for n, v in re.findall(r"NV_STATUS_CODE\((\w+),\s*(0x[0-9a-fA-F]+)", text)]
    stockhal.stock_controls("0x0")                          # fills vbios-lab's decoded table
    methods = [m for entry in stockhal._CONTROL_CACHE.values() for m in entry["table"].get("methods", [])]
    controls = [(int(m["id"]), m.get("handler"), defines.get(int(m["id"])), CONTROL + classes.get(int(m["class"]), "class_%x" % int(m["class"]))) for m in methods]
    return {"child": [(off, name, ",".join(tags)) for (off, name), tags in sorted(chips.items())],
            "regref": [(r["caller"], r["instruction"], r["address"], r["access"], r["helper"]) for r in refs],
            "regname": named, "control": controls, "status": statuses}


def class_names(lab, ogkm):
    """class id -> name: vbios-lab's name first, then NVIDIA's public headers. nvx_graph.py names classes the same way."""
    out = {}
    for row in json.loads((lab / "vbioslab/nvoc_classes.json").read_text()):
        if row["name"] and row["id"]:
            out[row["id"]] = row["name"]
    for header in sorted((Path(ogkm).expanduser() / "src/nvidia/generated").glob("*_nvoc.h")) if ogkm else ():
        for name, value in re.findall(r"#define\s+__nvoc_class_id_(\w+)\s+(0x[0-9a-f]+)", header.read_text(errors="replace")):
            out.setdefault(int(value, 16), name)
    return out


def cast_results(scan, stock_object, names):
    """A cast names its class: argument 1 is the class definition (size, class id) in static data. [D]"""
    from _pf_hal_channel_elf import parse_elf64_rm_object
    elf, out = parse_elf64_rm_object(Path(stock_object), verify_digest=False), {}
    blob = {name: elf["section_bytes"]("." + name) for name in ("rodata", "data")}
    for _start, facts in scan.values():
        for at, symbol, _value, args in facts["calls"]:
            if symbol == CAST and args[1] and args[1][0].startswith(("D:rodata+", "D:data+")):
                section, _, off = args[1][0][2:].partition("+")
                size, ident = struct.unpack_from("<II", blob[section], int(off, 16))
                if 8 <= size < 1 << 24 and 0 < ident < 1 << 24:
                    out[("%s#%x" % (CAST, at + 5), "ret")] = names.get(ident) or f"class_{ident:06x}"
    return out


def static_part(args, digest, lab, stock_object):
    """(scan, public names). Neither depends on --graph: the scan is kept in --cache, the names can come from an index of
    the same driver file (--names), because looking them up starts thousands of envytools processes."""
    code = Path(__file__).with_name("nv_receiver_scan.py").read_bytes() + inspect.getsource(scan_object).encode()
    path = Path(args.cache).expanduser() / f"scan-{hashlib.sha256(digest.encode() + code).hexdigest()[:24]}.pickle" if args.cache else None
    if path and path.is_file():
        scan = pickle.loads(path.read_bytes())
    else:
        scan = scan_object(stock_object, args.jobs)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(pickle.dumps(scan, protocol=5))
            os.replace(tmp, path)
    if not args.names:
        return scan, known_names(args.ogkm, args.jobs)
    old = sqlite3.connect(f"file:{Path(args.names).expanduser()}?mode=ro", uri=True)
    base, = (json.loads(v) for v, in old.execute("SELECT value FROM meta WHERE key = 'object_sha256'"))
    if base != digest:
        raise SystemExit(f"--names: {args.names} is the index of another driver file")
    return scan, {t: old.execute(f"SELECT * FROM {t}").fetchall() for t in ("child", "regref", "regname", "control", "status")}


def write(path, scan, types, slots, forms, names, image_base, meta, graph=None):
    tmp = Path(str(path) + ".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE param(func TEXT, idx INT, class TEXT, rule TEXT, sites INT, at INT, other TEXT, value TEXT, open INT,
                           sure INT);
        CREATE TABLE conflict(func TEXT, idx INT, classes TEXT);
        CREATE TABLE access(func TEXT, at INT, class TEXT, off INT, width INT, rw TEXT, base TEXT,
                            sure INT);
        CREATE TABLE icall(func TEXT, at INT, class TEXT, slot INT, base TEXT, sure INT);
        CREATE TABLE hal(class TEXT, slot INT, chip TEXT, func TEXT);
        CREATE TABLE form(class TEXT, status TEXT);
        CREATE TABLE child(off INT, class TEXT, chips TEXT);
        CREATE TABLE regref(func TEXT, at INT, addr INT, rw TEXT, helper TEXT);
        CREATE TABLE regname(addr INT, chip TEXT, name TEXT);
        CREATE TABLE control(id INT, handler TEXT, name TEXT, owner TEXT);
        CREATE TABLE status(code INT, name TEXT);
        CREATE TABLE target(at INT, func TEXT, chips TEXT);      -- calls through a pointer that the offline start made
        CREATE TABLE ran(func TEXT PRIMARY KEY);                  -- functions that it ran
        CREATE TABLE member(class TEXT, off INT, target TEXT);    -- pointer fields of live objects
        CREATE TABLE seen(at INT, class TEXT, off INT, width INT, rw TEXT, chips TEXT);  -- object field behind an executed access
    """)
    many = db.executemany
    many("INSERT INTO meta VALUES(?,?)", [(k, json.dumps(v)) for k, v in meta.items()])
    many("INSERT INTO param VALUES(?,?,?,?,?,?,?,?,?,?)",
         [(f, RET if p == "ret" else int(p[1]), cls, why[0], types.sites.get((f, p), 0),
           None if why[1] is None else why[1] + image_base, why[2], why[3], types.open[(f, p)],
           (f, p) in types.sure)
          for (f, p), cls in types.type.items() for why in [types.why[(f, p)]]])
    many("INSERT INTO conflict VALUES(?,?,?)",
         [(f, RET if p == "ret" else int(p[1]), json.dumps(v, sort_keys=True)) for (f, p), v in types.conflicts.items()])
    many("INSERT INTO access VALUES(?,?,?,?,?,?,?,?)",
         [(name, at + image_base, *types.place(types.of(name, base), off), width, rw, base, types.root(name, base) in types.sure)
          for name, (_s, facts) in scan.items() for at, base, off, width, rw in facts["mem"]])
    rows = []
    for name, (_s, facts) in scan.items():
        for call in facts["calls"]:
            if call[1] is None:
                slot = types.slot_of(name, call)
                base = off = None
                if call[2] and not call[2][1] and call[2][0][0] == "[":
                    base, off, _indexed = split_load(call[2][0])
                rows.append((name, call[0] + image_base, slot[0] if slot else None, slot[1] if slot else off, base,
                             base is not None and types.root(name, base) in types.sure))
    many("INSERT INTO icall VALUES(?,?,?,?,?,?)", rows)
    if graph:
        places = {row[1] - image_base for row in rows}
        found = [(at + image_base, func, " ".join(sorted(chips))) for back, targets in graph.returns.items()
                 for at in [next((back - n for n in (5, 2, 3, 6, 7) if back - n in places), None)] if at is not None
                 for func, chips in targets.items()]
        many("INSERT INTO target VALUES(?,?,?)", found)
        seen = []
        for at, places in graph.fields.items():
            for (place, width, wrote), chips in places.items():
                if place != "?":
                    cls, _, off = place.rpartition("+")
                    seen.append((at + image_base, cls, int(off, 16), width, "w" if wrote else "r", " ".join(sorted(chips))))
        many("INSERT INTO seen VALUES(?,?,?,?,?,?)", seen)
        many("INSERT INTO ran VALUES(?)", [(f,) for f in graph.ran])
        many("INSERT INTO member VALUES(?,?,?)", [(c, o, t) for c, row in graph.members.items() for o, t in row.items()])
    many("INSERT INTO hal VALUES(?,?,?,?)", [(c, s, t, f) for c, table in slots.items() for s, tags in table.items()
                                            for t, f in tags.items()])
    many("INSERT INTO form VALUES(?,?)", list(forms.items()))
    for table, rows in names.items():
        if rows:
            many("INSERT INTO %s VALUES(%s)" % (table, ",".join("?" * len(rows[0]))), rows)
    db.executescript("""
        CREATE INDEX param_func ON param(func); CREATE INDEX conflict_func ON conflict(func);
        CREATE INDEX access_func ON access(func); CREATE INDEX access_field ON access(class, off);
        CREATE INDEX icall_func ON icall(func); CREATE INDEX icall_slot ON icall(class, slot);
        CREATE INDEX access_at ON access(at); CREATE INDEX icall_at ON icall(at); CREATE INDEX regref_at ON regref(at);
        CREATE INDEX regref_func ON regref(func); CREATE INDEX regname_addr ON regname(addr);
        CREATE INDEX hal_slot ON hal(class, slot); CREATE INDEX hal_func ON hal(func); CREATE INDEX target_at ON target(at);
        CREATE INDEX seen_at ON seen(at); CREATE INDEX seen_field ON seen(class, off); CREATE INDEX member_class ON member(class, off);
    """)
    db.commit()
    db.close()
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vbios-lab", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ogkm", help="open-gpu-kernel-modules source tree (control, status and NVOC class names)")
    ap.add_argument("--graph", action="append", default=[], help="object graph of a started world (nvx_graph.py); repeat for each chip")
    ap.add_argument("--cache", default="~/.cache/nvx/receiver-index", help="directory for the scan of the driver file; empty = none")
    ap.add_argument("--names", help="take the public names from this index of the same driver file")
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    args = ap.parse_args()
    sys.dont_write_bytecode = True
    lab = Path(args.vbios_lab).expanduser().resolve()
    sys.path.append(str(lab / "vbioslab"))
    import evidence_index
    import stockhal
    paths = stockhal.configured()
    sys.path.append(os.path.join(paths["nvdriver"], "tools"))
    smap = evidence_index._symbol_map()
    if smap.get("status") != "available":
        raise SystemExit("vbios-lab symbol map is not available: %s" % smap.get("status"))
    digest = hashlib.sha256(Path(paths["stock_object"]).read_bytes()).hexdigest()
    slots, forms = hal_slots(lab)
    scan, names = static_part(args, digest, lab, paths["stock_object"])
    owners = collections.defaultdict(set)
    for _ident, handler, _name, owner in names["control"]:
        owners[handler].add(owner)
    seeds = {(h, "p0"): (o.pop() if len(o) == 1 else "", "control handler") for h, o in owners.items() if h in scan}
    seeds = {k: v for k, v in seeds.items() if v[0]}
    seeds.update({(fn, "p0"): (GPU, "GPU HAL binding") for tags in slots[GPU].values() for fn in tags.values()})
    children = {off: name for off, name, _chips in names["child"]}
    if len(children) != len(names["child"]):
        raise SystemExit("two GPU child classes share an offset")
    graph = Graph(args.graph) if args.graph else None
    casts = cast_results(scan, paths["stock_object"], class_names(lab, args.ogkm))
    seeds.update({key: (cls, "class cast") for key, cls in casts.items()})
    if graph:
        for cls, table in graph.slots.items():
            mine = slots.setdefault(cls, collections.defaultdict(dict))
            for slot, chips in table.items():
                for chip, functions in chips.items():
                    if len(functions) == 1:
                        mine[slot].setdefault(chip, functions[0])
        for key, cls in graph.arguments.items():
            if key[0] in scan:
                seeds.setdefault(key, (cls, "executed"))
        for key, cls in graph.swept.items():
            if key[0].partition("#")[0] in scan:
                seeds.setdefault(key, (cls, "executed in a sweep"))
    types = Types(scan, children, {c: {s: set(t.values()) for s, t in table.items()} for c, table in slots.items()}, seeds, graph)
    check = collections.Counter()
    for key, offs in child_loads(scan, children).items():
        if len(offs) >= 2 and key in types.type:
            check[("agree" if types.type[key] == GPU else "disagree") + (" sure" if key in types.sure else " candidate")] += 1
    meta = {"schema": SCHEMA, "object_sha256": digest, "vbios_lab": lab.name, "names_from": args.names or "looked up", "functions": len(scan),
            "typed": len(types.type), "resource_offsets": {o: hex(next(iter(m))) for o, m in types.members.items()
                                                                          if o.startswith(CONTROL)},
            "conflicts": len(types.conflicts), "sure": len(types.sure), "casts": len(casts),
            "children_check": {**check, "what": "typed params that load 2 or more distinct OBJGPU child offsets: "
                                                "agree = the propagation says OBJGPU"}}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    if graph:
        meta["graph"] = {"chips": graph.chips, "classes": len(graph.size), "fields with two classes": graph.dropped,
                         "functions run": len(graph.ran), "label": "[E] offline run of the driver"}
    write(args.out, scan, types, slots, forms, names, int(smap["image_base"]), meta, graph)
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
