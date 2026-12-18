#!/usr/bin/env python3
"""Population tables from an inventory JSON (schema vbios-lab/inventory/2).

    vbios-lab population INVENTORY.json OUTDIR [--include-identity-conflicts] [--no-figure]
    vbios-lab population INVENTORY.json --out DIR [--manifest TSV ...] [--study 1|2|3|4|5|all] [--include-identity-conflicts] [--no-figure]

With --out, the command runs the five population studies of nvdriver #1530 to #1534 instead (popstudies.py).
`--include-identity-conflicts` applies to both forms; the studies retain their separate relabelled-file exclusion.

Writes, one image per SHA-256 (copies of one file count once):
  roms.tsv           one row per image
  tables.tsv         one row per image and BIT 'P' pointer: known extent and upper-bound extent hashes
  decoded.tsv        one row per image: selected decoded values (views.summary)
  distributions.tsv  per inferred family and decoded field: each value and how many images have it
  variants.png       distinct contents per 'P' table across the GM107 images (needs matplotlib)
Output is sorted and does not depend on the order of the inventory.
Identity-conflict images are excluded unless `--include-identity-conflicts` is given. The per-image output writes
`summary.json` with indexed, counted, excluded and included totals.
"""
import collections, csv, hashlib, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpuslib import NAMES, window, _records, unique
from views import summary
import identity

def tsv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(header); w.writerows(rows)

def cell(v):
    return "" if v is None else str(v)

def select_records(records, include_identity_conflicts=False):
    if include_identity_conflicts:
        return list(records), 0, sum(bool(identity.conflict(r)) for r in records)
    included, excluded = identity.partition(records)
    return included, len(excluded), 0

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--out" in argv:
        import popstudies
        return popstudies.main(argv)
    if len(argv) < 2:
        print(__doc__); return 2
    include_conflicts = "--include-identity-conflicts" in argv
    inv, out = argv[0], argv[1]; os.makedirs(out, exist_ok=True)
    all_records = unique(_records(inv))
    R, excluded, included_conflicts = select_records(all_records, include_conflicts)
    tsv(f"{out}/roms.tsv", ["sha256", "file", "family_inferred", "device", "subsystem", "subsystem_at_0x54", "version", "size", "file_kind", "identity_conflict",
                            "prefix_bytes", "chain", "chain_complete", "chain_end_rel", "first_image_sha256"],
        [[r["sha256"], os.path.basename(r["path"]), r["inferred"]["family"], r["device"], cell((r.get("subsystem") or {}).get("value")), r["subsystem_at_0x54"],
          cell(r["observed"].get("version_string")), r["size"], r["file_kind"], bool(identity.conflict(r)), r["prefix_bytes"],
          "+".join(f"{c['type']}:{c['len']}" for c in r["chain"]), int(r["chain_complete"]), cell(r["chain_end_rel"]),
          r["images"][0]["sha256"]] for r in R])
    rows, trows = [], []
    for r in R:
        for off, t in sorted(r["observed"].get("P", {}).get("tables", {}).items()):
            win = window(r, off); h = hashlib.sha256(win).hexdigest()
            rows.append((r["inferred"]["family"], off, h))
            trows.append([r["sha256"], r["inferred"]["family"], r["device"], off, NAMES.get(off, ""), hex(t["ptr"]), hex(t["rel"]),
                          t["head"], t.get("bytes", ""), t.get("sha256", ""), len(win), h])
    tsv(f"{out}/tables.tsv", ["sha256", "family_inferred", "device", "p_offset", "name_public", "ptr", "rel", "head",
                              "sized_bytes", "sized_sha256", "extent_bytes", "extent_sha256"], trows)
    S = [(r["sha256"], summary(r)) for r in R]
    keys = list(S[0][1]) if S else []
    tsv(f"{out}/decoded.tsv", ["sha256"] + keys, [[h] + [cell(s[k]) for k in keys] for h, s in S])
    dist = collections.Counter((s["family_inferred"], k, cell(s[k])) for _, s in S for k in keys
                               if k not in ("family_inferred", "generation_inferred", "device", "subsystem"))
    fam_n = collections.Counter(s["family_inferred"] for _, s in S)
    tsv(f"{out}/distributions.tsv", ["family_inferred", "images_in_family", "field", "value", "images"],
        [[f, fam_n[f], k, v, n] for (f, k, v), n in sorted(dist.items(), key=lambda x: (x[0][0], x[0][1], -x[1], x[0][2]))])
    import json
    with open(f"{out}/summary.json", "w") as stream:
        json.dump({"indexed_images": len(all_records), "images_counted": len(R),
                   "identity_conflicts_excluded": excluded, "identity_conflicts_included": included_conflicts,
                   "include_identity_conflicts": include_conflicts}, stream, indent=2)
        stream.write("\n")
    print(len(R), "images;", ", ".join(f"{f} {n}" for f, n in sorted(fam_n.items())),
          f"; excluded {excluded} identity conflicts" if excluded else
          f"; included {included_conflicts} identity conflicts by explicit option" if included_conflicts else "")
    if "--no-figure" not in argv:
        figure(rows, R, out)
    return 0

def figure(rows, R, out):
    gm = [x for x in rows if x[0] == "GM107"]; n_gm = sum(r["inferred"]["family"] == "GM107" for r in R)
    count = collections.defaultdict(set)
    for _, off, h in gm: count[off].add(h)
    if not count:
        return
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    offs = sorted(count); vals = [len(count[o]) for o in offs]
    fig, ax = plt.subplots(figsize=(10, 0.3 * len(offs) + 2.2), facecolor="#fcfcfb"); ax.set_facecolor("#fcfcfb")
    ax.barh(range(len(offs)), vals, color="#2a78d6", height=0.6)
    ax.set_yticks(range(len(offs))); ax.set_yticklabels([f"{NAMES.get(o, '')}  P+{o}".strip() for o in offs], fontsize=8.5); ax.invert_yaxis()
    for i, v in enumerate(vals): ax.text(v + 0.3, i, str(v), va="center", fontsize=8.5, color="#0b0b0b")
    for s in ("top", "right", "left"): ax.spines[s].set_visible(False)
    ax.tick_params(left=False, colors="#52514e"); ax.xaxis.grid(True, color="#e3e2de"); ax.set_axisbelow(True)
    ax.set_xlabel(f"distinct byte contents among {n_gm} GM107 images (pointer to the next referenced structure)", fontsize=9, color="#52514e")
    fig.suptitle(f"How many distinct contents each BIT 'P' table has across {n_gm} GM107 images", x=0.02, ha="left", fontsize=13, weight="bold")
    fig.text(0.02, 0.01, "Table names are the ones envytools prints (public layout). A count is of raw bytes: it does not say that the difference has a meaning.", fontsize=7.5, color="#52514e")
    fig.tight_layout(rect=(0, 0.03, 1, 0.95)); fig.savefig(f"{out}/variants.png", dpi=170, facecolor="#fcfcfb")

if __name__ == "__main__":
    sys.exit(main())
