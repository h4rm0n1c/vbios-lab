"""Cached x86-64 indirect call and tail-call sites in the configured stock object."""
from __future__ import annotations

import bisect
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
import sys
import time

import evidence_index
import reply
import stockhal


_REGISTER_HELPERS = {
    "_nv053907rm": "read", "_nv053912rm": "write",
    "_nv015884rm": "read", "_nv015885rm": "write",
    "_nv049612rm": "read", "_nv049615rm": "write",
    "_nv030477rm": "read", "_nv031156rm": "read", "_nv013539rm": "read",
    "_nv031155rm": "read", "_nv031395rm": "write", "_nv031426rm": "write",
    "_nv031390rm": "write", "_nv031478rm": "write", "_nv053913rm": "write",
    "_nv031157rm": "write", "_nv030927rm": "write", "_nv031338rm": "write",
    "_nv031391rm": "write", "_nv031447rm": "write", "_nv013540rm": "write",
}
# Only these helper ABIs have been established from sampled call sites. Other
# known helper names remain visible as unclassified candidates, never writers.
_REGISTER_ARGUMENTS = {"_nv053907rm": ("ECX", "sampled"),
                       "_nv053912rm": ("ECX", "sampled"),
                       "_nv053913rm": ("ECX", "sampled")}
_INDEX_SCHEMA = 9
_PROCESS_INDEX = {}
_PROCESS_SIGNATURES = {}
# Building the index scans every .text function of the stock object (about 150 s for 580.178.04), so lookups never
# build it: they answer not_available and name this command, which builds it once outside the MCP server.
PREPARE_COMMAND = "python3 -m vbioslab callsites-prepare"


class IndexNotPrepared(RuntimeError):
    """The callsite index for the configured stock object is not in the cache; `readiness` says what was found."""

    def __init__(self, readiness):
        self.readiness = readiness
        super().__init__(readiness["reason"])


@lru_cache(maxsize=1)
def _nvoc_receiver_metadata():
    records = json.loads(Path(__file__).with_name("nvoc_classes.json").read_text(encoding="utf-8"))
    names = {}
    binders = set()
    for row in records:
        names.setdefault(int(row["gpu_offset"]), []).append(row["name"])
        binders.update(row.get("hal_binders", []))
    names = {off: vals[0] for off, vals in names.items() if len(set(vals)) == 1}
    return names, binders


def _cache_root():
    return Path(os.environ.get("VBIOSLAB_CALLSITES_CACHE", "~/.cache/vbios-lab/callsites")).expanduser()


def _cache_path(digest):
    """This schema's index for one stock object. The schema is part of the name, so another version's index is
    neither read nor overwritten (the 0.9.0/0.9.1 incident: both used <sha>.json)."""
    return _cache_root() / f"{digest}.schema{_INDEX_SCHEMA}.json"


def _legacy_cache_path(cache):
    """The pre-schema <sha>.json name beside a schema-aware cache path, or None for another path (tests redirect
    _cache_path to arbitrary files)."""
    suffix = f".schema{_INDEX_SCHEMA}.json"
    return cache.with_name(cache.name[:-len(suffix)] + ".json") if cache.name.endswith(suffix) else None


