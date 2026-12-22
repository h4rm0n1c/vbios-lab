"""DMEM overlay placement, operand-level DMEM references, and dispatch-table
recovery for Falcon LS (PMU/SEC2) images.

Static analysis only. No hardware, no execution.
Evidence labels:
  [D] bytes and decoded instructions / envydis listing
  [I] function boundaries inferred from nearest preceding call target
Limits:
  linear taint (no CFG/phi), reset on ret/iret/exit/mpopret/mpopaddret, and
  $r9-$r15 dropped at calls;
  misses refs through memory load / multi-level pointer / untracked arithmetic;
  does not follow through calls. "No refs found" is not negative evidence.
"""
from __future__ import annotations

import re
import struct
from collections import defaultdict
from typing import Any

try:
    from . import firmware
except ImportError:
    import firmware  # type: ignore

DISASM_BASE = 0x100
CALLS = ('lcall', 'call')
RETURNS = ('ret', 'iret', 'exit', 'mpopret', 'mpopaddret')
# $r0-$r8 are what mpush/mpopret save; a call may change the rest.
CALL_CLOBBERED = tuple(f'r{n}' for n in range(9, 16))
# mnemonics whose first operand is not a written register
NO_REG_WRITE = ('st', 'cmp', 'cmpu', 'cmps', 'btst', 'bra', 'lbra', 'mpush', 'push', 'iowr', 'iowrs')


def reg_name(tok: str) -> str | None:
    tok = tok.strip().rstrip(',').lstrip('(').rstrip(')')
    if tok == '$sp':
        return 'sp'
    m = re.match(r'^\$r(\d+)$', tok)
    if m:
        return 'r' + m.group(1)
    if tok.startswith('$'):
        return tok[1:]
    return None


def parse_imm(tok: str) -> int | None:
    tok = tok.strip().rstrip(',').lstrip('(').rstrip(')')
    if tok.startswith('0x') or tok.startswith('-0x'):
        return int(tok, 16)
    if re.match(r'^-?\d+$', tok):
        return int(tok, 10)
    return None


def parse_mem(opstr: str) -> dict[str, Any] | None:
    m = re.search(r'([DI])\[([^\]]+)\]', opstr)
    if not m:
        return None
    space = m.group(1)
    inner = m.group(2).strip()
    m2 = re.match(r'^(\$\S+?)\s*\+\s*(\$\S+?)\*([0-9x]+)$', inner)
    if m2:
        return {'space': space, 'base': reg_name(m2.group(1)), 'index': reg_name(m2.group(2)),
                'scale': parse_imm(m2.group(3)), 'disp': 0}
    m2 = re.match(r'^(\$[a-z0-9]+)\s*\+\s*(\$[a-z0-9]+)$', inner)
    if m2:
        return {'space': space, 'base': reg_name(m2.group(1)), 'index': reg_name(m2.group(2)),
                'scale': 1, 'disp': 0}
    m2 = re.match(r'^(\$\S+?)\s*\+\s*(-?0x[0-9a-fA-F]+|-?\d+)$', inner)
    if m2:
        return {'space': space, 'base': reg_name(m2.group(1)), 'index': None, 'scale': None,
                'disp': parse_imm(m2.group(2))}
    m2 = re.match(r'^(\$\S+?)\s*-\s*(0x[0-9a-fA-F]+|\d+)$', inner)
    if m2:
        d = parse_imm(m2.group(2))
        return {'space': space, 'base': reg_name(m2.group(1)), 'index': None, 'scale': None,
                'disp': -d if d is not None else None}
    m2 = re.match(r'^(\$\S+)$', inner)
    if m2:
        return {'space': space, 'base': reg_name(m2.group(1)), 'index': None, 'scale': None, 'disp': 0}
    return {'space': space, 'base': None, 'index': None, 'scale': None, 'disp': None, 'raw': inner}


def parse_operands(opstr: str) -> list[str]:
    out: list[str] = []
    cur = ''
    depth = 0
    for ch in opstr:
        if ch == '[':
            depth += 1
        if ch == ']':
            depth -= 1
        if ch in (',', ' ') and depth == 0:
            if cur.strip():
                out.append(cur.strip())
            cur = ''
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


