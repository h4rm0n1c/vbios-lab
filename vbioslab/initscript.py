#!/usr/bin/env python3
"""Initialization-script structure (BIT 'I') and static comparison of two images' scripts by opcode sequence.

    vbios-lab initscripts FILE_A [FILE_B]

The framing walker reads an opcode byte, gets its length from the stock format and moves to the next opcode. It
never executes, simulates or evaluates a script. `scripts()` reports opcode framing; `registers()` adds a static
view of privileged register operands from the framed bytes without evaluating conditions.

Opcode lengths: the stock 580.178.04 devinit decoder _nv013017rm (read for this release): a per-opcode reader format
(table at 0x05d680c0, opcodes 0x31..0xb5) gives the fixed part, a switch gives the variable part from decoded
fields. Opcodes that use the decoder's default one-byte format are accepted only when NVIDIA's devinit
specification gives them no operands. At boot the scripts run in another interpreter: NVIDIA's devinit program in the
image itself (BIT 'p' application 4, Maxwell 2 and later; `interpreter`). Its table gives the operand format of each
opcode it knows, and they agree with the lengths here. INIT_GENERIC_CONDITION (0x3a) has a block of byte 2 bytes: both
interpreters walk into it for the condition ids they know (driver: 0, 1, 2, 7; boot program on Pascal: 8..17) and skip
it for others. 0xb2 is known to the boot program of Volta only. 0xb3 is framed by the public layout (devinit.xml and
envytools agree; the driver rejects it, the boot program of many Pascal images and Volta knows it). A script ends at INIT_DONE (0x71) or where the stock interpreter returns
(0x6c, 0x66..0x68). Any other opcode has no established length: the walk stops there and the script is partial.
Jumps do not end the linear walk (envytools does the same); their targets and called scripts are walked too.
Bounds: each distinct script start is walked once; at most 256 main and 256 called scripts, 20000 opcodes per
script and 200000 opcodes per image (a vbios-lab limit, not a stock rule): a script cut by a limit is partial.
"""
import collections, hashlib, os, re, struct, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from container import u8, u16, resolve
from evidence import section
from devinit_layouts import LAYOUTS

STOCK_FMT = {0x31: "1b2d2bd", 0x32: "1b1w4bd", 0x33: "2b", 0x34: "1b1w5b1d", 0x35: "2b", 0x36: "1b", 0x37: "1b1d2b1w2b",
    0x38: "1b", 0x39: "2b", 0x3a: "3b", 0x3b: "2b", 0x3c: "2b", 0x47: "1b2d", 0x48: "1b2d", 0x49: "1b4d1b", 0x4a: "1b1w4bd",
    0x4b: "1b2d", 0x4c: "4b", 0x4d: "4b", 0x4e: "5b", 0x4f: "5b", 0x50: "3b", 0x51: "5b", 0x52: "4b", 0x53: "3b", 0x54: "2b",
    0x55: "3b", 0x56: "3b", 0x57: "1b1w", 0x58: "1b1d1b", 0x59: "1b1w4b2d", 0x5a: "7b", 0x5b: "1b1w", 0x5c: "1b1w",
    0x5d: "1b", 0x5e: "6b", 0x5f: "1b1d1b4d", 0x61: "1b1w1b", 0x62: "1b1w2b", 0x63: "1b", 0x65: "1b3d", 0x66: "1b",
    0x67: "1b", 0x68: "1b", 0x69: "1b1w2b", 0x6a: "2b", 0x6b: "2b", 0x6c: "1b", 0x6d: "3b", 0x6e: "1b3d", 0x6f: "2b",
    0x71: "1b", 0x72: "1b", 0x74: "1b1w", 0x75: "2b", 0x76: "2b", 0x78: "1b1w3b", 0x79: "1b1d1w", 0x7a: "1b2d", 0x87: "2b",
    0x88: "2b1d", 0x8f: "1b1d2b", 0x90: "1b2d", 0x91: "1b1d1b", 0x92: "1b", 0x96: "1b1d3b2d1b", 0x97: "1b3d",
    0x98: "1b1d1b", 0x99: "1b1d1b", 0x9a: "3b1w2b", 0x9b: "1b1d", 0x9c: "1b1d", 0xa0: "5b", 0xa1: "4b2d", 0xa2: "4b2d1b",
    0xa3: "4b1d", 0xa8: "2b", 0xa9: "2b", 0xaa: "2b1w", 0xac: "1b3d", 0xaf: "3b", 0xb0: "1b", 0xb1: "3b", 0xb4: "4b2w",
    0xb5: "1b"}
# Variable part: (field index, multiplier, offset); "strap" = BIT 'M' memory strap data count.
STOCK_EXTRA = {0x31: (4, 4), 0x32: (5, 4), 0x34: (6, 2), 0x49: (5, 2), 0x4a: (5, 4), 0x4c: (3, 3), 0x4d: (3, 2),
    0x4e: (3, 1, -1), 0x50: (2, 2), 0x51: (4, 1), 0x54: (1, 2), 0x58: (2, 4), 0x59: (5, 4), 0x91: (2, 4), 0x98: (2, 2),
    0x99: (2, 1), 0xa0: (3, 8), 0xa1: (3, 4), 0xa2: (3, 1), 0xa3: (3, 2), 0xa8: (1, 1), 0xa9: (1, 1)}
NO_OPERANDS = {0x8b, 0x8c, 0x8d, 0x8e, 0x9e, 0xab, 0xad, 0xae}     # stock default format; spec: no parameters
# Opcodes the stock decoder does not frame, framed by the public layout where NVIDIA's devinit specification and
# envytools agree (evidence "init-len-public"); the stock interpreter rejects them (error 0xffff).
PUBLIC = {0xb3: (3, 3, 4)}                    # ZM_ALTERNATING16_I2CREG: 4 + 3 x byte 3
# 0x3a condition ids that the boot program evaluates on Pascal (read in the programs of all 125 distinct Maxwell to Volta
# builds of the collection). Volta's program skips every block; no Volta script has one. Units = total count, fused = fuse word.
FUSED_OFF = "no %s: fuse words 0x%06x + 4n are 0 for n below [0x%06x]"
BOOT_CONDITIONS = {8: FUSED_OFF % ("unit is fused off", 0x21c38, 0x22430), 9: FUSED_OFF % ("unit is fused off", 0x21d70, 0x22438),
                   10: FUSED_OFF % ("unit is fused off", 0x21dbc, 0x22430)}
