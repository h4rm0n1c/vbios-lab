"""Values that stock sets over the VBIOS for listed boards (board_rules.json).

Stock's matchers: _nv060129rm compares project, SKU and chip SKU and two exclusive bounds of the build number (all from
BIT 'i'); _nv060128rm compares the BIOS version of BIT 'B'. The VBIOS values shown here come from the decoded sections.
Registry, fuse and other run-time conditions are not evaluated: they are in each rule's `condition` text.
"""
import copy
import json
import pathlib

DATA = json.loads(pathlib.Path(__file__).with_name("board_rules.json").read_text(encoding="utf-8"))
RULES = DATA["rules"]
CHIPS = {c for r in RULES for c in r["chips"]}
INSTANTIATED = (1, 2, 3, 6, 7)          # equation types that stock makes an object for


def board_id(decoded):
    """The board strings and versions stock compares, from the decoded BIT tokens; a value it lacks is None."""
    bit = decoded.get("bit") or {}
    i, b = (bit.get("i") or {}).get("fields") or {}, (bit.get("B") or {}).get("fields") or {}
    project, sku = (i["board_project"].split("-", 1) if i.get("board_project") else (None, None))
    return {"project": project, "sku": sku, "chip_sku": i.get("chip_sku"), "build_number": i.get("build_number"),
            "bios_version": b.get("bios_version"), "oem_version": b.get("oem_version")}


def _board(board, e):
    project, sku, chip_sku, above, below = e
    n = board["build_number"]
    return (board["project"] is not None and n is not None
            and all(want is None or want.rstrip("\0") == board[key]
                    for want, key in ((project, "project"), (sku, "sku"), (chip_sku, "chip_sku")))
            and (above is None or int(above, 16) < n) and (below is None or n < int(below, 16)))


def _version(board, e):
    return board["bios_version"] is not None and all(want is None or int(want, 16) == board[key]
                                                     for want, key in zip(e, ("bios_version", "oem_version")))


def hits(decoded, chip):
    """[(rule, [(change list, matching board entry)])] for one image of chip `chip`."""
    board, out = board_id(decoded), []
    for rule in RULES:
        if chip not in rule["chips"]:
            continue
        got = []
        for lst in rule["lists"]:
            entry = next((e for e in lst["boards"] if _board(board, e)), None)
            if entry and ("bios_versions" not in lst or any(_version(board, e) for e in lst["bios_versions"])):
                got.append((lst, entry))
        if got:
            out.append((rule, got))
    return out


# ---- the VBIOS value of a change ----------------------------------------------------------------

def _section(decoded, name):
    s = decoded.get(name) or {}
    if s.get("status") != "decoded":
        raise LookupError("section %s is %s" % (name, s.get("status") or "absent"))
    return s


def _by_index(entries, i, what):
    for e in entries:
        if e.get("index") == i:
            return e
    raise LookupError("no %s %d" % (what, i))


def _domain_names(decoded):
    return [e.get("domain") for e in _section(decoded, "clock_domains").get("entries") or []]


def _equation(decoded, i):
    equs = _section(decoded, "voltage_map").get("equation_entries")
    if equs is None:
        raise LookupError("the voltage map has no VFE equations")
    if i >= len(equs) or equs[i]["type"] not in INSTANTIATED:
        return None
    return equs[i]


def _vfe(decoded, i, key):
    e = _equation(decoded, i)
    if e is None:
        raise LookupError("the image has no equation 0x%02x" % i)
    if key == "next":
        return e["next"]
    if key in ("lo", "hi"):
        return e["out_range_f32"][key == "hi"]
    if e["type"] != 1:
        raise LookupError("equation 0x%02x is not quadratic" % i)
    return e["coefficients_f32"][int(key[1])]


def _vfe_add(decoded, i):
    e = _equation(decoded, i)
    return None if e is None else {"type": e["type"], "variable": e["variable"], "next": e["next"]}


