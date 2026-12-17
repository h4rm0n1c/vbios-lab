#!/usr/bin/env python3
"""One register address, three sources: its name, nvdriver's code, and stock BAR0 traces.

    python3 -m vbioslab register CHIP ADDRESS [VALUE]
    python3 -m vbioslab register CHIP --tsv ADDRESS... | -      many addresses, one TSV row per register and trace
    from python3: sys.path.insert(0, "<vbios-lab>/vbioslab"); import registers; registers.registers("GV100", [...])

- name: envytools `lookup -a CHIP ADDRESS [VALUE]` over rnndb (layer "envytools says": community reverse
  engineering, not NVIDIA). With a value, lookup also names the fields. An address rnndb does not know comes back
  as `null`.
- nvidia_names: the NVIDIA-published names at the address in open-gpu-kernel-modules
  src/common/inc/swref/published (any chip; each with its header path, so the chip is visible). Sparse before
  Turing.
- nvdriver: `git grep` of the nvdriver tree at a fixed revision (default origin/master) for the address as a hex
  literal in any spelling (0x100c80, 0x0010_0c80, 0x10_0C80). Hits are text matches: a constant that happens to
  equal the address (a size, a mask) is listed too.
- traces: per stock BAR0 trace (format `R|W <bar0 offset> <value> <time>` plus `MARK <time> <text>`), the reads and
  writes of the address, first and last values, the distinct written values and the MARK in force at the first
  access, and the attributed trace segments (stage, stock symbols, confidence, nvdriver status) from nvdriver's
  reports/original-trace-b3-segment-map.json (tools/map_trace_segments.py). A trace with "Lost N events" marks is incomplete: absence there is not evidence.

Configuration (environment): VBIOSLAB_ENVYTOOLS (envytools source tree with build/), VBIOSLAB_NVDRIVER (nvdriver
checkout), VBIOSLAB_NVDRIVER_REV, VBIOSLAB_TRACES (JSON list of {"name", "chip", "path"} or {"name", "chip",
"git": "REV:PATH"} added to the built-in list).
"""
import json, os, re, subprocess, sys

HOME = os.path.expanduser("~")
ENVY = os.environ.get("VBIOSLAB_ENVYTOOLS", os.path.join(HOME, "macbook-air-debian/nvdriver-re/reference/envytools"))
NVDRIVER = os.environ.get("VBIOSLAB_NVDRIVER", os.path.join(HOME, "macbook-air-debian/nvdriver"))
NVDRIVER_REV = os.environ.get("VBIOSLAB_NVDRIVER_REV", "origin/master")
TRACES = [{"name": "v100-sxm2-b3-stock-580", "chip": "GV100",
           "git": "origin/master:reports/original-mmiotrace-b3-first/b3-bar0.txt",
           "segments_git": "origin/master:reports/original-trace-b3-segment-map.json"}]
TRACES += json.loads(os.environ.get("VBIOSLAB_TRACES", "[]"))
SWREF = os.environ.get("VBIOSLAB_SWREF", os.path.join(HOME, "macbook-air-debian/nvdriver-re/reference/ogkm-swref"))
ANSI = re.compile(r"\x1b\[[0-9;]*m")
MAX_REFS = 40
FALLBACK_CHIPS = ("GV100", "GP104", "GP100", "GM204", "GM107", "GK104")

def _addr(a):
    return int(a, 0) if isinstance(a, str) else int(a)

def name(chip, address, value=None):
    """envytools lookup text, or None when rnndb has no name for the address."""
    exe = os.path.join(ENVY, "build", "rnn", "lookup")
    if not os.path.exists(exe):
        return {"error": "envytools lookup not built at %s" % exe}
    env = dict(os.environ, RNN_PATH="%s:%s" % (os.path.join(ENVY, "rnndb"), os.path.join(ENVY, "build", "rnndb-generated")))
    args = [exe, "-a", chip, "%x" % address] + ([] if value is None else ["%x" % _addr(value)])
    out = subprocess.run(args, capture_output=True, text=True, env=env, timeout=30)
    text = ANSI.sub("", out.stdout).strip()
    if out.returncode or not text or re.fullmatch(r"0x[0-9a-f]+", text.split(" => ")[0].strip()):
        return None
    # Without a value lookup decodes the fields of 0, which reads like an observation: keep the name only.
    return text if value is not None else text.split(" => ")[0].strip()

_swref = None
_REG = re.compile(r"^#define\s+(NV_\w+)\s+0x([0-9A-Fa-f]+)\s*/\*\s*[RWC-]{2}-\d?R\s*\*/", re.M)

def nvidia_names(address):
    """Registers NVIDIA publishes at this address (open-gpu-kernel-modules swref, `/* RW-4R */` defines), with the
    chip directory of each header. Array registers (`(i)` forms) are not indexed."""
    global _swref
    if _swref is None:
        _swref = {}
        for root, _dirs, files in os.walk(SWREF):
            for fn in files:
                if fn.endswith(".h"):
                    path = os.path.join(root, fn)
                    with open(path, errors="replace") as f:
                        for m in _REG.finditer(f.read()):
                            _swref.setdefault(int(m.group(2), 16), set()).add(
                                (m.group(1), os.path.relpath(path, SWREF)))
    return [{"name": n, "header": h} for n, h in sorted(_swref.get(address, ()), key=lambda x: x[1])]