# --- placement ---

def placement(image_bytes: bytes, layout: dict[str, Any]) -> dict[str, Any]:
    """Find DMEM overlay placement table. Returns a structured result.

    Refusal cases (never coerced): no nb_dmem_overlays; no candidate; non-unique
    candidate; non-monotonic table (reported as such).
    """
    f = layout['fields']
    res_off = f['app_resident_data_offset']
    res_size = f['app_resident_data_size']
    app_start = f['app_start_offset']
    app_size = f['app_size']
    flat_end = app_size - res_off
    dmem_image_off = app_start + res_off
    nb = layout.get('nb_dmem_overlays')
    base = {
        'evidence': 'D',
        'format': layout.get('format'),
        'version': layout.get('version'),
        'nb_dmem_overlays': nb,
        'app_start': app_start,
        'app_size': app_size,
        'res_data_off': res_off,
        'res_data_size': res_size,
        'dmem_image_off': dmem_image_off,
        'flat_end': flat_end,
    }
    if nb is None or nb <= 0:
        return {**base, 'status': 'refused', 'reason': 'no nb_dmem_overlays in descriptor'}
    if dmem_image_off + res_size > len(image_bytes) or app_start + app_size > len(image_bytes):
        return {**base, 'status': 'refused', 'reason': 'image truncated: shorter than the descriptor says'}
    if nb * 4 > res_size:
        return {**base, 'status': 'refused', 'reason': 'resident DMEM is too small to hold the table'}
    dmem_res = image_bytes[dmem_image_off:dmem_image_off + res_size]
    cands: list[dict[str, Any]] = []
    for off in range(0, max(0, len(dmem_res) - nb * 4) + 1, 4):
        vals = list(struct.unpack_from('<' + 'I' * nb, dmem_res, off))
        if vals[0] != res_size:
            continue
        mono = all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1))
        inrange = all(0 <= v <= 0x20000 for v in vals)
        last_le_flat = vals[-1] <= flat_end
        u16s = None
        u16_off = off + nb * 4
        if u16_off + nb * 2 <= len(dmem_res):
            u16s = list(struct.unpack_from('<' + 'H' * nb, dmem_res, u16_off))
        cands.append({'dmem_off': off, 'vals': vals, 'mono': mono, 'inrange': inrange,
                      'last_le_flat_end': last_le_flat, 'u16_after': u16s})
    if not cands:
        return {**base, 'status': 'refused', 'reason': 'no placement candidate (no run with first==res_data_size and count==nb_dmem)'}
    good = [c for c in cands if c['mono'] and c['inrange'] and c['last_le_flat_end']]
    if len(cands) == 1:
        chosen = cands[0]
    elif len(good) == 1:
        chosen = good[0]
    else:
        return {**base, 'status': 'refused', 'reason': f'non-unique candidate set ({len(cands)} candidates, {len(good)} monotonic+inrange)',
                'candidates': [{'dmem_off': c['dmem_off'], 'mono': c['mono'], 'inrange': c['inrange'], 'last': c['vals'][-1]} for c in cands[:10]]}
    if not chosen['mono']:
        return {**base, 'status': 'refused', 'reason': 'non-monotonic placement table (reported, never coerced)',
                'table': _table_result(chosen, flat_end)}
    if not (chosen['inrange'] and chosen['last_le_flat_end']):
        return {**base, 'status': 'refused', 'reason': 'placement table out of range (past flat DMEM end)',
                'table': _table_result(chosen, flat_end)}
    regions = []
    for i, v in enumerate(chosen['vals']):
        end = chosen['vals'][i + 1] if i + 1 < len(chosen['vals']) else flat_end
        regions.append({'overlay': i, 'dmem_start': v, 'dmem_end': end, 'size': end - v})
    return {**base, 'status': 'ok', 'table': _table_result(chosen, flat_end), 'regions': regions,
            'candidate_count': len(cands),
            'limits': 'contiguity inferred from monotonic partition [D bytes, I meaning]'}


