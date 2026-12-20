"""Corpus-wide comparisons between nvdriver transforms and vbios-lab decoders."""
import argparse
import json
import os
import pathlib
import sys
from collections import Counter, defaultdict

import container
import initscript
import profile as vprofile
from corpuslib import _records, unique
import identity
import nvrs
from nvrs import run_command


# Meaning is deliberately explicit: only rows with a shared meaning/coordinate are
# counted as agreement or disagreement. Coordinates are relative to the normalized
# first PCI ROM image unless stated otherwise.
FIELD_SPECS = {
    "containers.ifr_base": {
        "vbioslab": "file offset of the first normalized PCI image (IFR container parser)",
        "nvdriver": "file offset removed by normalize_prefix (source length minus normalized length)",
        "coordinate": "source file byte offset", "meaning": "IFR prefix length",
    },
    "containers.image_chain": {
        "vbioslab": "relative offset and byte length of each PCI image, relative to image 0",
        "nvdriver": "relative offset and byte length from parse_owned_gv100 descriptors after normalization",
        "coordinate": "normalized image-relative bytes", "meaning": "ordered image-chain descriptors",
    },
    "containers.stock_acceptance": {
        "vbioslab": "boolean chain_complete: every discovered image is complete and the chain is terminal",
        "nvdriver": "rom_validate::validate status under its acceptance flags and PCI identity checks",
        "coordinate": "boolean predicate", "meaning": "different acceptance predicates; not comparable",
    },
    "devinit.tables_rom_off": {
        "vbioslab": "BIT I stored image-relative pointer after container.uefi_skip_expansion",
        "nvdriver": "Devinit interface logical pointer after logical_to_rom UEFI adjustment",
        "coordinate": "normalized raw PROM byte offset", "meaning": "start of Devinit table bytes",
    },
    "devinit.scripts_rom_off": {
        "vbioslab": "BIT I stored image-relative pointer after container.uefi_skip_expansion",
        "nvdriver": "Devinit interface logical pointer after logical_to_rom UEFI adjustment",
        "coordinate": "normalized raw PROM byte offset", "meaning": "start of Devinit script bytes",
    },
    "devinit.scripts_size": {
        "vbioslab": "BIT I boot_scripts_size u16",
        "nvdriver": "Devinit interface scripts_size u16",
        "coordinate": "bytes", "meaning": "length of Devinit scripts payload",
    },
    "devinit.tables_size": {
        "vbioslab": "BIT I devinit_tables_size u16",
        "nvdriver": "scripts_dmem_off minus tables_dmem_off (DMEM allocation span)",
        "coordinate": "bytes", "meaning": "different size quantities; not comparable",
    },
    "voltage.device_count": {
        "vbioslab": "all active P[20] rows, excluding types 0 and 0xff",
        "nvdriver": "number returned through a fixed [VbiosVoltDevice; 4] output buffer",
        "coordinate": "entry count", "meaning": "full counts not comparable when vbios-lab has more than four active rows",
    },
    "voltage.device_types_prefix4": {
        "vbioslab": "first four active P[20] VOLT_DEVICE type bytes, skipping 0 and 0xff entries",
        "nvdriver": "dev_type values in its fixed four-device output array",
        "coordinate": "P[20] entry order", "meaning": "device type sequence, limited to first four active entries",
    },
    "voltage.pwm_period_raw": {"nvdriver": "constant 0xa0 in pmu_volt::parse_vbios_volt_devices", "vbioslab": "not emitted", "coordinate": "raw PWM period", "meaning": "not comparable: nvdriver constant, not parsed from VBIOS"},
    "voltage.min_uv": {"nvdriver": "MIN_SAFE_VOLT_UV constant", "vbioslab": "not emitted", "coordinate": "microvolts", "meaning": "not comparable: nvdriver constant, not parsed from VBIOS"},
    "voltage.max_uv": {"nvdriver": "MAX_SAFE_VOLT_UV constant", "vbioslab": "not emitted", "coordinate": "microvolts", "meaning": "not comparable: nvdriver constant, not parsed from VBIOS"},
    "voltage.volt_step_uv": {"nvdriver": "P[20] step at +24 when esz>=26; otherwise/default-zero 5000", "vbioslab": "not emitted", "coordinate": "microvolts", "meaning": "not comparable: nvdriver constant/default semantics are not independently decoded"},
    "pmu.vfe_variables": {
        "vbioslab": "number of nonzero type entries in decoded VFE3 variable table",
        "nvdriver": "VFE VAR BOARDOBJGRP active object count in payload header",
        "coordinate": "entry count", "meaning": "active nonzero VFE variable objects",
    },
    "pmu.vfe_equations": {
        "vbioslab": "number of leading nonzero type entries before first type-zero in decoded VFE3 equation table",
        "nvdriver": "VFE EQU BOARDOBJGRP count; serializer's contiguous prefix, including unsent type-4 entries",
        "coordinate": "entry count", "meaning": "contiguous active VFE equation prefix",
    },
    "pmu.pstates": {
        "vbioslab": "decoded active rows only (PSTATE4 id not 0xff; PSTATE5 unused flag false)",
        "nvdriver": "valid P-state object count in BOARDOBJGRP payload byte 0x0e",
        "coordinate": "entry count", "meaning": "active P-state objects",
    },
    "pmu.power_sensors": {
        "vbioslab": "BIT P power-sensor table declared row count",
        "nvdriver": "PWR_SENSOR BOARDOBJGRP header slot count",
        "coordinate": "entry count", "meaning": "declared sensor row slots, including empty rows",
    },
    "pmu.power_policies": {
        "vbioslab": "number of P[2c] rows whose class is 0x0a or 0x04",
        "nvdriver": "popcount of PWR_POLICY BOARDOBJGRP object mask for emitted classes 0x0a/0x04",
        "coordinate": "entry count", "meaning": "active policy rows supported by this serializer",
    },
    "pmu.power_devices": {
        "vbioslab": "no independent PWR_DEVICE decoder",
        "nvdriver": "PWR_DEVICE object group inputs and status-copyout shape",
        "coordinate": "object fields", "meaning": "not comparable",
    },
    "thermal.records": {
        "vbioslab": "ordered [record id, little-endian u16 value] rows, at BIT P thermal_table_ptr resolved to image-relative bytes",
        "nvdriver": "ordered [record id, little-endian u16 value] rows from thermal_vbios_table_records at the same file offset",
        "coordinate": "table entry index; values are raw table units (not interpreted as temperatures)",
        "meaning": "record bytes interpreted as id and unsigned 16-bit value; only complete lists are compared",
    },
    "thermal.version": {"vbioslab": "BIT P thermal table header", "nvdriver": "thermal_table_records version", "coordinate": "version byte", "meaning": "table format version"},
    "thermal.declared": {"vbioslab": "BIT P thermal table declared row count", "nvdriver": "thermal_table_records declared row count", "coordinate": "entry count", "meaning": "declared complete table length"},
}

