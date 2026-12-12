#!/usr/bin/env python3
"""Board-structure observations taken from envytools nvbios text output (layer: "envytools says").

    vbios-lab envytools INVENTORY.json ENVYTOOLS_OUT_DIR OUT.tsv
One row per image: DCB outputs (type list), connectors, I2C ports, GPIO tags, external devices, init-script
count and the set of init-script register targets (hash and size). These are envytools' readings of the
public layout; they are compared between images, not checked against stock.
"""
import csv, hashlib, json, os, re, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpuslib import _records
inv, d, out = sys.argv[1:4]
R = [r for r in _records(inv) if r["nvidia"]]
rows = []
for r in R:
    p = f"{d}/{r['sha256'][:16]}.txt"
    if not os.path.exists(p): continue
    t = open(p, errors="replace").read()
    dcb = re.findall(r"^DCB \d+: type \d+ \[(\w+)\]", t, re.M)
    gpio = sorted(set(re.findall(r"^GPIO \d+: line \d+ tag 0x[0-9a-f]+ \[(\w+)\]", t, re.M)))
    i2c = re.findall(r"^I2C \d+: type 0x[0-9a-f]+ \[(\w+)\]", t, re.M)
    conn = re.findall(r"^CONN \d+: type 0x[0-9a-f]+ \[([^\]]+)\]", t, re.M)
    ext = re.findall(r"^EXTDEV \d+: type 0x[0-9a-f]+ \[([^\]]+)\]", t, re.M)
    regs = sorted(set(re.findall(r"R\[0x([0-9a-f]{6})\]", t)))
    m = re.search(r"Init script table at 0x[0-9a-f]+: (\d+) main scripts", t)
    v = re.search(r"DCB table at 0x[0-9a-f]+ version ([\d.]+)", t)
    rows.append({"sha256": r["sha256"], "family_inferred": r["inferred"]["family"], "device": r["device"],
                 "subsystem": r["subsystem_at_0x54"], "version": r["observed"].get("version_string"),
                 "dcb_version": v.group(1) if v else "", "dcb_outputs": "+".join(dcb), "connectors": "+".join(conn),
                 "i2c_ports": len(i2c), "gpio_tags": "+".join(gpio), "extdev": "+".join(ext),
                 "init_main_scripts": m.group(1) if m else "", "init_reg_targets": len(regs),
                 "init_reg_set_sha256": hashlib.sha256(",".join(regs).encode()).hexdigest()[:16]})
if not rows:
    sys.exit(f"error: no nvbios output found in {d} for any image of {inv} (expected files named <first 16 hex digits of the SHA-256>.txt)")
with open(out, "w", newline="") as stream:
    w = csv.DictWriter(stream, list(rows[0]), delimiter="\t"); w.writeheader(); w.writerows(rows)
gm = [x for x in rows if x["family_inferred"] == "GM107"]
for k in ("dcb_outputs", "connectors", "gpio_tags", "extdev", "i2c_ports", "init_reg_set_sha256", "init_reg_targets"):
    c = collections.Counter(x[k] for x in gm)
    print(f"{k}: {len(c)} distinct on {len(gm)} GM107 images; most common: {[(str(a)[:70], n) for a, n in c.most_common(3)]}")
