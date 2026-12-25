"""Stock 580.178.04 NVOC class and GPU child-presence queries.

The class inventory is the first-open spine's generated GPU child table. Dynamic
child presence and GPU HAL slots run the original stock GPU binder and selected
child-list accessor through :mod:`stockhal`'s Unicorn loader.

No emulator is made in the caller's process: a Unicorn object and the hooks on it reference each other, so a
long-running server kept one (over 100 MB) for every chip of every call. A worker process (the configured
Unicorn Python) runs the chips one at a time and exits. Its results are cached on disk per chip and binder.
"""
import argparse
import builtins
import copy
import difflib
import gc
import hashlib
import json
import os
import pathlib
import struct
import subprocess
import sys
import tempfile

if __name__ == "__main__":     # also run as `python -I nvoc.py`, which does not put this directory on the path
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stockhal import ALL_TAGS, CONFIG_FILE, TABLE_SHA256, TAGS, Runner, configured, tag_name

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


GPU_BINDER, GPU_FORM = "_nv005978rm", "obj_gpu"
OBJECT_SIZE = 0x10000          # Runner's default GPU object
CACHE_FORMAT = "gpu-hal-v1"
RUN_TIMEOUT = 600              # seconds for one worker, all requested chips; VBIOSLAB_GPU_RUN_TIMEOUT overrides
_WORKER = "--emulate"


def _hal_record(runner, tag):
    """Run the GPU HAL binder for one chip. Returns (record, object memory); the record holds every non-zero
    8-byte word of the object and the stock function it names, so any slot can be answered from it."""
    memory = runner.execute([GPU_BINDER], GPU_FORM, TAGS[tag])
    words = {}
    for off in range(0, len(memory) - 7, 8):
        value = struct.unpack_from("<Q", memory, off)[0]
        if value:
            words[f"0x{off:x}"] = [value, runner.addr2name.get(value)]
    return {"words": words}, memory


def _children_record(runner, memory, tag):
    fn = struct.unpack_from("<Q", memory, 0x2e0)[0]
    fn_name = runner.addr2name.get(fn)
    if not fn_name:
        raise RuntimeError("GPU HAL slot +0x2e0 did not resolve to a stock function")
    count_ptr = runner.gpu + 0x3000
    ptr = _call(runner, fn, [runner.obj, count_ptr])
    count = struct.unpack("<I", runner.mu.mem_read(count_ptr, 4))[0]
    if count > 4096:
        raise RuntimeError("implausible stock child table count: %d" % count)
    table = bytes(runner.mu.mem_read(ptr, count * 16))
    rows = decode_child_table(table, count)
    return {"tag": tag, "chip_index": f"0x{TAGS[tag]:x}", "gpu_hal_slot": "0x2e0",
            "gpu_hal_function": fn_name, "count": count, "children": rows,
            "evidence": "stock _nv005978rm and returned child-list function executed in Unicorn [D]"}


def _worker(kind, tags, out):
    """The worker process: one emulator at a time, one JSON line per chip, stop at the first failure."""
    for tag in tags:
        runner = memory = None
        try:
            runner = Runner()
            record, memory = _hal_record(runner, tag)
            print(json.dumps({"tag": tag, "kind": "hal", "record": record}), file=out, flush=True)
            if kind == "children":
                print(json.dumps({"tag": tag, "kind": "children",
                                  "record": _children_record(runner, memory, tag)}), file=out, flush=True)
        except Exception as exc:
            print(json.dumps({"tag": tag, "error": [type(exc).__name__, str(exc)]}), file=out, flush=True)
            return
        finally:
            runner = memory = None
            gc.collect()      # the hooks make the Runner and its Uc a reference cycle


def _checked_paths():
    paths = configured()
    if not paths.get("unicorn_python"):
        raise RuntimeError("Unicorn Python is not configured (set VBIOSLAB_UNICORN_PYTHON or 'unicorn_python' in %s)" % CONFIG_FILE)
    obj = paths.get("stock_object")
    if not obj or not os.path.isfile(obj):
        raise RuntimeError("stock object is not configured or missing (set VBIOSLAB_STOCK_OBJECT or 'stock_object' in %s)" % CONFIG_FILE)
    return paths


def _code_digest(paths):
    """Everything besides the stock object, chip and binder that a cached record depends on: the runner, the
    decoder, the class names it writes into child rows, the call-form table and nvdriver's ELF loader."""
    here = pathlib.Path(__file__).resolve().parent
    files = [here / "nvoc.py", here / "stockhal.py", _DATA]
    if paths.get("nvdriver"):
        files.append(pathlib.Path(paths["nvdriver"]) / "tools" / "_pf_hal_channel_elf.py")
    digest = hashlib.sha256(TABLE_SHA256.encode())
    for path in files:
        try:
            body = path.read_bytes()
        except OSError:
            body = b"<missing>"
        digest.update(hashlib.sha256(body).digest())
    return digest.hexdigest()


def _cache_base(paths, object_hash):
    return {"format": CACHE_FORMAT, "object_sha256": object_hash, "binder": GPU_BINDER, "form": GPU_FORM,
            "code_sha256": _code_digest(paths), "unicorn_python": paths["unicorn_python"]}


def _cache_entry(base, kind, tag):
    meta = dict(base, kind=kind, tag=tag, chip_index=TAGS[tag])
    root = os.path.expanduser(os.environ.get("VBIOSLAB_STOCKHAL_CACHE", "~/.cache/vbios-lab/stockhal"))
    # A subdirectory: stockhal keys its reverse index on the modification time of the directory above.
    return os.path.join(root, "gpu-hal", hashlib.sha256(_canonical(meta)).hexdigest() + ".json"), meta