NOT_RUN_THERMAL = ("not compared: vbios-lab's thermal decode found no BIT P thermal table offset (thermal_table_ptr) in "
                   "this image, so nvdriver's thermal_table_records, which reads at that offset, was not run; "
                   "neither side has a value")

# Category (a) of docs/nvrs-diff-review.md: every pmu.* value on the nvdriver side comes from gv100_pmu_tables.rs
# (one V100-SXM2-16GB mapping). On another family the comparison is out of the transform's scope: it is neither an
# agreement nor a disagreement. This one predicate drives the classification, the assessment and every count.
OUT_OF_SCOPE_CLASS = "out-of-scope family comparison"
COUNT_LEGEND = {
    "agree": "in-scope comparison rows whose two values are equal",
    "disagree": "in-scope comparison rows whose two values differ (the rows listed in disagreements)",
    "out_of_scope": ("rows not counted as agree or disagree: pmu.* fields on a family other than GV100, where "
                     "nvdriver's value comes from gv100_pmu_tables.rs (category (a), out-of-scope family comparison)"),
    "out_of_scope_values_differ": ("the out_of_scope rows whose two values differ (listed in out_of_scope_differences); "
                                   "not evidence that either decoder is wrong"),
    "compared_images": "images with at least one in-scope comparison row (agree or disagree)",
    "sum": "per field: agree + disagree + out_of_scope + not_compared.images = images selected",
}


def _out_of_scope(row):
    return row["field"].startswith("pmu.") and row["family"] != "GV100"


def _bucket(row):
    return "out_of_scope" if _out_of_scope(row) else "agree" if row["agree"] else "disagree"


