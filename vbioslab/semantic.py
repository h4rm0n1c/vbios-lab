#!/usr/bin/env python3
"""Register references in nvdriver that a literal search misses: named constants, base + offset
expressions, stride families and small helper functions.

    python3 -m vbioslab regrefs ADDRESS [ADDRESS...]

nvdriver code names most registers through constants (`const REG_MMU_CTRL: u64 = 0x10_0c80;`), builds some from
other constants (`const FBPA_CONFIG3: u32 = FBPA_BROADCAST + 0x29c;`) and adds offsets at the use site
(`FBPA_BROADCAST + 0x29c`). This module, at a fixed nvdriver revision:

1. reads every `const NAME: <int type> = EXPR;` in src and kernel-open and evaluates EXPR when it uses only integer
   literals, other evaluated constants, parentheses and + - * | & << >> (no function calls, no casts beyond integer
   suffixes);
2. finds the lines that use those names (word match) and the `NAME + OFFSET` expressions on them;
3. finds stride families `CONST + EXPR * CONST2` and `CONST + CONST2 * EXPR` (with a further optional `+ OFFSET`),
   binds local variables assigned such a family or a helper call in the same function, and indexes small helper
   functions whose body is one such expression (or `Some(expr)`, as in `fn port_reg(port, off) -> Option<u32>`).
   A family matches address A when A - BASE - OFFSET is a non-negative multiple of STRIDE; k is bounded by 64
   instances by default, narrowed by a nearby literal/evaluable `for`/range bound or literal array length (`N` in
   `ARR.len()`). Calls to a helper are labelled with the helper name.

A reference is then a line that names the address through a constant whose value is the address, through
`NAME + OFFSET` where NAME's value plus OFFSET is the address, or through a stride family (including a helper call)
with the same address. A constant with the same name and different values in different files is resolved by the
definition in the same file; otherwise it is reported as ambiguous. This is text analysis: a constant that equals an
address is not proof that the code uses it as a register (sizes and masks can collide), a stride family is not proof
of a register instance, and computed forms that need runtime values (a base read from a struct field or supplied as a
function parameter) are not found. Of the 175 GV100 stock-written rows adjudicated as code-referenced, 164 resolve
and 11 are of that runtime-base kind (6 NVDEC and 5 SEC2 falcon bases); among the other 1,753 zero-reference rows 155
newly match in the text analysis (some are false positives, e.g. output-buffer arithmetic or pushbuffer methods). See
README.
"""
import ast, bisect, json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import registers

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "vbios-lab", "semantic")
PATHS = ("src", "kernel-open")
DEF = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?const\s+([A-Z][A-Z0-9_]*)\s*:\s*[ui](?:8|16|32|64|128|size)\s*=\s*(.+?);")
SUFFIX = re.compile(r"\b(0[xX][0-9a-fA-F_]+|\d[\d_]*)_?(?:u|i)(?:8|16|32|64|128|size)\b")
# BASE + OFFSET where BASE is a constant or an element of a constant array (BASES[i]) and OFFSET a literal or constant.
OFFSET_USE = re.compile(r"\b([A-Z][A-Z0-9_]{2,})(\[[^\]]*\])?\s*\+\s*(0[xX][0-9a-fA-F_]+|\d[\d_]*|[A-Z][A-Z0-9_]{2,})\b")
ARRAY_DEF = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const|static)\s+([A-Z][A-Z0-9_]*)\s*:\s*\[\s*[ui](?:8|16|32|64|128|size)\s*;\s*([^\]]*)\]\s*=\s*\[")
ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, ast.Add, ast.Sub, ast.Mult,
           ast.BitOr, ast.BitAnd, ast.BitXor, ast.LShift, ast.RShift, ast.USub, ast.Invert)

# Stride-family tokens: base/stride are literals or upper-case constants (possibly module-qualified); the runtime
# expression is anything between the + and * that is not another top-level operator.
_LIT_TOK = r"(?:0[xX][0-9a-fA-F_]+|\d[\d_]*)(?:_?[ui](?:8|16|32|64|128|size))?"
_CONST_TOK = r"(?:[A-Za-z_]\w*::)*[A-Z][A-Z0-9_]*"
_VAL_TOK = r"(?:%s|%s)" % (_LIT_TOK, _CONST_TOK)
_OFF_TOK = r"(?:%s|[a-z_][A-Za-z0-9_]*)" % _VAL_TOK
_RUNTIME_TOK = r"(?:\([^()]+\)|[^,;{}()+\-*/<>=!&|?\n])+?"
# offset tokens may also be a bare variable (a helper offset parameter); callers reject unresolved variables.

