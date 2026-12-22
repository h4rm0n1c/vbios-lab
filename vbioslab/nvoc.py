"""Stock 580.178.04 NVOC class and GPU child-presence queries.

The class inventory is the first-open spine's generated GPU child table. Dynamic
child presence and GPU HAL slots run the original stock GPU binder and selected
child-list accessor through :mod:`stockhal`'s Unicorn loader.
"""
import argparse
import copy
import difflib
import hashlib
import json
import os
import pathlib
import struct
import sys

from stockhal import ALL_TAGS, CONFIG_FILE, TAGS, Runner, configured, tag_name

_DATA = pathlib.Path(__file__).with_name("nvoc_classes.json")
_CLASS_ROWS = json.loads(_DATA.read_text())
_BY_ID = {int(row["id"]): row for row in _CLASS_ROWS}
_BY_NAME = {row["name"].lower(): row for row in _CLASS_ROWS if row.get("name")}


def _parse_id(value):
    if isinstance(value, int):
        return value
    value = str(value)
    try:
        return int(value, 0)
    except ValueError:
        row = _BY_NAME.get(value.lower())
        if row:
            return int(row["id"])
        close = near_names(value)
        raise ValueError("class must be an id (e.g. 0x824313) or known name"
                         + (f"; similar names: {', '.join(close)}" if close else "; no similar name"))


def near_names(value, limit=6):
    """Known class names close to a wrong one: stock uses both OBJ<NAME> and <Name>, and pairs such as Pmu/KernelPmu."""
    def core(name):
        return name.lower().removeprefix("obj").removeprefix("kernel")
    want = core(str(value))
    names = [row["name"] for row in _CLASS_ROWS if row.get("name")]
    same = [n for n in names if want and core(n) == want]
    part = [n for n in names if len(want) >= 3 and (want in n.lower() or (len(core(n)) >= 3 and core(n) in want))]
    fuzzy = difflib.get_close_matches(want, {core(n) for n in names}, limit, 0.7)
    return list(dict.fromkeys(same + [n for c in fuzzy for n in names if core(n) == c] + part))[:limit]


def class_info(class_id):
    """Return class descriptor, constructor, parent metadata and GPU offset."""
    cid = _parse_id(class_id)
    if cid not in _BY_ID:
        return {"class_id": f"0x{cid:x}", "name": None, "known": False,
                "evidence": "not in the generated GPU child inventory"}
    row = copy.deepcopy(_BY_ID[cid])
    row["class_id"] = f"0x{cid:x}"
    row["gpu_offset"] = f"0x{int(row['gpu_offset']):x}"
    for field in ("descriptor_size",):
        if row.get(field) is not None:
            row[field] = f"0x{int(row[field]):x}"
    return {"known": True, "class": row,
            "evidence": "static first-open-spine NVOC inventory [I]"}

def classes_at_offset(offset):
    off = int(offset, 0) if isinstance(offset, str) else int(offset)
    return [{"class_id": f"0x{int(r['id']):x}", "name": r.get("name"), "gpu_offset": f"0x{off:x}"}
            for r in _CLASS_ROWS if int(r.get("gpu_offset", -1)) == off]


def class_vtable_slot(class_id, slot):
    """Resolve a recorded engine-stage vtable slot from the static GV100 spine."""
    cid = _parse_id(class_id)
    off = int(slot, 0) if isinstance(slot, str) else int(slot)
    row = _BY_ID.get(cid)
    if row is None:
        raise ValueError("class id is not in the generated GPU child inventory")
    matches = [{"stage": stage, **record} for stage, record in row.get("stage", {}).items()
               if record.get("meta_slot") is not None
               and (int(record["meta_slot"], 0) if isinstance(record["meta_slot"], str)
                    else int(record["meta_slot"])) == off]
    return {"class_id": f"0x{cid:x}", "name": row.get("name"), "slot": f"0x{off:x}",
            "matches": matches, "chip_basis": "GV100 0x23",
            "evidence": "static first-open-spine stage/vtable inventory [I]"}


def decode_child_table(raw, count):
    """Decode stock's array of {u32 classId, u32 instances, pointer} records."""
    if count < 0 or len(raw) < count * 16:
        raise ValueError("child table is shorter than count * 16")
    out = []
    for i in range(count):
        cid, instances, classdef = struct.unpack_from("<IIQ", raw, i * 16)
        known = _BY_ID.get(cid)
        out.append({"class_id": f"0x{cid:x}", "name": known["name"] if known else None,
                    "instances": instances, "descriptor_address": f"0x{classdef:x}"})
    return out


def _call(runner, address, args):
    sp = runner.stack + 0x100000
    runner.mu.mem_write(sp, struct.pack("<Q", runner.ret))
    regs = (runner.RDI, runner.RSI, runner.RDX, runner.RCX, runner.R8, runner.R9)
    for reg, value in zip(regs, args):
        runner.mu.reg_write(reg, value)
    runner.mu.reg_write(runner.RSP, sp)
    runner.mu.reg_write(runner.RBP, sp + 0x800)
    try:
        runner.mu.emu_start(address, runner.ret, count=50_000_000)
    except Exception as exc:
        rip = runner.mu.reg_read(runner.RIP)
        raise RuntimeError("stock call failed at %#x (%s)" % (rip, runner.addr2name.get(rip, "?"))) from exc
    return runner.mu.reg_read(runner.RAX)


def _children_cache_file(object_hash):
    cache = os.path.expanduser(os.environ.get("VBIOSLAB_STOCKHAL_CACHE", "~/.cache/vbios-lab/stockhal"))
    return os.path.join(cache, "nvoc-children-" + object_hash + ".json")