def _num(x):
    if isinstance(x, str) and x.startswith("0x"):
        return int(x, 16)
    return x


def _lab_chain(p):
    return [{"relative_offset": x["rel"], "bytes": x["length"], "code_type": x["code_type"]}
            for x in p["containers"]["images"]]


def _rust_chain(result):
    d = result["descriptors"]
    if d.get("status") != "parsed":
        return {"error": d.get("error", d.get("status"))}
    return [{"relative_offset": _num(x["relative_offset"]), "bytes": _num(x["bytes"]), "code_type": _num(x["code_type"])}
            for x in d["images"]]


def _group(grp, index):
    """Return (header slots, mask, payload) from one successfully emitted group."""
    try:
        g = grp[index]
        if not g.get("parsed"):
            return None
        b = bytes.fromhex(g["payload_hex"])
        return (int.from_bytes(b[4:6], "little"), int.from_bytes(b[8:12], "little"), b)
    except (IndexError, ValueError, KeyError):
        return None


def _comparison_rows(p, rust, family):
    sha = p["identity"]["sha256"]
    rows, not_compared = [], {}
    explained = set()  # fields whose reason already states the nvdriver command outcome

    def add(field, left, right):
        if left is None or right is None:
            return
        rows.append({"family": family, "image_sha12": sha[:12], "field": field,
                     "agree": left == right, "vbioslab": left, "nvdriver": right})

    rrom = rust["rom"]["result"]
    tr = rust.get("thermal-table", {}).get("result", {})
    lab_thermal = p.get("thermal", {})
    if (tr.get("status") == "parsed" and lab_thermal.get("status") == "decoded"
            and tr.get("end") == "Declared" and lab_thermal.get("end") == "declared"):
        add("thermal.records", lab_thermal.get("records"), tr.get("records"))
        add("thermal.version", lab_thermal.get("version"), tr.get("version"))
        add("thermal.declared", (lab_thermal.get("header") or {}).get("declared"), tr.get("declared"))
    else:
        if tr.get("status") == "unavailable" and tr.get("reason") == nvrs.NO_THERMAL_OFFSET:
            # nvrs.run_command needs vbios-lab's offset, so nvdriver was never run: say that once, for every field.
            for field in ("thermal.records", "thermal.version", "thermal.declared"):
                not_compared[field] = NOT_RUN_THERMAL
            explained.update(("thermal.records", "thermal.version", "thermal.declared"))
        elif tr.get("status") in ("unavailable", "error"):
            why = tr.get("reason", tr.get("error", tr.get("status")))
            not_compared["thermal.records"] = f"nvdriver thermal-table unavailable: {why}"
            explained.add("thermal.records")
        elif lab_thermal.get("status") != "decoded":
            not_compared["thermal.records"] = f"vbios-lab thermal table unavailable: status={lab_thermal.get('status', 'missing')}"
        else:
            not_compared["thermal.records"] = "requires complete declared thermal lists from both parsers"
    # The descriptor parser is deliberately GV100-specific; other families are not evidence.
    if family == "GV100":
        add("containers.image_chain", _lab_chain(p), _rust_chain(rrom))
    else:
        not_compared["containers.image_chain"] = "parse_owned_gv100 descriptors are only comparable on GV100 profiles"

    norm = rrom.get("normalize", {})
    if p["containers"].get("ifr", {}).get("present") and p["containers"].get("ifr", {}).get("status") == "ok":
        norm_bytes = _num(norm.get("bytes"))
        source_size = p["identity"]["size"]
        add("containers.ifr_base", p["containers"]["ifr"].get("base"),
            source_size - norm_bytes if norm.get("status") == "0x0" and norm_bytes is not None else None)
    # validate() acceptance flags and lab's complete terminal-chain predicate are different gates.
    not_compared["containers.stock_acceptance"] = "rom_validate::validate acceptance flags/PCI identity are not the same predicate as vbios-lab chain_complete"

    dev = rust["devinit"]["result"]
    init = initscript.load(p["identity"]["path"])
    ptrs = init.get("pointers") or {}
    with open(p["identity"]["path"], "rb") as f:
        image_bytes = f.read()
    expansion = container.uefi_skip_expansion(image_bytes, p["containers"].get("prefix_bytes") or 0)
    for name, key in (("tables_rom_off", "devinit_tables_ptr"), ("scripts_rom_off", "boot_scripts_ptr")):
        pointer = ptrs.get(key)
        # Both sides now use stripped-PROM coordinates; do not add prefix_bytes.
        lab_value = container.resolve(pointer, expansion) if pointer else None
        nv_value = _num(dev.get(name)) if dev.get("status") == "parsed" else None
        add("devinit." + name, lab_value, nv_value)
    add("devinit.scripts_size", ptrs.get("boot_scripts_size"),
        _num(dev.get("scripts_size")) if dev.get("status") == "parsed" else None)
    not_compared["devinit.tables_size"] = "BIT I devinit_tables_size is not the same quantity as nvdriver tables_size (scripts_dmem_off - tables_dmem_off DMEM allocation span)"

    volt_result = rust["volt-devices"]["result"]
    volt = volt_result.get("devices") or []
    lab_vd = p.get("voltage", {}).get("device", {})
    active = [x for x in (lab_vd.get("entries") or []) if x.get("type") not in (0, 0xff)]
    if lab_vd.get("status") == "decoded" and volt_result.get("status") == "parsed":
        add("voltage.device_types_prefix4", [x.get("type") for x in active[:4]],
            [int(x["dev_type"], 16) for x in volt])
        if len(active) > 4:
            not_compared["voltage.device_count"] = "vbios-lab reads all active rows; nvdriver API has fixed four-entry output capacity, so full counts cannot be compared"
        else:
            add("voltage.device_count", len(active), len(volt))
    else:
        not_compared["voltage.device_types_prefix4"] = "requires decoded BIT P[20] and parsed nvdriver volt-devices output"
        not_compared["voltage.device_count"] = "requires decoded BIT P[20] and parsed nvdriver volt-devices output"
    for field in ("voltage.pwm_period_raw", "voltage.min_uv", "voltage.max_uv", "voltage.volt_step_uv"):
        not_compared[field] = FIELD_SPECS[field]["meaning"]

    pmu = rust["pmu-groups"]["result"]
    grp = pmu.get("groups") or []
    pmu_ok = pmu.get("status") == "parsed"
    vm = p.get("voltage_map") or {}
    variables = vm.get("variables") or []
    equations = vm.get("equations") or []
    if pmu_ok and vm.get("status") == "decoded" and vm.get("version") == 0x30:
        gv = _group(grp, 2)
        ge = _group(grp, 3)
        add("pmu.vfe_variables", sum(1 for x in variables if x.get("type", 0) != 0), gv[0] if gv else None)
        prefix = 0
        for x in equations:
            if x.get("type", 0) == 0:
                break
            prefix += 1
        add("pmu.vfe_equations", prefix, ge[0] if ge else None)
    else:
        not_compared["pmu.vfe_variables"] = "requires a decoded VFE3x table and parsed GV100 group"
        not_compared["pmu.vfe_equations"] = "requires a decoded VFE3x table and parsed GV100 group"

    ps = p.get("operating_points", {}).get("pstate", {})
    pg = _group(grp, 0) if pmu_ok else None
    if ps.get("status") == "decoded" and pg:
        # The output serializer reports valid records in byte 0x0e (not reserved slot count).
        ps_rows = ps.get("entries") or []
        if ps.get("version") == 0x50:
            active_ps = sum(1 for x in ps_rows if not x.get("unused", False))
        else:
            active_ps = sum(1 for x in ps_rows if x.get("pstate_id") != 0xff)
        add("pmu.pstates", active_ps, pg[2][0x0e])

    sensors = p.get("power_sensors", {})
    sg = _group(grp, 6) if pmu_ok else None
    if sensors.get("status") == "decoded" and sg:
        add("pmu.power_sensors", (sensors.get("header") or {}).get("entry_count"), sg[0])

    pol = p.get("power", {})
    pgp = _group(grp, 8) if pmu_ok else None
    if (pol.get("status") == "decoded" and pol.get("version") >= 0x20 and pgp):
        lab_supported = sum(1 for x in (pol.get("entries") or []) if x.get("class") in (0x0a, 0x04))
        add("pmu.power_policies", lab_supported, pgp[1].bit_count())

    not_compared["pmu.power_devices"] = "vbios-lab has no decoder for nvdriver PWR_DEVICE object inputs/status shape"
    covered = {row["field"] for row in rows} | set(not_compared)
    for field in FIELD_SPECS.keys() - covered:
        command = ("rom" if field.startswith("containers.") else "devinit" if field.startswith("devinit.")
                   else "volt-devices" if field.startswith("voltage.") else "pmu-groups" if field.startswith("pmu.")
                   else "thermal-table")
        result = rust.get(command, {}).get("result", {})
        if result.get("status") in ("unavailable", "error"):
            not_compared[field] = f"nvdriver {command} unavailable: {result.get('reason', result.get('error', result.get('status')))}"
            explained.add(field)
        else:
            not_compared[field] = "no comparable value was emitted by one or both parsers for this image"
    for field in tuple(not_compared):
        if field in explained:
            continue
        command = ("rom" if field.startswith("containers.") else "devinit" if field.startswith("devinit.")
                   else "volt-devices" if field.startswith("voltage.") else "pmu-groups" if field.startswith("pmu.")
                   else "thermal-table")
        result = rust.get(command, {}).get("result", {})
        if result.get("status") in ("unavailable", "error"):
            why = result.get("reason", result.get("error", result.get("status")))
            not_compared[field] = f"nvdriver {command} unavailable: {why}; {not_compared[field]}"
    return rows, not_compared


