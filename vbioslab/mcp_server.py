"""vbios-lab as an MCP server (stdio, JSON-RPC 2.0, standard library only).

It never writes the images, sources or objects it reads. Some tools write caches, run other programs or use the
network; each tool's description and annotations say which (tool_catalogue.py). Every reply is compact JSON with a
`vbios_lab` provenance object and is bounded by a size budget (reply.py).

It exposes what vbios-lab already decodes so that an agent asks the instrument instead of writing a
throwaway parser: find an image in the corpus, read its decoded sections, translate between file,
image and stored-pointer coordinates (IFR prefix and expansion-ROM delta applied as stock does), say
which decoded structure an address belongs to, count the corpus by decoded fields, and cite the
stock evidence behind a decode.

    python3 -m vbioslab.mcp_server            (or: python3 -m vbioslab mcp)

The corpus index is an inventory JSON (`vbioslab inventory OUT.json DIR...`); its path comes from
VBIOSLAB_INDEX (default ~/.cache/vbios-lab/corpus-inventory.json).
"""
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if __name__ == "__main__":
    # Run as a script, this module is __main__; modules that `import mcp_server` later (firmware, tools_callsites,
    # program_census) must get this instance, not a second copy with its own corpus index and caches.
    sys.modules.setdefault("mcp_server", sys.modules[__name__])
import reply  # noqa: E402
import tool_catalogue  # noqa: E402
import retrieval  # noqa: E402
import container  # noqa: E402
import profile as vprofile  # noqa: E402  (vbioslab/profile.py, not the stdlib profiler)
import initscript  # noqa: E402
from _version import __version__  # noqa: E402
import objvbios  # noqa: E402
import stock_fields  # noqa: E402
import coverage as vcoverage  # noqa: E402
import pairwise as vpairwise  # noqa: E402
import registers  # noqa: E402
import selection  # noqa: E402
import identity  # noqa: E402
import corpuslib  # noqa: E402
from corpuslib import unique  # noqa: E402
from evidence import CITES  # noqa: E402
from views import summary  # noqa: E402
from nvrs import nvrs_vbios  # noqa: E402
from nvrs_diff import diff as nvrs_diff  # noqa: E402

PROTOCOL = "2025-03-26"
INDEX = os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json"))
MAX_READ = 256
_stock_hal_results = {}
_stock_object_digests = {}


def require_index():
    """The corpus index path, or an error that says how to make one."""
    if not os.path.isfile(INDEX):
        raise FileNotFoundError("corpus index not found: %s (build one with `python3 -m vbioslab inventory OUT.json DIR...` "
                                "and point VBIOSLAB_INDEX at it)" % INDEX)
    return INDEX


def records():
    """All records of the corpus index (cached by corpuslib while the file is unchanged)."""
    return corpuslib.load_index(require_index())[1]


_unique_memo = []


def _corpus():
    """(distinct NVIDIA records, index provenance) for a corpus answer. An index written by another vbios-lab
    version is refused (corpuslib.check_stamp) unless VBIOSLAB_ALLOW_INDEX_MISMATCH=1, which adds a warning to the
    provenance. Records substituted for the index file (tests) carry a provenance that says the stamp was not checked."""
    recs = records()
    prov = next((dict(pv) for _h, rs, pv in corpuslib._index_cache.values() if rs is recs), None)
    if prov is None:
        prov = {"path": os.path.abspath(INDEX), "tool": None, "version_match": None,
                "note": "records were not read from the index file by this server; tool stamp not checked"}
    else:
        warn = corpuslib.check_stamp(prov)
        if warn:
            prov["warning"] = warn
    if not _unique_memo or _unique_memo[0] is not recs:
        _unique_memo[:] = [recs, unique(recs)]
    return _unique_memo[1], prov


def _image_ref(ref, path):
    """How an image argument was resolved: a file path as given, or a SHA-256 prefix through the corpus index."""
    if ref == path:
        return {"given": ref, "resolved_via": "file path"}
    recs = records()
    prov = next((pv for _h, rs, pv in corpuslib._index_cache.values() if rs is recs), {})
    return {"given": ref, "path": path, "resolved_via": "corpus index",
            "index": {k: prov.get(k) for k in ("path", "tool", "server_tool", "version_match")}}


def image_path(ref):
    """A file path, or a full or prefix SHA-256 of an indexed image."""
    if os.path.isfile(ref):
        return ref
    ref = ref.lower()
    hits = {}
    for r in records() if len(ref) >= 8 else ():
        if str(r.get("sha256", "")).startswith(ref):
            hits.setdefault(r["sha256"], []).append(r["path"])
    if len(hits) == 1:          # one image; any of its identical copies will do
        paths = sorted(*hits.values())
        return next((p for p in paths if os.path.isfile(p)), paths[0])
    if len(ref) < 8:
        raise ValueError(f"{ref!r} is not a file; an image can also be named by a SHA-256 prefix of at least 8 hex digits "
                         "from the corpus index (VBIOSLAB_INDEX)")
    raise ValueError(f"{ref!r} is not a file, and matches {len(hits)} different indexed images by SHA-256 prefix")


def _hex(v):
    return f"0x{v:x}" if isinstance(v, int) and not isinstance(v, bool) else v


# ---- tools -----------------------------------------------------------------------------------

def _limit(limit, name="limit"):
    """A row limit: a whole number >= 0 (0 returns counts without rows); anything else is refused, never clamped."""
    try:
        n = int(limit)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number >= 0 (0 returns counts only), not {limit!r}")
    if n < 0:
        raise ValueError(f"{name} must be >= 0 (0 returns counts only), not {n}")
    return n


def _status(count, recs, prov, policy):
    """evidence_status and scope of a corpus answer (COMMON reply convention)."""
    scope = (f"{len(recs)} distinct NVIDIA images of the corpus index {prov.get('path')} "
             f"(written by {prov.get('tool')}); identity conflicts {policy}")
    return {"evidence_status": "found" if count else "not_found", "scope": scope}


def t_find(text="", device="", chip="", bios_version="", generation="", limit=25, identity_conflict=None):
    """Corpus images whose path, board name, device id, chip, generation or BIOS version match."""
    limit = _limit(limit)
    want_device = selection._device(device) if device else ""
    recs, prov = _corpus()
    out = []
    for r in recs:
        s = summary(r)
        is_conflict = bool(identity.conflict(r))
        hay = " ".join(str(x) for x in (r.get("path"), s.get("pci_ids_name"), s.get("bios_version"))).lower()
        dev = str(s.get("device") or "").lower()
        if text and text.lower() not in hay:
            continue
        if want_device and dev != want_device:
            continue
        if chip and str(s.get("family_inferred") or "").upper() != chip.upper():
            continue
        if generation and str(s.get("generation_inferred") or "").lower() != generation.lower():
            continue
        if identity_conflict is not None and is_conflict != bool(identity_conflict):
            continue
        if bios_version and bios_version.lower() not in str(s.get("bios_version") or "").lower():
            continue
        out.append({"sha256": r["sha256"], "path": r["path"], "device": s.get("device"), "chip": s.get("family_inferred"),
                    "generation": s.get("generation_inferred"), "board": s.get("pci_ids_name"),
                    "bios_version": s.get("bios_version"), "file_kind": r.get("file_kind"),
                    "identity_conflict": is_conflict})
    flagged = sum(x["identity_conflict"] for x in out)
    policy = ("included and flagged" if identity_conflict is None else
              "only" if identity_conflict else "excluded (identity_conflict=false)")
    result = {"count": len(out), "identity_conflict_count": flagged, "limit": limit, "returned": min(limit, len(out)),
              "images": out[:limit], **_status(len(out), recs, prov, policy)}
    if not out:
        conds = [(False, "field", k, "=", v) for k, v in (("chip", chip), ("generation", generation), ("device", want_device)) if v]
        conds += [(False, "field", "bios_version", "~", bios_version)] if bios_version else []
        unmatched = selection.unmatched(conds, recs)
        if unmatched:
            result["unmatched_conditions"] = unmatched
    if flagged:
        result["warning"] = (f"{flagged} matching image(s) have identity conflicts, including results beyond limit; "
                             "use identity_conflict=false to exclude or true to select them.")
    result["index"] = prov
    return result


_PROFILE_OPTIONAL = {"memory_selected": "needs `strap` or `row`", "voltage_map_evaluation": "is produced by the command line "
                     "(`vbios-lab profile --voltage-eval`) only"}


def t_profile(image, sections=None, strap=None, path=None, row=None):
    """Decoded sections of one image (vbioslab profile). Without `sections`: identity, containers, BIT
    tokens and the list of available section names with their status. An unknown section name is an error that
    lists the valid names."""
    file = image_path(image)
    p = vprofile.build(file, strap=strap, row=row)
    if not p.get("identity"):
        return p
    ref = {"image_ref": _image_ref(image, file)} if file != image else {}  # provenance when the index named the file
    if any(not i.get("complete", True) for i in (p.get("containers") or {}).get("images") or []):
        ref["incomplete_file"] = ("the file is shorter than the lengths in its image headers: a section that is absent or truncated "
                                  "here can be in the missing part")
    if path:
        return {"identity": p["identity"], "path": path, "value": _subtree(p, path), **ref}
    if sections:
        bad = [k for k in sections if k not in p]
        if bad:
            raise ValueError("unknown profile section(s): " + ", ".join(
                f"{k} ({_PROFILE_OPTIONAL[k]})" if k in _PROFILE_OPTIONAL else k for k in bad)
                + ". Valid names: " + ", ".join(sorted(p)))
        return {**{k: p.get(k) for k in ["identity", *sections]}, **ref}
    avail = {k: (v.get("status") if isinstance(v, dict) and "status" in v else "absent" if v is None else "present")
             for k, v in p.items() if k not in ("identity", "containers", "bit", "citations")}
    cont = _containers(p["containers"])
    cont["stock_objvbios"].update(_stock_resolve_check(p, cont))
    return {"identity": p["identity"], "containers": cont,
            "bit_tokens": p["bit"].get("tokens"), "bit_pointers": _pointers(p), "sections": avail,
            "census_names": {**selection.PROFILE_NAMES, "note": "names of these profile sections in vbios_census/"
                             "vbios_select has: and version: conditions; every other section has the same name there"},
            **ref}


CODE_TYPES = {0: "legacy x86 (image 0)", 3: "UEFI", 0xe0: "NVIDIA 0xe0", 0x70: "NVIDIA 0x70 (InfoROM/data)"}


def _containers(c):
    """Containers with the image chain in hex and stock's OBJVBIOS expansion fields derived from it:
    +0x1250 = length of the first code-type-0 image; +0x124c (_nv059989rm, gr_level.rs) = offset of the
    code-type 0xe0 image less the legacy length, from the first point the walk has seen both; getters add
    +0x124c to a stored pointer strictly greater than +0x1250 (_nv060038rm)."""
    out = dict(c)
    imgs = c.get("images") or []
    out["images"] = [{"offset": _hex(i["rel"]), "length": _hex(i["length"]), "code_type": _hex(i["code_type"]),
                      "kind": CODE_TYPES.get(i["code_type"], "other"), "last": i.get("last"),
                      "complete": i.get("complete")} for i in imgs]
    f1250, f124c = container.stock_expansion_fields(imgs)
    out["stock_objvbios"] = {"0x1250": _hex(f1250 or 0), "0x124c": _hex(f124c or 0),
                             "rule": "stored pointer > +0x1250 -> pointer + +0x124c (_nv060038rm, _nv060069rm)"}
    return out


