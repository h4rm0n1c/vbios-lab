#!/usr/bin/env python3
"""Coverage of an inventory: counts by generation, chip, board, table version and source; duplicates.

    vbios-lab coverage INVENTORY.json [--manifest TSV ...] [--out DIR]

Counts are of distinct files (full SHA-256) and of distinct legacy images (SHA-256 of the first image of the
chain when its code type is 0; a file that starts with an EFI or continuation image has none). A board is (PCI device, subsystem); the subsystem is the record's version-aware `subsystem` value.
Sources come from acquisition manifests (TSV with path and sha256 columns, see corpuslib.load_manifests): a
file's source is the source of the manifest rows that name its path or its SHA-256 ("none" without one).
With --out, the tables are also written as TSV (coverage.tsv, duplicates.tsv). Output is sorted.

Duplicates: "duplicate" = several paths with one file SHA-256; "wrapper variant" = several distinct files with
one first-image SHA-256 (IFR, prefix, padding, EFI or other images differ).
"""
import collections, csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpuslib import _records, load_manifests
import identity

SHOW = 20
STRUCTS = ("clock_domains", "pstate", "virtual_pstate", "voltage_map", "thermal", "power_policy", "perf_test_spec",
           "factory_oc", "voltage", "voltage_device", "voltage_rail", "power_sensors", "boost", "cstep", "display",
           "thermal_cooler", "clock_programming", "fll_table", "voltage_sensors", "frequency_controllers", "lpwr_index", "lpwr_pcie", "lpwr_pcie_host",
           "lpwr_graphics", "lpwr_memory", "lpwr_gc6", "memory",
           "gpio", "thermal_device", "thermal_channel", "thermal_adjustment", "thermal_policy", "thermal_monitor",
           "voltage_policy", "power_topology", "power_leakage", "init_scripts", "pstate_memory_clock", "fan_cooler",
           "fan_policy", "fan_test", "didt", "noise_aware_pll", "virtual_straps", "dp_info", "power_sensing")

def first_image(r):
    """SHA-256 of the legacy image (the first image of the chain when its code type is 0), else None: a file whose
    chain starts with another code type (an EFI or continuation image carved alone) has no legacy image."""
    im = r["images"][0] if r.get("images") else None
    return im["sha256"] if im and im.get("code_type") == 0 else None

def sources_of(R, manifests):
    rows, refused = load_manifests(manifests)
    by_path, by_sha = collections.defaultdict(set), collections.defaultdict(set)
    for row in rows:
        if row["abs_path"]: by_path[row["abs_path"]].add(row["source"])
        if row["sha256"]: by_sha[row["sha256"]].add(row["source"])
    out = {}
    for r in R:
        s = by_path.get(os.path.normpath(os.path.abspath(r["path"])), set()) | by_sha.get(r["sha256"], set())
        out.setdefault(r["sha256"], set()).update(s)
    return out, refused

def duplicates(R):
    """(file duplicates {sha: [paths]}, wrapper variants {first-image sha: [file shas]}) of NVIDIA records."""
    paths, fam = collections.defaultdict(set), collections.defaultdict(set)
    for r in R:
        if r.get("nvidia"):
            paths[r["sha256"]].add(r["path"])
            if first_image(r): fam[first_image(r)].add(r["sha256"])
    return ({k: sorted(v) for k, v in paths.items() if len(v) > 1}, {k: sorted(v) for k, v in fam.items() if len(v) > 1})

def tables(R, src):
    """[(dimension, key, files, legacy images)] sorted."""
    nv = {}
    for r in R:
        if r.get("nvidia"): nv.setdefault(r["sha256"], r)
    rows = collections.defaultdict(lambda: [set(), set()])
    def add(dim, key, r):
        rows[(dim, key)][0].add(r["sha256"])
        if first_image(r): rows[(dim, key)][1].add(first_image(r))
    for r in nv.values():
        inf = r.get("inferred", {})
        gen, chip = inf.get("generation") or "unknown", inf.get("family") or "unknown"
        add("total", "all", r)
        add("generation", gen, r)
        add("chip", f"{gen}/{chip}", r)
        add("board", f"{r.get('device')} {(r.get('subsystem') or {}).get('value') or 'subsystem-unknown'}", r)
        d = r.get("decoded", {})
        for name in STRUCTS:
            s = d.get(name)
            if not s or s.get("status") == "absent": continue
            v = s.get("version")
            add("table", f"{gen}/{name} {'0x%02x' % v if isinstance(v, int) else '-'} {s.get('status')}", r)
        for s in sorted(src.get(r["sha256"], ())) or ["none"]:
            add("source", s, r)
    return [(dim, key, len(f), len(l)) for (dim, key), (f, l) in
            sorted(rows.items(), key=lambda kv: (kv[0][0] != "total", kv[0][0], kv[0][1]))]