def _val_group(tag):
    return r"(?P<%s>%s)(?![A-Za-z0-9_])" % (tag, _VAL_TOK)

_OFF_GROUP_RE = r"(?P<off>%s)(?![A-Za-z0-9_:])" % _OFF_TOK
_STRIDE_A = re.compile(r"(?<![\w:])" + _val_group("base") + r"\s*\+\s*(?P<expr>" + _RUNTIME_TOK +
                       r")\s*\*\s*" + _val_group("stride") + r"(?:\s*\+\s*" + _OFF_GROUP_RE + r")?")
_STRIDE_B = re.compile(r"(?<![\w:])" + _val_group("base") + r"\s*\+\s*" + _val_group("stride") +
                       r"\s*\*\s*(?P<expr>" + _RUNTIME_TOK + r")(?![A-Za-z0-9_])" +
                       r"(?:\s*\+\s*" + _OFF_GROUP_RE + r")?")
_LET_RE = re.compile(r"\blet\s+(?:mut\s+)?([A-Za-z_]\w*)\s*(?::[^=;]+)?=")
_BOUND_CAST = re.compile(r"\bas\s+[A-Za-z_]\w*\b")
_DEFAULT_INSTANCES = 64
_INDEX_SCHEMA = 6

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

# ---- text helpers for stride families and small returning helpers ----

def _clean_lines(lines):
    """Blank comments and string/char literal contents, preserving line length and line numbers."""
    out, in_block = [], False
    for line in lines:
        res, i, n = [], 0, len(line)
        while i < n:
            if in_block:
                j = line.find("*/", i)
                if j < 0:
                    res.append(" " * (n - i)); break
                res.append(" " * (j + 2 - i)); i = j + 2; in_block = False
                continue
            if line.startswith("//", i):
                res.append(" " * (n - i)); break
            if line.startswith("/*", i):
                res.append("  "); i += 2; in_block = True; continue
            c = line[i]
            if c == '"':
                res.append(" "); i += 1
                while i < n:
                    if line[i] == "\\" and i + 1 < n:
                        res.append("  "); i += 2; continue
                    if line[i] == '"':
                        res.append(" "); i += 1; break
                    res.append(" "); i += 1
                continue
            if c == "'":
                m = re.match(r"'(?:\\.|[^'\\])'", line[i:])
                if m:
                    res.append(" " * len(m.group(0))); i += len(m.group(0)); continue
                res.append(c); i += 1; continue
            res.append(c); i += 1
        out.append("".join(res))
    return out

def _line_starts(text):
    return [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]

def _split_top(s):
    """Split on top-level commas, respecting (), [], {} and <> (ignoring -> arrows)."""
    parts, cur, depth = [], [], 0
    i = 0
    while i < len(s):
        c = s[i]
        if c in "([{" or (c == "<" and not (i and s[i - 1] == "-")):
            depth += 1
        elif c in ")]}" or (c == ">" and not (i and s[i - 1] == "-")):
            depth = max(0, depth - 1)
        if c == "," and depth == 0:
            parts.append("".join(cur)); cur = []
        else:
            cur.append(c)
        i += 1
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts

def _parse_params(text, name_end, open_pos):
    i = name_end
    while i < open_pos and text[i].isspace(): i += 1
    if i < open_pos and text[i] == "<":
        depth = 0
        while i < open_pos:
            c = text[i]
            if c == "<" and not (i and text[i - 1] == "-"):
                depth += 1
            elif c == ">" and not (i and text[i - 1] == "-"):
                depth -= 1
            i += 1
            if depth <= 0: break
        while i < open_pos and text[i].isspace(): i += 1
    if i >= open_pos or text[i] != "(":
        return []
    depth, j = 0, i
    while j < open_pos:
        if text[j] == "(": depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0: break
        j += 1
    names = []
    for p in _split_top(text[i + 1:j]):
        m = re.match(r"^(?:mut\s+)?([A-Za-z_]\w*)\s*:", p.strip())
        if not m or m.group(1) in ("self", "Self"):
            return []
        names.append(m.group(1))
    return names