def literal_pattern(address):
    """PCRE for a hex literal equal to address: any leading zeros, any underscores, any case."""
    digits = "%x" % address
    body = "_?".join(digits)
    return r"(?i)\b0x[0_]*" + body + r"\b"

def nvdriver_refs(address, rev=None, limit=MAX_REFS):
    rev = rev or NVDRIVER_REV
    out = subprocess.run(["git", "-C", NVDRIVER, "grep", "-n", "-i", "-P", "-I", "-e", literal_pattern(address), rev, "--",
                          "src", "kernel-open", "tools", "tests"], capture_output=True, text=True, timeout=120)
    lines = [l[len(rev) + 1:] for l in out.stdout.splitlines()]
    files = {}
    for l in lines:
        f = l.split(":", 1)[0]
        files[f] = files.get(f, 0) + 1
    return {"rev": rev, "count": len(lines), "files": dict(sorted(files.items(), key=lambda kv: -kv[1])),
            "lines": [l[:220] for l in lines[:limit]], "truncated": len(lines) > limit}

_trace_cache = {}

def _trace_text(t):
    if "path" in t:
        with open(os.path.expanduser(t["path"])) as f:
            return f.read()
    out = subprocess.run(["git", "-C", NVDRIVER, "show", t["git"]], capture_output=True, text=True, timeout=120)
    if out.returncode:
        raise FileNotFoundError(t["git"])
    return out.stdout

MAX_WRITES = 64

def _trace_index(t):
    """(index, meta). index: {offset: {"reads", "writes", "first", "last", "writes_list"}}, where first/last are
    {kind, value, line, mark} and writes_list the first MAX_WRITES writes in order. meta: line count, accesses and
    every "Lost N events" mark with its line, so a gap can be placed against an address's accesses."""
    key = t["name"]
    if key in _trace_cache:
        return _trace_cache[key]
    idx, mark, lost, accesses, n = {}, None, [], 0, 0
    for n, line in enumerate(_trace_text(t).splitlines(), 1):
        if line.startswith("MARK"):
            text = line.split(None, 2)[2] if len(line.split(None, 2)) > 2 else ""
            m = re.match(r"Lost (\d+) events", text)
            if m:
                lost.append({"line": n, "lost": int(m.group(1)), "mark": mark})
            else:
                mark = text
            continue
        p = line.split()
        if len(p) < 3 or p[0] not in ("R", "W"):
            continue
        accesses += 1
        off, val = int(p[1], 16), int(p[2], 16)
        ev = {"kind": p[0], "value": "0x%x" % val, "line": n, "mark": mark}
        e = idx.get(off)
        if e is None:
            e = idx[off] = {"reads": 0, "writes": 0, "first": ev, "last": ev, "writes_list": []}
        e["reads" if p[0] == "R" else "writes"] += 1
        e["last"] = ev
        if p[0] == "W" and len(e["writes_list"]) < MAX_WRITES:
            e["writes_list"].append({"line": n, "value": ev["value"], "mark": mark})
    meta = {"lines": n, "accesses": accesses, "segments_attributed": len(_segments(t)), "lost_events": sum(x["lost"] for x in lost), "lost_marks": lost}
    _trace_cache[key] = (idx, meta)
    return _trace_cache[key]

_segment_cache = {}

def _segments(t):
    """Attributed line ranges of a trace (nvdriver tools/map_trace_segments.py output), or []."""
    key = t["name"]
    if key not in _segment_cache:
        segs = []
        if t.get("segments_git"):
            out = subprocess.run(["git", "-C", NVDRIVER, "show", t["segments_git"]], capture_output=True, text=True, timeout=120)
            if not out.returncode:
                segs = [{"id": g["id"], "first_line": g["first_line"], "last_line": g["last_line"], "stage": g.get("stage"),
                         "engine": g.get("engine"), "original_symbols": g.get("original_symbols") or [],
                         "confidence": g.get("confidence"), "rust_status": (g.get("rust") or {}).get("status"),
                         "rust_modules": (g.get("rust") or {}).get("modules") or []}
                        for g in json.loads(out.stdout).get("segments", [])]
        _segment_cache[key] = segs
    return _segment_cache[key]

def segment_at(t, line):
    """The attributed segment holding a trace line (stage, stock symbols, confidence, nvdriver status), or None."""
    for g in _segments(t):
        if g["first_line"] <= line <= g["last_line"]:
            return g
    return None

def traces_meta(chip=None):
    """Per trace (once, not per register): line and access counts and the lost-event marks with their lines."""
    out = []
    for t in TRACES:
        if chip and t.get("chip") and t["chip"].upper() != chip.upper():
            continue
        try:
            out.append({"trace": t["name"], "chip": t.get("chip"), **_trace_index(t)[1]})
        except (OSError, FileNotFoundError) as e:
            out.append({"trace": t["name"], "error": str(e)})
    return out

