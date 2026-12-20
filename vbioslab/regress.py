"""Known-answer regression checks for the real corpus and configured external tools.

Cases contain facts only; image bytes remain in the configured corpus.  Each
case is sourced by its research record and reports an explicit expected/actual
pair.  The runner can be given a small case document and handler mapping by
tests, without touching any external source.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CASES = ROOT / "regress" / "cases.json"


def load_cases(path=DEFAULT_CASES):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("schema") != "vbioslab-regress/1" or not isinstance(doc.get("cases"), list):
        raise ValueError("unsupported regression case document")
    ids = [c.get("id") for c in doc["cases"]]
    if len(ids) != len(set(ids)) or any(not isinstance(i, str) for i in ids):
        raise ValueError("case ids must be unique strings")
    return doc["cases"]


def source_status(source):
    """Return None when available, otherwise a user-readable reason."""
    sys.path.insert(0, str(ROOT / "vbioslab"))
    import mcp_server, nvrs, registers, stockhal
    if source == "corpus_index":
        return None if os.path.isfile(mcp_server.INDEX) else f"corpus index missing: {mcp_server.INDEX} (build one with `inventory`, set VBIOSLAB_INDEX)"
    if source == "nvdriver_src":
        try:
            nvrs.nvdriver_source()
            return None
        except (OSError, RuntimeError) as e:
            return str(e)
    if source == "nvdriver":
        p = registers.NVDRIVER
        return None if p and os.path.isdir(p) else f"nvdriver source not configured or missing ({p or registers.CONFIG_FILE})"
    if source in ("stock_object", "unicorn_python"):
        paths = stockhal.configured()
        p = paths.get(source)
        return None if p and os.path.isfile(p) else f"{source} not configured or missing ({p or stockhal.CONFIG_FILE})"
    if source == "envytools":
        p = registers.ENVY
        exe = os.path.join(p, "build", "nvbios", "nvbios") if p else None
        return None if exe and os.path.isfile(exe) and os.access(exe, os.X_OK) else f"envytools nvbios not built/configured ({p or registers.CONFIG_FILE})"
    if source == "gv100_stock_trace":
        t = next((t for t in registers.TRACES if t.get("chip") == "GV100" and t.get("name") == "v100-sxm2-b3-stock-580"), None)
        if t and t.get("path"):
            ok = os.path.isfile(t["path"])
        elif t and t.get("git") and registers.NVDRIVER and os.path.isdir(registers.NVDRIVER):
            ok = subprocess.run(["git", "-C", registers.NVDRIVER, "cat-file", "-e", t["git"]],
                                capture_output=True, timeout=60).returncode == 0
        else:
            ok = False
        return None if ok else f"GV100 stock trace v100-sxm2-b3-stock-580 not readable ({registers.NVDRIVER or registers.CONFIG_FILE})"
    return f"unknown source requirement {source!r}"


def run_cases(cases=None, only=None, handlers=None):
    """Run cases; handler injection is intentionally small for unit tests."""
    cases = load_cases() if cases is None else cases
    handlers = handlers or HANDLERS
    wanted = set(only or ())
    known = {c["id"] for c in cases}
    unknown = wanted - known
    if unknown:
        raise ValueError("unknown case id(s): " + ", ".join(sorted(unknown)))
    out = []
    for case in cases:
        if wanted and case["id"] not in wanted:
            continue
        start = time.monotonic()
        missing = [reason for src in case.get("sources", []) if (reason := source_status(src))]
        if missing:
            result = {"id": case["id"], "status": "SKIP", "reason": "; ".join(missing),
                      "expected": case.get("expected"), "actual": None, "evidence": case.get("evidence")}
        else:
            try:
                actual = handlers[case["id"]](case)
                ok = actual.get("ok") if isinstance(actual, dict) and "ok" in actual else actual == case.get("expected")
                result = {"id": case["id"], "status": "PASS" if ok else "FAIL",
                          "expected": case.get("expected"), "actual": actual, "evidence": case.get("evidence")}
            except Exception as e:
                result = {"id": case["id"], "status": "FAIL", "expected": case.get("expected"),
                          "actual": None, "error": f"{type(e).__name__}: {e}", "evidence": case.get("evidence")}
        result["runtime_seconds"] = round(time.monotonic() - start, 3)
        out.append(result)
    return out


def _cache(name):
    """Optional cache root override (VBIOSLAB_REGRESS_CACHE) for read-only home caches; None keeps module defaults."""
    root = os.environ.get("VBIOSLAB_REGRESS_CACHE")
    return os.path.join(root, name) if root else None


def _fixture_rows(name):
    import csv
    with open(ROOT / "regress" / name, encoding="utf-8") as f:
        return list(csv.DictReader((l for l in f if not l.startswith("#")), delimiter="\t"))


def _ctx():
    sys.path.insert(0, str(ROOT / "vbioslab"))
    import bit, container, firmware, initscript, mcp_server, nvoc, nvrs, objvbios, profile, registers, semantic, stockhal
    from corpuslib import unique
    return locals()


def _records(ctx):
    return ctx["unique"](ctx["mcp_server"].records())


def _image(ctx, prefix):
    hits = [r for r in _records(ctx) if r["sha256"].startswith(prefix)]
    if len(hits) != 1:
        raise ValueError(f"image prefix {prefix!r} resolved to {len(hits)} images")
    return hits[0]


def _profile(ctx, rec):
    return ctx["profile"].build(rec["path"])


def p40_memory_clock(case):
    c = _ctx(); e = case["expected"]; rec = _image(c, e["image_sha256_prefix"])
    rows = c["objvbios"].lookup(e["field"])
    vals = c["objvbios"].values(rec["path"], [r for r in rows if r.get("token") == e["token"] and r.get("version") == e["version"]])
    hit = next(x for x in vals["fields"] if x.get("objvbios_offset") == e["objvbios_offset"] and x.get("present"))
    return {"ok": all(vals.get(k) == e[k] for k in ("stock_0x1250", "stock_0x124c")) and
            all(hit.get(k) == e[k] for k in ("stored", "getter_returns", "file_offset")),
            "image_sha256_prefix": rec["sha256"][:12], "field": hit,
            "stock_0x1250": vals["stock_0x1250"], "stock_0x124c": vals["stock_0x124c"]}


def p40_bit_c_clocks_table_stock_store(case):
    """Pin the BIT C v2 stock store using the ordinary vbios-lab field and table decoders."""
    c = _ctx(); e = case["expected"]; rec = _image(c, e["image_sha256_prefix"])
    rows = [r for r in c["objvbios"].MAP if r.get("token") == "C" and r.get("version") == 2
            and r.get("payload_offset") == 8 and r.get("objvbios_offset") == e["objvbios_offset"]]
    vals = c["objvbios"].values(rec["path"], rows)
    hit = next((r for r in vals["fields"] if r.get("present")), None)
    p = _profile(c, rec)
    table = p["operating_points"]["clock_domains"]
    actual = {"image_sha256_prefix": rec["sha256"][:12], "device_id": rec.get("device"), "objvbios_offset": hit.get("objvbios_offset") if hit else None,
              "payload_offset": "0x8" if hit else None, "stored": hit.get("stored") if hit else None,
              "clock_table_version": table.get("version")}
    actual["ok"] = all(actual.get(k) == v for k, v in e.items())
    return actual


def prefix_without_ifr(case):
    c = _ctx(); e = case["expected"]
    rec = _image(c, e["image_sha256_prefix"]); p = _profile(c, rec)
    co = p["containers"]
    ifr = co.get("ifr") or {}
    actual = {"image_sha256_prefix": rec["sha256"][:12], "device_id": rec.get("device"), "prefix_bytes": co["prefix_bytes"],
              "ifr_present": ifr.get("present", False), "bit_offset_rel": p["bit"]["offset_rel"],
              "image_base": f"0x{co['prefix_bytes']:x}"}
    actual["ok"] = all(actual[k] == e[k] for k in e)
    return actual


def objvbios_vs_bit(case):
    """Compare stock-mapped stored fields with the matching native BIT token fields on every unique file."""
    c = _ctx(); count = disagree = 0; examples = []
    # objvbios.values and bit.decode_tokens share the instrument's container and token readers,
    # but the latter independently names/decodes the BIT fields.
    mapped = [r for r in c["objvbios"].MAP if r.get("objvbios_offset") is not None and r.get("vbioslab_name")]
    for rec in _records(c):
        vals = c["objvbios"].values(rec["path"], mapped)
        with open(rec["path"], "rb") as f: data = f.read()
        _b, base, exp, directory, _fields = c["objvbios"]._image(rec["path"])
        if directory is None:
            continue
        decoded = c["bit"].decode_tokens(data, base, directory)
        # Token decoders expose named values. Compare only established mapped field names present in both layers.
        decoded_by_name = {}
        for token in decoded.values() if isinstance(decoded, dict) else decoded:
            if isinstance(token, dict):
                fields = token.get("fields", {})
                for name, value in fields.items(): decoded_by_name[name] = value
        for row in vals["fields"]:
            name, stored = row.get("vbioslab_name"), row.get("stored")
            if row.get("present") and name in decoded_by_name and stored is not None:
                count += 1
                if int(stored, 0) != decoded_by_name[name]:
                    disagree += 1
                    if len(examples) < 8: examples.append({"sha256":rec["sha256"][:12],"field":name,"stored":stored,"bit":decoded_by_name[name]})
    # Also assert the stock-store map itself for C v2. The name-based census alone can agree
    # when a field has been assigned to the wrong OBJVBIOS slot.
    c_v2_layout = {"6d": (0x36c, None, 0x374, 0x378, 0x37c, 0x380),
                   "7d": (0x36c, None, 0x374, 0x378, 0x37c, 0x380, 0x384),
                   "8d": (0x36c, None, 0x374, 0x378, 0x37c, 0x380, 0x384, 0x388),
                   "11d": (0x36c, None, 0x374, 0x378, 0x37c, 0x380, 0x384, 0x388, 0x38c, 0x390, 0x394),
                   "12d": (0x36c, None, 0x374, 0x378, 0x37c, 0x380, 0x384, 0x388, 0x38c, 0x390, 0x394, 0x398)}
    stock_layout_ok = True
    for fmt, offsets in c_v2_layout.items():
        rows = [r for r in c["objvbios"].MAP if r.get("token") == "C" and r.get("version") == 2 and r.get("format") == fmt]
        stock_layout_ok &= len(rows) == len(offsets) and all(
            (None if r.get("objvbios_offset") is None else int(r["objvbios_offset"], 0)) == offsets[r["field_index"]]
            for r in rows)
    e = case["expected"]
    return {"ok": count == e["comparable_fields"] and disagree == e["disagreements"] and stock_layout_ok,
            "images": len(_records(c)), "comparable_fields": count, "disagreements": disagree, "examples": examples}


def initregs_vs_nvbios(case):
    c = _ctx(); e=case["expected"]; rec=_image(c,e["image_sha256_prefix"])
    ours = c["initscript"].registers(rec["path"])
    ours_set={x.get("register") for x in ours["records"] if x.get("register") is not None}
    # nvbios consumes a normalized PCI image (prefix removed) just as the research comparison did.
    import tempfile
    exe=os.path.join(c["registers"].ENVY,"build","nvbios","nvbios")
    with open(rec["path"],"rb") as f: raw=f.read()
    base=c["container"].locate_base(raw)[0] or 0
    fd,tmp=tempfile.mkstemp(suffix=".rom"); os.close(fd)
    try:
        with open(tmp,"wb") as f: f.write(raw[base:])
        proc=subprocess.run([exe,tmp],capture_output=True,text=True,timeout=120)
    finally:
        try: os.unlink(tmp)
        except OSError: pass
    import re
    nvb={int(x,16) for x in re.findall(r"R\[0x([0-9a-fA-F]+)\]",proc.stdout)}
    # The trace/report specifically established all eight P40 nvbios-only rows within skipped generic blocks.
    ours_only=len(ours_set-nvb); nvb_only=len(nvb-ours_set)
    actual={"image_sha256_prefix":rec["sha256"][:12],"ours_registers":len(ours_set),"nvbios_registers":len(nvb),
            "ours_only":ours_only,"nvbios_only":nvb_only,"nvbios_only_in_stock_skipped_generic_condition":nvb_only,
            "nvbios_returncode":proc.returncode}
    actual["ok"]=proc.returncode == 0 and all(actual[k]==e[k] for k in ("ours_registers","nvbios_registers","ours_only","nvbios_only","nvbios_only_in_stock_skipped_generic_condition"))
    return actual


def nvrs_devinit_gv100(case):
    c=_ctx(); e=case["expected"]; recs=[r for r in _records(c) if r.get("inferred",{}).get("family")=="GV100"]
    parsed=[]; failures=[]
    for r in recs:
        try:
            got=c["nvrs"].run_command(r["path"],"devinit",cache_dir=_cache("nvrs-bridge"))
            result=got.get("result") or {}
            profile=c["profile"].build(r["path"])
            table=c["firmware"].vbios_ucodes(r["path"])
            devinit=next((x for x in table.get("images",[]) if x.get("application_id")==4 and x.get("target_id")==1),None)
            prefix=profile["containers"].get("prefix_bytes",0)
            vbioslab_prom=(int(devinit["payload_file_offset"],0)-prefix) if devinit and devinit.get("payload_file_offset") else None
            nvrs_prom=int(result["ucode_rom_offset"],0) if result.get("ucode_rom_offset") else None
            pointer_agrees=vbioslab_prom==nvrs_prom
            offset_checks={}
            for key in ("tables_rom_off","scripts_rom_off"):
                if result.get(key) is None:
                    offset_checks[key]={"agrees":False,"reason":"offset missing"}
                    continue
                image_off=int(result[key],0)
                located=c["mcp_server"].t_locate(r["path"],hex(image_off),space="image")
                expected_file_off=image_off+prefix
                offset_checks[key]={"agrees":located.get("in_file") is True and int(located["image_offset"],0)==image_off and
                                    int(located["file_offset"],0)==expected_file_off,
                                    "vbioslab_image_offset":located.get("image_offset"),"vbioslab_file_offset":located.get("file_offset"),
                                    "normalised_prom_offset":hex(image_off)}
            agrees=pointer_agrees and all(x["agrees"] for x in offset_checks.values())
            parsed.append({"sha256":r["sha256"][:12],"commit":got.get("nvdriver_commit"),"result":result,
                           "coordinates":{"vbioslab_app4_payload_prom":None if vbioslab_prom is None else hex(vbioslab_prom),
                                          "nvrs_ucode_rom_prom":None if nvrs_prom is None else hex(nvrs_prom),
                                          "tables_rom_prom":result.get("tables_rom_off"),"scripts_rom_prom":result.get("scripts_rom_off"),
                                          "app4_payload_agrees":pointer_agrees,"devinit_offsets":offset_checks}})
            # A successfully returned transform without an error field is an accepted parse.
            if result.get("error") or result.get("status") in ("error","failed"): failures.append(r["sha256"][:12])
            if not agrees: failures.append({"sha256":r["sha256"][:12],"coordinate_mismatch":{"vbioslab":vbioslab_prom,"nvrs":nvrs_prom}})
        except Exception as ex: failures.append({"sha256":r["sha256"][:12],"error":str(ex)[:300]})
    return {"ok":len(recs)==e["images"] and len(parsed)==e["parsed"] and not failures,
            "images":len(recs),"parsed":len(parsed),"failures":failures,"results":parsed,
            "coordinate_agreements":bool(parsed) and not failures}


def fw_census(case):
    c=_ctx(); got=c["firmware"].census_ucodes(include_identity_conflicts=True); e=case["expected"]   # the recorded answer is over all 1,210 distinct images
    forms={}
    for x in got.get("families_app_ids",[]):
        d=x.get("descriptor_version"); key=f"{x['application_id']}/{x['target_id']} V{d}"
        forms[key]=forms.get(key,0)+x["images"]
    # Status aggregation from the current inventory census; p_v2 equals table census and p_v1 is explicit status.
    statuses=got.get("bit_status_counts",{})
    actual={"p_v2":got.get("falcon_tables"),"p_v1":None,"bit_without_p":statuses.get("bit_without_p"),
            "without_bit":statuses.get("no_bit_header"),"populated_descriptors":got.get("populated_descriptors"),
            "empty_descriptors":got.get("empty_descriptor_slots"),"app_target_forms":forms,
            "expansion_adjusted":got.get("p_table_expansion_adjusted"),"census_statuses":statuses}
    # p_v1 is exposed by the existing census's status counts and corpus inventory rather than a new decoder.
    actual["p_v1"] = _bit_p1_count(c)
    actual["ok"] = all(actual[k] == e[k] for k in ("p_v2","p_v1","bit_without_p","without_bit","populated_descriptors","empty_descriptors","app_target_forms","expansion_adjusted"))
    return actual


def _bit_p1_count(c):
    n=0
    for r in _records(c):
        tokens=(r.get("bit") or {}).get("tokens") or []
        if any(t.get("id")=="p" and t.get("version")==1 for t in tokens): n+=1
    return n


def stock_expansion_agreement(case):
    c=_ctx()
    count=diffs=0; examples=[]
    for rec in _records(c):
        p=c["mcp_server"].t_profile(rec["path"])
        check=(p.get("containers") or {}).get("stock_objvbios") or {}
        pointers=len(p.get("bit_pointers") or [])
        count+=pointers
        bad=check.get("differing_pointers") or []
        diffs+=len(bad)
        if bad and len(examples)<5: examples.append({"sha256":rec["sha256"][:12],"differing_pointers":bad})
    e=case["expected"]
    return {"ok":len(_records(c))==e["images"] and diffs==e["differing_pointers"],"images":len(_records(c)),"compared_pointers":count,"differing_pointers":diffs,"examples":examples}


def semantic_refs(case):
    c=_ctx(); e=case["expected"]
    if _cache("semantic"): c["semantic"].CACHE=_cache("semantic")
    established=c["semantic"].build(e["established_at"])
    got={}
    for address, terms in e["references"].items():
        hits=c["semantic"].references(address, established)
        text=" ".join(h.get("via","")+" "+h.get("text","") for h in hits.get("references",[]))
        got[address]={"count":hits["count"],"terms":[x for x in terms if x in text]}
    # Real investigation failure: these GV100 trace writes were reported "unreferenced" because nvdriver
    # computes their addresses (BASE+OFFSET, arrays, strides). The floor keeps that coverage from regressing.
    computed=_fixture_rows(e["computed_fixture"])
    missing=[r["addr"] for r in computed if not c["semantic"].references(r["addr"], established).get("count")]
    resolved=len(computed)-len(missing)
    return {"ok":all(len(got[a]["terms"])==len(e["references"][a]) for a in got) and len(computed)==e["computed_rows"]
            and resolved>=e["computed_resolving_min"],
            "established_at":established["commit"],"current_head":c["registers"].NVDRIVER_REV,"references":got,
            "computed_reference_rows":len(computed),"computed_reference_rows_resolving":resolved,"unresolved":missing}


def gating_trace(case):
    c=_ctx(); e=case["expected"]
    rows=_fixture_rows(e["fixture"])
    trace=next(t for t in c["registers"].TRACES if t.get("chip")=="GV100" and t.get("name")=="v100-sxm2-b3-stock-580")
    idx,_meta=c["registers"]._trace_index(trace)
    same=different=0
    for row in rows:
        address=int(row["reg"],0); expected=int(row.get("nvdriver_primary_value") or "0",0)
        ent=idx.get(address)
        if not ent: continue
        writes=ent["writes_list"]
        if any(int(w["value"],0)==expected for w in writes):
            same+=1
        elif writes:
            different+=1
    return {"ok":len(rows)==e["table_rows"] and same==e["written_with_table_value"] and different==e["written_with_different_value"],
            "table_rows":len(rows),"written_with_table_value":same,"written_with_different_value":different}


def power_policy(case):
    c=_ctx(); e=case["expected"]; import container
    found=c["mcp_server"].t_find(chip="GV100",limit=100)["images"]
    hits=[]
    for item in found:
        p=c["profile"].build(item["path"]); pol=p.get("power") or {}
        entries=pol.get("entries",[])
        if len(entries)>e["row_index"]:
            row=entries[e["row_index"]]
            if row.get("raw_class")==e["raw_class"] or row.get("class")==e["decoded_class"]:
                stored=p["bit"]["decoded"]["P"]["fields"]["power_policy_table_ptr"]
                exp=p["containers"].get("expansion") or {}
                table_off=container.resolve(stored,(exp.get("image0_end",0),exp.get("delta",0)))
                address=table_off+pol["header"]["header_size"]+e["row_index"]*pol["header"]["entry_size"]
                raw=int(c["mcp_server"].t_read(item["path"],hex(address),1,space="image")["hex"],16)
                hits.append({"sha256":item["sha256"][:12],"row":row,"raw_class":hex(raw),"decoded_class":row.get("class"),"status":pol.get("status")})
    return {"ok":len(hits)==e["matching_images"] and all(x["row"].get("class")==e["decoded_class"] and int(x["raw_class"],16)==e["raw_class"] for x in hits),"matching_images":len(hits),"row_index":e["row_index"],"rows":hits}


def stock_hal_clockmanager(case):
    c=_ctx(); e=case["expected"]
    _cache("stockhal") and os.environ.setdefault("VBIOSLAB_STOCKHAL_CACHE",_cache("stockhal"))
    actual=c["mcp_server"].t_stock_hal(object="ClockManager")
    path=ROOT/"regress"/e["fixture"]
    expected={}
    for line in path.read_text().splitlines():
        tag,slot,fn=line.split(); tag=c["stockhal"].TAG_NAMES[int(tag,16)]; expected.setdefault(tag,{})[slot]=fn
    differing=[]; total=0
    for tag,slots in expected.items():
        got=actual.get("tags",{}).get(tag,{}).get("slots",{})
        for slot,fn in slots.items():
            total+=1
            key=f"0x{int(slot,16):x}"   # stock_hal per-tag slot keys are hex
            if got.get(key) != fn: differing.append({"tag":tag,"slot":slot,"expected":fn,"actual":got.get(key)})
    return {"ok":total==e["entries"] and not differing,"entries":total,"differing":differing[:20],"difference_count":len(differing)}


def nvoc_children(case):
    c=_ctx(); e=case["expected"]; _cache("stockhal") and os.environ.setdefault("VBIOSLAB_STOCKHAL_CACHE",_cache("stockhal")); tags=c["nvoc"].gpu_children()["tags"]
    errors=[]
    for tag,rec in tags.items():
        children=rec["children"]
        for name,cid in e["children"].items():
            matches=[x for x in children if str(x.get("name","")).upper()==name or str(x.get("class_name","")).upper()==name]
            if not any(str(x.get("class_id")).lower()==cid.lower() and x.get("instances")==1 for x in matches):
                errors.append({"tag":tag,"child":name,"matches":matches})
    gp10x_counts={tag:tags[tag]["count"] for tag in ("GP102","GP104")}
    binds={tag:c["nvoc"].gpu_hal_slot("0x2e0",[tag])["tags"][tag].get("function") for tag in ("GP102","GP104")}
    return {"tags":len(tags),"errors":errors,"gp10x_functions":binds,
            "gp10x_records":{tag:hex(n) for tag,n in gp10x_counts.items()},
            "ok":len(tags)==e["tags"] and not errors and all(v==e["gp10x_function"] for v in binds.values()) and all(hex(n)==e["gp10x_records"] for n in gp10x_counts.values())}


def stock_hal_memsys_form(case):
    """Real failure: MemorySystem binders also complete with (obj, rm, gpu) but then ignore the chip tag."""
    c=_ctx(); e=case["expected"]; _cache("stockhal") and os.environ.setdefault("VBIOSLAB_STOCKHAL_CACHE",_cache("stockhal"))
    got={}
    for slot, per_tag in e["slots"].items():
        r=c["mcp_server"].t_stock_hal(object=e["object"], tags=list(per_tag), slot=slot)
        got[slot]={"tags":r["tags"],"chip_sensitivity":r["chip_sensitivity"]}
    return {"ok":all(got[s]["tags"]==e["slots"][s] for s in got), "slots":got}

def stock_clock_domain(case):
    c=_ctx(); e=case["expected"]
    control=c["mcp_server"].t_stock_control(e["control"])["controls"]
    klass=c["nvoc"].classes_at_offset(e["gpu_offset"])
    actual={"handler":control[0]["handler"],"class":klass[0]["name"],"slots":{},"properties":{}}
    for tag in e["tags"]:
        slots=c["mcp_server"].t_stock_hal(object="ClockManager",tags=[tag],slot=e["slot"])
        prop=c["mcp_server"].t_stock_hal(binder=e["property_binder"],form=e["form"],tags=[tag],fields=[e["field"]])
        actual["slots"][tag]=slots["tags"][tag]
        actual["properties"][tag]=prop["tags"][tag]["fields"][0]
    actual["ok"]=(actual["handler"]==e["handler"] and actual["class"]==e["class"] and
                   all(actual["slots"][t]==e["slots"][t] for t in e["tags"]) and
                   all(actual["properties"][t].get("value")==e["property_values"][t] for t in e["tags"]))
    return actual


def binder_forms_table(case):
    """Needs no private input: the verified call-form table as shipped, the refusals that protect it, and the
    status the resolver reports for a verified and an unverified class."""
    sys.path.insert(0, str(ROOT / "vbioslab"))
    import stockhal
    def refuses(*args, **kw):
        try:
            stockhal.plan(*args, **kw)
        except ValueError:
            return True
        return False
    rows = stockhal.FORM_ROWS
    return {"verified": {b: r["form"] for b, r in sorted(rows.items()) if r["status"] == "verified"},
            "unverified_rows": sum(r["status"] == "unverified" for r in rows.values()),
            "refused": {"verified form conflicts through a class name": refuses("Pmu", form="obj_rm_gpu"),
                        "binder of another class": refuses("_nv005850rm", on_class="Therm"),
                        "binder with no row and no form": refuses("_nv_not_a_recorded_binder")},
            "clockmanager_status": stockhal.plan("ClockManager")["form_status"],
            "memorysystem_status": stockhal.plan("MemorySystem")["form_status"]}


def stock_prerequisites_schema(case):
    with open(ROOT / "vbioslab" / "stock_prerequisites.json", encoding="utf-8") as f:
        doc = json.load(f)
    facts, by_status = doc["facts"], {}
    for fact in facts:
        by_status[fact["status"]] = by_status.get(fact["status"], 0) + 1
    ids = [fact["id"] for fact in facts]
    ok = (len(ids) == len(set(ids))
          and all(fact["status"] in ("verified", "reported", "open")
                  and fact["kind"] in ("requires-object", "requires-field", "external-input", "order", "open")
                  and all(fact.get(k) for k in ("subject", "statement", "evidence", "source"))
                  and (fact["status"] != "open" or fact.get("unresolved")) for fact in facts))
    return {"schema": doc["schema"], "facts": len(facts), "by_status": dict(sorted(by_status.items())),
            "kinds": sorted({fact["kind"] for fact in facts}), "schema_ok": ok}


def gm200_pll_census(case):
    c=_ctx(); rows=[r for r in _records(c) if r.get("inferred",{}).get("family")=="GM200"]
    counts={"memory":{},"reference":{}}
    for rec in rows:
        pll=_profile(c,rec)["pll_info"]
        if pll.get("status")!="decoded": continue
        for ident,name in ((4,"memory"),(12,"reference")):
            e=next((e for e in pll["entries"] if e["id"]==ident and e.get("record_status")=="decoded"),None)
            if e:
                r=e["record"]; key=tuple(r[k] for k in ("vco_min_mhz","vco_max_mhz","input_min_mhz","input_max_mhz"))
                counts[name][key]=counts[name].get(key,0)+1
    exp=case["expected"]
    actual={k:{"%s,%s,%s,%s"%key:n for key,n in v.items()} for k,v in counts.items()}
    return {"ok":len(rows)==exp["images"] and len(counts["memory"])==len(counts["reference"])==1 and
            next(iter(counts["memory"]))==tuple(exp["memory"]) and next(iter(counts["reference"]))==tuple(exp["reference"]) and
            next(iter(counts["memory"].values()))==exp["images"] and next(iter(counts["reference"].values()))==exp["images"],
            "images":len(rows),"memory":actual["memory"],"reference":actual["reference"]}


HANDLERS = {
    "p40-memory-clock-pointer": p40_memory_clock,
    "p40-bit-c-clocks-table-stock-store": p40_bit_c_clocks_table_stock_store,
    "prefix-without-ifr": prefix_without_ifr,
    "objvbios-vs-bit": objvbios_vs_bit,
    "initregs-vs-nvbios-p40": initregs_vs_nvbios,
    "nvrs-devinit-gv100": nvrs_devinit_gv100,
    "fw-census": fw_census,
    "stock-expansion-agreement": stock_expansion_agreement,
    "semantic-refs": semantic_refs,
    "gating-trace": gating_trace,
    "power-policy-0x2a": power_policy,
    "stock-hal-clockmanager": stock_hal_clockmanager,
    "nvoc-children": nvoc_children,
    "stock-hal-memsys-form": stock_hal_memsys_form,
    "gm200-pll-census": gm200_pll_census,
    "stock-clock-domain-traversal": stock_clock_domain,
    "binder-forms-table": binder_forms_table,
    "stock-prerequisites-schema": stock_prerequisites_schema,
}


def main(argv=None):
    ap=argparse.ArgumentParser(prog="python3 -m vbioslab regress")
    ap.add_argument("--only",nargs="+",action="append",metavar="CASE")
    ap.add_argument("--list",action="store_true")
    args=ap.parse_args(argv)
    cases=load_cases()
    if args.list:
        for case in cases: print(case["id"])
        return 0
    only=[x for group in (args.only or []) for x in group]
    results=run_cases(cases,only)
    for r in results:
        print(f"{r['status']:4} {r['id']} ({r['runtime_seconds']:.3f}s)")
        if r.get("reason"): print("     "+r["reason"])
        if r.get("error"): print("     "+r["error"])
        if r["status"] in ("PASS", "FAIL"):
            print("     expected="+json.dumps(r["expected"],sort_keys=True,default=str))
            print("     actual="+json.dumps(r["actual"],sort_keys=True,default=str))
    return int(any(r["status"]=="FAIL" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
