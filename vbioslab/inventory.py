#!/usr/bin/env python3
"""Structural inventory of NVIDIA VBIOS images (offline, read-only, standard library only).

    vbios-lab inventory OUT.json FILE_OR_DIR [...]

Layer 1 (observed): bytes found in the file: PCI ROM image chain, PCIR/NPDE fields, BIT header and
tokens, table first bytes and declared dimensions, hashes. Layer 2 (inferred, kept apart under
"inferred"): GPU family from the PCI device id, table names from the public layout.
Nothing here is a claim about what the 580 driver does.
"""
import hashlib, json, os, struct, sys

def u8(b, o):  return b[o] if 0 <= o < len(b) else None
def u16(b, o): return struct.unpack_from("<H", b, o)[0] if 0 <= o and o + 2 <= len(b) else None
def u32(b, o): return struct.unpack_from("<I", b, o)[0] if 0 <= o and o + 4 <= len(b) else None
def sha(b):    return hashlib.sha256(b).hexdigest()

FAMILIES = [  # (low, high, family) by PCI device id; public id lists; INFERRED
    (0x0090, 0x009f, "G70"), (0x0290, 0x029f, "G71"), (0x0400, 0x042f, "G84/G86"),
    (0x0600, 0x062f, "G92"), (0x0640, 0x065f, "G96"), (0x05e0, 0x05ff, "GT200"),
    (0x06c0, 0x06df, "GF100"), (0x0dc0, 0x0dff, "GF106/GF108"), (0x0e20, 0x0e3f, "GF104"),
    (0x1080, 0x109f, "GF110"), (0x1200, 0x121f, "GF114"), (0x1240, 0x125f, "GF116"),
    (0x0fc0, 0x0fff, "GK107"), (0x11c0, 0x11ff, "GK106"), (0x1180, 0x11bf, "GK104"),
    (0x1000, 0x103f, "GK110"), (0x1280, 0x12bf, "GK208"),
    (0x1340, 0x134f, "GM108"), (0x1380, 0x13bf, "GM107"), (0x13c0, 0x13ff, "GM204"),
    (0x1400, 0x143f, "GM206"), (0x1740, 0x179f, "GM108"), (0x17c0, 0x17ff, "GM200"),
    (0x1b00, 0x1bff, "GP102/GP104"), (0x1c00, 0x1cff, "GP106/GP107"), (0x1d00, 0x1dff, "GP108"),
    (0x15f0, 0x15ff, "GP100"), (0x1db0, 0x1dbf, "GV100"), (0x1e00, 0x1fff, "TU10x/TU11x"),
    (0x2180, 0x21ff, "TU116/TU117"), (0x2200, 0x25ff, "GA10x"), (0x2680, 0x28ff, "AD10x"),
]
P2_NAMES = {  # BIT 'P' version 2 data offset -> public-layout name; INFERRED
    0x00: "pstate", 0x04: "memory_clock/timing_map", 0x08: "memory_tweak", 0x0c: "voltage",
    0x10: "thermal", 0x14: "p_0x14", 0x20: "voltage_map", 0x24: "p_0x24", 0x28: "p_0x28",
    0x2c: "p_0x2c", 0x30: "boost/step", 0x34: "cstep/quantiser", 0x38: "virtual_pstate",
    0x3c: "p_0x3c", 0x40: "p_0x40", 0x44: "p_0x44", 0x48: "p_0x48", 0x4c: "p_0x4c",
    0x50: "thermal_policy", 0x54: "p_0x54", 0x58: "fan_cooler", 0x5c: "fan_mgmt",
    0x60: "p_0x60", 0x64: "p_0x64",
}

def images(b):
    """PCI ROM images found in the file: the chain from each 55AA+PCIR hit not inside an earlier one."""
    out, covered, o = [], 0, 0
    while True:
        o = b.find(b"\x55\xaa", o)
        if o < 0: break
        p = u16(b, o + 0x18)
        if o < covered or p is None or b[o + p:o + p + 4] != b"PCIR":
            o += 1; continue
        pc = o + p
        img = {"offset": o, "vendor": u16(b, pc + 4), "device": u16(b, pc + 6), "pcir_len": u16(b, pc + 10),
               "class": (u8(b, pc + 0xd), u8(b, pc + 0xe), u8(b, pc + 0xf)),
               "len_pcir": (u16(b, pc + 0x10) or 0) * 512, "code_type": u8(b, pc + 0x14),
               "last_pcir": bool((u8(b, pc + 0x15) or 0) & 0x80)}
        npde = pc + ((img["pcir_len"] or 0x18) + 15 & ~15)
        length = img["len_pcir"]
        if b[npde:npde + 4] == b"NPDE":
            img["npde"] = {"rev": u16(b, npde + 4), "len": u16(b, npde + 6),
                           "sublen": (u16(b, npde + 8) or 0) * 512, "last": bool((u8(b, npde + 10) or 0) & 0x80)}
            length = img["npde"]["sublen"] or length
        img["length"] = length
        img["complete"] = length > 0 and o + length <= len(b)
        body = b[o:o + length] if img["complete"] else b[o:]
        img["checksum_zero"] = (sum(body) & 0xff) == 0 if img["complete"] else None
        img["sha256"] = sha(body)
        out.append(img)
        covered = o + max(length, 512)
        o = covered if img["complete"] else o + 2
    return out

def bit(b, base):
    """BIT header and tokens of the image at `base` (pointers are relative to the first image)."""
    o = b.find(b"\xff\xb8BIT\x00", base)
    if o < 0: return None
    hs, ts, n = u8(b, o + 8), u8(b, o + 9), u8(b, o + 10)
    toks = []
    for i in range(n or 0):
        t = o + hs + i * ts
        if t + 6 > len(b): break
        toks.append({"id": chr(b[t]) if 32 <= b[t] < 127 else "0x%02x" % b[t], "version": b[t + 1],
                     "size": u16(b, t + 2), "ptr": u16(b, t + 4)})
    return {"offset": o, "header_size": hs, "token_size": ts, "tokens": toks}

