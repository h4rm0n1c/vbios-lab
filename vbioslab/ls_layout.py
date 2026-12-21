"""Decoding and comparing NVIDIA LS firmware layout descriptors."""
import hashlib
import re
import struct

V1 = {"version": 1, "counts": 0x84, "rows": 0x8c, "imem": 0x84, "dmem": 0x88,
      "app_start": 0x60, "data_start": 0x7c}
V2 = {"version": 2, "counts": 0x88, "rows": 0x90, "imem": 0x88, "dmem": 0x8c,
      "app_start": 0x64, "data_start": 0x80}
LEGACY = {"version": 0, "counts": 0x84, "rows": 0x88, "imem": 0x84, "dmem": None,
          "app_start": 0x60, "data_start": 0x7c}


LAYOUTS = {"legacy": LEGACY, "v1": V1, "v2": V2}


# Linux-firmware split LS descriptors whose loader in nouveau is established, keyed by the
# descriptor's SHA-256.  Identical files are shipped for several chips, hence the path lists.
# Every entry is read from the nouveau tree [D]: the chip's sec2/pmu fwif selects the load
# function, and that function selects the nvfw descriptor parser.
KNOWN_SPLIT_DESCRIPTORS = {
    # nvidia/gm20b/pmu/desc.bin
    "70b0ea947d5b8d7457de99543bf140e6f077a7499ba1215f8bd2db1cb62ef92d": {
        "paths": ["nvidia/gm20b/pmu/desc.bin"],
        "layout": "legacy",
        "nouveau": "gm20b_pmu_load (nvkm/subdev/pmu/gm20b.c:251-253) -> nvkm_acr_lsfw_load_sig_image_desc "
                   "-> nvfw_ls_desc (nvkm/subdev/acr/lsfw.c:141-158; include/nvfw/ls.h:28-36)",
    },
    # nvidia/gp10b/pmu/desc.bin
    "5639024b4099d6e409cd0a497bbc0df405e0b797786a2262c737c1b3734f78f2": {
        "paths": ["nvidia/gp10b/pmu/desc.bin"],
        "layout": "legacy",
        "nouveau": "gm20b_pmu_load via gp10b_pmu_fwif (nvkm/subdev/pmu/gp10b.c:86; gm20b.c:251-253) "
                   "-> nvkm_acr_lsfw_load_sig_image_desc -> nvfw_ls_desc (nvkm/subdev/acr/lsfw.c:141-158)",
    },
    # gp102/gp104/gp106/gp107 desc-1.bin, nvidia/gp108/sec2/desc.bin
    "0d0ce7988281fc9115d3c6320e7b904d530719ddeacdd85ea29f744ba7b039ee": {
        "paths": ["nvidia/gp102/sec2/desc-1.bin", "nvidia/gp104/sec2/desc-1.bin",
                  "nvidia/gp106/sec2/desc-1.bin", "nvidia/gp107/sec2/desc-1.bin",
                  "nvidia/gp108/sec2/desc.bin"],
        "layout": "v1",
        "nouveau": "gp102_sec2_load (nvkm/engine/sec2/gp102.c:283-290) -> nvkm_acr_lsfw_load_sig_image_desc_v1 "
                   "-> nvfw_ls_desc_v1 (nvkm/subdev/acr/lsfw.c:160-178; include/nvfw/ls.h:40-49); gp108 sec2 "
                   "uses the same fwif (gp108.c:34; nvkm/engine/device/base.c:2273)",
    },
    # gp102/gp104/gp106/gp107 sec2/desc.bin
    "33116677910e9cc9ea047e420a40bd308dd6597503126feecd9827e056668a11": {
        "paths": ["nvidia/gp102/sec2/desc.bin", "nvidia/gp104/sec2/desc.bin",
                  "nvidia/gp106/sec2/desc.bin", "nvidia/gp107/sec2/desc.bin"],
        "layout": "v1",
        "nouveau": "gp102_sec2_load (nvkm/engine/sec2/gp102.c:283-290) -> nvkm_acr_lsfw_load_sig_image_desc_v1 "
                   "-> nvfw_ls_desc_v1 (nvkm/subdev/acr/lsfw.c:160-178)",
    },
    # nvidia/tu102/sec2/desc.bin, tu104, tu106
    "771ea959abb878cf7fc7fbf829822c9ebcd2575b49d8354fb043235a72f60566": {
        "paths": ["nvidia/tu102/sec2/desc.bin", "nvidia/tu104/sec2/desc.bin", "nvidia/tu106/sec2/desc.bin"],
        "layout": "v1",
        "nouveau": "gp102_sec2_load via tu102_sec2_fwif (nvkm/engine/sec2/tu102.c:75) "
                   "-> nvkm_acr_lsfw_load_sig_image_desc_v1 -> nvfw_ls_desc_v1 (nvkm/subdev/acr/lsfw.c:160-178)",
    },
    # nvidia/tu116/sec2/desc.bin, nvidia/tu117/sec2/desc.bin
    "3d9974e54031450f98a7361832b7282d7b7b9e6b76794fb3cdb34b87063f6b89": {
        "paths": ["nvidia/tu116/sec2/desc.bin", "nvidia/tu117/sec2/desc.bin"],
        "layout": "v1",
        "nouveau": "gp102_sec2_load via tu102_sec2_fwif (nvkm/engine/sec2/tu102.c:75) "
                   "-> nvkm_acr_lsfw_load_sig_image_desc_v1 -> nvfw_ls_desc_v1 (nvkm/subdev/acr/lsfw.c:160-178); "
                   "tu116/tu117 chipsets use tu102_sec2_new (nvkm/engine/device/base.c:2509,2474)",
    },
    # nvidia/gv100/sec2/desc.bin
    "e342eaf5673e41f5979d6062c89c8d36c7bec3b5be1af0c43f87ce575a8fec70": {
        "paths": ["nvidia/gv100/sec2/desc.bin"],
        "layout": "v1",
        "nouveau": "gp102_sec2_load via gp108_sec2_fwif (nvkm/engine/sec2/gp108.c:34) "
                   "-> nvkm_acr_lsfw_load_sig_image_desc_v1 -> nvfw_ls_desc_v1 (nvkm/subdev/acr/lsfw.c:160-178); "
                   "gv100 chipset uses gp108_sec2_new (nvkm/engine/device/base.c:2334)",
    },
}