def _stock_resolve_check(p, cont):
    """Whether the profile's expansion pair agrees with stock's OBJVBIOS +0x1250/+0x124c pair from the image chain:
    every stored pointer must resolve alike under both."""
    so = cont["stock_objvbios"]
    f1250, f124c = int(so["0x1250"], 16), int(so["0x124c"], 16)
    e = p["containers"].get("expansion") or {}
    exp = (e.get("image0_end", 0), e.get("delta", 0))
    differ = [k for k, v in _pointers(p).items()
              if container.resolve(int(v["stored"], 16), exp) != (lambda st: st + f124c if st > f1250 else st)(int(v["stored"], 16))]
    return {"pointers_resolve_alike": not differ, "differing_pointers": differ}


def _subtree(obj, path):
    """obj at a dotted path with [n] indexes, e.g. memory_tables.clock.rows[3]."""
    import re
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if part.startswith("["):
            obj = obj[int(part[1:-1])]
        elif isinstance(obj, dict) and part in obj:
            obj = obj[part]
        else:
            keys = sorted(obj) if isinstance(obj, dict) else None
            raise KeyError("no %r at this level; keys: %s" % (part, keys))
    return obj


def _pointers(p):
    """Every stored table pointer the decode found: name -> {stored, image, file}."""
    c = p["containers"]
    base = c.get("prefix_bytes") or 0
    exp = ((c.get("expansion") or {}).get("image0_end", 0), (c.get("expansion") or {}).get("delta", 0))
    out = {}

    def walk(x, path):
        if isinstance(x, dict):
            for k, v in x.items():
                if k.endswith("_ptr") and isinstance(v, int) and not isinstance(v, bool) and v:
                    img = container.resolve(v, exp)
                    out[f"{path}.{k}".strip(".")] = {"stored": _hex(v), "image": _hex(img), "file": _hex(img + base)}
                elif isinstance(v, (dict, list)):
                    walk(v, f"{path}.{k}")
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")
    walk(p["bit"].get("decoded"), "bit")
    walk(p.get("display"), "display")
    # 'P' dwords without a decoder are table pointers too (public layout). Without them an address in such a table got
    # the name of the next lower table that has a decoder.
    for off, v in (((p["bit"].get("decoded") or {}).get("P") or {}).get("public_pointers") or {}).items():
        if v and container.resolve(v, exp) + base < (p["identity"].get("size") or 0):
            img, name = container.resolve(v, exp), corpuslib.NAMES.get(off)
            out[f"bit.P.public_pointers.{off}" + (f" ({name})" if name else "")] = {"stored": _hex(v), "image": _hex(img), "file": _hex(img + base)}
    return out


def _declared_size(h):
    """The bytes that a decoded table header declares (header and entries), or None. Data behind the entries that the
    header does not count is not in it, so this is a lower bound."""
    def many(part):
        size, n = h.get(part + "_size"), h.get(part + "_count")
        return size * n if isinstance(size, int) and isinstance(n, int) else 0
    if isinstance(h.get("declared_bytes"), int):
        return h["declared_bytes"]
    if not isinstance(h.get("header_size"), int):
        return None
    if "channel_entry_size" in h:
        return h["header_size"] + h["channel_entry_size"] * h["channel_count"] + h["relationship_entry_size"] * h["relationship_count"]
    unit = next((h[k] for k in ("entry_size", "base_entry_size", "row_size", "record_size") if isinstance(h.get(k), int)), None)
    n = next((h[k] for k in ("entry_count", "row_count", "declared") if isinstance(h.get(k), int)), None)
    if unit is None or n is None:
        return None
    unit += sum(many(p) for p in ("strap_entry", "extended_entry", "sub_entry"))
    if isinstance(h.get("clock_entry_size"), int) and isinstance(h.get("clock_count"), int):
        unit += h["clock_entry_size"] * h["clock_count"]
    return h["header_size"] + many("index") + many("level_entry") + n * unit


def _extents(p):
    """Decoded sections with a start and a declared size: [(image offset, size, section path)]."""
    out = []

    def walk(x, path):
        if isinstance(x, dict):
            size = _declared_size(x["header"]) if isinstance(x.get("header"), dict) else None
            if isinstance(x.get("rel"), int) and size:
                out.append((x["rel"], size, path))
            for k, v in x.items():
                walk(v, f"{path}.{k}".strip("."))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")
    walk(p, "")
    return out


def t_locate(image, offset, space="pointer"):
    """Translate one address between `pointer` (a value stored in the ROM), `image` (relative to the
    first PCI image) and `file` coordinates, and name the tables that start at it, hold it, or start just below it."""
    path = image_path(image)
    p = vprofile.build(path)
    c = p["containers"]
    base = c.get("prefix_bytes") or 0
    end0, delta = (c.get("expansion") or {}).get("image0_end", 0), (c.get("expansion") or {}).get("delta", 0)
    value = int(offset, 0) if isinstance(offset, str) else int(offset)
    if space == "pointer":
        img = container.resolve(value, (end0, delta))
    elif space == "image":
        img = value
    elif space == "file":
        img = value - base
    else:
        raise ValueError("space must be pointer, image or file")
    tables = sorted(((int(v["image"], 16), k) for k, v in _pointers(p).items()), reverse=True)
    at = [k for o, k in tables if o == img]
    below = next(((k, _hex(img - o)) for o, k in tables if o < img), None)
    # The smallest decoded table that holds the address; a table that starts inside another one is the smaller.
    held = min(((size, start, name) for start, size, name in _extents(p) if start <= img < start + size), default=None)
    images = [i for i in c.get("images", []) if i.get("rel") is not None and i["rel"] <= img < i["rel"] + (i.get("length") or 0)]
    return {"file_kind": c.get("file_kind"), "image_base": _hex(base),
            "expansion": {"image0_end": _hex(end0), "delta": _hex(delta),
                          "rule": "stored pointer > +0x1250 (image0_end) -> +0x124c (delta), strictly (_nv060038rm, _nv060069rm)"},
            "input": {"value": _hex(value), "space": space},
            "image_offset": _hex(img), "file_offset": _hex(img + base),
            "in_file": 0 <= img + base < (p["identity"].get("size") or 0),
            "pci_image": images[0] if images else None,
            "tables_at": at,
            "in_table": {"section": held[2], "offset": _hex(img - held[1]), "declared_size": held[0]} if held else None,
            "nearest_table_below": {"name": below[0], "distance": below[1]} if below else None}


def t_read(image, offset, length=64, space="image"):
    """Up to 256 bytes at an address (coordinates as in vbios_locate), as hex."""
    loc = t_locate(image, offset, space)
    start = int(loc["file_offset"], 16)
    requested = int(length)
    n = max(1, min(requested, MAX_READ))
    file = image_path(image)
    with open(file, "rb") as stream:
        stream.seek(start)
        data = stream.read(n)
    out = {"file_offset": loc["file_offset"], "image_offset": loc["image_offset"], "length": len(data), "hex": data.hex()}
    if requested != n or len(data) != n:
        out["requested_length"] = requested
        out["note"] = "; ".join(x for x in (
            f"length is limited to 1..{MAX_READ} bytes; {n} read" if requested != n else "",
            f"the file ends {len(data)} bytes after the offset" if len(data) != n else "") if x)
    if file != image:
        out["image_ref"] = _image_ref(image, file)
    return out


def _conditions(where):
    """Parse select conditions given as MCP strings. "KEY in A,B" may arrive as one string; a malformed
    condition raises ValueError (selection.parse exits for the CLI, which would end this server)."""
    import shlex
    args = []
    for item in where or []:
        args += shlex.split(item) if " in " in item else [item]
    try:
        return selection.parse(args)
    except SystemExit as e:
        raise ValueError(str(e))


def _unknown_fields(names, recs):
    """Field paths (from conditions or group_by) that resolve on no record at all, with close known names."""
    import difflib
    names = [n for n in names if n]
    seen = {n: False for n in names}
    known = set()
    for r in recs:
        s = summary(r)
        known.update(s)
        for n in names:
            if not seen[n]:
                seen[n] = selection.lookup(r, n, s) is not selection.MISSING
        if all(seen.values()):
            return []
    return [{"field": n, "resolves_on_no_image": True, "known_summary_field": n in known, "valid": _names_below(n, recs, known),
             "close_names": [] if n in known else difflib.get_close_matches(n, sorted(known), 3)}
            for n, ok in seen.items() if not ok]


def _is_code(name):
    """True for a field whose number is a version, an id or a mask and not a quantity: shown in hexadecimal."""
    last = name.split(".")[-1]
    return any(w in last for w in ("version", "mask", "selector", "raw", "unknown")) or last in ("id", "rel", "device", "subsystem") \
        or last.endswith(("_id", "_ptr", "_or", "_clear"))


def _names_below(name, recs, known, show=80):
    """Text with the field names that exist at the deepest part of a dotted path that does exist."""
    parts = name.split(".")
    for k in range(len(parts) - 1, 0, -1):
        head, below = ".".join(parts[:k]), set()
        for r in recs:
            for v in (selection.lookup(r, head, {}), selection.section(r, head)):
                if isinstance(v, dict):
                    below.update(v)
        if below:
            return _listed("below " + head, below, show)
    return _listed("summary fields", known, show)


def _listed(what, names, show):
    names = sorted(map(str, names))
    return f"{what}: {', '.join(names[:show])}" + (f" and {len(names) - show} more" if len(names) > show else "")


def _match(where, extra_names=()):
    """The shared part of census and select: conditions checked (device ids normalised, has:/version: section names
    and field names known to the index), every distinct image tested once. Returns a dict with the conditions,
    records, provenance, matching records (identity conflicts included) and the conflicts among them."""
    conds = selection.normalise(_conditions(where))
    recs, prov = _corpus()
    selection.check_sections(conds, recs)
    names = [c[2] for c in conds if c[1] in ("field", "in")] + list(extra_names)
    view = [_domain_view(x, names) for x in recs] if any(n.startswith("pstate40_") for n in names) else recs
    warn = _unknown_fields(names, view)
    if warn:
        raise ValueError("unknown field name(s): " + "; ".join(
            w["field"] + (f" (a summary field of {prov.get('server_tool') or 'this vbios-lab'} that no image of this index "
                          f"has; the index was written by {prov.get('tool')})" if w["known_summary_field"] else
                          f" (close: {', '.join(w['close_names'])})" if w["close_names"] else "")
            + ("" if w["known_summary_field"] else f" ({w['valid']})") for w in warn)
            + ". A field is a summary key (chip, generation, device, ...) or a dotted path into the record that resolves on "
            "at least one image of this index")
    hits = [r for r in view if (lambda s: all(selection.holds(r, s, c) for c in conds))(summary(r))]
    selection.check_values(conds, view)
    explicit = any(c[2] == "identity_conflict" for c in conds if c[1] in ("field", "in"))
    conflicts = [r for r in hits if identity.conflict(r)]
    return {"conds": conds, "recs": recs, "view": view, "prov": prov, "hits": hits, "conflicts": conflicts,
            "explicit": explicit, "unmatched": selection.unmatched(conds, view)}


def _identity_block(m, counted_without):
    """The same identity-conflict account in census and select replies: both counts for the same conditions, so a
    census count and a select count can be compared (census excludes conflicts by default, select includes them)."""
    n, k = len(m["hits"]), len(m["conflicts"])
    if m["explicit"]:
        policy = "as selected by the identity_conflict condition"
    else:
        policy = "excluded (vbios_census default)" if counted_without else "included and flagged (vbios_select default)"
    return {"policy": policy, "conflicts_matching": k, "count_with_conflicts": n, "count_without_conflicts": n - k,
            "note": "vbios_census excludes identity-conflict images by default; vbios_select includes and flags them. "
                    "Both counts for these conditions are given here; add identity_conflict=false or true to choose."}


