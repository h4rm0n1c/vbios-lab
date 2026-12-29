"""Links between the VBIOS fields and the stock driver. Each rule has its evidence and its grade; the rules run again until nothing is new."""
import collections
import json
import re
import shutil
import sys

from . import names
from .common import data, database, read, write
from .layout import COLUMNS, Map, bits, groups
from .names import Dictionary, places_of

LINK = ("rule", "src", "rel", "dst", "grade", "proof")
USES = ("branch", "computation", "register write", "leads to table")
STORES = ("field store", "register write", "set under a branch on")
FEW = 4          # so many bytes may mix in a value that still belongs to one field; a wider field may have its own width
TABLES = 12      # a function that handles more tables than this is a helper of the parser, it says nothing about one field
WRITERS = 2      # an object field with more other writers than this does not only hold the VBIOS value
HOPS = 4
VOTES, EXACT = 3, 2   # to give an object a name: points (3 for the same instruction, 1 for the same function and offset), and same instructions
UNITS = (1, 8, 500, 1000)
FN, PMU_DATA = "fn:stock:", "reg:0x10a1c4"
NOTHING = re.compile(r"(?:pop|push|nop|callq?)\b")
MOVES = re.compile(r"(?:mov|movzx|movsx|movsxd) (\w+), (\w+)$")
WIDE = 8         # bytes; longer dictionary rows are lists or scripts
CLEARS = re.compile(r"(?:xor|sub) (\w+), \1$")
MASKS = re.compile(r"(and|test|bts?|btr|btc) .*, (0x[0-9a-f]+|\d+)$")
SETS = re.compile(r"(and|or|bts|btr|btc) \w+ ptr \[.*\], (0x[0-9a-f]+|\d+)$")


def field_offset(name): return int(m[1], 16) if (m := re.search(r"\+0x([0-9a-fA-F]+)$", name)) else 0


def register(text): return f"reg:0x{int(text, 16):06x}"


def immediate(text):
    """The bits that an instruction selects."""
    if not (m := MASKS.match(text)): return None
    return 1 << int(m[2], 0) if m[1].startswith("bt") else int(m[2], 0)


class Field:
    """A VBIOS field: one name for a table, a part, an offset and the bits; `starts` are its places in the ROM."""

    def __init__(self, ident, table, width, bit):
        self.id, self.table, self.width, self.bit, self.starts, self.rows = ident, table, width, bit, [], []


class Fields:
    def __init__(self, the_map, rows, classes):
        self.map, self.by_id, self.by_byte = the_map, {}, collections.defaultdict(list)
        for i, r in enumerate(rows):
            for a in places_of(r): self.add(a, int(r["width"]), bits(r["bits"]), i, r)
        for x in classes:   # a byte that the driver uses and that no name file knows still gets a field
            at = int(x["offset"], 16)
            if x["class"] in ("acts", "feeds a computation") and at not in self.by_byte: self.add(at, 1, None)

    def add(self, at, width, bit, i=None, row=None):
        table, part, offset = self.map.coordinate(at)
        ident = f"field:vb:{table.replace(' ', '')}.{part.replace(' ', '_')}+{offset:x}" + (f".b{bit[0]}_{bit[1]}" if bit else "")
        f = self.by_id.get(ident) or self.by_id.setdefault(ident, Field(ident, table, width, bit))
        f.width = max(f.width, width)
        if at not in f.starts: f.starts.append(at)
        if row and not any(k == i for k, _ in f.rows): f.rows.append((i, row))
        for k in range(width) if width <= WIDE else ():   # scripts and record lists are not one value
            if f not in self.by_byte[at + k] and self.map.coordinate(at + k)[0] == table: self.by_byte[at + k].append(f)
        return f

    def holders(self, at, text, low, high, mixed):
        """The fields that a value made from this byte says something about. A bit slice needs a value or a mask that fits it alone; if not, the whole field has the link."""
        out = {}
        for start, width in dict.fromkeys((s, f.width) for f in self.by_byte[at] for s in f.starts if s <= at < s + f.width <= len(self.map.rom.raw)):
            if mixed > max(FEW, width): continue
            here = [f for f in self.by_byte[at] if start in f.starts and f.width == width]
            slices, word = [f for f in here if f.bit], self.map.rom.word(start, width)
            fit = [f for f in slices if self.fits(f, word, text, low if low == high else None)]
            if len(fit) == 1: f = fit[0]
            else: f = next((f for f in here if not f.bit), None) or self.add(start, width, None)
            out[f.id] = f
        return out.values()

    @staticmethod
    def fits(f, word, text, value):
        first, last = f.bit; mask = (1 << last + 1) - (1 << first); m = immediate(text)
        if value is None: return m is not None and m & ~mask == 0
        if m is not None: return m == mask and value == word & m or first > 0 and m == mask >> first and value == word >> first & m or m & (m - 1) == 0 and m & mask and value in (0, m)
        return value != 0 and value in (word & mask, word >> first & mask >> first)


