"""Views of a record's decoded sections: a one-row summary (population, profile) and a flat field map
(pairwise). Values only; the evidence of each value is in its section."""

POSITION_KEYS = ("rel", "offset", "isbn_rel", "area_rel", "area_file", "header_ptr")

def flatten(x, path="", out=None):
    """{dotted path: scalar} of a decoded tree, without evidence and note text."""
    out = {} if out is None else out
    if isinstance(x, dict):
        for k in sorted(x):
            if k in ("evidence", "note", "connector_note", "reason", "truncated") or k.endswith("_note"):
                continue
            flatten(x[k], f"{path}.{k}" if path else str(k), out)
    elif isinstance(x, list) and x and all(isinstance(v, list) and len(v) == 3 and all(isinstance(n, int) for n in v) for v in x):
        for off, width, v in x:                       # raw [offset, width, value] fields: keyed by offset
            out[f"{path}@0x{off:x}/{width}"] = v
    elif isinstance(x, list):
        for i, v in enumerate(x):
            flatten(v, f"{path}[{i}]", out)
    else:
        out[path] = x
    return out

def is_position(path):
    leaf = path.rsplit(".", 1)[-1].split("[")[0]
    return leaf.endswith("_ptr") or leaf in POSITION_KEYS or ".public_pointers." in "." + path

def _get(d, *keys):
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d

def summary(r):
    """Selected decoded values of record `r`, in a fixed order. None = absent or not decoded."""
    d = r.get("decoded", {})
    s = {"family_inferred": _get(r, "inferred", "family"), "generation_inferred": _get(r, "inferred", "generation"),
         "device": r.get("device"), "subsystem": _get(r, "subsystem", "value"), "subsystem_location": _get(r, "subsystem", "location"),
         "file_kind": r.get("file_kind"), "chain_types": "+".join("%x" % c["type"] for c in r.get("chain", [])),
         "bios_version": _get(d, "bit", "B", "fields", "bios_version_string"),
         "chip_sku": _get(d, "bit", "i", "fields", "chip_sku")}
    ps = d.get("pstate", {})
    s["pstate_version"] = ps.get("version")
    s["p0_memory_clock_mhz"] = ps.get("p0_memory_clock_mhz")
    s["pstate_ids"] = "+".join("%02x" % e["pstate_id"] for e in ps.get("entries", [])) or None
    vp = d.get("virtual_pstate", {})
    s["vpstate_0x400_clock_raw"] = _get(vp, "vpstate_0x400", "clock_raw")
    s["vpstate_header_size"] = _get(vp, "header", "header_size")
    pp = d.get("power_policy", {})
    s["power_policy_version"] = pp.get("version") if pp.get("status") != "absent" else None
    s["tgp_index"] = _get(pp, "header", "tgp_index")
    for k in ("min", "rated", "max"):
        s["tgp_%s_mw" % k] = _get(pp, "tgp_mw", k)
    th = d.get("thermal", {})
    s["thermal_records"] = len(th["records"]) if th.get("records") else None
    vm = d.get("voltage_map", {})
    s["voltage_map_entries"] = len(vm["entries"]) if vm.get("status") == "decoded" else None
    s["voltage_map_modes"] = ("".join(str(e["mode"]) for e in vm["entries"]) if vm.get("status") == "decoded" else None)
    pt = d.get("perf_test_spec", {})
    s["perf_test_spec_header"] = pt.get("header_size")
    ds = d.get("display", {})
    outs = ds.get("outputs")
    s["dcb_version"] = ds.get("version") if ds.get("status") != "absent" else None
    s["dcb_output_count"] = len(outs) if outs is not None else None
    s["dcb_outputs"] = "+".join(str(o["type_name"] or o["type"]) for o in outs) if outs else None
    s["connector_types"] = "+".join("%02x" % c["type"] for _, c in sorted(ds.get("connectors", {}).items(), key=lambda kv: int(kv[0]))) or None
    s["ccb_version"] = _get(ds, "ccb", "version")
    ports = _get(ds, "ccb", "ports") or {}
    s["ccb_ports"] = " ".join("%s:%s" % (k, "/".join(f"{n}{p[n]}" for n in ("i2c", "aux") if p.get(n) is not None))
                              for k, p in sorted(ports.items(), key=lambda kv: int(kv[0]))) or None
    io = d.get("inforom", {})
    s["inforom"] = "size 0x%x" % io["size"] if io.get("status") == "located" else io.get("status")
    return s