def t_census(where=None, group_by=None, limit=40):
    """Count distinct corpus images matching `where` (vbioslab select conditions, e.g.
    ["generation=Pascal", "has:memory", "version:bit.P=2"]), grouped by fields (e.g. ["chip",
    "file_kind", "bit.P.version"])."""
    limit = _limit(limit)
    m = _match(where, group_by or [])
    excluded = 0 if m["explicit"] else len(m["conflicts"])
    counted = m["hits"] if m["explicit"] else [r for r in m["hits"] if not identity.conflict(r)]
    groups = {}
    for r in counted:
        s = summary(r)
        key = []
        for g in group_by or []:
            v = selection.lookup(r, g, s)
            key.append("(missing)" if v is selection.MISSING else str(_hex(v) if _is_code(g) else v))
        groups[" | ".join(key) or "all"] = groups.get(" | ".join(key) or "all", 0) + 1
    rows = sorted(groups.items(), key=lambda kv: -kv[1])
    block = _identity_block(m, True)
    out = {"matched": len(counted), "excluded_identity_conflicts": excluded, "group_by": group_by or [],
           "groups": [{"key": k, "count": n} for k, n in rows[:limit]],
           "more_groups": max(0, len(rows) - limit), "identity_conflicts": block,
           **_status(len(counted), m["recs"], m["prov"], block["policy"])}
    if m["unmatched"]:
        out["unmatched_conditions"] = m["unmatched"]
    if excluded:
        out["warning"] = (f"{excluded} identity-conflict image(s) were excluded by default. Add identity_conflict=true "
                          "to examine them explicitly.")
    out["index"] = m["prov"]
    return out


_DOMAIN_NAMES = ("pstate40_domain_status", "pstate40_domain_interpretation", "pstate40_selector",
                 "pstate40_presence_mask", "pstate40_order_walked", "pstate40_order_linear", "pstate40_public_or",
                 "pstate40_present_or", "pstate40_present_clear", "pstate40_lookup_failed")
_domain_cache = {}


def _domain_view(rec, names):
    """The record's P-state 4.0 domain-identity fields for names that start with pstate40_ (extended by view).
    An inventory written before the layer existed has no `domains` in its decoded pstate section: the layer is
    then computed from the image's own P-state 4.0 header under r580-178.04 (the static 580.178.04 rule) and
    cached by (path, sha256). The record is never modified and the interpretation is reported in the field
    pstate40_domain_interpretation."""
    if not any(n.startswith("pstate40_") for n in names):
        return rec
    ps = (rec.get("decoded") or {}).get("pstate")
    if not isinstance(ps, dict) or isinstance(ps.get("domains"), dict):
        return rec
    if ps.get("version") != 0x40 or not isinstance(ps.get("rel"), int):
        return rec
    key = (rec.get("path"), rec.get("sha256"))
    if key not in _domain_cache:
        try:
            import corpuslib, domain_identity
            b = corpuslib.file_bytes(rec)
            _domain_cache[key] = domain_identity.pstate40_domains(b, rec["prefix_bytes"] + ps["rel"], domain_identity.R580)
        except Exception:
            _domain_cache[key] = None
    dom = _domain_cache[key]
    if dom is None:
        return rec
    copy = dict(rec)
    copy["decoded"] = dict(rec.get("decoded") or {})
    ps2 = dict(ps)
    ps2["domains"] = dom
    copy["decoded"]["pstate"] = ps2
    return copy


def t_select(where, limit=50):
    """Distinct corpus images matching vbioslab select conditions."""
    limit = _limit(limit)
    m = _match(where)
    hits = m["hits"]
    flagged = len(m["conflicts"])
    block = _identity_block(m, False)
    out = {"count": len(hits), "identity_conflict_count": flagged, "limit": limit, "returned": min(limit, len(hits)),
           "images": [{"sha256": r["sha256"], "path": r["path"], "identity_conflict": bool(identity.conflict(r))}
                      for r in hits[:limit]],
           "identity_conflicts": block, **_status(len(hits), m["recs"], m["prov"], block["policy"])}
    if m["unmatched"]:
        out["unmatched_conditions"] = m["unmatched"]
    if flagged:
        out["warning"] = (f"{flagged} matching image(s) have identity conflicts, including results beyond limit; "
                           "add identity_conflict=false to exclude or identity_conflict=true to select them.")
    out["index"] = m["prov"]
    return out


def t_cite(keys=None):
    """Evidence behind decoded sections: layer, nvdriver status and the stock function or PR. Without
    keys: the list of keys. An unknown key is an error that lists the valid keys."""
    if not keys:
        return {"keys": sorted(CITES)}
    bad = [k for k in keys if k not in CITES]
    if bad:
        import difflib
        raise ValueError("unknown evidence key(s): " + "; ".join(
            k + (f" (close: {', '.join(difflib.get_close_matches(k, sorted(CITES), 3))})"
                 if difflib.get_close_matches(k, sorted(CITES), 3) else "") for k in bad)
            + ". Valid keys: " + ", ".join(sorted(CITES)))
    return {k: {"layer": CITES[k][0], "status": CITES[k][1], "source": CITES[k][2]} for k in keys}


def t_register(address=None, addresses=None, chip=None, image=None, value=None, sources=None, format="json", include_tools_tests=False, trace=None, query="all",
               nvdriver_offset=0, nvdriver_limit=registers.MAX_REFS):
    """Name, nvdriver references and stock-trace accesses of one or more register addresses (at most 256)."""
    if not chip and image:
        chip = vprofile.build(image_path(image))["identity"].get("family_inferred")
    if not chip:
        raise ValueError("give chip (e.g. GP104, GV100) or an image to take it from")
    if nvdriver_offset < 0 or not 1 <= nvdriver_limit <= registers.MAX_REFS_LIMIT:
        raise ValueError("nvdriver_offset must be >= 0 and nvdriver_limit 1..%d" % registers.MAX_REFS_LIMIT)
    addrs = list(addresses or []) + ([address] if address is not None else [])
    if not addrs or len(addrs) > 256:
        raise ValueError("give 1..256 addresses")
    import stockhal
    selected_sources = tuple(sources or ("name", "nvdriver", "traces"))
    registers.check_chip(chip)
    def stock_static(addr):
        if "stock_static" not in selected_sources:
            return None
        if not stockhal.configured().get("stock_object"):
            return {"evidence_status": "not_available", "reason": "stock object is not configured"}
        try:
            import tools_callsites
            out = tools_callsites.t_stock_register_refs(addr)
        except (OSError, RuntimeError) as exc:
            return {"evidence_status": "not_available", "reason": str(exc)}
        if out.get("evidence_status") in ("found", "not_found", "partial"):
            # What was searched, exactly (the standalone tool's own wording, from one helper).
            out.update(tools_callsites.register_refs_scope())
        return out
    def cross_check(row):
        # A static not_found next to observed trace accesses of the same register: say which to believe.
        ss = row.get("stock_static")
        seen = [t for t in row.get("traces") or [] if t.get("reads") or t.get("writes")]
        if isinstance(ss, dict) and ss.get("evidence_status") == "not_found" and seen:
            ss["observed_in_traces"] = ("%s: the stock driver does access this register, through a form this static "
                                        "search does not cover" % ", ".join("%s %d reads, %d writes" % (
                                            t["trace"], t["reads"], t["writes"]) for t in seen))
    if len(addrs) == 1 and format == "json":
        r = registers.register(chip, addrs[0], value, selected_sources, include_tools_tests, trace=trace, query=query,
                               nvdriver_offset=nvdriver_offset, nvdriver_limit=nvdriver_limit)
        if "stock_static" in selected_sources:
            r["stock_static"] = stock_static(addrs[0])
            cross_check(r)
        if "traces" in r:
            r["trace_meta"] = registers.traces_meta(chip)
        return r
    res = registers.registers(chip, addrs, selected_sources, include_tools_tests, trace, query, nvdriver_offset, nvdriver_limit)
    if "stock_static" in selected_sources:
        for row, addr in zip(res["registers"], addrs):
            row["stock_static"] = stock_static(addr)
            cross_check(row)
    if format == "tsv":
        tables = registers.tsv_tables(res)
        out = {"chip": chip, "sources": list(selected_sources), "traces": res.get("traces"),
               "tsv": tables.pop("registers")}
        out.update({k + "_tsv": v for k, v in tables.items()})
        out["tsv_layout"] = registers.TSV_LAYOUT
        for k in ("chip_check", "name_layer", "falcon_name_layer"):
            if k in res:
                out[k] = res[k]
        return out
    return res

def t_initregs_vs_trace(image, chip, trace=None, format="json", offset=0, limit=25):
    if offset < 0 or limit < 1 or limit > 500: raise ValueError("offset must be >= 0 and limit must be 1..500")
    static = initscript.registers(image_path(image))
    identity = vprofile.build(image_path(image)).get("identity", {})
    image_chip = identity.get("family_inferred") or identity.get("chip") or identity.get("family") or chip
    if chip and image_chip and chip.upper() != image_chip.upper():
        raise ValueError("cross-chip comparison refused: image identifies as %s, requested trace chip is %s" % (image_chip, chip))
    out = registers.compare_initregs(static["records"], image_chip, trace, {"chip": image_chip, "board": identity.get("board") or identity.get("pci_ids_name")}, offset, limit)
    out.update(image=static["image"], static_complete=static["complete"], scripts=static["scripts"])
    if format == "tsv":
        cols = ("block", "trace", "status", "register", "role", "data", "matched_strap_index", "first_matching_write", "segment", "trace_lost_events", "inference")
        lines = ["\t".join(cols)]
        for row in out["rows"]:
            s, o = row["static_firmware_evidence"], row["observed_trace"]
            values = {"block": "0x%06x" % (s["register"] & ~0xfff), "trace": o["trace"], "status": o["status"],
                        "register": "0x%x" % s["register"], "role": s["role"], "data": json.dumps(s.get("data")),
                        "matched_strap_index": o.get("matched_strap_index"), "first_matching_write": json.dumps(o.get("first_matching_write")),
                        "segment": json.dumps(o.get("segment")), "trace_lost_events": o["trace_lost_events"],
                        "inference": row["inference"]}
            lines.append("\t".join(str(values.get(c, "")) for c in cols))
        return {k: v for k, v in out.items() if k != "rows"} | {"tsv": "\n".join(lines), "tsv_columns": list(cols)}
    return out

def t_objvbios(query, image=None):
    """Stock OBJVBIOS rows for an offset, getter function or field name; with an image, their values there."""
    rows = objvbios.lookup(query)
    if not rows:
        return {"query": query, "rows": [], "note": "not in the map (mapped tokens: B, C, M, P v1/v2, V)"}
    if image:
        return objvbios.values(image_path(image), rows)
    return {"query": query, "rows": rows}


def t_stock_fields(object=None, offset=None, chip=None):
    """Stock-derived object-relative fields, with OBJVBIOS BIT rows merged from its authoritative map."""
    rows = stock_fields.lookup(object=object, offset=offset, chip=chip)
    return {"object": object, "offset": offset, "chip": chip, "count": len(rows), "fields": rows}


def _chip_sensitivity(result, selected):
    """How many distinct binding sets the selected tags produced. A binder run with the wrong argument
    order can complete yet ignore the chip tag; identical results on every tag are the symptom."""
    sets = {json.dumps([sorted(rec.get("slots", {}).items()), rec.get("properties", [])], sort_keys=True)
            for tag, rec in result.get("tags", {}).items() if tag in selected}
    out = {"tags": len(selected), "distinct_binding_sets": len(sets)}
    if len(selected) > 1 and len(sets) == 1:
        out["warning"] = ("identical bindings on every selected tag: either this object is chip-independent "
                          "or the binder ignored the chip tag (wrong call form); do not read it as per-chip evidence")
    return out