def _fct(decoded, field):
    out = {str(e["index"]): e[field] for e in _section(decoded, "frequency_controllers")["entries"] if field in e}
    if not out:
        raise LookupError("no frequency controller states this field")
    return out


def _cp(decoded, i, key):
    return _by_index(_section(decoded, "clock_programming")["entries"], i, "clock programming entry")[key]


def _cp_fll(decoded, i, k):
    """The slope limit of the curve of a program: 0 is the voltage (uV) it starts at, 1 the MHz for each uV."""
    got = _by_index(_section(decoded, "clock_programming")["entries"], i, "clock programming entry").get("fll_data")
    if got is None:
        raise LookupError("entry %d is too short for a slope limit" % i)
    return got[k]


def _cp_vfe(decoded, i):
    return _cp(decoded, i, "vf")[0]["vfe_equation"]


def _cp_ratio(decoded, i, domain):
    names = _domain_names(decoded)
    e = _by_index(_section(decoded, "clock_programming")["entries"], i, "clock programming entry")
    for s in e.get("slaves") or []:
        if s.get("domain_index") is not None and s["domain_index"] < len(names) and names[s["domain_index"]] == domain:
            return s["ratio"]
    raise LookupError("entry %d has no %s ratio" % (i, domain))


def _pstate(decoded, domain):
    """{P-state: MHz} of one domain: the P-state 5.0 maximum, or the memory clock of a 4.0 table."""
    s, out = _section(decoded, "pstate"), {}
    for row in s["entries"]:
        if "clocks" in row:
            if row["unused"]:
                continue
            k = domain if isinstance(domain, int) else next((n for n, c in enumerate(row["clocks"])
                                                             if c.get("domain") == domain), None)
            if k is not None and k < len(row["clocks"]):
                out["P%d" % row["pstate"]] = row["clocks"][k]["max_mhz"]
        elif domain == "MCLK" and "memory_clock_mhz" in row and row["pstate_id"] <= 15:
            out["P%d" % (15 - row["pstate_id"])] = row["memory_clock_mhz"]
    if not out:
        raise LookupError("the P-state table gives no such clock")
    return out


def _vp_khz(decoded, name):
    x = (_section(decoded, "virtual_pstate").get("semantic") or {}).get(name)
    if not x or "khz" not in x:
        raise LookupError("the virtual P-state table names no %s clock" % name)
    return x["khz"]


def _vp_selector(decoded, slot):
    for x in (_section(decoded, "virtual_pstate").get("stock") or {}).get("selectors") or []:
        if x["slot"] == slot:
            return x["value"]
    raise LookupError("the virtual P-state header has no selector 0x%02x" % slot)


def _vp_row(decoded, row, domain):
    rows, names = _section(decoded, "virtual_pstate")["entries"], _domain_names(decoded)
    if row >= len(rows) or not rows[row] or domain not in names or "clock_mhz" not in rows[row]:
        raise LookupError("no virtual P-state row %d with a %s clock" % (row, domain))
    return rows[row]["clock_mhz"][names.index(domain)]


def _vmap(decoded, i, key):
    entries = _section(decoded, "voltage_map").get("entries")
    if entries is None or i >= len(entries):
        raise LookupError("no voltage map entry %d" % i)
    return entries[i]["coefficients"][0] if key == "c0" else entries[i][key]


def _vmap_limit(decoded):
    """The two limit entries _nv060909rm edits (header bytes 7 and 12), as {entry: [c0, c2]}."""
    s = _section(decoded, "voltage_map")
    ids = {s["header"].get("byte7"), s["header"].get("byte12")}
    rows = s.get("entries") or []
    if not ids <= set(range(len(rows))):
        raise LookupError("the voltage map header names no two limit entries")
    return {str(i): [rows[i]["coefficients"][0], rows[i]["coefficients"][2]] for i in sorted(ids)}


