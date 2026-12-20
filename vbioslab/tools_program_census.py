"""Bounded, progressive MCP views over the Falcon program census."""
import json
import hashlib
import os
import time
from pathlib import Path

import program_census

S = {"type": "string"}
I = {"type": ["integer", "string"]}
DETAIL_BUDGET = 24 * 1024  # full JSON-RPC envelope, including pretty text escaped by MCP
_WIRE_ID_RESERVE = 512  # room for client IDs and envelope variation beyond the sizing fixture
MAX_LIMIT = 1000
DEFAULT_LIMIT = 25
SECTIONS = ("provenance", "segmentation_fields", "opcode_histogram", "unnamed_sites", "io_accesses",
            "high_address_accesses", "unresolved_data_accesses", "read_derived_data_accesses")
SECTION_FIELDS = {
    "provenance": ("source", "chip", "generation", "engine", "application", "application_id", "target", "target_id",
                   "falcon_version", "version_method", "firmware_version", "segmentation_confidence", "dmem_size", "base", "entry_points", "image_identity", "image_identity_kind", "source_object", "segmentation_fields", "provenance"),
    "unnamed_sites": ("pc", "form", "listing", "bytes", "context"),
    "io_accesses": ("pc", "operation", "destination_register", "register", "register_hex", "register_name", "listing", "resolution", "value_register", "value", "value_hex", "value_resolution"),
    "high_address_accesses": ("pc", "operation", "width", "address", "address_hex", "address_register", "address_offset", "address_source", "high_part", "low_part", "dmem_threshold", "threshold_rule", "listing", "context"),
    "unresolved_data_accesses": ("pc", "operation", "width", "address", "address_hex", "address_register", "address_offset", "address_source", "listing", "context"),
    "read_derived_data_accesses": ("pc", "operation", "width", "address_register", "read_origins", "known_high_parts", "source_contexts", "listing", "context"),
}
VIEWS = ("programs", "families", "family", "program", "sites", "decode_failures", "source_errors")
PROGRAM_FIELDS = ("program_id", "family_id", "engine", "application", "target", "falcon_version", "generations",
                  "chips", "device_ids", "corpus_image_count", "corpus_image_count_scope", "corpus_image_counts_by_chip", "corpus_images", "corpus_image_identities",
                  "io_register_unresolved_count", "segmentation_confidence", "reachable_code")
SITE_FILTERS = ("family", "engine", "chip", "opcode_form", "io_register", "high_part")
_CENSUS_CACHE = {}
_INDEX_INFO = None
_CENSUS_CACHE_KEY = None
_SITE_CACHE_KEY = None
_SITE_CACHE = None
_PROGRAMS_CACHE_KEY = None
_PROGRAMS_CACHE = None
IO_READ_LIMITATION = "I/O reads (iord/iords) and writes are extracted where decoded; unresolved register operands are retained with register=null and counted by io_register_unresolved_count."
LOW_COVERAGE_LIMITATION = "Reachable coverage is low (median about 13%); an empty filtered result is not negative evidence, including for writes."
BUDGET_NOTE = ("item pages stop at budget_bytes (24,576, fixed for this tool); max_reply_bytes does not raise it. "
               "When budget_shortened is true, continue at page.next_offset.")
# Short forms for the overview (kept under 4 KiB); the programs and program views carry the full definitions.
OVERVIEW_DEFINITIONS = {
    "programs": "distinct SHA-256 of IMEM code alone; fw_vbios_ucodes payloads also hash DMEM data: programs <= payloads",
    "decode_failures": "programs not disassembled at all; '??' forms are undecoded instructions in decoded programs",
}


def _unknown_forms(p):
    return any("??" in str(form) for form in (p.get("opcode_histogram") or {}))


def _summary(p, chip=None):
    identity = p.get("identity") or {}
    reach = p.get("reachable_code") or {}
    out = {**{k: p[k] for k in PROGRAM_FIELDS if k in p},
            "code_size": identity.get("code_size"),
            "reachable_code": {k: reach[k] for k in ("bytes", "instructions", "coverage") if k in reach},
            "section_counts": {k: len(p.get(k) or []) if isinstance(p.get(k), list) else
                                len(p.get(k) or {}) if isinstance(p.get(k), dict) else 0 for k in SECTIONS},
            "section_count_limitations": {"io_accesses": IO_READ_LIMITATION},
            "io_register_unresolved_count": p.get("io_register_unresolved_count", 0)}
    if chip:
        scoped_images = [row for row in p.get("corpus_image_identities", []) if chip.upper() in row.get("chips", [])]
        out["corpus_image_count"] = len(scoped_images) if p.get("corpus_image_identities") is not None else (p.get("corpus_image_counts_by_chip") or {}).get(chip.upper(), 0)
        out["corpus_image_identities"] = scoped_images
        out["corpus_images"] = sorted({row.get("name") for row in scoped_images if row.get("name")})
        out["corpus_image_count_scope"] = f"chip:{chip.upper()}"
    else:
        out["corpus_image_count_scope"] = "all chips"
    return out


