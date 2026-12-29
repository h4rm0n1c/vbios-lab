"""check: do the results hold, and does the map fit an image."""
import collections
import json
import re
from pathlib import Path

from .common import Bad, database, read
from .layout import Map, bits, overlaps
from .links import Links
from .names import places_of


def image(raw, sizes=None):
    """The faults of the map on one image. `sizes`: size rules of a map.tsv that replace those of the layouts."""
    try: m = Map(raw, sizes)
    except Bad as e: return [str(e)]
    out = [f"{a[2]} {a[0]:#x}..{a[1]:#x} overlaps {b[2]} {b[0]:#x}..{b[1]:#x}" for a, b in overlaps(m)]
    for name, at in m.starts.items():
        if at is None: continue
        if m.version(name) is None: out.append(f"{name} at {at:#x}: version {raw[at]:#x} is not known"); continue
        size = m.size(name)
        if not size or size < 0 or at + size > len(raw): out.append(f"{name} at {at:#x}: size {size} does not fit the image")
    return out


def results(inputs, work):
    """(what is checked, faults) for the results of `map`."""
    the_map, rows, links = Map(inputs.rom), read(work / "dictionary.tsv"), read(work / "links.tsv")
    fields = {i: json.loads(a) for i, a in database(work / "model.sqlite").execute("select id,attrs from node where importer='vbios' and id like 'field:vb:%'")}
    yield "the map fits our own image", image(inputs.rom, rules_of(work))
    yield "each value in the dictionary is the ROM's", [r["name"][:60] for r in rows if r["width"] in ("1", "2", "4") and r["values_on_board"] and not value(the_map.rom, r)]
    parts = collections.Counter(tuple(x[k] for k in ("src", "rel", "dst")) for x in links)
    yield "no link is there twice, none is without evidence or grade", [k for k, n in parts.items() if n > 1] + [x["src"] for x in links if not x["proof"] or x["grade"] not in list("TDEI")]
    outside, wrong = [], []
    for x in links:
        f = x["src"] if x["src"].startswith("field:vb:") else x["dst"]
        at = re.search(r"ROM (?:byte )?0x([0-9a-f]+)", x["proof"])
        if not f.startswith("field:vb:") or not at or f not in fields and not x["rule"].startswith("R"): continue
        at = int(at[1], 16); a = fields.get(f)
        if not a or not any(s <= at < s + a["width"] for s in a["starts"]) or f.split(".")[0] != "field:vb:" + the_map.coordinate(at)[0].replace(" ", ""): outside.append(f"{f} {at:#x}")
        if x["rule"] == "R7" and (v := re.search(r"value (0x[0-9a-f]+)", x["proof"])) and not Links.from_rom(the_map.rom, at, int(v[1], 16)): wrong.append(f"{f} {v[1]}")
    yield "the byte in the evidence of a link is in the field of that link", outside
    yield "a value that an unnamed object holds can come from the ROM bytes", wrong
    feeds = collections.defaultdict(set)
    for x in links:
        if x["rel"] in ("affects", "decides"): feeds[re.sub(r"\.b[0-9a-f]+$", "", x["dst"])].add(x["src"])
    lost = []
    for x in links:
        if x["rule"] == "R3" and (m := re.match(r"R3: \S+ reads (\S+); value from (\S+) by (\S+)", x["proof"])) and not (feeds[m[1]] and m[2] in feeds[m[3]]): lost.append(x["src"] + " " + m[1])
        if x["rule"] == "R5" and x["rel"] != "part_of" and not feeds[x["src"]]: lost.append(x["src"])
    yield "a reader or a next field has a link from a VBIOS field before it", lost


def value(rom, r):
    b, w = bits(r["bits"]), int(r["width"]); have = {int(v, 16) for v in r["values_on_board"].split(",")}
    words = [rom.word(a, w) for a in places_of(r)]; mask = (1 << b[1] - b[0] + 1) - 1 if b else 0
    return {v >> b[0] & mask if b else v for v in words} == have or {q for v in words for q in v.to_bytes(w, "little")} == have or not b and all(any(v & h == h for v in words) for h in have)


def rules_of(work): return {(r["table_name"], r["version_value"]): r["size_rule"] for r in read(work / "map.tsv")}


def main(inputs, work, images):
    bad = 0
    if images:
        rules = rules_of(work)
        for p in images:
            faults = image(Path(p).read_bytes(), rules); bad += bool(faults)
            print(p, "FAIL" if faults else "PASS", "; ".join(faults[:5]), sep="\t")
    else:
        for what, faults in results(inputs, work):
            bad += bool(faults); print("FAIL" if faults else "PASS", what, f"{len(faults)}: {faults[:4]}" if faults else "", sep="\t")
    return int(bool(bad))