def _run_gpu(tag):
    runner = Runner()
    gpu = runner.obj
    memory = runner.execute(["_nv005978rm"], "obj_gpu", TAGS[tag])
    fn = struct.unpack_from("<Q", memory, 0x2e0)[0]
    fn_name = runner.addr2name.get(fn)
    if not fn_name:
        raise RuntimeError("GPU HAL slot +0x2e0 did not resolve to a stock function")
    count_ptr = runner.gpu + 0x3000
    ptr = _call(runner, fn, [gpu, count_ptr])
    count = struct.unpack("<I", runner.mu.mem_read(count_ptr, 4))[0]
    if count > 4096:
        raise RuntimeError("implausible stock child table count: %d" % count)
    table = bytes(runner.mu.mem_read(ptr, count * 16))
    rows = decode_child_table(table, count)
    return {"tag": tag, "chip_index": f"0x{TAGS[tag]:x}", "gpu_hal_slot": "0x2e0",
            "gpu_hal_function": fn_name, "count": count, "children": rows,
            "evidence": "stock _nv005978rm and returned child-list function executed in Unicorn [D]"}


def gpu_children(tags=None):
    """Execute GPU HAL slot +0x2e0 and return each chip's stock child list."""
    selected = [tag_name(tag) for tag in (tags or ALL_TAGS)]
    unknown = sorted(set(selected) - set(TAGS))
    if unknown:
        raise ValueError("unknown chip tag(s): " + ", ".join(unknown))
    paths = configured()
    if not paths.get("unicorn_python"):
        raise RuntimeError("Unicorn Python is not configured (set VBIOSLAB_UNICORN_PYTHON or 'unicorn_python' in %s)" % CONFIG_FILE)
    obj = paths.get("stock_object")
    if not obj or not os.path.isfile(obj):
        raise RuntimeError("stock object is not configured or missing (set VBIOSLAB_STOCK_OBJECT or 'stock_object' in %s)" % CONFIG_FILE)
    object_hash = hashlib.sha256(pathlib.Path(obj).read_bytes()).hexdigest()
    cache_file = _children_cache_file(object_hash)
    try:
        cache = json.loads(pathlib.Path(cache_file).read_text())
    except (OSError, ValueError):
        cache = {}
    result = {}
    for tag in selected:
        if tag not in cache:
            cache[tag] = _run_gpu(tag)
            try:
                os.makedirs(os.path.dirname(cache_file), exist_ok=True)
                temp = cache_file + ".tmp"
                pathlib.Path(temp).write_text(json.dumps(cache, sort_keys=True))
                os.replace(temp, cache_file)
            except OSError:
                # Like stockhal's own cache, this is an optimization only.
                pass
        result[tag] = _with_gpu_fields(copy.deepcopy(cache[tag]))
    return {"object_sha256": object_hash, "tags": result}


def _with_gpu_fields(record):
    """Add where each child lives in OBJGPU and its HAL binders, so a receiver read as gpu+OFFSET in a
    decompile maps to an object (and to stock_hal binder=...) without a second lookup. Applied on read,
    so cached results gain the fields too."""
    for child in record.get("children", []):
        known = _BY_ID.get(_parse_id(child.get("class_id")))
        if known:
            child["gpu_offset"] = f"0x{int(known['gpu_offset']):x}"
            child["hal_binders"] = list(known.get("hal_binders") or [])
    return record


def gpu_hal_slot(slot, tags=None):
    """Run the stock GPU HAL binder and resolve a GPU-object function slot."""
    off = int(slot, 0) if isinstance(slot, str) else int(slot)
    if off < 0 or off % 8:
        raise ValueError("slot must be a non-negative 8-byte-aligned offset")
    selected = [tag_name(tag) for tag in (tags or ALL_TAGS)]
    unknown = sorted(set(selected) - set(TAGS))
    if unknown:
        raise ValueError("unknown chip tag(s): " + ", ".join(unknown))
    out = {}
    for tag in selected:
        runner = Runner()
        memory = runner.execute(["_nv005978rm"], "obj_gpu", TAGS[tag])
        ptr = struct.unpack_from("<Q", memory, off)[0]
        out[tag] = {"function": runner.addr2name.get(ptr), "address": f"0x{ptr:x}" if ptr else None}
    return {"slot": f"0x{off:x}", "tags": out,
            "evidence": "stock _nv005978rm GPU HAL binder executed in Unicorn [D]"}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m vbioslab nvoc")
    sub = ap.add_subparsers(dest="action", required=True)
    ci = sub.add_parser("class", help="class id/name to descriptor, constructor, parent and GPU offset")
    ci.add_argument("class_id")
    ch = sub.add_parser("children", help="stock GPU child-presence list per chip tag")
    ch.add_argument("--tags", nargs="*")
    sl = sub.add_parser("slot", help="GPU object HAL function at a slot per chip tag")
    sl.add_argument("slot")
    sl.add_argument("--tags", nargs="*")
    vs = sub.add_parser("vtable", help="recorded class engine-stage vtable slot from the GV100 spine")
    vs.add_argument("class_id")
    vs.add_argument("slot")
    args = ap.parse_args(argv)
    if args.action == "class":
        result = class_info(args.class_id)
    elif args.action == "children":
        result = gpu_children(args.tags)
    elif args.action == "vtable":
        result = class_vtable_slot(args.class_id, args.slot)
    else:
        result = gpu_hal_slot(args.slot, args.tags)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