def _table_result(chosen: dict[str, Any], flat_end: int) -> dict[str, Any]:
    out = {
        'dmem_off': chosen['dmem_off'],
        'count': len(chosen['vals']),
        'mono': chosen['mono'],
        'inrange': chosen['inrange'],
        'last_le_flat_end': chosen['last_le_flat_end'],
        'first': chosen['vals'][0],
        'last': chosen['vals'][-1],
        'flat_end': flat_end,
        'vals': list(chosen['vals']),
    }
    if chosen.get('u16_after') is not None:
        out['u16_extents'] = list(chosen['u16_after'])
    return out


# --- disassembly / def-use ---

def parse_disassembly(text: str, addr_adjust: int = 0, base: int = DISASM_BASE) -> list[dict[str, Any]]:
    """Parse envydis -n listing text into instruction dicts.

    addr_adjust is added to each disasm address to produce IMEM; base is the
    envydis -b value, so payload = disasm_addr - base. For -b 0x100 over an
    image with app_start_offset 0x100 (GP104/GV100 PMU), addr_adjust = -0x200.
    SEC2 images have app_start_offset 0x200, so there it is -0x300.
    """
    insns: list[dict[str, Any]] = []
    for row in firmware._parse_falcon_listing(text):
        parts = row['asm'].split(None, 1)
        if not parts:
            continue
        opstr = parts[1] if len(parts) > 1 else ''
        size = None
        m = re.match(r'^(b8|b16|b32|s8|s16|u8|u16)\s+(.*)$', opstr)
        if m:
            size, opstr = m.group(1), m.group(2)
        addr = row['pc']
        insns.append({'addr': addr, 'mn': parts[0], 'size': size, 'opstr': opstr, 'disasm_addr': addr,
                      'imem': addr + addr_adjust, 'payload_off': addr - base})
    return insns


def build_function_map(insns: list[dict[str, Any]], call_targets: set[int]) -> tuple[list[int], Any]:
    starts = sorted({0} | set(call_targets))

    def find_func(addr: int) -> int:
        lo, hi = 0, len(starts) - 1
        ans = starts[0]
        while lo <= hi:
            mid = (lo + hi) // 2
            if starts[mid] <= addr:
                ans = starts[mid]
                lo = mid + 1
            else:
                hi = mid - 1
        return ans

    return starts, find_func