def distinct(records):
    """One record per file SHA-256, so a file with several paths counts once."""
    seen, out = set(), []
    for r in records:
        if r["sha256"] not in seen:
            seen.add(r["sha256"]); out.append(r)
    return out

def select_records(records, include_identity_conflicts=False):
    """Return records for aggregation and the number of distinct conflicting files excluded/included."""
    R = [r for r in records if r.get("nvidia")]
    ordinary, conflicts = identity.partition(R)
    n = len(distinct(conflicts))
    return (R if include_identity_conflicts else ordinary,
            0 if include_identity_conflicts else n,
            n if include_identity_conflicts else 0)

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    pos, man, out, include_conflicts, it = [], [], None, False, iter(argv)
    for a in it:
        if a == "--manifest": man.append(next(it, None))
        elif a == "--out": out = next(it, None)
        elif a == "--include-identity-conflicts": include_conflicts = True
        else: pos.append(a)
    if len(pos) != 1 or None in man or (out is None and "--out" in argv):
        print(__doc__); return 2
    all_records = _records(pos[0])
    R, excluded, included = select_records(all_records, include_conflicts)
    src, refused = sources_of(R, man) if man else ({}, [])
    T = tables(R, src)
    for m, why in refused:
        print(f"manifest refused: {m}: {why}")
    if excluded:
        print(f"identity conflicts: excluded {excluded}; rerun with --include-identity-conflicts to include them")
    elif included:
        print(f"identity conflicts: included {included} by --include-identity-conflicts")
    width = max([len(k) for d, k, _, _ in T if d != "board"] + [24])
    dim = None
    boards = sorted(((f, l, k) for d, k, f, l in T if d == "board"), key=lambda x: (-x[0], x[2]))
    for d, k, f, l in T:
        if d == "board":
            if dim != "board":
                print(f"\nboard: {len(boards)} (device, subsystem) pairs; the {min(SHOW, len(boards))} with most files"
                      + (" (all in coverage.tsv)" if out else " (all with --out)")); dim = "board"
                for bf, bl, bk in boards[:SHOW]:
                    print(f"  {bk:<{width}} {bf:5d} {bl:6d}")
            continue
        if d != dim:
            print(f"\n{d}" + " " * max(1, width - len(d) + 2) + "files  legacy images"); dim = d
        print(f"  {k:<{width}} {f:5d} {l:6d}")
    dup, wrap = duplicates(R)
    print(f"\nduplicates: {len(dup)} file SHA-256 values with more than one path ({sum(len(v) for v in dup.values())} paths); "
          f"wrapper variants: {len(wrap)} first images in more than one file ({sum(len(v) for v in wrap.values())} files)")
    if out:
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "coverage.tsv"), "w", newline="") as stream:
            w = csv.writer(stream, delimiter="\t", lineterminator="\n")
            w.writerow(["dimension", "key", "files", "legacy_images"]); w.writerows(T)
            if excluded:
                w.writerow(["identity_conflicts", "excluded_by_default", excluded,
                            sum(bool((r.get("images") or [{}])[0].get("code_type") == 0) for r in distinct(identity.partition([x for x in all_records if x.get("nvidia")])[1]))])
            elif included:
                w.writerow(["identity_conflicts", "included_explicitly", included,
                            sum(bool((r.get("images") or [{}])[0].get("code_type") == 0) for r in distinct(identity.partition([x for x in all_records if x.get("nvidia")])[1]))])
        with open(os.path.join(out, "duplicates.tsv"), "w", newline="") as stream:
            w = csv.writer(stream, delimiter="\t", lineterminator="\n")
            w.writerow(["kind", "sha256", "member"])
            w.writerows(["duplicate", k, p] for k, v in sorted(dup.items()) for p in v)
            w.writerows(["wrapper-variant", k, s] for k, v in sorted(wrap.items()) for s in v)
    return 0

if __name__ == "__main__":
    sys.exit(main())
