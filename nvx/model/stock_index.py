"""Stock's driver, from the receiver index (classes of accesses and indirect calls, method slots, controls, registers, object graph) and the
disassembly index (values passed on and returned). The rows of a graph run are "E" (offline; the index says for which chips)."""
import bisect
import collections
import json
import re

from model import _stock as s

INSN = s.INSN
LAYERS = s.LAYERS
FIELDS = s.nvx_where.VBIOSLAB / "vbioslab/stock_fields.json"
GRAPH_CHIPS = "GM107,GP102"


def SOURCES():
    return [s.INDEX, INSN, FIELDS, s.HELPER, *s.table_files(LAYERS, "checked-objects.tsv", "second-read-objects.tsv")]


def facts(emit):
    db = s.sqlite(s.INDEX)
    ins = s.sqlite(INSN)
    have = {n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    names = dict(ins.execute("SELECT id, name FROM func WHERE name != ''"))
    functions = set(names.values())
    starts = dict(ins.execute("SELECT name, start FROM func WHERE name != ''"))

    def at_(func, at):
        return f"{func}+{at - starts[func]:#x}" if func in starts else f"{func} at {at:#x}"

    typed = {}                              # (function, parameter) -> class, where the index is sure
    guessed = set(db.execute("SELECT func, idx FROM guess")) if "guess" in have else set()
    for func, idx, c, sure in db.execute("SELECT func, idx, class, sure FROM param WHERE idx >= 0"):
        if sure and (func, idx) not in guessed and (c := s.cls(c)):
            typed[func, idx] = c
    guess_at = {a for a, in db.execute("SELECT at FROM guess_at")} if "guess_at" in have else set()
    params = collections.defaultdict(dict)           # the proven classes of each function's parameters: shown with the function
    for (func, idx), c in typed.items():
        params[func][f"p{idx}"] = c

    # object graph
    classes, reached_classes, structs = set(), set(), {}

    def of(c, grade, proof):
        """A field's structure, once for each (class, offset)."""
        classes.add(c)
        return s.obj(c)

    def place(c, off, grade, proof):
        f = s.field(c, off)
        was = structs.get(f)
        if was is None or was[0] == "I" and grade != "I":
            structs[f] = grade, proof, c
        classes.add(c)
        return f

    # accesses
    by_hand = {}                            # offset of an instruction from the start of the text -> (class, field)
    second = set()
    for path in s.table_files(LAYERS, "second-read-objects.tsv"):
        rows = [l.split("\t") for l in path.read_text().splitlines() if l and l[0] != "#"]
        second |= {r[0] for r in rows[1:] if r[1].lower() in ("agree", "confirmed")}
    for path in s.table_files(LAYERS, "checked-objects.tsv"):
        rows = [l.split("\t") for l in path.read_text().splitlines() if l and l[0] != "#"]
        for r in rows[1:]:
            row = dict(zip(rows[0], r))
            if row.get("confidence") != "not confirmed" and (row["at"] in second or "two blind readers agree" in row.get("evidence", "")):
                c = re.match(r"[A-Za-z_][\w>]*", row.get("class", ""))
                if c:
                    by_hand[row["at"]] = c[0], row.get("field", "")
    base_at = int(dict(ins.execute("SELECT key, value FROM meta")).get("image_base", '"0x0"').strip('"'), 16)
    hand = {int(a, 16) + base_at: v for a, v in by_hand.items()}

    links = {}                              # (function, rel, item, grade) -> [first site, count, chips]

    def use(func, rel, item, grade, at, chips=""):
        row = links.get((func, rel, item, grade))
        if row:
            row[1] += 1
        else:
            links[func, rel, item, grade] = [at, 1, chips]

    order = sorted((start, name) for name, start in starts.items())
    heads = [start for start, _name in order]
    for func, at, c, off, rw, base, sure in db.execute("SELECT func, at, class, off, rw, base, sure FROM access"):
        c = s.cls(c)
        if at in hand:
            h, label = hand[at]
            f = place(h, off, "D", f"checked-objects.tsv: {at_(func, at)}")
            use(func, "writes" if rw == "w" else "reads", f, "D", at)
            if label:
                emit.node(f, label.split(" (")[0], "D")
            continue
        proven = bool(c) and sure and at not in guess_at
        if c:
            grade = "D" if proven else "I"
            use(func, "writes" if rw == "w" else "reads", place(c, off, grade, at_(func, at)), grade, at)
    for at, c, off, rw, chips in db.execute("SELECT at, class, off, rw, chips FROM seen") if "seen" in have else ():
        if (i := bisect.bisect_right(heads, at) - 1) >= 0 and (c := s.cls(c)):
            func = order[i][1]                  # also an instruction that the static list of accesses lacks
            use(func, "writes" if rw == "w" else "reads", place(c, off, "E", f"graph run, {at_(func, at)}"), "E", at, ",".join(chips.split()))
            reached_classes.add(c)
    for (func, rel, item, grade), (at, n, chips) in links.items():
        proof = ("graph run, " if grade == "E" else "") + at_(func, at) + (f" and {n - 1} more" if n > 1 else "")
        emit.link(s.fn(func), rel, item, grade, proof, chips=chips)

    # method slots: the class definitions' own tables, and the rows of the index for the slots that a call uses
    slots = collections.defaultdict(set)    # (class, slot, function) -> chips
    called = set(db.execute("SELECT DISTINCT class, slot FROM icall WHERE class IS NOT NULL"))
    for c, slot, chip, func in ins.execute("SELECT class, slot, chip, func FROM hal"):
        slots[c, slot, func].add(chip)
    for c, slot, chip, func in db.execute("SELECT class, slot, chip, func FROM hal"):
        if (c, slot) in called:
            slots[c, slot, func].add(chip)
    targets_of, slot_of = collections.defaultdict(set), set()
    for (c, slot, func), chips in slots.items():
        item = f"slot:{c}+{slot:#x}"
        targets_of[c, slot].add(func)
        if func in functions:
            emit.link(s.fn(func), "fills", item, "D", f"method table of {c}, slot {slot:#x}", chips=",".join(sorted(chips)))
        if (c, slot) not in slot_of:
            slot_of.add((c, slot))
            emit.link(item, "slot_of", of(c, "D", item), "D", f"method table of {c}")

    # indirect calls
    ran_target = collections.defaultdict(list)
    for at, func, chips in db.execute("SELECT at, func, chips FROM target"):
        ran_target[at].append((func, ",".join(chips.split())))
    typed_call = {}
    for func, at, c, slot, base, sure in db.execute("SELECT func, at, class, slot, base, sure FROM icall"):
        item, table_ = f"icall:stock:{at:#x}", c if c and c.startswith("static:") and sure and at not in guess_at else None
        c = s.cls(c)
        proven = bool(c) and sure and at not in guess_at
        label = f"{c}+{slot:#x}" if c and slot is not None else None
        if proven:
            emit.node(item, label or f"slot of {c}", "D", listed=True, function=func)
        elif table_:
            emit.node(item, f"slot of the table {table_}", "D", listed=True, function=func)
        elif ran_target.get(at):
            emit.node(item, "a target ran", "E", listed=True, function=func)
        elif label:
            emit.node(item, label, "I", listed=True, function=func)
        else:
            emit.node(item, listed=True, function=func)
        emit.link(s.fn(func), "calls", item, "D", at_(func, at))
        for target, chips in ran_target.get(at, ()):
            emit.link(item, "calls", s.fn(target), "E", f"graph run, {at_(func, at)}", chips=chips)
        if c and slot is not None:
            grade = "D" if proven else "I"
            typed_call[at] = c, slot
            emit.link(item, "reads", f"slot:{c}+{slot:#x}", grade, at_(func, at))
            for target in targets_of.get((c, slot), ()):
                if target in functions:
                    emit.link(item, "may_call", s.fn(target), grade, f"{at_(func, at)}: slot {c}+{slot:#x}")

    # controls, static registers, names of registers
    for number, handler, name, own in db.execute("SELECT id, handler, name, owner FROM control"):
        item = s.ctrl(number)
        emit.node(item, name or None, "P" if name else None)
        if handler in functions:
            emit.link(item, "handles", s.fn(handler), "D", f"method table of {own}: {handler}")
        if c := s.cls(own):
            emit.link(item, "part_of", of(c, "D", item), "D", "method table")
    regrefs = {}
    for func, at, addr, rw in db.execute("SELECT func, at, addr, rw FROM regref"):
        regrefs.setdefault((func, rw, addr), at)
    for (func, rw, addr), at in regrefs.items():
        emit.link(s.fn(func), "writes" if rw == "write" else "reads", s.reg(addr), "D", at_(func, at))
    for addr, chip, name in db.execute("SELECT addr, chip, name FROM regname ORDER BY addr, chip"):
        emit.node(s.reg(addr), name, "P")

    # object graph
    pointers = set()
    # An index before round 37 has no chips column: its graphs were those of GRAPH_CHIPS.
    per_chip = "chips" in [row[1] for row in db.execute("PRAGMA table_info(member)")]
    found = collections.defaultdict(set)     # (class, offset, class there) -> chips
    for c, off, target, chips in db.execute(f"SELECT class, off, target, {'chips' if per_chip else 'NULL'} FROM member WHERE target NOT LIKE 'static:%'"):
        found[s.cls(c), off, s.cls(target)].update((chips or GRAPH_CHIPS.replace(",", " ")).replace(",", " ").split())
    for (c, off, target), chips in sorted(found.items(), key=str):
        if c and target:
            f = place(c, off, "E", "graph run")
            emit.link(f, "points_to", of(target, "E", f), "E", "graph run: the field holds such an object", chips=",".join(sorted(chips)))
            pointers.add((c, off))
            reached_classes.update((c, target))
    for off, target, chips in db.execute("SELECT off, class, chips FROM child"):
        f = place("OBJGPU", off, "D", "child table")
        emit.link(f, "points_to", of(target, "D", f), "D", f"child table of OBJGPU, offset {off:#x}", chips=chips)
        emit.node(f, f"the child {target}", "D")

    # names of fields, by the rules of nvx_layers: the checked list, OBJGPU's children (above), method slots
    for row in json.loads(FIELDS.read_text()):
        off = int(row["offset"], 16)
        f = place(row["object"], off, "D", "stock_fields.json")
        emit.node(f, row["name"], "D")
    hal_slots = set(db.execute("SELECT DISTINCT class, slot FROM hal"))
    for f, (grade, proof, c) in structs.items():
        if (c, int(f.rsplit("+", 1)[1], 16)) in hal_slots:
            emit.node(f, "method slot", "D")
        emit.node(f)
        emit.link(f, "part_of", s.obj(c), grade, proof)
    for c in classes:
        blind = c.startswith(("class_", "block_")) or ">" in c
        emit.node(s.obj(c), None if blind else c, None if blind else "D", **({"reached": True} if c in reached_classes else {}))
    for func, classes_ in params.items():
        if func in functions:
            emit.node(s.fn(func), params=classes_)
    ran = {f for f, in db.execute("SELECT func FROM ran")} if "ran" in have else set()
    for func in ran & functions:
        emit.node(s.fn(func), reached=True)