READERS = {"vfe": _vfe, "vfe_add": _vfe_add, "fct": _fct, "cp": _cp, "cp_fll": _cp_fll, "cp_vfe": _cp_vfe, "cp_ratio": _cp_ratio, "pstate": _pstate,
           "vp_khz": _vp_khz, "vp_selector": _vp_selector, "vp_row": _vp_row, "vmap": _vmap, "vmap_limit": _vmap_limit}


def read(decoded, spec):
    """The VBIOS value a change's `read` names; LookupError when the decoded sections do not give it."""
    return READERS[spec[0]](decoded, *spec[1:])


def _unmet(decoded, rule):
    """The values of `only_if` that the VBIOS does not hold, or that could not be read."""
    out = []
    for spec, want in rule.get("only_if", ()):
        try:
            got = read(decoded, spec)
        except LookupError as exc:
            out.append("%s could not be read: %s" % (" ".join(str(x) for x in spec), exc))
            continue
        if got != want:
            out.append("%s is %s, not %s" % (" ".join(str(x) for x in spec), got, want))
    return out


def _change(decoded, board, c):
    out = {"field": c["field"], "vbios": None, "driver": c["driver"]}
    if "note" in c:
        out["note"] = c["note"]
    if "read" not in c:
        out["vbios_reason"] = c["no_vbios_value"]
    else:
        try:
            out["vbios"] = read(decoded, c["read"])
        except LookupError as exc:
            out["vbios_reason"] = str(exc)
        else:
            if out["vbios"] is None:
                out["vbios_reason"] = ("the equation names no next one" if c["read"][0] == "vfe"
                                       else "the image has no such equation")
    if "replace" in c and out["vbios"] is None:
        out["driver"] = "a new value for these [old c0, c2, new c0]: %s" % c["replace"]
    elif "replace" in c:                                   # the new value depends on the old one
        old = out["vbios"]
        new = {i: n for i, (c0, c2) in old.items() for was, k, n in c["replace"] if (c0, c2) == (was, k)}
        out["vbios"] = {i: v[0] for i, v in old.items()}
        out["driver"] = dict(out["vbios"], **new)
        if not new:
            out["applies"] = False
    if "build_below" in c and board["build_number"] >= int(c["build_below"], 16):
        out.update(applies=False, why_not="only for a build number below " + c["build_below"])
    return out


def driver_changes(decoded, chip):
    """The profile section: every rule that hits the image, each value as the VBIOS and as the driver has it."""
    board = board_id(decoded)
    out = {"driver": DATA["driver"], "board": board, "rules_checked": len(RULES), "rules": []}
    for rule, lists in hits(decoded, chip):
        unmet = _unmet(decoded, rule)
        for lst, entry in lists:
            row = {"function": rule["function"], "table": rule["table"], "state": rule["state"],
                   "condition": rule["condition"] or "board list and build number only", "board_entry": entry,
                   "changes": [_change(decoded, board, c) for c in lst["changes"]]}
            if "not_established" in rule:
                row["not_established"] = rule["not_established"]
            if unmet:
                row.update(applies=False, why_not="; ".join(unmet))
            # two lists of one function can name the same board and make the same change
            if not any((x["function"], x["changes"]) == (row["function"], row["changes"]) for x in out["rules"]):
                out["rules"].append(row)
    n = len({r["function"] for r in out["rules"]})
    if n:
        out["status"] = "%d of %d rules hit" % (n, len(RULES))
    elif chip in CHIPS:
        out["status"] = "no rule hits (%d checked)" % len(RULES)
    else:
        out["status"] = "no rules for this chip (%d rules, GM107 to GV100 only)" % len(RULES)
    return out


# ---- the equations stock evaluates ----------------------------------------------------------------