def _page(items, limit, offset):
    total = len(items)
    return items[offset:offset + limit], {"offset": offset, "limit": limit,
        "returned": max(0, min(limit, total-offset)), "total": total,
        "next_offset": offset + limit if limit > 0 and offset + limit < total else None}


def _clip(value, fields=None):
    raw = json.dumps(value, separators=(",", ":"), default=str)
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    identity = {k: value[k] for k in ("pc", "form", "operation", "category", "program_id") if isinstance(value, dict) and k in value}
    return {"_clipped": True, "original_bytes": len(raw.encode()), "identity": identity,
            "original_sha256": hashlib.sha256(canonical).hexdigest(),
            "omitted_fields": fields or list(value) if isinstance(value, dict) else [],
            "preview": raw[:700], "full_detail": "Use python3 -m vbioslab program-census or the program_census library."}


def _bounded(result):
    """Trim item pages to budget; clip a single oversized item explicitly."""
    result["budget_bytes"] = DETAIL_BUDGET
    result["budget_shortened"] = False
    result["budget_note"] = BUDGET_NOTE
    def wire_size(value):
        inner = json.dumps(value, indent=1, default=str)
        envelope = {"jsonrpc": "2.0", "id": 9999,
                    "result": {"content": [{"type": "text", "text": inner}]}}
        return len(json.dumps(envelope, default=str).encode())
    items_key = next((k for k in ("programs", "families", "members", "items", "sites") if isinstance(result.get(k), list)), None)
    if not items_key:
        return result
    original = result[items_key]
    kept = []
    for item in original:
        candidate = dict(result, **{items_key: kept + [item]})
        if wire_size(candidate) <= DETAIL_BUDGET - _WIRE_ID_RESERVE:
            kept.append(item)
        elif not kept:
            kept.append(_clip(item))
            result["budget_shortened"] = True
            break
        else:
            result["budget_shortened"] = True
            break
    if len(kept) < len(original):
        result["budget_shortened"] = True
    result[items_key] = kept
    page = result.get("page")
    if page and result["budget_shortened"]:
        page["returned"] = len(kept)
        nxt = page["offset"] + len(kept)
        page["next_offset"] = nxt if nxt < page["total"] else None
    return result


def _family_id(p):
    return str(p.get("family_id") or "")


def census_overview(census):
    stats = census.get("source_stats") or {}
    source_counts = {}
    for source, fields in (("vbios", ("images", "conflicts_excluded", "tables", "errors")),
                           ("stock", ("record_counts", "unsegmented", "errors")),
                           ("firmware", ("files", "root_available", "unsegmented", "errors"))):
        row = stats.get(source) or {}
        clean = {}
        for field in fields:
            value = row.get(field)
            if isinstance(value, list): clean[field] = len(value)
            elif isinstance(value, dict): clean[field] = {str(k): v for k, v in value.items() if isinstance(v, (int, float, str, bool))}
            elif isinstance(value, (int, float, str, bool)): clean[field] = value
        source_counts[source] = clean
    coverages = sorted(float((p.get("reachable_code") or {}).get("coverage")) for p in census.get("programs", [])
                       if (p.get("reachable_code") or {}).get("coverage") is not None)
    if coverages:
        mid = len(coverages) // 2
        median = coverages[mid] if len(coverages) % 2 else (coverages[mid - 1] + coverages[mid]) / 2
        coverage_note = f"Reachable coverage is low (median {median:.1%}); an empty filtered result is not negative evidence, including for writes."
    else:
        coverage_note = LOW_COVERAGE_LIMITATION
    return {"schema": census.get("schema"), "algorithm": census.get("algorithm"),
        "totals": {"programs": len(census.get("programs", [])), "families": len(census.get("families", [])),
                   "decode_successes": census.get("decode_successes", 0), "decode_failures": len(census.get("decode_failures", [])),
                   "programs_with_unknown_opcode_forms": sum(1 for p in census.get("programs", []) if _unknown_forms(p)),
                   "family_edges": census.get("family_edges", sum(len(x.get("members", [])) for x in census.get("families", [])))},
        "source_counts": source_counts,
        "views": {"programs": "limit, offset; filters family/engine/chip/opcode_form/io_register/high_part",
                  "families": "limit, offset", "family": "family, limit, offset", "program": "program_id; optional section, limit, offset",
                  "sites": "filters, limit, offset; opcode_form returns matching instruction occurrences",
                  "decode_failures": "limit, offset", "source_errors": "limit, offset"},
        "count_definitions": OVERVIEW_DEFINITIONS,
        "detail_budget_bytes": DETAIL_BUDGET,
        "analysis_limitations": [IO_READ_LIMITATION, coverage_note],
        "full_detail": "Use python3 -m vbioslab program-census or program_census library for full records."}


