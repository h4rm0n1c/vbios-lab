#!/usr/bin/env python3
"""Provenance consistency of an inventory against its acquisition manifests.

    vbios-lab provenance INVENTORY.json --manifest TSV [--manifest TSV ...] [--all]

Reports (each a count, then up to 20 examples; --all lists every one):
  no-provenance     NVIDIA files of the inventory that no manifest row names, by path or by SHA-256
  missing           manifest rows whose file does not exist
  failed-rows       manifest rows whose status says the acquisition failed (no file expected)
  sha256-mismatch   manifest rows whose file exists but whose content has another SHA-256
  bios-version      listed BIOS version (listed_bios_version) differs from the BIT 'B' version of the image;
                    a listed value that is not of the form XX.XX.XX.XX.XX (an OEM system BIOS version) is
                    counted apart as bios-version-not-comparable
  chip              the manifest's chip column, or the chip named in its listed model, differs from the
                    catalogue chip of the image's PCI device id
A listed model is compared only when it names a chip (GM107, GP104, ...); model names are not matched against
product names. Manifests are TSV files with path and sha256 columns (corpuslib.load_manifests).
"""
import hashlib, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpuslib import _records, load_manifests
from views import summary
import identity

VBIOS_VERSION = re.compile(r"^[0-9A-F]{2}(\.[0-9A-F]{2}){4}$")
CHIP = re.compile(r"\b(G[KMPV]\d{3}|TU\d{3})")

def file_sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

def check(R, rows):
    out = {k: [] for k in ("identity-conflict", "no-provenance", "missing", "failed-rows", "sha256-mismatch", "bios-version",
                           "bios-version-not-comparable", "chip")}
    by_path = {os.path.normpath(os.path.abspath(r["path"])): r for r in R}
    by_sha, paths = {}, {}
    for r in R:
        if r.get("nvidia"):
            by_sha.setdefault(r["sha256"], r); paths.setdefault(r["sha256"], []).append(r["path"])
            conflict = identity.conflict(r)
            if conflict:
                out["identity-conflict"].append(
                    f"{r['sha256']}  claimed {conflict['claimed_generation']}/{conflict['claimed_family']}; "
                    f"structure {conflict['structural_generation']} ({r['path']})")
    named_paths = {row["abs_path"] for row in rows if row["abs_path"]}
    named_shas = {row["sha256"] for row in rows if row["sha256"]}
    seen = set()
    for r in R:
        if r.get("nvidia") and r["sha256"] not in seen:
            seen.add(r["sha256"])
            if r["sha256"] not in named_shas and not any(os.path.normpath(os.path.abspath(p)) in named_paths for p in paths[r["sha256"]]):
                out["no-provenance"].append(f"{r['sha256']}  {r['path']}")
    for row in rows:
        where = f"{row['manifest']}: {row.get('path')}"
        p = row["abs_path"]
        rec = by_path.get(p) if p else None
        if "fail" in (row.get("status") or "").lower():
            out["failed-rows"].append(where); continue
        if p:
            if not os.path.isfile(p):
                out["missing"].append(where); continue
            h = rec["sha256"] if rec and rec.get("sha256") else file_sha(p)
            if row["sha256"] and len(row["sha256"]) == 64 and h != row["sha256"]:
                out["sha256-mismatch"].append(f"{where}: listed {row['sha256'][:16]}, file {h[:16]}")
            rec = rec if rec and rec.get("nvidia") else by_sha.get(h)
        else:
            rec = by_sha.get(row["sha256"])
        if not rec:
            continue
        s = summary(rec)
        lv = (row.get("listed_bios_version") or "").strip().upper()
        if lv and lv != "-" and s["bios_version"]:
            if not VBIOS_VERSION.match(lv):
                out["bios-version-not-comparable"].append(f"{where}: listed {lv!r} is not a VBIOS version")
            elif lv != s["bios_version"].upper():
                out["bios-version"].append(f"{where}: listed {lv}, BIT 'B' {s['bios_version']}")
        listed = (row.get("chip") or "").strip()
        m = CHIP.search(listed) or CHIP.search(row.get("listed_model") or "")
        cat = s["family_inferred"]
        if m and cat and cat != "unknown" and m.group(1) != cat:
            out["chip"].append(f"{where}: listed {m.group(1)}, catalogue {cat} ({rec.get('device')})")
    return out

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    pos, man, it = [], [], iter(argv)
    for a in it:
        if a == "--manifest": man.append(next(it, None))
        elif a != "--all": pos.append(a)
    if len(pos) != 1 or not man or None in man:
        print(__doc__); return 2
    rows, refused = load_manifests(man)
    for m, why in refused:
        print(f"manifest refused: {m}: {why}")
    out = check(_records(pos[0]), rows)
    print(f"{len(rows)} manifest rows from {len(man) - len(refused)} manifests")
    for k, v in out.items():
        print(f"{k}: {len(v)}")
        for x in sorted(v)[:None if "--all" in argv else 20]:
            print(f"  {x}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
