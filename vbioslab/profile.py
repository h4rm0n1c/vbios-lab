#!/usr/bin/env python3
"""Board profile of one VBIOS file: what the established layouts say about it, with the evidence of each part.

    vbios-lab profile FILE [--json OUT] [--voltage-eval SPEEDO:FUSE_VERSION:TEMPERATURE] [--strap N | --row N]

TEMPERATURE is "none", "fixed" (127.0 C) or a reading in degrees Celsius (e.g. 30.5). The voltage-map
evaluation runs only with these caller-supplied inputs (nothing is inferred) and is arithmetic on the table,
not a physical limit. Every section names its evidence keys; the citations are listed at the end.

--strap N (0..31) shows the memory configuration that hardware strap value N would index, labelled "selected for
strap N given by the user". The file does not hold the strap; without --strap nothing is reported as selected.
--row N does the same for boards that choose the entry by its index (selection mode 4: most HBM2 boards). N is GP100
0x10e5c0 bits 4:0 or GV100 0x205e4 bits 6:2.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inventory, tables, memory
import identity
import boardrules
from decode import NOT_DECODED
from evidence import CITES, cite
from views import summary

def ev(s):
    keys = s.get("evidence", [])
    return " [" + ", ".join(f"{k}: {CITES[k][0]}, {CITES[k][1]}" for k in keys) + "]" if keys else ""

def state(s):
    if not s:
        return "absent"
    st = s.get("status")
    return st + (f" ({s['reason']})" if s.get("reason") else "") + (f" version 0x{s['version']:02x}" if isinstance(s.get("version"), int) else "")

# Decoded (inventory) sections the profile shows under another name or inside another section.
SHOWN_AS = {"bit": "bit.decoded", "clock_domains": "operating_points", "pstate": "operating_points",
            "virtual_pstate": "operating_points", "factory_oc": "operating_points", "boost": "operating_points",
            "cstep": "operating_points", "power_policy": "power", "voltage": "voltage.table",
            "voltage_device": "voltage.device", "voltage_rail": "voltage.rail", "memory": "memory_tables"}

def _regulator(e):
    v = e.get("vid")
    if v:
        return "select code 0x%02x..0x%02x on GPIO functions %s" % (v["code_min"], v["code_max"], " ".join("%02x" % f for f in v["pins"] or []) or "?")
    return "PWM %s Hz" % e["pwm_frequency_hz"] if e["type"] != 1 else "select code refused by stock"

def build(path, veval=None, strap=None, row=None):
    if strap is not None and row is not None:
        raise ValueError("give a strap or a row, not both")
    with open(path, "rb") as stream:
        b = stream.read(inventory.MAX_FILE + 1)
    r = inventory.describe_bytes(b, path)
    if not r.get("nvidia"):
        return {"path": path, "sha256": r["sha256"], "size": r["size"], "nvidia": False, "file_kind": r["file_kind"]}
    d = r["decoded"]
    p = {"identity": {"path": path, "sha256": r["sha256"], "size": r["size"], "device": r["device"],
                      "subsystem_at_0x54": r["subsystem_at_0x54"], "subsystem": r["subsystem"], "family_inferred": r["inferred"]["family"],
                      "generation_inferred": r["inferred"]["generation"], "pci_ids_name": r["inferred"]["pci_ids_name"],
                      "structure_note": r["inferred"].get("structure_note"),
                      "identity_conflict": identity.conflict(r),
                      "r470_unchecked": sorted(k for k, v in d.items() if isinstance(v, dict) and "r470_note" in v),
                      "bios_version": summary(r)["bios_version"], "version_string_observed": r["observed"].get("version_string")},
         "containers": {"file_kind": r["file_kind"], "ifr": r["ifr"], "prefix_bytes": r["prefix_bytes"],
                        "images": [{k: i.get(k) for k in ("rel", "code_type", "length", "last", "complete", "checksum_zero", "device")}
                                   for i in r["images"]],
                        "chain_complete": r["chain_complete"], "chain_end_rel": r["chain_end_rel"],
                        "trailing_bytes": r["trailing_bytes"], "notes": r["chain_notes"], "expansion": r["expansion"],
                        "evidence": r["chain_evidence"]},
         "bit": {"offset_rel": r["bit"]["offset"] if r["bit"] else None,
                 "checksum_valid": r["bit"]["checksum_valid"] if r["bit"] else None,
                 "tokens": r["observed"].get("tokens"), "decoded": d["bit"]},
         "operating_points": {"clock_domains": d["clock_domains"], "pstate": d["pstate"], "virtual_pstate": d["virtual_pstate"],
                              "factory_oc": d["factory_oc"], "boost": d["boost"], "cstep": d["cstep"]},
         "pstate40_domains": d["pstate"].get("domains") if isinstance(d.get("pstate"), dict) and d["pstate"].get("version") == 0x40 else None,
         "memory": d["bit"].get("M"), "power": d["power_policy"], "thermal": d["thermal"], "voltage_map": d["voltage_map"],
         "voltage": {"table": d["voltage"], "device": d["voltage_device"], "rail": d["voltage_rail"]},
         "power_sensors": d["power_sensors"],
         "pll_info": d["pll_info"],
         "display": d["display"], "inforom": d["inforom"], "perf_test_spec": d["perf_test_spec"],
         "not_decoded": NOT_DECODED}
    p["memory_tables"] = d.get("memory")
    p["driver_changes"] = boardrules.driver_changes(d, r["inferred"]["family"])
    # Every other decoded section under its inventory name (power_topology, voltage_policy, power_leakage,
    # init_scripts, gpio, thermal_*, clock_programming, board_xref, ...), so that no decoded table is missing
    # from the profile while the census can count it.
    for k, v in d.items():
        if k not in SHOWN_AS and k not in p:
            p[k] = v
    if (strap is not None or row is not None) and d.get("memory"):
        p["memory_selected"] = memory.select(d["memory"], strap, row)
    if veval:
        vm = d["voltage_map"]
        p["voltage_map_evaluation"] = (tables.vmap20_evaluate(vm, *veval) if vm.get("status") == "decoded" and vm.get("version") == 0x20
                                       else {"refused": "voltage map not decoded"})
        p["voltage_map_evaluation"]["inputs"] = {"fuse_speedo": veval[0], "fuse_version": veval[1], "temperature": veval[2]}
    keys = set()
    def walk(x):
        if isinstance(x, dict):
            keys.update(k for k in x.get("evidence", []) if k in CITES)
            for v in x.values(): walk(v)
        elif isinstance(x, list):
            for v in x: walk(v)
    walk(p)
    p["citations"] = cite(*sorted(keys))
    return p

def sub(s):
    if s.get("value") is None:
        return f"unknown ({s.get('reason')})" + (f"; IFR header {s['ifr_header']}" if s.get("ifr_header") else "")
    return (f"{s['value']} at {s['location']}" + (f"; IFR header {s['ifr_header']}"
            + ("" if s.get("agrees_with_ifr_header") else " (differs)") if s.get("ifr_header") else ""))

def conflict_lines(i):
    """The text profile's identity-conflict lines (none when the image is not flagged)."""
    c = i.get("identity_conflict")
    if not c:
        return []
    return [f"identity  CONFLICT: PCI id claims {c['claimed_family']} / {c['claimed_generation']}; ROM structure is {c['structural_generation']}",
            "          evidence: " + "; ".join(c["evidence"])]


