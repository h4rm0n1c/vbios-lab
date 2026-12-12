#!/usr/bin/env python3
"""Population tables and one figure from an inventory JSON (see vbios_inventory.py).

    python3 -I population.py inventory-maxwell.json OUTDIR
Writes roms.tsv (one row per image), tables.tsv (one row per image and BIT 'P' pointer, with a hash of
the bytes from the pointer to the next referenced structure) and variants.png.
"""
import collections, csv, hashlib, json, os, sys
inv, out = sys.argv[1], sys.argv[2]; os.makedirs(out, exist_ok=True)
R = [r for r in _records(inv) if r["nvidia"]]
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I drops the script directory
from corpuslib import NAMES, window, _records
with open(f"{out}/roms.tsv", "w", newline="") as f:
    w = csv.writer(f, delimiter="\t")
    w.writerow(["sha256", "file", "family_inferred", "device", "subsystem", "version", "size", "prefix_bytes", "chain", "chain_complete", "first_image_sha256"])
    for r in R:
        w.writerow([r["sha256"], os.path.basename(r["path"]), r["inferred"]["family"], r["device"], r["subsystem_at_0x54"],
                    r["observed"].get("version_string"), r["size"], r["prefix_bytes"],
                    "+".join(f"{c['type']}:{c['len']}" for c in r["chain"]), int(r["chain_complete"]), r["images"][0]["sha256"]])
rows = []
with open(f"{out}/tables.tsv", "w", newline="") as f:
    w = csv.writer(f, delimiter="\t")
    w.writerow(["sha256", "family_inferred", "device", "p_offset", "name_public", "ptr", "head", "sized_bytes", "sized_sha256", "extent_bytes", "extent_sha256"])
    for r in R:
        for off, t in sorted(r["observed"]["P"]["tables"].items()):
            h = hashlib.sha256(window(r, off)).hexdigest()
            rows.append((r["inferred"]["family"], off, h))
            w.writerow([r["sha256"], r["inferred"]["family"], r["device"], off, NAMES.get(off, ""), hex(t["ptr"]), t["head"], t.get("bytes", ""), t.get("sha256", ""), len(window(r, off)), h])
gm = [x for x in rows if x[0] == "GM107"]; n_gm = sum(r["inferred"]["family"] == "GM107" for r in R)
count = collections.defaultdict(set)
for _, off, h in gm: count[off].add(h)
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
offs = sorted(count); vals = [len(count[o]) for o in offs]
fig, ax = plt.subplots(figsize=(10, 0.3 * len(offs) + 2.2), facecolor="#fcfcfb"); ax.set_facecolor("#fcfcfb")
ax.barh(range(len(offs)), vals, color="#2a78d6", height=0.6)
ax.set_yticks(range(len(offs))); ax.set_yticklabels([f"{NAMES.get(o, '')}  P+{o}".strip() for o in offs], fontsize=8.5); ax.invert_yaxis()
for i, v in enumerate(vals): ax.text(v + 0.3, i, str(v), va="center", fontsize=8.5, color="#0b0b0b")
for s in ("top", "right", "left"): ax.spines[s].set_visible(False)
ax.tick_params(left=False, colors="#52514e"); ax.xaxis.grid(True, color="#e3e2de"); ax.set_axisbelow(True)
ax.set_xlabel(f"distinct byte contents among {n_gm} GM107 images (pointer to the next referenced structure)", fontsize=9, color="#52514e")
fig.suptitle("How many distinct contents each BIT 'P' table has across 56 GM107 images", x=0.02, ha="left", fontsize=13, weight="bold")
fig.text(0.02, 0.01, "Table names are the ones envytools prints (public layout). A count is of raw bytes: it does not say that the difference has a meaning.", fontsize=7.5, color="#52514e")
fig.tight_layout(rect=(0, 0.03, 1, 0.95)); fig.savefig(f"{out}/variants.png", dpi=170, facecolor="#fcfcfb")
print(len(R), "images;", n_gm, "GM107;", {o: len(count[o]) for o in offs})
