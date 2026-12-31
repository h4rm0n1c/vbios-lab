#!/usr/bin/env python3
"""Choose images of an inventory by decoded fields; print SHA-256 and path, one image per line.

    vbios-lab select INVENTORY.json CONDITION [CONDITION ...]

Every condition must hold (and). A condition is one of:
  KEY=VALUE  KEY!=VALUE  KEY>VALUE  KEY>=VALUE  KEY<VALUE  KEY<=VALUE  KEY~TEXT (TEXT is contained)
  KEY in A,B,C                      the value is one of the list
  has:SECTION                       the decoded section has status "decoded" (pstate, voltage_map, bit.P, ...), or "located" (inforom)
identity_conflict=true|false      the ROM has a corpus-validated conflict with its PCI-id identity
  version:SECTION OP VALUE          compares the section's version, e.g. version:virtual_pstate=0x10
  !CONDITION                        negation (quote it for the shell)
KEY is a field of the one-row summary (views.summary: chip, generation, device, subsystem, bios_version,
pstate_version, identity_conflict, tgp_rated_mw, ...) or a dotted path into the record (decoded.pstate.header.entry_count,
subsystem.location, file_kind, size; list items as [i]). "chip" and "family" mean family_inferred, "generation"
generation_inferred. Numbers may be decimal or 0x hex; when both sides are numbers they compare as numbers,
else as text (case-insensitive). A missing field fails every condition except its negation. No expression is
evaluated as code. Output is one line per distinct image (full SHA-256, first path), in SHA-256 order.
device accepts 10de:1381, 0x1381 or 1381; subsystem needs vendor:id. A has:/version: section that no image has
is an error listing the valid names; when nothing matches, a =/in/~ condition that matches no image alone is
reported with the values that exist.
"""
import math, os, re, sys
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
    # Short form: a path may start at a decoded section (power_sensing.kind is decoded.power_sensing.kind).
    x = r if re.split(r"[.\[]", key)[0] in r else r.get("decoded") or {}
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", key):
        if part.startswith("["):
            i = int(part[1:-1])
            x = x[i] if isinstance(x, list) and i < len(x) else MISSING
        else:
            x = x.get(part, MISSING) if isinstance(x, dict) else MISSING
        if x is MISSING or x is None:
            break
    if (x is MISSING or x is None) and key.endswith(".version"):     # short form: bit.P.version, memory.version
        sec = section(r, key[:-8])
        x = sec.get("version") if isinstance(sec, dict) and sec.get("status") != "absent" else None
    return MISSING if x is None else x

def num(v):
    if isinstance(v, bool): return None
    if isinstance(v, int): return v
    try: return int(str(v), 0)
    except ValueError: return None

ORDER = (">", ">=", "<", "<=")

def number(v):
    """An ordering operand: whole numbers in any base, and fractions."""
    if num(v) is not None or isinstance(v, (bool, dict, list)): return num(v)
    try: f = float(v)
    except (TypeError, ValueError): return None
    return f if math.isfinite(f) else None  # "nan" and "inf" parse, and order nothing

def compare(v, op, want):
    if v is MISSING or isinstance(v, (dict, list)):
        return False
    if op in ORDER:
        a, b = number(v), number(want)
        return a is not None and b is not None and {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]
    a, b = num(v), num(want)
    if op == "~":
        return str(want).lower() in str(v).lower()
    if a is None or b is None:
        a, b = str(v).lower(), str(want).lower()
    return {"=": a == b, "!=": a != b}[op]

