#!/usr/bin/env python3
"""Register references in nvdriver that a literal search misses: named constants and base + offset expressions.

    python3 -m vbioslab regrefs ADDRESS [ADDRESS...]

nvdriver code names most registers through constants (`const REG_MMU_CTRL: u64 = 0x10_0c80;`), builds some from
other constants (`const FBPA_CONFIG3: u32 = FBPA_BROADCAST + 0x29c;`) and adds offsets at the use site
(`FBPA_BROADCAST + 0x29c`). This module, at a fixed nvdriver revision:

1. reads every `const NAME: <int type> = EXPR;` in src and kernel-open and evaluates EXPR when it uses only integer
   literals, other evaluated constants, parentheses and + - * | & << >> (no function calls, no casts beyond integer
   suffixes);
2. finds the lines that use those names (word match) and the `NAME + OFFSET` expressions on them.

A reference is then a line that names the address through a constant whose value is the address, or through
`NAME + OFFSET` where NAME's value plus OFFSET is the address. A constant with the same name and different values
in different files is resolved by the definition in the same file; otherwise it is reported as ambiguous. This is
text analysis: a constant that equals an address is not proof that the code uses it as a register (sizes and masks
can collide), and computed or table-driven addresses are not found.
"""
import ast, json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import registers

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "vbios-lab", "semantic")
PATHS = ("src", "kernel-open")
DEF = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?const\s+([A-Z][A-Z0-9_]*)\s*:\s*[ui](?:8|16|32|64|128|size)\s*=\s*(.+?);")
SUFFIX = re.compile(r"\b(0[xX][0-9a-fA-F_]+|\d[\d_]*)_?(?:u|i)(?:8|16|32|64|128|size)\b")
# BASE + OFFSET where BASE is a constant or an element of a constant array (BASES[i]) and OFFSET a literal or constant.
OFFSET_USE = re.compile(r"\b([A-Z][A-Z0-9_]{2,})(\[[^\]]*\])?\s*\+\s*(0[xX][0-9a-fA-F_]+|\d[\d_]*|[A-Z][A-Z0-9_]{2,})\b")
ARRAY_DEF = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const|static)\s+([A-Z][A-Z0-9_]*)\s*:\s*\[\s*[ui](?:8|16|32|64|size)\s*;[^\]]*\]\s*=\s*\[")
ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, ast.Add, ast.Sub, ast.Mult,
           ast.BitOr, ast.BitAnd, ast.BitXor, ast.LShift, ast.RShift, ast.USub, ast.Invert)

def _git(args):
    return subprocess.run(["git", "-C", registers.NVDRIVER] + args, capture_output=True, text=True, timeout=300)

def _int(tok):
    return int(tok.replace("_", ""), 0)

def _eval(expr, env):
    """Integer value of a Rust constant expression, or None when it uses anything this module does not model."""
    text = SUFFIX.sub(lambda m: m.group(1), expr.strip())
    text = re.sub(r"\b(0[xX][0-9a-fA-F_]+|\d[\d_]*)\b", lambda m: str(_int(m.group(1))), text)
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED):
            return None
    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int): return n.value
        if isinstance(n, ast.Name):
            if n.id not in env: raise KeyError(n.id)
            return env[n.id]
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else ~v & 0xffffffffffffffff
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            op = type(n.op)
            if op in (ast.LShift, ast.RShift) and not 0 <= b < 128: raise ValueError
            return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b, ast.BitOr: a | b, ast.BitAnd: a & b,
                    ast.BitXor: a ^ b, ast.LShift: a << b if op is ast.LShift else 0,
                    ast.RShift: a >> b if op is ast.RShift else 0}[op]
        raise ValueError
    try:
        return ev(tree)
    except (KeyError, ValueError, TypeError):
        return None