def _scan_bytes(code, symbols, image_base, start_offset=0, thunk_calls=None, field_writers=None,
                helper_calls=None, register_refs=None):
    """Pure scanner for synthetic tests and the configured ELF .text section."""
    try:
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64
        from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_INVALID
    except ImportError as exc:
        raise RuntimeError("capstone is required for stock_callsites (install it in the vbios-lab Python)") from exc
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    if field_writers is None:
        field_writers = []
    helper_calls = helper_calls or {}
    if register_refs is None:
        register_refs = []
    text_idx = symbols[0].get("text_idx", -2) if symbols else -2
    ordered = sorted((int(s["st_value"]), int(s.get("st_size", 0)), s["name"])
                     for s in symbols if s.get("name") and int(s.get("st_shndx", -1)) == text_idx)
    # Callers may supply already filtered symbol records without a text_idx marker.
    if not ordered:
        ordered = sorted((int(s["st_value"]), int(s.get("st_size", 0)), s["name"])
                         for s in symbols if s.get("name") and s.get("section") == ".text")
    sites = []
    pending_loads = {}
    constants = {}
    symbolic = {}
    class_offsets, gpu_binders = _nvoc_receiver_metadata()
    gpu_entry = bool(ordered and ordered[0][2] in gpu_binders)
    provenance = {"RDI": {"kind": "gpu", "chain": "RDI (NVOC HAL binder arg0)"}} if gpu_entry else {}
    instructions = list(md.disasm(code, start_offset))
    block_starts = set()
    for n, decoded in enumerate(instructions):
        if decoded.mnemonic.lower().startswith("j"):
            if decoded.operands and decoded.operands[0].type == X86_OP_IMM:
                block_starts.add(int(decoded.operands[0].imm))
            if decoded.mnemonic.lower() == "jmp" and n + 1 < len(instructions):
                block_starts.add(instructions[n + 1].address)
    for ins_idx, ins in enumerate(instructions):
        if ins.address in block_starts:
            # Jump targets may have other predecessors; discard linear state
            # rather than treating an earlier lexical load as dominating.
            provenance.clear()
            constants.clear()
            symbolic.clear()
            pending_loads.clear()
        operands = ins.operands
        caller = next((name for start, size, name in ordered
                       if start <= ins.address and (size == 0 or ins.address < start + size)), None)
        # Capstone's access flags cover scalar stores and read/modify/write
        # instructions (setcc, arithmetic and bitwise ops) uniformly.
        if operands and operands[0].type == X86_OP_MEM and operands[0].access & 2:
            mem = operands[0].mem
            if mem.base != X86_REG_INVALID:
                width = int(operands[0].size)
                field_writers.append({
                    "instruction": image_base + ins.address - start_offset,
                    "caller": caller, "mnemonic": ins.mnemonic,
                    "displacement": int(mem.disp), "width": width,
                    "base": ins.reg_name(mem.base).upper(),
                    "index": ins.reg_name(mem.index).upper() if mem.index != X86_REG_INVALID else None,
                    "scale": int(mem.scale),
                    "immediate": int(operands[1].imm) if len(operands) > 1 and operands[1].type == X86_OP_IMM else None,
                })
        mnemonic = ins.mnemonic.lower()
        helper = helper_calls.get(ins.address)
        if mnemonic in ("call", "jmp") and helper in _REGISTER_HELPERS:
            argreg, confidence = _REGISTER_ARGUMENTS.get(helper, (None, "unestablished"))
            value = constants.get(argreg) if argreg else None
            expr = symbolic.get(argreg) if argreg and value is None else None
            address_evidence = "constant"
            if value is None and argreg and mnemonic == "jmp":
                # A tail-call block can be a jump target whose other incoming
                # edges make the linear scanner discard its state. Retain a
                # nearby, uninterrupted immediate assignment as a labelled
                # path candidate; callers must not mistake it for a proven
                # all-path value.
                for previous in reversed(instructions[max(0, ins_idx - 12):ins_idx]):
                    prev_ops = previous.operands
                    if previous.mnemonic.lower() in ("call", "jmp") or (previous.mnemonic.lower().startswith("j") and previous.mnemonic.lower() != "jmp"):
                        break
                    if prev_ops and prev_ops[0].type == X86_OP_REG and previous.reg_name(prev_ops[0].reg).upper() == argreg:
                        if previous.mnemonic.lower().startswith("mov") and len(prev_ops) == 2 and prev_ops[1].type == X86_OP_IMM:
                            value = int(prev_ops[1].imm) & ((1 << (8 * prev_ops[0].size)) - 1)
                            address_evidence = "linear_predecessor_candidate"
                        break
            register_refs.append({
                "instruction": image_base + ins.address - start_offset,
                "caller": caller, "helper": helper, "access": _REGISTER_HELPERS[helper],
                "address": value, "argument_register": argreg,
                "argument_evidence": confidence,
                "status": (("constant" if address_evidence == "constant" else "candidate") if value is not None else "non-constant") if argreg else "unestablished",
                "address_evidence": address_evidence if value is not None else "unresolved",
                "expression": expr, "kind": "tail" if mnemonic == "jmp" else "call",
            })
        # Limited, same-basic-block constant propagation for the helper ABI's
        # ECX register argument. MOV reg, imm and MOV reg, reg are supported.
        if mnemonic == "lea" and len(operands) == 2 and operands[0].type == X86_OP_REG and operands[1].type == X86_OP_MEM:
            dst = ins.reg_name(operands[0].reg).upper()
            mem = operands[1].mem
            base_reg = ins.reg_name(mem.base).upper() if mem.base != X86_REG_INVALID else None
            index_reg = ins.reg_name(mem.index).upper() if mem.index != X86_REG_INVALID else None
            base_value = constants.get(base_reg) if base_reg else 0
            index_value = constants.get(index_reg) if index_reg else 0
            dynamic_base = base_reg if base_reg and base_value is None else None
            dynamic_index = index_reg if index_reg and index_value is None else None
            static_offset = int(mem.disp) + (base_value or 0) + ((index_value or 0) * int(mem.scale))
            if not dynamic_base and not dynamic_index:
                constants[dst] = static_offset & ((1 << (8 * operands[0].size)) - 1)
                symbolic.pop(dst, None)
            else:
                constants.pop(dst, None)
                symbolic[dst] = {"base_register": dynamic_base, "index_register": dynamic_index,
                                 "scale": int(mem.scale), "static_offset": static_offset}
        elif mnemonic in ("add", "sub") and len(operands) == 2 and operands[0].type == X86_OP_REG and operands[1].type == X86_OP_IMM:
            dst = ins.reg_name(operands[0].reg).upper()
            delta = int(operands[1].imm) * (1 if mnemonic == "add" else -1)
            if dst in constants:
                constants[dst] = (constants[dst] + delta) & ((1 << (8 * operands[0].size)) - 1)
            elif dst in symbolic:
                symbolic[dst]["static_offset"] += delta
            else:
                constants.pop(dst, None)
        elif mnemonic.startswith("mov") and len(operands) == 2 and operands[0].type == X86_OP_REG:
            dst = ins.reg_name(operands[0].reg).upper()
            src = operands[1]
            if src.type == X86_OP_IMM:
                constants[dst] = int(src.imm) & ((1 << (8 * operands[0].size)) - 1)
                symbolic.pop(dst, None)
            elif src.type == X86_OP_REG and ins.reg_name(src.reg).upper() in constants:
                constants[dst] = constants[ins.reg_name(src.reg).upper()]
                symbolic.pop(dst, None)
            elif src.type == X86_OP_REG and ins.reg_name(src.reg).upper() in symbolic:
                symbolic[dst] = dict(symbolic[ins.reg_name(src.reg).upper()])
                constants.pop(dst, None)
            else:
                constants.pop(dst, None)
                symbolic.pop(dst, None)
        elif operands and operands[0].type == X86_OP_REG and operands[0].access & 2:
            constants.pop(ins.reg_name(operands[0].reg).upper(), None)
            symbolic.pop(ins.reg_name(operands[0].reg).upper(), None)
        if mnemonic == "call":
            for reg in ("RAX", "RCX", "RDX", "R8", "R9", "R10", "R11", "EAX", "ECX", "EDX"):
                constants.pop(reg, None)
                symbolic.pop(reg, None)
        if mnemonic.startswith("ret"):
            constants.clear()
            symbolic.clear()
            provenance.clear()
            pending_loads.clear()
        if ins.mnemonic.lower() in ("call", "jmp") and len(operands) == 1:
            operand = operands[0]
            if operand.type == X86_OP_MEM and operand.mem.base != X86_REG_INVALID:
                receiver = provenance.get(ins.reg_name(operand.mem.base).upper())
                sites.append({"instruction": image_base + ins.address - start_offset, "caller": caller,
                              "register": ins.reg_name(operand.mem.base).upper(),
                              "displacement": int(operand.mem.disp),
                              "kind": "tail" if ins.mnemonic.lower() == "jmp" else "call",
                              "receiver": ({"class": receiver["class"], "provenance": "resolved: " + receiver["chain"]}
                                           if receiver and receiver.get("kind") == "class" else
                                           {"class": None, "provenance": "unresolved: receiver register is not derived from a known GPU child offset"})})
            elif (ins.mnemonic.lower() in ("call", "jmp") and
                  (thunk_calls or {}).get(ins.address) in ("__x86_indirect_thunk_" + r.lower()
                                                           for r in pending_loads)):
                thunk = thunk_calls[ins.address]
                register = thunk.rsplit("_", 1)[-1].upper()
                load = pending_loads.get(register)
                if load:
                    receiver = load.get("receiver") or provenance.get(load["base"])
                    sites.append({"instruction": image_base + ins.address - start_offset,
                                  "source_instruction": image_base + load["address"] - start_offset,
                                  "caller": caller, "register": load["base"],
                                  "displacement": load["displacement"],
                                  "kind": "call_thunk" if ins.mnemonic.lower() == "call" else "tail_thunk",
                                  "receiver": ({"class": receiver["class"], "provenance": "resolved: " + receiver["chain"]}
                                               if receiver and receiver.get("kind") == "class" else
                                               {"class": None, "provenance": "unresolved: thunk receiver register is not derived from a known GPU child offset"})})
            pending_loads = {}
        elif ins.mnemonic.lower().startswith("mov") and len(operands) == 2 and operands[0].type == X86_OP_REG:
            target_reg = ins.reg_name(operands[0].reg).upper()
            src = operands[1]
            loaded_now = False
            if src.type == X86_OP_MEM and src.mem.base != X86_REG_INVALID:
                base = ins.reg_name(src.mem.base).upper()
                disp = int(src.mem.disp)
                base_prov = provenance.get(base)
                if base_prov and base_prov.get("kind") == "gpu" and disp in class_offsets:
                    provenance[target_reg] = {"kind": "class", "class": class_offsets[disp],
                                              "chain": base_prov["chain"] + f" -> [GPU+0x{disp:x}] ({class_offsets[disp]})"}
                elif base == "RDI" and disp == 0x158:
                    provenance[target_reg] = {"kind": "subdevice", "chain": "RDI -> [arg0+0x158]"}
                elif base_prov and base_prov.get("kind") == "subdevice" and disp == 0xe0:
                    provenance[target_reg] = {"kind": "gpu", "chain": base_prov["chain"] + " -> [subdevice+0xe0] (GPU)"}
                else:
                    provenance.pop(target_reg, None)
                pending_loads[target_reg] = {"base": ins.reg_name(src.mem.base).upper(),
                                             "displacement": int(src.mem.disp), "address": ins.address,
                                             "receiver": base_prov if base_prov and base_prov.get("kind") == "class" else None}
                loaded_now = True
            elif src.type == X86_OP_REG:
                source_reg = ins.reg_name(src.reg).upper()
                if source_reg in provenance:
                    provenance[target_reg] = provenance[source_reg]
                else:
                    provenance.pop(target_reg, None)
                pending_loads.pop(target_reg, None)
            else:
                provenance.pop(target_reg, None)
                pending_loads.pop(target_reg, None)
            for reg, load in tuple(pending_loads.items()):
                if loaded_now and reg == target_reg:
                    continue
                load["age"] = load.get("age", 0) + 1
                if load["age"] > 8:
                    pending_loads.pop(reg, None)
        else:
            # Keep the common load -> retpoline sequence across nearby simple instructions.
            if pending_loads:
                if operands and operands[0].type == X86_OP_REG and ins.mnemonic.lower() not in ("cmp", "test", "bt"):
                    pending_loads.pop(ins.reg_name(operands[0].reg).upper(), None)
                for reg, load in tuple(pending_loads.items()):
                    load["age"] = load.get("age", 0) + 1
                    if load["age"] > 8:
                        pending_loads.pop(reg, None)
            if operands and operands[0].type == X86_OP_REG and operands[0].access & 2:
                provenance.pop(ins.reg_name(operands[0].reg).upper(), None)
    return sites