def _program(census, key):
    key = str(key).strip().lower()
    exact = [p for p in census.get("programs", []) if p.get("program_id", "").lower() == key]
    matches = exact or [p for p in census.get("programs", []) if p.get("program_id", "").lower().startswith(key)]
    if not matches:
        raise ValueError("program_id did not match any program")
    if len(matches) > 1:
        raise ValueError("ambiguous program_id prefix; provide a longer prefix")
    return matches[0]


def _match_filters(p, args):
    if args.get("family") and _family_id(p).lower() != args["family"].lower(): return False
    if args.get("engine") and args["engine"].lower() not in [str(x).lower() for x in (p.get("engine") or [])]: return False
    if args.get("chip") and args["chip"].lower() not in [str(x).lower() for x in (p.get("chips") or [])]: return False
    if args.get("opcode_form") and args["opcode_form"] not in (p.get("opcode_histogram") or {}): return False
    for arg, section, field in (("io_register", "io_accesses", "register"), ("high_part", "high_address_accesses", "high_part")):
        if args.get(arg) is not None:
            val = int(args[arg], 0) if isinstance(args[arg], str) else int(args[arg])
            expected = val if arg == "io_register" else f"0x{val:x}"
            if not any(x.get(field) == expected for x in p.get(section, [])): return False
    return True


def _site_summary(site, category):
    fields = {"unnamed_sites": ("pc", "form", "listing", "bytes"),
              "io_accesses": ("pc", "operation", "destination_register", "register", "register_hex", "register_name", "resolution", "value", "value_hex"),
              "high_address_accesses": ("pc", "operation", "high_part", "address", "address_hex", "width"),
              "unresolved_data_accesses": ("pc", "operation", "width", "address_source", "address_register", "address_offset"),
              "read_derived_data_accesses": ("pc", "operation", "width", "address", "address_hex", "read_origins", "known_high_parts")}[category]
    return {k: site[k] for k in fields if k in site}


def _project_section_item(item, section):
    if not isinstance(item, dict) or section not in SECTION_FIELDS:
        return item
    allowed = SECTION_FIELDS[section]
    out = {}
    for key in allowed:
        if key not in item: continue
        value = item[key]
        if section == "provenance" and key == "provenance" and isinstance(value, dict):
            value = {n: v for n, v in value.items() if n in ("image", "device", "subsystem") and isinstance(v, (str, int, float, bool, type(None)))}
        elif section == "provenance" and key == "segmentation_fields" and isinstance(value, dict):
            value = {n: value[n] for n in ("code_start", "descriptor_version", "dmem_load_size", "dmem_offset", "imem_load_size", "stored_size", "uncompressed_size") if n in value}
        out[key] = value
    return out


def _filters_present(args):
    return any(args.get(k) is not None and args.get(k) != "" for k in (*SITE_FILTERS, "program_id"))


def _filter_limitations(args, total):
    notes = []
    if args.get("io_register") is not None:
        notes.append(IO_READ_LIMITATION)
    if total == 0 and _filters_present(args):
        notes.append(LOW_COVERAGE_LIMITATION)
    return notes


