"""What each function is for, and public or own names of registers and remote calls, from the tables of the layer loop. What counts as
proven is the rule of nvx_layers (Board.purposes); a proposal or a single reading is "I". A body that only leads to
functions of unknown purpose is decoded already and needs those (nvx_meaning.py's rule for confidence "body")."""
import re

from model import _stock as s

LAYERS = s.LAYERS
TABLES = ("meaning.tsv", "checked.tsv", "second-read.tsv", "records.tsv", "slot-names.tsv", "stock-names.tsv", "register-names.tsv")


def SOURCES():
    tools = s.HERE / "nvx_layers.py"
    return [s.INDEX, s.HELPER, tools, *s.table_files(LAYERS, *TABLES)]


def facts(emit):
    layers = s.layer_tools(LAYERS)
    board = layers.Board(s.INDEX, [])
    proven = board.purposes()
    matched = {r["function"]: (r["name"], r["grade"]) for t in ("slot-names.tsv", "stock-names.tsv") for r in layers.table(t) or []}
    records = {r["function"]: r for r in layers.table("records.tsv") or []}
    meaning = {}
    for r in layers.table("meaning.tsv") or []:
        old = meaning.get(r["function"])
        if not old or r["kind"] == "checked" or r["confidence"] == "high" and old["confidence"] != "high":
            meaning[r["function"]] = r
    handled = dict(board.db.execute("SELECT handler, name FROM control WHERE name IS NOT NULL AND name != ''"))
    for func in {*proven, *meaning, *matched}:
        if not func.startswith("_nv") and func not in matched and func not in meaning:
            continue
        row = meaning.get(func)
        if func in proven:
            if matched.get(func, ("", ""))[1] == "proven":
                name, grade = matched[func][0], "P"
            elif func in handled:
                name, grade = f"handles {handled[func]}", "P"
            elif row and row["confidence"] == "high" and int(row.get("readers", 2)) >= 2:
                name, grade = row["purpose"], "D"
            else:
                name, grade = f"{records[func]['role']} {records[func]['name']}" if func in records else proven[func], "D"
        else:
            name, grade = (matched[func][0], "I") if func in matched else (row["purpose"], "I") if row and row["purpose"] else (None, None)
        emit.node(s.fn(func), name, grade)
    for func, row in meaning.items():
        if func not in proven and row["confidence"] == "body" and (needs := [c for c in re.findall(r"(?:calls|then) (\w+)\(", row["purpose"]) if c not in proven]):
            emit.node(s.fn(func), needs=sorted({s.fn(c) for c in needs}))
    for func, r in records.items():
        if r["role"] == "rpc" and (m := re.match(r"(\w+) \((\d+)\)", r["name"])):
            cmd = f"cmd:rpc:0x00:0x{int(m[2]):02x}"
            emit.node(cmd, m[1], "P")
            emit.link(s.fn(func), "sends", cmd, "D", f"{func}: {r['evidence']}")
    for r in layers.table("register-names.tsv") or []:
        item = s.reg(int(r["register"], 16))
        public = r["source"].startswith(("envytools", "open-gpu", "nouveau", "nvgpu"))
        if r["checked"] == "yes":
            emit.node(item, r["name"], "P" if public else "D")
        elif r["checked"] == "block":
            emit.node(item, r["name"], "I")