def _parse_source(clean_text):
    starts = _line_starts(clean_text)
    braces, stack = {}, []
    for i, ch in enumerate(clean_text):
        if ch == "{": stack.append(i)
        elif ch == "}" and stack: braces[stack.pop()] = i
    def line_of(pos):
        return bisect.bisect_right(starts, pos)
    funcs, loops, local_arrays = [], [], {}
    for m in re.finditer(r"\b(?:let\s+(?:mut\s+)?|const\s+|static\s+)([A-Za-z_]\w*)\s*(?::[^=\n]+)?=\s*\[", clean_text):
        lm = re.match(r"\[\s*[^\[\]\n]*;\s*([^\]\n]+)\]", clean_text[m.end() - 1:])
        if lm:
            local_arrays.setdefault(m.group(1), []).append((line_of(m.start()), lm.group(1).strip()))
    for m in re.finditer(r"\bfn\s+([A-Za-z_]\w*)", clean_text):
        end = m.end()
        open_pos, semi = clean_text.find("{", end), clean_text.find(";", end)
        if open_pos < 0 or (0 <= semi < open_pos) or open_pos not in braces:
            continue
        funcs.append({"name": m.group(1), "start": line_of(m.start()), "end": line_of(braces[open_pos]),
                      "open": open_pos, "close": braces[open_pos],
                      "params": _parse_params(clean_text, end, open_pos)})
    for m in re.finditer(r"\bfor\s+([A-Za-z_]\w*)\s+in\b", clean_text):
        end = m.end()
        open_pos, semi = clean_text.find("{", end), clean_text.find(";", end)
        if open_pos < 0 or (0 <= semi < open_pos) or open_pos not in braces:
            continue
        header = clean_text[end:open_pos]
        if "..=" in header:
            right, inclusive = header.split("..=", 1)[1], True
        elif ".." in header:
            right, inclusive = header.split("..", 1)[1], False
        else:
            continue
        loops.append({"var": m.group(1), "start": line_of(m.start()), "end": line_of(braces[open_pos]),
                      "upper": right.strip(), "inclusive": inclusive})
    # `for (i, x) in arr.iter().enumerate()`: bound by arr's literal length when it has one.
    for m in re.finditer(r"\bfor\s*\(\s*([A-Za-z_]\w*)\s*,[^)]*\)\s+in\b", clean_text):
        end = m.end()
        open_pos, semi = clean_text.find("{", end), clean_text.find(";", end)
        if open_pos < 0 or (0 <= semi < open_pos) or open_pos not in braces:
            continue
        header = clean_text[end:open_pos]
        if ".enumerate()" not in header:
            continue
        am = re.match(r"\s*&?\s*([A-Za-z_]\w*)", header)
        if not am:
            continue
        loops.append({"var": m.group(1), "start": line_of(m.start()), "end": line_of(braces[open_pos]),
                      "upper": None, "inclusive": False, "array": am.group(1)})
    return funcs, loops, local_arrays

def _tok_is_var(tok):
    return bool(re.fullmatch(r"[a-z_][A-Za-z0-9_]*", tok.strip()))

def _resolve_tok(tok, fpath, defs):
    tok = tok.strip()
    if re.fullmatch(_LIT_TOK, tok):
        v = _int(SUFFIX.sub(lambda m: m.group(1), tok))
        return v, "0x%x" % v
    name = tok.split("::")[-1]
    v, amb = _value_in(name, fpath, defs)
    if amb or v is None:
        return None, tok
    return v, name

def _match_stride(code, fpath, defs):
    found = []
    for pat in (_STRIDE_A, _STRIDE_B):
        for m in pat.finditer(code):
            # Do not match an additive sub-term of a larger sum (e.g. `gpc(i) + 0x4000 + 0x800 * j`).
            if re.search(r"[+\-*/]\s*$", code[:m.start()]):
                continue
            expr = m.group("expr").strip()
            if not re.search(r"[a-z]", expr) or expr == "self":
                continue
            # The expression must end here: if another + or operator follows without an offset token, this is a
            # larger expression we do not model.
            if re.match(r"\s*[+\-*/%]", code[m.end():]):
                continue
            bv, bl = _resolve_tok(m.group("base"), fpath, defs)
            sv, sl = _resolve_tok(m.group("stride"), fpath, defs)
            if bv is None or sv is None or sv <= 0:
                continue
            off_tok = m.group("off")
            off, off_label = 0, None
            if off_tok:
                if _tok_is_var(off_tok):
                    off_label = off_tok
                else:
                    off, off_label = _resolve_tok(off_tok, fpath, defs)
                    if off is None:
                        continue
            found.append({"start": m.start(), "base": bv, "base_label": bl, "stride": sv, "stride_label": sl,
                          "off": off, "off_label": off_label, "off_token": off_tok, "expr": expr,
                          "runtime": _ident_tokens(expr)})
    found.sort(key=lambda x: x["start"])
    return found

