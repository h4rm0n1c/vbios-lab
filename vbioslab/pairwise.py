#!/usr/bin/env python3
"""Pairwise comparison of two images of an inventory: raw bytes per BIT 'P' table, then decoded fields.

    vbios-lab pairwise INVENTORY.json SHA_A SHA_B

SHA_A and SHA_B are full SHA-256 values, or prefixes that match exactly one image of the inventory.
Raw: for every BIT 'P' pointer, absent / identical / same length with the differing byte offsets / different
extent (bytes from the table to the next referenced structure). Decoded: for every decoded section (BIT
tokens, tables, DCB/CCB, InfoROM location) the fields whose values differ. Fields that are pointers or
offsets are counted apart, so that a moved table is not reported as a different value.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I drops the script directory
from corpuslib import NAMES, window, _records, select
from views import flatten, is_position
import identity

SHOW = 8

def raw(a, b):
    # An image without a BIT table (inventory record bit: null) has no 'P' tables at all: say so once, rather than
    # reporting every table "absent" as if the token had been read.
    for tag, r in (("A", a), ("B", b)):
        if not r.get("bit"):
            print(f"{tag} has no BIT table (inventory bit: null); no BIT 'P' tables to compare"); return
        if "P" not in r.get("observed", {}):
            print(f"{tag} has no BIT 'P' token; no BIT 'P' tables to compare"); return
    offs = sorted(set(a["observed"].get("P", {}).get("tables", {})) | set(b["observed"].get("P", {}).get("tables", {})))
    for off in offs:
        ta, tb = window(a, off), window(b, off)
        name = NAMES.get(off, "")
        if ta is None or tb is None:
            print(f"P+{off} {name}: absent in {'A' if ta is None else 'B'}"); continue
        if ta == tb: s = "identical"
        elif len(ta) == len(tb):
            diff = [i for i, (x, y) in enumerate(zip(ta, tb)) if x != y]
            s = f"{len(diff)} of {len(ta)} bytes differ (first offsets {diff[:8]})"
        else: s = f"different extent ({len(ta)} against {len(tb)} bytes)"
        print(f"P+{off} {name}: {s}")

def sections(r):
    d = r.get("decoded", {})
    out = {f"bit.{k}": v for k, v in sorted(d.get("bit", {}).items())}
    out.update({k: v for k, v in d.items() if k != "bit"})
    return out

def decoded(a, b):
    sa, sb = sections(a), sections(b)
    for name in sorted(set(sa) | set(sb)):
        x, y = sa.get(name), sb.get(name)
        if x is None or y is None:
            print(f"{name}: absent in {'A' if x is None else 'B'}"); continue
        fx, fy = flatten(x), flatten(y)
        keys = sorted(set(fx) | set(fy))
        changed = [k for k in keys if fx.get(k, "<absent>") != fy.get(k, "<absent>")]
        moved = [k for k in changed if is_position(k)]
        values = [k for k in changed if not is_position(k)]
        status = x.get("status") if x.get("status") == y.get("status") else f"{x.get('status')} | {y.get('status')}"
        if not changed:
            print(f"{name} ({status}): identical ({len(keys)} fields)"); continue
        print(f"{name} ({status}): {len(values)} of {len(keys)} fields differ"
              + (f"; {len(moved)} position fields differ" if moved else ""))
        for k in values[:SHOW]:
            print(f"    {k}: {fx.get(k, '<absent>')} | {fy.get(k, '<absent>')}")
        if len(values) > SHOW:
            print(f"    ... {len(values) - SHOW} more")

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print(__doc__); return 2
    R = [r for r in _records(argv[0]) if r.get("nvidia")]
    a, b = select(R, argv[1]), select(R, argv[2])
    for tag, r in (("A", a), ("B", b)):
        print(f"{tag} {r['sha256']}  {r['device']}  {(r.get('subsystem') or {}).get('value')}  {r['observed'].get('version_string')}  "
              f"{r['inferred']['family']} (inferred)")
        conflict = identity.conflict(r)
        print(f"  identity_conflict={str(bool(conflict)).lower()}" +
              (f"; older layout profile {conflict['structural_generation']}" if conflict else ""))
    if a["sha256"] == b["sha256"]:
        print("same image (same SHA-256)"); return 0
    print("-- raw (BIT 'P' tables, bytes to the next referenced structure)")
    raw(a, b)
    print("-- decoded fields")
    decoded(a, b)
    return 0

if __name__ == "__main__":
    sys.exit(main())