def _form_provenance(result):
    """How the binders' call forms were chosen, carried by every answer that depends on a binder run."""
    keys = ("form", "forms", "form_status", "form_basis", "classes", "class_check", "form_warning")
    return {k: result.get(k) for k in keys if k in result or k in ("form", "form_status", "form_basis", "classes")}


# Measured 2026-12-20 on the configured 580.178.04 object, one stockhal.py process per object, 12 tags:
# a recorded form takes about 2 s (OBJVOLT 1.9 s, Perf 1.9 s), discovery plus the run about 6 s (Fan 5.5 s).
_STOCK_RUN_SECONDS = {"run": 2, "discover": 6}


def t_stock_hal(object=None, binder=None, form=None, tags=None, slot=None, function=None, diff=None, fields=None, compact=False, on_class=None, run_missing=False):
    """Query cached stock HAL bindings produced by the configured Unicorn Python."""
    import copy
    import time
    import stockhal
    if not object and not binder and not function:
        raise ValueError("provide object or binder")
    if object and binder:
        raise ValueError("provide object or binder, not both")
    if function and (object or binder or form or on_class or slot is not None or diff or fields):
        raise ValueError("function searches every indexed object on its own recorded call form; object, binder, "
                         "form, on_class, slot, diff and fields do not apply to it (tags and run_missing do)")
    if run_missing and not function:
        raise ValueError("run_missing applies only to function; object and binder answers always run missing chips")
    target = object or binder or (None if function else "ClockManager")
    import json as _json
    with open(os.path.join(os.path.dirname(__file__), "nvoc_classes.json")) as metadata_file:
        metadata = _json.load(metadata_file)
    class_binders = {r["name"]: r["hal_binders"] for r in metadata if r.get("hal_binders")}
    if not function:
        # The same resolver the library and the command line use (class names, seeds, binders, sequences):
        # a verified row decides the form, a conflicting caller form or a wrong class is refused here,
        # before any process starts.
        stockhal.plan(target, form, on_class)
    selected = [stockhal.tag_name(t) for t in (tags or stockhal.ALL_TAGS)]
    if diff:
        if len(diff) != 2:
            raise ValueError("diff must contain exactly [tagA, tagB]")
        selected = [stockhal.tag_name(t) for t in diff]
    paths = stockhal.configured()
    python = paths["unicorn_python"]
    if not python or not os.path.isfile(python):
        raise RuntimeError("Unicorn Python is not configured or missing (set VBIOSLAB_UNICORN_PYTHON or 'unicorn_python' in %s)" % stockhal.CONFIG_FILE)
    if not paths["stock_object"] or not os.path.isfile(paths["stock_object"]):
        raise RuntimeError("stock object is not configured or missing (set VBIOSLAB_STOCK_OBJECT or 'stock_object' in %s)" % stockhal.CONFIG_FILE)

    def run_one(name, chosen):
        cache_key = (paths.get("stock_object"), name, form, on_class, stockhal.TABLE_SHA256, tuple(chosen))
        if cache_key in _stock_hal_results:
            return _stock_hal_results[cache_key]
        cmd = [python, "-I", os.path.join(os.path.dirname(__file__), "stockhal.py"), name]
        if form: cmd += ["--form", form]     # only a form the caller named
        if on_class: cmd += ["--on-class", on_class]
        cmd += ["--tags", *chosen]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if out.returncode:
            detail = (out.stderr or out.stdout).strip().splitlines()
            raise RuntimeError(detail[-1] if detail else f"stock binder exited {out.returncode}")
        data = json.loads(out.stdout)
        _stock_hal_results[cache_key] = data
        return data

    if function:
        needle = function if function.startswith("_") else stockhal.FUNCTIONS.get(function, function)
        digest = _stock_object_digests.get(paths["stock_object"])
        if digest is None:
            with open(paths["stock_object"], "rb") as object_file:
                digest = __import__('hashlib').sha256(object_file.read()).hexdigest()
            _stock_object_digests[paths["stock_object"]] = digest
        objects = {name: seed["binders"] for name, seed in stockhal.SEEDS.items()}
        objects.update({name: binders for name, binders in class_binders.items()})
        indexed = stockhal.cached_bindings(needle, objects, selected, digest)
        runs = {}
        if run_missing:
            for name, cov in sorted(indexed["coverage"].items()):
                if cov["status"] in ("complete", "not_runnable"):
                    continue
                todo = cov.get("missing_tags") or list(selected)
                started = time.monotonic()
                try:
                    data = run_one(name, todo)
                    failed = {t: rec["not_executed"] for t, rec in data.get("tags", {}).items() if "not_executed" in rec}
                    runs[name] = {"tags": todo, **({"not_executed": failed} if failed else {})}
                except Exception as exc:  # one object's failure is reported with it; the others still run
                    runs[name] = {"tags": todo, "error": f"{type(exc).__name__}: {exc}"}
                runs[name]["seconds"] = round(time.monotonic() - started, 1)
            stockhal._FUNCTION_INDEX_CACHE.clear()
            indexed = stockhal.cached_bindings(needle, objects, selected, digest)
        coverage = indexed["coverage"]
        incomplete = {name: cov for name, cov in sorted(coverage.items()) if cov["status"] != "complete"}
        groups = {"partial": {}, "uncached": [], "needs_discovery": [], "not_runnable": {}}
        for name, cov in incomplete.items():
            if cov["status"] == "partial":
                groups["partial"][name] = cov["missing_tags"]
            elif cov["status"] == "not_runnable":
                groups["not_runnable"][name] = cov["reason"]
            else:
                groups[cov["status"]].append(name)
        grouped, how = {}, {}
        for row in indexed["bindings"]:
            grouped.setdefault((row["object"], int(row["slot"], 0)), set()).add(row["tag"])
            how[row["object"]] = (row["form"], row["form_status"])
        statuses = {st for _f, st in how.values()}
        bindings = []
        for (obj, off), hit_tags in sorted(grouped.items()):
            entry = {"object": obj, "slot": f"0x{off:x}", "tags": [t for t in selected if t in hit_tags],
                     "form": how[obj][0], "form_status": how[obj][1]}
            if coverage[obj].get("missing_tags"):
                entry["not_run_tags"] = coverage[obj]["missing_tags"]   # no run there: bound or not is unknown
            bindings.append(entry)
        reply = {"function": needle,
                 "evidence_status": "partial" if incomplete else ("found" if bindings else "not_found"),
                 "bindings": bindings,
                 "form_status": (next(iter(statuses)) if len(statuses) == 1 else "mixed") if statuses else None,
                 "form_note": "bindings come from cached runs; each names the form it was run on and how that form "
                              "was chosen (verified, unverified or inferred). form_status describes call forms only, "
                              "never which chips or objects were searched: that is evidence_status and coverage. "
                              "Cache entries written before the call forms were recorded are not read.",
                 "scope": "completed cached runs of %d objects (stock_hal seeds and NVOC classes with hal_binders) "
                          "on the requested tags" % len(objects),
                 "coverage": {"requested_tags": selected, "objects_searched": len(objects),
                              "objects_complete": len(coverage) - len(incomplete),
                              **{k: v for k, v in groups.items() if v},
                              "legend": "partial: object -> requested tags with no run; uncached: no run on any "
                                        "requested tag; needs_discovery: no call form chosen yet (a run discovers "
                                        "one, reported inferred); not_runnable: object -> resolver refusal"},
                 "cached_objects": indexed["cached_objects"],
                 "uncached_objects": sorted(set(objects) - set(indexed["cached_objects"])),
                 "evidence": "inverted completed stock HAL bind-cache rows; a binding is [D] when its form_status "
                             "is verified and [I] otherwise"}
        runnable = [n for n, c in incomplete.items() if c["status"] != "not_runnable"]
        if runnable and not run_missing:
            seconds = sum(_STOCK_RUN_SECONDS["discover" if incomplete[n]["status"] == "needs_discovery" else "run"]
                          for n in runnable)
            reply["run_missing"] = (f"{len(runnable)} objects have no run on some requested tags, so the function "
                                    f"may be bound there; call again with run_missing=true to run them (estimate "
                                    f"about {seconds} s, cached afterwards) or narrow tags")
        if runs:
            reply["runs"] = runs
        return reply

    # A private copy: the in-process cache must not gain this request's fields, slots or labels.
    result = copy.deepcopy(run_one(target, selected))
    # Canonical order, so the same answer serialises (and hashes) the same whether a chip's run came from the bind
    # cache (written with sorted keys) or was just executed: tags in requested order, then each tag's record as
    # slots, properties, then any other keys sorted.
    if isinstance(result.get("tags"), dict):
        order = {t: n for n, t in enumerate(selected)}
        result["tags"] = {tag: ({k: rec[k] for k in ("slots", "properties") if k in rec} |
                                {k: rec[k] for k in sorted(rec) if k not in ("slots", "properties")})
                               if isinstance(rec, dict) else rec
                          for tag, rec in sorted(result["tags"].items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0]))}
    evidence = stockhal.executed_evidence(result.get("form_status"))
    result["evidence"] = evidence
    not_executed = {tag: result["tags"][tag]["not_executed"] for tag in selected
                    if "not_executed" in result["tags"].get(tag, {})}
    normalized = {tag: {int(off): fn for off, fn in rec.get("slots", {}).items()}
                  for tag, rec in result["tags"].items()}
    sensitivity = _chip_sensitivity(result, selected)
    if diff:
        a, b = selected
        if not_executed:
            raise RuntimeError("diff refused: not executed on " + "; ".join(f"{t}: {r}" for t, r in not_executed.items())
                               + ". A chip without a run has no bindings to compare, so no slot can be called the "
                               "same or different")
        rows = [{"slot": f"0x{off:x}", "tag_a": normalized.get(a, {}).get(off),
                 "tag_b": normalized.get(b, {}).get(off)}
                for off in sorted(set(normalized.get(a, {})) | set(normalized.get(b, {})))
                if normalized.get(a, {}).get(off) != normalized.get(b, {}).get(off)]
        props = {tag: {p["offset"]: p["hex"] for p in result["tags"].get(tag, {}).get("properties", [])} for tag in (a, b)}
        prow = [{"offset": f"0x{off:x}", "tag_a": props[a].get(off), "tag_b": props[b].get(off)}
                for off in sorted(set(props[a]) | set(props[b])) if props[a].get(off) != props[b].get(off)]
        out = {"object": result["object"], "diff": [a, b],
               "evidence_status": "found" if rows or prow else "not_found",
               "differing_slots": rows, "differing_properties": prow,
               "chip_sensitivity": sensitivity, **_form_provenance(result), "evidence": evidence}
        if not (rows or prow):
            out["scope"] = "every function-pointer slot and written property byte of both executed runs"
        return out

    def status(found):
        if len(not_executed) == len(selected):
            return "not_available"
        return "partial" if not_executed else ("found" if found else "not_found")

    run_scope = ("the function-pointer slots the executed binders (%s) wrote on the executed requested tags (%s); "
                 "not_found means those binders did not write it, not what the object holds there"
                 % (", ".join(result.get("binders") or [target]),
                    ", ".join(t for t in selected if t not in not_executed) or "none"))
    if slot is not None:
        offset = int(slot, 0) if isinstance(slot, str) else int(slot)
        values = {tag: result["tags"][tag].get("slots", {}).get(str(offset)) for tag in selected}
        out = {"object": result["object"], "slot": f"0x{offset:x}",
               "evidence_status": status(any(values.values())),
               "tags": values, "not_executed": not_executed,
               "chip_sensitivity": sensitivity, **_form_provenance(result), "evidence": evidence}
        if out["evidence_status"] == "not_found":
            out["scope"] = run_scope
        elif out["evidence_status"] == "partial":
            out["coverage"] = "not executed on " + ", ".join(sorted(not_executed))
        elif out["evidence_status"] == "not_available":
            out["reason"] = "; ".join(f"{t}: {r}" for t, r in not_executed.items())
        return out
    if fields:
        requested = []
        for item in fields:
            off, width = (item.get("offset"), item.get("width", 1)) if isinstance(item, dict) else (item, 1)
            off = int(off, 0) if isinstance(off, str) else int(off)
            requested.append((off, int(width)))
        for tag in selected:
            if "not_executed" in result["tags"][tag]:
                result["tags"][tag]["fields"] = [{"offset": f"0x{o:x}", "width": w,
                    "value": None, "evidence": result["tags"][tag]["not_executed"]} for o,w in requested]
                continue
            props = {}
            for run in result["tags"][tag].get("properties", []):
                raw = bytes.fromhex(run["hex"])
                props.update({run["offset"] + i: b for i, b in enumerate(raw)})
            # Function-pointer slots are recorded apart from data bytes ("slots", 8 bytes each); a field that covers
            # one was written too (by a pointer store), so it must never read "not written".
            slot_fns = {int(k): v for k, v in (result["tags"][tag].get("slots") or {}).items()}
            fields_out = []
            for o,w in requested:
                hit = [(s, fn) for s, fn in sorted(slot_fns.items()) if s < o + w and o < s + 8]
                if hit:
                    names = result["binders"]
                    writer = f"binder {names[0]}" if len(names) == 1 else f"binders {', '.join(names)}"
                    fields_out.append({"offset": f"0x{o:x}", "width": w, "value": None,
                                       "function_pointers": [{"slot": f"0x{s:x}", "function": fn} for s, fn in hit],
                                       "evidence": "function-pointer slot(s) written by " + writer + ": " +
                                                   ", ".join(f"0x{s:x} -> {fn}" for s, fn in hit) + " " +
                                                   stockhal.evidence_tag(result.get("form_status"))})
                elif all(i in props for i in range(o, o+w)):
                    encoded = bytes(props[i] for i in range(o, o+w)).hex()
                    names = result["binders"]
                    writer = f"binder {names[0]}" if len(names) == 1 else f"binders {', '.join(names)}"
                    fields_out.append({"offset": f"0x{o:x}", "width": w, "value": "0x" + encoded,
                                       "evidence": f"written 0x{encoded} by {writer} "
                                                   f"{stockhal.evidence_tag(result.get('form_status'))}"})
                else:
                    some = [i for i in range(o, o + w) if i in props]
                    fields_out.append({"offset": f"0x{o:x}", "width": w, "value": None,
                                       "evidence": ("only %d of %d bytes written by the executed binders (data bytes; "
                                                    "no function-pointer slot here)" % (len(some), w)) if some else
                                                   "no data byte and no function-pointer slot in this range was written "
                                                   "by the executed binders on this tag (not what the object holds)"})
            result["tags"][tag]["fields"] = fields_out
    offsets = sorted({int(off) for rec in result["tags"].values() for off in rec.get("slots", {})})
    result["slots"] = [{"slot": f"0x{off:x}",
                        "tags": {tag: normalized.get(tag, {}).get(off) for tag in selected}}
                       for off in offsets]
    # Per-tag slot tables: hex keys in numeric order, the notation of the slots list and of every other slot field
    # (the binder output keys them by decimal string).
    for rec in result["tags"].values():
        if isinstance(rec.get("slots"), dict):
            rec["slots"] = {f"0x{int(off):x}": fn for off, fn in sorted(rec["slots"].items(), key=lambda kv: int(kv[0]))}
    result["chip_sensitivity"] = sensitivity
    result["evidence_status"] = status(bool(offsets) or any(rec.get("properties") for rec in result["tags"].values()))
    if result["evidence_status"] == "not_found":
        result["scope"] = run_scope
    elif result["evidence_status"] == "partial":
        result["coverage"] = "not executed on " + ", ".join(sorted(not_executed))
    elif result["evidence_status"] == "not_available":
        result["reason"] = "; ".join(f"{t}: {r}" for t, r in not_executed.items())
    if not_executed:
        result["not_executed"] = not_executed
    if compact and fields:
        result = {k: v for k, v in result.items() if k not in ("binders", "properties", "slots")}
        result["tags"] = {tag: {"fields": rec.get("fields", [])} for tag, rec in result.get("tags", {}).items()}
    return result