def _site_items(ps, args):
    sites = []
    for p in ps:
        if not _match_filters(p, args): continue
        if args.get("opcode_form"):
            for site in p.get("opcode_sites", []):
                if site.get("form") != args["opcode_form"]: continue
                if args.get("io_register") is not None and site.get("register") != args["io_register"]: continue
                if args.get("high_part") is not None and site.get("high_part") != f"0x{args['high_part']:x}": continue
                sites.append({"program_id": p["program_id"], "family_id": p.get("family_id"),
                              "category": "opcode_instructions", **site})
            continue
        for category in ("unnamed_sites", "io_accesses", "high_address_accesses", "unresolved_data_accesses", "read_derived_data_accesses"):
            for site in p.get(category, []):
                if args.get("io_register") is not None:
                    iv = int(args["io_register"], 0) if isinstance(args["io_register"], str) else int(args["io_register"])
                    if site.get("register") != iv: continue
                if args.get("high_part") is not None:
                    hv = int(args["high_part"], 0) if isinstance(args["high_part"], str) else int(args["high_part"])
                    if site.get("high_part") != f"0x{hv:x}": continue
                sites.append({"program_id": p["program_id"], "family_id": p.get("family_id"), "category": category,
                              **_site_summary(site, category)})
    return sites


_VIEW_FILTERS = {
    None: (), "programs": ("family", "engine", "chip", "opcode_form", "io_register", "high_part"),
    "families": (), "family": ("family",), "program": ("program_id", "section"),
    "sites": ("family", "engine", "chip", "opcode_form", "io_register", "high_part"),
    "decode_failures": (), "source_errors": (),
}
_SCOPE_FILTERS = ("sources", "chips", "firmware_root")
_PAGING_FILTERS = ("limit", "offset")


