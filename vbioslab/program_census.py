"""Corpus-level Falcon program deduplication, reachable decode and site queries.

Payloads are read in memory and never written to the cache. Cache records contain
metadata, short code-hash IDs, histograms and sites only.
"""
from __future__ import annotations

import collections
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import zlib

import firmware

SCHEMA = 16
ALGORITHM = "falcon-program-census-16"
DEFAULT_STOCK_CHIPS = ("GP104", "GV100", "TU102", "TU116", "GA100", "GA102")
DEFAULT_FAMILY_THRESHOLD = 0.65
_BRANCH = re.compile(r"^(l?call|call|l?bra|bra)\b")
_TARGET = re.compile(r"0x([0-9a-fA-F]+)(?!.*0x[0-9a-fA-F]+)")
_VBIOS_INPUT_PATHS = {}


def _tool_stamp():
    envydis = firmware._cfg_path("VBIOSLAB_ENVYTOOLS", "envytools") / "build/envydis/envydis"
    st = envydis.stat()
    return {"path_name": envydis.name, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
            "sha256": hashlib.sha256(envydis.read_bytes()).hexdigest()}


def _form(asm):
    text = asm.strip()
    if not text:
        return "EMPTY"
    if text.startswith(("???", "unkfa/7", "unkfe/5")):
        return text.split()[0]
    text = re.split(r"\s+\$", text, maxsplit=1)[0]
    text = re.split(r"\s+0x", text, maxsplit=1)[0]
    return text.strip()


def _ancestry_form(asm):
    """Same normalized sequence form used by phase-1 shingle comparisons."""
    text = asm.strip()
    if not text:
        return "EMPTY"
    if text.startswith("???"):
        return "???"
    return re.split(r"\s+\$", text, maxsplit=1)[0].split(" [", 1)[0]


def _edges_for(row):
    asm = row["asm"].strip()
    nxt = row["pc"] + row["size"]
    if asm in ("ret", "lret", "exit", "halt") or asm.startswith(("trap", "iret")):
        return (), False
    if re.fullmatch(r"bra\s+\$r\d+", asm):
        return (), False
    m = _BRANCH.match(asm)
    if not m:
        return (nxt,), False
    op = m.group(1)
    tm = _TARGET.search(asm)
    target = int(tm.group(1), 16) if tm else None
    conditional = op == "bra" and bool(target) and not re.fullmatch(r"bra\s+0x[0-9a-fA-F]+", asm)
    out = []
    if target is not None:
        out.append(target)
    if "call" in op:
        out.append(nxt)
        return tuple(dict.fromkeys(out)), True
    if conditional:
        out.append(nxt)
    return tuple(dict.fromkeys(out)), False


def _transfer_constant(asm, state):
    """Small integer constant transfer for Falcon register operands."""
    out = dict(state)
    dest = value = None
    imm = re.match(r"(mov|sethi)\s+(\$r\d+)\s+(-?0x[0-9a-fA-F]+)\b", asm)
    clear = re.match(r"clear b32 (\$r\d+)\b", asm)
    copy = re.match(r"mov(?: b32)? (\$r\d+) (\$r\d+)\b", asm)
    alu = re.match(r"(add|sub|and|or|xor)(?: b32)? (\$r\d+)(?: (\$r\d+))? (-?0x[0-9a-fA-F]+)\s*$", asm)
    if imm:
        dest, value = imm.group(2), int(imm.group(3), 16) & 0xffffffff
        if imm.group(1) == "sethi":     # replaces the high half only; envydis prints it already shifted
            value = out[dest] & 0xffff | value if dest in out else None
    elif clear:
        dest, value = clear.group(1), 0
    elif copy:
        dest, value = copy.group(1), out.get(copy.group(2))
    elif alu and (alu.group(3) or alu.group(2)) in out:
        old, val, op = out[alu.group(3) or alu.group(2)], int(alu.group(4), 16), alu.group(1)
        dest = alu.group(2)
        value = {"add": old + val, "sub": old - val, "and": old & val,
                 "or": old | val, "xor": old ^ val}[op] & 0xffffffff
    # Whatever the instruction can write is unknown, unless it is computed above.
    for n in firmware.written_registers(asm):
        out.pop(f"$r{n}", None)
    if value is not None:
        out[dest] = value
    return out


def _reachable(rows, entries, base, end):
    """Recursive descent plus CFG constant propagation across joins.

    Calls have an edge to their callee and their continuation; all constants are
    killed at the call boundary so callees cannot inherit an unjustified ABI.
    Join states retain only equal constants from every predecessor.
    """
    seen, stops = set(), collections.Counter()
    work = list(entries)
    while work:
        pc = work.pop()
        if pc in seen:
            continue
        if not base <= pc < end:
            stops["target_outside_code"] += 1
            continue
        row = rows.get(pc)
        if row is None:
            stops["missing_decode_row"] += 1
            continue
        seen.add(pc)
        if not row["asm"].strip() or "[incomplete]" in row["asm"]:
            stops["incomplete_instruction"] += 1
            continue
        succ, _call = _edges_for(row)
        if not succ:
            if _BRANCH.match(row["asm"].strip()) and not re.search(r"0x[0-9a-fA-F]+", row["asm"]):
                stops["unresolved_control_flow"] += 1
            continue
        work.extend(succ)

    ins = sorted(seen)
    preds = collections.defaultdict(list)
    succs = {}
    for pc in ins:
        row = rows[pc]
        succ, _ = _edges_for(row)
        succ = tuple(x for x in succ if x in seen)
        succs[pc] = succ
        for dst in succ:
            preds[dst].append(pc)
    root_set = set(entries) & seen
    states = {pc: None for pc in ins}
    outgoing = {pc: None for pc in ins}
    for pc in root_set:
        states[pc] = {}
    changed = True
    rounds = 0
    while changed and rounds < max(8, len(ins) * 2):
        changed = False
        rounds += 1
        for pc in ins:
            candidates = [outgoing[p] for p in preds[pc] if outgoing[p] is not None]
            if pc in root_set:
                candidates.append({})
            if not candidates:
                continue
            merged = dict(candidates[0])
            for state in candidates[1:]:
                merged = {k: v for k, v in merged.items() if state.get(k) == v}
            if states[pc] != merged:
                states[pc] = merged
                changed = True
            out = _transfer_constant(rows[pc]["asm"].strip(), merged)
            if outgoing[pc] != out:
                outgoing[pc] = out
                changed = True
    return seen, stops, {pc: state or {} for pc, state in states.items()}


def _io_map():
    try:
        xml = firmware._cfg_path("VBIOSLAB_ENVYTOOLS", "envytools") / "rnndb/falcon.xml"
        text = xml.read_text(encoding="utf-8")
    except (OSError, RuntimeError):
        return {}
    return {int(off, 16): name for off, name in re.findall(
        r'<reg(?:32|16|8)\s+offset="0x([0-9a-fA-F]+)"\s+name="([^"]+)"', text)}


