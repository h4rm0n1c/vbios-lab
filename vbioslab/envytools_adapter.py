#!/usr/bin/env python3
"""Board-structure observations taken from envytools nvbios text output (layer: "envytools says").

    vbios-lab envytools INVENTORY.json ENVYTOOLS_OUT_DIR OUT.tsv

The text of an image is ENVYTOOLS_OUT_DIR/<full SHA-256 of the file>.txt (a prefix of the hash is never used:
two files must not share a reference). Make it from the PCI image, not from a prefixed file:
`nvbios IMAGE > DIR/<sha256 of the FILE>.txt`, where IMAGE is the file without its first prefix_bytes bytes.
A text whose "BIOS size ... [orig: N]" line gives the length of the prefixed file is in file coordinates;
its DCB and 'P' readings are then not usable and the row says so (envytools_frame = file).
One row per image: DCB outputs (type list), connectors, I2C ports, GPIO tags, external devices, init-script
count and the set of init-script register targets (hash and size).
"""
import csv, hashlib, os, re, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpuslib import _records, unique
import identity

def frame(t, r):
    m = re.search(r"^BIOS size 0x[0-9a-f]+ \[orig: 0x([0-9a-f]+)\]", t, re.M)
    n = int(m.group(1), 16) if m else None
    if n is None: return "unknown"
    if n == r["size"] - r["prefix_bytes"]: return "image"
    if n == r["size"]: return "file"
    return "other"

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print(__doc__); return 2
    inv, d, out = argv
    rows = []
    for r in unique(_records(inv)):
        p = f"{d}/{r['sha256']}.txt"
        if not os.path.exists(p): continue
        with open(p, errors="replace") as stream:
            t = stream.read()
        fr = frame(t, r)
        usable = fr != "file" or not r["prefix_bytes"]
        dcb = re.findall(r"^DCB \d+: type \d+ \[(\w+)\]", t, re.M)
        gpio = sorted(set(re.findall(r"^GPIO \d+: line \d+ tag 0x[0-9a-f]+ \[(\w+)\]", t, re.M)))
        i2c = re.findall(r"^I2C \d+: type 0x[0-9a-f]+ \[(\w+)\]", t, re.M)
        conn = re.findall(r"^CONN \d+: type 0x[0-9a-f]+ \[([^\]]+)\]", t, re.M)
        ext = re.findall(r"^EXTDEV \d+: type 0x[0-9a-f]+ \[([^\]]+)\]", t, re.M)
        regs = sorted(set(re.findall(r"R\[0x([0-9a-f]{6})\]", t)))
        m = re.search(r"Init script table at 0x[0-9a-f]+: (\d+) main scripts", t)
        v = re.search(r"DCB table at 0x[0-9a-f]+ version ([\d.]+)", t)
        rows.append({"sha256": r["sha256"], "family_inferred": r["inferred"]["family"],
                     "identity_conflict": bool(identity.conflict(r)), "device": r["device"],
                     "subsystem": r["subsystem_at_0x54"], "version": r["observed"].get("version_string"), "envytools_frame": fr,
                     "dcb_version": v.group(1) if v and usable else "", "dcb_outputs": "+".join(dcb) if usable else "",
                     "connectors": "+".join(conn) if usable else "", "i2c_ports": len(i2c) if usable else "",
                     "gpio_tags": "+".join(gpio) if usable else "", "extdev": "+".join(ext) if usable else "",
                     "init_main_scripts": m.group(1) if m else "", "init_reg_targets": len(regs),
                     "init_reg_set_sha256": hashlib.sha256(",".join(regs).encode()).hexdigest()})
    if not rows:
        sys.exit(f"error: no nvbios output found in {d} for any image of {inv} (expected files named <full SHA-256>.txt)")
    with open(out, "w", newline="") as stream:
        w = csv.DictWriter(stream, list(rows[0]), delimiter="\t", lineterminator="\n"); w.writeheader(); w.writerows(rows)
    gm = [x for x in rows if x["family_inferred"] == "GM107"]
    for k in ("dcb_outputs", "connectors", "gpio_tags", "extdev", "i2c_ports", "init_reg_set_sha256", "init_reg_targets"):
        c = collections.Counter(x[k] for x in gm)
        print(f"{k}: {len(c)} distinct on {len(gm)} GM107 images; most common: {[(str(a)[:70], n) for a, n in c.most_common(3)]}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
