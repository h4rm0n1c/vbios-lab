"""dictionary.tsv: what each field means. The reviewed name files say it; the map says where the field is; the ROM gives the value."""
import collections
import re

from .common import data, read
from .layout import bits, canonical, groups, number, part_name

COLUMNS = ("table part offset width bits entries values_on_board unit_and_scale name kind independent_sources source_evidence stock_use grade "
           "rom_addresses source explicit_correction register register_bits remark reported_class all_names all_sources").split()
ABSOLUTE = 0x1000   # an "offset" from here on is a ROM address: no header or record is that long
KIND = {"MEANING": "meaning", "MEANING D": "meaning", "NOT TAKEN": "not taken", "NO USE": "no use", "STORED ONLY": "stored only", "SENT TO PMU": "sent to PMU"}

TO = re.compile(r"(?:stored|copied|parsed|written|passed|loaded|returned)\s+(?:to|at|in|into)|\s*->\s*\[?\s*(?:objvbios|memorysystem|clockmanager)\s*\+"
                r"|(?:objvbios|memorysystem|clockmanager)\s*\+", re.I)
PURPOSE = re.compile(r"\b(?:frequency|voltage|clock|power|temperature|duty|rpm|timing|refresh|mode|mask|count|size|version|pointer|control|enable|disable"
                     r"|threshold|range|limit|script|function|port|gpio|connector|state|selector|type|id|sample|period|rate|speed|head|channel|domain|phase|link"
                     r"|lane|bus|address|signature|checksum|vendor|device|class|status|reserved|format|feature|gddr5|mrs[0-9]?|latency|dll|switch"
                     r"|(?:vco|pll)\s+|register\s+0x[0-9a-f]+|sets?|clears?|selects?|controls?|requires?|means?|becomes?|maps? to|used for)\b", re.I)
OPAQUE = re.compile(r"\b(?:opaque|unknown|uninterpreted|raw|not understood|no named|no description|filler)\b", re.I)


def bits_text(offset): return m[1] if (m := re.search(r"\[(\d+:\d+)\]", offset)) else ""


def has(text, *words): return any(w in text.lower() for w in words)


def kind_of(name, kind):
    """A row that only says where the value is stored is a place; one that says it is not understood is a label."""
    if kind in ("structure", "reserved", "not taken", "stored only", "sent to PMU", "no use"): return kind
    if OPAQUE.search(name): return "label"
    if TO.search(name) and not PURPOSE.search(name): return "place"
    return kind


def first_kind(source, name):
    if source.startswith("names-") and source != "names-nvdriver-M.tsv":
        if "reserved" in name.lower(): return "reserved"
        if has(name, "raw", "unknown", "not understood", "flag bit"): return "label"
        return "structure" if has(name, "version", "header size", "entry size", "count", "pointer") else "meaning"
    if source == "names-nvdriver-M.tsv": return "label" if has(name, "parsed to output", "no named", "unknown") else "meaning"
    if source == "stock-P.tsv": return "reserved" if "reserved" in name.lower() else "meaning"
    if source[6] in "NOQ": return "meaning"
    return "label" if has(name, "unknown", "raw", "not understood") else "meaning"