def known_provenance(digest):
    """The independently verified entry for a descriptor SHA-256, or None."""
    return KNOWN_SPLIT_DESCRIPTORS.get(digest)


def _inspect(b, layout):
    """Return (spec, imem count, dmem count, rows) or raise the first structural contradiction."""
    spec = LAYOUTS[layout]
    if len(b) < spec["rows"]:
        raise ValueError(f"descriptor is too short for {layout}: {len(b)} bytes")
    n = struct.unpack_from("<I", b, spec["imem"])[0]
    nd = struct.unpack_from("<I", b, spec["dmem"])[0] if spec["dmem"] is not None else None
    if n > 4096 or (nd is not None and nd > 4096):
        raise ValueError("implausible overlay count")
    end = spec["rows"] + n * 8
    if end > len(b):
        raise ValueError(f"IMEM table exceeds descriptor: need {end}, have {len(b)}")
    if spec["version"] != 2 and n > 64:
        raise ValueError(f"{layout} has 64 fixed IMEM row slots, count is {n}")
    # Unused row slots are expected to be zero.  v1's last word is the compressed
    # field and legacy's final word is not part of its 64-row array, so neither is checked.
    if spec["version"] == 2:
        limit = len(b)
    elif spec["version"] == 1:
        limit = min(len(b) - 4, 0x28c)
    else:
        limit = min(len(b), 0x288)
    if end < limit and any(b[end:limit]):
        raise ValueError(f"unused IMEM row slots after {n} rows are not zero for {layout}")
    rows = [{"id": i, "start": start, "size": size, "end": start + size}
            for i, (start, size) in enumerate(struct.iter_unpack("<II", b[spec["rows"]:end]))]
    for row in rows:
        if row["start"] == 0 and row["size"] == 0:
            raise ValueError(f"IMEM row {row['id']} is empty (start and size are zero) "
                             f"but {layout} count is {n}")
    return spec, n, nd, rows


def _fits(b, layout):
    try:
        _inspect(b, layout)
        return True
    except ValueError:
        return False