def t_stock_control(query, dossier=False):
    import stockhal
    result = stockhal.stock_controls(query)
    if not dossier:
        return result
    import evidence_index as ei
    source = stockhal.configured().get("nvdriver_src") or stockhal.configured().get("nvdriver")
    handlers = sorted({row.get("handler") for row in result.get("controls", []) if row.get("handler")})
    locations, source_errors, truncated = [], {}, []
    locations_note = None
    if not (source and os.path.isdir(source)):
        locations_note = "source locations not searched: nvdriver_src (or nvdriver) is not configured"
    elif not shutil.which("rg"):
        locations_note = "source locations not searched: ripgrep (rg) is not installed"
    else:
        for handler in handlers:
            try:
                p = subprocess.run(["rg", "-l", "-F", "--", handler, source], capture_output=True, text=True, timeout=300)
            except (OSError, subprocess.TimeoutExpired) as exc:
                source_errors[handler] = f"{type(exc).__name__}: {exc}"
                continue
            if p.returncode not in (0, 1):   # rg: 0 matches, 1 no match, anything else an error
                source_errors[handler] = f"rg exit {p.returncode}: " + ((p.stderr or "").strip()[-500:] or "no message")
            paths = p.stdout.splitlines()
            if len(paths) > 20:
                truncated.append({"handler": handler, "files": len(paths), "listed": 20})
            locations.extend({"handler": handler, "path": path} for path in paths[:20])
    if locations_note:
        locations_status = "not_available"
    elif source_errors:
        locations_status = "partial" if len(source_errors) < len(handlers) or locations else "not_available"
    else:
        locations_status = "found" if locations else "not_found"
    pr_hits = []
    repo = os.environ.get("VBIOSLAB_GITHUB_REPO") or ei.CFG.get("github_repo")
    cache, payload = ei._github_cache(repo) if repo else (None, None)
    updated = None
    cache_age_hours = None
    github_error = None
    pr_items = unknown_state = open_prs = open_without_diff = 0
    prs_reason = None
    if not repo:
        github_error = "no GitHub repository configured (VBIOSLAB_GITHUB_REPO or github_repo)"
    elif payload is None:
        github_error = (f"GitHub cache {cache} could not be read as schema {ei.GITHUB_SCHEMA} JSON"
                        if cache and cache.is_file() else
                        f"no GitHub cache for {repo} at {cache}; evidence_refresh writes it")
    else:
        try:
            updated = payload.get("updated_at")
            if updated:
                stamp = ei._dt.datetime.fromisoformat(updated.replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=ei._dt.timezone.utc)
                cache_age_hours = max(0, round((ei._dt.datetime.now(ei._dt.timezone.utc) - stamp).total_seconds() / 3600, 1))
            ids = set()
            for row in result.get("controls", []):
                try:
                    value = int(row.get("id"), 0) if isinstance(row.get("id"), str) else int(row.get("id"))
                    ids |= {str(value), f"0x{value:x}", f"0x{value:08x}"}
                except (TypeError, ValueError):
                    pass
            needles = ids | {str(row.get("handler", "")).lower() for row in result.get("controls", [])}
            for item in payload.get("items", []):
                if not item.get("is_pull_request") and not item.get("pull_request"):
                    continue
                pr_items += 1
                if "state" not in item:       # evidence_refresh (cache schema 1) stores no state and no diff
                    unknown_state += 1
                    continue
                if item.get("state") != "OPEN":
                    continue
                open_prs += 1
                diff = item.get("diff") or item.get("patch") or ""
                if not diff:
                    open_without_diff += 1
                elif any(n and n in diff.lower() for n in needles):
                    pr_hits.append({"number": item.get("number"), "url": item.get("html_url"), "title": item.get("title")})
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            github_error = f"GitHub cache {cache} could not be read: {type(exc).__name__}: {exc}"
            pr_hits = []
    if github_error:
        prs_status = "not_available"
    elif pr_items and unknown_state == pr_items:
        prs_status = "not_available"
        prs_reason = (f"the GitHub cache records no state for any of its {pr_items} pull requests (and no diff "
                      "text), so open pull requests cannot be identified or matched")
    elif unknown_state or open_without_diff:
        prs_status = "partial"
    else:
        prs_status = "found" if pr_hits else "not_found"
    dossier = {"handlers": handlers,
               "source_locations_status": locations_status, "source_locations": locations,
               "source_locations_note": locations_note,
               "open_prs_status": prs_status, "open_prs_cached_diffs": pr_hits,
               "github_cache_updated_at": updated, "github_cache_age_hours": cache_age_hours,
               "github_cache_stale": None if cache_age_hours is None else cache_age_hours > 168,
               "note": "Open PR matches require cached diff/patch text; no live GitHub request was made."}
    if source_errors:
        dossier["source_search_errors"] = source_errors
    if truncated:
        dossier["source_locations_truncated"] = truncated
    if locations_status == "not_found":
        dossier["source_locations_scope"] = f"files under {source} (rg, honouring ignore files) naming each handler"
    if github_error:
        dossier["github_cache_error"] = github_error
    else:
        dossier["open_prs_coverage"] = {"pull_requests": pr_items, "without_state": unknown_state,
                                        "open": open_prs, "open_without_cached_diff": open_without_diff}
    if prs_reason:
        dossier["open_prs_reason"] = prs_reason
    result["dossier"] = dossier
    return result

def t_stock_address(address=None, section=None, offset=None):
    """Translate Ghidra text addresses and ELF section/file offsets for configured stock object."""
    import evidence_index
    import stockhal
    paths = stockhal.configured()
    obj = paths.get("stock_object")
    if not obj or not os.path.isfile(obj):
        raise RuntimeError("stock object is not configured or missing (set VBIOSLAB_STOCK_OBJECT or 'stock_object' in %s)" % stockhal.CONFIG_FILE)
    nvdriver = evidence_index._nvdriver()
    if not nvdriver:
        raise RuntimeError("nvdriver is not configured (set VBIOSLAB_NVDRIVER or 'nvdriver' in %s)" % stockhal.CONFIG_FILE)
    sys.path.insert(0, os.path.join(nvdriver or "", "tools"))
    from _pf_hal_channel_elf import parse_elf64_rm_object
    parsed = parse_elf64_rm_object(__import__("pathlib").Path(obj), verify_digest=False)
    smap = evidence_index._symbol_map()
    if smap.get("status") != "available":
        raise RuntimeError("Ghidra image base unavailable: " + smap.get("status", "unknown"))
    sections = parsed["sections"]
    if address is not None:
        gh = int(address, 0) if isinstance(address, str) else int(address)
        matches = []
        for name, (_section_idx, candidate) in sections.items():
            if name.startswith((".rela", ".rel")) or (name != ".text" and candidate[3] == 0):
                continue
            start = smap["image_base"] + candidate[3]
            if start <= gh < start + candidate[5]:
                matches.append((name, candidate, gh - start))
        if len(matches) != 1:
            raise ValueError(f"Ghidra address maps to {len(matches)} ELF sections")
        name, hdr, rel = matches[0]
        relocs = []
        rela = ".rela" + name
        if rela in sections:
            relocs = [{"section_offset": f"0x{x:x}", "type": typ, "symbol_index": sym, "addend": add}
                      for x, sym, typ, add in parsed["iter_relocations"](rela) if rel <= x < rel + 16]
        return {"ghidra_address": f"0x{gh:x}", "section": name, "section_offset": f"0x{rel:x}",
                "file_offset": f"0x{hdr[4] + rel:x}", "relocations_in_next_16_bytes": relocs,
                "image_base": f"0x{smap['image_base']:x}"}
    if section not in sections or offset is None:
        raise ValueError("provide address or both section and offset")
    _idx, hdr = sections[section]
    off = int(offset, 0) if isinstance(offset, str) else int(offset)
    if off < 0 or off >= hdr[5]:
        raise ValueError("section offset out of range")
    out = {"section": section, "section_offset": f"0x{off:x}", "file_offset": f"0x{hdr[4] + off:x}"}
    if section == ".text" or hdr[3]:
        out["ghidra_address"] = f"0x{smap['image_base'] + hdr[3] + off:x}"
    return out

