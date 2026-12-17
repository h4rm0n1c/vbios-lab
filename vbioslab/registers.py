#!/usr/bin/env python3
"""One register address, three sources: its name, nvdriver's code, and stock BAR0 traces.

    python3 -m vbioslab register CHIP ADDRESS [VALUE]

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
  access. A trace with "Lost N events" marks is incomplete: absence there is not evidence.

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
           "git": "origin/master:reports/original-mmiotrace-b3-first/b3-bar0.txt"}]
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

def _trace_index(t):
    """{offset: [reads, writes, first (kind, value, line, mark), last (kind, value, line), {written values}]}."""
    key = t["name"]
    if key in _trace_cache:
        return _trace_cache[key]
    idx, mark, lost = {}, None, 0
    for n, line in enumerate(_trace_text(t).splitlines(), 1):
        if line.startswith("MARK"):
            text = line.split(None, 2)[2] if len(line.split(None, 2)) > 2 else ""
            m = re.match(r"Lost (\d+) events", text)
            if m:
                lost += int(m.group(1))
            else:
                mark = text
            continue
        p = line.split()
        if len(p) < 3 or p[0] not in ("R", "W"):
            continue
        off, val = int(p[1], 16), int(p[2], 16)
        e = idx.get(off)
        if e is None:
            e = idx[off] = [0, 0, (p[0], val, n, mark), None, {}]
        e[0 if p[0] == "R" else 1] += 1
        e[3] = (p[0], val, n)
        if p[0] == "W" and len(e[4]) < 16:
            e[4][val] = e[4].get(val, 0) + 1
    _trace_cache[key] = (idx, lost)
    return _trace_cache[key]

def trace_hits(address, chip=None):
    out = []
    for t in TRACES:
        if chip and t.get("chip") and t["chip"].upper() != chip.upper():
            continue
        try:
            idx, lost = _trace_index(t)
        except (OSError, FileNotFoundError) as e:
            out.append({"trace": t["name"], "error": str(e)})
            continue
        e = idx.get(address)
        row = {"trace": t["name"], "chip": t.get("chip"), "lost_events": lost}
        if e is None:
            row["accesses"] = 0
        else:
            row.update({"reads": e[0], "writes": e[1],
                        "first": {"kind": e[2][0], "value": "0x%x" % e[2][1], "line": e[2][2], "mark": e[2][3]},
                        "last": {"kind": e[3][0], "value": "0x%x" % e[3][1], "line": e[3][2]},
                        "written_values": {"0x%x" % v: c for v, c in e[4].items()}})
        out.append(row)
    return out

def register(chip, address, value=None, sources=("name", "nvdriver", "traces")):
    a = _addr(address)
    r = {"chip": chip, "address": "0x%x" % a}
    if "name" in sources:
        r["name"] = name(chip, a, value)
        r["name_layer"] = "envytools rnndb (community reverse engineering)"
        if r["name"] is None:
            # rnndb often stops at Maxwell; the same address on an older chip is a lead, not a name for this chip.
            other = {c: name(c, a) for c in FALLBACK_CHIPS if c.upper() != str(chip).upper()}
            r["name_on_other_chips"] = {c: n for c, n in other.items() if n} or None
        r["nvidia_names"] = nvidia_names(a)
    if "nvdriver" in sources:
        r["nvdriver"] = nvdriver_refs(a)
    if "traces" in sources:
        r["traces"] = trace_hits(a, chip)
    return r

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    print(json.dumps(register(argv[0], argv[1], argv[2] if len(argv) == 3 else None), indent=1))
    return 0

if __name__ == "__main__":
    sys.exit(main())