def _raw_placeholder(raw, asm):
    if len(raw) >= 3 and raw[0] == 0xfa and (raw[2] & 0x0f) == 7:
        return "fa/7"
    if len(raw) >= 3 and raw[0] == 0xfe and (raw[2] & 0x0f) == 5:
        return "fe/5"
    if len(raw) >= 2 and raw[0] == 0xf9 and (raw[1] & 0x0f) == 3:
        return "f9/3"
    if asm.startswith(("???", "unk")) or "???" in asm:
        return "other_unnamed"
    return None


def _site_data(rows, pcs, constants, dmem_sizes, code, base):
    hist = collections.Counter()
    unnamed, io, high, resolved_data = [], [], [], []
    io_names = _io_map()
    dmem_max = max((x for x in dmem_sizes if x > 0), default=0)
    ordered_pcs = sorted(pcs)
    def context(pc, radius=4):
        i = ordered_pcs.index(pc)
        return "\n".join(f"{rows[q]['pc']:08x}: {code[q-base:q-base+rows[q]['size']].hex():<12} {rows[q]['asm'].strip()}"
                         for q in ordered_pcs[max(0, i-radius):i+radius+1])
    for pc in sorted(pcs):
        row = rows[pc]
        asm = row["asm"].strip()
        raw = code[pc - base:pc - base + row["size"]]
        placeholder = _raw_placeholder(raw, asm)
        form = placeholder if placeholder and placeholder != "other_unnamed" else _form(asm)
        hist[form] += 1
        if placeholder:
            unnamed.append({"pc": f"0x{pc:x}", "form": form, "listing": asm, "bytes": raw.hex(),
                            "context": context(pc)})
        io_match = re.search(r"\b(iord|iowr|iords|iowrs)\s+(?:(\$r\d+)\s+)?I\[([^]]+)\]", asm)
        if io_match:
            op, destination, operand = io_match.groups()
            value = int(operand, 16) if operand.startswith("0x") else None
            if value is None:
                bm = re.fullmatch(r"(\$r\d+)(?:\s*\+\s*(0x[0-9a-fA-F]+|\d+))?", operand)
                if bm and bm.group(1) in constants.get(pc, {}):
                    value = (constants[pc][bm.group(1)] + (int(bm.group(2), 0) if bm.group(2) else 0)) & 0xffffffff
            access = {"pc": f"0x{pc:x}", "operation": op, "register": value,
                       "register_hex": f"0x{value:x}" if value is not None else None,
                       "register_name": io_names.get(value, "UNNAMED_IN_FALCON_RNNDB") if value is not None else None,
                       "listing": asm, "resolution": "constant" if value is not None else "unresolved"}
            if op.startswith("iord") and destination:
                access["destination_register"] = destination
            if op.startswith("iowr"):
                vm = re.search(r"\]\s+(\$r\d+|-?0x[0-9a-fA-F]+)\b", asm)
                if vm:
                    source = vm.group(1)
                    written = int(source, 16) if source.startswith("0x") or source.startswith("-0x") else constants.get(pc, {}).get(source)
                    access["value_register"] = source if source.startswith("$") else None
                    access["value"] = written
                    access["value_hex"] = f"0x{written:x}" if written is not None else None
                    access["value_resolution"] = "constant" if written is not None else "unresolved"
            io.append(access)
        dm = re.search(r"\b(ld|st)\s+(b8|b16|b32)\s+(?:\$r\d+\s+)?D\[([^]]+)\]", asm)
        if dm:
            op, width, operand = dm.groups()
            value = None
            if operand.startswith("0x"):
                value = int(operand, 16)
            else:
                bm = re.fullmatch(r"(\$r\d+)(?:\+(0x[0-9a-fA-F]+))?", operand)
                if bm and bm.group(1) in constants.get(pc, {}):
                    value = (constants[pc][bm.group(1)] + (int(bm.group(2), 16) if bm.group(2) else 0)) & 0xffffffff
            site = {"pc": f"0x{pc:x}", "operation": "read" if op == "ld" else "write",
                    "width": int(width[1:]), "address": value,
                    "address_hex": f"0x{value:x}" if value is not None else None,
                    "listing": asm}
            bm = re.fullmatch(r"(\$r\d+)(?:\+(0x[0-9a-fA-F]+))?", operand)
            if bm:
                site["address_register"] = bm.group(1)
                site["address_offset"] = f"0x{int(bm.group(2),16):x}" if bm.group(2) else "0x0"
                site["address_source"] = "constant_register" if bm.group(1) in constants.get(pc, {}) else "dynamic_register"
            elif operand.startswith("0x"):
                site["address_source"] = "literal"
            if value is None:
                site["context"] = context(pc)
                resolved_data.append(site)
            elif dmem_max and value >= dmem_max:
                site.update({"high_part": f"0x{value & ~0xffffff:x}", "low_part": f"0x{value & 0xffffff:x}",
                             "dmem_threshold": dmem_max,
                             "threshold_rule": "greater than maximum descriptor-declared loaded DMEM size"})
                site["context"] = context(pc)
                high.append(site)
    return hist, unnamed, io, high, resolved_data