def _assessment(row):
    f, fam = row["field"], row["family"]
    nv, lab = row["nvdriver"], row["vbioslab"]
    if f == "containers.image_chain":
        return (f"[O] GV100 normalized descriptor chain differs: nvdriver={nv}, vbios-lab={lab}. "
                "[D] both are relative offset/length descriptors after prefix normalization; [I] the descriptor mismatch is a candidate nvdriver defect, but the single-card evidence requires manual image-by-image review.")
    if f.startswith("devinit."):
        return (f"[O] normalized offsets/sizes differ: nvdriver={nv}, vbios-lab={lab}. "
                "[D] both offsets are physical bytes in the stripped PROM and both sizes are payload lengths; [I] this is a true comparison, but the mismatch alone does not identify which parser is wrong.")
    if f == "voltage.device_types_prefix4":
        return (f"[O] first-four active device type sequences differ: nvdriver={nv}, vbios-lab={lab}. "
                "[D] both use active P[20] rows in table order; [I] this is a decode/layout discrepancy requiring row-level review.")
    if _out_of_scope(row) and f not in ("pmu.power_policies", "pmu.pstates"):
        return (f"[O] values differ: nvdriver={nv}, vbios-lab={lab}. [D] nvdriver's {f} value comes from gv100_pmu_tables.rs, "
                f"with one-card [O] evidence (V100-SXM2-16GB). [I] category (a): this is an out-of-scope family comparison "
                f"for {fam}, not evidence that either decoder is wrong.")
    if f == "pmu.power_policies":
        if _out_of_scope(row):
            return (f"[O] policy row counts differ: nvdriver={nv}, vbios-lab={lab}. "
                    "[D] this transform is in gv100_pmu_tables.rs, whose header reports one V100-SXM2-16GB [O] mapping; the module is used in production by kernel/pmu_bringup.rs (Vbios::new, pwr_policy_tgp_limits, extract_vbios_vf_profile; the group requests on the v100_pmu_power=1 path). "
                    f"[I] category (a): this is an out-of-scope family comparison for {fam}, not evidence that either decoder is wrong.")
        return (f"[O] supported policy row counts differ: nvdriver={nv}, vbios-lab={lab}. "
                "[D] stock 580.178.04 _nv000255rm (0x0640d5b0) dispatches 3.x to _nv013040rm (0x06402c90), which derives class from the low nibble; raw 0x2a is class 0x0a. nvdriver pwr_policy matches only raw bytes exactly equal to 0x0a or 0x04. "
                "[I] if nvdriver counts fewer rows, this is consistent with nvdriver dropping stock-supported rows that carry flag bits (the defect addressed by upstream PR #1807, gpu/gv100-pwr-policy-type); otherwise it needs row-level review. The module is used in production by kernel/pmu_bringup.rs (Vbios::new, pwr_policy_tgp_limits, extract_vbios_vf_profile; the group requests on the v100_pmu_power=1 path).")
    if f == "pmu.pstates":
        if _out_of_scope(row):
            return (f"[O] active P-state counts differ: nvdriver={nv}, vbios-lab={lab}. "
                    "[D] this pstate serializer is in gv100_pmu_tables.rs, with one-card [O] evidence and is used in production by kernel/pmu_bringup.rs (Vbios::new, pwr_policy_tgp_limits, extract_vbios_vf_profile; the group requests on the v100_pmu_power=1 path); these rows are non-GV100. "
                    f"[I] category (a): out-of-scope transform comparison for {fam}; the mismatch does not indict either decoder.")
        return (f"[O] active P-state count differs: nvdriver={nv}, vbios-lab={lab}. "
                "[D] nvdriver pstate() reads t+3 as row count without checking PSTATE version; vbios-lab filters inactive PSTATE4.0/PSTATE5.0 rows using its version-specific layout. "
                "[I] on PSTATE4.0 this is an nvdriver transform defect/inapplicable layout assumption; the module is used in production by kernel/pmu_bringup.rs (Vbios::new, pwr_policy_tgp_limits, extract_vbios_vf_profile; the group requests on the v100_pmu_power=1 path).")
    return f"[O] nvdriver={nv}, vbios-lab={lab}. [I] disagreement requires targeted review."