def _positive_int(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _register_int(value, name):
    if type(value) is int:
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = int(value, 0)
        except ValueError:
            raise ValueError(f"{name} must be an integer or a base-prefixed integer string (for example 0xc08)") from None
    else:
        raise ValueError(f"{name} must be an integer or a base-prefixed integer string (for example 0xc08)")
    if parsed < 0:
        raise ValueError(f"{name} must be non-negative")
    return parsed


def _stat_row(path, relative=None):
    try:
        st = path.stat()
    except OSError as exc:
        return (relative or str(path), "unavailable", type(exc).__name__)
    return (relative or str(path), st.st_size, st.st_mtime_ns, st.st_ino)


def _input_fingerprint(sources, index_path, chips, firmware_root):
    """Cheap memo invalidation based on metadata for every source file."""
    start = time.perf_counter()
    rows = []
    if "vbios" in sources:
        if index_path is None:
            index_path = os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json"))
        index = Path(index_path).expanduser().resolve()
        index_stat = _stat_row(index)
        rows.append(("index", index_stat))
        if len(index_stat) == 4:
            paths = program_census._VBIOS_INPUT_PATHS.get(str(index), ())
            rows.append(("vbios_images", tuple(_stat_row(Path(p)) for p in paths)))
    if "stock" in sources:
        try:
            stock_path = program_census.firmware._cfg_path("VBIOSLAB_STOCK_OBJECT", "stock_object")
            rows.append(("stock_object", _stat_row(stock_path)))
        except RuntimeError as exc:
            rows.append(("stock_object", "unavailable", type(exc).__name__))
    if "firmware" in sources:
        root = Path(firmware_root or os.environ.get("VBIOSLAB_FIRMWARE_ROOT", "/lib/firmware/nvidia")).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"firmware_root is unavailable: {root}")
        files = sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: p.relative_to(root).as_posix())
        rows.append(("firmware_root", str(root), tuple(_stat_row(p, p.relative_to(root).as_posix()) for p in files)))
    try:
        envydis = program_census.firmware._cfg_path("VBIOSLAB_ENVYTOOLS", "envytools") / "build/envydis/envydis"
        rows.append(("envydis", _stat_row(envydis)))
    except RuntimeError as exc:
        rows.append(("envydis", "unavailable", type(exc).__name__))
    encoded = json.dumps(rows, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest(), (time.perf_counter() - start) * 1000.0


def _valid_values(values, label, value, max_items=40):
    valid = sorted(set(str(x) for x in values), key=str.casefold)
    if str(value).casefold() not in {x.casefold() for x in valid}:
        shown = ", ".join(valid[:max_items])
        tail = f", … ({len(valid)} total)" if len(valid) > max_items else ""
        raise ValueError(f"unknown {label} {value!r}; valid values: {shown}{tail}")
    return next(x for x in valid if x.casefold() == str(value).casefold())


def _overview_values(census, limit=40):
    programs = census.get("programs", [])
    values = {
        "chips": sorted(set(program_census.DEFAULT_STOCK_CHIPS) | {str(x) for p in programs for x in p.get("chips", [])}),
        "engines": sorted({str(x) for p in programs for x in p.get("engine", [])}),
        "families": sorted({str(p.get("family_id")) for p in programs if p.get("family_id")}),
        "opcode_forms": sorted({str(k) for p in programs for k in (p.get("opcode_histogram") or {})}),
    }
    return {k: {"values": v[:limit], "truncated": len(v) > limit, "total": len(v)} for k, v in values.items()}


def _reply(result, args, sources, chips, firmware_root):
    filters = {name: args.get(name) for name in ("view", "program_id", "family", "section", "opcode_form", "io_register", "high_part", "engine", "chip") if args.get(name) is not None}
    result["filters"] = filters
    root_available = None
    if "firmware" in sources:
        root_path = Path(firmware_root or os.environ.get("VBIOSLAB_FIRMWARE_ROOT", "/lib/firmware/nvidia")).expanduser()
        root_available = root_path.is_dir()
    result["scope"] = {"sources": list(sources), "chips": list(chips), "chips_apply_to": "stock source only",
                       "firmware_root_available": root_available}
    if "vbios" in sources and _INDEX_INFO is not None:
        result["index"] = dict(_INDEX_INFO)
    if "firmware" in sources:
        result["root_available"] = root_available
        if isinstance(result.get("source_counts"), dict):
            result["source_counts"].setdefault("firmware", {})["root_available"] = root_available
    return result


def _coverage_limitation(programs, fallback=()):
    values = sorted(float((p.get("reachable_code") or {}).get("coverage")) for p in programs
                    if (p.get("reachable_code") or {}).get("coverage") is not None)
    if not values:
        values = sorted(float((p.get("reachable_code") or {}).get("coverage")) for p in fallback
                        if (p.get("reachable_code") or {}).get("coverage") is not None)
        if not values:
            return "Reachable coverage is low (median about 13%); no programs matched these filters, so the empty result is not negative evidence."
        no_match = True
    else:
        no_match = False
    mid = len(values) // 2
    median = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
    lead = "No programs matched; corpus" if no_match else "Matched-program"
    return (f"{lead} reachable coverage: n={len(values)}, median={median:.1%}, "
            f"range={values[0]:.1%}–{values[-1]:.1%}; an empty site result is not negative evidence.")


def _matched_programs(ps, args, ignore_io_register=False):
    effective = dict(args)
    if ignore_io_register:
        effective["io_register"] = None
    return [p for p in ps if _match_filters(p, effective)]



def _check_vbios_index(source_key, index_path):
    """Same index-stamp contract as vbios_find/census/select: a census built from an inventory written by another
    vbios-lab version would mix that version's decode with this one's, so refuse it (or warn under the override).
    Returns the index provenance for the reply, or None when the vbios source is not used."""
    if "vbios" not in source_key:
        return None
    import corpuslib
    idx_path = str(Path(index_path or os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json"))).expanduser())
    _header, _recs, prov = corpuslib.load_index(idx_path)
    warning = corpuslib.check_stamp(prov)
    info = {k: prov.get(k) for k in ("path", "tool", "server_tool", "version_match", "built", "records", "roots")}
    if warning:
        info["warning"] = warning
    return info

def fw_program_census(view=None, program_id=None, family=None, section=None, opcode_form=None, io_register=None,
                      high_part=None, engine=None, chip=None, limit=DEFAULT_LIMIT, offset=0,
                      sources=None, index_path=None, chips=None, firmware_root=None, **extra):
    valid_args = ("view", "program_id", "family", "section", "opcode_form", "io_register", "high_part", "engine", "chip",
                  "limit", "offset", "sources", "index_path", "chips", "firmware_root")
    if extra:
        raise ValueError(f"unknown argument(s): {', '.join(sorted(extra))}; valid arguments: {', '.join(valid_args)}")
    if view not in VIEWS and view is not None:
        raise ValueError("unknown view; valid views: " + ", ".join(VIEWS))
    allowed = set(_VIEW_FILTERS[view]) | set(_SCOPE_FILTERS) | set(_PAGING_FILTERS)
    supplied = {"program_id": program_id, "family": family, "section": section, "opcode_form": opcode_form,
                "io_register": io_register, "high_part": high_part, "engine": engine, "chip": chip}
    ignored = sorted(k for k, value in supplied.items() if value is not None and value != "" and k not in allowed)
    if ignored:
        raise ValueError(f"unsupported argument(s) for view={view or 'overview'}: {', '.join(ignored)}")
    limit = _positive_int(limit, "limit")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    if limit > MAX_LIMIT:
        limit = MAX_LIMIT
    if io_register is not None:
        io_register = _register_int(io_register, "io_register")
    if high_part is not None:
        high_part = _register_int(high_part, "high_part")
    if io_register is not None and high_part is not None:
        raise ValueError("io_register and high_part cannot be combined; they select different access types")
    if sources is not None and not isinstance(sources, (list, tuple)):
        raise ValueError("sources must be an array of source names")
    if chips is not None and not isinstance(chips, (list, tuple)):
        raise ValueError("chips must be an array of stock chip names")
    if sources is not None and any(not isinstance(x, str) for x in sources):
        raise ValueError("sources values must be strings: firmware, stock, vbios")
    if chips is not None and any(not isinstance(x, str) for x in chips):
        raise ValueError("chips values must be strings")
    source_key = tuple(sorted(set(sources if sources is not None else ("vbios", "stock", "firmware"))))
    if not source_key:
        raise ValueError("sources must include at least one of vbios, stock, firmware")
    unknown_sources = sorted(set(source_key) - {"vbios", "stock", "firmware"})
    if unknown_sources:
        raise ValueError("unknown source(s): " + ", ".join(unknown_sources) + "; valid values: firmware, stock, vbios")
    chip_key = tuple(sorted({str(x).upper() for x in (chips if chips is not None else program_census.DEFAULT_STOCK_CHIPS)}))
    invalid_chips = sorted({str(x) for x in chip_key if str(x).upper() not in program_census.DEFAULT_STOCK_CHIPS})
    if invalid_chips:
        raise ValueError("unknown stock chip(s): " + ", ".join(invalid_chips) + "; valid values: " +
                         ", ".join(program_census.DEFAULT_STOCK_CHIPS))
    global _INDEX_INFO
    _INDEX_INFO = _check_vbios_index(source_key, index_path)
    env_key = tuple(os.environ.get(name) for name in ("VBIOSLAB_CONFIG", "VBIOSLAB_INDEX", "VBIOSLAB_ENVYTOOLS",
                                                       "VBIOSLAB_FIRMWARE_ROOT", "VBIOSLAB_PROGRAM_CACHE"))
    fingerprint, fingerprint_ms = _input_fingerprint(source_key, index_path, chip_key, firmware_root)
    cache_key = (source_key, index_path, chip_key, firmware_root, env_key, fingerprint)
    global _CENSUS_CACHE_KEY, _SITE_CACHE_KEY, _SITE_CACHE, _PROGRAMS_CACHE_KEY, _PROGRAMS_CACHE
    if cache_key != _CENSUS_CACHE_KEY:
        _CENSUS_CACHE.clear()  # keep at most one corpus resident in addition to active result
        built = program_census.build_census(sources=source_key,
            index_path=index_path, chips=chip_key, firmware_root=firmware_root)
        if "vbios" in source_key and str(Path(index_path or os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json"))).expanduser().resolve()) in program_census._VBIOS_INPUT_PATHS:
            post_fingerprint, post_ms = _input_fingerprint(source_key, index_path, chip_key, firmware_root)
            fingerprint_ms += post_ms
            cache_key = (source_key, index_path, chip_key, firmware_root, env_key, post_fingerprint)
        _CENSUS_CACHE[cache_key] = built
        _CENSUS_CACHE_KEY = cache_key
        _SITE_CACHE_KEY = None
        _SITE_CACHE = None
        _PROGRAMS_CACHE_KEY = None
        _PROGRAMS_CACHE = None
    census = _CENSUS_CACHE[cache_key]
    args = locals()
    # Empty strings are absent; numbers remain valid zero filters.
    for k, v in list(args.items()):
        if isinstance(v, str) and not v.strip(): args[k] = None
    args["io_register"] = io_register
    args["high_part"] = high_part
    args["limit"] = limit
    args["offset"] = offset
    if args["view"] is None:
        out = census_overview(census)
        out["valid_values"] = _overview_values(census)
        out["fingerprint_ms"] = round(fingerprint_ms, 3)
        return _reply(out, args, source_key, chip_key, firmware_root)
    ps = census.get("programs", []); fams = census.get("families", [])
    view = args["view"]
    chips_known = set(program_census.DEFAULT_STOCK_CHIPS)
    engines_known, families_known, opcode_forms_known = set(), set(), set()
    for p in ps:
        chips_known.update(str(x).upper() for x in p.get("chips", []))
        engines_known.update(str(x) for x in p.get("engine", []))
        if p.get("family_id"): families_known.add(str(p["family_id"]))
        opcode_forms_known.update((p.get("opcode_histogram") or {}).keys())
    if args.get("chip") is not None: args["chip"] = _valid_values(chips_known, "chip", args["chip"])
    if args.get("engine") is not None: args["engine"] = _valid_values(engines_known, "engine", args["engine"])
    if args.get("family") is not None: args["family"] = _valid_values(families_known, "family", args["family"])
    if args.get("opcode_form") is not None: args["opcode_form"] = _valid_values(opcode_forms_known, "opcode_form", args["opcode_form"])
    if view == "family" and args.get("family") is None:
        valid = ", ".join(sorted(families_known)[:40])
        raise ValueError("family is required for view=family; valid values: " + valid)
    filtered = _filters_present(args)
    def finish(out, candidates=None):
        if filtered:
            out.setdefault("limitations", []).append(_coverage_limitation(candidates or [], ps))
        if io_register is not None:
            candidate_programs = _matched_programs(ps, args, ignore_io_register=True)
            with_unresolved = [p for p in candidate_programs if any(
                a.get("register") is None and str(a.get("operation", "")).startswith("iowr")
                for a in p.get("io_accesses", []))]
            out["unresolved_register_write_programs_in_scope"] = len(with_unresolved)
            out["unresolved_register_write_sites_in_scope"] = sum(
                1 for p in with_unresolved for a in p.get("io_accesses", [])
                if a.get("register") is None and str(a.get("operation", "")).startswith("iowr"))
            out["unresolved_register_scope"] = "programs matching the other filters; io_register itself is excluded because unresolved register operands cannot match a numeric offset"
            out.setdefault("limitations", []).append(IO_READ_LIMITATION)
        out["fingerprint_ms"] = round(fingerprint_ms, 3)
        return _bounded(_reply(out, args, source_key, chip_key, firmware_root))
    if view == "programs":
        filter_key = tuple((k, args.get(k)) for k in SITE_FILTERS)
        programs_key = (cache_key, filter_key)
        if programs_key != _PROGRAMS_CACHE_KEY:
            _PROGRAMS_CACHE = [p for p in ps if _match_filters(p, args)]
            _PROGRAMS_CACHE_KEY = programs_key
        matched = _PROGRAMS_CACHE
        selected, page = _page(matched, limit, offset)
        items = [_summary(p, chip=args.get("chip")) for p in selected]
        out = {"view": view, "programs": items, "page": page, "limitations": [],
               "count_definitions": program_census.firmware.UNIT_DEFINITIONS}
        return finish(out, matched)
    if view == "families":
        selected, page = _page(fams, limit, offset)
        items = [{"family_id": f.get("family_id"), "member_count": len(f.get("members", [])),
                  **{k: f[k] for k in ("method", "relationship", "threshold") if k in f}} for f in selected]
        return finish({"view": view, "families": items, "page": page})
    if view == "family":
        key = str(args["family"] or "").lower()
        family_row = next((f for f in fams if str(f.get("family_id") or "").lower() == key), None)
        members = family_row.get("members", []) if family_row else None
        if members is None: raise ValueError("unknown family")
        canonical = family_row.get("family_id")
        items, page = _page(members, limit, offset)
        byid = {p["program_id"]: p for p in ps}
        family_programs = [byid[pid] for pid in members if pid in byid]
        family_chips = sorted({chip for p in family_programs for chip in p.get("chips", [])})
        coverages = [(p.get("reachable_code") or {}).get("coverage") for p in family_programs]
        coverages = sorted(float(x) for x in coverages if x is not None)
        family_coverage = None
        if coverages:
            middle = len(coverages) // 2
            median = coverages[middle] if len(coverages) % 2 else (coverages[middle - 1] + coverages[middle]) / 2
            family_coverage = {"programs": len(coverages), "median": median, "min": coverages[0], "max": coverages[-1]}
        return finish({"view": view, "family": canonical, "members": items, "chips": family_chips,
                       "reachable_coverage": family_coverage, "page": page}, family_programs)
    if view == "program":
        if not args["program_id"]: raise ValueError("program_id is required for view=program")
        p = _program(census, args["program_id"])
        if args["section"]:
            if args["section"] not in SECTIONS: raise ValueError("unknown section; valid sections: " + ", ".join(SECTIONS))
            data = p.get(args["section"]) or []
            data = list(data.items()) if isinstance(data, dict) else data
            selected, page = _page(data, limit, offset)
            selected = [_project_section_item(item, args["section"]) for item in selected]
            limitations = [IO_READ_LIMITATION] if args["section"] == "io_accesses" else []
            return finish({"view": view, "program_id": p["program_id"], "section": args["section"], "items": selected, "page": page,
                           "limitations": limitations}, [p])
        return finish({"view": view, **_summary(p, chip=args.get("chip")),
                       "count_definitions": {"program": program_census.firmware.UNIT_DEFINITIONS["program"]}}, [p])
    if view == "sites":
        filter_key = tuple((k, args.get(k)) for k in SITE_FILTERS)
        site_key = (cache_key, filter_key)
        if site_key != _SITE_CACHE_KEY:
            _SITE_CACHE = _site_items(ps, args)
            _SITE_CACHE_KEY = site_key
        items, page = _page(_SITE_CACHE, limit, offset)
        candidates = _matched_programs(ps, args)
        out = {"view": view, "sites": items, "page": page, "limitations": []}
        return finish(out, candidates)
    if view == "decode_failures":
        items = [{k: row[k] for k in ("program_id", "reason") if k in row}
                 for row in census.get("decode_failures", []) if isinstance(row, dict)]
    else:
        items = [{"source": source, **{k: error[k] for k in ("path", "file", "image", "kind", "error", "message", "reason", "record", "chip") if k in error}}
                 for source, row in (census.get("source_stats") or {}).items()
                 for error in (row.get("errors") or []) if isinstance(error, dict)]
    items, page = _page(items, limit, offset)
    return finish({"view": view, "items": items, "page": page})


TOOLS = {"fw_program_census": (fw_program_census,
    "Progressive Falcon census. No arguments returns compact aggregate totals and view guidance. Programs and sites use the same exact opcode_form histogram key; e.g. 'adc b32' or 'iowr I[$r0]'. io_register is a Falcon I/O register byte offset, as integer or 0x-prefixed string. high_part is a full address value such as 0x14000000. chips scopes stock extraction only. Detail pages use positive limit and offset; escaped MCP response budget is 24 KiB and may shorten a page. Unresolved registers and matched-program coverage are reported on filtered replies.",
    {"view": {"type": "string", "enum": list(VIEWS), "description": "Census view; omitted returns overview."},
     "program_id": {"type": "string", "description": "Exact or unique prefix; valid only with view=program."},
     "family": {"type": "string", "description": "Family ID filter for programs/sites, or the required family view key. Valid IDs are listed by the families view."},
     "section": {"type": "string", "enum": list(SECTIONS), "description": "Program detail section; valid only with view=program."},
     "opcode_form": {"type": "string", "description": "Exact normalized opcode histogram key, for example 'adc b32'; same semantics in programs and sites."},
     "io_register": {"type": ["integer", "string"], "description": "Falcon I/O register byte offset; use an integer or 0x-prefixed string such as 0xc08."},
     "high_part": {"type": ["integer", "string"], "description": "Full high address value, for example 0x14000000; cannot combine with io_register."},
     "engine": {"type": "string", "description": "Exact engine name from the census, such as PMU or FECS."},
     "chip": {"type": "string", "description": "Exact program chip filter; valid values are listed in errors and overview."},
     "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "description": "Positive page size; values above the maximum are capped."},
     "offset": {"type": "integer", "minimum": 0, "description": "Zero-based page offset."},
     "sources": {"type": "array", "items": {"type": "string", "enum": ["vbios", "stock", "firmware"]}, "description": "Input sources to include."},
     "index_path": {"type": "string", "description": "Optional VBIOS corpus inventory path."},
     "chips": {"type": "array", "items": {"type": "string", "enum": list(program_census.DEFAULT_STOCK_CHIPS)}, "description": "Stock extraction chip scope only."},
     "firmware_root": {"type": "string", "description": "Firmware root directory; required to exist when firmware source is selected."}},
    [])}
