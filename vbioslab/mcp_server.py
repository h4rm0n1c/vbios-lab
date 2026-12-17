"""vbios-lab as an MCP server (stdio, JSON-RPC 2.0, standard library only). Read-only.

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
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import container  # noqa: E402
import profile as vprofile  # noqa: E402  (vbioslab/profile.py, not the stdlib profiler)
import registers  # noqa: E402
import selection  # noqa: E402
from corpuslib import _records, unique  # noqa: E402
from evidence import CITES  # noqa: E402
from views import summary  # noqa: E402

PROTOCOL = "2025-03-26"
INDEX = os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json"))
MAX_READ = 256
_records_cache = {}


def records():
    path = INDEX
    st = os.stat(path)
    key = (path, st.st_mtime_ns)
    if key not in _records_cache:
        _records_cache.clear()
        _records_cache[key] = _records(path)
    return _records_cache[key]


def image_path(ref):
    """A file path, or a full or prefix SHA-256 of an indexed image."""
    if os.path.isfile(ref):
        return ref
    ref = ref.lower()
    hits = {r["path"] for r in records() if str(r.get("sha256", "")).startswith(ref)} if len(ref) >= 8 else set()
    if len(hits) == 1:
        return hits.pop()
    raise ValueError(f"{ref!r} is not a file, and matches {len(hits)} indexed images by SHA-256 prefix")


def _hex(v):
    return f"0x{v:x}" if isinstance(v, int) and not isinstance(v, bool) else v


# ---- tools -----------------------------------------------------------------------------------

def t_find(text="", device="", chip="", bios_version="", generation="", limit=25):
    """Corpus images whose path, board name, device id, chip, generation or BIOS version match."""
    out = []
    for r in unique(records()):
        s = summary(r)
        hay = " ".join(str(x) for x in (r.get("path"), s.get("pci_ids_name"), s.get("bios_version"))).lower()
        dev = str(s.get("device") or "").lower()
        if text and text.lower() not in hay:
            continue
        if device and device.lower().replace("0x", "") not in dev:
            continue
        if chip and str(s.get("family_inferred") or "").upper() != chip.upper():
            continue
        if generation and str(s.get("generation_inferred") or "").lower() != generation.lower():
            continue
        if bios_version and bios_version.lower() not in str(s.get("bios_version") or "").lower():
            continue
        out.append({"sha256": r["sha256"], "path": r["path"], "device": s.get("device"), "chip": s.get("family_inferred"),
                    "generation": s.get("generation_inferred"), "board": s.get("pci_ids_name"),
                    "bios_version": s.get("bios_version"), "file_kind": r.get("file_kind")})
    return {"count": len(out), "images": out[:max(1, int(limit))]}


def t_profile(image, sections=None, strap=None):
    """Decoded sections of one image (vbioslab profile). Without `sections`: identity, containers, BIT
    tokens and the list of available section names with their status."""
    p = vprofile.build(image_path(image), strap=strap)
    if not p.get("identity"):
        return p
    if sections:
        return {k: p.get(k) for k in ["identity", *sections]}
    avail = {k: (v.get("status") if isinstance(v, dict) and "status" in v else "present")
             for k, v in p.items() if k not in ("identity", "containers", "bit", "citations")}
    return {"identity": p["identity"], "containers": p["containers"],
            "bit_tokens": p["bit"].get("tokens"), "bit_pointers": _pointers(p), "sections": avail}


def _pointers(p):
    """Every stored table pointer the decode found: name -> {stored, image, file}."""
    c = p["containers"]
    base = (c.get("ifr") or {}).get("base") or 0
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
    return out


def t_locate(image, offset, space="pointer"):
    """Translate one address between `pointer` (a value stored in the ROM), `image` (relative to the
    first PCI image) and `file` coordinates, and name the decoded tables at or just below it."""
    path = image_path(image)
    p = vprofile.build(path)
    c = p["containers"]
    base = (c.get("ifr") or {}).get("base") or 0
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
    images = [i for i in c.get("images", []) if i.get("rel") is not None and i["rel"] <= img < i["rel"] + (i.get("length") or 0)]
    return {"file_kind": c.get("file_kind"), "ifr_base": _hex(base),
            "expansion": {"image0_end": _hex(end0), "delta": _hex(delta),
                          "rule": "a stored pointer past image0_end (strictly greater) moves by delta (_nv060038rm, _nv060069rm)"},
            "input": {"value": _hex(value), "space": space},
            "image_offset": _hex(img), "file_offset": _hex(img + base),
            "in_file": 0 <= img + base < (p["identity"].get("size") or 0),
            "pci_image": images[0] if images else None,
            "tables_at": at, "nearest_table_below": {"name": below[0], "distance": below[1]} if below else None}


def t_read(image, offset, length=64, space="image"):
    """Up to 256 bytes at an address (coordinates as in vbios_locate), as hex."""
    loc = t_locate(image, offset, space)
    start = int(loc["file_offset"], 16)
    n = max(1, min(int(length), MAX_READ))
    with open(image_path(image), "rb") as stream:
        stream.seek(start)
        data = stream.read(n)
    return {"file_offset": loc["file_offset"], "image_offset": loc["image_offset"], "length": len(data), "hex": data.hex()}


def t_census(where=None, group_by=None, limit=40):
    """Count distinct corpus images matching `where` (vbioslab select conditions, e.g.
    ["generation=Pascal", "has:memory", "version:bit.P=2"]), grouped by fields (e.g. ["chip",
    "file_kind", "bit.P.version"])."""
    conds = selection.parse(list(where or []))
    groups, total = {}, 0
    for r in unique(records()):
        s = summary(r)
        if not all(selection.holds(r, s, c) for c in conds):
            continue
        total += 1
        key = []
        for g in group_by or []:
            v = selection.lookup(r, g, s)
            if v is selection.MISSING and g.endswith(".version"):  # short form: bit.P.version, memory.version
                v = (selection.section(r, g[:-8]) or {}).get("version", selection.MISSING)
            key.append("(missing)" if v is selection.MISSING or v is None else str(_hex(v)))
        groups[" | ".join(key) or "all"] = groups.get(" | ".join(key) or "all", 0) + 1
    rows = sorted(groups.items(), key=lambda kv: -kv[1])
    return {"matched": total, "group_by": group_by or [], "groups": [{"key": k, "count": n} for k, n in rows[:int(limit)]],
            "more_groups": max(0, len(rows) - int(limit))}


def t_select(where, limit=50):
    """Distinct corpus images matching vbioslab select conditions."""
    hits = selection.choose(records(), list(where))
    return {"count": len(hits), "images": [{"sha256": r["sha256"], "path": r["path"]} for r in hits[:int(limit)]]}


def t_cite(keys=None):
    """Evidence behind decoded sections: layer, nvdriver status and the stock function or PR. Without
    keys: the list of keys."""
    if not keys:
        return {"keys": sorted(CITES)}
    return {k: {"layer": CITES[k][0], "status": CITES[k][1], "source": CITES[k][2]} if k in CITES else None for k in keys}


def t_register(address=None, addresses=None, chip=None, image=None, value=None, sources=None):
    """Name, nvdriver references and stock-trace accesses of one or more register addresses (at most 32)."""
    if not chip and image:
        chip = vprofile.build(image_path(image))["identity"].get("family_inferred")
    if not chip:
        raise ValueError("give chip (e.g. GP104, GV100) or an image to take it from")
    addrs = list(addresses or []) + ([address] if address is not None else [])
    if not addrs or len(addrs) > 32:
        raise ValueError("give 1..32 addresses")
    src = tuple(sources or ("name", "nvdriver", "traces"))
    if len(addrs) == 1:
        return registers.register(chip, addrs[0], value, src)
    return {"chip": chip, "registers": [registers.register(chip, a, None, src) for a in addrs]}


S = {"type": "string"}
I = {"type": ["integer", "string"]}
TOOLS = {
    "nv_register": (t_register, "Register address(es) -> envytools rnndb name (field decode when `value` is given), NVIDIA swref "
                    "names, nvdriver master references (hex literal in any spelling) and accesses in stock BAR0 traces "
                    "(reads/writes, first/last value, MARK phase; traces with lost events are incomplete). chip e.g. GP104, "
                    "or `image` to take the chip from a VBIOS. `sources` subset of name, nvdriver, traces.",
                    {"address": I, "addresses": {"type": "array", "items": I}, "chip": S, "image": S, "value": I,
                     "sources": {"type": "array", "items": {"type": "string", "enum": ["name", "nvdriver", "traces"]}}}, []),
    "vbios_find": (t_find, "Find corpus VBIOS images by text (path/board), device id, chip (e.g. GP102), generation or BIOS version.",
                   {"text": S, "device": S, "chip": S, "generation": S, "bios_version": S, "limit": {"type": "integer"}}, []),
    "vbios_profile": (t_profile, "Decode one image (path or SHA-256 prefix). Default: identity, containers (IFR base, expansion delta), "
                      "BIT tokens, every table pointer in stored/image/file coordinates, section list. `sections` returns those sections "
                      "in full (e.g. memory_tables, operating_points, power_sensors, display, voltage_map). `strap` selects memory configs.",
                      {"image": S, "sections": {"type": "array", "items": S}, "strap": {"type": "integer"}}, ["image"]),
    "vbios_locate": (t_locate, "Translate an address between space=pointer (value stored in the ROM), image and file coordinates, "
                     "applying the IFR prefix and the expansion-ROM delta as stock does, and name the decoded table at or below it.",
                     {"image": S, "offset": I, "space": {"type": "string", "enum": ["pointer", "image", "file"]}}, ["image", "offset"]),
    "vbios_read": (t_read, "Hex bytes (at most 256) at an address; space as in vbios_locate (default image).",
                   {"image": S, "offset": I, "length": {"type": "integer"},
                    "space": {"type": "string", "enum": ["pointer", "image", "file"]}}, ["image", "offset"]),
    "vbios_census": (t_census, "Count distinct corpus images matching vbioslab select conditions, grouped by fields "
                     "(e.g. chip, generation, file_kind, bit.M.version, decoded.memory.clock.version).",
                     {"where": {"type": "array", "items": S}, "group_by": {"type": "array", "items": S}, "limit": {"type": "integer"}}, []),
    "vbios_select": (t_select, "Distinct corpus images matching vbioslab select conditions (field=value, has:SECTION, version:SECTION>=N).",
                     {"where": {"type": "array", "items": S}, "limit": {"type": "integer"}}, ["where"]),
    "vbios_cite": (t_cite, "Evidence keys behind decoded sections (the `evidence` lists in profile output): layer, nvdriver status, "
                   "stock function or PR. No keys: list all.", {"keys": {"type": "array", "items": S}}, []),
}


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        return {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                "serverInfo": {"name": "vbios-lab", "version": "0.5.0+mcp"},
                "instructions": "Ask vbios-lab before parsing VBIOS bytes by hand: it applies container (IFR/NVGI) bases, "
                                "the expansion-ROM pointer delta and the stock table gates. Read-only."}
    if method == "tools/list":
        return {"tools": [{"name": n, "description": d, "annotations": {"readOnlyHint": True},
                           "inputSchema": {"type": "object", "properties": props, "required": req}}
                          for n, (_f, d, props, req) in TOOLS.items()]}
    if method == "tools/call":
        name = (msg.get("params") or {}).get("name")
        args = (msg.get("params") or {}).get("arguments") or {}
        if name not in TOOLS:
            raise ValueError(f"unknown tool {name}")
        try:
            result = TOOLS[name][0](**args)
            return {"content": [{"type": "text", "text": json.dumps(result, indent=1, default=str)}]}
        except Exception as exc:  # a tool error is a result, not a protocol error
            return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}
    if method == "ping":
        return {}
    if mid is None:
        return None  # notification
    raise ValueError(f"unknown method {method}")


def main():
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        try:
            result = handle(msg)
            if msg.get("id") is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
        except Exception as exc:
            if msg.get("id") is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
                                  "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}}), flush=True)


if __name__ == "__main__":
    main()
