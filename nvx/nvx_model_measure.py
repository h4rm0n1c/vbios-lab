"""`nvx-model measure`: the counting rules of model/FORMAT.md. Nothing here knows an image: what is special to one
comes from its importer as grades and attributes.

An item counts for an image if the image is in its id (fn, obj, field, icall), if a function, structure or call site of that image is
linked with it, or if an importer says so (attribute "images"). It does not count if it is marked "count": false (alignment, outside
functions), or if only inference says that it exists ("I" links only, no proven name, not reached, not in a complete list).
  total     counted items; ">=" unless the image lists the kind under "complete"
  reached   an importer says so (attribute "reached"), or a link of grade E or O touches it
  proven    it has a name of grade D, E, O or P
  inferred  not proven, and it has a name of grade I
  unknown   the rest; proven + inferred + unknown = total
The same thing in several images: an importer gives each copy the attribute "distinct" [group, class]; the row "group (distinct)" counts each class
once, reached or proven when one copy is.
A kind that the image lists under "not_counted" prints as that, and so does a kind with no item and no claim of completeness.

"""
import collections
import json
import time

COLUMNS = ("total", "reached", "proven", "inferred", "unknown")
KINDS = {"functions": ("fn",), "structures": ("obj",), "fields": ("field",), "registers": ("reg",), "tables": ("vb",), "interrupts": ("irq",),
         "commands": ("ctrl", "cmd"), "call sites": ("icall",)}
IN_ID = {"fn", "obj", "field", "icall", "dmem", "img"}
PROVEN = set("DEOP")


def image_of(item):
    kind, _, rest = item.partition(":")
    return rest.partition(":")[0] if kind in IN_ID else None


def merged(db):
    """{id: (kind, grades of its names, attributes)}: what all importers together say of each item. Lists add up, true wins,
    "count": false wins."""
    items = {}
    for id, kind, grade, attrs in db.execute("SELECT id, kind, grade, attrs FROM node ORDER BY id, importer"):
        row = items.get(id)
        if row is None:
            row = items[id] = [kind, set(), {}]
        if grade:
            row[1].add(grade)
        if attrs != "{}":
            have = row[2]
            for k, v in json.loads(attrs).items():
                old = have.get(k)
                if old is None:
                    have[k] = v
                elif isinstance(v, list) and isinstance(old, list):
                    have[k] = sorted(set(old) | set(v))
                elif isinstance(v, dict) and isinstance(old, dict):
                    have[k] = {**old, **v}
                elif k == "count":
                    have[k] = old and v
                else:
                    have[k] = old or v
    return items


def measure(db):
    """[(image, kind, {column: number} or None for not counted, total is a lower limit)]"""
    items = merged(db)
    seen, sure, linked = set(), set(), collections.defaultdict(set)
    for src, dst, grade in db.execute("SELECT src, dst, grade FROM link"):
        if grade != "I":
            sure.add(src), sure.add(dst)
            if grade in "EO":
                seen.add(src), seen.add(dst)
        for a, b in ((src, dst), (dst, src)):
            if b.partition(":")[0] not in IN_ID and (image := image_of(a)):
                linked[b].add(image)
    images = sorted({i for id in items if (i := image_of(id))})
    count = {(i, k): dict.fromkeys(COLUMNS, 0) for i in images for k in KINDS}
    once = collections.defaultdict(lambda: collections.defaultdict(lambda: [False, set()]))   # (group, kind) -> class -> reached, grades
    kind_of = {prefix: name for name, prefixes in KINDS.items() for prefix in prefixes}
    for id, (kind, grades, attrs) in items.items():
        name = kind_of.get(kind)
        if not name or attrs.get("count") is False or not (attrs.get("listed") or attrs.get("reached") or id in sure or grades & PROVEN):
            continue
        if "distinct" in attrs:
            row = once[attrs["distinct"][0] + " (distinct)", name][attrs["distinct"][1]]
            row[0] |= bool(attrs.get("reached") or id in seen)
            row[1] |= grades
        mine = {image_of(id)} if kind in IN_ID else linked.get(id, set()) | set(attrs.get("images", ()))
        for image in mine:
            row = count[image, name]
            row["total"] += 1
            row["reached"] += bool(attrs.get("reached") or id in seen)
            row["proven" if grades & PROVEN else "inferred" if "I" in grades else "unknown"] += 1
    out = []
    for image in images:
        claims = items.get(f"img:{image}", [None, None, {}])[2]
        for name in KINDS:
            row, complete = count[image, name], name in claims.get("complete", ())
            if name in claims.get("not_counted", {}) or not row["total"] and not complete:
                row = None
            out.append((image, name, row, not complete))
    for (group, name), classes in sorted(once.items()):
        proven = sum(bool(g & PROVEN) for _, g in classes.values())
        inferred = sum(not g & PROVEN and "I" in g for _, g in classes.values())
        out.append((group, name, {"total": len(classes), "reached": sum(r for r, _ in classes.values()), "proven": proven, "inferred": inferred,
                                  "unknown": len(classes) - proven - inferred}, True))
    return out


def table(rows):
    lines = [f"{'image':<24} {'kind':<12}" + "".join(f"{c:>11}" for c in COLUMNS)]
    for image, kind, row, lower in rows:
        cells = f"{'not counted':>11}" if row is None else f"{('>=' if lower else '') + format(row['total'], ','):>11}" + "".join(f"{row[c]:>11,}" for c in COLUMNS[1:])
        lines.append(f"{image:<24} {kind:<12}{cells}")
    return "\n".join(lines)


def save(rows, note):
    from nvx_model import HOME
    path = HOME / "history.tsv"
    fresh = not path.is_file()
    with path.open("a") as f:
        if fresh:
            f.write("when\tnote\timage\tkind\t" + "\t".join(COLUMNS) + "\n")
        now = time.strftime("%Y-%m-%d %H:%M")
        for image, kind, row, lower in rows:
            cells = ["not counted"] + [""] * 4 if row is None else [(">=" if lower else "") + str(row["total"])] + [str(row[c]) for c in COLUMNS[1:]]
            f.write("\t".join([now, note, image, kind, *cells]) + "\n")


def main(db, ns):
    rows = measure(db)
    print(table(rows))
    if ns.save:
        save(rows, ns.save)
    return 0