def _read_derived_accesses(rows, pcs, entries):
    """Conservative CFG taint for D/I-read values used as later D addresses."""
    succs, preds = {}, collections.defaultdict(list)
    for pc in pcs:
        succ, _ = _edges_for(rows[pc])
        succs[pc] = tuple(x for x in succ if x in pcs)
        for dst in succs[pc]:
            preds[dst].append(pc)
    roots = (set(entries) & set(pcs)) | {pc for pc in pcs if not preds[pc]}
    incoming = {pc: None for pc in pcs}
    outgoing = {pc: None for pc in pcs}
    def transfer(pc, asm, state):
        out = {r: set(v) for r, v in state.items()}
        if asm.startswith(("call ", "lcall ")):
            return {}
        m = re.match(r"iord(?:s)?\s+(\$r\d+)\s+I\[([^]]+)\]", asm)
        if m:
            out[m.group(1)] = {f"I-read@0x{pc:x}:{m.group(2)}"}
            return out
        dm = re.match(r"ld\s+b(?:8|16|32)\s+(\$r\d+)\s+D\[([^]]+)\]", asm)
        if dm:
            dest, operand = dm.groups()
            origins = {f"D-read@0x{pc:x}:{operand}"}
            am = re.match(r"(\$r\d+)", operand)
            if am:
                origins.update(x for x in state.get(am.group(1), ()) if not x.startswith("HIGH@"))
            out[dest] = origins
            return out
        m = re.match(r"(mov|sethi|clear|add|adc|sub|sbb|shl|shr|sar|shlc|shrc|and|or|xor|mulu|muls|div|mod|sext|extrs?|ins|"
                     r"bset|bclr|btgl|not|neg|hswap|xbit)(?: b(8|16|32))? (\$r\d+)(?: (.*))?$", asm)
        if m:
            op, width, dest, rest = m.groups()
            rest = rest or ""
            count = len(rest.split())       # operands after the destination
            # The destination is also a source: a b8 or b16 result keeps the high bits, some mnemonics change only a
            # part, and the two-operand forms compute with the old value.
            in_place = (width in ("8", "16") or op in ("sethi", "ins", "bset", "bclr", "btgl")
                        or op in ("not", "neg", "hswap") and not count
                        or op not in ("mov", "clear", "not", "neg", "hswap") and count == 1)
            deps = {x for x in state.get(dest, ()) if not (op == "sethi" and x.startswith("HIGH@"))} if in_place else set()
            for reg in re.findall(r"\$r\d+", rest):
                deps.update(state.get(reg, ()))
            imm = re.search(r"(-?0x[0-9a-fA-F]+)", rest)
            if imm and op in ("mov", "sethi", "add", "adc", "sub", "sbb", "and", "or", "xor"):
                value = int(imm.group(1), 16) & 0xffffffff
                if value & 0x10000000:
                    deps.add(f"HIGH@0x{value & ~0xffffff:x}")
            if deps:
                out[dest] = deps
            else:
                out.pop(dest, None)
            return out
        # Another instruction: taint goes only where a register is really overwritten (pop, mpop, a call). An
        # instruction without a name is not known to overwrite anything.
        if not asm.startswith(("?", "unk")):
            for n in firmware.written_registers(asm):
                out.pop(f"$r{n}", None)
        return out
    changed, rounds = True, 0
    while changed and rounds < max(8, len(pcs) * 2):
        changed = False; rounds += 1
        for pc in sorted(pcs):
            states = [outgoing[p] for p in preds[pc] if outgoing[p] is not None]
            if pc in roots:
                states.append({})
            if not states:
                continue
            merged = collections.defaultdict(set)
            for st in states:
                for reg, origins in st.items(): merged[reg].update(origins)
            merged = {r: frozenset(v) for r, v in merged.items()}
            if incoming[pc] != merged:
                incoming[pc] = merged; changed = True
            out = transfer(pc, rows[pc]["asm"].strip(), merged)
            frozen = {r: frozenset(v) for r, v in out.items()}
            if outgoing[pc] != frozen:
                outgoing[pc] = frozen; changed = True
    found = []
    ordered = sorted(pcs)
    def listing_context(at, radius=3):
        i = ordered.index(at)
        return "\n".join(f"0x{q:x}: {rows[q]['asm'].strip()}" for q in ordered[max(0, i-radius):i+radius+1])
    for pc in sorted(pcs):
        asm = rows[pc]["asm"].strip()
        dm = re.search(r"\b(ld|st)\s+b(8|16|32)\s+(?:\$r\d+\s+)?D\[([^]]+)\]", asm)
        if not dm: continue
        op, width, operand = dm.groups()
        am = re.fullmatch(r"(\$r\d+)(?:\+0x[0-9a-fA-F]+)?", operand)
        if not am: continue
        origins = sorted((incoming.get(pc) or {}).get(am.group(1), ()))
        read_origins = [x for x in origins if x.startswith(("I-read@", "D-read@"))]
        high_parts = sorted(x[5:] for x in origins if x.startswith("HIGH@"))
        if read_origins:
            ix = ordered.index(pc)
            context = "\n".join(f"0x{q:x}: {rows[q]['asm'].strip()}" for q in ordered[max(0,ix-4):ix+5])
            source_contexts = []
            for origin in read_origins:
                match = re.search(r"@0x([0-9a-f]+)", origin)
                source_pc = int(match.group(1), 16) if match else None
                if source_pc in rows:
                    source_contexts.append({"origin": origin, "context": listing_context(source_pc)})
            found.append({"pc": f"0x{pc:x}", "operation": "read" if op == "ld" else "write",
                          "width": int(width), "address_register": am.group(1),
                          "read_origins": read_origins, "known_high_parts": high_parts,
                          "listing": asm, "context": context,
                          "source_contexts": source_contexts})
    return found


def inspect_code(code, isa, base=0, entries=(0,), dmem_sizes=(), engine="unknown"):
    """Decode a synthetic or extracted code section without requiring a firmware corpus."""
    if isa not in ("fuc0", "fuc3", "fuc4", "fuc5", "fuc6"):
        raise ValueError("unsupported Falcon ISA")
    if not code:
        raise ValueError("code section is empty")
    listing = firmware._envydis(isa, bytes(code), int(base), len(code))
    rows = {x["pc"]: x for x in firmware._parse_falcon_listing(listing)}
    if not rows:
        raise ValueError("envydis returned no instruction rows")
    start_list = [int(e) if int(e) >= base else base + int(e) for e in entries]
    pcs, stops, constants = _reachable(rows, start_list, base, base + len(code))
    if not pcs:
        raise ValueError("no reachable instructions from supplied entry points")
    hist, unnamed, io, high, unresolved = _site_data(rows, pcs, constants, dmem_sizes, bytes(code), int(base))
    read_derived = _read_derived_accesses(rows, pcs, start_list)
    io_by_pc = {int(x["pc"], 16): x for x in io}
    high_by_pc = {int(x["pc"], 16): x for x in high}
    opcode_sites = []
    for pc in sorted(pcs):
        asm = rows[pc]["asm"].strip()
        raw = bytes(code)[pc - int(base):pc - int(base) + rows[pc]["size"]]
        placeholder = _raw_placeholder(raw, asm)
        form = placeholder if placeholder and placeholder != "other_unnamed" else _form(asm)
        site = {"pc": f"0x{pc:x}", "form": form, "listing": asm}
        if pc in io_by_pc:
            site["operation"] = io_by_pc[pc]["operation"]
            site["register"] = io_by_pc[pc].get("register")
        if pc in high_by_pc:
            site["high_part"] = high_by_pc[pc].get("high_part")
        opcode_sites.append(site)
    reached = sum(rows[pc]["size"] for pc in pcs)
    return {"isa": isa, "base": base, "entry_points": [f"0x{x:x}" for x in start_list],
            "code_size": len(code), "reachable_bytes": reached, "reachable_instructions": len(pcs),
            "coverage": reached / len(code), "stops": dict(stops),
            "opcode_histogram": dict(sorted(hist.items())), "unnamed_sites": unnamed,
            "io_accesses": io, "high_address_accesses": high,
            "unresolved_data_accesses": unresolved,
            "read_derived_data_accesses": read_derived,
            "opcode_sites": opcode_sites,
            "opcode_sequence": [_form(rows[pc]["asm"].strip()) for pc in sorted(pcs)],
            "ancestry_sequence": [_ancestry_form(rows[pc]["asm"].strip()) for pc in sorted(pcs)],
            "engine": engine}