def _taint_step(insn: dict[str, Any], taint: dict[str, set[tuple[int, int]]], shl_amount: dict[str, int]) -> list[dict[str, Any]]:
    ops = parse_operands(insn['opstr'])
    mn = insn['mn']
    refs: list[dict[str, Any]] = []
    if mn in ('ld', 'st'):
        mem = parse_mem(insn['opstr'])
        if mem and mem.get('space') == 'D' and mem.get('base'):
            base, index = mem['base'], mem.get('index')
            if not taint.get(base) and mem.get('scale') == 1:
                base, index = index, base  # reg+reg: the constant may be in either
            for (const, src_addr) in taint.get(base, set()):
                refs.append({
                    'imem': insn['imem'], 'disasm_addr': insn['disasm_addr'], 'payload_off': insn['payload_off'],
                    'kind': 'read' if mn == 'ld' else 'write', 'width': insn.get('size'),
                    'dmem_base_const': const, 'const_load_imem': src_addr,
                    'base_reg': base, 'disp': mem.get('disp'), 'index_reg': index,
                    'scale': mem.get('scale'), 'shl_hint': shl_amount.get(base),
                })

    def kill(r: str) -> None:
        taint[r] = set()
        shl_amount.pop(r, None)

    if mn in ('mov', 'clear') and insn.get('size') in ('b8', 'b16'):
        dst = reg_name(ops[0]) if ops else None  # partial write: value no longer known
        if dst:
            kill(dst)
    elif mn == 'mov' and len(ops) == 2:
        dst = reg_name(ops[0]); src = reg_name(ops[1]); imm = parse_imm(ops[1])
        if dst:
            if imm is not None:
                taint[dst] = {(imm, insn['imem'])}; shl_amount.pop(dst, None)
            elif src:
                taint[dst] = set(taint.get(src, set()))
                if src in shl_amount:
                    shl_amount[dst] = shl_amount[src]
                else:
                    shl_amount.pop(dst, None)
            else:
                kill(dst)
    elif mn == 'sethi' and len(ops) == 2:
        dst = reg_name(ops[0]); imm = parse_imm(ops[1])
        if dst:
            if imm is not None and taint.get(dst):
                # sethi replaces the high half only; envydis prints it already shifted
                taint[dst] = {((v & 0xffff) | (imm & 0xffff0000), insn['imem']) for v, _ in taint[dst]}
                shl_amount.pop(dst, None)
            else:
                kill(dst)
    elif mn == 'clear' and len(ops) >= 1:
        dst = reg_name(ops[0])
        if dst:
            taint[dst] = {(0, insn['imem'])}; shl_amount.pop(dst, None)
    elif mn == 'add' and len(ops) == 3:
        dst = reg_name(ops[0]); s1 = reg_name(ops[1]); s2 = reg_name(ops[2])
        if dst:
            new = set()
            if s1:
                new |= set(taint.get(s1, set()))
            if s2:
                new |= set(taint.get(s2, set()))
            taint[dst] = new
            if s1 in shl_amount:
                shl_amount[dst] = shl_amount[s1]
            elif s2 in shl_amount:
                shl_amount[dst] = shl_amount[s2]
            elif dst not in (s1, s2):
                shl_amount.pop(dst, None)
    elif mn == 'add' and len(ops) == 2:
        dst = reg_name(ops[0]); imm = parse_imm(ops[1]); src = reg_name(ops[1])
        if dst:
            if imm is not None:
                pass
            elif src:
                taint.setdefault(dst, set()).update(taint.get(src, set()))
    elif mn in ('shl', 'shr', 'sar') and len(ops) == 2:
        dst = reg_name(ops[0]); imm = parse_imm(ops[1])
        if dst and imm is not None and mn == 'shl':
            kill(dst); shl_amount[dst] = imm
        elif dst:
            kill(dst)
    elif mn in ('shl', 'shr', 'sar') and len(ops) == 3:
        dst = reg_name(ops[0]); imm = parse_imm(ops[2])
        if dst:
            if mn == 'shl' and imm is not None:
                kill(dst); shl_amount[dst] = imm
            else:
                kill(dst)
    elif mn in ('and', 'or', 'xor') and len(ops) == 3:
        dst = reg_name(ops[0]); s1 = reg_name(ops[1]); s2 = reg_name(ops[2])
        if dst:
            new = set()
            if mn == 'or':
                if s1:
                    new |= set(taint.get(s1, set()))
                if s2:
                    new |= set(taint.get(s2, set()))
            taint[dst] = new
            if not new:
                shl_amount.pop(dst, None)
    elif mn in ('and', 'or', 'xor') and len(ops) == 2:
        dst = reg_name(ops[0])
        if dst and mn != 'or':
            kill(dst)
    elif mn in CALLS:
        for r in CALL_CLOBBERED:
            kill(r)
    elif mn in RETURNS:
        taint.clear(); shl_amount.clear()
    elif mn not in NO_REG_WRITE and ops and reg_name(ops[0]):
        kill(reg_name(ops[0]))
    return refs