def t_nvrs_vbios(image, commands=None):
    """Run nvdriver's Rust VBIOS transforms; results are separate from vbios-lab's own decodes."""
    out = nvrs_vbios(image_path(image), commands)
    out["nvdriver_revision_note"] = _nvdriver_revision_note([c.get("nvdriver_commit") for c in out.get("commands") or []])
    return out


def t_nvrs_diff(chip=None, include_identity_conflicts=False):
    """Differential counts and every mismatch for one chip of the configured corpus index. The whole corpus runs the
    nvdriver bridge over every image (minutes), which no MCP request budget fits: that stays a command-line run."""
    index = require_index()
    if not chip:
        cli = "python3 -m vbioslab nvrs-diff --index %s --out OUT_DIR%s" % (
            os.path.abspath(index), " --include-identity-conflicts" if include_identity_conflicts else "")
        raise ValueError("nvrs_diff over MCP needs chip (one chip family, e.g. GM107; with a built nvrs bridge the largest family "
                         "in the 0.9.1 qualification corpus took under a minute). For the whole corpus run, from the "
                         "vbios-lab checkout %s: %s "
                         "(writes OUT_DIR/nvrs-diff.json and prints a summary)" % (os.path.dirname(os.path.dirname(
                             os.path.abspath(__file__))), cli))
    _recs, prov = _corpus()
    out = nvrs_diff(index, chip, include_identity_conflicts)
    out["index"] = prov
    out["nvdriver_revision_note"] = _nvdriver_revision_note([s.get("commit") for s in out.get("nvdriver_sources") or []])
    return out


def _nvdriver_revision_note(commits):
    """nvrs_* run nvdriver's Rust parsers from nvdriver_src; nv_register and evidence_lookup read the nvdriver
    checkout at nvdriver_rev. Say which commits these are, and whether they differ, so results are not joined blindly."""
    try:
        ref = subprocess.run(["git", "-C", str(registers.NVDRIVER), "rev-parse", "--verify", "-q",
                              registers.NVDRIVER_REV + "^{commit}"], capture_output=True, text=True).stdout.strip()
    except (OSError, TypeError):
        ref = ""
    used = sorted({c for c in commits if c})
    same = bool(ref) and used == [ref]
    return {"nvrs_bridge_commits": used, "nv_register_evidence_lookup_commit": ref or None,
            "same_commit": same,
            "note": ("the nvrs transforms ran at the same nvdriver commit as nv_register/evidence_lookup" if same else
                     "the nvrs transforms ran at nvdriver %s (nvdriver_src) but nv_register/evidence_lookup read nvdriver "
                     "%s (nvdriver at nvdriver_rev): do not join their results as one revision"
                     % (", ".join(c[:12] for c in used) or "?", (ref or "?")[:12]))}


def t_initregs(image, role=None, register=None, block=None, kind=None, offset=0, limit=25, format="json"):
    """Static init-script register operands of one image, filtered; numbers in hex."""
    r = initscript.registers(image_path(image))
    want_reg = int(register, 0) if isinstance(register, str) else register
    want_blk = int(block, 0) & ~0xfff if isinstance(block, str) else (block & ~0xfff if block is not None else None)
    recs = [x for x in r["records"]
            if (role is None or x.get("role") == role) and (kind is None or x.get("kind") == kind)
            and (want_reg is None or x.get("register") == want_reg)
            and (want_blk is None or (x.get("register") is not None and x["register"] & ~0xfff == want_blk))]
    if offset < 0 or limit < 1 or limit > 200: raise ValueError("offset must be >= 0 and limit must be 1..200")
    page = recs[offset:offset + limit]
    numeric = {"offset", "file_offset", "register", "mask", "data", "stop_offset", "source_register",
               "source_shift", "source_mask", "destination_shift", "destination_mask", "value"}
    def convert(v, key=None):
        if isinstance(v, int) and not isinstance(v, bool) and key in numeric: return _hex(v)
        if isinstance(v, list): return [convert(x, key) for x in v]
        if isinstance(v, dict): return {k: convert(x, k) for k, x in v.items()}
        return v
    hexed = [convert(x) for x in page]
    out = {"image": r["image"], "summary": r["summary"], "matched": len(recs), "offset": offset,
           "limit": limit, "truncated": offset + limit < len(recs),
           "next_offset": offset + limit if offset + limit < len(recs) else None,
           "complete": r["complete"], "evidence_status": r.get("evidence_status", "found"),
           "scripts": r["scripts"], "evidence_layers": r["evidence_layers"],
           "boot_interpreter": {**{k: v for k, v in r["boot_interpreter"].items() if k != "opcodes"},
                                **({"opcodes": " ".join("%s:%s" % (o["opcode"][2:], o["format"] or "-") for o in r["boot_interpreter"]["opcodes"])}
                                   if "opcodes" in r["boot_interpreter"] else {})},
           "records": hexed}
    if format == "tsv":
        cols = ("kind", "index", "offset", "file_offset", "opcode", "name", "role", "register", "mask", "data", "conditional")
        lines = ["\t".join(cols)]
        for row in hexed:
            lines.append("\t".join(json.dumps(row.get(c), sort_keys=True) if isinstance(row.get(c), (dict, list)) else str(row.get(c, "")) for c in cols))
        return {k: v for k, v in out.items() if k != "records"} | {"tsv": "\n".join(lines), "tsv_columns": list(cols)}
    return out


def _captured(fn, argv):
    """Run a vbioslab CLI main() and return what it printed (and its exit status)."""
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            status = fn(argv)
        except SystemExit as e:
            status = e.code
    return {"status": status, "output": buf.getvalue()}


def _sha(ref):
    """Full SHA-256 of an image given by path, SHA-256 prefix or file name text."""
    path = image_path(ref)
    for r in records():
        if r["path"] == path:
            return r["sha256"]
    raise ValueError("image %r is not in the index" % ref)


def t_pairwise(image_a, image_b):
    """vbioslab pairwise: raw BIT 'P' table bytes then decoded fields that differ between two images."""
    _recs, prov = _corpus()  # the decoded fields come from the index: refuse one written by another version
    out = _captured(vpairwise.main, [INDEX, _sha(image_a), _sha(image_b)])
    out["index"] = prov
    return out


def t_coverage(include_identity_conflicts=False):
    """vbioslab coverage over the corpus index: counts, duplicates and wrapper variants."""
    _recs, prov = _corpus()
    out = _captured(vcoverage.main, [require_index()] + (["--include-identity-conflicts"] if include_identity_conflicts else []))
    out["evidence_status"] = "found" if out["status"] == 0 else "not_available"
    if out["status"] != 0:
        out["reason"] = "the coverage command ended with status %r (its output says why)" % out["status"]
    out["index"] = prov
    return out


