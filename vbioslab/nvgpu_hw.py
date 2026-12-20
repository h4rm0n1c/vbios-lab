"""Index NVIDIA's public nvgpu hardware headers configured outside this checkout."""
import ast
import json
import os
from pathlib import Path
import re
from functools import lru_cache

import registers

_MACRO = re.compile(r"^\s*#\s*define\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(.*?)\s*$")
_NUM = re.compile(r"(?<![A-Za-z0-9_])(?:0[xX][0-9a-fA-F]+|0[bB][01]+|[0-9]+)[uUlL]*")
_RUST_CONST = re.compile(r"\bconst\s+(?P<name>[A-Za-z_]\w*)\s*(?::\s*[^=]+)?=\s*(?P<value>0[xX][\da-fA-F_]+|\d[\d_]*)\s*;")
_C_DEFINE = re.compile(r"^\s*#\s*define\s+(?P<name>[A-Za-z_]\w*)\s+(?P<value>0[xX][\da-fA-F_]+|\d[\d_]*)", re.M)

def configured_root():
    value = os.environ.get("VBIOSLAB_NVGPU_HW") or registers._CFG.get("nvgpu_hw")
    return Path(os.path.expanduser(value)) if value else None

def _eval(expr):
    text = expr.strip().rstrip("uUlL")
    try:
        tree = ast.parse(text, mode="eval")
        def visit(node):
            if isinstance(node, ast.Expression): return visit(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, int): return node.value
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Invert)):
                v = visit(node.operand)
                return v if isinstance(node.op, ast.UAdd) else (-v if isinstance(node.op, ast.USub) else ~v)
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.LShift, ast.RShift, ast.BitOr, ast.BitAnd, ast.BitXor)):
                a, b = visit(node.left), visit(node.right)
                return {ast.Add: lambda: a+b, ast.Sub: lambda: a-b, ast.Mult: lambda: a*b,
                        ast.LShift: lambda: a<<b, ast.RShift: lambda: a>>b, ast.BitOr: lambda: a|b,
                        ast.BitAnd: lambda: a&b, ast.BitXor: lambda: a^b}[type(node.op)]()
            raise ValueError
        return visit(tree), None
    except Exception:
        return None, text

def _unit(header):
    name = Path(header).name
    stem = name[3:-2] if name.startswith("hw_") and name.endswith(".h") else name
    chip = Path(header).parent.name
    return stem[:-(len(chip)+1)] if stem.endswith("_"+chip) else "unknown"

@lru_cache(maxsize=4)
def _index(root_str, stamp):
    root = Path(root_str)
    rows = []
    if not root.is_dir():
        return rows
    for path in sorted(root.rglob("hw_*.h")):
        try: lines = path.read_text(errors="replace").splitlines()
        except OSError: continue
        rel = str(path.relative_to(root))
        chip = path.parent.name
        unit = _unit(path)
        logical=[]
        pending=""
        start=1
        for lineno,line in enumerate(lines,1):
            if not pending: start=lineno
            if line.rstrip().endswith("\\"):
                pending += line.rstrip()[:-1]+" "
                continue
            logical.append((start,pending+line))
            pending=""
        if pending: logical.append((start,pending))
        for lineno, line in logical:
            m = _MACRO.match(line)
            if not m: continue
            name, args, body = m.groups()
            suffix = re.search(r"_([rfmsv])$", name)
            if not suffix: continue
            kind = {"r":"register", "f":"field", "m":"field", "s":"field", "v":"value"}[suffix.group(1)]
            body = re.sub(r"/\*.*?\*/\s*$|//.*$", "", body).strip()
            if not body.startswith("(") or not body.endswith(")"): continue
            expression = body[1:-1].strip()
            value, uneval = _eval(expression)
            rows.append({"chip":chip, "unit":unit, "name":name, "kind":kind,
                         "macro":suffix.group(1), "value":value, "expression":uneval,
                         "header":rel, "line":lineno})
    return rows

def records():
    root = configured_root()
    if root is None: return []
    files = list(root.rglob("hw_*.h")) if root.is_dir() else []
    stamp = sum(p.stat().st_mtime_ns for p in files if p.exists())
    return _index(str(root), stamp)

