#!/usr/bin/env python3
"""Board profile of one VBIOS file: what the established layouts say about it, with the evidence of each part.

    vbios-lab profile FILE [--json OUT] [--voltage-eval SPEEDO:FUSE_VERSION:TEMPERATURE]

TEMPERATURE is "none", "fixed" (127.0 C) or a reading in degrees Celsius (e.g. 30.5). The voltage-map
evaluation runs only with these caller-supplied inputs (nothing is inferred) and is arithmetic on the table,
not a physical limit. Every section names its evidence keys; the citations are listed at the end.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inventory, tables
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

def build(path, veval=None):
    with open(path, "rb") as stream:
        b = stream.read(inventory.MAX_FILE + 1)
    r = inventory.describe_bytes(b, path)
    if not r.get("nvidia"):
        return {"path": path, "sha256": r["sha256"], "size": r["size"], "nvidia": False, "file_kind": r["file_kind"]}
    d = r["decoded"]
    p = {"identity": {"path": path, "sha256": r["sha256"], "size": r["size"], "device": r["device"],
                      "subsystem_at_0x54": r["subsystem_at_0x54"], "subsystem": r["subsystem"], "family_inferred": r["inferred"]["family"],
                      "generation_inferred": r["inferred"]["generation"], "pci_ids_name": r["inferred"]["pci_ids_name"],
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
         "operating_points": {"pstate": d["pstate"], "virtual_pstate": d["virtual_pstate"], "factory_oc": d["factory_oc"]},
         "memory": d["bit"].get("M"), "power": d["power_policy"], "thermal": d["thermal"], "voltage_map": d["voltage_map"],
         "display": d["display"], "inforom": d["inforom"], "perf_test_spec": d["perf_test_spec"],
         "not_decoded": NOT_DECODED}
    if veval:
        vm = d["voltage_map"]
        p["voltage_map_evaluation"] = (tables.vmap20_evaluate(vm, *veval) if vm.get("status") == "decoded"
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

def text(p):
    if "identity" not in p:
        return [f"{p['path']}: no NVIDIA PCI ROM image ({p['file_kind']}); sha256 {p['sha256']}"]
    i, c, L = p["identity"], p["containers"], []
    L += [f"file      {i['path']}", f"sha256    {i['sha256']}  ({i['size']} bytes)",
          f"device    {i['device']} ({i['pci_ids_name'] or 'not in the catalogue'})  chip {i['family_inferred']} "
          f"{i['generation_inferred'] or ''} (inference: catalogue)",
          f"subsystem {sub(i['subsystem'])}" + ev(i["subsystem"]),
          f"BIOS      {i['bios_version']} (BIT 'B')  string {i['version_string_observed']} (observed)", ""]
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
    op = p["operating_points"]; ps, vp = op["pstate"], op["virtual_pstate"]
    L += ["", f"P-states  {state(ps)}" + ev(ps)]
    for e in ps.get("entries", []):
        L.append(f"  id 0x{e['pstate_id']:02x}{' (P0)' if e['p0'] else ''}  clock words {e['clock_words']}"
                 + (f"  memory clock {e['memory_clock_mhz']} MHz" if "memory_clock_mhz" in e else ""))
    if ps.get("note"): L.append(f"  note: {ps['note']}")
    L.append(f"vP-states {state(vp)}" + ev(vp))
    if vp.get("header"):
        h = vp["header"]
        L.append(f"  header {h['header_size']} bytes, {h['entry_count']} rows, byte16 (0x400) {h['byte16_vpstate_0x400_selector']}, "
                 f"byte17 (slot 0x10) {h['byte17_slot_0x10_selector']}")
        L.append("  rows: " + ", ".join("-" if e is None else f"0x{e['pstate_id']:02x}:{e['clock_raw']}" for e in vp["entries"]))
        if vp.get("vpstate_0x400"): L.append(f"  vP-state 0x400: {vp['vpstate_0x400']}")
        if vp.get("note"): L.append(f"  note: {vp['note']}")
    m = p["memory"]
    L += ["", f"memory    BIT 'M' {state(m)}: " + (", ".join(f"{k}={v:#x}" if k.endswith("_ptr") else f"{k}={v}"
                                                         for k, v in m.get("fields", {}).items()) + ev(m) if m else "")]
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
    if vm.get("entries") is not None and vm.get("header"):
        h = vm["header"]
        modes = {}
        for e in vm["entries"]: modes[e["mode"]] = modes.get(e["mode"], 0) + 1
        L.append(f"  {h['entry_count']} entries of {h['entry_size']} bytes; modes {dict(sorted(modes.items()))}; "
                 f"header byte4&7 {h['byte4'] & 7}, word10 {h.get('word10')}")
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
        if a in ("--json", "--voltage-eval"):
            opts[a] = next(it, None)
        else:
            pos.append(a)
    if len(pos) != 1 or None in opts.values():
        print(__doc__); return 2
    path = pos[0]
    veval = parse_eval(opts["--voltage-eval"]) if "--voltage-eval" in opts else None
    p = build(path, veval)
    print("\n".join(text(p)))
    if "--json" in opts:
        with open(opts["--json"], "w") as stream:
            json.dump(p, stream, indent=1, sort_keys=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