def decode(data, layout="auto", *, source="bytes", name=None, sha256=None):
    """Decode v1/v2/legacy packed or split LS descriptors.

    ``layout="auto"`` selects a layout only when exactly one of legacy, v1 and v2
    matches the record's structure (length, overlay counts, IMEM table bounds,
    unused row slots and non-empty rows); otherwise it raises ValueError naming the
    candidates.  An explicit layout is checked against that same structure and
    refused when the record contradicts it.  The returned ``layout_basis`` says
    whether the layout came from the stock record table, from auto, from the
    caller, or from a known linux-firmware descriptor's established nouveau loader,
    and what the structure did and did not verify.
    """
    b = bytes(data)
    digest = sha256 or hashlib.sha256(b).hexdigest()
    known = known_provenance(digest)
    if layout != "auto" and layout not in LAYOUTS:
        raise ValueError("layout must be auto, v1, v2, or legacy")
    if layout == "auto":
        fits, reasons = [], {}
        for candidate in LAYOUTS:
            try:
                _inspect(b, candidate)
                fits.append(candidate)
            except ValueError as exc:
                reasons[candidate] = str(exc)
        if len(fits) != 1:
            detail = ("; ".join(f"{c}: {reasons[c]}" for c in reasons) if not fits
                      else f"{', '.join(fits)} all match")
            raise ValueError(f"cannot choose a layout automatically ({detail}); "
                             "pass layout= (legacy, v1, v2)")
        if known is not None and known["layout"] != fits[0]:
            raise ValueError(f"structure selects {fits[0]} but this descriptor is independently verified as "
                             f"{known['layout']} ({known['nouveau']}); the record does not match the loader "
                             "established for these bytes")
        layout = fits[0]
        basis = (f"independently verified: {known['nouveau']}" if known is not None
                 else f"auto: only {layout} matches the descriptor structure")
    else:
        if known is not None and known["layout"] != layout:
            raise ValueError(f"layout {layout} contradicts the independently verified {known['layout']} of this "
                             f"descriptor ({known['nouveau']})")
        _inspect(b, layout)
        if known is not None:
            basis = f"independently verified: {known['nouveau']}"
        else:
            others = [c for c in LAYOUTS if c != layout and _fits(b, c)]
            checked = "length, counts, IMEM bounds, unused slots, non-empty rows"
            basis = (f"caller: {layout}; {checked} checked; structure also fits {', '.join(others)}"
                     if others else f"caller: {layout}; {checked} checked; no other layout fits")
    spec, n, nd, rows = _inspect(b, layout)
    dsize, image_size, tools, app_version = struct.unpack_from("<4I", b)
    fields = {"descriptor_size": dsize, "image_size": image_size, "tools_version": tools,
              "app_version": app_version, "date": b[0x10:0x50].split(b"\0", 1)[0].decode("ascii", "replace")}
    names = (["secure_bootloader", "bootloader_start_offset", "bootloader_size", "bootloader_imem_offset",
              "bootloader_entry_point", "app_start_offset", "app_size", "app_imem_offset", "app_imem_entry",
              "app_dmem_offset", "app_resident_code_offset", "app_resident_code_size", "app_resident_data_offset",
              "app_resident_data_size"] if spec["version"] == 2 else
             ["bootloader_start_offset", "bootloader_size", "bootloader_imem_offset", "bootloader_entry_point",
              "app_start_offset", "app_size", "app_imem_offset", "app_imem_entry", "app_dmem_offset",
              "app_resident_code_offset", "app_resident_code_size", "app_resident_data_offset", "app_resident_data_size"])
    base = 0x50
    for i, field in enumerate(names):
        fields[field] = struct.unpack_from("<I", b, base + 4 * i)[0]
    end = spec["rows"] + n * 8
    return {"format": {0: "nvfw_ls_desc", 1: "nvfw_ls_desc_v1", 2: "nvfw_ls_desc_v2"}[spec["version"]],
            "version": spec["version"], "fields": fields,
            "nb_imem_overlays": n, "nb_dmem_overlays": nd, "imem_rows": rows,
            "table_offset": spec["rows"], "trailing_bytes": b[end:].hex(), "layout_basis": basis,
            "length": len(b), "sha256": digest,
            "source": source, "name": name}


def stock(chip, selector):
    """Decode an LS layout record via firmware's existing stock extractor."""
    import firmware
    rows = firmware._stock_records(chip)
    hits = [r for r in rows if selector.lower() in (r.get("descriptor", "").lower(), r.get("name", "").lower())]
    if len(hits) != 1:
        raise ValueError(f"layout selector {selector!r} matched {len(hits)} stock records")
    row = hits[0]
    descriptor = row["descriptor"].lower()
    if descriptor not in ("0x114f680", "0x114f6e0", "0x1153b08", "0x1153b50"):
        raise ValueError("selected stock record is not a supported LS layout descriptor")
    layout = "v2" if descriptor in ("0x114f680", "0x114f6e0") else "v1"
    desc = decode(row["_data"], layout, source="stock-derived: nvdriver extractor", name=row["name"], sha256=row["sha256"])
    desc["chip"] = chip.upper(); desc["descriptor"] = row["descriptor"]
    desc["layout_basis"] = "stock record table"
    return desc