class Stock:
    """What the recording and the static model know about the stock driver."""

    def __init__(self, inputs, ran):
        model, d = database(inputs.model), database(ran)
        self.ends = d.execute("select rom,func,kind,pc,dest,mixed,lo,hi from end").fetchall()
        code, self.code, places = inputs.code, {}, sorted({x[3] for x in self.ends})
        for i in range(0, len(places), 500):
            some = places[i:i + 500]; q = f"select i.at,f.name,t.mnem,t.ops from insn i join func f on f.id=i.func join text t on t.id=i.text where i.at in ({','.join('?' * len(some))})"
            self.code.update((at, (f, f"{m.lower()} {o}".strip())) for at, f, m, o in code.execute(q, some))
        self.starts = dict(code.execute("select name,start from func"))
        self.memory = d.execute("select start,end from memory").fetchall()
        self.ran = {f for f, in d.execute("select func from ran")}
        self.users = collections.defaultdict(set)
        for a, f in d.execute("select distinct rom,func from use"): self.users[a].add(f)
        self.readers, self.writes, self.written = collections.defaultdict(set), collections.defaultdict(dict), collections.defaultdict(set)
        for s, rel, t, proof in model.execute("select src,rel,dst,proof from link where dst like 'field:stock:%' and rel in ('reads','writes')"):
            if rel == "reads": self.readers[t].add(s)
            else: self.writes[s[9:]].setdefault(t, []).append(proof or ""); self.written[t].add(s[9:])
        self.fields = {i for i, in model.execute("select id from node where id like 'field:stock:%'")}
        self.callers = collections.defaultdict(set)
        for s, t in model.execute("select src,dst from link where rel='calls' and src like 'fn:stock:%'"): self.callers[t[9:]].add(s[9:])

    def show(self, pc): return self.code[pc][1] if pc in self.code else "?"

    def target(self, dest, f):
        """The model's name of a place that a value was stored in; None when it is not certain."""
        if re.fullmatch(r"0x[0-9a-fA-F]+", dest): return register(dest)
        if dest.startswith("alloc_") or "+0x" not in dest: return None
        name = "field:stock:" + re.sub(r"^gpu\b", "OBJGPU", dest, flags=re.I)
        if name in self.fields: return name
        same = [t for t in self.writes.get(f, ()) if field_offset(t) == field_offset(dest)]   # the same function writes one object at this offset
        return same[0] if len(same) == 1 else None