def _ident_tokens(text):
    return set(re.findall(r"(?<!\.)\b[A-Za-z_]\w*\b", text))

def _binding_prefix_ok(prefix):
    p = prefix.strip()
    if not p:
        return True
    if any(ch.isalnum() for ch in p):
        return False
    return True

def _resolve_const_arg(text, fpath, defs):
    """Resolve a call argument that is a literal or named constant; None for a runtime value."""
    t = text.strip()
    while t.startswith("(") and t.endswith(")"):
        inner = t[1:-1].strip()
        if inner.count("(") != inner.count(")"):
            break
        t = inner
    t = re.sub(r"\s+as\s+[A-Za-z_]\w*\s*$", "", t).strip()
    if re.fullmatch(_VAL_TOK, t):
        return _resolve_tok(t, fpath, defs)
    return None, None

def _balanced_call(code, open_pos):
    depth = 0
    for i in range(open_pos, len(code)):
        c = code[i]
        if c == "(": depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return code[open_pos + 1:i], i
    return None, None

def _find_helper_calls(code, fpath, helper_re, helpers_by_name, defs):
    out = []
    for m in helper_re.finditer(code):
        name = m.group(1)
        start = m.start(1)
        open_pos = m.end() - 1
        args_text, close = _balanced_call(code, open_pos)
        if args_text is None:
            continue
        cands = [h for h in helpers_by_name.get(name, []) if h["path"] == fpath] or helpers_by_name.get(name, [])
        if not cands:
            continue
        if len({(h["base"], h["stride"], h["fixed_off"], h["offset_param"]) for h in cands}) > 1:
            continue
        h = cands[0]
        parts = _split_top(args_text)
        off, off_label = h["fixed_off"], h["fixed_off_label"]
        if h["offset_param"] is not None:
            idx = h["offset_param"]
            if idx >= len(parts):
                continue
            v, label = _resolve_const_arg(parts[idx], fpath, defs)
            if v is None:
                continue
            off_label = label if off == 0 and off_label is None else "0x%x" % (off + v)
            off += v
        rest = code[close + 1:]
        pm = re.match(r"\s*\+\s*(?P<tok>" + _OFF_TOK + r")(?![A-Za-z0-9_:])", rest)
        if pm:
            tok = pm.group("tok")
            if _tok_is_var(tok):
                continue
            v, label = _resolve_tok(tok, fpath, defs)
            if v is None:
                continue
            off_label = label if off == 0 and off_label is None else "0x%x" % (off + v)
            off += v
            if re.match(r"\s*[+\-*/%]", rest[pm.end():]):
                continue
        elif re.match(r"\s*[+\-*/%]", rest):
            continue
        exact_k = None
        if h["var_param"] is not None and h["var_param"] < len(parts):
            v, _ = _resolve_const_arg(parts[h["var_param"]], fpath, defs)
            if v is not None:
                exact_k = v
        out.append({"start": start, "base": h["base"], "base_label": h["base_label"], "stride": h["stride"],
                    "stride_label": h["stride_label"], "off": off, "off_label": off_label, "helper": name,
                    "runtime": _ident_tokens(args_text), "exact_k": exact_k})
    return out

def _find_local_uses(code, name, fpath, defs):
    out = []
    pat = re.compile(r"(?<![\w.])" + re.escape(name) + r"\b")
    for m in pat.finditer(code):
        if code[max(0, m.start() - 2):m.start()] == "::":
            continue
        rest = code[m.end():]
        if re.match(r"\s*[\(\[]", rest) or re.match(r"\s*::", rest) or re.match(r"\s*:(?!:)", rest) or re.match(r"\s*\.", rest):
            continue
        if re.match(r"\s*\+", rest):
            mm = re.match(r"\s*\+\s*(?P<tok>" + _OFF_TOK + r")(?![A-Za-z0-9_:])", rest)
            if not mm:
                continue
            tok = mm.group("tok")
            if _tok_is_var(tok):
                continue
            v, label = _resolve_tok(tok, fpath, defs)
            if v is None:
                continue
            if re.match(r"\s*[+\-*/%]", rest[mm.end():]):
                continue
            out.append({"pos": m.start(), "off": v, "label": label})
        else:
            if re.match(r"\s*[\-*/%&|^<>=!]", rest):
                continue
            out.append({"pos": m.start(), "off": 0, "label": None})
    return out