def _chip_generation(chip):
    c = str(chip or "unknown").upper()
    if c.startswith("GM1") or c in ("GM107", "GM108"):
        return "Maxwell"
    if c.startswith(("GM2",)):
        return "Maxwell"
    if c.startswith("GP"):
        return "Pascal"
    if c == "GV100":
        return "Volta"
    if c.startswith("TU"):
        return "Turing"
    if c.startswith("GA"):
        return "Ampere"
    if c.startswith("AD"):
        return "Ada"
    return "unknown"


def _chip_isa(chip):
    c = str(chip or "").upper()
    if c in ("G98", "MCP77", "MCP79"):
        return "fuc0"
    if c.startswith("GF") or c.startswith("GK"):
        return "fuc5" if c in ("GK208", "GK208B", "GK208M", "GK208GL") else "fuc4"
    if c.startswith(("GT2", "GT215", "GT216", "GT218")):
        return "fuc3"
    if c.startswith(("GM", "GP", "GV", "TU", "GA", "AD")):
        return "fuc6" if c in ("GP102", "GP104", "GP106", "GP107", "GP108", "GV100", "TU102", "TU104", "TU106", "TU116", "TU117", "GA100", "GA102") else "fuc5"
    return None


def _context(code, *, source, chip="unknown", engine="unknown", app=None, app_id=None,
             target=None, target_id=None, isa=None, base=0, entries=(0,), dmem_size=0,
             confidence="unsegmented", fields=None, provenance=None, version=None):
    return {"code": bytes(code), "source": source, "chip": chip, "generation": _chip_generation(chip),
            "engine": engine, "application": app, "application_id": app_id, "target": target,
            "target_id": target_id, "isa": isa or _chip_isa(chip), "base": int(base),
            "entries": tuple(entries), "dmem_size": int(dmem_size or 0),
            "segmentation_confidence": confidence, "segmentation_fields": fields or {},
            "provenance": provenance or {}, "version": version}


def _source_vbios(index_path, include_conflicts=False, max_images=None):
    from corpuslib import _records, unique
    import identity
    records = unique(_records(str(index_path)))
    _VBIOS_INPUT_PATHS[str(Path(index_path).expanduser().resolve())] = tuple(sorted(
        {str(Path(r["path"]).expanduser().resolve()) for r in records if r.get("path")}))
    clean, conflicts = identity.partition(records)
    if include_conflicts:
        clean = records
    if max_images is not None:
        clean = clean[:max(0, int(max_images))]
    contexts, errors, counts = [], [], collections.Counter()
    for rec in clean:
        try:
            table = firmware._falcon_table(rec["path"], rust_devinit=False)
            counts[table.get("status", "unknown")] += 1
            if table.get("status") != "decoded":
                continue
            chip = table.get("chip") or "unknown"
            device = rec.get("device")
            subsystem = rec.get("subsystem") or {}
            image_name = Path(rec["path"]).name
            for row in table.get("images", []):
                if not row.get("_data"):
                    continue
                fields = row.get("descriptor_fields") or {}
                data = bytes(row["_data"])
                dv = row.get("descriptor_version")
                if dv == 1:
                    stored = int(fields.get("stored_size", len(data)))
                    uncomp = int(fields.get("uncompressed_size", stored))
                    if len(data) != stored:
                        raise ValueError("V1 stored payload length differs from BIT p descriptor")
                    if uncomp != stored:
                        if not 0 < uncomp <= 64 * 1024 * 1024:
                            raise ValueError("V1 uncompressed size exceeds the 64 MiB guard")
                        try:
                            data = zlib.decompress(data, -zlib.MAX_WBITS)
                        except zlib.error:
                            data = zlib.decompress(data)
                        if len(data) != uncomp:
                            raise ValueError("V1 decompressed length differs from descriptor")
                    code_size = int(fields["imem_load_size"])
                    data_offset = int(fields["dmem_offset"])
                    dmem_size = int(fields.get("dmem_load_size", 0))
                    if code_size > len(data) or data_offset < code_size or data_offset + dmem_size > len(data):
                        raise ValueError("V1 code/data bounds are invalid")
                    code = data[:code_size]
                    base = int(fields.get("imem_virt_base", 0))
                    entry = int(fields.get("virtual_entry", 0))
                    segfields = {"descriptor_version": 1, "code_start": 0,
                                 "imem_load_size": code_size, "dmem_offset": data_offset,
                                 "dmem_load_size": dmem_size, "stored_size": stored,
                                 "uncompressed_size": uncomp}
                elif dv in (2, 3):
                    code = data
                    code_size = int(fields.get("imem_load_size", len(code)))
                    dmem_size = int(fields.get("dmem_load_size", 0))
                    if code_size != len(code):
                        raise ValueError(f"V{dv} parsed code length differs from imem_load_size")
                    base = int(fields.get("imem_virt_base", 0))
                    entry = 0
                    segfields = {"descriptor_version": dv, "imem_load_size": code_size,
                                 "imem_virt_base": base, "dmem_load_size": dmem_size}
                else:
                    continue
                contexts.append(_context(code, source="vbios", chip=chip,
                    engine=row.get("target") or f"UNKNOWN_{row.get('target_id')}",
                    app=row.get("application"), app_id=row.get("application_id"),
                    target=row.get("target"), target_id=row.get("target_id"),
                    isa=_chip_isa(chip), base=base, entries=(entry,), dmem_size=dmem_size,
                    confidence="descriptor-delimited", fields=segfields,
                    provenance={"image": image_name, "device": device,
                                "subsystem": subsystem.get("value"),
                                "image_identity_internal": rec.get("sha256")}, version=f"BIT-p-v{dv}"))
        except Exception as exc:
            errors.append({"source": "vbios", "image": Path(rec.get("path", "")).name,
                           "reason": f"{type(exc).__name__}: image extraction failed"})
    return contexts, {"images": len(clean), "conflicts_excluded": 0 if include_conflicts else len(conflicts),
                      "tables": dict(counts), "errors": errors}


