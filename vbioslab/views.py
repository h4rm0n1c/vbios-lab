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
    import identity
    d = r.get("decoded", {})
    s = {"family_inferred": _get(r, "inferred", "family"), "generation_inferred": _get(r, "inferred", "generation"),
         "device": r.get("device"), "subsystem": _get(r, "subsystem", "value"), "subsystem_location": _get(r, "subsystem", "location"),
         "file_kind": r.get("file_kind"), "chain_types": "+".join("%x" % c["type"] for c in r.get("chain", [])),
         "bios_version": _get(d, "bit", "B", "fields", "bios_version_string"),
         "chip_sku": _get(d, "bit", "i", "fields", "chip_sku"), "structure_note": _get(r, "inferred", "structure_note"),
         "identity_conflict": bool(identity.conflict(r))}
    cd = d.get("clock_domains", {})
    s["clocks_hal"] = _get(cd, "header", "clocks_hal")
    ps = d.get("pstate", {})
    s["pstate_version"] = ps.get("version")
    s["p0_memory_clock_mhz"] = ps.get("p0_memory_clock_mhz") or _get(ps, "p0", "mclk_mhz")
    s["pstate_ids"] = "+".join("%02x" % e.get("pstate_id", e.get("level", 0)) for e in ps.get("entries", [])) or None
    s["p0_gpc_max_khz"] = _get(ps, "p0", "gpc_max_khz")
    dom = ps.get("domains") if isinstance(ps, dict) else None
    if isinstance(dom, dict):
        rd = dom.get("representation") or {}
        od = dom.get("order") or {}
        s["pstate40_domain_status"] = dom.get("status")
        s["pstate40_domain_interpretation"] = dom.get("interpretation")
        s["pstate40_selector"] = rd.get("selector")
        s["pstate40_presence_mask"] = rd.get("presence_mask")
        s["pstate40_order_walked"] = od.get("walked_count")
        s["pstate40_order_linear"] = dom.get("order_linear")
        s["pstate40_public_or"] = dom.get("public_or")
        s["pstate40_present_or"] = dom.get("present_or")
        s["pstate40_present_clear"] = dom.get("present_clear_count")
        s["pstate40_lookup_failed"] = dom.get("lookup_failed_count")
    else:
        for k in ("pstate40_domain_status", "pstate40_domain_interpretation", "pstate40_selector",
                  "pstate40_presence_mask", "pstate40_order_walked", "pstate40_order_linear", "pstate40_public_or",
                  "pstate40_present_or", "pstate40_present_clear", "pstate40_lookup_failed"):
            s[k] = None
    vp = d.get("virtual_pstate", {})
    s["vpstate_version"] = vp.get("version") if vp.get("status") != "absent" else None
    s["vpstate_0x400_clock_raw"] = _get(vp, "vpstate_0x400", "clock_raw")
    s["vpstate_0x400_khz"] = _get(vp, "vpstate_0x400", "khz")
    s["vpstate_rated_tdp_khz"] = _get(vp, "semantic", "rated_tdp", "khz")
    s["vpstate_header_size"] = _get(vp, "header", "header_size")
    fo = _get(d, "factory_oc", "semantic") or {}
    for k in ("gpc_delta_khz", "factory_base_khz", "factory_boost_khz", "mclk_delta_khz", "base_minus_delta_khz"):
        s["foc_" + k] = fo.get(k)
    pp = d.get("power_policy", {})
    s["power_policy_version"] = pp.get("version") if pp.get("status") != "absent" else None
    s["tgp_index"] = _get(pp, "header", "tgp_index")
    for k in ("min", "rated", "max"):
        s["tgp_%s_mw" % k] = _get(pp, "tgp_mw", k)
    th = d.get("thermal", {})
    s["thermal_records"] = len(th["records"]) if th.get("records") else None
    vm = d.get("voltage_map", {})
    vm20 = vm.get("status") == "decoded" and vm.get("version") == 0x20
    s["voltage_map_version"] = vm.get("version") if vm.get("status") != "absent" else None
    s["voltage_map_entries"] = len(vm["entries"]) if vm20 else None
    s["voltage_map_modes"] = "".join(str(e["mode"]) for e in vm["entries"]) if vm20 else None
    vt = d.get("voltage", {})
    s["vdt50_mode"] = _get(vt, "fields", "mode")
    s["vdt50_pwm_hz"] = _get(vt, "fields", "pwm_frequency_hz")
    vf = vt.get("fields") or {}
    s["vdt50_min_max_uv"] = "%d-%d" % (vf["min_uv"], vf["max_uv"]) if "min_uv" in vf and "max_uv" in vf else None
    vd = d.get("voltage_device", {}).get("entries") or []
    pwm = [e for e in vd if e["pwm"]]
    s["voltage_devices"] = "+".join("%s:%s" % (e["operation"], e["rail_index"]) for e in pwm) or None
    s["vdev_pwm_hz"] = pwm[0]["pwm_frequency_hz"] if pwm else None
    s["vdev_min_max_uv"] = "%d-%d" % (pwm[0]["min_uv"], pwm[0]["max_uv"]) if pwm else None
    vr = d.get("voltage_rail", {})
    s["rail_boot_uv"] = "+".join(str(e["boot_uv"]) for e in vr.get("entries", [])) or None
    sens = d.get("power_sensors", {}).get("entries") or []
    mon = [e for e in sens if e.get("class") == 1]
    s["power_sensor_classes"] = "+".join(str(e["class"]) for e in sens if e.get("class")) or None
    s["power_monitors"] = " ".join("%s@0x%02x/port%s" % (e["device"].get("type_name") or "type0x%02x" % e["device"]["type"],
                                   e["device"]["address_7bit"], e["device"].get("logical_port")) if isinstance(e.get("device"), dict)
                                   else "unresolved" for e in mon) or None
    s["shunts_mohm"] = " ".join("/".join("%g" % x for x in e["shunt_mohm"]) for e in mon if "shunt_mohm" in e) or None
    vm2 = d.get("voltage_map", {})
    s["vfe_variables_equations"] = ("%d/%d" % (vm2["header"]["variable_count"], vm2["header"]["equation_count"])
                                    if vm2.get("version") == 0x30 and vm2.get("header") else None)
    bo, cs = d.get("boost", {}), d.get("cstep", {})
    s["boost_p0_max_mhz"] = next((r["max_mhz"] for r in bo.get("rows", []) if r["level"] == 0x0f), None)
    s["cstep_entries"] = len(cs["entries"]) if cs.get("status") == "decoded" else None
    pll = d.get("pll_info", {})
    def pll_limits(ident):
        e = next((e for e in pll.get("entries", []) if e.get("id") == ident and e.get("record_status") == "decoded"), None)
        if not e: return None
        r = e["record"]
        return "%d,%d,%d,%d" % (r["vco_min_mhz"], r["vco_max_mhz"], r["input_min_mhz"], r["input_max_mhz"])
    s["pll_memory_limits"] = pll_limits(4)
    s["pll_reference_limits"] = pll_limits(12)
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
