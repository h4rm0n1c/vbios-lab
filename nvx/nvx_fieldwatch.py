#!/usr/bin/env python3
"""Field-write provenance in the configured GM107 stock Unicorn world. Use `nvx-exec`; this is its library.

This reuses upstream's oracle_rm_multistate.build_unicorn_world; this module
only supplies the GM107 trace-backed PCI/register fixture and instrumentation.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

HOME = Path.home()
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nvx_where  # noqa: E402
ROOT = nvx_where.NVDRIVER
VBIOS_LAB = nvx_where.VBIOSLAB
TRACE_ID = nvx_where.GM107_TRACE


def prom_image_words(image: bytes, base: int = 0x300000) -> dict[int, int]:
    """Map verbatim little-endian PROM read words; reject partial words."""
    if len(image) % 4:
        raise ValueError("PROM image must contain a whole number of 4-byte reads")
    return {base + i: int.from_bytes(image[i:i + 4], "little")
            for i in range(0, len(image), 4)}


def build_world(perturb: dict[int, int] | None = None, trace_calls: bool = True, prom_image: str | None = None):
    """Build a fresh GM107 world using the existing upstream emulator library."""
    sys.path.insert(0, str(ROOT / "tools"))
    sys.path.insert(0, str(VBIOS_LAB / "vbioslab"))
    import registers as trace_parser
    import check_rmapi_binary as crb
    import oracle_rm_multistate as om

    meta = next((x for x in trace_parser.TRACES if x["name"] == TRACE_ID), None)
    if meta is None or meta.get("chip", "").upper() != "GM107":
        raise RuntimeError(f"configured GM107 trace missing: {TRACE_ID}")
    first = {off: row["value"] for off, row in trace_parser.trace_first_reads(TRACE_ID).items()}
    if prom_image:
        # The trace places the legacy image at the PROM window base.  Preserve
        # its bytes verbatim; do not synthesize missing words or alter offsets.
        image = Path(prom_image).read_bytes()
        prom_offsets = [off for off in first if 0x300000 <= off < 0x400000]
        for off in prom_offsets:
            del first[off]
        first.update(prom_image_words(image))
    original_first = dict(first)

    # The PCI identity of this card: one rule for every world, in nvx_exec.py (imported here, because it imports this file).
    import nvx_exec
    trace = Path(meta["path"]).expanduser()
    pci, identity = nvx_exec.pci_identity(first, nvx_exec.prom_image(first), nvx_exec.vfio_card(trace))
    first.update(identity)
    nvx_exec.use_identity(crb, pci)
    registers = dict(first)
    for off in crb.UNTRACED_REGISTERS:  # upstream sets these to 0; a value from the trace is better
        registers.setdefault(off, 0)
    for off in crb.ATTACH_REGISTERS:
        registers.setdefault(off, 0)
    registers.setdefault(0x610018, 0)
    crb.first_reads = lambda: dict(first)
    crb.transcript_registers = lambda overrides=None: dict(registers)
    reads: list[int] = []
    errors: list[dict] = []
    original_read = crb.register_read

    def tracked_read(args):
        off = args[2] & 0xffffffff
        reads.append(off)
        return original_read(args)

    crb.GPU_FIXTURES["_nv049612rm"] = tracked_read
    world = om.build_unicorn_world()
    world["pci"], world["identity"] = pci, identity
    world["reads"] = reads
    world["call_errors"] = errors
    def apply_perturb(changes):
        for off, value in changes.items():
            if off not in original_first:
                raise ValueError(f"PROM read offset {off:#x} absent from trace map")
            first[off] = value & 0xffffffff
            registers[off] = value & 0xffffffff
    world["apply_perturb"] = apply_perturb
    world["fixture_first_reads"] = first
    E = world["E"]
    if trace_calls and not getattr(E, "_fieldwatch_trace_enabled", False):
        E.trace_calls()
        E._fieldwatch_trace_enabled = True
    original_call = E.call

    def tracked_call(name, *args, **kwargs):
        try:
            return original_call(name, *args, **kwargs)
        except Exception as exc:
            errors.append({"target": str(name), "type": type(exc).__name__, "error": str(exc)[:500]})
            raise

    E.call = tracked_call
    world["trace_first_reads"] = original_first
    return world


DEFAULT_OFFSETS = {"OBJVBIOS": (0x20c8, 0x600), "OBJDCB": (0x20d0, 0x200)}


def _read_u64(E, addr: int) -> int:
    return struct.unpack("<Q", bytes(E.cpu.mem_read(addr, 8)))[0]


def run_entry(world, entry: str, arg_names: list[str], watch: list[str] | None = None,
              child_specs: dict[str, tuple[int, int]] | None = None, stack_args: list[str] | None = None):
    E = world["E"]
    gpu = world["seq"].gpu
    names = {"gpu": gpu}
    specs = {**DEFAULT_OFFSETS, **(child_specs or {})}
    for name, (gpu_off, _extent) in specs.items():
        names[name.lower()] = _read_u64(E, gpu + gpu_off)
    for name in (watch or ["OBJVBIOS", "OBJDCB"]):
        if name not in specs:
            raise ValueError(f"unknown stock child {name}; declare --child NAME=GPU_OFFSET:EXTENT")
        ptr = names[name.lower()]
        if ptr == 0:
            raise RuntimeError(f"GPU child {name} at +{specs[name][0]:#x} is null")

    objects = {name: (names[name.lower()], specs[name][1])
               for name in (watch or ["OBJVBIOS", "OBJDCB"])}
    records: list[dict] = []
    from unicorn import UC_HOOK_MEM_WRITE
    from unicorn.x86_const import UC_X86_REG_RIP, UC_X86_REG_RSP

    def on_write(_uc, _access, address, size, value, _data):
        for obj, (base, extent) in objects.items():
            if base <= address < base + extent:
                pc = E.cpu.reg_read(UC_X86_REG_RIP)
                rsp = E.cpu.reg_read(UC_X86_REG_RSP)
                stack = []
                for i in range(8):
                    try:
                        ret = _read_u64(E, rsp + i * 8)
                    except Exception:
                        break
                    if ret == 0:
                        break
                    if E.function_at(max(0, ret - 1)):
                        stack.append(f"0x{ret:x}")
                records.append({
                    "object": obj, "field_offset": address - base,
                    "size": size, "value": f"0x{value:x}",
                    "pc": f"0x{pc:x}", "function": E.function_at(pc),
                    "return_addresses": stack,
                })

    hook = E.cpu.hook_add(UC_HOOK_MEM_WRITE, on_write)
    try:
        args = []
        for name in arg_names:
            if name.lower() in names:
                args.append(names[name.lower()])
            else:
                args.append(int(name, 0))
        stack = [int(x, 0) for x in (stack_args or [])]
        result = E.call(entry, *args, stack=stack)
        status = {"ok": True, "return": result}
    except Exception as exc:
        status = {"ok": False, "type": type(exc).__name__, "error": str(exc)[:1000]}
    finally:
        E.cpu.hook_del(hook)
    status["call_trace"] = list(E.calls[-64:])
    return status, records, objects


def diff_records(base: list[dict], changed: list[dict]) -> list[dict]:
    def index(rows):
        out = defaultdict(list)
        for r in rows:
            key = (r["object"], r["field_offset"], r["size"], r["pc"], r["function"])
            out[key].append(r["value"])
        return out
    a, b = index(base), index(changed)
    result = []
    for key in sorted(a.keys() | b.keys()):
        if a[key] != b[key]:
            obj, off, size, pc, fn = key
            result.append({"object": obj, "field_offset": off, "size": size,
                           "pc": pc, "function": fn,
                           "baseline_values": a[key], "perturbed_values": b[key]})
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("entry", help="stock symbol, e.g. _nv060116rm")
    ap.add_argument("args", nargs="*", help="arguments: gpu, objvbios, objdcb, or integer")
    ap.add_argument("--stack", nargs="*", default=[], help="additional numeric stack arguments")
    ap.add_argument("--child", action="append", default=[], metavar="NAME=OFFSET:EXTENT",
                    help="declare another child extent using stock_gpu_children GPU offset")
    ap.add_argument("--then", action="append", default=[], metavar="SYMBOL",
                    help="run another stock symbol on the same world, with the same arguments")
    ap.add_argument("--watch", default="OBJVBIOS,OBJDCB")
    ap.add_argument("--perturb", help="PROM-window read offset=value, e.g. 0x300000=0x42")
    ap.add_argument("--prom-image", help="replace the PROM-window fixture with these verbatim image bytes")
    ap.add_argument("--diff", action="store_true", help="run baseline and perturbed execution")
    ap.add_argument("--query", help="filter records to OBJ+OFF, e.g. OBJVBIOS+0x510")
    ns = ap.parse_args(argv)
    watch = [x for x in ns.watch.split(",") if x]
    child_specs = {}
    for spec in ns.child:
        name, layout = spec.split("=", 1)
        off, extent = layout.split(":", 1)
        child_specs[name] = (int(off, 0), int(extent, 0))
    perturb = {}
    if ns.perturb:
        left, right = ns.perturb.split("=", 1)
        perturb[int(left, 0)] = int(right, 0)
    if ns.diff and perturb:
        common = [sys.executable, str(Path(__file__).resolve()), ns.entry, *ns.args]
        for e in ns.then:
            common.extend(["--then", e])
        common.extend(["--watch", ns.watch])
        if ns.prom_image:
            common.extend(["--prom-image", ns.prom_image])
        for name, (off, extent) in child_specs.items():
            common.extend(["--child", f"{name}={off:#x}:{extent:#x}"])
        if ns.stack:
            common.extend(["--stack", *ns.stack])
        runs = []
        for variant, extra in (("baseline", []), ("perturbed", ["--perturb", ns.perturb])):
            proc = subprocess.run(common + extra, text=True, capture_output=True)
            parsed = []
            for line in proc.stdout.splitlines():
                try:
                    parsed.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            status_rows = [x for x in parsed if x.get("kind") == "run"]
            writes = [x for x in parsed if x.get("kind") == "write"]
            for x in writes:
                x.pop("kind", None)
                x.pop("variant", None)
            status = status_rows[0] if status_rows else {"status": {"error": proc.stderr[-1000:]}}
            print(json.dumps({"kind": "run", "variant": variant, "exit_status": proc.returncode,
                              **{k:v for k,v in status.items() if k != "kind"}}, sort_keys=True))
            for row in writes:
                if ns.query:
                    obj, off = ns.query.split("+", 1)
                    if row["object"] != obj or row["field_offset"] != int(off, 0):
                        continue
                print(json.dumps({"kind": "write", "variant": variant, **row}, sort_keys=True))
            runs.append((writes, proc.returncode))
        for row in diff_records(runs[0][0], runs[1][0]):
            print(json.dumps({"kind": "diff", **row}, sort_keys=True))
        return 0 if all(code == 0 for _rows, code in runs) else 1

    worlds = [build_world(prom_image=ns.prom_image)]
    if perturb:
        worlds[-1]["apply_perturb"](perturb)
    entries = [ns.entry, *ns.then]
    runs = []
    for world in worlds:
        status_all = []
        records_all = []
        objects = {}
        for entry in entries:
            status, rows, objects = run_entry(world, entry, ns.args, watch, child_specs, ns.stack)
            status_all.append({"entry": entry, **status})
            records_all.extend(rows)
            if not status["ok"]:
                break
        runs.append(({"ok": all(x["ok"] for x in status_all), "stages": status_all},
                     records_all, objects))
    for idx, (status, records, objects) in enumerate(runs):
        print(json.dumps({"kind": "run", "variant": "baseline" if len(runs) > 1 and idx == 0 else "perturbed",
                          "status": status, "objects": {k: f"0x{v[0]:x}" for k,v in objects.items()},
                          "untraced_register_reads": sorted({f"0x{x:x}" for x in worlds[idx]["reads"]
                                                             if x not in worlds[idx]["trace_first_reads"]}),
                          "call_errors": worlds[idx]["call_errors"]}, sort_keys=True))
        for row in records:
            if ns.query:
                obj, off = ns.query.split("+", 1)
                if row["object"] != obj or row["field_offset"] != int(off, 0):
                    continue
            print(json.dumps({"kind": "write", "variant": "baseline" if len(runs)>1 and idx==0 else "perturbed", **row}, sort_keys=True))
    if len(runs) > 1:
        changes = diff_records(runs[0][1], runs[1][1])
        for row in changes:
            print(json.dumps({"kind": "diff", **row}, sort_keys=True))
    return 0 if all(x[0]["ok"] for x in runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