def _stock_contexts(chips=DEFAULT_STOCK_CHIPS):
    contexts, unsegmented, errors = [], [], []
    counts = {}
    for chip in chips:
        try:
            records = firmware._stock_records(chip)
        except (RuntimeError, OSError, ValueError) as exc:
            errors.append({"source": "stock", "chip": chip,
                           "reason": f"{type(exc).__name__}: configured source unavailable or invalid"})
            continue
        counts[chip] = len(records)
        byid = {r["id"]: r for r in records}
        paired = set()
        if chip in ("GP104", "GV100"):
            img_id, loader_id = (("114f698", "114f680") if chip == "GP104" else ("114f6f8", "114f6e0"))
            try:
                app = byid[img_id]["_data"]
                loader = byid[loader_id]["_data"]
                app_off, app_size = struct.unpack_from("<II", loader, 0x64)
                entry = struct.unpack_from("<I", loader, 0x70)[0]
                code_off, imem_size = struct.unpack_from("<II", loader, 0x78)
                data_off, data_size = struct.unpack_from("<II", loader, 0x80)
                if (app_off + data_off + data_size > len(app) or code_off > data_off or
                        code_off + imem_size > data_off or app_size > len(app) - app_off):
                    raise ValueError("paired loader bounds invalid")
                code = app[app_off + code_off:app_off + data_off]
                contexts.append(_context(code, source="stock", chip=chip, engine="PMU",
                    app="PMU LS application", target="PMU", isa="fuc6", entries=(entry,),
                    dmem_size=data_size, confidence="descriptor-delimited",
                    fields={"record_id": img_id, "loader_record_id": loader_id,
                            "code_offset": code_off, "data_offset": data_off,
                            "initial_imem_size": imem_size, "data_size": data_size},
                    provenance={"record": "PMU LS image", "loader": "PMU LS loader"},
                    version="580.178.04 loader-v1"))
                paired.update((img_id, loader_id))
            except (KeyError, ValueError, struct.error) as exc:
                errors.append({"source": "stock", "chip": chip, "record": "PMU LS image",
                               "reason": f"{type(exc).__name__}: {str(exc)[:180]}"})
        for r in records:
            rid, name, raw = r["id"], r.get("name", ""), bytes(r["_data"])
            fields = r.get("descriptor_fields") or {}
            if rid in paired:
                continue
            record_isa = str(r.get("isa") or "")
            if record_isa.lower().startswith("risc") or "riscv" in name.lower() or "risc-v" in name.lower():
                reason, category = _classify_stock_record(r)
                unsegmented.append({"source": "stock", "chip": chip, "record": rid,
                                    "name": name, "tag": r.get("tag"), "bundle": r.get("bundle"),
                                    "decoded_size": len(raw), "category": category, "reason": reason})
                continue
            if fields.get("image_offset") is not None and fields.get("image_size") is not None:
                off, size = int(fields["image_offset"]), int(fields["image_size"])
                if 0 < size and off + size <= len(raw):
                    engine = "SEC2" if "booter" in name.lower() else "Falcon bootloader"
                    contexts.append(_context(raw[off:off + size], source="stock", chip=chip,
                        engine=engine, app=name, target=engine, isa=r.get("isa") or _chip_isa(chip),
                        entries=(0,), confidence="descriptor-delimited",
                        fields={k: fields[k] for k in ("image_offset", "image_size", "header_size", "header_offset") if k in fields},
                        provenance={"record": rid, "name": name}, version=r.get("source_version")))
                    continue
            if fields.get("code_size") is not None and fields.get("image_offset") is not None:
                off, size = int(fields["image_offset"]), int(fields["code_size"])
                if size and off + size <= len(raw):
                    engine = "GSP generic Falcon bootloader"
                    contexts.append(_context(raw[off:off + size], source="stock", chip=chip,
                        engine=engine, app=name, target=engine, isa=r.get("isa") or _chip_isa(chip),
                        confidence="descriptor-delimited", fields={"image_offset": off, "code_size": size},
                        provenance={"record": rid, "name": name}, version=r.get("source_version")))
                    continue
            reason, category = _classify_stock_record(r)
            unsegmented.append({"source": "stock", "chip": chip, "record": rid,
                                "name": name, "tag": r.get("tag"), "bundle": r.get("bundle"),
                                "decoded_size": len(raw), "category": category, "reason": reason})
    return contexts, {"record_counts": counts, "unsegmented": unsegmented, "errors": errors}


def _classify_stock_record(row):
    name = str(row.get("name", "")).lower()
    tag = row.get("tag")
    if "risc-v" in name or "riscv" in name:
        return "firmware is a RISC-V payload, not Falcon code", "riscv"
    if "signature" in name or tag in ("0x27", "0x31", "0x32"):
        return "signature/authentication material has no instruction code bound", "signature"
    if "layout" in name or tag in ("0x12", "0x18", "0x19", "0x1a", "0x26"):
        return "bundle layout/loader metadata; not an executable image", "layout_metadata"
    if tag in ("0x39", "0x3a", "0x3b", "0x3d", "0xd", "0xe"):
        return "bundle auxiliary metadata; no code/data split", "bundle_metadata"
    if "image" in name or "bootloader" in name or tag in ("0x23", "0x24"):
        return "image/container may include Falcon code, but no checked code bounds were found", "image_unsegmented"
    return "record has no recognized executable-boundary descriptor", "unclassified_descriptor"


def _firmware_contexts(root=None):
    root = Path(root or os.environ.get("VBIOSLAB_FIRMWARE_ROOT", "/lib/firmware/nvidia"))
    contexts, inventory, errors = [], [], []
    if not root.is_dir():
        return contexts, {"root_available": False, "files": 0, "errors": [], "unsegmented": []}
    for path in sorted(x for x in root.rglob("*") if x.is_file()):
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        chip = parts[0].upper()
        engine, code, base, entry, fields, confidence = None, None, 0, 0, {}, "heuristic"
        try:
            raw = path.read_bytes()
            if path.name in ("fecs_inst.bin", "gpccs_inst.bin"):
                engine = "FECS" if path.name.startswith("fecs") else "GPCCS"
                code = raw
                fields = {"filename_role": "standalone instruction segment"}
                confidence = "heuristic"
            elif path.name in ("fecs_bl.bin", "gpccs_bl.bin"):
                engine = "FECS" if path.name.startswith("fecs") else "GPCCS"
                seg = _parse_gr_bootloader(raw)
                if seg:
                    code, base, entry, fields, confidence = seg
                else:
                    inventory.append({"file": rel, "chip": chip, "engine": engine,
                                      "category": "GR bootloader descriptor/container",
                                      "reason": "no validated code offset/size pair"})
                    continue
            elif path.name.startswith("booter_") and path.suffix == ".bin" and len(raw) >= 0x3c:
                header = struct.unpack_from("<6I", raw, 0)
                hs = struct.unpack_from("<9I", raw, header[3])
                off, size = int(header[4]), int(header[5])
                if size <= 0 or off + size > len(raw):
                    raise ValueError("SEC2 booter code bounds invalid")
                engine, code = "SEC2", raw[off:off + size]
                fields = {"header_image_offset": off, "header_image_size": size}
                confidence = "descriptor-delimited"
            elif parts[-2:] == ["pmu", "image.bin"]:
                desc = path.with_name("desc.bin").read_bytes()
                if len(desc) < 0x84:
                    raise ValueError("PMU descriptor is shorter than the code/data fields")
                image_size, tools_ver, app_ver, app_off, app_size, imem_base, entry, code_off, code_size, data_off, data_size = [
                    struct.unpack_from("<I", desc, off)[0] for off in
                    (4, 8, 0xc, 0x60, 0x64, 0x68, 0x6c, 0x74, 0x78, 0x7c, 0x80)]
                lo, hi = app_off + code_off, app_off + code_off + code_size
                if image_size > len(raw) or hi > len(raw) or app_off + app_size > len(raw) or app_off + data_off + data_size > len(raw):
                    raise ValueError("PMU code/data bounds invalid")
                engine, code, base = "PMU", raw[lo:hi], imem_base
                fields = {"descriptor_file": "desc.bin", "code_offset": code_off,
                          "code_size": code_size, "data_offset": data_off, "data_size": data_size,
                          "tools_version": tools_ver, "application_version": app_ver}
                confidence = "descriptor-delimited"
            if code is not None:
                isa = _chip_isa(chip)
                if not isa:
                    inventory.append({"file": rel, "chip": chip, "engine": engine,
                                      "category": "code-like firmware with unknown ISA", "reason": "chip ISA mapping unavailable"})
                    continue
                contexts.append(_context(code, source="firmware", chip=chip, engine=engine,
                    app=path.name, target=engine, isa=isa, base=base, entries=(entry,),
                    confidence=confidence, fields=fields, provenance={"file": rel},
                    version=fields.get("application_version")))
            elif path.suffix in (".bin", ".fw"):
                inventory.append({"file": rel, "chip": chip, "category": _firmware_category(path),
                                  "reason": "non-instruction sibling or unparsed firmware container"})
        except (OSError, ValueError, struct.error) as exc:
            errors.append({"file": rel, "reason": f"{type(exc).__name__}: firmware extraction failed"})
    return contexts, {"root_available": True, "files": sum(1 for x in root.rglob("*") if x.is_file()),
                      "errors": errors, "unsegmented": inventory}


