"""The tables of a VBIOS: layouts.tsv says how to find and read each one, everything about a board comes from its ROM."""
import ast
import collections
import re

from .common import Bad, data

COLUMNS = ("table_name known_name kind token pointer_offset pointer_width parent parent_offset array_offset recorded_start fixed_size "
           "version_offset version_value header_size_offset header_size_value entry_size_offset entry_size_value count_offset count_value "
           "second_array size_rule field_list parser grade version_grade version_layout version_rule size_grade size_evidence image_index "
           "signature code_offset code_size_offset data_offset_field").split()
WHOLE = ("header", "table", "data", "unpartitioned", "token")
SAME = {"base entry": "entry", "extended entry": "entry", "device entry / display path": "entry", "step entry": "entry", "index": "entry",
        "domain frequency entry": "entry", "strap entry": "sub entry"}


def canonical(name):
    """One spelling for a table name. The case of a BIT token counts, all else does not."""
    s = re.sub(r"\s*\([^)]*\)\s*$", "", (name or "").strip())
    if m := re.fullmatch(r"BIT ([A-Za-z])", s, re.I): return "bit " + m[1]
    s = re.sub(r"\s+", " ", re.sub(r"\s*\+\s*", "+", s.lower()))
    m = re.match(r"(bit [a-z]\+0x[0-9a-f]+)(?:\s+.+)?$", s)
    return m[1] if m else s


def part_name(s): return re.sub(r"\s+", " ", re.sub(r" = 0x[0-9a-f]+", "", (s or "").strip().lower()))


def number(s):
    m = re.match(r"\s*(0x[\da-f]+|\d+)", s or "", re.I)
    return int(m[1], 0) if m else None


def bits(s):
    m = re.search(r"\[(\d+)(?::(\d+))?\]|(\d+):(\d+)", s or "")
    if not m: return None
    a = int(m[1] or m[3]); b = int(m[2] or m[4] or a)
    return min(a, b), max(a, b)


class Rom:
    """The bytes, the BIT directory and the linked images."""

    def __init__(self, raw):
        self.raw = raw
        at = raw.find(b"BIT\0")
        self.bit = at - 2
        if at < 2 or self.bit + 12 > len(raw): raise Bad("no BIT header")
        self.first, self.step, self.count = raw[at + 6:at + 9]
        if self.first < 9 or self.step < 6 or self.bit + self.first + self.count * self.step > len(raw): raise Bad("implausible BIT directory")
        self.tokens, self.token_at = {}, {}
        for i in range(self.count):
            q = self.bit + self.first + i * self.step
            self.token_at[chr(raw[q])] = q; self.tokens[chr(raw[q])] = (raw[q + 1], self.word(q + 2, 2), self.word(q + 4, 2))
        self.images = self._images()

    def word(self, at, width=1):
        if at < 0 or at + width > len(self.raw): raise Bad(f"{at:#x} is outside the image")
        return int.from_bytes(self.raw[at:at + width], "little")

    def _images(self):
        """(size, code type) of the images that follow each other in the ROM."""
        out, base, raw = [], 0, self.raw
        while base + 0x1a <= len(raw) and raw[base:base + 2] == b"\x55\xaa" and len(out) < 32:
            pc = base + self.word(base + 0x18, 2)
            if raw[pc:pc + 4] not in (b"PCIR", b"NPDS") or not (n := self.word(pc + 16, 2) * 512) or base + n > len(raw): break
            out.append((n, raw[pc + 20])); base += n
            if raw[pc + 21] & 0x80: break
        return out

    def linked(self, pointer):
        """Stock's rule for a pointer into a later image: offsets do not count the EFI image."""
        if not pointer or not self.images or pointer < self.images[0][0]: return pointer
        efi = next((n for n, code in self.images if code == 3), None)
        return pointer + efi if efi else None

    def expr(self, text, start):
        """Integer arithmetic with h (header size), s (start), n (number of BIT tokens) and [n] (byte n of the table)."""
        text = re.sub(r"\[(\d+)\]", lambda m: str(self.word(start + int(m[1]))), text)
        tree = ast.parse(re.sub(r"\bh\b", lambda m: str(self.word(start + 1)), text), mode="eval")

        def value(n):
            if isinstance(n, ast.Constant): return n.value
            if isinstance(n, ast.Name) and n.id in ("s", "n"): return start if n.id == "s" else self.count
            if isinstance(n, ast.BinOp):
                a, b = value(n.left), value(n.right)
                return a + b if isinstance(n.op, ast.Add) else a - b if isinstance(n.op, ast.Sub) else a * b
            raise Bad(f"layouts.tsv: cannot compute {text}")
        return value(tree.body)

    def fill(self, text, start):
        return re.sub(r"\{([^{}:]+)(?::([^{}]*))?\}", lambda m: format(self.expr(m[1], start), m[2] or "d"), text) if start is not None else text