def text(p):
    if "identity" not in p:
        return [f"{p['path']}: no NVIDIA PCI ROM image ({p['file_kind']}); sha256 {p['sha256']}"]
    i, c, L = p["identity"], p["containers"], []
    L += [f"file      {i['path']}", f"sha256    {i['sha256']}  ({i['size']} bytes)",
          f"device    {i['device']} ({i['pci_ids_name'] or 'not in the catalogue'})  chip {i['family_inferred']} "
          f"{i['generation_inferred'] or ''} (inference: catalogue)",
          f"subsystem {sub(i['subsystem'])}" + ev(i["subsystem"]),
          f"BIOS      {i['bios_version']} (BIT 'B')  string {i['version_string_observed']} (observed)"]
    if i.get("structure_note"): L.append(f"note      {i['structure_note']}")
    L += conflict_lines(i)
    if i.get("r470_unchecked"):
        L.append("Kepler    rules not checked against R470 (R580 / nvdriver only): " + ", ".join(i["r470_unchecked"]))
    L += boardrules.text(p["driver_changes"])
    L.append("")
    ifr = c["ifr"]
    L.append(f"container {c['file_kind']}, image at file 0x{c['prefix_bytes']:x}"
             + (f", IFR version {ifr.get('version')} {ifr.get('status')}" if ifr.get("present") else "") + ev(c))
    for im in c["images"]:
        L.append(f"  image rel 0x{im['rel']:06x} type 0x{im['code_type']:02x} {im['length']:7d} bytes"
                 f"{' last' if im['last'] else ''}{'' if im['complete'] else ' INCOMPLETE'} checksum {im['checksum_zero']}")
    L.append(f"  chain complete {c['chain_complete']}, end rel {c['chain_end_rel']}, trailing {c['trailing_bytes']}; "
             f"expansion image0_end 0x{c['expansion']['image0_end']:x} delta 0x{c['expansion']['delta']:x}")
    L += [f"  note: {n}" for n in c["notes"]]
    bt = p["bit"]
    L += ["", f"BIT       rel 0x{bt['offset_rel']:x} checksum {'valid' if bt['checksum_valid'] else 'INVALID'}; tokens {bt['tokens']}"
          if bt["offset_rel"] is not None else "BIT       not found"]
    for t, s in sorted(bt["decoded"].items()):
        f = s.get("fields", {})
        L.append(f"  '{t}' {state(s)}: " + ", ".join(f"{k}={v:#x}" if isinstance(v, int) and k.endswith("_ptr") else f"{k}={v}"
                                                     for k, v in f.items()) + ev(s))
    op = p["operating_points"]; ps, vp, cd = op["pstate"], op["virtual_pstate"], op["clock_domains"]
    L += ["", f"clocks    Clocks table {state(cd)}" + ev(cd)]
    if cd.get("header"):
        h = cd["header"]
        L.append(f"  clocksHAL {h['clocks_hal']}: " + (f"domain 0 {cd['hal']['domain0']} (kHz = MHz x {cd['hal']['domain0_khz_per_mhz']}), "
                 f"MCLK index {cd['hal']['mclk_index']}" if cd.get("hal") else cd.get("note", "")))
        for i, e in enumerate(cd.get("entries", [])):
            L.append(f"  {i}: {e['usage']}" + (f" {e['domain']}" if e.get("domain") else "")
                     + (f" OC delta {e['oc_delta_min_mhz']}..{e['oc_delta_max_mhz']} MHz" if "oc_delta_min_mhz" in e else ""))
    L += [f"P-states  {state(ps)}" + ev(ps)]
    for e in ps.get("entries", []):
        if "clock_words" in e:
            L.append(f"  id 0x{e['pstate_id']:02x}{' (P0)' if e['p0'] else ''}  clock words {e['clock_words']}"
                     + (f"  memory clock {e['memory_clock_mhz']} MHz" if "memory_clock_mhz" in e else ""))
        else:
            L.append(f"  level 0x{e['level']:02x}{' (P0)' if e['p0'] else ''}  nominal/min/max MHz "
                     + " ".join(f"{c.get('domain') or k}:{c['nominal_mhz']}/{c['min_mhz']}/{c['max_mhz']}" for k, c in enumerate(e["clocks"])))
    if ps.get("p0"): L.append(f"  P0: {ps['p0']}")
    if ps.get("note"): L.append(f"  note: {ps['note']}")
    for dk, dl in (("domains", "domains"), ("domains_r470", "domains r470")):
        dom = ps.get(dk)
        if isinstance(dom, dict):
            rd = dom.get("representation") or {}
            od = dom.get("order") or {}
            L.append(f"  {dl} ({dom.get('interpretation')}, {dom.get('status')}): "
                     + (f"selector {rd['selector']}, mask 0x{rd['presence_mask']:04x}, header {rd['header_size']}, "
                        f"order bytes {' '.join('%02x' % x for x in rd['order_bytes'])}" if "selector" in rd else "")
                     + ev(dom))
            if od.get("nibbles"):
                L.append("    order walked: " + " ".join("%x" % n for n in od["nibbles"])
                         + (" (clock count above block: %d > %d)" % (dom.get("clock_count"), dom.get("block_size"))
                            if dom.get("clock_count_above_block") else ""))
            for r in dom.get("positions") or []:
                if r["lookup"] == "ok":
                    desc = (f"id 0x{r['internal_id']:02x}" if r.get("internal_id") is not None else "id (none in r470)") + \
                           f" mask 0x{r['public_mask']:x}" + (f" ({r['domain_name']})" if r.get("domain_name") else "") + \
                           (f" extra 0x{r['extra']:08x}" if r.get("extra") is not None else "")
                else:
                    desc = "lookup failed: " + r["lookup"]
                L.append(f"    pos {r['position']} key {r['clock_index']} {'present' if r['present'] else 'absent'}: " + desc)
            if rd:
                L.append("    public order: " + (" ".join("0x%x" % m for m in dom.get("public_order") or []) or "-")
                         + "  OR 0x%x; present-only OR 0x%x" % (dom.get("public_or", 0), dom.get("present_or", 0)))
            if dom.get("reason"): L.append("    reason: " + dom["reason"])
            if dom.get("capped_note"): L.append("    note: " + dom["capped_note"])
    L.append(f"vP-states {state(vp)}" + ev(vp))
    if vp.get("header") and "byte16_vpstate_0x400_selector" in vp["header"]:
        h = vp["header"]
        L.append(f"  header {h['header_size']} bytes, {h['entry_count']} rows, byte16 (0x400) {h['byte16_vpstate_0x400_selector']}, "
                 f"byte17 (slot 0x10) {h['byte17_slot_0x10_selector']}")
        L.append("  rows: " + ", ".join("-" if e is None else f"0x{e['pstate_id']:02x}:{e['clock_raw']}" for e in vp["entries"]))
    elif vp.get("header"):
        L.append(f"  header {vp['header']['header_size']} bytes, {vp['header']['entry_count']} rows, indices {vp['header']['indices']}")
        L.append("  rows (level:clock 0 MHz): " + ", ".join(f"0x{e['level']:02x}:{e['clock_mhz'][0] if e['clock_mhz'] else '-'}" for e in vp["entries"]))
        for k, x in vp.get("semantic", {}).items():
            if x: L.append(f"  {k}: row {x['row']} {x['domain0_mhz']} MHz" + (f" = {x['khz']} kHz {x['domain0']}" if "khz" in x else "")
                           + ("" if x["valid"] else " (not valid)") + ev(x))
    if vp.get("vpstate_0x400"): L.append(f"  vP-state 0x400: {vp['vpstate_0x400']}")
    if vp.get("note"): L.append(f"  note: {vp['note']}")
    for name in ("boost", "cstep"):
        t = op[name]
        L.append(f"{name:<9} {state(t)}" + ev(t))
        for r in t.get("rows", []):
            L.append(f"  level 0x{r['level']:02x} domain {r['domain_index']}: {r['min_mhz']}..{r['max_mhz']} MHz; "
                     + " ".join(f"d{x['domain']} {x['percent']}% {x['min_mhz']}..{x['max_mhz']}" for x in r["sub_entries"]))
        if t.get("entries") and name == "cstep":
            L.append("  index: " + " ".join(f"0x{x['level']:02x}/d{x['domain_index']}:[{x['first_entry']},{x['last_entry']}]" for x in t["index"]))
            L.append("  entries (MHz:voltage-map entry): " + " ".join(f"{x['mhz']}:{x['voltage_map_entry']}" for x in t["entries"]))
    m = p["memory"]
    L += ["", f"memory    BIT 'M' {state(m)}: " + (", ".join(f"{k}={v:#x}" if k.endswith("_ptr") else f"{k}={v}"
                                                         for k, v in m.get("fields", {}).items()) + ev(m) if m else "")]
    L += memory.text(p.get("memory_tables"), p.get("memory_selected"))
    pw = p["power"]
    L += ["", f"power     {state(pw)}" + ev(pw)]
    if pw.get("header"):
        L.append(f"  {pw['header']['entry_count']} entries, TGP index {pw['header']['tgp_index']}; TGP limits (mW): {pw.get('tgp_mw')}")
        if pw.get("note"): L.append(f"  note: {pw['note']}")
    th = p["thermal"]
    L += [f"thermal   {state(th)}" + ev(th)]
    if th.get("records"): L.append("  records (id:value): " + " ".join(f"{a:02x}:{v:04x}" for a, v in th["records"]))
    vm = p["voltage_map"]
    L += [f"voltage   map {state(vm)}" + ev(vm)]
    if vm.get("version") == 0x20 and vm.get("entries") is not None and vm.get("header"):
        h = vm["header"]
        modes = {}
        for e in vm["entries"]: modes[e["mode"]] = modes.get(e["mode"], 0) + 1
        L.append(f"  {h['entry_count']} entries of {h['entry_size']} bytes; modes {dict(sorted(modes.items()))}; "
                 f"header byte4&7 {h['byte4'] & 7}, word10 {h.get('word10')}")
    elif vm.get("version") == 0x30 and vm.get("header"):
        L.append(f"  VFE: {vm['header']['variable_count']} variables {vm['variable_type_counts']}, "
                 f"{vm['header']['equation_count']} equations {vm['equation_type_counts']}")
    elif vm.get("entries"):
        L.append(f"  {len(vm['entries'])} entries (min, max): " + " ".join(f"{e['min']}..{e['max']}" for e in vm["entries"][:8]))
    vt = p["voltage"]
    for name, t in (("table", vt["table"]), ("device", vt["device"]), ("rail", vt["rail"])):
        if t.get("status") == "absent": continue
        L.append(f"  {name} {state(t)}" + ev(t))
        if name == "table" and t.get("fields"): L.append(f"    {t['fields']}")
        for e in t.get("entries", []) if name != "table" else []:
            L.append("    " + (f"type 0x{e['type']:02x} rail {e['rail_index']} {e['operation']}: {e['min_uv']}..{e['max_uv']} uV, "
                               f"base {e['base_uv']} scale {e['offset_scale_uv']}, " + _regulator(e)
                               if name == "device" else f"boot {e['boot_uv']} uV"))
    pss = p["power_sensors"]
    L += [f"sensors   {state(pss)}" + ev(pss)]
    for i, e in enumerate(pss.get("entries", [])):
        if e.get("class"):
            dv = e.get("device")
            L.append(f"  {i}: class {e['class']}"
                     + (f" counter {e.get('device_name') or e['device_type']}, reports {e['reports']}" if "reports" in e else "")
                     + (f" I2C device {e['i2c_device_index']}" if "i2c_device_index" in e else "")
                     + (f", shunts {e['shunt_mohm']} mOhm" if "shunt_mohm" in e else "")
                     + (f"; {dv.get('type_name') or hex(dv['type'])} at 0x{dv['address_7bit']:02x}, port {dv.get('logical_port')}"
                        if isinstance(dv, dict) else f"; {dv}" if dv else ""))
    how = p["power_sensing"]
    if how["status"] == "decoded": L.append("  board power by: " + how["kind"] + ("; " + how["flag"] if "flag" in how else ""))
    L.append("  nvidia-smi power: %s (%s)" % (how["nvidia_smi_power"], how["nvidia_smi_reason"]))
    if "voltage_map_evaluation" in p:
        e = p["voltage_map_evaluation"]
        L.append(f"  evaluation (caller inputs {e.get('inputs')}; not a physical limit): "
                 + (e["refused"] if "refused" in e else f"speedo {e['speedo']}, entries uV {e['entries'][:8]}..."))
    ds = p["display"]
    L += ["", f"display   DCB {state(ds)}" + ev(ds)]
    for o in ds.get("outputs", []):
        L.append(f"  entry {o['index']}: {o['type_name'] or o['type']} ccb {o['i2c']} heads 0x{o['heads']:x} connector {o['connector']}"
                 f" (type 0x{o.get('connector_type', 0):02x}{' ' + o['connector_type_name'] if o.get('connector_type_name') else ''})"
                 f" or 0x{o['or_mask']:x} loc {o['location']}")
    if ds.get("ccb"):
        L.append(f"  CCB version {ds['ccb']['version'] and hex(ds['ccb']['version'])}: "
                 + " ".join(f"{k}:{'/'.join(f'{n}{v[n]}' for n in ('i2c', 'aux') if v.get(n) is not None)}" for k, v in ds["ccb"]["ports"].items()))
    io = p["inforom"]
    L += ["", f"InfoROM   {io['status']}" + (f": area rel 0x{io['area_rel']:x} (file 0x{io['area_file']:x}), size 0x{io['size']:x}, "
                                            f"JFFS at file offset {io['jffs_at_area_file']}" if io["status"] == "located" else "")
          + f"; seen {io['seen']}" + ev(io)]
    pt = p["perf_test_spec"]
    L += [f"perf test spec {state(pt)}" + (f": header {pt['header_size']}, fields {pt['fields_positional']}" if pt.get("status") == "decoded" else "") + ev(pt)]
    oc = op["factory_oc"]
    L += [f"factory OC {state(oc)}" + ev(oc)]
    if oc.get("status") == "decoded":
        L.append(f"  section 1 {oc['section1']}, section 2 {oc['section2']} ([flag, value])")
        if oc.get("semantic"): L.append(f"  #1451 reading (pending): {oc['semantic']}")
    L += ["", "not decoded:"] + [f"  {k}: {v}" for k, v in p["not_decoded"].items()]
    L += ["", "citations:"] + [f"  {c['key']}: {c['layer']}, {c['status']}: {c['source']}" for c in p["citations"]]
    return L

def parse_eval(s):
    sp, fv, t = s.split(":")
    temp = ("none",) if t == "none" else ("fixed",) if t == "fixed" else ("reading", round(float(t) * 256))
    return int(sp, 0), int(fv, 0), temp

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    pos, opts, it = [], {}, iter(argv)
    for a in it:
        if a in ("--json", "--voltage-eval", "--strap", "--row"):
            opts[a] = next(it, None)
        else:
            pos.append(a)
    if len(pos) != 1 or None in opts.values():
        print(__doc__); return 2
    path = pos[0]
    veval = parse_eval(opts["--voltage-eval"]) if "--voltage-eval" in opts else None
    strap = int(opts["--strap"], 0) if "--strap" in opts else None
    if strap is not None and not 0 <= strap <= 31:
        print("--strap: a value 0..31"); return 2
    row = int(opts["--row"], 0) if "--row" in opts else None
    if row is not None and (strap is not None or not 0 <= row <= 31):
        print("--row: a value 0..31, and not together with --strap"); return 2
    p = build(path, veval, strap, row)
    print("\n".join(text(p)))
    if "--json" in opts:
        with open(opts["--json"], "w") as stream:
            json.dump(p, stream, indent=1, sort_keys=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