class Links:
    def __init__(self, inputs, fields, stock):
        self.inputs, self.fields, self.stock, self.rom = inputs, fields, stock, fields.map.rom
        self.found, self.have = [], {}
        self.helpers = {r["function"] for r in data("helpers")}

    def put(self, rule, src, rel, dst, grade, proof):
        """The first evidence for a link stays."""
        if (src, rel, dst) in self.have or src == dst: return False
        x = dict(zip(LINK, (rule, src, rel, dst, grade, proof)))
        self.have[src, rel, dst] = x; self.found.append(x)
        return True

    def run(self):
        for step in (self.use, self.stores, self.objects, self.sent, self.spread): step()
        return self.found

    def table_of(self, ident): return self.fields.by_id[ident].table

    # R1: an instruction of a function that ran used the byte
    def use(self):
        seen, tables = [], collections.defaultdict(set)
        for a, f, kind, pc, _, mixed, low, high in self.stock.ends:
            text = self.stock.show(pc)
            if kind not in USES or a not in self.fields.by_byte or self.stock.code.get(pc, ("",))[0] != f: continue
            if NOTHING.match(text) or CLEARS.match(text) or MOVES.match(text): continue
            for x in self.fields.holders(a, text, low, high, mixed): tables[f].add(x.table); seen.append((x, a, f, kind, pc, mixed, text))
        self.wide = {f for f, t in tables.items() if len(t) > TABLES} | self.helpers
        for x, a, f, kind, pc, mixed, text in seen:
            if f not in self.wide: self.put("R1", FN + f, "uses", x.id, "D", f"R1: {f}@{pc:#x} {text}; ROM byte {a:#x}; {kind}; mixed={mixed}")

    # R2: the value of the byte is in a named field or a register
    def stores(self):
        best, sources, runtime = {}, collections.defaultdict(set), collections.defaultdict(set)
        self.traced = collections.defaultdict(list)
        for a, f, kind, pc, dest, mixed, low, high in self.stock.ends:
            if kind not in STORES or a not in self.fields.by_byte or not (t := self.stock.target(dest, f)): continue
            for x in self.fields.holders(a, "", low, high, mixed):
                sources[t].add(x.table); runtime[t].add(f); self.traced[x.id, f].append((mixed, pc, a, kind, t))
                if (x.id, t) not in best or (mixed, pc) < best[x.id, t][:2]: best[x.id, t] = mixed, pc, a, f, kind, low, high
        self.shared = {t for t, s in sources.items() if len(s) > 1 or t in self.stock.fields and len(self.stock.written[t] - runtime[t]) > WRITERS}
        self.origin = collections.defaultdict(dict)   # stock field -> VBIOS field -> the way between them
        for (x, t), (mixed, pc, a, f, kind, low, high) in best.items():
            if t in self.shared: continue
            self.origin[t].setdefault(x, (t,))
            self.land("R2", x, t, kind, pc, f"R2: ROM {a:#x} -> {f}@{pc:#x} {self.stock.show(pc)} -> {t}; {kind}; mixed={mixed}; value {low}..{high}")

    def land(self, rule, src, t, kind, pc, proof):
        """An instruction that sets a few bits only says something about those bits."""
        m, name = SETS.match(self.stock.show(pc)), "affects"
        v = int(m[2], 0) if m else 0
        mask = 1 << v if m and m[1].startswith("bt") else ~v & 0xffffffff if m and m[1] == "and" else v
        if not mask or mask.bit_count() > 8 or not t.startswith("field:"): return self.put(rule, src, name, t, "D", proof)
        new = False
        for b in (b for b in range(mask.bit_length()) if mask >> b & 1):
            child = f"{t}.b{b:02x}"
            self.put(rule, child, "part_of", t, "D", f"{rule}: {proof.split(' -> ')[-2]}; mask {mask:#x}")
            new |= self.put(rule, src, "decides" if kind.startswith("set") else name, child, "D", f"{proof}; bit {b}")
        return new

    # R7: an object without a name has the name of the only class whose stock writers fit its offsets
    def objects(self):
        events = collections.defaultdict(set)
        for a, f, kind, pc, dest, mixed, low, high in self.stock.ends:
            if kind in STORES[:2] and (m := re.fullmatch(r"(alloc_[0-9a-f]+)(?:\+0x([0-9a-f]+))?", dest)): events[m[1]].add((a, f, pc, int(m[2] or "0", 16), mixed, low, high))
        written = {f: [(t[:-len(f"+{o:#x}")], o, t, {self.stock.starts[f] + int(q, 16) for p in proofs for q in re.findall(re.escape(f) + r"\+0x([0-9a-f]+)", p)})
                       for t, proofs in ts.items() for o in [field_offset(t)]] for f, ts in self.stock.writes.items() if f in self.stock.ran and f in self.stock.starts}
        self.named = {}
        for base, es in events.items():
            votes = collections.defaultdict(dict)
            for _, f, pc, o, *_ in es:
                for root, offset, _, pcs in written.get(f, ()):
                    v = votes[root, o - offset]; v[f, o] = max(v.get((f, o), 0), 3 if pc in pcs else 1)
            best = {}
            for (root, shift), v in votes.items():
                n = sum(v.values()), sum(q == 3 for q in v.values()), -abs(shift), shift
                if n > best.get(root, (0,)): best[root] = n
            order = sorted(best, key=best.get, reverse=True)
            if order and best[order[0]][0] >= VOTES and best[order[0]][1] >= EXACT and (len(order) == 1 or best[order[0]][0] >= 2 * best[order[1]][0]): self.named[base] = order[0], best[order[0]]
        links, tables = {}, collections.defaultdict(set)
        for base, (root, (n, _, _, shift)) in self.named.items():
            for a, f, pc, o, mixed, low, high in sorted(events[base]):
                if mixed > FEW or a not in self.fields.by_byte or self.address(low) or not self.from_rom(self.rom, a, int(low or "0", 16)): continue
                for r, offset, t, pcs in written.get(f, ()):
                    if r != root or offset != o - shift: continue
                    for x in self.fields.holders(a, "", low, high, mixed):
                        tables[t].add(x.table)
                        links.setdefault((x.id, t), f"R7: ROM {a:#x} -> {f}@{pc:#x} {self.stock.show(pc)} -> {t}; object {base} is {root[12:]}, shift {shift:+#x}, {n} votes; value {low}..{high}")
        for (x, t), proof in links.items():
            if len(tables[t]) <= 2 and self.put("R7", x, "affects", t, "T", proof): self.origin[t].setdefault(x, (t,))

    def address(self, text): return any(a <= int(text or "0", 16) < b for a, b in self.stock.memory)

    @staticmethod
    def from_rom(rom, at, value):
        """Can the value be the ROM's at this place: whole or cut, shifted, or in another unit?"""
        for start, width in ((s, w) for w in (1, 2, 4) for s in range(at - w + 1, at + 1) if s >= 0 and s + w <= len(rom.raw)):
            raw = rom.word(start, width)
            for unit in UNITS:
                t, rest = divmod(value, unit)
                if not rest and any(t == q or t == q & (1 << t.bit_length()) - 1 and t.bit_length() >= 1 or t == 0 and q & 1 == 0 for q in (raw >> k for k in range(8 * width)) if q or not t): return True
        return False

    # R6: the recording has the ROM's dword in a register write
    def sent(self):
        how = groups(data("registers"), lambda r: r["how"])
        senders, copied = {r["register"] for r in how["sender"]}, {r["table"] for r in how["copy"]}
        argument = collections.defaultdict(list)
        for a, f, kind, pc, dest, mixed, low, high in self.stock.ends:
            if kind == "call argument" and f in senders: argument[a].append((f, pc, {int(low or "0", 16), int(high or "0", 16)}))
        for w in read(self.inputs.stock / "recorded-writes.tsv"):
            a, v = int(w["rom_address"], 16), int(w["value"], 16)
            if v in (0, 1, 0xffffffff) or not (o := self.fields.map.owner(a)) or self.rom.word(a, 4) != v: continue
            copy = o[0] in copied and self.fields.map.coordinate(a)[1].endswith("entry")
            x = next((f for f in self.fields.by_byte[a] if a in f.starts and f.width >= 4 and not f.bit), None)
            call = next(((f, pc) for f, pc, vs in argument[a] if v in vs), None)
            if not x or not (call or copy): continue
            proof = f"R6: ROM {a:#x} value {v:#x} is in the recording as a write to {w['registers']}" + (f"; argument of {call[0]}@{call[1]:#x}" if call else "")
            for r in map(register, w["registers"].split(",")):
                if r == PMU_DATA: self.put("R6", x.id, "sends", "pmu:data", "D", proof)
                elif not copy: self.put("R6", x.id, "affects", r, "T", proof)
            for f in sorted(self.stock.users[a] - self.wide) if copy else (): self.put("R6", FN + f, "uses", x.id, "D", proof + f"; {f} handles this dword")
        for r in how["each"]:
            first, last = (int(o, 16) for o in r["offset"].split(".."))
            for a in (a for o in range(first, last + 1, 4) for a in self.fields.map.place(r["table"], r["part"], hex(o), 4)):
                for t in r["register"].split(", "): self.put("R6", self.fields.add(a, 4, None).id, "affects", register(t), "D", f"R6: ROM {a:#x} value {self.rom.word(a, 4):#x} goes to {t}; {r['evidence']}")

    # R3 and R5: who reads the object field, and where the value goes from there
    def spread(self):
        todo = dict(self.origin); used = {(x["src"], x["dst"]) for x in self.found if x["rel"] == "uses"}
        while todo:
            new = collections.defaultdict(dict)
            for t, roots in todo.items():
                if t not in self.stock.fields: continue
                for reader in sorted(self.stock.readers[t]):
                    f = reader[9:]
                    if f in self.wide: continue
                    for x, way in roots.items():
                        if (reader, x) not in used: self.put("R3", reader, "may_use", x, "D", f"R3: {f} reads {t}; value from {x} by {' -> '.join(way)}")
                        if len(way) >= HOPS: continue
                        for mixed, pc, a, kind, t2 in sorted(self.traced.get((x, f), [])):
                            if t2 == t or t2 in self.shared or t2 not in self.stock.writes.get(f, {}): continue
                            if self.land("R5", t, t2, kind, pc, f"R5: {x} ROM {a:#x} -> {t} -> {f}@{pc:#x} {self.stock.show(pc)} -> {t2}; {kind}; mixed={mixed}") and x not in self.origin[t2]: new[t2][x] = (*way, t2)
            for t, roots in new.items(): self.origin[t].update(roots)
            todo = new