class Map:
    """The layouts, resolved on one ROM."""

    def __init__(self, raw, sizes=None):
        self.rom = Rom(raw)
        self.layouts = data("layouts")
        for r in self.layouts:   # a map.tsv that is checked has its own size rules
            if "[" in (rule := (sizes or {}).get((r["table_name"], r["version_value"]), "")) and rule != r["size_rule"]: r["size"] = rule
        self.first = {}
        for r in self.layouts: self.first.setdefault(r["table_name"], r)
        self.starts, self.sizes, self.chosen = {}, {}, {}
        for name in self.first: self.start(name)
        self.known = {}
        for r in self.layouts:
            for a in [r["table_name"], *filter(None, r["aliases"].split("; "))]: self.known[canonical(a)] = r["table_name"]
        self.spans = sorted((self.starts[n], self.starts[n] + size, n) for n in self.first if (size := self.size(n)))

    def start(self, name, seen=()):
        if name in self.starts: return self.starts[name]
        if name not in self.first or name in seen: raise Bad(f"layouts.tsv: no way to {name}")
        r, rom, at = self.first[name], self.rom, None
        kind, width = r["kind"], int(r["pointer_width"] or 0)
        base = self.start(r["parent"], (*seen, name)) if r["parent"] else None
        if kind == "DIRECTORY": at = rom.bit + rom.expr(r["size_rule"], rom.bit)
        elif kind == "BIT_TOKEN": at = rom.tokens.get(r["token"], (0, 0, None))[2]
        elif kind == "BIT_FIELD":
            if r["token"] in rom.tokens:
                _, size, p = rom.tokens[r["token"]]; off = int(r["pointer_offset"], 0)
                at = rom.word(p + off, width) if off + width <= size else None
        elif kind == "ROM_POINTER": at = rom.word(int(r["pointer_offset"], 0), width)
        elif kind.endswith("PARENT_POINTER") or kind == "IMAGE_ADJUSTED_POINTER":
            if base: at = rom.word(base + int(r["parent_offset"], 0), width)
            if kind.startswith("IMAGE"): at = rom.linked(at) if len(rom.images) > int(r["image_index"], 0) else None
        elif kind == "DESCRIPTOR_DATA_FIELD":
            if base: at = base + int(r["code_offset"], 0) + rom.word(base + int(r["code_size_offset"], 0), 4) + rom.word(base + int(r["data_offset_field"], 0), 4)
        elif kind == "SEARCH_SIGNATURE": at = rom.raw.find(r["signature"].encode("latin1"))
        else: raise Bad(f"layouts.tsv: {name}: unknown kind {kind}")
        self.starts[name] = at if at and 0 < at < len(rom.raw) else None
        return self.starts[name]

    def version(self, name):
        """The layout row for the version that this board has; None when the table is absent or its version is unknown."""
        r, at = self.first[name], self.starts[name]
        rows = [x for x in self.layouts if x["table_name"] == name]
        if at is None: return None
        if not r["version_value"]: return r
        have = self.rom.tokens[r["token"]][0] if r["kind"] == "BIT_TOKEN" else self.rom.word(at)
        return next((x for x in rows if self.takes(x, have)), None)

    @staticmethod
    def takes(row, version):
        """The version rule of the parser: one version, or the first and the last of a range."""
        first, _, last = (row["version_rule"] if ".." in row["version_rule"] else row["version_value"]).partition("..")
        return int(first, 0) <= version <= int(last or first, 0)

    def size(self, name):
        if name not in self.sizes:
            r = self.version(name)
            token = r and r["kind"] == "BIT_TOKEN"
            self.sizes[name] = None if not r else self.rom.tokens[r["token"]][1] if token else self.rom.expr(r["size"], self.starts[name])
        return self.sizes[name]

    def owner(self, at):
        """(table, offset in it) of a ROM byte."""
        for a, b, name in self.spans:
            if a <= at < b: return name, at - a
        return None

    def rows(self):
        """map.tsv. An address in a later image is not an offset of this file's first image, so those rows have no start."""
        for r in self.layouts:
            if r["kind"] == "DIRECTORY": continue
            at = None if "IMAGE" in r["kind"] or r["kind"] in ("DESCRIPTOR_DATA_FIELD", "SEARCH_SIGNATURE") else self.starts[r["table_name"]]
            x = {k: self.rom.fill(r.get(k, ""), at) for k in COLUMNS}
            x["recorded_start"] = hex(at) if at is not None else ""
            x["fixed_size"] = r["size"] if at is None and r["size"].isdigit() else "" if at is None else str(self.size(r["table_name"]))
            for k in ("header_size", "entry_size", "count"):
                m = re.fullmatch(r"\[(\d+)\]", r[k])
                x[k + "_offset"] = m[1] if m else ""
                x[k + "_value"] = hex(self.rom.expr(r[k], at)) if r[k] and at is not None else ""
            yield x

    # ---- fields ----
    def arrays(self, name):
        """part -> (base, stride, count, size, stride inside, count inside, condition)"""
        out = {}
        for a in filter(None, self.first[name]["arrays"].split(" | ")):
            part, rest = a.split(": "); rest, _, only = rest.partition(" if ")
            v = [self.rom.expr(q, self.starts[name]) for q in rest.split(", ")]
            out[part] = (*v, *(0, 1)[len(v) - 4:], only) if len(v) < 6 else (*v, only)
        return out

    def place(self, table, part, offset, width=1, entries=1):
        """ROM addresses of a named field: one for each entry of its array. Empty when the field does not fit."""
        name, part, o, rom = self.known.get(canonical(table)), part_name(part), number(offset), self.rom
        if o is None or name is None or self.starts[name] is None: return []
        at, arrays = self.starts[name], self.arrays(name)
        if part in WHOLE and part not in arrays:
            if part == "token" and self.first[name]["kind"] == "BIT_TOKEN" and width < rom.step: at = rom.token_at[self.first[name]["token"]] + 1   # counted from the version byte
            head = self.rom.expr(self.first[name]["header_size"] or "0", at)
            return [] if part == "header" and head and o >= head else [at + o] if at + o + width <= len(rom.raw) else []
        if "strap" in (offset or "").lower(): part += " strap"
        key = next((k for k in (part, *sorted((a for a in arrays if part.startswith(a + " (")), key=len)) if k in arrays), None) or SAME.get(part.split(" (")[0])
        if key not in arrays: key = "entry" if part.startswith("entry ") and " type" in part else key
        if key not in arrays: return []
        base, stride, count, size, stride2, count2, only = arrays[key]
        if "strap" in part and key.endswith(" strap"): o = 0
        if size and o >= size: return []
        out = []
        for i in range(max(1, count or entries)):
            e = at + base + i * stride
            if only:
                b, v = only.split(" = ")
                if rom.word(e + int(b)) != int(v): continue
            out += [e + j * stride2 + o for j in range(count2) if count2 == 1 or not size or o + width <= size]
        return [a for a in out if a + width <= len(rom.raw)]


    def coordinate(self, at):
        """(table, part, offset in one element) of a ROM byte. A byte that no part of the layout holds is `data`, counted from the start of the table."""
        if not (o := self.owner(at)): return "ROM", "data", at
        name, off = o
        row, start = self.first[name], self.starts[name]
        head = self.rom.expr(row["header_size"] or "h" * row["size_rule"].startswith("h") or "0", start)
        if off < head: return name, "header", off
        found, arrays = [], self.arrays(name)
        for part, (base, stride, count, size, stride2, count2, only) in arrays.items():
            i, rest = divmod(off - base, stride or size or 1) if stride else (0, off - base)
            size = size or stride
            if part.endswith("strap") or "strap " in part or rest < 0 or not 0 <= i < max(count, 1): continue
            j, rest = divmod(rest, stride2) if stride2 else (0, rest)
            if not size or j >= count2 or rest >= size: continue
            if only and self.rom.word(start + base + i * stride + int(only.split(" = ")[0])) != int(only.split(" = ")[1]): continue
            found.append((size, "base " + part if part == "entry" and arrays.get("sub entry", (0,) * 4)[3] else part.split(" (")[0], rest))
        return (name, *min(found)[1:]) if found else (name, "data", off)


def overlaps(m):
    return [(a, b) for a, b in zip(m.spans, m.spans[1:]) if b[0] < a[1]]


def groups(rows, key):
    out = collections.defaultdict(list)
    for r in rows: out[key(r)].append(r)
    return out
