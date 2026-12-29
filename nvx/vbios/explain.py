"""explain: what a ROM byte, a field, a register or a function is, where its value comes from and what it reaches."""
import collections
import json
import re

from .common import Bad, database
from .layout import Map

RANK = {g: i for i, g in enumerate("TDEOIP")}
VALUE = ("affects", "decides", "sends")   # the value goes on; the other relations are about functions
MOST, STEPS, LINES = 400, 4, 190
SIZE = 166912   # of the image that the map is made of


class Model:
    def __init__(self, work, inputs):
        self.d = database(work / "model.sqlite")
        self.map = Map(inputs.rom) if inputs.rom_path.is_file() else None   # without the image: no bytes, and no answer for a byte that stock never reads

    def node(self, i):
        rows = self.d.execute("select kind,name,grade,attrs from node where id=? order by importer like 'vbios%' desc", (i,)).fetchall()
        return rows and (rows[0][0], next((n for _, n, _, _ in rows if n), None), rows[0][2], json.loads(rows[0][3] or "{}"))

    def links(self, column, i, *relations):
        q = f"select src,rel,dst,grade,proof from link where {column}=? and rel in ({','.join('?' * len(relations))})"
        return sorted(self.d.execute(q, (i, *relations)), key=lambda x: (not x[0].startswith("field:vb:"), RANK.get(x[3], 9), x[0], x[2]))

    def whole(self, i): return re.sub(r"\.b[0-9a-f]+$", "", i) if i.startswith("field:stock:") else i

    def bits_of(self, i): return [x for x, in self.d.execute("select src from link where dst=? and rel='part_of' and src>? and src<?", (i, i + ".b", i + ".c"))] if i.startswith("field:stock:") else []

    # ---- the question ----
    def find(self, q):
        """(kinds, ids, note)"""
        kind, _, rest = q.partition(":"); kind = kind.lower()
        if re.fullmatch(r"(0x[0-9a-fA-F]+|\d+)", q): kinds, n = ("rom", "reg"), int(q, 0)
        elif kind in ("rom", "reg") and re.fullmatch(r"(0x)?[0-9a-fA-F]+", rest): kinds, n = (kind,), int(rest, 16)
        else:
            i = q if self.node(q) else next((p + q for p in ("fn:stock:", "field:stock:", "field:vb:") if self.node(p + q)), None)
            if not i: raise Bad(f"{q}: no ROM byte, field, register or function has this name")
            return [i.split(":")[0]], [i], ""
        out, found, note = [], [], ""
        size = len(self.map.rom.raw) if self.map else SIZE
        if "rom" in kinds and n < size:
            fields = [i for i, a in self.d.execute("select id,attrs from node where importer='vbios' and id like 'field:vb:%'") for a in [json.loads(a)] if any(s <= n < s + a["width"] for s in a["starts"])]
            c = self.d.execute("select class from vbios_class where rom=?", (n,)).fetchone()
            if self.map:
                table, part, offset = self.map.coordinate(n); what = f"byte {n:#x} = {self.map.rom.raw[n]:#04x}: {table}, {part}, offset {offset:#x}"
            else: what = f"byte {n:#x} (the image is not here, so its value and the names of unread bytes are missing)"
            out.append("rom"); found += sorted(fields, key=lambda i: (".b" in i, i))
            note = what + "; " + (f"stock: {c[0]}" if c else "stock never reads it: never used")
        reg = f"reg:{n:#08x}"
        if "reg" in kinds and self.node(reg): out.append("reg"); found.append(reg)
        if not out: raise Bad(f"{q}: not a byte of the ROM and not a known register")
        return out, found, note

    # ---- the chain ----
    def walk(self, start, back):
        """Follow the value one way. Functions that use or write something are named, but only values are followed."""
        chain, seen, todo = [], set(start), [(i, 1) for i in start]
        for i, step in todo:
            new, more = [], []
            for j in dict.fromkeys((i, self.whole(i), *self.bits_of(i))):
                if back:
                    new += self.links("dst", j, *VALUE)
                    if j.startswith("fn:"): new += self.links("src", j, "uses", "may_use")
                    elif not j.startswith("field:vb:"): more += self.links("dst", j, "writes")
                else:
                    new += self.links("src", j, *VALUE); more += self.links("dst", j, "uses", "may_use") if j.startswith("field:vb:") else self.links("dst", j, "reads") if j.startswith("field:") else []
                    if j.startswith("fn:"): more += self.links("src", j, "writes")
            for x in new + more:
                if x[:3] in seen: continue
                seen.add(x[:3]); chain.append((step, *x))
                n = x[0] if back else x[2] if x[1] in VALUE else None
                if n and x in new and n not in seen and not n.startswith("fn:") and step < STEPS and len(todo) < MOST: seen.add(n); todo.append((n, step + 1))
        return chain


def label(m, i):
    n = m.node(i); a = n[3] if n else {}
    t = f"{i}" + (f" \"{n[1][:110]}\"" if n and n[1] else "")
    if i.startswith("field:vb:") and a.get("starts"):
        s, w = a["starts"], a["width"]; shown = ", ".join(f"{x:#x}" + (f"={m.map.rom.word(x, w):#x}" if w <= 8 and m.map else "") for x in s[:4])
        t += f"\n      {a['table']}, {w} byte(s) at {shown}" + (f" and {len(s) - 4} more" if len(s) > 4 else "")
    return t


def main(inputs, work, query, as_json):
    m = Model(work, inputs)
    try: kinds, found, note = m.find(query)
    except Bad as e:
        if as_json: print(json.dumps({"query": query, "kinds": [], "found": [], "note": str(e), "chain": []}))
        raise
    ways = {"back": m.walk(found, True), "forward": m.walk(found, False)}
    if not found: note = note or "nothing is known about it"
    if as_json:
        keys = ("step", "src", "rel", "dst", "grade", "evidence")
        print(json.dumps({"query": query, "kinds": kinds, "found": found, "note": note, "chain": [dict(zip(keys, x), dir=w) for w, xs in ways.items() for x in xs]}, indent=1)); return 0
    lines = [note] if note else []
    for i in found: lines += (label(m, i)).split("\n")
    for way, title in (("back", "BACK: where the value comes from"), ("forward", "FORWARD: what it reaches")):
        room = max(10, (LINES - len(lines)) // (2 if way == "back" else 1)); lines += ["", title]; body = []
        named = collections.Counter()
        for step, src, rel, dst, grade, proof in ways[way]:
            other, pad = src if way == "back" else dst if rel in VALUE or src in found else src, "  " * step
            body.append(f"{pad}{step} [{grade}] {src} {rel} {dst}")
            if not named[other] and (other.startswith("field:vb:") or (m.node(other) or (0, 0))[1]): body += f"{pad}    {label(m, other)}".split("\n")
            body.append(f"{pad}    {proof[:230]}")
            named[other] += 1
        lines += body[:room] or ["  nothing"]
        if len(body) > room: lines.append(f"  and {len(ways[way]) - sum(1 for l in body[:room] if re.match(r' *\d \[', l))} more links; --json gives all")
    print("\n".join(lines))
    return 0