def parse(args):
    """[(negate, kind, key, op, value)] or a SystemExit with the reason."""
    out, i = [], 0
    while i < len(args):
        a, neg = args[i], False
        if a.startswith("!"):
            neg, a = True, a[1:]
        if i + 2 < len(args) and args[i + 1] == "in":
            values = args[i + 2].split(",")
            if a.startswith("version:"):
                bad = [v for v in values if number(v) is None]
                if bad:
                    raise SystemExit(f"select: condition '{a} in {args[i + 2]}' compares numbers, and {bad[0]!r} is not one")
                a = a[8:] + ".version"
            out.append((neg, "in", a, "in", values)); i += 3; continue
        if a.startswith("has:"):
            out.append((neg, "has", a[4:], None, None)); i += 1; continue
        m = re.match(r"^(version:)?([A-Za-z0-9_.\[\]]+?)(!=|>=|<=|=|>|<|~)(.*)$", a)
        if not m:
            raise SystemExit(f"select: cannot read condition {args[i]!r} (see 'vbios-lab select' for the forms)")
        kind = "version" if m.group(1) else "field"
        if number(m.group(4)) is None and (m.group(3) in ORDER or kind == "version" and m.group(3) != "~"):
            raise SystemExit(f"select: condition {args[i]!r} compares numbers, and {m.group(4)!r} is not one")
        out.append((neg, kind, m.group(2), m.group(3), m.group(4))); i += 1
    return out

def section(r, name):
    d = r.get("decoded", {})
    return d.get("bit", {}).get(name[4:]) if name.startswith("bit.") else d.get(name)

def holds(r, s, cond):
    neg, kind, key, op, val = cond
    if kind == "has":
        sec = section(r, key); ok = bool(sec) and sec.get("status") in ("decoded", "located")
    elif kind == "version":
        sec = section(r, key) or {}
        ok = compare(sec.get("version", MISSING) if sec.get("status") != "absent" else MISSING, op, val)
    elif kind == "in":
        v = lookup(r, key, s); ok = any(compare(v, "=", x) for x in val)
    else:
        ok = compare(lookup(r, key, s), op, val)
    return ok != neg

# Names a caller may know from the profile (vbios_profile sections) that the inventory keeps under another name.
PROFILE_NAMES = {"memory_tables": "memory", "memory": "bit.M", "power": "power_policy",
                 "voltage": "voltage, voltage_device or voltage_rail", "operating_points":
                 "clock_domains, pstate, virtual_pstate, factory_oc, boost or cstep"}
_DEVICE_FORMS = "10de:1381, 0x1381 or 1381"


def section_names(R):
    """Section names has: and version: accept: decoded sections of the inventory and bit.<token>."""
    names = set()
    for r in R:
        d = r.get("decoded") or {}
        names.update(k for k, v in d.items() if isinstance(v, dict) and k != "bit")
        names.update("bit." + k for k, v in (d.get("bit") or {}).items() if isinstance(v, dict))
    return names


def check_sections(conds, R):
    """ValueError naming every has:/version: section that no image of R has, with the valid names."""
    import difflib
    known = section_names(R)
    bad = sorted({c[2] for c in conds if c[1] in ("has", "version") and c[2] not in known})
    if not bad:
        return
    parts = []
    for n in bad:
        hint = PROFILE_NAMES.get(n)
        close = difflib.get_close_matches(n, sorted(known), 3)
        parts.append(n + (f" (the profile's {n} is {hint} here)" if hint else "") + (f" (close: {', '.join(close)})" if close else ""))
    raise ValueError("unknown section name(s) for has:/version: " + "; ".join(parts) + ". Valid names: " + ", ".join(sorted(known)))


def _example(key, values):
    """", for example KEY[0].name": a path below a list or table that has one value, or "" when there is none."""
    for v in values:
        path = key
        while isinstance(v, (dict, list)) and v:
            k = next((k for k, x in v.items() if not isinstance(x, (dict, list)) and x is not None), next(iter(v))) if isinstance(v, dict) else 0
            path, v = path + (f".{k}" if isinstance(v, dict) else "[0]"), v[k]
        if v is not None and not isinstance(v, (dict, list)):
            return f", for example {path}"
    return ""