def build(rev=None):
    """{"commit", "defs": {NAME: [[value, path, line]]}, "uses": {NAME: [[path, line, text]]}, "offsets": [...]}"""
    rev = rev or registers.NVDRIVER_REV
    if not registers.NVDRIVER:
        raise FileNotFoundError("nvdriver not configured (VBIOSLAB_NVDRIVER or \"nvdriver\" in %s)" % registers.CONFIG_FILE)
    commit = _git(["rev-parse", rev]).stdout.strip()
    path = os.path.join(CACHE, commit + ".json")
    if commit and os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    out = _git(["grep", "-n", "-I", "-P", r"^\s*(pub(\([^)]*\))?\s+)?const\s+[A-Z][A-Z0-9_]*\s*:\s*[ui](8|16|32|64|128|size)\s*=",
                rev, "--", *PATHS]).stdout
    raw = []
    for line in out.splitlines():
        fpath, lno, text = line[len(rev) + 1:].split(":", 2)
        m = DEF.match(text)
        if m:
            raw.append((m.group(1), m.group(2), fpath, int(lno)))
    # Evaluate in rounds: a constant defined from others resolves once they have.
    file_env, glob = {}, {}
    pending = raw
    for _ in range(8):
        left = []
        for name, expr, fpath, lno in pending:
            env = dict(glob)
            env.update(file_env.get(fpath, {}))
            v = _eval(expr, env)
            if v is None:
                left.append((name, expr, fpath, lno))
                continue
            file_env.setdefault(fpath, {})[name] = v
            glob.setdefault(name, v)
        if len(left) == len(pending):
            break
        pending = left
    defs = {}
    for fpath, names in file_env.items():
        for name, v in names.items():
            defs.setdefault(name, []).append([v, fpath])
    # Constant arrays of integers (often register bases): elements evaluated with the same rules.
    arrays = {}
    out = _git(["grep", "-n", "-I", "-P", r"^\s*(pub(\([^)]*\))?\s+)?(const|static)\s+[A-Z][A-Z0-9_]*\s*:\s*\[\s*[ui](8|16|32|64|size)\s*;",
                rev, "--", *PATHS]).stdout
    files = {}
    for line in out.splitlines():
        fpath, lno, text = line[len(rev) + 1:].split(":", 2)
        m = ARRAY_DEF.match(text)
        if not m:
            continue
        if fpath not in files:
            files[fpath] = _git(["show", "%s:%s" % (rev, fpath)]).stdout.splitlines()
        body, i = [], int(lno) - 1
        while i < len(files[fpath]) and i < int(lno) + 200:
            body.append(files[fpath][i])
            if "];" in files[fpath][i]:
                break
            i += 1
        joined = " ".join(body)
        if "=" not in joined:
            continue
        inner = joined.split("=", 1)[1].split("];")[0].strip().lstrip("[")
        inner = re.sub(r"//[^\n]*", "", inner)
        env = dict(glob)
        env.update(file_env.get(fpath, {}))
        vals = [_eval(e, env) for e in inner.split(",") if e.strip()]
        if vals and all(v is not None for v in vals):
            arrays.setdefault(m.group(1), []).append([vals, fpath])
    os.makedirs(CACHE, exist_ok=True)
    # One regex pass over every line with an upper-case identifier; names are matched in Python
    # (a -F -f word list of ~8k names is far slower in git grep).
    out = _git(["grep", "-n", "-I", "-E", "[A-Z][A-Z0-9_]{2,}", rev, "--", *PATHS]).stdout
    uses, offsets = {}, []
    word = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
    for line in out.splitlines():
        fpath, lno, text = line[len(rev) + 1:].split(":", 2)
        for name in set(word.findall(text)) & defs.keys():
            uses.setdefault(name, []).append([fpath, int(lno), text.strip()[:200]])
        for m in OFFSET_USE.finditer(text):
            base, indexed, off = m.group(1), m.group(2), m.group(3)
            if indexed and base not in arrays:
                continue
            if not indexed and base not in defs:
                continue
            if re.match(r"\d|0[xX]", off):
                offv, offname = _int(off), None
            else:
                offv, offname = None, off
                if off not in defs:
                    continue
            offsets.append([base, bool(indexed), offv, offname, fpath, int(lno), text.strip()[:200]])
    index = {"commit": commit, "rev": rev, "defs": defs, "arrays": arrays, "uses": uses, "offsets": offsets,
             "unresolved_defs": len(pending)}
    with open(path, "w") as f:
        json.dump(index, f)
    return index

def _value_in(name, fpath, defs):
    vals = defs.get(name, [])
    same = [v for v, p in vals if p == fpath]
    if same:
        return same[0], False
    distinct = {v for v, _ in vals}
    return (vals[0][0], False) if len(distinct) == 1 else (None, True)

def references(address, index=None, include_tests=False):
    """Lines that reach `address` through a constant or NAME + OFFSET, excluding plain-literal matches."""
    index = index or build()
    a = registers._addr(address)
    defs, hits, ambiguous = index["defs"], [], []
    for name, vals in defs.items():
        if not any(v == a for v, _ in vals):
            continue
        for fpath, lno, text in index["uses"].get(name, []):
            if not include_tests and ("_tests" in fpath or "/tests/" in fpath):
                continue
            v, amb = _value_in(name, fpath, defs)
            if amb:
                ambiguous.append({"path": fpath, "line": lno, "via": name, "values": sorted({x for x, _ in vals})})
            elif v == a:
                hits.append({"path": fpath, "line": lno, "via": "%s (= 0x%x)" % (name, a), "text": text})
    for name, indexed, offv, offname, fpath, lno, text in index["offsets"]:
        if not include_tests and ("_tests" in fpath or "/tests/" in fpath):
            continue
        if offname is not None:
            offv, amb = _value_in(offname, fpath, defs)
            if amb or offv is None:
                continue
        offtxt = "%s (0x%x)" % (offname, offv) if offname else "0x%x" % offv
        if indexed:
            arrs = index.get("arrays", {}).get(name, [])
            same = [vals for vals, p in arrs if p == fpath] or [vals for vals, _ in arrs]
            for vals in same[:1]:
                for k, v in enumerate(vals):
                    if v + offv == a:
                        hits.append({"path": fpath, "line": lno, "via": "%s[%d] + %s (%s[%d] = 0x%x)" % (name, k, offtxt, name, k, v),
                                     "text": text})
            continue
        v, amb = _value_in(name, fpath, defs)
        if v is not None and not amb and v + offv == a:
            hits.append({"path": fpath, "line": lno, "via": "%s + %s (%s = 0x%x)" % (name, offtxt, name, v), "text": text})
    seen, uniq = set(), []
    for h in hits:
        k = (h["path"], h["line"], h["via"])
        if k not in seen:
            seen.add(k)
            uniq.append(h)
    return {"commit": index["commit"], "address": "0x%x" % a, "count": len(uniq), "references": uniq,
            "ambiguous": ambiguous,
            "note": "constant or NAME + OFFSET equal to the address; text analysis, not proof of register use"}

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__)
        return 2
    idx = build()
    print(json.dumps([references(a, idx) for a in argv], indent=1))
    return 0

if __name__ == "__main__":
    sys.exit(main())