# --- register addresses the same-block scan above cannot see -------------------------------------------------
# A second pass over each function: forward constant propagation over its control-flow graph (a value survives a join
# only when every known predecessor agrees), which also finds forwarding wrappers of the established accessors.
_BASE_ACCESSORS = {name: {"rcx": {_REGISTER_HELPERS[name]}} for name in _REGISTER_ARGUMENTS}
_ARGUMENTS = ("rdi", "rsi", "rdx", "rcx", "r8", "r9")
_CALLER_SAVED = ("rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11")
_MENTION_RANGE = (0x1000, 0x1000000)        # below: mostly field offsets and sizes; above: not BAR0
_MENTION_LIMIT = 50                          # names listed; common sizes such as 0x1000 occur in hundreds of functions


def _canonical(name):
    """64-bit name of an x86-64 register name."""
    if name[0] == "r" and name[1:2].isdigit():
        return name.rstrip("dwb")
    if len(name) == 3 and name[0] in "er":
        return "r" + name[1:]
    if name in ("sil", "dil", "bpl", "spl"):
        return "r" + name[:-1]
    if len(name) == 2 and name[1] in "lhx":
        return "r" + name[0] + "x"
    if name in ("si", "di", "bp", "sp"):
        return "r" + name
    return name


def _register_shaped(value):
    return _MENTION_RANGE[0] <= value < _MENTION_RANGE[1] and value % 4 == 0