def collect_callsites(insns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    callsites = []
    for ins in insns:
        ops = parse_operands(ins['opstr'])
        if ins['mn'] in ('lcall', 'call') and ops:
            tgt = parse_imm(ops[0])
            if tgt is not None:
                callsites.append({'imem': ins['imem'], 'disasm_addr': ins['disasm_addr'],
                                  'payload_off': ins['payload_off'], 'target': tgt, 'mn': ins['mn']})
    return callsites


def _ref_result(x: dict[str, Any]) -> dict[str, Any]:
    return {'imem': x['imem'], 'payload_off': x['payload_off'], 'kind': x['kind'], 'width': x['width'],
            'base_const': x['dmem_base_const'], 'disp': x.get('disp'), 'index': x.get('index_reg'),
            'scale': x.get('scale'), 'shl': x.get('shl_hint')}


def dmem_refs(insns: list[dict[str, Any]], regions: list[dict[str, Any]]) -> dict[str, Any]:
    """Operand-level DMEM references via linear forward taint.

    Returns refs grouped by region and a control count of DMEM-range immediates
    never used as a D[] base.
    """
    call_targets = {c['target'] for c in collect_callsites(insns)}
    starts, find_func = build_function_map(insns, call_targets)

    taint: dict[str, set[tuple[int, int]]] = {}
    shl_amount: dict[str, int] = {}
    all_refs: list[dict[str, Any]] = []
    all_const_loads: list[dict[str, Any]] = []

    for ins in insns:
        ops = parse_operands(ins['opstr'])
        mn = ins['mn']
        if mn == 'mov' and len(ops) == 2:
            imm = parse_imm(ops[1]); dst = reg_name(ops[0])
            if imm is not None and dst:
                all_const_loads.append({'imem': ins['imem'], 'payload_off': ins['payload_off'], 'reg': dst,
                                        'imm': imm, 'func_imem': find_func(ins['imem'])})
        if mn == 'sethi' and len(ops) == 2:
            imm = parse_imm(ops[1]); dst = reg_name(ops[0])
            if imm is not None and dst:
                # one constant built from two instructions: replace the low-half load
                prior = {src for _, src in taint.get(dst, set())}
                all_const_loads = [c for c in all_const_loads if not (c['reg'] == dst and c['imem'] in prior)]
                for low, _ in taint.get(dst, set()):
                    all_const_loads.append({'imem': ins['imem'], 'payload_off': ins['payload_off'], 'reg': dst,
                                            'imm': (low & 0xffff) | (imm & 0xffff0000),
                                            'func_imem': find_func(ins['imem']), 'sethi': True})
        for r in _taint_step(ins, taint, shl_amount):
            r['func_imem'] = find_func(r['imem'])
            all_refs.append(r)

    def region_for(addr: int) -> dict[str, Any] | None:
        for reg in regions:
            if reg['dmem_start'] <= addr < reg['dmem_end']:
                return reg
        return None

    # payload - IMEM is the same for every instruction of one image
    code_off = insns[0]['payload_off'] - insns[0]['imem'] if insns else 0

    by_region: dict[int, list[dict[str, Any]]] = defaultdict(list)
    outside: list[dict[str, Any]] = []
    for r in all_refs:
        reg = region_for(r['dmem_base_const'])
        rec = dict(r)
        rec['overlay'] = reg['overlay'] if reg else None
        (by_region[reg['overlay']] if reg else outside).append(rec)

    region_summary = []
    for reg in regions:
        refs_r = by_region.get(reg['overlay'], [])
        by_func: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for x in refs_r:
            by_func[x['func_imem']].append(x)
        funcs = []
        for fn in sorted(by_func):
            fr = by_func[fn]
            funcs.append({
                'func_imem': fn,
                'func_payload_off': fn + code_off,
                'ref_count': len(fr),
                'kinds': sorted(set(x['kind'] for x in fr)),
                'widths': sorted(set(str(x['width']) for x in fr)),
                'disps': sorted(set(x['disp'] for x in fr if x.get('disp') is not None))[:30],
                'shl_hints': sorted(set(x['shl_hint'] for x in fr if x.get('shl_hint') is not None)),
                'refs': [_ref_result(x) for x in fr],
            })
        region_summary.append({
            'overlay': reg['overlay'], 'start': reg['dmem_start'], 'end': reg['dmem_end'], 'size': reg['size'],
            'ref_count': len(refs_r), 'func_count': len(by_func), 'functions': funcs,
        })

    dmem_range_loads = [c for c in all_const_loads if region_for(c['imm']) is not None]
    used_load_addrs = {r['const_load_imem'] for r in all_refs}
    never_used = [c for c in dmem_range_loads if c['imem'] not in used_load_addrs]

    return {
        'evidence': 'D',
        'function_boundary_evidence': 'I (nearest preceding call target)',
        'limits': 'linear forward taint, no CFG/phi; reset on ret/exit/mpopret/mpopaddret; misses memory/indirect/multi-hop bases; no call-following',
        'insn_count': len(insns),
        'immediate_load_count': len(all_const_loads),
        'dmem_ref_count': len(all_refs),
        'regions': region_summary,
        # resident data and anything else no overlay covers
        'refs_outside_overlays': [
            {**_ref_result(x), 'func_imem': x['func_imem'], 'func_payload_off': x['func_imem'] + code_off}
            for x in outside],
        'control': {
            'total_dmem_range_immediate_loads': len(dmem_range_loads),
            'dmem_range_loads_used_as_d_base': len(dmem_range_loads) - len(never_used),
            'dmem_range_loads_never_used_as_d_base': len(never_used),
        },
    }


def dispatch_tables(image_bytes: bytes, layout: dict[str, Any], insns: list[dict[str, Any]],
                    regions: list[dict[str, Any]], *, imem_lo: int = 0x1000, imem_hi: int = 0x50000,
                    min_records: int = 3) -> dict[str, Any]:
    """Find 12-byte dispatch tables [id, handler, f2] and call sites passing them.

    Heuristic [D bytes + I shape heuristic]: record = 3*u32 little-endian,
    id <= 0x100, handler in IMEM range, f2 in IMEM range or 0.
    Call sites are lcall instructions with a DMEM-range immediate loaded in the
    preceding 12 instructions.

    Not reported: tables with fewer than min_records records or repeated ids;
    a table inside another, or directly after it, is only part of the outer one,
    so the list is never complete and a count can be too large. Operands that a
    table-taking dispatcher also receives are in unlisted_dispatcher_operands.
    """
    f = layout['fields']
    app_start = f['app_start_offset']
    dmem_image_off = app_start + f['app_resident_data_offset']
    flat_end = f['app_size'] - f['app_resident_data_offset']
    dmem_bytes = image_bytes[dmem_image_off:dmem_image_off + flat_end]

    tables = []
    n = len(dmem_bytes)
    i = 0
    while i + 12 * min_records <= n:
        recs = []
        j = i
        while j + 12 <= n:
            a, b, c = struct.unpack_from('<III', dmem_bytes, j)
            ok = (a <= 0x100) and (imem_lo <= b < imem_hi) and ((imem_lo <= c < imem_hi) or c == 0 or c <= 0x100)
            if not ok:
                break
            recs.append({'id': a, 'handler': b, 'handler_payload_off': b + app_start,
                         'f2': c, 'f2_payload_off': c + app_start if c >= imem_lo else None, 'va': j})
            j += 12
        if len(recs) >= min_records:
            handlers = [r['handler'] for r in recs]
            if len(set(handlers)) >= min_records - 1 and len({r['id'] for r in recs}) == len(recs):
                ovl = None
                for reg in regions:
                    if reg['dmem_start'] <= i < reg['dmem_end']:
                        ovl = reg['overlay']
                        break
                tables.append({
                    'dmem_va': i, 'overlay': ovl, 'count': len(recs),
                    'records': recs,
                })
                i = j
                continue
        i += 4

    # call sites with DMEM-range immediate
    table_vas = {t['dmem_va'] for t in tables}
    dmem_calls = []
    for idx, ins in enumerate(insns):
        ops = parse_operands(ins['opstr'])
        if ins['mn'] == 'lcall' and ops:
            tgt = parse_imm(ops[0])
            if tgt is None:
                continue
            written: set[str] = set()
            for j in range(idx - 1, max(0, idx - 12) - 1, -1):
                prev = insns[j]
                if prev['mn'] in CALLS or prev['mn'] in RETURNS:
                    break
                o2 = parse_operands(prev['opstr'])
                dst = reg_name(o2[0]) if o2 and prev['mn'] not in NO_REG_WRITE else None
                if not dst or dst in written:
                    continue
                if prev['mn'] == 'sethi' and len(o2) == 2 and parse_imm(o2[1]) == 0:
                    continue  # zero high half: the earlier mov gives the value
                written.add(dst)
                imm = parse_imm(o2[1]) if prev['mn'] == 'mov' and len(o2) == 2 else None
                if imm is None:
                    continue
                for reg in regions:
                    if reg['dmem_start'] <= imm < reg['dmem_end']:
                        dmem_calls.append({
                            'call_imem': ins['imem'], 'call_payload_off': ins['payload_off'],
                            'dispatcher': tgt, 'dispatcher_payload_off': tgt + app_start, 'table_dmem_va': imm, 'table_reg': dst,
                            'matches_reported_table': imm in table_vas, 'overlay': reg['overlay'],
                        })
                        break
    # dedupe
    seen = set()
    uniq = []
    for c in dmem_calls:
        k = (c['call_imem'], c['dispatcher'], c['table_dmem_va'])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(c)

    # A dispatcher that takes a reported table also takes these other DMEM operands: the scan did not list
    # them as tables (too short), or merged them into the table they point into.
    dispatchers = {c['dispatcher'] for c in uniq if c['matches_reported_table']}
    unlisted = []
    for va in sorted({c['table_dmem_va'] for c in uniq
                      if c['dispatcher'] in dispatchers and not c['matches_reported_table']}):
        host = next((t for t in tables if t['dmem_va'] < va < t['dmem_va'] + 12 * t['count']), None)
        if host:
            host.setdefault('operands_inside', []).append(va)
        unlisted.append({'dmem_va': va, 'inside_table': host['dmem_va'] if host else None,
                         'dispatchers': sorted({c['dispatcher'] for c in uniq
                                                if c['table_dmem_va'] == va and c['dispatcher'] in dispatchers})})

    return {
        'evidence': 'D (bytes) + I (shape heuristic)',
        'complete': False,
        'unlisted_dispatcher_operands': unlisted,
        'limits': ('heuristic record scan: tables are candidates, and an absent table is not evidence of absence '
                   '(short and nested tables are not listed, and adjacent tables can be joined, which overstates '
                   'count: see unlisted_dispatcher_operands and operands_inside); does not decode dispatcher internals, '
                   'including any record count the caller passes; a call is listed '
                   'because a DMEM-range immediate is loaded just before it, which does not prove it takes a table'),
        'tables': tables,
        'calls_after_dmem_immediate': uniq,
    }


def disassemble_listing(image_bytes: bytes, *, isa: str = 'fuc6', base: int = DISASM_BASE) -> str:
    """Disassemble image bytes with envydis, addresses starting at base. [D]"""
    return firmware._envydis(isa, image_bytes, base, len(image_bytes))


def analyze(image_bytes: bytes, *, layout: dict[str, Any], isa: str = 'fuc6',
            addr_adjust: int | None = None, disasm_text: str | None = None) -> dict[str, Any]:
    """Analyze one LS image: placement + DMEM refs + dispatch tables.

    layout: decoded ls_layout dict (must include fields/nb_dmem_overlays).
    addr_adjust: added to disasm addresses to get IMEM. Default: derived from
      the descriptor, IMEM = payload - app_start_offset.
    disasm_text: optional precomputed envydis -b 0x100 listing of the whole
      image; if None, envydis is run. Only instructions between
      app_start_offset and the resident data are analyzed.
    """
    plc = placement(image_bytes, layout)
    fields = layout['fields']
    app_start = fields['app_start_offset']
    if addr_adjust is None:
        addr_adjust = -(DISASM_BASE + app_start)
    result: dict[str, Any] = {
        'evidence': 'D (bytes/disassembly); I (function boundaries)',
        'address_rule': {
            'imem': 'disasm_addr + addr_adjust',
            'payload_off': 'disasm_addr - 0x100',
            'addr_adjust': addr_adjust,
        },
        'layout': {
            'format': layout.get('format'), 'version': layout.get('version'),
            'nb_imem_overlays': layout.get('nb_imem_overlays'),
            'nb_dmem_overlays': layout.get('nb_dmem_overlays'),
        },
        'placement': plc,
    }
    if plc.get('status') != 'ok':
        result['dmem_refs'] = None
        result['dispatch_tables'] = None
        return result

    regions = plc['regions']
    if disasm_text is None:
        disasm_text = disassemble_listing(image_bytes, isa=isa)
    code_end = app_start + fields['app_resident_data_offset']
    insns = [i for i in parse_disassembly(disasm_text, addr_adjust=addr_adjust)
             if app_start <= i['payload_off'] < code_end]
    result['dmem_refs'] = dmem_refs(insns, regions)
    result['dispatch_tables'] = dispatch_tables(image_bytes, layout, insns, regions)
    return result