# GP100 and a few GP104 builds: the HBM code = bit 0 of the 17 fuse words 0x21f30 down to 0x21ef0, first word highest, & 0x7f
BOOT_CONDITIONS.update({i: "HBM code in the fuses is 0x%02x" % v for i, v in ((11, 2), (12, 0x41), (13, 0x51), (14, 0x11), (15, 0x52),
                                                                              (16, 0x12), (17, 0))})
END = {0x71, 0x6c, 0x66, 0x67, 0x68}          # stock _nv013060rm returns 0 (end of the current script)
# The stock interpreter returns an error (0xffff, or 0x56 for 0x34 0x4a 0x4b 0x79) for these framed opcodes.
STOCK_REJECTS = ({0x34, 0x4a, 0x4b, 0x4f, 0x50, 0x6d, 0x79, 0x8b, 0xa0, 0xa3, 0xab, 0xad, 0xae, 0xb2, 0xb3}
                 | set(range(0x3d, 0x47)) | set(range(0x7b, 0x87)))
CALLS = {0x5b: "direct", 0x5c: "direct", 0x6b: "index", 0x6a: "index"}   # SUB_DIRECT, JUMP_DIRECT, SUB, JUMP

NAMES = {0x10: "NV_REG_STREAM", 0x11: "ZM_REG_STREAM", 0x12: "SETBITS_NV_REG_STREAM", 0x13: "RESETBITS_NV_REG_STREAM",
    0x14: "CRTC_STREAM", 0x15: "INDEX_IO_STREAM", 0x16: "ZM_CRTC_STREAM", 0x18: "SETBITS_CRTC_STREAM",
    0x19: "RESETBITS_CRTC_STREAM", 0x1a: "IO_STREAM", 0x1b: "CRTC_READ_SPAN_STREAM", 0x1c: "SKIP_STREAM",
    0x1d: "CRTC_SPAN_STREAM", 0x1e: "DISPLAY_METHOD_STREAM", 0x20: "NV_REG_UNCOUPLED", 0x21: "ZM_REG_UNCOUPLED",
    0x22: "SETBITS_NV_REG_UNCOUPLED", 0x23: "RESETBITS_NV_REG_UNCOUPLED", 0x24: "CRTC_UNCOUPLED", 0x25: "INDEX_IO_UNCOUPLED",
    0x26: "ZM_CRTC_UNCOUPLED", 0x28: "SETBITS_CRTC_UNCOUPLED", 0x29: "RESETBITS_CRTC_UNCOUPLED", 0x2c: "NV_REG_READ",
    0x2d: "CRTC_READ", 0x2e: "DISPLAY_METHOD_UNCOUPLED", 0x31: "RESTRICT_PROG", 0x32: "IO_RESTRICT_PROG", 0x33: "REPEAT",
    0x34: "IO_RESTRICT_PLL", 0x35: "FUNCTION", 0x36: "END_REPEAT", 0x37: "COPY", 0x38: "NOT", 0x39: "IO_FLAG_CONDITION",
    0x3a: "GENERIC_CONDITION", 0x3b: "RESETBIT_CRTC_OUTDEV", 0x3c: "SETBIT_CRTC_OUTDEV", 0x47: "RESETBITS_NV_REG",
    0x48: "SETBITS_NV_REG", 0x49: "INDEX_ADDRESS_LATCHED", 0x4a: "IO_RESTRICT_PLL32", 0x4b: "PLL32",
    0x4c: "NV_ALTERNATING_I2CREG", 0x4d: "ZM_ALTERNATING_I2CREG", 0x4e: "ZM_AUTOINC_I2CREG", 0x4f: "TMDS",
    0x50: "TMDS_ARRAY", 0x51: "INDEXED_CRTC", 0x52: "CRTC", 0x53: "ZM_CRTC", 0x54: "CRTC_ZM_ARRAY", 0x55: "POLL",
    0x56: "POLL_NV", 0x57: "TIME_MSEC", 0x58: "REG_ARRAY", 0x59: "IO_RESTRICT_PROG_WM", 0x5a: "POLL_I2C",
    0x5b: "SUB_DIRECT", 0x5c: "JUMP_DIRECT", 0x5d: "DONE_CONDITION", 0x5e: "I2C_CONDITION", 0x5f: "NV_COPY", 0x61: "ZM_IO",
    0x62: "ZM_INDEX_IO", 0x63: "COMPUTE_MEM", 0x64: "DAC_REG", 0x65: "RESET", 0x66: "CONFIGURE_MEM", 0x67: "CONFIGURE_CLK",
    0x68: "CONFIGURE_PREINIT", 0x69: "IO", 0x6a: "JUMP", 0x6b: "SUB", 0x6c: "EOS", 0x6d: "MEM_RESTRICT", 0x6e: "NV_REG",
    0x6f: "MACRO", 0x70: "PLL_REG", 0x71: "DONE", 0x72: "RESUME", 0x73: "STRAP_RESTRICT", 0x74: "TIME", 0x75: "CONDITION",
    0x76: "IO_CONDITION", 0x77: "ZM_WREG", 0x78: "INDEX_IO", 0x79: "PLL", 0x7a: "ZM_REG", 0x7b: "AND", 0x7c: "OR",
    0x7d: "XOR", 0x7e: "SHIFT", 0x7f: "AND_BYTE", 0x80: "OR_BYTE", 0x81: "XOR_BYTE", 0x82: "SHIFT_BYTE",
    0x83: "RESETBITS_CRTC", 0x84: "SETBITS_CRTC", 0x85: "XMEMSEL_SCREEN_ZM_NV_REG", 0x86: "XMEMSEL_SCREEN_NV_REG",
    0x87: "XMEMSEL_PLLID", 0x88: "PLLID", 0x89: "JUMP_REL", 0x8a: "IO_RESTRICT_PLLID", 0x8b: "BREAK", 0x8c: "RESET_BEGUN",
    0x8d: "RESET_END", 0x8e: "GPIO_ALL", 0x8f: "XMEMSEL_ZM_NV_REG_ARRAY", 0x90: "DIRECT_COPY_NV_REG",
    0x91: "ZM_REG_REITERATE", 0x92: "SPREAD", 0x95: "DISPLAY_METHOD", 0x96: "INDEX_BYTE_ARRAY_NV_REG", 0x97: "ADD_NV_REG",
    0x98: "DPCD_REG", 0x99: "ZM_DPCD_REG", 0x9a: "I2C16_CONDITION", 0x9b: "OBTAIN_HW_MUTEX", 0x9c: "RELEASE_HW_MUTEX",
    0x9d: "EXEC_PMU_ROUTINE", 0x9e: "MEM_INFO", 0xa0: "FREQ_CONDITION_XLAT_VFIELD", 0xa1: "RESTRICT_XLAT_VFIELD",
    0xa2: "RESTRICT_XLAT_VFIELD_BYTE", 0xa3: "RESTRICT_XLAT_VFIELD_PLL", 0xa4: "RESTRICT_XLAT_VFIELD_PLL32",
    0xa6: "POLL_DPCD_REG", 0xa7: "DPCD_CONDITION", 0xa8: "GPIO_INCLUDE_ARRAY", 0xa9: "GPIO_EXCLUDE_ARRAY", 0xaa: "VDT",
    0xab: "NOP", 0xac: "NV_REG_CONDITION_DIRECT", 0xad: "NV_PRIVLEVEL_DOWNGRADE", 0xae: "NV_PRIVLEVEL_RESTORE",
    0xaf: "NV_REG_ARRAY_REITERATE", 0xb0: "TSOSC", 0xb1: "POLL_NV_COND", 0xb2: "HBM_TEST_PORT", 0xb3: "ZM_ALTERNATING16_I2CREG",
    0xb4: "I2C_WORD_CONDITION", 0xb5: None, 0xff: "EOL"}