def lookup(name=None, address=None, value=None, chip=None, unit=None, limit=100):
    rows = records()
    if not rows:
        reason = "nvgpu headers not configured (set VBIOSLAB_NVGPU_HW or nvgpu_hw in %s)" % registers.CONFIG_FILE
        return {"error":reason, "count":0, "matches":[], "evidence_status":"not_available", "reason":reason}
    _check_filter(rows, "chip", chip)
    _check_filter(rows, "unit", unit)
    if name is not None:
        q = name.lower()
        hits = [r for r in rows if q in r["name"].lower()]
    elif address is not None:
        n = int(address, 0) if isinstance(address, str) else int(address)
        hits = [r for r in rows if r["kind"] == "register" and r["value"] == n]
    elif value is not None:
        n = int(value, 0) if isinstance(value, str) else int(value)
        hits = [r for r in rows if r["kind"] == "value" and r["value"] == n]
    else: raise ValueError("provide name, address, or value")
    if chip: hits = [r for r in hits if r["chip"].lower() == chip.lower()]
    if unit: hits = [r for r in hits if r["unit"].lower() == unit.lower()]
    hits.sort(key=lambda r: (r["chip"], r["unit"], r["header"], r["line"]))
    out = {"count":len(hits),"matches":hits[:max(1,int(limit))],"evidence_status":"found" if hits else "not_found"}
    if not hits:
        chips = {r["chip"] for r in rows if not chip or r["chip"].lower() == chip.lower()}
        out["scope"] = "%d chip(s) of the configured nvgpu headers (%s)%s" % (
            len(chips), configured_root(), "; unit " + unit if unit else "")
    return out

def _check_filter(rows, key, wanted):
    """An unknown chip or unit is a caller error listing valid values, not a search that found nothing."""
    if wanted and not any(r[key].lower() == wanted.lower() for r in rows):
        raise ValueError("unknown %s %r; configured nvgpu headers have: %s" % (
            key, wanted, ", ".join(sorted({r[key] for r in rows}))))

def _norm(name):
    n = name.upper().replace("NV_PGRAPH_PRI_", "").replace("NV_PGRAPH_", "")
    n = n.removeprefix("NV_")
    n = re.sub(r"^(?:GR_)?FECS_METHOD_", "fecs_method_", n)
    n = n.lower()
    n = re.sub(r"_(?:v|f|m|s|r)$", "", n)
    return n.replace("_", "")

def _source_chip(path, available):
    text=path.lower()
    return next((chip for chip in sorted(available,key=len,reverse=True) if re.search(r"(?<![a-z0-9])"+re.escape(chip)+r"(?![a-z0-9])",text)),None)

def _source_name_keys(name):
    keys={_norm(name)}
    upper=name.upper()
    for prefix in ("NV_PGRAPH_PRI_", "NV_PGRAPH_"):
        if upper.startswith(prefix):
            tail=upper[len(prefix):]
            keys.update({_norm(tail),_norm("GR_"+tail)})
    return keys