class Dictionary:
    def __init__(self, inputs, the_map):
        self.names, self.map, self.rom = inputs.names, the_map, the_map.rom
        self.rules = groups(data("rules"), lambda r: r["rule"])
        self.rows = []
        self.corrections = read(self.names / "corrections.tsv")
        # The order counts only between rows of equal rank for the same bytes.
        order = "names-nvdriver-A names-nvidia-C names-public-D stock-E stock-F stock-G stock-H2 stock-H stock-I stock-J stock-K stock-L stock-N stock-O stock-P stock-Q names-nvdriver-M"
        for f in order.split(): self.source(f + ".tsv")
        self.answers("stock-R.tsv")
        for c in self.corrections: self.correct(c)
        self.script()
        self.relabel(); self.not_taken(); self.refute()
        for r in self.rows: r["kind"] = kind_of(r["name"], r["kind"])
        self.rows = self.merge(self.overlay())

    # ---- rows ----
    def rule(self, kind, source, r):
        """The rows of rules.tsv of this kind that fit a row of a name file."""
        for x in self.rules.get(kind, []):
            if x["source"] and x["source"] != source: continue
            if x["table"] and canonical(x["table"]) != canonical(r["table"]): continue
            if x["part"] and part_name(x["part"]) != part_name(r["part"]): continue
            if x["offset"] and not re.fullmatch(x["offset"], r["offset"]): continue
            if x["match"] and not re.search(x["match"], r.get("meaning", ""), re.I): continue
            yield x

    def values(self, places, width, bit=None, mask=None):
        for a in places:
            v = self.rom.word(a, width)
            yield v >> bit[0] & (1 << bit[1] - bit[0] + 1) - 1 if bit else v & mask if mask else v

    def add(self, r, source, places, width, name, bit=None, mask=None, /, **more):
        """One row; its values always come from the ROM, never from the name file."""
        x = dict.fromkeys(COLUMNS, "")
        x.update(table=r["table"], part=r["part"], offset=r["offset"], width=str(width), bits=f"{bit[0]}:{bit[1]}" if bit else "", entries=str(len(places)),
                 values_on_board=",".join(map(hex, dict.fromkeys(self.values(places, width, bit, mask)))), unit_and_scale=r.get("unit_scale") or "", name=name,
                 kind="meaning", independent_sources="1", grade=r.get("grade") or "", rom_addresses=",".join(map(hex, places)), source=source)
        x.update(more); self.rows.append(x)

    def source(self, f):
        """A file with one field in each row."""
        for r in read(self.names / f):
            if any(self.rule("skip", f, r)): continue
            r["offset"] = next((x["to"] for x in self.rule("offset", f, r)), r["offset"])
            name, o = r["meaning"], number(r["offset"])
            width = int(r.get("width") or 1, 0) if re.fullmatch(r"\w+", r.get("width") or "1") else 1
            width = next((int(x["to"]) for x in self.rule("width", f, r)), max(1, width))
            if f in ("stock-N.tsv", "stock-O.tsv") or o is not None and o >= ABSOLUTE:
                places = [o] if o is not None and o + width <= len(self.rom.raw) else []
            else: places = self.map.place(r["table"], r["part"], r["offset"], width, int(r.get("entries") or 1) if (r.get("entries") or "1").isdigit() else 1)
            if not places and f == "stock-Q.tsv" and (m := re.search(r"ROM\s+0x(\w+)\.\.0x(\w+)", r["note"])): places = range(int(m[1], 16), int(m[2], 16) + 1)
            if not places: continue
            kind = first_kind(f, name)
            for x in self.rule("rename", f, r): name, kind = x["name"] or name, x["kind"]
            if f == "stock-N.tsv": name = self.limit_name(r, name)
            absolute = f in ("stock-N.tsv", "stock-O.tsv")
            bit = None if absolute else bits(r["offset"]) or self.bit_column(r)
            low = re.search(r"low (\d+) bits", name) if not bit and any(self.rule("mask", f, r)) else None
            evidence = r["evidence"] if f.startswith("names-") or f in ("stock-E.tsv", "stock-G.tsv") else r["parser_pc"]
            use = "" if f.startswith("names-") else r["end_effect"] if f[6] in "OPQ" else f"{r['end_effect']} {r['user_pcs']}" + (f" {r['note']}" if f[6] != "N" else "")
            each = {}
            if ".." in r["offset"] and width > 1 and r["values_on_board"].count(",") + 1 == width: each["values_on_board"] = ",".join(dict.fromkeys(hex(self.rom.raw[a + i]) for a in places for i in range(width)))
            self.add(r, f, places, width, name, bit, (1 << int(low[1])) - 1 if low else None, kind=kind, stock_use=use,
                     source_evidence=f"{f}:{' ' if f == 'names-nvdriver-M.tsv' else ''}{evidence}", grade=r.get("grade") if "grade" in r else "B", **{"bits": r["bits"]} if f == "names-nvdriver-M.tsv" else {}, **each,
                     **{k: r.get(k) or "" for k in ("register", "register_bits")} if f == "stock-P.tsv" else {}, remark=r.get("nvidia_name", "") if r.get("grade") == "X" else "")

    @staticmethod
    def bit_column(r):
        s = (r.get("bits") or "").strip()
        return (int(s), int(s)) if s.isdigit() else bits(s)

    def limit_name(self, r, name):
        """A field that is only named by its place in an array gets the name that the correction of the array gives to this offset."""
        m = re.search(r"array index\s+\d+\+0x([0-9a-f]+)", name)
        c = next((c for c in self.corrections if m and c["part"] == "entry" and "array index" in c["corrects"] and canonical(r["table"]) in map(canonical, c["table"].split(" and "))), None)
        found = {int(k, 16): v.strip() for k, v in re.findall(r"\+0x?([0-9a-fA-F]+)\s+([^,]+)", c["meaning"])} if c else {}
        return "PLL " + found[int(m[1], 16)] if c and int(m[1], 16) in found else name

    def answers(self, f):
        """A file with one answer for a list of ROM addresses: one row for each address."""
        for r in read(self.names / f):
            if (group := r["class"].strip().upper()) == "SEE CORRECTIONS": continue
            width = max(1, int(r["width"] or 1))
            for a in self.addresses(r, width):
                if a + width > len(self.rom.raw): continue
                self.add(dict(r, offset=hex(a)), f, [a], width, r["answer"], kind=KIND.get(group, "meaning"), stock_use=r["answer"], source_evidence=f"{f}: {r['evidence']}",
                         grade="D" if group == "MEANING D" else "T", remark=r["note"], reported_class=group)

    def addresses(self, r, width):
        """`0x1..0x4,0x9`, or `0x10, 0x20 ... (8 entries)`. A small number is an offset if the table is long enough for it."""
        name = self.map.known.get(canonical(r["table"])); size = name and self.map.size(name) or 0
        text = r["rom_addresses"]; listed = re.sub(r"\(entry [^)]*\)", "", text)
        spans = [(int(a, 16), int(b or a, 16)) for a, b in re.findall(r"0x([0-9a-fA-F]+)(?:\s*\.\.\s*0x([0-9a-fA-F]+))?", listed)]
        there = [x for x in spans if x[0] >= size]
        if n := re.search(r"(\d+) entries", listed):
            step = there[1][0] - there[0][0]
            return [there[0][0] + i * step for i in range(int(n[1]))]
        if not there: return self.map.place(r["table"], r["part"], text, width)
        return list(dict.fromkeys(x for a, b in there for x in ([a] if b - a + 1 == width > 1 else range(a, b + 1))))

    # ---- corrections ----
    def correct(self, c):
        f = "correction"; more = {"source_evidence": "corrections.tsv: " + c["evidence"]}
        split = [x for x in self.rule("split", "", c)]
        for x in split:
            part, offsets, width = x["to"].split("; ")
            low, _, high = offsets.partition("..")
            spots = map(hex, range(int(low, 16), int(high, 16) + 1, int(width))) if high else low.split(",") if low else [c["offset"]]
            for o in spots:
                places = self.map.place(c["table"], part, o, int(width)); bit = bits(x["unit"]) or bits(o)
                for p in [[a] for a in places] if x["part"] else [places]:
                    self.add(dict(c, part=part, offset=o + (f"[{x['unit']}]" if bits(x["unit"]) else ""), unit_scale="" if bits(x["unit"]) else x["unit"]), f, p, int(width),
                             x["name"] or c["meaning"], bit, kind=x["kind"] or "meaning", stock_use=x["use"], bits=x["unit"] if bits(x["unit"]) else bits_text(o),
                             values_on_board=",".join(map(hex, self.values(p, int(width), bit))), **more)
        if split: return
        if any(self.rule("pattern", "", c)): return self.pattern(c, more)
        bit, o = bits(c["offset"]), number(c["offset"])
        if c["part"] == "table" or o is None: return
        like = [x for x in self.rows if part_name(x["part"]) == part_name(c["part"]) and canonical(x["table"]) == canonical(c["table"]) and x["source"] not in ("correction", "stock-R.tsv")]
        width = next((x["to"] for x in self.rule("width", f, c)), None) or next((x["width"] for x in like if x["source"] == "stock-P.tsv" and x["offset"] == c["offset"]), None) \
            or next((x["width"] for x in like if number(x["offset"]) == o and x["source"] not in ("stock-N.tsv", "stock-O.tsv", "stock-P.tsv", "stock-Q.tsv", "names-nvdriver-M.tsv")), None) \
            or next((x["width"] for x in like if number(x["offset"]) == o and x["source"] == "names-nvdriver-M.tsv"), 1)
        places = self.map.place(c["table"], c["part"], c["offset"], int(width))
        if any(self.rule("terminated", "", c)) and self.rom.word(places[-1]) == 0: places = places[:-1]
        if places: self.add(c, f, places, int(width), c["meaning"], bit, explicit_correction="NOT TAKEN" if c["meaning"].lower().startswith("not used on this board") else "", **more)

    def pattern(self, c, more):
        """Packed training patterns: byte 0 has the bit width of a value, byte 1 their number; the rest of the record is not read."""
        name = self.map.known[canonical(c["table"])]; at, places = self.map.starts[name], []
        base, stride, count, size, step, *_ = self.map.arrays(name)["sub entry"]; first = self.map.arrays(name)["entry"][0]
        for i in range(count):
            e = at + first + i * stride
            places += range(at + base + i * stride, at + base + i * stride + min((self.rom.word(e + 1) * (self.rom.word(e) & 63) + 7) // 8, size))
        x = next(self.rule("pattern", "", c))
        self.add(dict(c, unit_scale=x["unit"]), "correction", places, 1, x["name"], stock_use=x["use"], **more)
        self.rows[-1]["values_on_board"] = ",".join(hex(self.rom.raw[a]) for a in places)

    def script(self):
        """A register script in the ROM (devinit opcodes): one row for each write, one for the script."""
        x = self.rules["script"][0]; at = p = self.rom.word(self.map.place(x["table"], x["part"], x["offset"], 2)[0], 2); rom = self.rom; head = {"table": x["to"], "part": "register write"}
        while (op := rom.word(p)) != 0x71:
            start, reg = p, rom.word(p + 1, 4)
            if op == 0x7a: writes, p = [(reg, p + 5)], p + 9
            elif op in (0x91, 0x58): writes = [(reg + 4 * i * (op == 0x58), p + 6 + 4 * i) for i in range(rom.word(p + 5))]; p += 6 + 4 * len(writes)
            else: raise ValueError(f"opcode {op:#x} at {p:#x} is not known")
            for r, v in writes:
                self.add(dict(head, offset=hex(start), unit_scale="register value", grade="T"), "script", [v], 4, x["name"].format(register=f"{r:#x}", value=f"{rom.word(v, 4):#x}"),
                         source_evidence=f"ROM opcode {op:#04x} at {start:#x}", stock_use=x["use"])
        self.add(dict(head, part="script", offset=hex(at), unit_scale="bytes", grade="T"), "script", [at], 1, "sensor setup script opcodes and arguments", kind="structure",
                 source_evidence=f"ROM {at:#x}..{p:#x}", width=str(p + 1 - at), values_on_board="")
        self.script_span = at, p + 1
        q = rom.bit + rom.first + rom.step
        self.add({"table": "BIT directory", "part": "token records", "offset": hex(q), "grade": "T"}, "map", [q], 1, "BIT token records (id, version, size, pointer)", kind="structure", width="96", entries="16",
                 values_on_board="", source_evidence=f"BIT header size/count bytes at ROM {rom.bit + 8:#x}..{rom.bit + 11:#x}")

    def relabel(self):
        """A table that a correction gives another name: use it in all rows, also where the value is a pointer to the table."""
        for c in self.corrections:
            old, new = re.findall(r'"([^"]+)"', c["corrects"]), re.search(r"([A-Za-z][A-Za-z0-9 /_-]*?table)", c["meaning"], re.I)
            if part_name(c["part"]) != "table" or not old or not new: continue
            key = canonical(c["table"]); at = self.map.starts.get(self.map.known.get(key))
            for r in self.rows:
                for o in old:
                    if canonical(r["table"]).startswith(key): r["table"] = re.sub(re.escape(o), new[1], r["table"], count=1, flags=re.I)
                    if at and hex(at) in r["values_on_board"].split(","): r["name"] = re.sub(re.escape(o), new[1], r["name"], flags=re.I)

    def not_taken(self):
        """Tables that stock skips on this board: each field of each entry."""
        for c in self.corrections:
            if c["part"] != "entry" or c["offset"] != "all" or "not used on this board" not in c["meaning"]: continue
            keys = {self.map.known.get(canonical(t)) for t in c["table"].split(",")}
            for r in self.rows:
                if self.map.known.get(canonical(r["table"])) not in keys or not re.search("entry", r["part"], re.I): continue
                r.update(name="Not taken on this board; stock skips the record. Field: " + r["name"], kind="not taken", stock_use=c["meaning"], grade="T",
                         explicit_correction="NOT TAKEN", source_evidence=f"{r['source_evidence']}; corrections.tsv: {c['evidence']}")

    def refute(self):
        gone = {id(r) for r in self.rows if r["source"] != "correction" and any(self.rule("refuted", r["source"], dict(r, meaning=r["name"])))}
        self.rows = [r for r in self.rows if id(r) not in gone]

    # ---- one row for each field ----
    def overlay(self):
        """stock-N has direct evidence for single bytes: it replaces what stock-K says about them."""
        taken = {a + i for r in self.rows if r["source"] == "stock-N.tsv" for a in places_of(r) for i in range(int(r["width"]))}
        for r in self.rows:
            if r["source"] == "stock-K.tsv":
                keep = [a for a in places_of(r) if not taken & set(range(a, a + int(r["width"])))]
                if not keep: continue
                if len(keep) < len(places_of(r)):
                    r = dict(r, rom_addresses=",".join(map(hex, keep)), entries=str(len(keep)), values_on_board=",".join(map(hex, dict.fromkeys(self.values(keep, int(r["width"]), bits(r["bits"]))))))
            yield r

    @staticmethod
    def rank(r):
        s, e, g = r["source"], r["source_evidence"].lower(), r["grade"]
        if s == "correction": return 0
        if s == "stock-R.tsv": return 1 if r["reported_class"].startswith("MEANING") else 2
        if s in ("stock-N.tsv", "stock-P.tsv", "stock-Q.tsv", "stock-O.tsv") or s.startswith("stock-") and g == "T": return 1
        if "nvidia" in e and g in ("A", "T"): return 2
        if has(e, "public", "nouveau", "envytools"): return 3
        if s.startswith("stock-") and g == "D": return 4
        return 5 if "nvdriver" in e else 6 if s.startswith("stock-") and g == "I" else 7

    def merge(self, rows):
        out = []
        for rs in groups((r for r in rows if r["rom_addresses"]), lambda r: (r["rom_addresses"], r["width"], r["bits"])).values():
            best = sorted(rs, key=self.rank); x = dict(best[0])
            for k in ("table", "part", "offset", "remark"): x[k] = " || ".join(dict.fromkeys(r[k] for r in rs if r[k]))
            for k in ("register", "register_bits"): x[k] = next((r[k] for r in rs if r[k]), "")
            x["source_evidence"] = next((r["source_evidence"] for r in best if r["source_evidence"]), "")
            x["independent_sources"] = str(len({r["source"] for r in rs}))
            x["all_names"] = " || ".join(dict.fromkeys(r["name"] for r in rs if r["name"]))
            x["all_sources"] = " || ".join(dict.fromkeys(f"{r['source']}: {r['source_evidence']}" for r in rs if r["source_evidence"]))
            out.append(x)
        return out


def places_of(r): return [int(a, 16) for a in r["rom_addresses"].split(",") if a]


def by_byte(rows):
    """ROM address -> dictionary rows that hold it."""
    out = collections.defaultdict(list)
    for r in rows:
        for a in places_of(r):
            for i in range(int(r["width"])): out[a + i].append(r)
    return out