def _canonical(value):
    return json.dumps(value, sort_keys=True).encode()


def _load_entry(base, kind, tag):
    """The cached record, or None when it is absent, unreadable, altered or written for another run."""
    path, meta = _cache_entry(base, kind, tag)
    try:
        with open(path, "rb") as stream:
            data = json.loads(stream.read())
        if data["_meta"] == meta and data["record_sha256"] == hashlib.sha256(_canonical(data["record"])).hexdigest():
            return data["record"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


def _store_entry(base, kind, tag, record):
    path, meta = _cache_entry(base, kind, tag)
    temp = None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".gpu-hal-", dir=os.path.dirname(path))
        with os.fdopen(fd, "w") as stream:
            json.dump({"_meta": meta, "record": record,
                       "record_sha256": hashlib.sha256(_canonical(record)).hexdigest()}, stream)
        os.replace(temp, path)
        temp = None
    except OSError:
        pass                  # the cache is an optimization only
    finally:
        if temp:
            try:
                os.unlink(temp)
            except OSError:
                pass


def _emulate(kind, tags, paths, base):
    """Run the worker for `tags` and return {(kind, tag): record}. Each completed record is cached, also when a
    later chip fails, crashes or times out; a failure is raised and never stored."""
    timeout = float(os.environ.get("VBIOSLAB_GPU_RUN_TIMEOUT") or RUN_TIMEOUT)
    command = [paths["unicorn_python"], "-I", os.path.abspath(__file__), _WORKER, kind, *tags]
    timed_out, code, stderr = False, 0, b""
    try:
        run = subprocess.run(command, capture_output=True, timeout=timeout)
        stdout, stderr, code = run.stdout, run.stderr, run.returncode
    except subprocess.TimeoutExpired as exc:      # subprocess.run has killed and reaped the worker
        stdout, timed_out = exc.stdout or b"", True
    done, error = {}, None
    for line in stdout.split(b"\n")[:-1]:          # only whole lines
        try:
            row = json.loads(line)
            if "error" in row:
                error = row["error"]
            else:
                done[(row["kind"], row["tag"])] = row["record"]
                _store_entry(base, row["kind"], row["tag"], row["record"])
        except (ValueError, KeyError, TypeError):
            continue
    if error:
        name, text = error
        cls = getattr(builtins, name, None)
        if not (isinstance(cls, type) and cls in (ValueError, TypeError, KeyError, OSError, MemoryError,
                                                  FileNotFoundError, ModuleNotFoundError, ImportError)):
            cls = RuntimeError
        raise cls(text)
    missing = [tag for tag in tags if (kind, tag) not in done]
    if missing and timed_out:
        raise RuntimeError("stock GPU HAL run exceeded %g s and was stopped" % timeout)
    if missing:        # a worker that died after its last whole line has still answered
        detail = stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError("stock GPU HAL run failed (exit %d, no result for %s)%s"
                           % (code, ", ".join(missing), ": " + detail[-1] if detail else ""))
    return done


def _records(kind, selected, paths, object_hash):
    """{tag: record} for the selected chips, from the cache or from one worker process for all that are missing."""
    base = _cache_base(paths, object_hash)
    records = {tag: _load_entry(base, kind, tag) for tag in dict.fromkeys(selected)}
    missing = [tag for tag, record in records.items() if record is None]
    if missing:
        done = _emulate(kind, missing, paths, base)
        records.update({tag: done[(kind, tag)] for tag in missing})
    return records


def _selected(tags):
    selected = [tag_name(tag) for tag in (tags or ALL_TAGS)]
    unknown = sorted(set(selected) - set(TAGS))
    if unknown:
        raise ValueError("unknown chip tag(s): " + ", ".join(unknown))
    return selected


def _object_hash(paths):
    return hashlib.sha256(pathlib.Path(paths["stock_object"]).read_bytes()).hexdigest()


def gpu_children(tags=None):
    """Execute GPU HAL slot +0x2e0 and return each chip's stock child list."""
    selected = _selected(tags)
    paths = _checked_paths()
    object_hash = _object_hash(paths)
    records = _records("children", selected, paths, object_hash)
    # Keys in sorted order whether the record is new or cached, as 0.9.5 answered from its cache file.
    return {"object_sha256": object_hash,
            "tags": {tag: _with_gpu_fields(json.loads(_canonical(records[tag]))) for tag in selected}}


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
    selected = _selected(tags)
    paths = _checked_paths()
    if off + 8 > OBJECT_SIZE:
        struct.unpack_from("<Q", bytes(OBJECT_SIZE), off)     # the refusal an emulated object gave
    records = _records("hal", selected, paths, _object_hash(paths))
    out = {}
    for tag in selected:
        ptr, name = records[tag]["words"].get(f"0x{off:x}", (0, None))
        out[tag] = {"function": name, "address": f"0x{ptr:x}" if ptr else None}
    return {"slot": f"0x{off:x}", "tags": out,
            "evidence": "stock _nv005978rm GPU HAL binder executed in Unicorn [D]"}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == [_WORKER]:
        # Results own the original stdout; anything a library prints goes to stderr.
        with os.fdopen(os.dup(1), "w") as out:
            os.dup2(2, 1)
            _worker(argv[1], argv[2:], out)
        return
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