def apply_vfe(decoded, chip):
    """(decoded with the VFE equations stock uses, [function names]); (decoded, []) when no rule changes one."""
    todo = [(rule["function"], c) for rule, lists in hits(decoded, chip) if not _unmet(decoded, rule)
            for lst, _entry in lists for c in lst["changes"] if c.get("read", [""])[0] in ("vfe", "vfe_add")]
    vm = decoded.get("voltage_map") or {}
    if not todo or vm.get("status") != "decoded" or "equation_entries" not in vm:
        return decoded, []
    equs, used, stopped = copy.deepcopy(vm["equation_entries"]), [], set()
    for name, c in todo:
        kind, i = c["read"][:2]
        there = i < len(equs) and equs[i]["type"] in INSTANTIATED
        if name in stopped:
            continue
        if kind == "vfe_add":
            if there:                                      # stock cannot add over an equation: it changes nothing
                stopped.add(name)
                continue
            equs += [{"type": 0, "variable": 0, "next": None, "output_type": 0} for _ in range(len(equs), i + 1)]
            new = c["driver"]
            equs[i] = {"type": 1, "variable": new["variable"], "next": None, "output_type": 2,
                       "out_range_f32": [float(new["lo"]), float(new["hi"])],
                       "coefficients_f32": [float(new[k]) for k in ("c0", "c1", "c2")]}
        else:
            key, value = c["read"][2], c["driver"]
            # _nv051029rm and _nv051030rm stop at an equation that is missing; 051029 also at one not quadratic
            if not there or key == "next" and equs[i]["type"] != 1:
                stopped.add(name)
                continue
            if key == "next":
                equs[i]["next"] = value
            elif key in ("lo", "hi"):
                equs[i]["out_range_f32"] = list(equs[i]["out_range_f32"])
                equs[i]["out_range_f32"][key == "hi"] = float(value)
            elif equs[i]["type"] == 1:
                equs[i]["coefficients_f32"] = list(equs[i]["coefficients_f32"])
                equs[i]["coefficients_f32"][int(key[1])] = float(value)
        if name not in used:
            used.append(name)
    return dict(decoded, voltage_map=dict(vm, equation_entries=equs)), used


def apply_programs(decoded, chip):
    """(decoded with the clock programs stock uses, [function names]); (decoded, []) when no rule changes one."""
    cp, out, used = decoded.get("clock_programming") or {}, None, []
    if cp.get("status") != "decoded":
        return decoded, []
    for rule, lists in hits(decoded, chip):
        if rule["table"] != "clock programming" or _unmet(decoded, rule):
            continue
        for c in (c for lst, _entry in lists for c in lst["changes"]):
            kind, i = c["read"][:2]
            e = next((e for e in (out or cp["entries"]) if e["index"] == i), None)
            if e is None or kind == "cp_fll" and e.get("type") != "MASTER_RATIO":       # the only type stock changes
                continue
            if out is None:
                out = copy.deepcopy(cp["entries"])
                e = next(e for e in out if e["index"] == i)
            if kind == "cp_fll":
                e["fll_data"] = list(e.get("fll_data") or (0, 0))
                e["fll_data"][c["read"][2]] = c["driver"]
            elif kind == "cp_ratio":
                j = _domain_names(decoded).index(c["read"][2])
                next(s for s in e["slaves"] if s["domain_index"] == j)["ratio"] = c["driver"]
            elif kind == "cp_vfe":
                e["vf"][0]["vfe_equation"] = c["driver"]
            else:
                e[c["read"][2]] = c["driver"]
            if rule["function"] not in used:
                used.append(rule["function"])
    return (decoded, []) if out is None else (dict(decoded, clock_programming=dict(cp, entries=out)), used)


def text(section):
    """Lines of the text profile."""
    out = ["driver    " + section["status"] + " (stock %s)" % section["driver"]]
    for r in section["rules"]:
        out.append("  %s %s: %s%s" % (r["function"], r["table"], r["state"],
                                      "; does not apply: " + r["why_not"] if r.get("applies") is False else ""))
        out.append("    condition: " + r["condition"])
        for c in r["changes"]:
            vbios = "not available (%s)" % c["vbios_reason"] if c["vbios"] is None else c["vbios"]
            out.append("    %s: VBIOS %s, driver %s%s" % (c["field"], vbios, c["driver"],
                                                       " (does not apply)" if c.get("applies") is False else ""))
    return out