def _firmware_category(path):
    n = path.name.lower()
    if "sig" in n or "signature" in n:
        return "signature"
    if "data" in n or "ctx" in n or "sw_" in n:
        return "data_or_context"
    if "gsp" in n or "riscv" in n:
        return "riscv_or_gsp_container"
    if "desc" in n:
        return "descriptor"
    return "unparsed_container"


def _parse_gr_bootloader(raw):
    """Recognize two recurring local GR bootloader records by bounded header geometry.

    Legacy size 0x240 uses {magic, version, dmem_offset, code_offset,
    code_size}; compact size 0x120 has code immediately after a 0x20-byte
    header. Both are empirical geometry matches; absent a documented format source,
    both boundaries are reported heuristic.
    """
    if len(raw) < 32:
        return None
    words = struct.unpack_from("<8I", raw, 0)
    if words[0] != 0x3b1d14f0 or words[1] != 1:
        return None
    if len(raw) == 0x240 and words[3] == 0x20 and words[4] == 0x40 and words[5] == 0x200:
        off, size = 0x40, 0x200
        fields = {"format": "GR bootloader legacy bounded header", "code_offset": off, "code_size": size,
                  "dmem_descriptor_offset": words[3]}
        confidence = "heuristic"
    elif len(raw) == 0x120 and words[3] == 0x20 and words[4] == 0x100 and words[5] == 0:
        off, size = 0x20, 0x100
        fields = {"format": "GR bootloader compact header; inferred code follows 0x20-byte header",
                  "code_offset": off, "code_size": size, "dmem_descriptor_offset": words[3]}
        confidence = "heuristic"
    else:
        return None
    if off + size != len(raw):
        return None
    return raw[off:off + size], 0, 0, fields, confidence


def _family_shingles(seq, n=5):
    return set(tuple(seq[i:i + n]) for i in range(max(0, len(seq) - n + 1)))


def _assign_families(programs, threshold):
    ids = sorted(programs)
    shingles = {pid: _family_shingles(p["_forms"]) for pid, p in programs.items()}
    parent = {pid: pid for pid in ids}
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    edges = []
    for i, a in enumerate(ids):
        pa = programs[a]
        group = (pa["isa"], tuple(sorted(pa["engines"])))
        for b in ids[i + 1:]:
            pb = programs[b]
            if (pb["isa"], tuple(sorted(pb["engines"]))) != group:
                continue
            A, B = shingles[a], shingles[b]
            score = len(A & B) / len(A | B) if A | B else 0.0
            if score >= threshold:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[rb] = ra
                edges.append((a, b, score))
    groups = collections.defaultdict(list)
    for pid in ids:
        groups[find(pid)].append(pid)
    fam_by_id = {}
    family_rows = []
    ordered = sorted(groups.values(), key=lambda members: min(members))
    for index, members in enumerate(ordered, 1):
        fid = f"F{index:04d}"
        for pid in members:
            fam_by_id[pid] = fid
        family_rows.append({"family_id": fid, "members": members, "program_count": len(members),
                            "relationship": "shared ancestry by similarity; identical-code duplicates are merged as one program",
                            "method": "connected components of reachable normalized 5-form Jaccard",
                            "threshold": threshold})
    return fam_by_id, family_rows, edges


def _merge_contexts(contexts, threshold=DEFAULT_FAMILY_THRESHOLD):
    by_digest = {}
    for ctx in contexts:
        digest = hashlib.sha256(ctx["code"]).hexdigest()
        p = by_digest.setdefault(digest, {"digest": digest, "code": ctx["code"], "contexts": [],
            "engines": set(), "chips": set(), "generations": set(), "apps": set(), "targets": set(),
            "app_ids": set(), "target_ids": set(), "isas": set(), "versions": set(), "dmem_sizes": set(),
            "confidences": set()})
        p["contexts"].append(ctx)
        p["engines"].add(ctx["engine"] or "unknown")
        p["chips"].add(ctx["chip"] or "unknown")
        p["generations"].add(ctx["generation"] or "unknown")
        if ctx.get("application") is not None: p["apps"].add(str(ctx["application"]))
        if ctx.get("application_id") is not None: p["app_ids"].add(ctx["application_id"])
        if ctx.get("target") is not None: p["targets"].add(str(ctx["target"]))
        if ctx.get("target_id") is not None: p["target_ids"].add(ctx["target_id"])
        if ctx.get("isa"): p["isas"].add(ctx["isa"])
        if ctx.get("version"): p["versions"].add(str(ctx["version"]))
        if ctx.get("dmem_size"): p["dmem_sizes"].add(int(ctx["dmem_size"]))
        p["confidences"].add(ctx.get("segmentation_confidence", "unsegmented"))
    full_ids = sorted(by_digest)
    display_lengths = {d: 12 for d in full_ids}
    while True:
        by_prefix = collections.defaultdict(list)
        for d in full_ids: by_prefix[d[:display_lengths[d]]].append(d)
        collisions = [items for items in by_prefix.values() if len(items) > 1]
        if not collisions: break
        for items in collisions:
            for d in items: display_lengths[d] += 2
    programs = {}
    for d, p in by_digest.items():
        pid = d[:display_lengths[d]]
        engines = sorted(p["engines"])
        isa = sorted(p["isas"])
        programs[pid] = {**p, "id": pid, "engines": engines, "isa": isa[0] if len(isa) == 1 else "mixed",
                         "code_size": len(p["code"]), "_forms": [], "_sites": {},
                         "segmentation_confidence": (next(iter(p["confidences"])) if len(p["confidences"]) == 1 else "mixed")}
    return programs


