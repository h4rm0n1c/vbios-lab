#!/usr/bin/env python3
"""Pairwise comparison of two images of an inventory, table by table.

    python3 -I pairwise.py inventory.json SHA_PREFIX_A SHA_PREFIX_B

For every BIT 'P' pointer: raw status (absent / identical / same length with the differing byte offsets /
different length). For the three tables with a field model (voltage map and thermal by the stock-derived
rules of nvdriver #1374 and #1375; Virtual P-state by its header) a normalised comparison of fields is
printed as well, so that a moved table or different padding is not reported as a semantic difference.
"""
import json, sys
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I drops the script directory
from corpuslib import NAMES, window, _records

def sx(v):
    v &= 0x3fffff
    return v - 0x400000 if v & 0x200000 else v

def vmap(t):
    hs, es, n = t[1], t[2], t[3]
    out = {"header": t[:hs].hex(" ")}
    for i in range(n):
        e = t[hs + i * es:hs + (i + 1) * es]
        d = [int.from_bytes(e[2 + 4 * k:6 + 4 * k], "little") for k in range(8)]
        out[f"entry {i}"] = (e[0] & 0x1f, e[1], sx(d[0]), sx(d[1]), tuple(d[2:8]))
    return out

def thermal(t):
    hs, es, n = t[1], t[2], t[3]
    return {f"record {i}": (t[hs + i * es], t[hs + i * es + 1] | t[hs + i * es + 2] << 8) for i in range(n)} | {"header": t[:hs].hex(" ")}

def vpstate(t):
    hs, es, n = t[1], t[2] + t[3] * t[4], t[5]
    out = {"header": t[:hs].hex(" ")}
    for i in range(n):
        e = t[hs + i * es:hs + (i + 1) * es]
        if e[0] != 0xff: out[f"row {i}"] = (e[0], int.from_bytes(e[5:7], "little") & 0x3fff)
    return out

MODELS = {"0x20": vmap, "0x10": thermal, "0x38": vpstate}

def main():
    R = [r for r in _records(sys.argv[1]) if r["nvidia"]]
    a, b = (next(r for r in R if r["sha256"].startswith(p)) for p in sys.argv[2:4])
    for r in (a, b):
        print(f"{r['sha256'][:16]}  {r['device']}  {r['subsystem_at_0x54']}  {r['observed'].get('version_string')}  {r['inferred']['family']} (inferred)")
    offs = sorted(set(a["observed"]["P"]["tables"]) | set(b["observed"]["P"]["tables"]))
    for off in offs:
        ta, tb = window(a, off), window(b, off)
        name = NAMES.get(off, "")
        if ta is None or tb is None:
            print(f"P+{off} {name}: absent in {'A' if ta is None else 'B'}"); continue
        if ta == tb: raw = "identical"
        elif len(ta) == len(tb):
            diff = [i for i, (x, y) in enumerate(zip(ta, tb)) if x != y]
            raw = f"{len(diff)} of {len(ta)} bytes differ (first offsets {diff[:8]})"
        else: raw = f"different extent ({len(ta)} against {len(tb)} bytes)"
        print(f"P+{off} {name}: {raw}")
        if off in MODELS and ta != tb:
            try: fa, fb = MODELS[off](ta), MODELS[off](tb)
            except (IndexError, ValueError) as error:
                print(f"    field model failed: {error}"); continue
            keys = sorted(set(fa) | set(fb), key=lambda k: (k.split()[0], int(k.split()[1]) if " " in k else -1))
            changed = [k for k in keys if fa.get(k) != fb.get(k)]
            print(f"    fields: {len(changed)} of {len(keys)} differ")
            for k in changed[:6]: print(f"      {k}: {fa.get(k)} | {fb.get(k)}")

if __name__ == "__main__":
    main()