S = {"type": "string"}
I = {"type": ["integer", "string"]}
TOOLS = {
    "vbios_pairwise": (t_pairwise, "Compare two corpus images (path or SHA-256 prefix): BIT 'P' tables byte by byte (absent, identical, "
                       "differing offsets, different extent), then every decoded field that differs; moved pointers are counted "
                       "apart from changed values. Output is the `pairwise` command's text.",
                       {"image_a": S, "image_b": S}, ["image_a", "image_b"]),
    "vbios_coverage": (t_coverage, "Corpus coverage by source, generation, chip, board and table. Identity conflicts are excluded by default and reported; set include_identity_conflicts=true to include them.",
                       {"include_identity_conflicts": {"type": "boolean"}}, []),
    "vbios_initregs": (t_initregs, "Static register operands of an image's init scripts (devinit), never executed: role (write, masked "
                       "write, sequence write, strap-indexed write, read for condition), register, mask, data, whether an earlier "
                       "condition could skip it, plus the BIT 'I' condition table (kind=condition_table). Framing follows stock "
                       "_nv013017rm; offset/next_offset paginate records (default limit 25, at most 200). format=tsv returns a TSV page. "
                       "boot_interpreter gives the opcode table of NVIDIA's devinit program in the image, which runs the scripts at boot. Filter by role, register, block or kind.",
                       {"image": S, "role": S, "register": I, "block": I, "kind": S, "limit": {"type": "integer"},
                        "offset": {"type": "integer"}, "format": {"type": "string", "enum": ["json", "tsv"]}}, ["image"]),
    "vbios_objvbios": (t_objvbios, "Stock 580.178.04 OBJVBIOS fields: query an OBJVBIOS offset (e.g. 0x3f4, as seen in a decompile), "
                       "a stock getter (_nv060038rm) or a vbios-lab field name. Returns the BIT token/version/field the parser "
                       "_nv037435rm stores there, payload offset and width, the getters that read it and whether they apply the "
                       "expansion adjustment. With `image`: the value stock would store for that VBIOS, the getter's result and its "
                       "image/file offsets (map read from Ghidra, cross-checked against vbios-lab's BIT decode on 1210 images).",
                       {"query": S, "image": S}, ["query"]),
    "stock_fields": (t_stock_fields, "Stock-derived NVOC field facts by exact object class and optional byte offset/chip. OBJVBIOS BIT-sourced fields are merged from the authoritative objvbios map.",
                     {"object": S, "offset": I, "chip": S}, []),
    "stock_hal": (t_stock_hal, "Query stock 580.178.04 HAL bindings per chip. `object` selects a recorded class; `binder` selects a function and optional verified `form`; `fields` returns requested offsets and widths with executed-binder write evidence. `function` reverse-searches cached runs of the seeded and NVOC classes and reports per object which requested chips were run (`evidence_status` partial and `coverage` when any are missing; `run_missing` runs them, about 2 s per object, 6 s with discovery). `slot` and `diff` select bindings; `diff` is refused when either chip was not executed. Default, `slot`, `diff` and `fields` answers carry `form_status`, `form_basis` and `classes`; a `function` answer has no single form and reports `form` and `form_status` per binding. A verified row fixes the form and a conflicting request is refused. A direct binder with no row needs a caller-supplied form and is reported unverified; a class-target binder without a row or supplied form can go to discovery, whose pick is reported inferred. `on_class` refuses a binder recorded for another class, and binders from different classes cannot share an object. A class/seed run whose selected form produces no function pointers is reported not executed. `compact` with `fields` returns just field results, omitting slot and property tables. Executed answers are [D] only when every call form is verified, else [I]; `evidence_status` gives coverage. Requires stock object and Unicorn Python.",
                   {"object": S, "binder": S, "tags": {"type": "array", "items": S}, "slot": I,
                    "function": S, "form": S, "on_class": S, "compact": {"type": "boolean"}, "fields": {"type": "array", "items": {"oneOf": [I, {"type": "object", "properties": {"offset": I, "width": {"type": "integer"}}, "required": ["offset"]}]}},
                    "diff": {"type": "array", "items": S}, "run_missing": {"type": "boolean"}}, []),
    "stock_control": (t_stock_control, "Query stock 580.178.04 RM controls by id, handler symbol, or owner class, using nvdriver's decode_rmapi_tables.py. Cached by stock object hash.",
                      {"query": {"type": ["integer", "string"]}, "dossier": {"type": "boolean"}}, ["query"]),
    "nv_register": (t_register, "Register address(es) -> envytools rnndb name and block (field decode when `value` is given; names "
                    "on older chips when rnndb has none; `not_available` for a chip rnndb does not know), NVIDIA swref names split into "
                    "`requested_family` (the chip's family directory) and `other_chips_and_devices`, each with its header's address_space "
                    "(only `inside_device_range` is a BAR0 name), nvdriver hex-literal text matches (register use or not; one row per source line with `occurrences`; addresses <= 0xff carry a small_address_warning, also in the TSV source_notes; "
                    "every file under src/ and kernel-open/, including test, vector and doc files there, counted in `by_file_class`; top-level "
                    "tools/ and tests/ only with include_tools_tests) and `nvdriver_semantic` candidates (text analysis, not confirmed references), "
                    "`nvdriver_revisions` (the nvdriver commit of each source; `consistent` false and a warning when they differ), "
                    "stock_static (calls to the three stock register helpers with an established argument register whose argument is this constant; "
                    "not_found is not 'never accessed'), and stock BAR0 trace accesses: reads, writes, first-read and first/last {line, value, MARK phase}, writes in order; query=all_access returns ordered accesses, "
                    "lost events between first and last; traces are `not_available` when no configured trace covers the chip. stock_static is opt-in via sources; trace metadata (contiguous lost-event spans) once per reply. Up to 256 "
                    "addresses; format=tsv returns one row per register and trace with a status column per source (`not_requested` when not selected) "
                    "plus side tables (nvdriver_lines_tsv, nvdriver_semantic_tsv, trace_writes_tsv, trace_accesses_tsv, trace_segments_tsv); see tsv_layout. "
                    "The same from python3: sys.path.insert(0, '<vbios-lab>/vbioslab'); import registers; registers.registers(chip, addrs) / registers.rows(). "
                    "chip: an envytools rnndb chipset variant, NVIDIA swref chip directory or configured trace chip (anything else is an error listing them), "
                    "e.g. GP104, or `image` to take it from a VBIOS. `sources` subset of name, nvdriver, traces, stock_static.",
                     {"address": I, "addresses": {"type": "array", "items": I}, "chip": S, "image": S, "value": I, "trace": S,
                     "query": {"type": "string", "enum": ["all", "first_read", "all_access"]},
                     "sources": {"type": "array", "items": {"type": "string", "enum": ["name", "nvdriver", "traces", "stock_static"]}},
                     "include_tools_tests": {"type": "boolean"},
                     "nvdriver_offset": {"type": "integer"}, "nvdriver_limit": {"type": "integer"},
                     "format": {"type": "string", "enum": ["json", "tsv"]}}, []),
    "vbios_initregs_vs_trace": (t_initregs_vs_trace, "Compare static VBIOS devinit write records with observed stock BAR0 trace events. Rows preserve static firmware evidence, observed trace, and inference as separate layers; no script is evaluated. One row per record, so a register can have several rows: row_counts counts rows per status, registers_with_status counts registers having a row of each status, register_status_sets counts each register once under its exact set of statuses (e.g. written_diff+written_match); registers_total is the distinct registers; register_overlaps counts registers with both matching and differing writes; mixed_registers lists every register with more than one status; status_legend defines each status (written_match: some observed write satisfied the operand, not necessarily the first). rows_sha256 hashes every row of all pages, for checking a joined set.",
                                  {"image": S, "chip": S, "trace": S, "format": {"type": "string", "enum": ["json", "tsv"]},
                                   "offset": {"type": "integer"}, "limit": {"type": "integer"}}, ["image", "chip"]),
    "vbios_find": (t_find, "Find corpus images by text, device id (10de:1381, 0x1381 or 1381), chip, generation or BIOS version. Results carry identity_conflict and aggregate counts include matches beyond limit; filter with identity_conflict=false/true. limit=0 returns counts only. A filter that matches no image is reported with the values that exist. Replies carry evidence_status, scope and index provenance.",
                   {"text": S, "device": S, "chip": S, "generation": S, "bios_version": S, "limit": {"type": "integer"},
                    "identity_conflict": {"type": "boolean"}}, []),
    "vbios_profile": (t_profile, "Decode one image (path or SHA-256 prefix). Default: identity, containers (IFR base, expansion delta), "
                      "BIT tokens, every table pointer in stored/image/file coordinates, section list. `sections` returns those sections "
                      "in full (e.g. memory_tables, operating_points, power_sensors, display, voltage_map). `strap` selects memory configs "
                      "(`row` on boards with selection mode 4: GP100 0x10e5c0 & 31, GV100 (0x205e4 >> 2) & 31). "
                      "`path` returns one subtree instead (e.g. memory_tables.clock, containers.images[2]); a bad step lists the keys. "
                      "An unknown section name is an error listing the valid names; every decoded table is a section "
                      "(power_topology, voltage_policy, power_leakage, init_scripts, gpio, thermal_*, ...). "
                      "P-state 4.0 labels distinguish the stock static rule (r580-pstate40), inference (pstate40-domains), and "
                      "driver-source names (pstate40-names); R470 and R580 interpretations stay separate. "
                      "containers.stock_objvbios gives stock's +0x1250/+0x124c expansion fields for this image.",
                      {"image": S, "sections": {"type": "array", "items": S}, "strap": {"type": "integer"}, "path": S, "row": {"type": "integer"}}, ["image"]),
    "nvrs_vbios": (t_nvrs_vbios, "Run nvdriver's own Rust transforms (devinit, rom, pmu-groups, volt-devices, thermal-table). Without commands only devinit runs; list commands to run others. Each result has the nvdriver commit and a separate evidence note; it never substitutes for vbios-lab's decode.",
                   {"image": S, "commands": {"type": "array", "items": {"type": "string", "enum": ["devinit", "rom", "pmu-groups", "volt-devices", "thermal-table"]}},}, ["image"]),
    "nvrs_diff": (t_nvrs_diff, "Compare nvdriver Rust VBIOS transforms with vbios-lab decoders for one chip family of the corpus (chip is required over MCP; the refusal gives the full-corpus command line). Identity conflicts are excluded by default with a count; set include_identity_conflicts=true to include them.",
                  {"chip": S, "include_identity_conflicts": {"type": "boolean"}}, []),
    "vbios_locate": (t_locate, "Translate an address between space=pointer (value stored in the ROM), image and file coordinates, "
                     "applying the IFR prefix and the expansion-ROM delta as stock does, and name the table that starts at it (tables_at), "
                     "the decoded table that holds it (in_table, only when its header declares the size) and the nearest table start below it.",
                     {"image": S, "offset": I, "space": {"type": "string", "enum": ["pointer", "image", "file"]}}, ["image", "offset"]),
    "vbios_read": (t_read, "Hex bytes (at most 256) at an address; space as in vbios_locate (default image).",
                   {"image": S, "offset": I, "length": {"type": "integer"},
                    "space": {"type": "string", "enum": ["pointer", "image", "file"]}}, ["image", "offset"]),
    "vbios_census": (t_census, "Count distinct corpus images matching vbioslab select conditions, grouped by fields "
                     "(e.g. chip, generation, file_kind, bit.M.version, decoded.memory.clock.version, pstate40_*). "
                     "Unknown has:/version: sections and field names are errors listing valid names; device ids are normalised; a "
                     "condition that matches no image is reported with the values that exist. Identity conflicts are excluded by "
                     "default; identity_conflicts gives the count with and without them. Replies carry index provenance; an index "
                     "written by another vbios-lab version is refused. "
                     "P-state 4.0 labels distinguish the stock static rule (r580-pstate40), inference "
                     "(pstate40-domains), and driver-source names (pstate40-names); R470 and R580 interpretations stay separate.",
                     {"where": {"type": "array", "items": S}, "group_by": {"type": "array", "items": S}, "limit": {"type": "integer"}}, []),
    "stock_address": (t_stock_address, "Translate a Ghidra stock .text address to ELF section offset and file offset, or reverse a section offset. Includes nearby relocation entries.",
                      {"address": S, "section": S, "offset": S}, []),
    "vbios_select": (t_select, "Distinct corpus images matching vbioslab select conditions. Rows and aggregate counts mark identity conflicts, including those beyond limit; "
                     "identity_conflicts gives the count with and without them (vbios_census excludes them by default). Validation, "
                     "unmatched values and index provenance as in vbios_census. "
                     "P-state 4.0 labels distinguish the stock static rule (r580-pstate40), inference "
                     "(pstate40-domains), and driver-source names (pstate40-names); R470 and R580 interpretations stay separate.",
                     {"where": {"type": "array", "items": S}, "limit": {"type": "integer"}}, ["where"]),
    "vbios_cite": (t_cite, "Evidence keys behind decoded sections (the `evidence` lists in profile output): layer, nvdriver status, "
                   "stock function or PR. No keys: list all. An unknown key is an error listing the valid keys.", {"keys": {"type": "array", "items": S}}, []),
}


def _load_tool_modules():
    """Tools contributed by vbioslab/tools_*.py: each module defines TOOLS = {name: (fn, description, props, required)}
    in the same form as above. Lets independent features add tools without editing this file."""
    import glob, importlib
    for path in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools_*.py"))):
        mod = importlib.import_module(os.path.splitext(os.path.basename(path))[0])
        for name, spec in getattr(mod, "TOOLS", {}).items():
            if name in TOOLS:
                raise RuntimeError("tool %s defined twice (%s)" % (name, path))
            TOOLS[name] = spec


_load_tool_modules()


INSTRUCTIONS = ("Ask vbios-lab before parsing VBIOS bytes by hand: it applies container (IFR/NVGI) bases, "
                "the expansion-ROM pointer delta and the stock table gates. For stock_hal, "
                "runs use recorded call forms; forms that contradict verified rows and classes that "
                "contradict recorded class data are refused, and other forms are unverified or inferred. "
                "Replies are compact JSON; the `vbios_lab` object in each names the version, commit, dirty flag, code "
                "and config digests that answered. A reply over the size budget is an error that says how to narrow "
                "it; nothing is cut silently. `evidence_status` is found, not_found (with the `scope` searched), "
                "not_available (with a `reason`) or partial (with its `coverage`): only not_found is a negative answer. "
                "Each description ends with the tool's effects (pure read, cache write, subprocess, network).")

# JSON-RPC 2.0 error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
ERROR_TEXT_LIMIT = 8000