def _flow(code, start, relocs, entries):
    """(sites, mentions) of one function. `relocs`: {section offset of a relocation: symbol name}; `entries`: section
    offsets that code pointers in data name (jump tables, callbacks): nothing is known there.

    sites: (offset, "call"|"jmp", target symbol, {register: value}) at every relocated call or tail jump.
    values: ("c", n) a constant on all known paths, ("a", reg) the unchanged entry value of an argument register,
    ("s", n) something unknown plus the static offset n. mentions: register-shaped constants the code forms."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    ins = list(md.disasm(code, start))
    if not ins:
        return [], set()
    index = {i.address: n for n, i in enumerate(ins)}
    names = {}
    def reg(i, r):
        key = names.get(r)
        if key is None:
            key = names[r] = _canonical(i.reg_name(r))
        return key
    reloc_of, target, leaders = {}, {}, {0}
    for n, i in enumerate(ins):
        for off in range(i.address, i.address + i.size):
            if off in relocs:
                reloc_of[n] = relocs[off]
                break
        m = i.mnemonic
        if m.startswith("j"):
            op = i.operands[0]
            if op.type == X86_OP_IMM and n not in reloc_of and int(op.imm) in index:
                target[n] = index[int(op.imm)]
                leaders.add(target[n])
            leaders.add(n + 1)
        elif m.startswith("ret") or m in ("ud2", "int3"):
            leaders.add(n + 1)
    unknown = {index[e] for e in entries if e in index and e != start}
    leaders = sorted(x for x in leaders | unknown if x < len(ins))
    end = {a: b for a, b in zip(leaders, leaders[1:] + [len(ins)])}
    sites, mentions = {}, set()

    def run(a, state):
        for n in range(a, end[a]):
            i = ins[n]
            m, ops = i.mnemonic, i.operands
            if m in ("call", "jmp"):
                if n in reloc_of:
                    sites[n] = (i.address, m, reloc_of[n], dict(state))
                if m == "call":
                    for r in _CALLER_SAVED:
                        state.pop(r, None)
                continue
            if m.startswith("j") or m in ("cmp", "test", "push", "nop", "endbr64", "bt"):
                continue
            dst = reg(i, ops[0].reg) if ops and ops[0].type == X86_OP_REG else None
            value = None
            if dst and len(ops) == 2 and ops[0].size >= 4:
                src = ops[1]
                mask = (1 << (8 * ops[0].size)) - 1
                if m in ("mov", "movabs"):
                    if src.type == X86_OP_IMM and n not in reloc_of:
                        value = ("c", int(src.imm) & mask)
                    elif src.type == X86_OP_REG and src.size >= 4:
                        value = state.get(reg(i, src.reg))
                elif m == "lea" and src.type == X86_OP_MEM and n not in reloc_of:
                    total, dynamic = int(src.mem.disp), False
                    for r, scale in ((src.mem.base, 1), (src.mem.index, int(src.mem.scale))):
                        if r:
                            have = state.get(reg(i, r))
                            if have and have[0] == "c":
                                total += have[1] * scale
                            else:
                                dynamic = True
                                if have and have[0] == "s":
                                    total += have[1] * scale
                    value = ("s", total) if dynamic else ("c", total & mask)
                elif m in ("add", "sub") and src.type == X86_OP_IMM:
                    have, delta = state.get(dst), int(src.imm) * (1 if m == "add" else -1)
                    if have and have[0] == "c":
                        value = ("c", (have[1] + delta) & mask)
                    elif have and have[0] == "s":
                        value = ("s", have[1] + delta)
                elif m == "add" and src.type == X86_OP_REG:
                    pair = state.get(dst), state.get(reg(i, src.reg))
                    known = [v for v in pair if v and v[0] in "cs"]
                    if len(known) == 2 and known[0][0] == known[1][0] == "c":
                        value = ("c", (known[0][1] + known[1][1]) & mask)
                    elif known:
                        value = ("s", sum(v[1] for v in known))
                elif m == "xor" and src.type == X86_OP_REG and reg(i, src.reg) == dst:
                    value = ("c", 0)
                elif m.startswith("cmov"):
                    other = state.get(reg(i, src.reg)) if src.type == X86_OP_REG else None
                    value = other if other == state.get(dst) else None
            for r in i.regs_access()[1]:
                state.pop(reg(i, r), None)
            if dst:
                state.pop(dst, None)
                if value is not None:
                    state[dst] = value
                    if value[0] in "cs" and _register_shaped(value[1]):
                        mentions.add(value[1])
        return state

    inputs = {0: {r: ("a", r) for r in _ARGUMENTS}, **{n: {} for n in unknown}}
    work = list(inputs)
    while work:
        a = work.pop()
        state = run(a, dict(inputs[a]))
        last = end[a] - 1
        m = ins[last].mnemonic
        next_blocks = [target[last]] if last in target else []
        if m != "jmp" and not m.startswith("ret") and m not in ("ud2", "int3") and end[a] < len(ins):
            next_blocks.append(end[a])
        for b in next_blocks:
            if b in unknown:
                continue
            old = inputs.get(b)
            new = state if old is None else {r: v for r, v in old.items() if state.get(r) == v}
            if old is None or new != old:
                inputs[b] = dict(new)
                work.append(b)
    for a in sorted(inputs):                  # sites as seen with the final (smallest) input of each block
        run(a, dict(inputs[a]))
    return [sites[n] for n in sorted(sites)], mentions


def _find_wrappers(functions):
    """{name: {register: {"read", "write"}}} for functions that pass their own unchanged argument register as the
    address of an established accessor (or of such a wrapper) on some path."""
    wrappers = {}
    changed = True
    while changed:
        changed = False
        known = {**wrappers, **_BASE_ACCESSORS}
        for name, sites in functions.items():
            if name in _BASE_ACCESSORS:
                continue
            for _off, _kind, helper, state in sites:
                for register, accesses in known.get(helper, {}).items():
                    value = state.get(register)
                    if value and value[0] == "a":
                        have = wrappers.setdefault(name, {}).setdefault(value[1], set())
                        if not accesses <= have:
                            have |= accesses
                            changed = True
    return wrappers


def _flow_refs(functions, mentions, image_base, linear_refs):
    """The index entries of the second pass. functions: {name: (section start, sites)}."""
    wrappers = _find_wrappers({name: sites for name, (_start, sites) in functions.items()})
    known = {**wrappers, **_BASE_ACCESSORS}
    seen = {(r["instruction"], r["address"]) for r in linear_refs if r["address"] is not None}
    seen_offset = {(r["instruction"], (r.get("expression") or {}).get("static_offset")) for r in linear_refs
                   if r["status"] == "non-constant"}
    refs, indirect, told = [], [], {}
    for name, (_start, sites) in functions.items():
        for off, kind, helper, state in sites:
            at = image_base + off
            if helper.startswith("__x86_indirect_thunk_"):
                for register in ("rcx", "rdx"):
                    value = state.get(register)
                    if value and value[0] == "c" and _register_shaped(value[1]):
                        indirect.append([name, value[1], at, register])
                continue
            for register, accesses in known.get(helper, {}).items():
                value = state.get(register)
                if not value or value[0] == "a":
                    continue
                constant = value[0] == "c"
                if (at, value[1]) in (seen if constant else seen_offset):
                    continue
                for access in sorted(accesses):
                    refs.append({"instruction": at, "caller": name, "helper": helper, "access": access,
                                 "address": value[1] if constant else None, "argument_register": register.upper(),
                                 "status": "constant" if constant else "non-constant",
                                 "address_evidence": ("all_paths" if helper in _BASE_ACCESSORS else "via_wrapper")
                                 if constant else "unresolved",
                                 "expression": None if constant else {"static_offset": value[1]},
                                 "kind": "tail" if kind == "jmp" else "call"})
    for name, values in mentions.items():
        for value in values:
            told.setdefault(str(value), []).append(name)
    return {"flow_refs": refs, "indirect_args": indirect, "constant_mentions": {k: sorted(v) for k, v in told.items()},
            "register_wrappers": {n: {r.upper(): sorted(a) for r, a in regs.items()} for n, regs in wrappers.items()}}


def _build_index(obj):
    try:
        import capstone  # noqa: F401
    except ImportError as exc:
        raise RuntimeError("capstone is required for stock_callsites (install it in the vbios-lab Python)") from exc
    nvdriver = stockhal.configured().get("nvdriver")
    parser = os.path.join(nvdriver or "", "tools", "_pf_hal_channel_elf.py")
    if not os.path.isfile(parser):
        raise RuntimeError("nvdriver ELF parser is not configured (set nvdriver in vbios-lab config)")
    sys.path.insert(0, os.path.dirname(parser))
    from _pf_hal_channel_elf import parse_elf64_rm_object
    parsed = parse_elf64_rm_object(Path(obj), verify_digest=False)
    data = Path(obj).read_bytes()
    section_index, hdr = parsed["sections"][".text"]
    text = data[hdr[4]:hdr[4] + hdr[5]]
    funcs = {}
    for sym in parsed["symbols"]:
        if sym.get("name") and sym.get("st_type") == 2 and sym.get("st_shndx") == section_index and sym.get("st_size", 0):
            key = (sym["st_value"], sym["st_size"])
            if key not in funcs or sym["name"].startswith("_nv"):
                funcs[key] = sym["name"]
    thunk_calls = {}
    helper_calls = {}
    for section_name in parsed["sections"]:
        if section_name.startswith(".rela.text"):
            for off, symbol_idx, _typ, _addend in parsed["iter_relocations"](section_name):
                sym_name = parsed["symbols"][symbol_idx]["name"]
                if sym_name in _REGISTER_HELPERS:
                    helper_calls[off - 1] = sym_name
                if sym_name.startswith("__x86_indirect_thunk_"):
                    # x86_64 PC-relative CALL relocation points at the displacement field.
                    thunk_calls[off - 1] = sym_name
    smap = evidence_index._symbol_map()
    if smap.get("status") != "available":
        raise RuntimeError("Ghidra symbol-address calibration unavailable: " + smap.get("status", "unknown"))
    base = int(smap["image_base"])
    # Scanner instruction offsets are section-relative; ELF function symbols are .text-relative.
    sites = []
    writers = []
    register_refs = []
    relocs, entries = {}, set()
    for section_name in parsed["sections"]:
        if not section_name.startswith(".rela") or "orc" in section_name:
            continue
        in_text = section_name == ".rela.text"
        if not in_text and not section_name.startswith((".rela.rodata", ".rela.data", ".rela__jump_table")):
            continue
        for off, symbol_idx, typ, addend in parsed["iter_relocations"](section_name):
            symbol = parsed["symbols"][symbol_idx]
            if in_text:
                relocs[off] = symbol["name"]
            if symbol.get("st_type") == 3 and symbol.get("st_shndx") == section_index:     # .text+addend
                entries.update((symbol["st_value"] + addend, symbol["st_value"] + addend + 4) if typ == 2
                               else (symbol["st_value"] + addend,))
    flow, mentions = {}, {}
    ordered_entries = sorted(entries)
    for (start, size), name in funcs.items():
        if start < 0 or start + size > len(text):
            continue
        low, high = bisect.bisect_right(ordered_entries, start), bisect.bisect_left(ordered_entries, start + size)
        sites_of, told = _flow(text[start:start + size], start, relocs, ordered_entries[low:high])
        flow[name] = (start, sites_of)
        if told:
            mentions[name] = told
        sites.extend(_scan_bytes(text[start:start + size],
                                 [{"name": name, "st_value": start, "st_size": size, "section": ".text"}],
                                 base + start, start, thunk_calls, writers, helper_calls, register_refs))
    return {"schema": _INDEX_SCHEMA, "object_sha256": hashlib.sha256(data).hexdigest(), "image_base": base,
            "sites": sites, "field_writers": writers, "register_refs": register_refs,
            **_flow_refs(flow, mentions, base, register_refs),
            "evidence": "indirect memory displacement matches are candidates [I], not proof of receiver type; field writers are candidate stores and base object types are not established"}


def _stock_object():
    """Configured stock object path and its SHA-256 (memoised by stat signature)."""
    paths = stockhal.configured()
    obj = paths.get("stock_object")
    if not obj or not os.path.isfile(obj):
        raise RuntimeError("stock object is not configured or missing (set VBIOSLAB_STOCK_OBJECT or 'stock_object' in %s)" % stockhal.CONFIG_FILE)
    stat = os.stat(obj)
    signature = (os.path.realpath(obj), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    digest = _PROCESS_SIGNATURES.get(signature)
    if digest is None:
        digest = hashlib.sha256(Path(obj).read_bytes()).hexdigest()
        _PROCESS_SIGNATURES[signature] = digest
    return obj, digest


def _load_cache(cache, digest):
    """(index, None) for a usable cache file, else (None, what is there instead or None when there is no file)."""
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError) as exc:
        return None, f"unreadable ({type(exc).__name__})"
    if not isinstance(saved, dict):
        return None, "not an index"
    if saved.get("object_sha256") != digest:
        return None, "for another stock object"
    if saved.get("schema") != _INDEX_SCHEMA:
        return None, f"schema {saved.get('schema')} (this version reads schema {_INDEX_SCHEMA})"
    return saved, None


def _adopt_legacy(legacy, cache, digest):
    """Copy a same-schema legacy index to the schema-aware name, keeping the legacy file.

    Keeps the expensive artefact (a cold build is minutes) across the naming change.  A legacy file of another
    schema (or another object) is not this schema's index: it is left untouched and not reported as stale.
    """
    if cache.exists():
        return None
    saved, _found = _load_cache(legacy, digest)
    if saved is None:
        return None
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(cache.name + f".{os.getpid()}.tmp")
        tmp.write_bytes(legacy.read_bytes())
        tmp.replace(cache)
    except OSError:
        pass
    return saved


def _index(build=False):
    """The callsite index of the configured stock object. Lookups pass build=False and get IndexNotPrepared on a
    cache miss; only prepare() builds (several minutes)."""
    obj, digest = _stock_object()
    index_key = (digest, _INDEX_SCHEMA)
    cached = _PROCESS_INDEX.get(index_key)
    if cached is not None:
        return cached
    cache = _cache_path(digest)
    saved, found = _load_cache(cache, digest)
    if saved is None:
        legacy = _legacy_cache_path(cache)
        if legacy is not None and legacy.is_file():
            adopted = _adopt_legacy(legacy, cache, digest)
            if adopted is not None:
                saved, found = adopted, None
    if saved is not None:
        _PROCESS_INDEX[index_key] = saved
        return saved
    if not build:
        raise IndexNotPrepared({
            "status": "stale" if found else "absent", "path": str(cache), "object": obj, "object_sha256": digest,
            "schema": _INDEX_SCHEMA, **({"found": found} if found else {}),
            "reason": (f"the stock callsite index is not prepared for the configured stock object (sha256 "
                       f"{digest[:16]}, schema {_INDEX_SCHEMA}): " +
                       (f"the cache file {cache} is {found}" if found else f"no cache file {cache}") +
                       f". Build it once with `{PREPARE_COMMAND}` (several minutes, outside the MCP server), "
                       f"then repeat this call. This is not an answer that no call sites exist.")})
    started = time.monotonic()
    result = _build_index(obj)
    result["built"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "seconds": round(time.monotonic() - started, 1), "object": os.path.realpath(obj)}
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(cache)
    except OSError:
        pass
    _PROCESS_INDEX[index_key] = result
    return result


def _not_prepared(exc, **query):
    """not_available lookup reply: the query, the reason, the preparation command and what the cache holds."""
    return reply.not_available(str(exc), **{k: v for k, v in query.items() if v is not None},
                               prepare=PREPARE_COMMAND, index={k: v for k, v in exc.readiness.items() if k != "reason"})


# stock_hal function= coverage does not depend on the function; this name only makes the call.
_COVERAGE_ONLY = "(callsites-prepare coverage)"


def _bindings(run_missing=False):
    """Coverage of the stock HAL bind cache that stock_callsites function= inverts; with run_missing, first run the
    binders of every object and chip without a cached run (stock_hal function= run_missing=true)."""
    import mcp_server
    try:
        searched = mcp_server.t_stock_hal(function=_COVERAGE_ONLY, run_missing=run_missing)
    except (OSError, RuntimeError, ValueError) as exc:
        return {"status": "not_available", "reason": str(exc)}
    out = {"status": "partial" if searched["evidence_status"] == "partial" else "complete",
           **{k: v for k, v in searched["coverage"].items() if k != "legend"}}
    if "runs" in searched:
        out["runs"] = searched["runs"]
    return out


def _index_readiness():
    try:
        index = _index()
    except IndexNotPrepared as exc:
        return dict(exc.readiness)
    except RuntimeError as exc:
        return {"status": "not_available", "reason": str(exc)}
    obj, digest = _stock_object()
    cache = _cache_path(digest)
    built = index.get("built") or {}
    try:
        st = cache.stat()
        size, mtime = st.st_size, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))
    except OSError:
        size = mtime = None
    return {"status": "prepared", "path": str(cache), "bytes": size, "object": obj, "object_sha256": digest,
            "schema": index.get("schema"), "built_at": built.get("at") or mtime,
            "built_at_source": "recorded at build" if built.get("at") else "cache file modification time",
            **({"build_seconds": built["seconds"]} if "seconds" in built else {}),
            "sites": len(index.get("sites", [])), "field_writers": len(index.get("field_writers", [])),
            "register_refs": len(index.get("register_refs", []))}


def readiness():
    """What stock_callsites, stock_field_writers and stock_register_refs can answer now, without building anything."""
    index = _index_readiness()
    bindings = _bindings()
    return {"ready": index["status"] == "prepared" and bindings["status"] == "complete",
            "index": index, "bindings": bindings, "prepare": PREPARE_COMMAND,
            "note": "index: the callsite/field-writer/register-helper scan every lookup needs; bindings: the stock_hal "
                    "bind cache that function= inverts (incomplete bindings make function= answers partial)"}


def prepare():
    """Build the callsite index when absent and run every stock HAL binder without a cached run."""
    started = time.monotonic()
    print("callsites-prepare: callsite index (a cold build scans the whole stock .text: minutes)", file=sys.stderr)
    _index(build=True)
    index_seconds = round(time.monotonic() - started, 1)
    started = time.monotonic()
    print("callsites-prepare: stock_hal bindings of objects/chips without a cached run (minutes when cold)",
          file=sys.stderr)
    runs = _bindings(run_missing=True)
    report = readiness()
    report["seconds"] = {"index": index_seconds, "bindings": round(time.monotonic() - started, 1)}
    if runs.get("runs"):
        report["bindings"]["runs"] = runs["runs"]
    elif runs["status"] == "not_available":
        report["bindings"] = runs
    return report


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(
        prog=PREPARE_COMMAND,
        description="Prepare what stock_callsites, stock_field_writers and stock_register_refs read: build the stock "
                    "callsite index when absent and run the stock_hal binders of objects/chips without a cached run. "
                    "Prints a JSON readiness report; exit 1 when something is still not prepared.")
    parser.add_argument("--status", action="store_true",
                        help="report readiness only; build and run nothing (exit 1 when not ready)")
    args = parser.parse_args(argv)
    report = readiness() if args.status else prepare()
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0 if report["ready"] else 1


def _offset(value):
    return int(value, 0) if isinstance(value, str) else int(value)


def _format_sites(sites, object_name=None):
    funcs_by_slot = {}
    if object_name:
        result = __import__("mcp_server").t_stock_hal(object=object_name)
        for row in result.get("slots", []):
            funcs_by_slot[_offset(row["slot"])] = row["tags"]
    output = []
    for site in sites:
        row = dict(site)
        # Same notation as Ghidra and the other tools: hex addresses and displacements.
        for key in ("instruction", "source_instruction"):
            if isinstance(row.get(key), int):
                row[key] = f"0x{row[key]:x}"
        if isinstance(row.get("displacement"), int):
            row["displacement"] = f"0x{row['displacement']:x}"
        if object_name:
            row["slot_bindings"] = funcs_by_slot.get(site["displacement"], {})
            # What object_name's slot holds applies to this site only if the receiver is an object_name.
            receiver = (site.get("receiver") or {}).get("class")
            row["slot_bindings_apply"] = (
                f"yes: the receiver is resolved to {object_name}" if receiver == object_name else
                f"no: the receiver is resolved to {receiver}, not {object_name}; slot_bindings shows what "
                f"{object_name} holds at this displacement, not what this site calls" if receiver else
                f"not shown: the receiver is unresolved; slot_bindings is what {object_name} holds at this displacement "
                f"if the receiver is a {object_name}, which is not established")
        output.append(row)
    return output


_SITE_KINDS = ("memory-indirect call and tail jmp ([reg+disp]) and retpoline thunk call/jmp after a [reg+disp] "
               "load")
DIRECT_CALLS = {"included": False,
                "reason": "the callsite index records indirect call/tail-call sites only; direct `call`/`jmp` to a "
                          "symbol is not indexed, so direct callers of a function are not in this reply"}


def _site_counts(rows, what):
    """Counts of a callsite list, each saying what it counts."""
    by_disp = {}
    for disp in sorted(_offset(r["displacement"]) for r in rows):
        by_disp[f"0x{disp:x}"] = by_disp.get(f"0x{disp:x}", 0) + 1
    resolved = sum(1 for r in rows if (r.get("receiver") or {}).get("class"))
    return {"callsites": len(rows), "distinct_callers": len({r.get("caller") for r in rows}),
            "receiver_resolved": resolved, "receiver_unresolved": len(rows) - resolved,
            "by_displacement": by_disp, "what": what}


def _known_function_names(index):
    """Names a function= or caller= query can mean: the stock symbol map plus every caller in the index. None when
    the symbol map is not available (then a name cannot be checked)."""
    smap = evidence_index._symbol_map()
    if smap.get("status") != "available":
        return None
    return set(smap["name_to_address"]) | {s.get("caller") for s in index["sites"] if s.get("caller")}


def _require_function(kind, name, index):
    """UnknownName (listing close names) for a name that is no stock symbol; returns whether it was checked."""
    known = _known_function_names(index)
    if known is None:
        return False
    if name not in known and name.casefold() not in {k.casefold() for k in known}:
        raise reply.UnknownName(kind, name, known)
    return True



def _receiver_form_hedge(receiver):
    """The negative 'not a call of X' rests on the receiver class's own stock_hal run; say so when its call form is not
    verified (second and third focused verifications)."""
    try:
        form = (__import__("mcp_server").t_stock_hal(object=receiver, tags=["GM107"]) or {}).get("form_status")
    except Exception:  # no recorded run or form: the row already says what is established
        form = None
    if form == "verified":
        return ""
    return (f", if {receiver}'s {form or 'unrecorded'} call form is right (the receiver class itself comes from the "
            f"resolver, see evidence)")

def t_stock_callsites(slot=None, function=None, caller=None, object=None):
    """Find indirect callsites by slot displacement, bound function, or caller."""
    chosen = sum(v is not None for v in (slot, function, caller))
    if chosen != 1:
        raise ValueError("provide exactly one of slot, function or caller")
    try:
        index = _index()
    except IndexNotPrepared as exc:
        return _not_prepared(exc, slot=slot, function=function, caller=caller, object=object)
    sites = index["sites"]
    if slot is not None:
        target = _offset(slot)
        rows = [s for s in sites if s["displacement"] == target]
        rows = _format_sites(rows, object)
        out = {"slot": f"0x{target:x}", "object": object,
               "evidence_status": "found" if rows else "not_found",
               "scope": f"every indexed indirect call/tail-call site ({_SITE_KINDS}) in the configured stock object's "
                        f".text whose displacement is 0x{target:x}, on any receiver",
               "counts": _site_counts(rows, f"indirect call/tail-call sites through displacement 0x{target:x} on any "
                                           f"receiver (the receiver's class is proven only where receiver.class is "
                                           f"set); not calls of any one function"),
               "callsites": rows, "direct_calls": DIRECT_CALLS, "evidence": index["evidence"]}
        return out
    if caller is not None:
        needle = caller.casefold()
        rows = [s for s in sites if s.get("caller", "").casefold() == needle]
        checked = True if rows else _require_function("caller", caller, index)
        rows = _format_sites(rows, object)
        out = {"caller": caller, "object": object,
               "evidence_status": "found" if rows else "not_found",
               "scope": f"every indexed indirect call/tail-call site ({_SITE_KINDS}) inside the stock function "
                        f"{caller} (caller = the function that contains the site)",
               "counts": _site_counts(rows, f"indirect call/tail-call sites inside {caller}"),
               "callsites": rows, "direct_calls": DIRECT_CALLS, "evidence": index["evidence"]}
        if not checked:
            out["name_check"] = "not done: the stock symbol map is not available, so an unknown name also gives no sites"
        return out
    import mcp_server
    searched = mcp_server.t_stock_hal(function=function)
    bindings = searched["bindings"]
    if not bindings:
        _require_function("function", function if function.startswith("_") else
                          __import__("stockhal").FUNCTIONS.get(function, function), index)
    offsets = {}
    for binding in bindings:
        offsets.setdefault(_offset(binding["slot"]), []).append(binding)
    class_names, _binders = _nvoc_receiver_metadata()
    known_classes = set(class_names.values()) | {"GPU"}
    groups = {"proven": [], "slot_candidates": [], "ownership_conflict": []}
    for site in (s for s in sites if s["displacement"] in offsets):
        bound = offsets[site["displacement"]]
        row = _format_sites([site])[0]
        # object, slot and tags only: form provenance and not_run_tags are in the top-level bindings
        row["bindings"] = [{k: b[k] for k in ("object", "slot", "tags")} for b in bound]
        receiver = (site.get("receiver") or {}).get("class")
        objects = [b["object"] for b in bound]
        if receiver is None:
            groups["slot_candidates"].append(row)
        elif receiver in objects:
            groups["proven"].append(row)
        else:
            unknown = [o for o in objects if o not in known_classes]
            run = set(searched.get("cached_objects") or [])
            row["ownership"] = (
                f"receiver resolved to {receiver}; bound object(s) {', '.join(unknown)} have no known class, so whether "
                f"{receiver} is one of them is not established" if unknown else
                f"receiver resolved to {receiver}, which has no stock_hal run, so what its slot holds is not "
                f"established: not shown to be a call of {function} (neither confirmed nor excluded)"
                if receiver not in run else
                f"receiver resolved to {receiver}, whose executed binders do not put {function} at this slot "
                f"(bound there on: {', '.join(objects)}): a call on another object, not of {function}"
                + _receiver_form_hedge(receiver))
            groups["ownership_conflict"].append(row)
    displacements = ", ".join(f"0x{off:x}" for off in sorted(offsets)) or "none"
    at = f"at a slot displacement where a binding of {function} was found ({displacements})"
    what = {
        "proven": f"sites {at} whose receiver the scanner resolved to the object bound there (attribution as sure as "
                  f"that binding's form_status)",
        "slot_candidates": f"sites {at} whose receiver class is not resolved: calls through that slot on an object of "
                           f"unproven type, possibly bound to another function; candidates, not shown to be calls of "
                           f"{function} (unattributed, neither confirmed nor excluded)",
        "ownership_conflict": f"sites {at} whose receiver the scanner resolved to a class that is not an object bound "
                              f"there, or not established as one (each row's ownership says which); not attributed",
    }
    total = sum(len(g) for g in groups.values())
    n = {k: len(v) for k, v in groups.items()}
    gpu_bound = any(b.get("object") == "GPU" for b in bindings)
    # Fourth consumer review: the headline must say whether anything is attributed, before any count is quoted.
    rank = {"verified": 0, "unverified": 1, "inferred": 2}
    proven_objects = {(r.get("receiver") or {}).get("class") for r in groups["proven"]}
    forms = [b.get("form_status") for b in bindings if b.get("object") in proven_objects and b.get("form_status")]
    weakest = max(forms, key=lambda f: rank.get(f, 3)) if forms else None
    attribution = {
        "attribution_status": "proven" if n["proven"] else ("unproven" if total else "none"),
        **({"attribution_form_status": weakest} if n["proven"] else {}),
        "attribution": (f"{n['proven']} site(s) proven to call {function}"
                        + (f" (receiver resolved to the bound object; the binding's call form is {weakest}"
                           + (", so this is proven only if that form is right" if weakest != "verified" else "") + ")"
                           if n["proven"] else "")
                        + f"; {n['slot_candidates']} slot candidate(s) and "
                        f"{n['ownership_conflict']} ownership conflict(s) are not shown to be calls of {function} "
                        f"(unattributed, neither confirmed nor excluded)"
                        + ("; 0 proven is not evidence that it is never called (direct calls are not indexed"
                           + (", and a receiver that is the GPU object itself is never resolved, so a GPU-slot "
                              "function cannot have proven sites here" if gpu_bound else "") + ")"
                           if not n["proven"] else "")),
    }
    out = {"function": function, **attribution, "bindings": bindings,
           "counts": {**{name: _site_counts(rows, what[name]) for name, rows in groups.items()},
                      "sites_at_bound_slots": total,
                      "what": (f"every indexed indirect call/tail-call site ({_SITE_KINDS}) {at}, in three groups; only "
                               f"proven is attribution to {function}. sites_at_bound_slots is the sum of the groups "
                               f"and is not a count of calls of {function}. Direct calls are not included.")},
           "callsites_proven": groups["proven"],
           "callsites_slot_candidates": groups["slot_candidates"],
           "callsites_ownership_conflict": groups["ownership_conflict"],
           "direct_calls": DIRECT_CALLS,
           "evidence": ("receiver classes come from the resolver's GPU child-pointer chains [I] (it assumes the HAL "
                        "binder argument and subdevice shapes; each row's receiver.provenance shows the chain); "
                        "proven = that resolved receiver is the bound object, so it is as sure as that chain and the "
                        "binding's call form (attribution_form_status); every other row is a candidate or a conflict, "
                        "not proof either way. " + index["evidence"])}
    if object is not None:
        out["object_ignored"] = "object applies to caller= and slot= only; function= reports every binding instead"
    # The bindings come from cached stock_hal runs; with chips or objects missing, an empty or short list of
    # call sites is not a negative answer (same coverage as stock_hal function=).
    out["evidence_status"] = ("not_available" if not bindings else
                              "partial" if searched["evidence_status"] == "partial"
                              else "found" if total else "not_found")
    if not bindings:
        out["reason"] = (f"no stock_hal binding of {function} was found, so no slot was searched: function= only searches "
                         f"the slots where the function is bound; this is not evidence that {function} has no callers")
    out["scope"] = (f"indirect call/tail-call sites of the callsite index at the slot displacements of the "
                    f"function's stock_hal bindings ({searched.get('scope') or 'stock_hal function='}); direct calls are not "
                    f"indexed" + ("; the receiver resolver follows GPU child pointers only, so a call whose receiver is "
                                  "the GPU object itself stays a slot candidate (GPU-slot functions are never proven)"
                                  if gpu_bound else "")
                    + "; evidence_status describes the sites at bound slots (any group), attribution_status whether any "
                      "is attributed")
    if out["evidence_status"] == "partial":
        out["coverage"] = "stock_hal bindings are incomplete: see binding_coverage"
    out["binding_coverage"] = searched["coverage"]
    if "run_missing" in searched:
        out["run_missing"] = searched["run_missing"] + " (on stock_hal function=, then repeat this call)"
        out["prepare"] = (f"or run `{PREPARE_COMMAND}` once outside the MCP server: it runs every object without a "
                          f"cached run (minutes), then repeat this call")
    return out


def t_stock_field_writers(offset, width=None, caller=None, address=None, limit=100, page=None):
    """Candidate stores to a byte range overlapping offset; receiver type is unresolved."""
    target = _offset(offset)
    wanted = None if width is None else int(width)
    if page is not None and not isinstance(page, dict):
        raise ValueError("page must be an object with optional limit and offset")
    caller_key = caller.casefold() if caller else None
    address_key = _offset(address) if address is not None else None
    try:
        index = _index()
    except IndexNotPrepared as exc:
        return _not_prepared(exc, offset=f"0x{target:x}", width=wanted, caller=caller,
                             address=f"0x{address_key:x}" if address_key is not None else None)
    rows = []
    for r in index.get("field_writers", []):
        disp, size = r["displacement"], r["width"]
        if disp <= target < disp + size and (wanted is None or size == wanted):
            if caller_key and r.get("caller", "").casefold() != caller_key:
                continue
            if address_key is not None and r.get("instruction") != address_key:
                continue
            q = dict(r)
            q["instruction"] = f"0x{q['instruction']:x}"
            q["displacement"] = f"0x{disp:x}"
            q["element"] = "indexed element" if q.get("index") else "scalar"
            q["base_object"] = "unproven"
            rows.append(q)
    limit = int(page.get("limit", limit)) if page is not None else int(limit)
    start = int(page.get("offset", 0)) if page is not None else 0
    if limit < 1 or limit > 1000 or start < 0:
        raise ValueError("page limit must be 1..1000 and page offset must be non-negative")
    return {"offset": f"0x{target:x}", "width": wanted, "caller": caller, "address": f"0x{address_key:x}" if address_key is not None else None,
            "writers": rows[start:start + limit], "page": {"limit": limit, "offset": start, "total": len(rows), "next_offset": start + limit if start + limit < len(rows) else None},
            "evidence_status": "found" if rows else "not_found", "scope": "configured stock object candidate stores matching offset and supplied filters",
            "uncertainty": "candidate store by displacement/range; base register's object type is not proven"}


def t_stock_register_refs(address):
    """Find statically constant register arguments to known stock access helpers."""
    target = _offset(address)
    rows = []
    non_constant = []
    try:
        index = _index()
    except IndexNotPrepared as exc:
        return _not_prepared(exc, address=f"0x{target:x}")
    linear = [r for r in index.get("register_refs", []) if r.get("argument_evidence") == "sampled"]
    for ref in linear + index.get("flow_refs", []):
        exact = ref.get("status") in ("constant", "candidate") and ref.get("address") == target
        indexed = (ref.get("status") == "non-constant" and target >= _MENTION_RANGE[0]
                   and (ref.get("expression") or {}).get("static_offset") == target)
        if not (exact or indexed):
            continue
        row = dict(ref)
        row["instruction"] = f"0x{row['instruction']:x}"
        if exact:
            row["address"] = f"0x{target:x}"
        if row.get("helper") in index.get("register_wrappers", {}):
            row["helper_evidence"] = "forwards its own argument register to an established accessor on at least one of its paths"
        (rows if exact else non_constant).append(row)
    proven = {r["caller"] for r in rows} | {r["caller"] for r in non_constant}
    indirect = [{"caller": name, "instruction": f"0x{at:x}", "register": register.upper()}
                for name, value, at, register in index.get("indirect_args", []) if value == target and name not in proven]
    named = proven | {r["caller"] for r in indirect}
    mentioned = [n for n in index.get("constant_mentions", {}).get(str(target), []) if n not in named]
    has_candidates = any(r.get("address_evidence") == "linear_predecessor_candidate" for r in rows)
    return {"address": f"0x{target:x}",
            "readers": sorted({r["caller"] for r in rows if r["access"] == "read"}),
            "writers": sorted({r["caller"] for r in rows if r["access"] == "write"}),
            "references": rows, "non_constant_candidates": non_constant,
            "use_not_established": {
                "indirect_call_argument": indirect, "constant_in_function": mentioned[:_MENTION_LIMIT],
                "constant_in_function_total": len(mentioned),
                "meaning": "leads only, never readers or writers: the constant is passed to an indirect call whose "
                           "target is not known, or is merely formed in the function (it can be a size or other number)"},
            "evidence_status": ("partial" if has_candidates else "found") if rows else "not_found",
            **({"coverage": "includes a tail-call address from an uninterrupted local predecessor assignment; other branch paths may differ"} if has_candidates else {}),
            **register_refs_scope(),
            "limits": "Accessors: the three established helpers and functions that forward their own argument register to them. non_constant_candidates share a static offset (0x1000 and up) but the register argument includes an unknown base or index and is not asserted equal to the queried address."}


def register_refs_scope():
    """What stock_register_refs (and nv_register stock_static, which calls it) searched and did not search: one
    wording for both, so not_found never reads as "the stock driver never accesses this register"."""
    helpers = ", ".join("%s (%s, %s argument)" % (h, _REGISTER_HELPERS.get(h, "?"), arg)
                        for h, (arg, _ev) in sorted(_REGISTER_ARGUMENTS.items()))
    return {"scope": ("calls in the configured stock object to the stock register-access helpers whose argument "
                      "register is established (%s), and to functions that forward their own argument to one of them, "
                      "where that argument is a constant equal to this address: in the same basic block, or on every "
                      "known path through the function (address_evidence all_paths)" % helpers),
            "not_searched": ("accesses through other or indirect accessors, inlined MMIO, addresses taken from "
                             "objects or tables, unit-relative offsets added to a base elsewhere, and computed "
                             "addresses (a constant base is only listed in non_constant_candidates); not_found "
                             "therefore does not mean the stock driver never reads or writes this register (stock "
                             "BAR0 traces show observed accesses)")}


TOOLS = {
    "stock_callsites": (t_stock_callsites,
        "Search indirect call and tail-call sites in the configured stock object by HAL slot displacement, bound stock function, or caller (sites inside that function). Direct calls are not indexed. Receiver classes are annotated only when a recognized GPU pointer chain proves the class; other sites include an unresolved reason. function= leads with attribution_status (proven, unproven or none; proven carries attribution_form_status) and an attribution sentence, then returns every site at a displacement where the function is bound, in three groups with their own counts: callsites_proven (receiver resolved to the bound object), callsites_slot_candidates (receiver unresolved: calls through that slot on any object, not shown to be calls of the function; a receiver that is the GPU object itself is never resolved, so a GPU-slot function has no proven sites) and callsites_ownership_conflict (receiver resolved to another class, or not established as the bound object). A function with no stock_hal binding is not_available (no slot was searched). Every reply has evidence_status, scope and counts (each saying what it counts); an unknown function or caller name is an error. Optional object (with caller= or slot=) adds what that object holds at each site's displacement per chip, with slot_bindings_apply saying whether the site's receiver is that object; function= ignores it. Reads the prepared index (python3 -m vbioslab callsites-prepare); without it the reply is not_available naming that command.",
        {"slot": {"type": "string"}, "function": {"type": "string"}, "caller": {"type": "string"}, "object": {"type": "string"}}, []),
    "stock_field_writers": (t_stock_field_writers,
        "Find candidate stock stores to [base+disp] overlapping an object offset. Indexed forms are labeled; base object type remains unproven. Reads the prepared callsite index, as stock_callsites.",
        {"offset": {"type": "string"}, "width": {"type": "integer"}, "caller": {"type": "string"}, "address": {"type": "string"}, "limit": {"type": "integer"},
         "page": {"type": "object", "properties": {"limit": {"type": "integer"}, "offset": {"type": "integer"}}}}, ["offset"]),
    "stock_register_refs": (t_stock_register_refs,
        "Find known stock register-access helper calls with this constant register argument. Includes forwarding wrappers of those helpers and constants that agree on all paths. Returns reader and writer functions; `non_constant_candidates` (constant base, computed address) and `use_not_established` (leads only) are separate and never counted as readers or writers. `scope` and `not_searched` say what was searched and what was not (the same text as nv_register stock_static): not_found does not mean the stock driver never accesses the register. Reads the prepared callsite index, as stock_callsites.",
        {"address": {"type": "string"}}, ["address"]),
}