def table_id(name): return "vb:" + re.sub(r"[^A-Za-z0-9_.+-]+", "_", name)


def layout_links(fields, rows, helpers):
    """What the map and the dictionary say themselves: parsers, parents, the fields of each table, users and registers that a reviewed file names."""
    out = {}

    def put(src, rel, dst, grade, proof): out.setdefault((src, rel, dst), dict(zip(LINK, ("layout", src, rel, dst, "D" if grade in ("T", "D") else "I", proof))))
    for r in fields.map.first.values():
        t = table_id(r["table_name"])
        for f in re.findall(r"_nv\d+rm", r["parser"]): put(FN + f, "parses", t, r["grade"], f"map: {f} reads the header of {r['table_name']}")
        if r["parent"]: put(table_id(r["parent"]), "points_to", t, r["grade"], f"map: pointer at offset {r['parent_offset'] or r['data_offset_field']} of {r['parent']}")
    for f in fields.by_id.values():
        for i, r in f.rows or [(0, None)]:
            why = f"dictionary row {i + 2}: {r['source_evidence']}" if r else "used byte without a name; its place comes from the map"
            put(table_id(f.table), "part_of", f.id, r["grade"] if r else "I", why)
            if not r: continue
            for q in sorted(set(re.findall(r"_nv\d+rm", r["stock_use"])) - helpers): put(FN + q, "uses", f.id, r["grade"], f"dictionary row {i + 2}: {r['stock_use'][:400]}")
            for q in re.findall(r"0x[0-9a-fA-F]+", r["register"]): put(f.id, "affects", register(q), r["grade"], f"dictionary row {i + 2}: register {r['register']} {r['register_bits']}; {r['source_evidence']}")
    return list(out.values())