def table_head(b, base, ptr):
    a = base + ptr
    if ptr in (0, None) or a + 4 > len(b): return None
    return {"ptr": ptr, "head": b[a:a + 8].hex(), "version": b[a]}

def sized(b, a, kind):
    """Bytes of a table when its header gives the size the public layout expects; else None."""
    try:
        if kind == "h1_e2_n3":       # version, header, entry, count
            n = b[a + 1] + b[a + 2] * b[a + 3]
        elif kind == "pstate40":     # version, header, base, clock entry, clock count, count
            n = b[a + 1] + (b[a + 2] + b[a + 3] * b[a + 4]) * b[a + 5]
        elif kind == "vpstate10":    # version, header, base, sub, subcount, count
            n = b[a + 1] + (b[a + 2] + b[a + 3] * b[a + 4]) * b[a + 5]
        else: return None
        return b[a:a + n] if 0 < n and a + n <= len(b) else None
    except IndexError:
        return None

def describe(path):
    with open(path, "rb") as stream:
        b = stream.read()
    rec = {"path": path, "size": len(b), "sha256": sha(b), "images": images(b)}
    nv = [i for i in rec["images"] if i["vendor"] == 0x10de]
    rec["nvidia"] = bool(nv)
    if not nv:
        return rec
    first = nv[0]; base = first["offset"]
    rec["prefix_bytes"] = base
    rec["device"] = "%04x:%04x" % (first["vendor"], first["device"])
    ssv, ssd = u16(b, base + 0x54), u16(b, base + 0x56)
    rec["subsystem_at_0x54"] = "%04x:%04x" % (ssv, ssd) if ssv is not None else None
    rec["chain"] = [{"type": i["code_type"], "len": i["length"], "complete": i["complete"], "last": i.get("npde", {}).get("last", i["last_pcir"])} for i in nv]
    rec["chain_complete"] = all(i["complete"] for i in nv) and rec["chain"][-1]["last"]
    rec["trailing_bytes"] = len(b) - (nv[-1]["offset"] + nv[-1]["length"]) if nv[-1]["complete"] else None
    B = bit(b, base); rec["bit"] = B
    obs = {}
    if B:
        tok = {t["id"]: t for t in B["tokens"]}
        if "i" in tok and tok["i"]["size"] >= 5:
            d = base + tok["i"]["ptr"]; v = b[d:d + 5]
            obs["bit_i_version"] = "%02X.%02X.%02X.%02X" % (v[3], v[2], v[1], v[0])
        if "P" in tok:
            p = tok["P"]; d = base + p["ptr"]; obs["P"] = {"version": p["version"], "size": p["size"], "tables": {}}
            for off in range(0, p["size"] - 3, 4):
                ptr = u32(b, d + off)
                h = table_head(b, base, ptr) if ptr and ptr < len(b) else None
                if h: obs["P"]["tables"]["0x%02x" % off] = h
            if p["version"] == 2:
                T = obs["P"]["tables"]
                def tb(off, kind):
                    h = T.get("0x%02x" % off)
                    return sized(b, base + h["ptr"], kind) if h else None
                for off, kind, name in ((0x00, "pstate40", "pstate"), (0x0c, "h1_e2_n3", "voltage"),
                                        (0x10, "h1_e2_n3", "thermal"), (0x20, "h1_e2_n3", "voltage_map"),
                                        (0x38, "vpstate10", "virtual_pstate")):
                    t = tb(off, kind)
                    if t is not None: T["0x%02x" % off].update({"bytes": len(t), "sha256": sha(t), "raw": t.hex() if len(t) <= 8192 else None})
        import re
        m = re.search(rb"[0-9A-F]{2}\.[0-9A-F]{2}\.[0-9A-F]{2}\.[0-9A-F]{2}\.[0-9A-F]{2}", b[base:base + 0x400])
        if m: obs["version_string"] = m.group().decode()
        obs["tokens"] = "".join("%s%d" % (t["id"] if len(t["id"]) == 1 else "?", t["version"]) + " " for t in B["tokens"]).strip()
    rec["observed"] = obs
    dev = first["device"]
    rec["inferred"] = {"family": next((f for lo, hi, f in FAMILIES if lo <= dev <= hi), "unknown")}
    return rec

SCHEMA = "vbios-lab/inventory/1"

def safe_describe(path):
    """describe(), but a file that cannot be read or parsed becomes a record with an "error" field."""
    try:
        return describe(path)
    except Exception as error:   # malformed input is an observation, not a crash
        return {"path": path, "nvidia": False, "images": [], "error": f"{type(error).__name__}: {error}"}

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2:
        print(__doc__); return 2
    out, paths = argv[0], []
    for a in argv[1:]:
        if os.path.isdir(a):
            for root, _, files in os.walk(a):
                paths += [os.path.join(root, f) for f in sorted(files)]
        else: paths.append(a)
    recs = [safe_describe(p) for p in sorted(paths) if os.path.getsize(p) <= 64 << 20]
    json.dump({"schema": SCHEMA, "tool": "vbios-lab 0.1.0rc1", "layers": {
        "observed": "bytes read from the file", "inferred": "names from the PCI id list and the public layout"},
        "records": recs}, open(out, "w"), indent=1)
    print(len(recs), "files;", sum(r["nvidia"] for r in recs), "with an NVIDIA PCI ROM image;",
          sum("error" in r for r in recs), "unreadable")
    return 0

if __name__ == "__main__":
    sys.exit(main())