def _eval_bound(raw, fpath, env, array_lengths):
    s = raw.strip().rstrip("{").strip()
    changed = True
    while changed:
        changed = False
        if s.startswith("(") and s.endswith(")"):
            depth = 0; ok = True
            for i, ch in enumerate(s):
                if ch == "(": depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0 and i != len(s) - 1: ok = False; break
            if ok:
                s = s[1:-1].strip(); changed = True; continue
        s2 = _BOUND_CAST.sub("", s).strip()
        if s2 != s:
            s = s2; changed = True
    m = re.fullmatch(r"([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\.len\(\)", s)
    if m:
        name = m.group(1).split("::")[-1]
        vals = array_lengths.get(name, [])
        same = [v for v, p in vals if p == fpath]
        cand = same or [v for v, _ in vals]
        return cand[0] if len(set(cand)) == 1 else None
    m = re.match(r"^(?:u|i)(?:8|16|32|64|128|size)::from\((.*)\)$", s)
    if m:
        return _eval_bound(m.group(1), fpath, env, array_lengths)
    return _eval(s, env)

def _add_stride(index, fam, fpath, line, text, loops, env, array_lengths):
    runtime = fam["runtime"]
    limit = _DEFAULT_INSTANCES - 1
    bound = "default"
    matching = [lp for lp in loops if lp["start"] <= line <= lp["end"] and lp["var"] in runtime]
    if matching:
        lp = max(matching, key=lambda x: (x["start"], -(x["end"] - x["start"])))
        upper = _eval_bound(lp["upper"], fpath, env, array_lengths)
        if upper is not None and upper > 0:
            limit = upper if lp["inclusive"] else upper - 1
            bound = "loop"
    index["strides"].append({
        "base": fam["base"], "base_label": fam["base_label"], "stride": fam["stride"],
        "stride_label": fam["stride_label"], "off": fam["off"], "off_label": fam["off_label"],
        "helper": fam.get("helper"), "exact_k": fam.get("exact_k"), "limit_k": limit, "bound": bound,
        "path": fpath, "line": line, "text": text})