def check(paths, chips=None):
    if isinstance(paths, str): paths=[paths]
    rows=records()
    if not rows: return {"error":"nvgpu headers not configured (set VBIOSLAB_NVGPU_HW or nvgpu_hw in %s)" % registers.CONFIG_FILE,
                         "findings":[],"ambiguous":[],"unknown":[]}
    for c in chips or ():
        _check_filter(rows, "chip", c)
    allowed={x.lower() for x in chips} if chips else None
    selected=[r for r in rows if allowed is None or r["chip"].lower() in allowed]
    by_chip={}
    by_chip_normalized={}
    by_chip_fecs={}
    by_register_value={}
    for row in selected:
        chip=row["chip"].lower()
        by_chip.setdefault(chip,[]).append(row)
        by_chip_normalized.setdefault((chip,_norm(row["name"])),[]).append(row)
        if row["unit"]=="gr" and row["name"].startswith("gr_fecs_method_push_adr_") and row["macro"]=="v":
            by_chip_fecs.setdefault(chip,[]).append(row)
        if row["kind"]=="register" and row["value"] is not None:
            by_register_value.setdefault(row["value"], []).append(row)
    source=[]
    for base in paths:
        p=Path(os.path.expanduser(base))
        if p.is_file(): files=[p]
        else:
            files=[]
            for directory, subdirs, names in os.walk(p):
                subdirs[:]=[d for d in subdirs if d not in {".git", "target", "build", "node_modules"} and not d.startswith(".")]
                files.extend(Path(directory)/n for n in names if Path(n).suffix in (".rs", ".c", ".h"))
        for f in files:
            try: data=f.read_text(errors="replace")
            except OSError: continue
            for regex in (_RUST_CONST, _C_DEFINE):
                for m in regex.finditer(data):
                    name=m.group("name"); raw=m.group("value")
                    line=data[:m.start()].count("\n")+1
                    source.append({"name":name,"value":int(raw.replace("_", ""),0),"file":str(f),"line":line})
    findings=[]; ambiguous=[]; unknown=[]
    all_chips={r["chip"].lower() for r in selected}
    for c in source:
        source_chip=_source_chip(c["file"],all_chips)
        scope_chips=[source_chip] if source_chip else sorted(all_chips)
        if c["name"].upper().startswith("FECS_METHOD_"):
            suffix=c["name"].upper()[len("FECS_METHOD_"):]
            aliases={"GOLDEN_IMAGE_SAVE":"wfi_golden_save"}
            if suffix.endswith("_IMAGE_SIZE"):
                suffix=suffix[:-len("_IMAGE_SIZE")]
            expected=aliases.get(suffix,suffix.lower())
            fam=[r for chip in scope_chips for r in by_chip_fecs.get(chip,[])]
            same=[r for r in fam if r["value"]==c["value"]]
            same_names={r["name"] for r in same}
            if expected not in " ".join(r["name"] for r in fam):
                ambiguous.append({"source":c,"candidates":same})
            elif same and not any(expected in n for n in same_names):
                # Same macro name occurs in several chip directories; report one stable citation per
                # semantic name rather than treating those copies as ambiguous.
                r=sorted(same,key=lambda x:(x["chip"]!="gk20a",x["chip"],x["header"]))[0]
                findings.append({"type":"name_value_conflict","source":c,"nvgpu":r})
            elif not fam: unknown.append(c)
            continue
        # Match only identifiers whose normalized spelling appears in nvgpu names.
        keys=_source_name_keys(c["name"])
        fam=[r for chip in scope_chips for key in keys for r in by_chip_normalized.get((chip,key),[])]
        exact=[r for r in fam if r["value"] == c["value"]]
        other=[r for r in fam if r["value"] is not None and r["value"] != c["value"]]
        if len({r["name"] for r in fam}) > 1 and not exact:
            ambiguous.append({"source":c,"candidates":fam[:12]})
        elif any(r["kind"]=="register" for r in fam) and not exact:
            family_names={r["name"] for r in fam if r["kind"]=="register"}
            hits=[r for r in by_register_value.get(c["value"],[]) if r["chip"].lower() in scope_chips]
            wrong=[r for r in hits if r["name"] not in family_names]
            if wrong and len({r["name"] for r in wrong})==1 and source_chip:
                findings.append({"type":"register_name_conflict","source":c,"nvgpu":wrong[0],
                                 "expected_registers":fam[:6]})
            else:
                ambiguous.append({"source":c,"candidates":(other+wrong)[:12]})
        elif other and len({r["name"] for r in other})==1 and all(r["kind"]=="value" for r in other):
            # For register macros an address may be chip-relative or include a BAR base. Only
            # numeric enum/value families are safe to compare without a source-chip binding.
            findings.append({"type":"name_value_conflict","source":c,"nvgpu":other[0]})
        elif other and any(r["kind"]=="register" for r in other):
            ambiguous.append({"source":c,"candidates":other[:12]})
        elif not fam:
            unknown.append(c)
    findings.sort(key=lambda x:(x["type"],x["source"]["file"],x["source"]["line"]))
    for rank,item in enumerate(findings,1):
        item["rank"]=rank
    return {"source_constants":len(source),"findings":findings,"ambiguous":ambiguous,
            "unknown_count":len(unknown),"unknown_sample":unknown[:100]}