def _safe_context(ctx):
    prov = dict(ctx.get("provenance") or {})
    image_hash = prov.get("image_identity_internal")
    source_object = prov.get("record") or prov.get("file") or prov.get("image")
    source_hash = image_hash or hashlib.sha256(ctx["code"]).hexdigest()
    prov.pop("image_sha_internal", None)
    prov.pop("image_identity_internal", None)
    return {"source": ctx["source"], "chip": ctx["chip"], "generation": ctx["generation"],
            "engine": ctx["engine"], "application": ctx.get("application"),
            "application_id": ctx.get("application_id"), "target": ctx.get("target"),
            "target_id": ctx.get("target_id"), "falcon_version": ctx.get("isa"),
            "version_method": "chip-generation mapping" if ctx.get("isa") else "not determined",
            "firmware_version": ctx.get("version"),
            "segmentation_confidence": ctx.get("segmentation_confidence"),
            "segmentation_fields": ctx.get("segmentation_fields"), "provenance": prov,
            "dmem_size": ctx.get("dmem_size"), "base": ctx.get("base"),
            "entry_points": list(ctx.get("entries", ())),
            "image_identity": source_hash[:16],
            "image_identity_kind": "image_sha256" if image_hash else "code_sha256",
            "source_object": source_object}


def _public_program(pid, p, family_id):
    contexts = [_safe_context(c) for c in p["contexts"]]
    image_names = collections.defaultdict(set)
    image_chips = collections.defaultdict(set)
    for c in p["contexts"]:
        prov = c.get("provenance") or {}
        if c["source"] != "vbios" or not prov.get("image"): continue
        identity = prov.get("image_identity_internal")
        image_key = identity or f"name:{prov['image']}"
        image_names[image_key].add(prov["image"])
        image_chips[image_key].add(c.get("chip") or "unknown")
    image_records = sorted(image_names.items(), key=lambda x: (sorted(x[1])[0], x[0]))
    images = sorted({name for names in image_names.values() for name in names})
    devices = sorted({c["provenance"].get("device") for c in contexts
                      if c["source"] == "vbios" and c["provenance"].get("device") is not None})
    programs_by_source = collections.Counter(c["source"] for c in contexts)
    return {"program_id": pid, "code_hash_prefix": pid, "family_id": family_id,
            "identity": {"algorithm": "SHA-256 of descriptor-delimited code section", "code_size": p["code_size"]},
            "engine": p["engines"], "application": sorted(p["apps"]),
            "application_ids": sorted(p["app_ids"]), "target": sorted(p["targets"]),
            "target_ids": sorted(p["target_ids"]), "falcon_version": p["isa"],
            "decoder_variants": sorted(p["isas"]),
            "falcon_version_method": "chip-generation mapping; see provenance contexts",
            "generations": sorted(p["generations"]), "chips": sorted(p["chips"]),
            "device_ids": devices, "corpus_image_count": len(image_records or images), "corpus_images": images,
            "corpus_image_identities": [{"name": sorted(names)[0], "sha256": identity if not identity.startswith("name:") else None,
                                          "chips": sorted(image_chips[identity])}
                                         for identity, names in image_records],
            "corpus_image_counts_by_chip": {chip: sum(1 for names in image_chips.values() if chip in names)
                                             for chip in sorted({chip for chips_ in image_chips.values() for chip in chips_})},
            "io_register_unresolved_count": sum(1 for access in p.get("io", []) if access.get("register") is None),
            "source_context_counts": dict(sorted(programs_by_source.items())),
            "segmentation_confidence": p["segmentation_confidence"],
            "segmentation_fields": sorted({json.dumps(c.get("segmentation_fields", {}), sort_keys=True) for c in contexts}),
            "provenance": contexts, "reachable_code": p.get("reachable"),
            "opcode_histogram": p.get("histogram", {}), "unnamed_sites": p.get("unnamed", []),
            "opcode_sites": p.get("opcode_sites", []),
            "io_accesses": p.get("io", []), "high_address_accesses": p.get("high", []),
            "unresolved_data_accesses": p.get("unresolved_data", []),
            "read_derived_data_accesses": p.get("read_derived", [])}


def _cache_dir():
    return Path(os.path.expanduser(os.environ.get("VBIOSLAB_PROGRAM_CACHE", "~/.cache/vbios-lab/program-census")))