def build(rev=None):
    """{"commit", "defs", "arrays", "array_lengths", "uses", "offsets", "strides", "unresolved_defs"}"""
    rev = rev or registers.NVDRIVER_REV
    if not registers.NVDRIVER:
        raise FileNotFoundError("nvdriver not configured (VBIOSLAB_NVDRIVER or \"nvdriver\" in %s)" % registers.CONFIG_FILE)
    commit = _git(["rev-parse", rev]).stdout.strip()
    path = os.path.join(CACHE, commit + ".json")
    if commit and os.path.exists(path):
        with open(path) as f:
            data = json.load(f)
        if data.get("schema") == _INDEX_SCHEMA:
            return data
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
    arrays, array_lengths = {}, {}
    out = _git(["grep", "-n", "-I", "-P", r"^\s*(pub(\([^)]*\))?\s+)?(const|static)\s+[A-Z][A-Z0-9_]*\s*:\s*\[\s*[ui](8|16|32|64|128|size)\s*;",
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
        lv = _eval(m.group(2), env)
        if lv is not None and lv >= 0:
            array_lengths.setdefault(m.group(1), []).append([lv, fpath])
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
    # Stride families and small helpers: only files that can contain arithmetic or a function are read.
    out = _git(["grep", "-l", "-I", "-E", r"[+*]|\bfn\b", rev, "--", *PATHS]).stdout
    sources = {}
    for x in out.splitlines():
        fpath = x.strip()
        if fpath.startswith(rev + ":"):
            fpath = fpath[len(rev) + 1:]
        if fpath:
            sources[fpath] = _git(["show", "%s:%s" % (rev, fpath)]).stdout.splitlines()
    parsed = {}
    for fpath, lines in sources.items():
        clean = _clean_lines(lines)
        funcs, loops, local_arrays = _parse_source("\n".join(clean))
        parsed[fpath] = (lines, clean, funcs, loops, local_arrays)
    # Index small helper functions returning one stride expression (tail expression or Some(expr), etc.).
    helpers_by_name, helpers_here = {}, {}
    for fpath, (lines, clean, funcs, loops, local_arrays) in parsed.items():
        env = dict(glob); env.update(file_env.get(fpath, {}))
        for fn in funcs:
            if fn["end"] - fn["start"] + 1 > 25 or not fn["params"]:
                continue
            matches = []
            for lno in range(fn["start"], fn["end"] + 1):
                if 1 <= lno <= len(clean):
                    for m in _match_stride(clean[lno - 1], fpath, defs):
                        if any(p in m["runtime"] for p in fn["params"]):
                            matches.append((lno, m))
            if len(matches) != 1:
                continue
            lno, m = matches[0]
            off, off_label, off_param = 0, None, None
            if m["off_token"]:
                if _tok_is_var(m["off_token"]):
                    if m["off_token"] in fn["params"]:
                        off_param = fn["params"].index(m["off_token"])
                    else:
                        continue
                else:
                    if m["off"] is None:
                        continue
                    off, off_label = m["off"], m["off_label"]
            elif m["off"] is not None:
                off, off_label = m["off"], m["off_label"]
            var_params = [i for i, p in enumerate(fn["params"]) if p in m["runtime"]]
            var_param = None
            if len(var_params) == 1:
                p = fn["params"][var_params[0]]
                norm = re.sub(r"\s+as\s+[A-Za-z_]\w*", "", m["expr"]).strip()
                while norm.startswith("(") and norm.endswith(")"):
                    norm = norm[1:-1].strip()
                if norm == p:
                    var_param = var_params[0]
            h = {"name": fn["name"], "path": fpath, "line": lno, "start": fn["start"], "end": fn["end"],
                 "params": fn["params"], "base": m["base"], "base_label": m["base_label"], "stride": m["stride"],
                 "stride_label": m["stride_label"], "fixed_off": off, "fixed_off_label": off_label,
                 "offset_param": off_param, "var_param": var_param}
            helpers_by_name.setdefault(fn["name"], []).append(h)
            helpers_here.setdefault(fpath, []).append(fn)
    helper_re = None
    if helpers_by_name:
        helper_re = re.compile(r"(?<![\w.:])(" + "|".join(re.escape(n) for n in
                               sorted(helpers_by_name, key=len, reverse=True)) + r")\s*\(")
    strides = []
    index = {"commit": commit, "rev": rev, "schema": _INDEX_SCHEMA, "defs": defs, "arrays": arrays,
             "array_lengths": array_lengths, "uses": uses, "offsets": offsets, "strides": strides,
             "unresolved_defs": len(pending)}
    for fpath, (lines, clean, funcs, loops, local_arrays) in parsed.items():
        env = dict(glob); env.update(file_env.get(fpath, {}))
        local_lens, eff_arrays = {}, {k: [list(x) for x in v] for k, v in array_lengths.items()}
        for name, entries in local_arrays.items():
            for lno, raw in entries:
                lv = _eval(raw, env)
                if lv is not None:
                    local_lens.setdefault(name, []).append((lno, lv))
                    eff_arrays.setdefault(name, []).append([lv, fpath])
        for lp in loops:
            arr = lp.get("array")
            if not arr:
                continue
            cands = [v for l, v in local_lens.get(arr, []) if l <= lp["start"]]
            if not cands:
                vals = [v for v, p in array_lengths.get(arr, []) if p == fpath] or [v for v, _ in array_lengths.get(arr, [])]
                cands = vals if len(set(vals)) == 1 else []
            lp["upper"] = str(max(cands)) if cands else "?"
        skip_lines = set()
        for fn in helpers_here.get(fpath, []):
            skip_lines.update(range(fn["start"], fn["end"] + 1))
        func_for_line = {}
        for fi, fn in enumerate(funcs):
            for lno in range(fn["start"], fn["end"] + 1):
                cur = func_for_line.get(lno)
                if cur is None or (fn["end"] - fn["start"]) < (funcs[cur]["end"] - funcs[cur]["start"]):
                    func_for_line[lno] = fi
        binds = {}
        for lno, code in enumerate(clean, start=1):
            if not code.strip() or lno in skip_lines or lno > len(lines):
                continue
            text = lines[lno - 1].strip()[:200]
            fkey = func_for_line.get(lno)
            decls = [(dm.group(1), dm.end()) for dm in _LET_RE.finditer(code)]
            declared_names = {n for n, _ in decls}
            events = []
            for m in _match_stride(code, fpath, defs):
                if m["off_token"] and _tok_is_var(m["off_token"]):
                    continue
                events.append((m["start"], {
                    "base": m["base"], "base_label": m["base_label"], "stride": m["stride"],
                    "stride_label": m["stride_label"], "off": m["off"], "off_label": m["off_label"],
                    "helper": None, "runtime": m["runtime"], "exact_k": None}))
            if helper_re is not None:
                for call in _find_helper_calls(code, fpath, helper_re, helpers_by_name, defs):
                    events.append((call["start"], call))
            for _, fam in sorted(events, key=lambda x: x[0]):
                _add_stride(index, fam, fpath, lno, text, loops, env, eff_arrays)
            if fkey is not None:
                active = binds.setdefault(fkey, {})
                for name, blist in list(active.items()):
                    if name in declared_names:
                        continue
                    prev = [b for b in blist if b[0] < lno]
                    if not prev:
                        continue
                    _, bfam = prev[-1]
                    for occ in _find_local_uses(code, name, fpath, defs):
                        off = bfam["off"] + occ["off"]
                        off_label = bfam.get("off_label")
                        if occ["label"] is not None:
                            off_label = occ["label"] if bfam["off"] == 0 and off_label is None else "0x%x" % off
                        fam = dict(bfam, off=off, off_label=off_label)
                        _add_stride(index, fam, fpath, lno, text, loops, env, eff_arrays)
                for name, eq in decls:
                    chosen = None
                    for start, fam in sorted(events, key=lambda x: x[0]):
                        if start >= eq and _binding_prefix_ok(code[eq:start]):
                            chosen = fam; break
                    if chosen is not None:
                        active.setdefault(name, []).append((lno, dict(chosen)))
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

def _via(fam, k):
    if fam["off_label"] is not None or fam["off"]:
        expr = "%s + k*%s + %s, k=%d" % (fam["base_label"], fam["stride_label"], fam["off_label"] or ("0x%x" % fam["off"]), k)
    else:
        expr = "%s + k*%s, k=%d" % (fam["base_label"], fam["stride_label"], k)
    return ("%s: %s" % (fam["helper"], expr)) if fam.get("helper") else expr

def references(address, index=None, include_tests=False):
    """Lines that reach `address` through a constant, NAME + OFFSET or a stride/helper family."""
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
    for fam in index.get("strides", []):
        fpath, lno = fam["path"], fam["line"]
        if not include_tests and ("_tests" in fpath or "/tests/" in fpath):
            continue
        sv = fam["stride"]
        if sv <= 0:
            continue
        delta = a - fam["base"] - fam["off"]
        if delta < 0 or delta % sv:
            continue
        k = delta // sv
        if fam.get("exact_k") is not None:
            if k != fam["exact_k"]:
                continue
        elif k > fam.get("limit_k", _DEFAULT_INSTANCES - 1):
            continue
        if fam.get("exact_k") is not None:
            how = "exact index"
        elif fam.get("bound") == "loop":
            how = "k <= %d from an enclosing loop bound" % fam["limit_k"]
        else:
            how = "k <= %d by default: no bound found in the code, may be outside a guard" % fam["limit_k"]
        hits.append({"path": fpath, "line": lno, "via": _via(fam, k), "text": fam["text"], "kind": "stride",
                     "bound": how})
    for h in hits:
        h.setdefault("kind", "constant")
    seen, uniq = set(), []
    for h in hits:
        k = (h["path"], h["line"], h["via"])
        if k not in seen:
            seen.add(k)
            uniq.append(h)
    return {"commit": index["commit"], "address": "0x%x" % a, "count": len(uniq), "references": uniq,
            "ambiguous": ambiguous,
            "by_kind": {kind: sum(1 for h in uniq if h["kind"] == kind) for kind in ("constant", "stride")},
            "note": "constant, NAME + OFFSET or stride/helper family equal to the address; text analysis, not proof of "
                    "register use. Stride hits with a default bound are the least certain."}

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