def trace_hits(address, chip=None):
    """Per trace: the same keys whether or not the address was accessed (zeros and nulls when it was not)."""
    out = []
    for t in TRACES:
        if chip and t.get("chip") and t["chip"].upper() != chip.upper():
            continue
        try:
            idx, meta = _trace_index(t)
        except (OSError, FileNotFoundError) as e:
            out.append({"trace": t["name"], "error": str(e)})
            continue
        e = idx.get(address) or {"reads": 0, "writes": 0, "first": None, "last": None, "writes_list": []}
        lost_between = None
        if e["first"]:
            lost_between = sum(x["lost"] for x in meta["lost_marks"] if e["first"]["line"] < x["line"] < e["last"]["line"])
        seg_ids = []
        for ev in [e["first"], *e["writes_list"], e["last"]]:
            g = ev and segment_at(t, ev["line"])
            if g and g["id"] not in seg_ids:
                seg_ids.append(g["id"])
        out.append({"trace": t["name"], "reads": e["reads"], "writes": e["writes"], "first": e["first"], "last": e["last"],
                    "segments": [g for g in _segments(t) if g["id"] in seg_ids],
                    "writes_in_order": e["writes_list"], "writes_truncated": e["writes"] > len(e["writes_list"]),
                    "lost_events_between_first_and_last": lost_between})
    return out

def block(text):
    """Top-level envytools block of a lookup name: PGRAPH.GPC_BROADCAST.X -> PGRAPH, PCOPY[0]+0x200 -> PCOPY."""
    if not text:
        return None
    return re.split(r"[.+\[ ]", text, maxsplit=1)[0] or None

def register(chip, address, value=None, sources=("name", "nvdriver", "traces")):
    a = _addr(address)
    r = {"chip": chip, "address": "0x%x" % a}
    if "name" in sources:
        r["name"] = name(chip, a, value)
        r["block"] = block(r["name"])
        r["name_on_other_chips"] = None
        if r["name"] is None:
            # rnndb often stops at Maxwell; the same address on an older chip is a lead, not a name for this chip.
            other = {c: name(c, a) for c in FALLBACK_CHIPS if c.upper() != str(chip).upper()}
            r["name_on_other_chips"] = {c: n for c, n in other.items() if n} or None
            if r["name_on_other_chips"]:
                r["block_on_other_chips"] = block(next(iter(r["name_on_other_chips"].values())))
        r["nvidia_names"] = nvidia_names(a)
    if "nvdriver" in sources:
        r["nvdriver"] = nvdriver_refs(a)
    if "traces" in sources:
        r["traces"] = trace_hits(a, chip)
    return r

def registers(chip, addresses, sources=("name", "traces")):
    """Many addresses at once, with the layer note and the trace metadata given once."""
    out = {"chip": chip, "name_layer": "envytools rnndb (community reverse engineering)",
           "registers": [register(chip, a, None, sources) for a in addresses]}
    if "traces" in sources:
        out["traces"] = traces_meta(chip)
    return out

TSV_COLUMNS = ("address", "name", "block", "name_on_other_chips", "trace", "reads", "writes", "first_line", "first_value",
               "first_mark", "last_line", "last_value", "last_mark", "written_values_in_order", "segments", "stock_symbols")

def rows(result):
    """Flat rows (one per register and trace) of a registers() result, for TSV or a python caller."""
    for r in result["registers"]:
        for t in r.get("traces") or [{}]:
            f, l = t.get("first") or {}, t.get("last") or {}
            yield {"address": r["address"], "name": r.get("name"), "block": r.get("block") or r.get("block_on_other_chips"),
                   "name_on_other_chips": json.dumps(r.get("name_on_other_chips")) if r.get("name_on_other_chips") else "",
                   "trace": t.get("trace", ""), "reads": t.get("reads", ""), "writes": t.get("writes", ""),
                   "first_line": f.get("line", ""), "first_value": f.get("value", ""), "first_mark": f.get("mark", ""),
                   "last_line": l.get("line", ""), "last_value": l.get("value", ""), "last_mark": l.get("mark", ""),
                   "written_values_in_order": ",".join(w["value"] for w in t.get("writes_in_order") or []),
                   "segments": ";".join("%d:%s" % (g["id"], g["stage"]) for g in t.get("segments") or []),
                   "stock_symbols": ",".join(dict.fromkeys(x for g in t.get("segments") or [] for x in g["original_symbols"]))}

def main(argv=None):
    """register CHIP ADDRESS [VALUE] | register CHIP --tsv ADDRESS... (or - to read addresses from stdin)"""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[1] == "--tsv":
        addrs = argv[2:]
        if addrs == ["-"]:
            addrs = sys.stdin.read().split()
        print("\t".join(TSV_COLUMNS))
        for row in rows(registers(argv[0], addrs)):
            print("\t".join(str(row[c]) for c in TSV_COLUMNS))
        return 0
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    print(json.dumps(register(argv[0], argv[1], argv[2] if len(argv) == 3 else None), indent=1))
    return 0

if __name__ == "__main__":
    sys.exit(main())