def compare(rows_a, rows_b, trials=1000, seed=0xC0FFEE):
    """Rank IMEM row fingerprints with shuffled and size-matched random controls."""
    import random, math, collections
    def cos(a, b):
        dot = sum(v * b.get(k, 0) for k, v in a.items())
        na = math.sqrt(sum(v*v for v in a.values())); nb = math.sqrt(sum(v*v for v in b.values()))
        return dot / (na * nb) if na and nb else 0.0
    def jaccard(a, b):
        a, b = set(a), set(b); return len(a & b) / len(a | b) if a or b else 0.0
    def features(row):
        ops = row.get("ops", []); grams = collections.Counter(tuple(ops[i:i+3]) for i in range(max(0, len(ops)-2)))
        return grams, collections.Counter(ops), row.get("ports", []), row.get("imm", []), len(row.get("calls", []))
    def score(a, b):
        ga, oa, pa, ia, ca = features(a); gb, ob, pb, ib, cb = features(b)
        vals = (cos(ga, gb), cos(oa, ob), jaccard(pa, pb), jaccard(ia, ib),
                min(ca, cb) / max(1, ca, cb), min(a["size"], b["size"]) / max(a["size"], b["size"]))
        return .52*vals[0] + .16*vals[1] + .10*vals[2] + .08*vals[3] + .08*vals[4] + .06*vals[5]
    matrix = [[score(a, b) for b in rows_b] for a in rows_a]
    edges = sorted(((matrix[i][j], i, j) for i in range(len(rows_a)) for j in range(len(rows_b))), reverse=True)
    used_a, used_b, matches = set(), set(), []
    for value, i, j in edges:
        if i not in used_a and j not in used_b:
            matches.append({"a": i, "b": j, "score": value,
                            "band": "high" if value >= .8 else "moderate" if value >= .65 else "low/ambiguous"})
            used_a.add(i); used_b.add(j)
    rng = random.Random(seed); shuffled=[]; sized=[]
    for _ in range(trials):
        perm = list(range(len(rows_b))); rng.shuffle(perm)
        shuffled.append(sum(matrix[i][perm[i]] for i in range(min(len(rows_a), len(rows_b)))) / len(rows_a))
        picks=[]
        for a in rows_a:
            near=[j for j,b in enumerate(rows_b) if abs(math.log(max(1,a["size"])/max(1,b["size"]))) < .20]
            if not near: near=[min(range(len(rows_b)), key=lambda j: abs(math.log(max(1,a["size"])/max(1,rows_b[j]["size"]))))]
            picks.append(rng.choice(near))
        sized.append(sum(matrix[i][j] for i,j in enumerate(picks))/len(rows_a))
    summary=lambda v: {"mean": sum(v)/len(v), "p95": sorted(v)[int(.95*(len(v)-1))], "max": max(v)}
    return {"matches": matches, "mean": sum(x["score"] for x in matches)/len(rows_a),
            "controls": {"trials": trials, "seed": seed, "shuffled": summary(shuffled), "size_matched_random": summary(sized)},
            "unmatched_a": sorted(set(range(len(rows_a))) - used_a), "unmatched_b": sorted(set(range(len(rows_b))) - used_b)}


def fingerprint(chip, kind, index, start, size, listing, blob):
    """Build the original matcher fingerprint from envydis listing rows."""
    import collections
    ops, calls, ports, immediates = [], [], [], []
    for row in listing:
        asm = row["asm"].strip(); op = asm.split()[0] if asm else "?"; ops.append(op)
        if op in ("lcall", "call"):
            match = re.search(r"0x([0-9a-fA-F]+)", asm)
            if match: calls.append((op, int(match.group(1), 16)))
        if op in ("iord", "iowr", "ioread", "iowrite"): ports.append(asm)
        for match in re.finditer(r"(?<![\w])(?:-?0x[0-9a-fA-F]+|-?\d+)(?![\w])", asm):
            try:
                value = int(match.group(0), 0)
                if abs(value) > 15: immediates.append(value)
            except ValueError: pass
    return {"chip": chip, "kind": kind, "id": index, "start": start, "size": size,
            "ops": ops, "calls": calls, "ports": ports, "imm": collections.Counter(immediates),
            "sha": hashlib.sha256(blob).hexdigest()}


def stock_fingerprints(chip, kind):
    """Extract and fingerprint all descriptor rows from a stock LS image."""
    import firmware
    ids = {("GP104", "PMU"): ("0x114f698", "0x114f680"), ("GV100", "PMU"): ("0x114f6f8", "0x114f6e0"),
           ("GP104", "SEC2"): ("0x1153af0", "0x1153b08"), ("GV100", "SEC2"): ("0x1153b38", "0x1153b50")}
    image_id, desc_id = ids[(chip.upper(), kind.upper())]
    records = firmware._stock_records(chip)
    image = next(r["_data"] for r in records if r["descriptor"].lower() == image_id)
    desc_record = next(r["_data"] for r in records if r["descriptor"].lower() == desc_id)
    decoded = decode(desc_record, "v2" if kind.upper() == "PMU" else "v1")
    app = decoded["fields"]["app_start_offset"]
    code = image[app:app + decoded["fields"]["app_resident_data_offset"]]
    listing = firmware._parse_falcon_listing(firmware._envydis("fuc6", bytes(code), 0, len(code)))
    return [fingerprint(chip, kind.upper(), row["id"], row["start"], row["size"],
                        [ins for ins in listing if row["start"] <= ins["pc"] < row["end"]],
                        image[app + row["start"]:app + row["end"]]) for row in decoded["imem_rows"]]