MAX_OPS, MAX_SCRIPTS, MAX_IMAGE_OPS = 20000, 256, 200000

def name(op):
    return NAMES.get(op) or "0x%02x" % op

def _fields(fmt):
    """[(offset, width)] of the decoder format, one per field."""
    out, o = [], 0
    for n, k in re.findall(r"(\d*)([bwd])", fmt):
        w = {"b": 1, "w": 2, "d": 4}[k]
        for _ in range(int(n or 1)):
            out.append((o, w)); o += w
    return out

FIELDS = {op: _fields(f) for op, f in STOCK_FMT.items()}

def _block_runs(b, o, strap):
    """A 0x3a block that the boot program can run: a known id, and opcodes that fill the block exactly and end in RESUME."""
    at, end, op = o + 3, o + 3 + b[o + 2], None
    if b[o + 1] not in BOOT_CONDITIONS or end > len(b):
        return False
    while at < end:
        op = b[at]
        n, _why = length(b, at, strap)
        if n is None: return False
        at += n
    return at == end and op == 0x72

def length(b, o, strap):
    """(length, None) of the opcode at file offset o, or (None, reason). Reads only the opcode's count fields."""
    op = b[o]
    if op in NO_OPERANDS:
        return 1, None
    if op in PUBLIC:
        k, m, fixed = PUBLIC[op]
        if o + fixed > len(b):
            return None, "truncated"
        return fixed + b[o + k] * m, None
    if op == 0xb2:            # Volta boot program: mask (4), instruction, bit count, item count; item: 2 bytes and the data dwords
        if o + 8 > len(b): return None, "truncated"
        n = 8 + b[o + 7] * (2 + 4 * ((b[o + 6] + 31) // 32))
        return (n, None) if o + n <= len(b) else (None, "truncated")
    if op == 0x3a:            # 3 bytes, and the walk goes into the block, when an interpreter evaluates the id; else skip byte 2 more
        if o + 3 > len(b):
            return None, "truncated"
        return (3 if b[o + 1] in (0, 1, 2, 7) or _block_runs(b, o, strap) else 3 + b[o + 2]), None
    if op not in FIELDS:
        return None, "no established length for opcode 0x%02x (%s)" % (op, name(op))
    f = FIELDS[op]
    fixed = f[-1][0] + f[-1][1]
    if o + fixed > len(b):
        return None, "truncated"

    def val(k):
        off, w = f[k]
        return int.from_bytes(b[o + off:o + off + w], "little")
    if op in STOCK_EXTRA:
        k, m, *add = STOCK_EXTRA[op]
        extra = val(k) * m + (add[0] if add else 0)
    elif op == 0x87:
        if strap is None: return None, "XMEMSEL_PLLID needs the BIT 'M' strap data count"
        extra = strap * 4
    elif op == 0x8f:
        if strap is None: return None, "XMEMSEL_ZM_NV_REG_ARRAY needs the BIT 'M' strap data count"
        extra = val(3) * strap * 4
    elif op == 0xaf:
        extra = (val(1) + 1) * val(2) * 4
    else:
        extra = 0
    return fixed + max(extra, 0), None

def walk(b, base, rel, strap, limit_end=None, budget=None):
    """Frame one script from image offset rel: {"ops": [opcode], "bytes", "end", "targets"}. end = "done" at
    INIT_DONE, else the reason the walk stopped. budget: the opcodes left for the image (None: no image limit)."""
    o, ops, targets, skipped = base + rel, [], [], 0
    end_at = len(b) if limit_end is None else min(len(b), limit_end)
    while True:
        if o >= end_at:
            return {"ops": ops, "bytes": o - base - rel, "end": "past the end of the file", "targets": targets}
        if len(ops) >= MAX_OPS:
            return {"ops": ops, "bytes": o - base - rel, "end": "more than %d opcodes" % MAX_OPS, "targets": targets}
        if budget is not None and len(ops) >= budget:
            return {"ops": ops, "bytes": o - base - rel, "end": "image opcode budget (%d) used up" % MAX_IMAGE_OPS,
                    "targets": targets}
        op = b[o]
        n, why = length(b, o, strap)
        if n is None or o + n > end_at:
            return {"ops": ops, "bytes": o - base - rel, "end": why or "truncated", "stop_opcode": op,
                    "stop_offset": o - base, "targets": targets}
        ops.append(op)
        if op == 0x3a and n > 3:
            skipped += 1
        if op in CALLS:
            arg = u16(b, o + 1) if CALLS[op] == "direct" else b[o + 1]
            targets.append((CALLS[op], arg))
        o += n
        if op in END:
            return {"ops": ops, "bytes": o - base - rel, "end": "done" if op == 0x71 else "end (%s)" % name(op),
                    "stop_opcode": op, "stop_offset": o - base - n, "targets": targets,
                    "condition_blocks_skipped": skipped}

def seqhash(ops):
    return hashlib.sha256(bytes(ops)).hexdigest()

def token_I(b, base, bitdir):
    t = next((t for t in (bitdir or {}).get("tokens", []) if t["id"] == "I"), None)
    if t is None:
        return None
    a = base + t["rel"]
    n = min(t["size"] or 0, max(0, len(b) - a))
    words = [u16(b, a + k) for k in range(0, n - 1, 2)]
    return t["version"], t["size"], words

I_NAMES = ("script_table_ptr", "macro_index_table_ptr", "macro_table_ptr", "condition_table_ptr", "io_condition_table_ptr",
           "io_flag_condition_table_ptr", "init_function_table_ptr", "private_boot_ptr", "data_arrays_ptr",
           "pcie_settings_ptr", "devinit_tables_ptr", "devinit_tables_size", "boot_scripts_ptr", "boot_scripts_size",
           "nvlink_config_ptr", "boot_scripts_non_gc6_ptr", "boot_scripts_non_gc6_size")

def strap_count(b, base, bitdir):
    """nouveau nvbios_ramcfg_count: BIT 'M' version 1 byte 2 (size >= 5) or version 2 byte 0 (size >= 3)."""
    t = next((t for t in (bitdir or {}).get("tokens", []) if t["id"] == "M"), None)
    if t is None:
        return None
    a = base + t["rel"]
    if t["version"] == 1 and (t["size"] or 0) >= 5:
        return u8(b, a + 2)
    if t["version"] == 2 and (t["size"] or 0) >= 3:
        return u8(b, a)
    return None

def scripts(b, base, exp, bitdir, keep_ops=False):
    """Section: BIT 'I' pointers, the main scripts of the script table and the subroutines they call."""
    tok = token_I(b, base, bitdir)
    if tok is None:
        return section("absent", ["init-I"], evidence_status="not_available", reason="no BIT 'I' token")
    ver, size, words = tok
    ptrs = {I_NAMES[k]: w for k, w in enumerate(words[:len(I_NAMES)]) if w is not None}
    tbl = ptrs.get("script_table_ptr")
    if not tbl:
        return section("absent", ["init-I"], evidence_status="not_available", version=ver, pointers=ptrs, reason="no script table pointer")
    strap = strap_count(b, base, bitdir)
    a = base + resolve(tbl, exp)
    mains = []
    while len(mains) < MAX_SCRIPTS:
        p = u16(b, a + 2 * len(mains))
        if not p:
            break
        mains.append(p)

    cache, used = {}, [0]

    def rec(r, kind, idx=None):
        rr = resolve(r, exp)
        if rr not in cache:              # each distinct start is walked once; the image budget bounds the total
            w = walk(b, base, rr, strap, budget=max(0, MAX_IMAGE_OPS - used[0]))
            used[0] += len(w["ops"])
            one = {"rel": rr, "bytes": w["bytes"], "opcodes": len(w["ops"]), "end": w["end"],
                   "complete": w["end"] == "done" or w["end"].startswith("end ("), "sequence_sha256": seqhash(w["ops"])}
            if w.get("condition_blocks_skipped"):
                one["condition_blocks_skipped"] = w["condition_blocks_skipped"]
            pub = sorted({name(x) for x in set(w["ops"]) if x in PUBLIC})
            rej = sorted({name(x) for x in set(w["ops"]) if x in STOCK_REJECTS})
            if pub: one["framed_by_public_layout"] = pub
            if rej: one["stock_interpreter_rejects"] = rej
            if "stop_opcode" in w: one["stop_opcode"] = name(w["stop_opcode"])
            one["stop_offset"] = w.get("stop_offset", rr + w["bytes"])
            cache[rr] = (w, one)
        w, one = cache[rr]
        out = dict({"kind": kind}, **one)
        if idx is not None: out["index"] = idx
        if keep_ops: out["ops"] = w["ops"]
        return out, w["targets"]
    walked, queue, seen, queued = [], collections.deque(), set(), set()

    def enqueue(targets):
        for t in targets:
            if t not in queued:
                queued.add(t); queue.append(t)
    for i, p in enumerate(mains):
        r, t = rec(p, "main", i); walked.append(r); seen.add(p); enqueue(t)
    subs = []
    while queue and len(subs) < MAX_SCRIPTS:
        kind, arg = queue.popleft()
        p = arg if kind == "direct" else (u16(b, a + 2 * arg) if arg < len(mains) else None)
        if not p or p in seen:
            continue
        seen.add(p)
        r, t = rec(p, "called"); subs.append(r); enqueue(t)
    allw = walked + subs
    status = "decoded" if all(s["complete"] for s in allw) else "partial"
    keys = ["init-I", "init-len", "init-names"] + (["init-len-public"] if any("framed_by_public_layout" in s for s in allw) else [])
    if any(op in s_ops for s_ops in (set(w["ops"]) for w, _one in cache.values()) for op in (0x3a, 0xb2)): keys.append("init-boot")
    out = section(status, keys, version=ver, size=size, pointers=ptrs,
                  strap_data_count=strap, main_scripts=walked, called_scripts=subs,
                  complete=sum(s["complete"] for s in allw), partial=sum(not s["complete"] for s in allw))
    stops = sorted({s["stop_opcode"] for s in allw if "stop_opcode" in s})
    if stops:
        out["stop_opcodes"] = stops
    if used[0] >= MAX_IMAGE_OPS:
        out["opcode_budget"] = "the image opcode budget (%d) was used up: later scripts are partial" % MAX_IMAGE_OPS
    return out

# ---------------------------------------------------------------- the interpreter that runs the scripts at boot

def interpreter(data, imem):
    """Opcode table of NVIDIA's devinit program: {opcode: (operand format, handler address)}, or None.

    The data part has pairs (opcode, offset of its format text) up to 0xff, the format texts, and one handler address per
    pair. Format: count and b / w / d, or s for a signed byte; the opcode byte itself is not in it. What a handler reads
    beyond the format (arrays) is in its code only."""
    d = data[imem:]
    text = d.find(b"\x001b\x001b1w\x002b\x00")
    at = d.rfind(b"\x33\x01\x36\x00\x38\x00", 0, max(text, 0))
    if at < 0: return None
    pairs = []
    while at + 1 < text and d[at] != 0xff:
        pairs.append((d[at], d[at + 1])); at += 2
    end = text + 1                                          # the first text is empty: no operands
    while m := re.match(rb"(\d[bswd])+\0", d[end:end + 24]):
        end += m.end()
    end = end + 3 & ~3
    if end + 4 * len(pairs) > len(d): return None
    handlers = struct.unpack_from("<%dI" % len(pairs), d, end)
    formats = [d[text + k:].split(b"\0")[0].decode("latin1") for _op, k in pairs]
    if not all(0x100 < h < imem for h in handlers) or not all(re.fullmatch(r"(\d[bswd])*", f) for f in formats): return None
    return {op: (f, h) for (op, _k), f, h in zip(pairs, formats, handlers)}

def _size(fmt):
    return sum(int(n) * {"b": 1, "s": 1, "w": 2, "d": 4}[k] for n, k in re.findall(r"(\d)([bswd])", fmt))

def boot_interpreter(path):
    """The opcode table of the image's own devinit program, and the opcodes of its scripts that the program does not know."""
    import firmware
    try: rows = firmware._falcon_table(path)["images"]
    except ValueError as e: return {"evidence_status": "not_available", "reason": str(e)}
    row = next((r for r in rows if r.get("application_id") == 4 and r.get("_data")), None)
    if row is None: return {"evidence_status": "not_available", "reason": "no devinit program (BIT 'p' application 4) in this image"}
    table = interpreter(row["_data"], row["descriptor_fields"]["imem_load_size"])
    if table is None: return {"evidence_status": "not_found", "reason": "no opcode table in the devinit program"}
    b, base, exp, bd, _end = _read_image(path)
    sec = scripts(b, base, exp, bd, keep_ops=True)
    used = {op for s in sec.get("main_scripts", []) + sec.get("called_scripts", []) for op in s["ops"]}
    return {"evidence_status": "found", "program": "BIT 'p' application 4, code 0x%x bytes" % row["descriptor_fields"]["imem_load_size"],
            "opcodes": [{"opcode": "0x%02x" % op, "name": name(op), "format": f, "fixed_bytes": 1 + _size(f), "handler": "0x%x" % h}
                        for op, (f, h) in sorted(table.items())],
            "used_but_unknown": ["0x%02x %s" % (op, name(op)) for op in sorted(used - set(table))]}

# ---------------------------------------------------------------- comparison

def compare(sa, sb):
    """Compare two scripts sections (made with keep_ops=True) by opcode sequence, script by script (main scripts by
    index). Returns opcode-level differences only: names and counts, no operand."""
    import difflib
    rows = []
    ma, mb = sa.get("main_scripts", []), sb.get("main_scripts", [])
    for i in range(max(len(ma), len(mb))):
        a = ma[i] if i < len(ma) else None
        b = mb[i] if i < len(mb) else None
        r = {"script": i}
        if a is None or b is None:
            r["only_in"] = "A" if b is None else "B"; rows.append(r); continue
        r.update(opcodes_a=a["opcodes"], opcodes_b=b["opcodes"], complete=[a["complete"], b["complete"]],
                 same_sequence=a["sequence_sha256"] == b["sequence_sha256"])
        if not r["same_sequence"]:
            sm = difflib.SequenceMatcher(None, a["ops"], b["ops"], autojunk=False)
            changes = [(tag, i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]
            r["ratio"] = round(sm.ratio(), 4)
            r["changes"] = {t: sum(1 for c in changes if c[0] == t) for t in ("replace", "delete", "insert")}
            first = next((x for x in sm.get_opcodes() if x[0] != "equal"), None)
            if first:
                r["first_difference"] = {"index": first[1], "a": [name(x) for x in a["ops"][first[1]:first[2]][:8]],
                                         "b": [name(x) for x in b["ops"][first[3]:first[4]][:8]]}
            ca, cb = {}, {}
            for x in a["ops"]: ca[x] = ca.get(x, 0) + 1
            for x in b["ops"]: cb[x] = cb.get(x, 0) + 1
            r["opcode_count_delta"] = {name(k): cb.get(k, 0) - ca.get(k, 0) for k in sorted(set(ca) | set(cb))
                                       if cb.get(k, 0) != ca.get(k, 0)}
        rows.append(r)
    return rows

def load(path):
    b, base, exp, B, _image_end = _read_image(path)
    return scripts(b, base, exp, B, keep_ops=True)

def _read_image(path):
    import container, bit
    with open(path, "rb") as f: b = f.read()
    base, kind, _ = container.locate_base(b)
    if base is None:
        sys.exit("%s: no PCI ROM image" % path)
    imgs, _ = container.chain(b, base)
    exp = container.expansion(b, base)
    first = imgs[0]
    end = base + max(first["length"], (first["pcir_blocks"] or 0) * 512) if first["length"] else len(b)
    B = bit.directory(b, base, exp, min(end, len(b)))
    return b, base, exp, B, min(end, len(b))


# Register metadata is deliberately limited to fields that devinit.xml describes as
# privileged GPU register addresses. The generated layout table supplies their offsets.
OPERANDS = {
    0x31: (("condAddr", "read for condition", "mask", None), ("addr", "write", None, "data")),
    0x32: (("addr", "write", None, "data"),),
    0x37: (("reg", "read", "smask", None),),
    0x47: (("addr", "masked write", "data", "resetbits"),),
    0x48: (("addr", "masked write", "data", "setbits"),),
    0x58: (("startreg", "sequence write", None, "data"),),
    0x59: (("addr", "masked write", "andmask", "data"),),
    0x5f: (("addr", "read", None, None), ("destaddr", "NV_COPY", "destandmask", None)),
    0x65: (("addr", "write", None, "value1"), ("addr", "write", None, "value2")),
    0x6e: (("addr", "masked write", "mask", "data"),),
    0x7a: (("addr", "write", None, "data"),),
    0x85: (("addr", "strap-indexed write", None, "data"),),
    0x86: (("addr", "strap-indexed write", "mask", "data"),),
    0x8f: (("addr", "strap-indexed write", None, "data"),),
    0x90: (("addr", "read", None, None), ("destaddr", "write", None, None)),
    0x91: (("addr", "write", None, "data"),),
    0x96: (("addr", "read", "andmask", None), ("destaddr", "masked write", "destandmask", None)),
    0x97: (("addr", "add", "mask", "add"),),
    0xa1: (("reg", "masked write", "mask", "data"),),
    0xa2: (("reg", "masked write", "mask", "data"),),
    0xaf: (("addr", "write", None, "data"),),
    0xac: (("addr", "read for condition", "mask", "data"),),
}
CONDITION_OPS = {0x39, 0x3a, 0x56, 0x5d, 0x5e, 0x75, 0x76, 0x9a, 0xa7, 0xac, 0xb1, 0xb4}
CONDITION_TABLE_OPS = {0x56: "condition", 0x75: "condition", 0xb1: "condition"}
OTHER_OPERAND_OPS = {0x34, 0x4a, 0x4b, 0x4c, 0x4d, 0x4e, 0x4f, 0x50, 0x51, 0x52, 0x53,
                     0x54, 0x59, 0x5a, 0x5e, 0x62, 0x64, 0x78, 0x79, 0x98, 0x99, 0x9a,
                     0xa6, 0xa7, 0xb2, 0xb3, 0xb4}

def _layout(op):
    """Field name -> (byte offset, byte width), from the checked-in devinit.xml table."""
    row = LAYOUTS.get(op)
    if not row: return {}, None
    return {name: (off, width) for name, off, width, _array in row[2]}, row[1]

def _u(b, at, width):
    return int.from_bytes(b[at:at + width], "little")

def _field_value(b, op_at, fields, field):
    if field is None or field not in fields: return None
    off, width = fields[field]
    return _u(b, op_at + off, width)

def _walk_offsets(b, base, script, strap):
    """Yield (offset, opcode, length) using walk()'s sole framing authority."""
    at, end = base + script["rel"], base + script["rel"] + script["bytes"]
    while at < end:
        n, why = length(b, at, strap)
        if n is None or at + n > end: break
        yield at, b[at], n
        at += n

def settled(records, register, field=0xffffffff, conditional=False):
    """The bits `field` of a register after the init scripts, or None if the scripts do not settle them.

    Plain, masked and add writes count, all from one script. A write under a condition makes the answer None; with
    conditional=True such writes are left out, which gives the value for the case that no condition holds."""
    value, known, script = 0, 0, None
    for r in records:
        if r["register"] != register or r["role"].startswith("read"):
            continue
        if r["conditional"] or any(step["conditions"] for path in r["call_path_conditions"] for step in path):
            if conditional:
                continue
            return None
        if script not in (None, (r["kind"], r["index"])) or not isinstance(r["data"], int):
            return None
        script, data, mask = (r["kind"], r["index"]), r["data"], r["mask"]
        if r["role"] in ("write", "sequence write"):
            value, known = data, 0xffffffff
        elif r["role"] == "masked write" and mask is not None:
            value, known = value & mask | data, known & mask | ~mask & 0xffffffff
        elif r["role"] == "add" and mask is not None and known == 0xffffffff:
            value = value & mask | value + data & ~mask & 0xffffffff
        else:
            return None
    return value & field if known & field == field else None

def registers(path):
    """Return static privileged register operands named by the framed init scripts."""
    return {"image": os.path.abspath(path), **registers_in(*_read_image(path)), "boot_interpreter": boot_interpreter(path)}

def registers_in(b, base, exp, bd, image_end):
    sec = scripts(b, base, exp, bd)
    strap = sec.get("strap_data_count")
    records, mismatches, other_operands, condition_refs, call_edges = [], [], 0, [], []
    for kind in ("main_scripts", "called_scripts"):
        for index, script in enumerate(sec.get(kind, [])):
            conditional = False
            active_conditions = []
            pending_not = False
            for at, op, n in _walk_offsets(b, base, script, strap):
                if op in OTHER_OPERAND_OPS: other_operands += 1
                if op in CONDITION_TABLE_OPS:
                    fields, _fixed = _layout(op)
                    cid = _field_value(b, at, fields, CONDITION_TABLE_OPS[op])
                    if cid is not None and cid != 0xff:
                        condition_refs.append({"kind": "main" if kind == "main_scripts" else "called",
                                               "index": index, "file_offset": at, "opcode": op,
                                               "condition_id": cid, "negated": pending_not, "conditional": conditional})
                        active_conditions.append({"condition_id": cid, "negated": pending_not})
                        pending_not = False
                if op == 0x3a and n == 3 and b[at + 1] in BOOT_CONDITIONS:
                    active_conditions.append({"condition_id": None, "generic_id": b[at + 1], "test": BOOT_CONDITIONS[b[at + 1]],
                                              "negated": pending_not})
                    pending_not = False
                if op in CALLS:
                    target_arg = u16(b, at + 1) if CALLS[op] == "direct" else b[at + 1]
                    target_rel = (target_arg if CALLS[op] == "direct" else
                                  (u16(b, base + resolve(sec.get("pointers", {}).get("script_table_ptr", 0), exp) + 2 * target_arg)
                                   if target_arg < len(sec.get("main_scripts", [])) else 0))
                    if target_rel:
                        call_edges.append({"source_rel": script["rel"], "target_rel": resolve(target_rel, exp),
                                           "conditions": list(active_conditions), "opcode": "0x%02x" % op,
                                           "file_offset": at})
                if op == 0x38:
                    if active_conditions: active_conditions[-1]["negated"] = not active_conditions[-1]["negated"]
                    else: pending_not = not pending_not
                plans = OPERANDS.get(op, ())
                fields, xml_fixed = _layout(op)
                stock_fixed = FIELDS[op][-1][0] + FIELDS[op][-1][1] if op in FIELDS else None
                mismatch = xml_fixed is not None and stock_fixed is not None and xml_fixed != stock_fixed
                if mismatch:
                    mismatches.append({"kind": "main" if kind == "main_scripts" else "called",
                                       "index": index, "offset": at - base, "file_offset": at,
                                       "opcode": "0x%02x" % op,
                                       "name": name(op), "devinit_fixed": xml_fixed, "stock_fixed": stock_fixed})
                elif plans:
                    if xml_fixed is None:
                        continue
                    elif op == 0xaf:
                        # Stock frames count dword addresses followed by `reiterate`
                        # count-wide data groups; the extra formula includes the address block.
                        count = _field_value(b, at, fields, "count") or 0
                        reiterate = _field_value(b, at, fields, "reiterate") or 0
                        addr_off, addr_width = fields["addr"]
                        data_off = addr_off + count * addr_width
                        if addr_width != 4: continue
                        for i in range(count):
                            if at + addr_off + (i + 1) * addr_width > at + n: break
                            address = _u(b, at + addr_off + i * addr_width, addr_width)
                            values = [_u(b, at + data_off + (group * count + i) * 4, 4)
                                      for group in range(reiterate)
                                      if at + data_off + (group * count + i + 1) * 4 <= at + n]
                            records.append({"kind": "main" if kind == "main_scripts" else "called",
                                            "index": index, "offset": at - base, "file_offset": at,
                                            "opcode": "0x%02x" % op, "name": name(op), "role": "write",
                                            "register": address, "mask": None, "data": values,
                                            "conditional": conditional,
                                            "in_script_conditions": list(active_conditions)})
                    else:
                        count = _field_value(b, at, fields, "count") or 0
                        stride = _field_value(b, at, fields, "stride")
                        for field, role, mask_field, data_field in plans:
                            addr = _field_value(b, at, fields, field)
                            if addr is None: continue
                            repeat = count if op in (0x58, 0x8f, 0x91, 0x31, 0x32, 0x59, 0xa1, 0xa2) and data_field else 1
                            for i in range(repeat):
                                a = addr + (i * (stride if stride is not None else 4) if op == 0x8f else i * 4 if op == 0x58 else 0)
                                mask = _field_value(b, at, fields, mask_field)
                                data = None
                                if data_field:
                                    data_off, data_width = fields[data_field]
                                    if op in (0x58, 0x91, 0x31, 0x32, 0x59, 0xa1, 0xa2): data_off += i * data_width
                                    if op == 0x8f:
                                        # One data word per strap and register; retain every strap value.
                                        data = [_u(b, at + data_off + (i * (strap or 0) + s) * 4, 4)
                                                for s in range(strap or 0)
                                                if at + data_off + (i * (strap or 0) + s + 1) * 4 <= at + n]
                                    elif at + data_off + data_width <= at + n:
                                        data = _u(b, at + data_off, data_width)
                                extra = {}
                                if op == 0x90 and field == "destaddr":
                                    role = "copy"; extra = {"source_register": _field_value(b, at, fields, "addr")}
                                if op == 0x96 and field == "destaddr":
                                    role = "copy"
                                    extra = {"source_register": _field_value(b, at, fields, "addr"),
                                             "source_shift": _field_value(b, at, fields, "shift"),
                                             "source_mask": _field_value(b, at, fields, "andmask"),
                                             "destination_shift": _field_value(b, at, fields, "destshift"),
                                             "destination_mask": _field_value(b, at, fields, "destandmask")}
                                if role == "masked write" and op == 0x47:
                                    mask, data = (~(data or 0)) & 0xffffffff, 0
                                elif role == "masked write" and op == 0x48:
                                    mask, data = (~(data or 0)) & 0xffffffff, data
                                row = {"kind": "main" if kind == "main_scripts" else "called",
                                                "index": index, "offset": at - base, "file_offset": at,
                                                "opcode": "0x%02x" % op,
                                                "name": name(op), "role": role, "register": a,
                                                "mask": mask, "data": data, "conditional": conditional,
                                                "in_script_conditions": list(active_conditions), **extra}
                                if role == "strap-indexed write":
                                    row["role"] = "strap-selected write"
                                    row["strap_dependent"] = True
                                    if isinstance(data, list):
                                        row["strap_values"] = [{"strap_index": s, "value": v} for s, v in enumerate(data)]
                                records.append(row)
                if op in CONDITION_OPS: conditional = True
                elif op == 0x72:
                    conditional = False
                    active_conditions = []
    # BIT 'I' word 3 is the image-relative condition-table pointer. NVIDIA's
    # stock interpreter helper _nv037447rm (R580 Ghidra 0x063d6040), called by
    # _nv013060rm (0x063d64c0) for 0x56/0x75/0xb1, indexes 12-byte {reg,mask,value}
    # rows and reads the privileged register. The highest referenced id bounds
    # the contiguous table, matching nvbios's max-condition walk.
    condition_table_status = "absent"
    condition_rows = {}
    condition_ptr = sec.get("pointers", {}).get("condition_table_ptr")
    if condition_ptr:
        if condition_refs:
            max_id = max(ref["condition_id"] for ref in condition_refs)
            table_rel = resolve(condition_ptr, exp)
            table_at = base + table_rel
            condition_table_status = "decoded"
            for cid in range(max_id + 1):
                row_at = table_at + cid * 12
                if table_at < base or row_at + 12 > image_end:
                    condition_table_status = "truncated"
                    break
                condition_rows[cid] = (_u(b, row_at, 4), _u(b, row_at + 4, 4), _u(b, row_at + 8, 4), row_at)
            for cid, (register, mask, data, row_at) in condition_rows.items():
                records.append({"kind": "condition_table", "index": cid, "offset": row_at - base,
                                "file_offset": row_at, "opcode": None, "name": "CONDITION_TABLE",
                                "role": "read for condition", "register": register, "mask": mask,
                                "data": data, "condition_id": cid, "conditional": False,
                                **({"suspect_register": True} if register >= 0x1000000 else {})})
            for ref in condition_refs:
                row = condition_rows.get(ref["condition_id"])
                if row is None: continue
                register, mask, data, _row_at = row
                records.append({"kind": ref["kind"], "index": ref["index"],
                                "offset": ref["file_offset"] - base, "file_offset": ref["file_offset"],
                                "opcode": "0x%02x" % ref["opcode"], "name": name(ref["opcode"]),
                                "role": "read for condition", "register": register, "mask": mask,
                                "data": data, "condition_id": ref["condition_id"],
                                "conditional": ref["conditional"], "negated": ref["negated"],
                                **({"suspect_register": True} if register >= 0x1000000 else {})})
        else:
            condition_table_status = "unbounded_without_references"
    edges_by_rel = collections.defaultdict(list)
    for e in call_edges: edges_by_rel[e["source_rel"]].append(e)
    def condition_info(c):
        row = condition_rows.get(c["condition_id"])
        out = dict(c)
        if row: out.update(register=row[0], mask=row[1], value=row[2], evidence_layer="static firmware evidence")
        return out
    call_paths = collections.defaultdict(list)
    todo = collections.deque((s["rel"], []) for s in sec.get("main_scripts", []))
    visited_paths = set()
    while todo:
        rel, call_path = todo.popleft()
        key = (rel, tuple((step["opcode"], step["offset"],
                           tuple((c["condition_id"], c.get("generic_id"), c["negated"]) for c in step["conditions"]))
                          for step in call_path))
        if key in visited_paths: continue
        visited_paths.add(key)
        call_paths[rel].append(call_path)
        for edge in edges_by_rel.get(rel, []):
            step = {"opcode": edge["opcode"], "name": name(int(edge["opcode"], 16)),
                    "offset": edge["file_offset"] - base,
                    "conditions": [condition_info(c) for c in edge["conditions"]]}
            todo.append((edge["target_rel"], call_path + [step]))
    for row in records: row["evidence_layer"] = "static firmware evidence"
    for row in records:
        if row.get("kind") in ("main", "called"):
            script = sec.get("main_scripts" if row["kind"] == "main" else "called_scripts", [])[row["index"]]
            row["call_path_conditions"] = call_paths.get(script["rel"], [[]]) if row["kind"] == "called" else [[]]
    by_block = collections.Counter("0x%06x" % (r["register"] & ~0xfff) for r in records if r.get("register") is not None)
    roles = collections.Counter(r["role"] for r in records)
    write_records = [r for r in records if "write" in r["role"] or r["role"] == "copy"]
    read_records = [r for r in records if r["role"] in ("read", "read for condition")]
    distinct = lambda rows: len({r["register"] for r in rows if r.get("register") is not None})
    by_block_for = lambda rows: dict(sorted(collections.Counter("0x%06x" % (r["register"] & ~0xfff)
                                             for r in rows if r.get("register") is not None).items()))
    distinct_blocks_for = lambda rows: {b: len({r["register"] for r in rows if r.get("register") is not None
                                                 and "0x%06x" % (r["register"] & ~0xfff) == b})
                                        for b in by_block_for(rows)}
    summary = {"writes": len(write_records),
               "distinct_registers": len({r["register"] for r in records}),
               "by_block": dict(sorted(by_block.items())), "distinct_by_block": distinct_blocks_for(records),
               "write_only": {"records": len(write_records), "distinct_registers": distinct(write_records),
                              "by_block": by_block_for(write_records), "distinct_by_block": distinct_blocks_for(write_records)},
               "read_only": {"records": len(read_records), "distinct_registers": distinct(read_records),
                             "by_block": by_block_for(read_records), "distinct_by_block": distinct_blocks_for(read_records)},
               "layout_mismatch": mismatches,
               "other_operands": other_operands, "condition_table_status": condition_table_status,
               "condition_table_bound": ({"first_id": 0, "last_id": max(condition_rows), "rows": len(condition_rows),
                                          "bytes": len(condition_rows) * 12, "upper_bound_file_offset":
                                          (table_at + len(condition_rows) * 12) if condition_ptr and condition_refs else None}
                                         if condition_rows else None),
               "by_role": dict(sorted(roles.items()))}
    per_script = [{**{k: script.get(k) for k in ("kind", "rel", "complete", "end", "stop_opcode", "stop_offset")},
                   "index": i} for part in ("main_scripts", "called_scripts")
                  for i, script in enumerate(sec.get(part, []))]
    no_token = sec.get("evidence_status") == "not_available"
    return {"records": records, "scripts": per_script,
            "complete": bool(per_script) and all(s["complete"] for s in per_script) and not no_token,
            "evidence_status": "not_available" if no_token else ("found" if per_script else "not_found"),
            "evidence_layers": {"records": "static firmware evidence; never executed"},
            "summary": summary}

def _initregs_cli(path, tsv=False):
    import json
    out = registers(path)
    if not tsv:
        json.dump(out, sys.stdout, indent=1); print(); return 0
    cols = ("kind", "index", "offset", "file_offset", "opcode", "name", "role", "register", "mask", "data",
            "condition_id", "conditional")
    print("\t".join(cols))
    for row in out["records"]:
        vals = [row.get(k) for k in cols]
        print("\t".join("" if v is None else ("0x%x" % v if isinstance(v, int) and k in
                        ("offset", "file_offset", "register", "mask", "data") else str(v))
                        for k, v in zip(cols, vals)))
    return 0

def main(argv=None):
    import json
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "initregs":
        import argparse
        parser = argparse.ArgumentParser(prog="python3 -m vbioslab initregs")
        parser.add_argument("file")
        parser.add_argument("--tsv", action="store_true")
        args = parser.parse_args(argv[1:])
        return _initregs_cli(args.file, args.tsv)
    if len(argv) not in (1, 2):
        print(__doc__); return 2
    secs = [load(p) for p in argv]
    strip = lambda s: {k: ([{x: y for x, y in m.items() if x != "ops"} for m in v] if k in ("main_scripts", "called_scripts")
                           else v) for k, v in s.items()}
    out = {"A": strip(secs[0])}
    if len(secs) == 2:
        out["B"] = strip(secs[1])
        out["comparison"] = compare(secs[0], secs[1])
    json.dump(out, sys.stdout, indent=1)
    print()
    return 0

if __name__ == "__main__":
    sys.exit(main())