def check_values(conds, R):
    """ValueError for a condition that no image can answer: an order on a field that never has a number, or a comparison with a
    field that is a list or a table. Without it the count 0 would read as a negative answer."""
    for _neg, kind, key, op, _val in conds:
        if kind not in ("field", "in"):
            continue
        values = [v for v in (lookup(r, key, summary(r)) for r in R) if v is not MISSING]
        plain = [v for v in values if not isinstance(v, (dict, list))]
        if values and not plain:
            raise ValueError(f"field {key} is a {'list' if isinstance(values[0], list) else 'table'}, not a value: name a field in it"
                             + _example(key, values))
        if op in ORDER and plain and all(number(v) is None for v in plain):
            raise ValueError(f"field {key} has text, for example {plain[0]!r}: {op} needs a field with numbers; use =, !=, ~ or in")


def _device(value):
    """A PCI device id in the summary's form (10de:1381), or ValueError for a form that does not name one."""
    v = str(value).strip().lower()
    if re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", v):
        return v
    m = re.fullmatch(r"(?:0x)?([0-9a-f]{4})", v)
    if m:
        return "10de:" + m.group(1)
    raise ValueError(f"device {value!r} is not a PCI device id; give {_DEVICE_FORMS} (vendor 10de is assumed for 4 digits)")


def _id_pair(key, value):
    v = str(value).strip().lower()
    if re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", v):
        return v
    raise ValueError(f"{key} {value!r}: give vendor:device as 4+4 hex digits (e.g. 1043:854b); "
                     "a subsystem id alone does not say which vendor it belongs to")


def normalise(conds):
    """Conditions with device ids in one form: device=0x1381 and device=1381 become device=10de:1381 (the
    summary's form); subsystem needs vendor:id. An ambiguous form is a ValueError with the accepted forms.
    Only = != and in are normalised; ~ (contains) stays text."""
    out = []
    for neg, kind, key, op, val in conds:
        k = ALIAS.get(key, key)
        if kind in ("field", "in") and k in ("device", "subsystem") and op in ("=", "!=", "in"):
            fix = _device if k == "device" else (lambda v, k=k: _id_pair(k, v))
            val = [fix(x) for x in val] if kind == "in" else fix(val)
        out.append((neg, kind, key, op, val))
    return out


def unmatched(conds, R, show=20):
    """For each =, in and ~ condition on a field whose positive form matches no image of R: the condition and
    the values that exist (most frequent first, at most `show`), so that a zero is never read without them."""
    import collections
    out = []
    for neg, kind, key, op, val in conds:
        if kind not in ("field", "in") or op not in ("=", "in", "~"):
            continue
        cond = (False, kind, key, op, val)
        values, hit = collections.Counter(), False
        for r in R:
            s = summary(r)
            if holds(r, s, cond):
                hit = True
                break
            v = lookup(r, key, s)
            if v is not MISSING and not isinstance(v, (dict, list)):
                values[str(v)] += 1
        if hit:
            continue
        shown = values.most_common(show)
        out.append({"condition": ("!" if neg else "") + key + (" in " + ",".join(map(str, val)) if kind == "in" else op + str(val)),
                    "matches_alone": 0, "existing_values": [{"value": v, "images": n} for v, n in shown],
                    "distinct_values": len(values), "values_not_shown": max(0, len(values) - len(shown))})
    return out


def choose(R, args):
    conds = normalise(parse(args))
    return [r for r in unique(R) if (lambda s: all(holds(r, s, c) for c in conds))(summary(r))]

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2:
        print(__doc__); return 2
    R = unique(_records(argv[0]))
    try:
        conds = normalise(parse(argv[1:]))
        check_sections(conds, R)
        check_values(conds, R)
    except ValueError as error:
        raise SystemExit(f"select: {error}")
    hits = [r for r in R if (lambda s: all(holds(r, s, c) for c in conds))(summary(r))]
    for u in unmatched(conds, R) if not hits else []:
        print(f"no image has {u['condition']}; existing values: "
              + ", ".join(f"{x['value']} ({x['images']})" for x in u["existing_values"])
              + (f" and {u['values_not_shown']} more" if u["values_not_shown"] else ""), file=sys.stderr)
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