def build_census(*, sources=("vbios", "stock", "firmware"), index_path=None,
                 chips=DEFAULT_STOCK_CHIPS, firmware_root=None, include_identity_conflicts=False,
                 max_images=None, family_threshold=DEFAULT_FAMILY_THRESHOLD, use_cache=True):
    """Build the full census. Sources may be any of `vbios`, `stock`, `firmware`.

    The cache key binds the selected source records, code-section hashes,
    segmentation algorithm and installed envydis build. Cache files contain no
    payload bytes and are safe to delete at any time.
    """
    sources = tuple(sorted(set(sources)))
    unknown = set(sources) - {"vbios", "stock", "firmware"}
    if unknown: raise ValueError(f"unknown source(s): {', '.join(sorted(unknown))}")
    contexts, source_stats = [], {}
    if "vbios" in sources:
        if index_path is None:
            from mcp_server import require_index
            index_path = require_index()
        vctx, vstats = _source_vbios(index_path, include_identity_conflicts, max_images)
        contexts.extend(vctx); source_stats["vbios"] = vstats
    if "stock" in sources:
        sctx, sstats = _stock_contexts(chips)
        contexts.extend(sctx); source_stats["stock"] = sstats
    if "firmware" in sources:
        fctx, fstats = _firmware_contexts(firmware_root)
        contexts.extend(fctx); source_stats["firmware"] = fstats
    tool = _tool_stamp()
    input_hashes = sorted(hashlib.sha256(c["code"]).hexdigest() + ":" + hashlib.sha256(
        json.dumps({"context": _safe_context(c),
                    "internal_image_id": (c.get("provenance") or {}).get("image_identity_internal")},
                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        for c in contexts)
    options = {"algorithm": ALGORITHM, "schema": SCHEMA, "sources": sources, "chips": list(chips),
               "include_identity_conflicts": bool(include_identity_conflicts), "max_images": max_images,
               "family_threshold": family_threshold, "tool": tool, "code_inputs": input_hashes,
               "source_stats": hashlib.sha256(json.dumps(source_stats, sort_keys=True,
                   separators=(",", ":")).encode()).hexdigest()}
    cache_key = hashlib.sha256(json.dumps(options, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    cache = _cache_dir() / f"{cache_key}.json"
    if use_cache and cache.is_file():
        try:
            result = json.loads(cache.read_text(encoding="utf-8"))
            result["cache"] = {"status": "hit", "key": cache_key[:12]}
            return result
        except (OSError, ValueError):
            pass
    by_digest = _merge_contexts(contexts)
    decode_errors = []
    for pid, p in by_digest.items():
        first = p["contexts"][0]
        try:
            sizes = [c["dmem_size"] for c in p["contexts"] if c.get("dmem_size")]
            candidates = sorted(p["isas"])
            if not candidates or any(isa not in ("fuc0", "fuc3", "fuc4", "fuc5", "fuc6") for isa in candidates):
                raise ValueError("no supported Falcon ISA assignment")
            analyses = [inspect_code(p["code"], isa, first.get("base", 0),
                                     sorted({int(e) for c in p["contexts"] for e in c.get("entries", (0,))}),
                                     sizes, ",".join(p["engines"])) for isa in candidates]
            def decode_signature(a):
                return (a["reachable_bytes"], a["reachable_instructions"], a["opcode_histogram"],
                        a["opcode_sequence"], a["unnamed_sites"], a["io_accesses"],
                        a["high_address_accesses"], a["read_derived_data_accesses"])
            if any(decode_signature(a) != decode_signature(analyses[0]) for a in analyses[1:]):
                raise ValueError("conflicting ISA assignments produce different reachable decode/site results")
            analyzed = analyses[0]
            p["reachable"] = {"bytes": analyzed["reachable_bytes"],
                              "instructions": analyzed["reachable_instructions"],
                              "coverage": analyzed["coverage"], "stops": analyzed["stops"],
                              "entry_points": analyzed["entry_points"]}
            p["histogram"] = analyzed["opcode_histogram"]
            p["unnamed"] = analyzed["unnamed_sites"]
            p["io"] = analyzed["io_accesses"]
            p["high"] = analyzed["high_address_accesses"]
            p["unresolved_data"] = analyzed["unresolved_data_accesses"]
            p["read_derived"] = analyzed["read_derived_data_accesses"]
            p["opcode_sites"] = analyzed["opcode_sites"]
            p["_forms"] = analyzed["ancestry_sequence"]
        except (ValueError, RuntimeError, OSError) as exc:
            decode_errors.append({"program_id": pid, "reason": f"{type(exc).__name__}: {str(exc)[:240]}"})
            p["reachable"] = None
            p["histogram"] = {}; p["unnamed"] = []; p["io"] = []; p["high"] = []; p["unresolved_data"] = []; p["read_derived"] = []; p["opcode_sites"] = []
    decoded = {pid: p for pid, p in by_digest.items() if p.get("reachable")}
    fam_by_id, family_rows, family_edges = _assign_families(decoded, float(family_threshold))
    public_programs = [_public_program(pid, p, fam_by_id.get(pid)) for pid, p in sorted(by_digest.items())]
    result = {"schema": SCHEMA, "algorithm": ALGORITHM, "source_stats": source_stats,
              "program_count": len(by_digest), "decode_successes": len(decoded),
              "decode_failures": decode_errors, "family_count": len(family_rows),
              "family_method": "connected components of reachable normalized 5-form Jaccard, same ISA and engine set",
              "family_threshold": float(family_threshold), "family_edges": len(family_edges),
              "families": family_rows, "programs": public_programs,
              "tool": tool, "cache": {"status": "miss", "key": cache_key[:12]}}
    if use_cache:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
        except OSError:
            result["cache"]["write"] = "unavailable"
    return result


def filter_census(census, *, program_id=None, family=None, opcode_form=None, io_register=None,
                  high_part=None):
    """Return (matching programs, matching sites) for the census filters, unpaged."""
    progs = census.get("programs", [])
    if program_id:
        key = str(program_id).lower()
        progs = [p for p in progs if key == p["program_id"].lower() or p["program_id"].lower().startswith(key)]
    if family:
        key = str(family).lower()
        progs = [p for p in progs if p.get("family_id", "").lower() == key]
    if opcode_form:
        progs = [p for p in progs if opcode_form in p.get("opcode_histogram", {})]
    if io_register is not None:
        val = int(io_register, 0) if isinstance(io_register, str) else int(io_register)
        progs = [p for p in progs if any(x.get("register") == val for x in p.get("io_accesses", []))]
    if high_part is not None:
        val = int(high_part, 0) if isinstance(high_part, str) else int(high_part)
        h = f"0x{val:x}"
        progs = [p for p in progs if any(x.get("high_part") == h for x in p.get("high_address_accesses", []))]
    site_matches = []
    for p in progs:
        if opcode_form:
            site_matches.extend({"program_id": p["program_id"], "family_id": p.get("family_id"), "category": "opcode",
                                 **x} for x in p.get("unnamed_sites", []) if x.get("form") == opcode_form)
        if io_register is not None:
            val = int(io_register, 0) if isinstance(io_register, str) else int(io_register)
            site_matches.extend({"program_id": p["program_id"], "family_id": p.get("family_id"), "category": "io", **x}
                                for x in p.get("io_accesses", []) if x.get("register") == val)
        if high_part is not None:
            val = int(high_part, 0) if isinstance(high_part, str) else int(high_part)
            h = f"0x{val:x}"
            site_matches.extend({"program_id": p["program_id"], "family_id": p.get("family_id"), "category": "high_address", **x}
                                for x in p.get("high_address_accesses", []) if x.get("high_part") == h)
    return progs, site_matches


def query_census(census, *, program_id=None, family=None, opcode_form=None, io_register=None,
                 high_part=None, limit=100):
    """Filter a census by program/family/opcode/I/O/high-address part and return sites."""
    progs, site_matches = filter_census(census, program_id=program_id, family=family,
                                        opcode_form=opcode_form, io_register=io_register,
                                        high_part=high_part)
    max_results = max(0, min(int(limit), 1000))
    return {"program_count": len(progs), "programs": progs[:max_results],
            "site_count": len(site_matches), "sites": site_matches[:max_results],
            "limit": max_results}


def main(argv=None):
    """Build a census or query cached results; JSON output omits payload bytes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="append", choices=("vbios", "stock", "firmware"),
                        help="source to include; repeat (default: all)")
    parser.add_argument("--index", help="VBIOS corpus inventory JSON")
    parser.add_argument("--chip", action="append", help="stock chip (repeat; default is supported stock set)")
    parser.add_argument("--firmware-root", help="Linux firmware root")
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--out", help="write full census JSON to this file (default: stdout)")
    parser.add_argument("--program-id")
    parser.add_argument("--family")
    parser.add_argument("--opcode-form")
    parser.add_argument("--io-register", help="register number, decimal or 0x-prefixed")
    parser.add_argument("--high-part", help="high address part, decimal or 0x-prefixed")
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args(argv)
    census = build_census(sources=args.source or ("vbios", "stock", "firmware"),
                          index_path=args.index, chips=args.chip or DEFAULT_STOCK_CHIPS,
                          firmware_root=args.firmware_root, use_cache=not args.no_cache)
    filters = (args.program_id, args.family, args.opcode_form, args.io_register, args.high_part)
    result = query_census(census, program_id=args.program_id, family=args.family,
                          opcode_form=args.opcode_form, io_register=args.io_register,
                          high_part=args.high_part, limit=args.limit) if any(x is not None for x in filters) else census
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
