#!/usr/bin/env python3
"""Choose images of an inventory by decoded fields; print SHA-256 and path, one image per line.

    vbios-lab select INVENTORY.json CONDITION [CONDITION ...]

Every condition must hold (and). A condition is one of:
  KEY=VALUE  KEY!=VALUE  KEY>VALUE  KEY>=VALUE  KEY<VALUE  KEY<=VALUE  KEY~TEXT (TEXT is contained)
  KEY in A,B,C                      the value is one of the list
  has:SECTION                       the decoded section has status "decoded" (pstate, voltage_map, bit.P, ...)
identity_conflict=true|false      the ROM has a corpus-validated conflict with its PCI-id identity
  version:SECTION OP VALUE          compares the section's version, e.g. version:virtual_pstate=0x10
  !CONDITION                        negation (quote it for the shell)
KEY is a field of the one-row summary (views.summary: chip, generation, device, subsystem, bios_version,
pstate_version, identity_conflict, tgp_rated_mw, ...) or a dotted path into the record (decoded.pstate.header.entry_count,
subsystem.location, file_kind, size; list items as [i]). "chip" and "family" mean family_inferred, "generation"
generation_inferred. Numbers may be decimal or 0x hex; when both sides are numbers they compare as numbers,
else as text (case-insensitive). A missing field fails every condition except its negation. No expression is
evaluated as code. Output is one line per distinct image (full SHA-256, first path), in SHA-256 order.
"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpuslib import _records, unique
from views import summary
import identity

ALIAS = {"chip": "family_inferred", "family": "family_inferred", "generation": "generation_inferred"}
OPS = ("!=", ">=", "<=", "=", ">", "<", "~")
MISSING = object()

def lookup(r, key, s):
    key = ALIAS.get(key, key)
    if key in s:
        return s[key] if s[key] is not None else MISSING
    x = r
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", key):
        if part.startswith("["):
            i = int(part[1:-1])
            x = x[i] if isinstance(x, list) and i < len(x) else MISSING
        else:
            x = x.get(part, MISSING) if isinstance(x, dict) else MISSING
        if x is MISSING or x is None:
            return MISSING
    return x

def num(v):
    if isinstance(v, bool): return None
    if isinstance(v, int): return v
    try: return int(str(v), 0)
    except ValueError: return None

def compare(v, op, want):
    if v is MISSING or isinstance(v, (dict, list)):
        return False
    a, b = num(v), num(want)
    if op == "~":
        return str(want).lower() in str(v).lower()
    if a is None or b is None:
        a, b = str(v).lower(), str(want).lower()
        if op not in ("=", "!="):
            return False
    return {"=": a == b, "!=": a != b, ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]

def parse(args):
    """[(negate, kind, key, op, value)] or a SystemExit with the reason."""
    out, i = [], 0
    while i < len(args):
        a, neg = args[i], False
        if a.startswith("!"):
            neg, a = True, a[1:]
        if i + 2 < len(args) and args[i + 1] == "in":
            out.append((neg, "in", a, "in", args[i + 2].split(","))); i += 3; continue
        if a.startswith("has:"):
            out.append((neg, "has", a[4:], None, None)); i += 1; continue
        m = re.match(r"^(version:)?([A-Za-z0-9_.\[\]]+?)(!=|>=|<=|=|>|<|~)(.*)$", a)
        if not m:
            raise SystemExit(f"select: cannot read condition {args[i]!r} (see 'vbios-lab select' for the forms)")
        kind = "version" if m.group(1) else "field"
        out.append((neg, kind, m.group(2), m.group(3), m.group(4))); i += 1
    return out

def section(r, name):
    d = r.get("decoded", {})
    return d.get("bit", {}).get(name[4:]) if name.startswith("bit.") else d.get(name)

def holds(r, s, cond):
    neg, kind, key, op, val = cond
    if kind == "has":
        sec = section(r, key); ok = bool(sec) and sec.get("status") == "decoded"
    elif kind == "version":
        sec = section(r, key) or {}
        ok = compare(sec.get("version", MISSING) if sec.get("status") != "absent" else MISSING, op, val)
    elif kind == "in":
        v = lookup(r, key, s); ok = any(compare(v, "=", x) for x in val)
    else:
        ok = compare(lookup(r, key, s), op, val)
    return ok != neg

def choose(R, args):
    conds = parse(args)
    return [r for r in unique(R) if (lambda s: all(holds(r, s, c) for c in conds))(summary(r))]

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2:
        print(__doc__); return 2
    hits = choose(_records(argv[0]), argv[1:])
    for r in hits:
        conflict = identity.conflict(r)
        print(f"{r['sha256']}\t{r['path']}\tidentity_conflict={str(bool(conflict)).lower()}")
    print(f"{len(hits)} images", file=sys.stderr)
    flagged = sum(bool(identity.conflict(r)) for r in hits)
    if flagged:
        print(f"{flagged} selected image(s) have identity conflicts; add identity_conflict=false to exclude them.", file=sys.stderr)
    return 0

if __name__ == "__main__":
    sys.exit(main())