class RpcError(Exception):
    """A protocol error, answered as a JSON-RPC error object."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _tool_error(kind, message, **detail):
    """A tools/call result with isError: a JSON object naming the error, plus provenance."""
    message = str(message)
    if len(message) > ERROR_TEXT_LIMIT:
        message = message[:ERROR_TEXT_LIMIT] + " ... (%d more characters)" % (len(message) - ERROR_TEXT_LIMIT)
    return reply.text_result({"error": {"type": kind, "message": message, **detail},
                              "vbios_lab": reply.provenance().envelope()}, is_error=True)


def _budget(args):
    """Remove and check the per-call budget argument; the default when absent."""
    value = args.pop(tool_catalogue.BUDGET_PARAM, None)
    if value is None:
        return reply.DEFAULT_BUDGET
    try:
        n = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        n = None
    if isinstance(value, bool) or n is None or not reply.MIN_BUDGET <= n <= reply.MAX_BUDGET:
        raise ValueError("%s must be an integer from %d to %d (default %d)" % (
            tool_catalogue.BUDGET_PARAM, reply.MIN_BUDGET, reply.MAX_BUDGET, reply.DEFAULT_BUDGET))
    return n


def _argument_problem(name, args):
    """Unknown, missing or out-of-enum arguments, as a message naming the valid ones; None when all are valid."""
    import difflib
    _fn, _desc, props, required = TOOLS[name]
    valid = sorted(props) + [tool_catalogue.BUDGET_PARAM, tool_catalogue.PART_PARAM]
    unknown = sorted(set(args) - set(props))
    if unknown:
        hints = ["%s (did you mean %s?)" % (u, close[0]) if close else u
                 for u in unknown for close in [difflib.get_close_matches(u, list(props), 1)]]
        return "unknown argument(s) %s; %s takes: %s" % (", ".join(hints), name, ", ".join(valid))
    missing = [r for r in required if args.get(r) is None]
    if missing:
        return "missing required argument(s) %s; %s takes: %s" % (", ".join(missing), name, ", ".join(valid))
    for key, value in args.items():
        spec = props[key]
        if value is None:
            continue
        if spec.get("type") == "array" and not isinstance(value, (list, tuple)):
            return "%s must be an array, for example %s, not %s" % (
                key, "[[1050, 2039]]" if key == "pairs" else "[%s]" % json.dumps(value), type(value).__name__)
        if key == "image" and not isinstance(value, str):
            return "%s must be text, not %r (%s)" % (key, value, type(value).__name__)
        if spec.get("enum") and value not in spec["enum"]:
            return "%s=%r is not valid; use one of: %s" % (key, value, ", ".join(map(str, spec["enum"])))
        items = spec.get("items") or {}
        if key in ("where", "group_by", "sections"):        # elsewhere a number can stand for its text: an address, a class, a tag
            bad = [v for v in value if not isinstance(v, str)]
            if bad:
                return "each item of %s must be text, not %r (%s)" % (key, bad[0], type(bad[0]).__name__)
        if items.get("enum") and isinstance(value, list):
            bad = [v for v in value if v not in items["enum"]]
            if bad:
                return "%s has invalid value(s) %s; use any of: %s" % (key, ", ".join(map(repr, bad)),
                                                                      ", ".join(map(str, items["enum"])))
    return None


BYTE_COUNTS = ("reply_bytes and budget_bytes measure the whole JSON-RPC response line (the reply as escaped text "
               "inside the MCP envelope, with provenance); result_bytes measures the reply value alone as compact JSON "
               "without vbios_lab provenance, which is what result_sha256 hashes. reply_bytes is the larger.")
HASH_SCOPE = ("result_sha256 binds the reply_part route: every part is read from this stored reply. Repeating the call "
              "with max_reply_bytes runs the tool again; fields that measure time (for example lookup_seconds, "
              "fingerprint_ms, seconds) can differ, so the repeat's hash need not equal result_sha256 even when the "
              "data are the same.")


def _too_large(name, size, budget, args, budget_arg, snap):
    """The reply_too_large error: the size and the budget, then the routes in order of preference: ask for less
    (the catalogue's narrowing hint), the tool's own paging, and as the fallback the whole refused reply in parts
    (retrieval.py: reply_id and the exact first request)."""
    entry = tool_catalogue.entry(name) or {}
    paging = list(tool_catalogue.PAGING.get(name, ()))
    how = []
    if entry.get("narrow"):
        how.append("ask for less: " + entry["narrow"])
    if paging:
        how.append("page with the tool's own " + " and ".join(paging))
    detail = {}
    if snap is not None:
        nxt = retrieval.request(name, args, budget_arg, snap.id, "")
        # Not the whole arguments: next_request has them, and a list of sections would be in the reply two times.
        how.append("or, as a fallback, read this reply whole in parts: send next_request, which is this call with "
                   "\"reply_part\":%s (an outline whose next_requests fetch every part; reply %s is kept %d s; "
                   "docs/mcp-tools.md, Retrieving large results)"
                   % (reply.dumps(nxt["arguments"][retrieval.PARAM]), snap.id, snap.expires_in()))
        detail = {"reply_id": snap.id, "result_sha256": snap.sha256, "result_bytes": snap.bytes,
                  "hash_scope": HASH_SCOPE, "expires_in_seconds": snap.expires_in(), "next_request": nxt}
    else:
        how.append("it is too large (over %d bytes) to keep for retrieval in parts" % retrieval.STORE_BYTES)
    if size <= reply.MAX_BUDGET:
        how.append("or repeat the call with %s=%d (at most %d%s)" % (
            tool_catalogue.BUDGET_PARAM, -(-size // 1024) * 1024, reply.MAX_BUDGET,
            "; the tool runs again, so time fields can differ: only the reply_part route is bound to result_sha256"
            if snap is not None else ""))
    message = ("%s reply is %d bytes, over the %d-byte budget, so nothing was returned (no partial answer). To get it: %s."
               % (name, size, budget, "; ".join(how)))
    return _tool_error("reply_too_large", message, reply_bytes=size, budget_bytes=budget, byte_counts=BYTE_COUNTS,
                       max_reply_bytes=reply.MAX_BUDGET, narrow=entry.get("narrow"), paging=paging or None, **detail)


def _call_tool(name, args, request_id=0):
    """Run one tool. Every outcome is a tools/call result: a tool failure, including SystemExit from code written
    for the command line, becomes isError instead of ending the server. A reply over the budget is refused whole and
    kept as a snapshot; reply_part requests read parts of that snapshot and never run the tool (retrieval.py)."""
    budget_arg = args.get(tool_catalogue.BUDGET_PARAM)
    try:
        budget = _budget(args)
        part = args.pop(retrieval.PARAM, None)
        part = retrieval.check(part) if part is not None else None
    except ValueError as exc:
        return _tool_error("invalid_argument", str(exc))
    problem = _argument_problem(name, args)
    if problem:
        return _tool_error("invalid_argument", problem)
    stamp = reply.provenance().envelope()
    if part is not None:
        snap, refusal = retrieval.find(name, args, part[0])
        if refusal:
            kind, message, detail = refusal
            return _tool_error(kind, message, **detail)
        try:
            out, is_error = retrieval.serve(name, args, budget_arg, budget, part, snap, stamp, request_id)
        except ValueError as exc:
            return _tool_error("invalid_argument", str(exc))
        return reply.text_result(out, is_error=is_error)
    try:
        result = TOOLS[name][0](**args)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # noqa: B036 - SystemExit and friends from a tool must not end the server
        text = str(exc) or repr(exc)
        if isinstance(exc, SystemExit):  # code written for the command line; the message is the exit argument
            text = exc.code if isinstance(exc.code, str) else "the tool called sys.exit(%r)" % (exc.code,)
        return _tool_error(type(exc).__name__, text)
    body = dict(result) if isinstance(result, dict) and "vbios_lab" not in result else {"result": result}
    try:
        out = reply.text_result(dict(body, vbios_lab=stamp))
    except TypeError as exc:  # raw bytes in a reply (reply.dumps): an error of this call, not of the server
        return _tool_error(type(exc).__name__, exc)
    size = reply.wire_size(out, request_id)
    if size > budget:
        return _too_large(name, size, budget, args, budget_arg, retrieval.keep(name, args, body))
    return out


def tools_list():
    """The advertised tools: description with effects, honest annotations, every input described."""
    return [{"name": n, "description": d.rstrip() + " " + tool_catalogue.effects_text(n),
             "annotations": tool_catalogue.annotations(n),
             "inputSchema": tool_catalogue.schema(n, props, req, reply.DEFAULT_BUDGET, reply.MAX_BUDGET)}
            for n, (_f, d, props, req) in TOOLS.items()]


def handle(msg):
    """The result for one JSON-RPC message (None for a notification). Protocol errors raise RpcError."""
    if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
        raise RpcError(INVALID_REQUEST, "a request is a JSON object with a string method")
    method, mid = msg["method"], msg.get("id")
    params = msg.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "params must be an object")
    if method == "initialize":
        return {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                "serverInfo": {"name": "vbios-lab", "version": __version__}, "instructions": INSTRUCTIONS}
    if method == "tools/list":
        return {"tools": tools_list()}
    if method == "tools/call":
        import difflib
        name, args = params.get("name"), params.get("arguments")
        if not isinstance(name, str) or name not in TOOLS:
            close = difflib.get_close_matches(str(name), list(TOOLS), 2)
            raise RpcError(INVALID_PARAMS, "unknown tool %r%s; tools: %s" % (
                name, "; did you mean %s?" % " or ".join(close) if close else "", ", ".join(sorted(TOOLS))))
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise RpcError(INVALID_PARAMS, "arguments must be an object")
        return _call_tool(name, dict(args), mid if mid is not None else 0)
    if method == "ping":
        return {}
    if mid is None:
        return None  # an unknown notification needs no reply
    raise RpcError(METHOD_NOT_FOUND, "unknown method %r" % method)


def _process(msg):
    """The JSON-RPC reply object for one decoded message, or None when none is due."""
    is_dict = isinstance(msg, dict)
    if is_dict and "method" not in msg and ("result" in msg or "error" in msg):
        return None  # a reply from the client; this server sends no requests
    mid = msg.get("id") if is_dict else None
    try:
        result = handle(msg)
    except KeyboardInterrupt:
        raise
    except RpcError as exc:
        if is_dict and "method" in msg and mid is None:
            return None  # notifications get no reply, even an error
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": exc.code, "message": str(exc)}}
    except BaseException as exc:  # noqa: B036 - nothing a request does may end the server
        if mid is None:
            return None
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": INTERNAL_ERROR, "message": "%s: %s" % (type(exc).__name__, exc)}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _reply_for_line(raw):
    """The reply (object, list or None) for one input line."""
    try:
        msg = json.loads(raw.decode("utf-8"))  # MCP stdio messages are UTF-8
    except UnicodeDecodeError as exc:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": "line is not UTF-8: %s" % exc}}
    except (ValueError, RecursionError) as exc:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": "parse error: %s" % exc}}
    if isinstance(msg, list):
        if not msg:
            return {"jsonrpc": "2.0", "id": None, "error": {"code": INVALID_REQUEST, "message": "empty batch"}}
        return [r for r in map(_process, msg) if r is not None] or None
    return _process(msg)


def main():
    """Serve stdin/stdout. The protocol owns the original stdout; anything else that writes to stdout (a print in a
    library, a child process such as cmake) goes to stderr instead of corrupting the stream."""
    try:
        fd = sys.stdout.fileno()
        out = os.fdopen(os.dup(fd), "wb")
        sys.stdout.flush()
        os.dup2(sys.stderr.fileno(), fd)
    except (AttributeError, OSError, ValueError):
        out = sys.stdout.buffer
    reply.provenance()  # fix the code and config identity at start
    for raw in sys.stdin.buffer:
        if not raw.strip():
            continue
        payload = _reply_for_line(raw)
        if payload is None:
            continue
        try:
            out.write((reply.dumps(payload) + "\n").encode())
            out.flush()
        except BrokenPipeError:
            return


if __name__ == "__main__":
    main()