def _classification(row):
    """Evidence class for one row whose values differ; category (a) comes from the same predicate as its assessment."""
    field, family = row["field"], row["family"]
    if _out_of_scope(row):
        return OUT_OF_SCOPE_CLASS
    if (field == "pmu.power_policies" and family == "GV100"
            and isinstance(row["vbioslab"], int) and isinstance(row["nvdriver"], int)
            and row["nvdriver"] < row["vbioslab"]):
        # The stock-confirmed defect (exact raw-type match) can only drop rows.
        return "nvdriver bug candidate"
    return "undetermined"


def diff(index, chip=None, include_identity_conflicts=False):
    records = unique(_records(index))
    if chip:
        families = {(r.get("inferred") or {}).get("family") or "" for r in records}
        if chip.upper() not in {f.upper() for f in families}:
            raise ValueError("unknown chip %r: the index has no image of that family; indexed families: %s"
                             % (chip, ", ".join(sorted(f for f in families if f))))
        records = [r for r in records if (r.get("inferred") or {}).get("family", "").upper() == chip.upper()]
    selected_count = len(records)
    clean_records, conflict_records = identity.partition(records)
    if not include_identity_conflicts:
        records = clean_records
    # The bridge is needed for every image: if it cannot be built, the comparison is not available (one error), not a
    # success with zero compared images and one build failure per image.
    if records:
        import nvrs
        nvrs.build()
    rows, errors, not_compared_counts, not_compared_reasons = [], [], Counter(), {}
    nvdriver_sources = {}
    image_ids = set()
    for rec in records:
        try:
            prof = vprofile.build(rec["path"])
            if not prof.get("identity"):
                continue
            family = prof["identity"].get("family_inferred") or "unknown"
            results = {}
            for command in ("rom", "devinit", "volt-devices", "pmu-groups", "thermal-table"):
                try:
                    results[command] = run_command(rec["path"], command)
                except (RuntimeError, ValueError) as exc:
                    results[command] = {"nvdriver_commit": None,
                        "result": {"status": "unavailable", "reason": str(exc)}}
                info = results[command]
                if info.get("nvdriver_commit"):
                    key = (info["nvdriver_tree"], info["nvdriver_commit"])
                    nvdriver_sources[key] = bool(info.get("nvdriver_dirty"))
            compared, skipped = _comparison_rows(prof, results, family)
            rows.extend(compared)
            if any(not _out_of_scope(r) for r in compared):
                image_ids.add(prof["identity"]["sha256"][:12])
            for field, reason in skipped.items():
                not_compared_counts[field] += 1
                not_compared_reasons[field] = reason
        except Exception as exc:
            errors.append({"image_sha12": rec.get("sha256", "")[:12], "path": rec.get("path"),
                           "error": f"{type(exc).__name__}: {exc}"})
    def zero():
        return Counter(dict.fromkeys(("agree", "disagree", "out_of_scope", "out_of_scope_values_differ"), 0))
    fields, families = defaultdict(zero), defaultdict(zero)
    family_fields = defaultdict(lambda: defaultdict(zero))
    totals = zero()
    for row in rows:
        bucket = _bucket(row)
        counters = (fields[row["field"]], families[row["family"]], family_fields[row["family"]][row["field"]], totals)
        for col in counters:
            col[bucket] += 1
            if bucket == "out_of_scope" and not row["agree"]:
                col["out_of_scope_values_differ"] += 1
    disagreements = [r for r in rows if _bucket(r) == "disagree"]
    out_of_scope_differences = [r for r in rows if _bucket(r) == "out_of_scope" and not r["agree"]]
    by_table = defaultdict(lambda: {"images_compared": 0, "fields_compared": 0, "agreements": 0,
                                    "disagreements_by_class": Counter(), "out_of_scope_rows": 0,
                                    "out_of_scope_values_differ": 0})
    seen_table_images = defaultdict(set)
    for row in rows:
        table = row["field"].split(".", 1)[0]
        entry = by_table[table]
        if _out_of_scope(row):
            entry["out_of_scope_rows"] += 1
            entry["out_of_scope_values_differ"] += int(not row["agree"])
            continue
        entry["fields_compared"] += 1
        seen_table_images[table].add(row["image_sha12"])
        entry["agreements"] += int(row["agree"])
    for table, ids in seen_table_images.items():
        by_table[table]["images_compared"] = len(ids)
    for row in disagreements + out_of_scope_differences:
        row["assessment"] = _assessment(row)
        row["classification"] = _classification(row)
    for row in disagreements:
        table = row["field"].split(".", 1)[0]
        by_table[table]["disagreements_by_class"][row["classification"]] += 1
    table_counts = {}
    for table, counts in sorted(by_table.items()):
        counts["disagreements_by_class"] = dict(counts["disagreements_by_class"])
        table_counts[table] = counts
    result = {"schema": "vbios-lab/nvrs-diff/3", "indexed_nvidia_images": len(records),
            "identity_conflicts_excluded": 0 if include_identity_conflicts else len(conflict_records),
            "identity_conflicts_included": len(conflict_records) if include_identity_conflicts else 0,
            "indexed_images_before_identity_filter": selected_count,
            "compared_images": len(image_ids),
            "totals": dict(totals), "count_legend": COUNT_LEGEND,
            "fields": {k: dict(v) for k, v in sorted(fields.items())},
            "nvdriver_sources": [{"tree": tree, "commit": commit, "dirty": dirty}
                                 for (tree, commit), dirty in sorted(nvdriver_sources.items())],
            "tables": table_counts,
            "field_specs": FIELD_SPECS,
            "families": {k: dict(v) for k, v in sorted(families.items())},
            "family_fields": {fam: {field: dict(counts) for field, counts in sorted(by_field.items())}
                              for fam, by_field in sorted(family_fields.items())},
            "not_compared": {field: {"evidence_status": "not_available", "images": count,
                                     "reason": not_compared_reasons[field]}
                             for field, count in sorted(not_compared_counts.items())},
            "disagreements": disagreements, "out_of_scope_differences": out_of_scope_differences, "errors": errors}
    if not include_identity_conflicts and conflict_records:
        result["identity_conflict_guidance"] = "rerun with --include-identity-conflicts to include excluded records"
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vbios-lab nvrs-diff")
    ap.add_argument("--chip")
    ap.add_argument("--include-identity-conflicts", action="store_true")
    ap.add_argument("--out", default="-")
    ap.add_argument("--index", default=os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json")))
    ns = ap.parse_args(argv)
    try:
        result = diff(ns.index, ns.chip, ns.include_identity_conflicts)
    except ValueError as e:
        ap.error(str(e))
    encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if ns.out == "-": print(encoded, end="")
    else:
        pathlib.Path(ns.out).mkdir(parents=True, exist_ok=True)
        path = pathlib.Path(ns.out) / "nvrs-diff.json"
        path.write_text(encoded)
        print(json.dumps({"output": str(path), "compared_images": result["compared_images"],
                          "identity_conflicts_excluded": result["identity_conflicts_excluded"],
                          "identity_conflicts_included": result["identity_conflicts_included"],
                          "disagreements": len(result["disagreements"]),
                          "out_of_scope_differences": len(result["out_of_scope_differences"]),
                          "errors": len(result["errors"])}))
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())