def new_nodes(fields, layout, rules):
    """Tables, fields and every other end of a link."""
    nodes = {table_id(n): ("vb", r["known_name"], r["grade"], {"table": n, "start": fields.map.starts[n], "size": fields.map.size(n)}) for n, r in fields.map.first.items()}
    for f in fields.by_id.values():
        names = list(dict.fromkeys(r["name"] for _, r in f.rows if r["name"]))
        nodes[f.id] = "field", names[0] if names else None, f.rows[0][1]["grade"] if f.rows else None, {"table": f.table, "starts": f.starts, "width": f.width, "bits": f.bit, "names": names[1:]}
    for x in (*layout, *rules):
        for i in (x["src"], x["dst"]): nodes.setdefault(i, (i.split(":")[0], None, None, {}))
    return [dict(id=i, kind=k, name=n or "", grade=g or "", attrs=json.dumps(a)) for i, (k, n, g, a) in nodes.items()]


def model(base, target, nodes, layout, rules, classes):
    """The stock model with the VBIOS nodes and links added."""
    database(base).close(); shutil.copyfile(base, target)
    d = database(target, change=True); d.execute("pragma journal_mode=off"); d.execute("pragma synchronous=off")
    d.executemany("insert into node values(?,?,?,?,?,'vbios')", ((x["id"], x["kind"], x["name"] or None, x["grade"] or None, x["attrs"]) for x in nodes))
    d.executemany("insert into link values(?,?,?,?,?,'GM107',?)", ((*(x[k] for k in LINK[1:]), who) for who, xs in (("vbios", layout), ("vbios_rules", rules)) for x in xs))
    d.execute("create table vbios_class(rom int primary key, class text)"); d.executemany("insert into vbios_class values(?,?)", ((int(c["offset"], 16), c["class"]) for c in classes))
    d.commit(); d.close()


def main(inputs, work):
    the_map = Map(inputs.rom); write(work / "map.tsv", the_map.rows(), COLUMNS)
    rows = Dictionary(inputs, the_map).rows; write(work / "dictionary.tsv", rows, names.COLUMNS)
    classes = read(work / "classes.tsv")
    fields = Fields(the_map, rows, classes); links = Links(inputs, fields, Stock(inputs, work / "ran.sqlite"))
    rules = sorted(links.run(), key=lambda x: [x[k] for k in LINK[:4]])
    known = {tuple(x[k] for k in LINK[1:4]) for x in rules}
    layout = [x for x in layout_links(fields, rows, links.helpers) if tuple(x[k] for k in LINK[1:4]) not in known]   # evidence of a run is stronger than a note
    write(work / "links.tsv", rules, LINK); write(work / "layout-links.tsv", layout, LINK)
    nodes = new_nodes(fields, layout, rules); write(work / "nodes.tsv", nodes)
    model(inputs.model, work / "model.sqlite", nodes, layout, rules, classes)
    print(len(rules), "rule links,", len(layout), "layout links,", dict(collections.Counter(x["rule"] for x in rules)), file=sys.stderr)


def load(inputs, work):
    """model.sqlite from the tables of an earlier `map`."""
    model(inputs.model, work / "model.sqlite", *(read(work / f"{n}.tsv") for n in ("nodes", "layout-links", "links", "classes")))
