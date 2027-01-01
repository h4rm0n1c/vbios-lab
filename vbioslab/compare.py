#!/usr/bin/env python3
"""What differs between two boards: decoded settings and the register writes of the startup scripts.

    vbios-lab compare FILE_A FILE_B [--json]

Settings come from the board profile, by path. A startup write counts as equal when register, kind of write, mask, data and
condition are equal; the order of writes is not compared. Scripts are never executed."""
import argparse, collections, json, sys
import initscript, profile

IDENTITY = {"path", "file", "sha256", "evidence", "image", "layers"}

def settings(a, b, path=""):
    """[(path, value in a, value in b)]; a missing value is None."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [row for k in dict.fromkeys([*a, *b]) if k not in IDENTITY for row in settings(a.get(k), b.get(k), path + "/" + str(k))]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [row for i, (x, y) in enumerate(zip(a, b)) for row in settings(x, y, "%s[%d]" % (path, i))]
    return [] if a == b else [(path, a, b)]

def _condition(r, table):
    """The condition of a write as text. `table`: the image's condition table, because an id has its own meaning in each image."""
    def text(c):
        row = table.get(c["condition_id"])
        test = c.get("test") or ("[0x%06x] & 0x%x == 0x%x" % row if row else "condition %d" % c["condition_id"])
        return ("not (%s)" % test) if c["negated"] else test
    gates = {text(c) for c in r["in_script_conditions"]}
    if r["conditional"] and not gates: gates = {"a condition of another kind"}
    ways = {" and ".join(sorted({text(c) for step in way for c in step["conditions"]})) for way in r["call_path_conditions"]}
    if ways and "" not in ways:               # one call without a condition is enough to run the script
        gates.add(" or ".join("(%s)" % w for w in sorted(ways)) if len(ways) > 1 else ways.pop())
    return " and ".join(sorted("(%s)" % g if " or " in g else g for g in gates))

def writes(path):
    out = initscript.registers(path)
    table = {r["condition_id"]: (r["register"], r["mask"], r["data"]) for r in out["records"] if r["kind"] == "condition_table"}
    return out["complete"], collections.Counter(
        (r["register"], r["role"], r["mask"], json.dumps(r["data"]), _condition(r, table)) for r in out["records"]
        if "write" in r["role"] or r["role"] in ("copy", "add", "NV_COPY"))

def compare(a, b):
    (done_a, wa), (done_b, wb) = writes(a), writes(b)
    row = lambda k, n: {"register": "0x%06x" % k[0], "role": k[1], "mask": k[2], "data": json.loads(k[3]), "condition": k[4] or None, "count": n}
    side = lambda x, y: [row(k, n) for k, n in sorted((x - y).items(), key=lambda i: (i[0][0], i[0][1], str(i[0][2:])))]
    return {"a": a, "b": b, "settings": [{"path": p, "a": x, "b": y} for p, x, y in settings(profile.build(a), profile.build(b))],
            "startup_writes": {"scripts_complete": [done_a, done_b], "equal": sum((wa & wb).values()),
                               "only_a": side(wa, wb), "only_b": side(wb, wa)}}

def main(argv):
    parser = argparse.ArgumentParser(prog="vbios-lab compare", description=__doc__.split("\n")[0])
    parser.add_argument("a"); parser.add_argument("b"); parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    r = compare(args.a, args.b)
    if args.json:
        json.dump(r, sys.stdout, indent=1); print(); return 0
    short = lambda v: (lambda s: s if len(s) < 120 else s[:117] + "...")(json.dumps(v))
    hexed = lambda v: "0x%x" % v if isinstance(v, int) else "-" if v is None else "[" + " ".join(map(hexed, v)) + "]"
    print("Settings that differ: %d" % len(r["settings"]))
    for s in r["settings"]: print("  %s: %s -> %s" % (s["path"], short(s["a"]), short(s["b"])))
    w = r["startup_writes"]
    print("Startup writes: %d equal, %d only in A, %d only in B%s" % (w["equal"], len(w["only_a"]), len(w["only_b"]),
          "" if all(w["scripts_complete"]) else " (a script is not complete)"))
    for mark, rows in (("A", w["only_a"]), ("B", w["only_b"])):
        for x in rows:
            print("  %s %s %s mask %s data %s%s%s" % (mark, x["register"], x["role"], hexed(x["mask"]), hexed(x["data"]),
                  " x%d" % x["count"] if x["count"] > 1 else "", " if " + x["condition"] if x["condition"] else ""))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
