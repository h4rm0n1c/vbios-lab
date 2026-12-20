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
- falcon_names: for the PMU/PDAEMON Falcon block (0x10a000+offset), a separate attributed list of Falcon
  register names from explicit public/community sources (envytools, NVIDIA headers, libtegra/Switchbrew,
  nvdriver), each with source, licence, version, applicability, confidence, evidence status and fields.
  It never overwrites `name`; conflicting names and bitfields are both kept (falcon_registers.py).
- nvdriver: one cached literal index from `git grep` of src and kernel-open at a fixed revision (default
  origin/master); tools/tests are opt-in. Hits are text matches, so a constant that equals the address may appear.
- traces: per stock BAR0 trace (format `R|W <bar0 offset> <value> <time>` plus `MARK <time> <text>`), the reads and
  writes of the address, first and last values, the distinct written values and the MARK in force at the first
  access, and the attributed trace segments (stage, stock symbols, confidence, nvdriver status) from nvdriver's
  reports/original-trace-b3-segment-map.json (tools/map_trace_segments.py). A trace with "Lost N events" marks is incomplete: absence there is not evidence.

Configuration: environment variables, else ~/.config/vbios-lab/config.json (VBIOSLAB_CONFIG names another file):
VBIOSLAB_ENVYTOOLS / "envytools" (envytools source tree with build/), VBIOSLAB_NVDRIVER / "nvdriver" (nvdriver
checkout, for references and the git-stored traces), VBIOSLAB_SWREF / "swref" (open-gpu-kernel-modules
src/common/inc/swref/published), VBIOSLAB_NVDRIVER_REV / "nvdriver_rev", VBIOSLAB_TRACES / "traces" (JSON list of
{"name", "chip", "path"} or {"name", "chip", "git": "REV:PATH"} added to the built-in list). A source that is not
configured is reported as such; nothing else fails.
"""
import collections, gzip, hashlib, json, os, re, subprocess, sys
import falcon_registers

HOME = os.path.expanduser("~")
CONFIG_FILE = os.environ.get("VBIOSLAB_CONFIG", os.path.join(HOME, ".config", "vbios-lab", "config.json"))

def _config():
    """Optional local paths: {"envytools": DIR, "nvdriver": DIR, "swref": DIR, "nvdriver_rev": REV, "traces": [...]}."""
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

_CFG = _config()

def _path(env, key):
    v = os.environ.get(env) or _CFG.get(key)
    return os.path.expanduser(v) if v else None

ENVY = _path("VBIOSLAB_ENVYTOOLS", "envytools")
NVDRIVER = _path("VBIOSLAB_NVDRIVER", "nvdriver")
NVDRIVER_REV = os.environ.get("VBIOSLAB_NVDRIVER_REV") or _CFG.get("nvdriver_rev") or "origin/master"
TRACES = [{"name": "v100-sxm2-b3-stock-580", "chip": "GV100",
           "git": "origin/master:reports/original-mmiotrace-b3-first/b3-bar0.txt",
           "segments_git": "origin/master:reports/original-trace-b3-segment-map.json"}]
TRACES += _CFG.get("traces", []) + json.loads(os.environ.get("VBIOSLAB_TRACES", "[]"))
SWREF = _path("VBIOSLAB_SWREF", "swref")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
MAX_REFS = 40
MAX_REFS_LIMIT = 1000  # largest nvdriver_limit; a page that is still too large is read with reply_part
FALLBACK_CHIPS = ("GV100", "GP104", "GP100", "GM204", "GM107", "GK104")

def _addr(a):
    return int(a, 0) if isinstance(a, str) else int(a)

def name(chip, address, value=None):
    """envytools lookup text, or None when rnndb has no name for the address."""
    if not ENVY:
        return {"error": "envytools not configured (VBIOSLAB_ENVYTOOLS or \"envytools\" in %s)" % CONFIG_FILE}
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
        # os.walk() of a missing directory yields nothing; that is missing evidence, not "NVIDIA publishes no name".
        if SWREF and not os.path.isdir(SWREF):
            raise FileNotFoundError(f"configured swref directory does not exist: {SWREF}")
        index, headers = {}, 0
        for root, _dirs, files in (os.walk(SWREF) if SWREF else ()):
            for fn in files:
                if fn.endswith(".h"):
                    headers += 1
                    path = os.path.join(root, fn)
                    with open(path, errors="replace") as f:
                        for m in _REG.finditer(f.read()):
                            index.setdefault(int(m.group(2), 16), set()).add(
                                (m.group(1), os.path.relpath(path, SWREF)))
        if SWREF and not index:
            raise FileNotFoundError(f"configured swref directory {SWREF} has no register defines "
                                    f"({headers} .h files); expected open-gpu-kernel-modules src/common/inc/swref/published")
        _swref = index
    return [{"name": n, "header": h} for n, h in sorted(_swref.get(address, ()), key=lambda x: (x[1], x[0]))]

def literal_pattern(address):
    """PCRE for a hex literal equal to address: any leading zeros, any underscores, any case."""
    digits = "%x" % address
    body = "_?".join(digits)
    return r"(?i)\b0x[0_]*" + body + r"\b"

_nvref_cache = {}

def _nvdriver_index(rev, include_tools_tests=False):
    if not NVDRIVER:
        return None
    resolved = subprocess.run(["git", "-C", NVDRIVER, "rev-parse", "--verify", rev + "^{commit}"],
                              capture_output=True, text=True, timeout=30)
    if resolved.returncode:
        raise RuntimeError("nvdriver revision %r could not be resolved (git exit %d): %s" %
                           (rev, resolved.returncode, resolved.stderr.strip()))
    commit = resolved.stdout.strip()
    key = (commit, include_tools_tests)
    if key in _nvref_cache: return _nvref_cache[key]
    paths = ["src", "kernel-open"] + (["tools", "tests"] if include_tools_tests else [])
    pat = r"(?i)\b0x[0-9a-f]+(?:_[0-9a-f]+)*\b"
    out = subprocess.run(["git", "-C", NVDRIVER, "grep", "-n", "-i", "-P", "-I", "-e", pat,
                          commit, "--", *paths], capture_output=True, text=True, timeout=120)
    if out.returncode not in (0, 1):
        raise RuntimeError("nvdriver git grep failed at %s (git exit %d): %s" % (commit, out.returncode, out.stderr.strip()))
    idx = {}
    for line in out.stdout.splitlines():
        parts = line[len(commit) + 1:].split(":", 2)
        if len(parts) != 3: continue
        path, lineno, source_line = parts
        kind = "src" if path.startswith("src/") else "kernel" if path.startswith("kernel-open/") else "tool" if path.startswith("tools/") else "test"
        for match in re.finditer(r"(?i)\b0x[0-9a-f]+(?:_[0-9a-f]+)*\b", source_line):
            lit = match.group(0)
            try: value = int(lit.replace("_", ""), 16)
            except ValueError: continue
            idx.setdefault(value, []).append({"kind": kind, "path": path, "line": int(lineno), "literal": lit,
                                              "text": source_line[:220]})
    idx["_resolved_commit"] = commit
    _nvref_cache[key] = idx
    return idx

def nvdriver_refs(address, rev=None, limit=MAX_REFS, include_tools_tests=False, literal_index=None, offset=0):
    rev = rev or NVDRIVER_REV
    index = literal_index if literal_index is not None else _nvdriver_index(rev, include_tools_tests)
    if isinstance(index, dict) and index.get("_error"):
        return {"evidence_status": "not_available", "reason": index["_error"]}
    if index is None:
        return {"evidence_status": "not_available", "reason": "nvdriver not configured (VBIOSLAB_NVDRIVER or \"nvdriver\" in %s)" % CONFIG_FILE}
    hits = index.get(address, [])
    lines = ["%s:%d:%s" % (h["path"], h["line"], h["text"]) for h in hits]
    files = {}
    for l in lines:
        f = l.split(":", 1)[0]
        files[f] = files.get(f, 0) + 1
    return {"rev": index.get("_resolved_commit", rev), "count": len(lines), "files": dict(sorted(files.items(), key=lambda kv: -kv[1])),
            "evidence_status": "found" if lines else "not_found", "scope": "nvdriver src and kernel-open" + (" plus tools/tests" if include_tools_tests else ""),
            "lines": [dict(h, text=("%s:%d:%s" % (h["path"], h["line"], h["text"]))[:220]) for h in hits[offset:offset + limit]],
            **_refs_page(len(lines), offset, limit)}


def _refs_page(total, offset, limit):
    """Paging of nvdriver reference lines: every line is reachable with nvdriver_offset/nvdriver_limit."""
    end = min(total, offset + limit)
    nxt = end if end < total else None
    page = {"offset": offset, "returned": max(0, end - offset), "next_offset": nxt, "truncated": nxt is not None}
    if nxt is not None:
        page["more"] = "%d more lines: repeat with nvdriver_offset=%d (nvdriver_limit up to %d per call)" % (
            total - end, nxt, MAX_REFS_LIMIT)
    return page

_trace_cache = {}

def _trace_text(t):
    if "path" in t:
        path = os.path.expanduser(t["path"])
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", errors="replace") as f:
            return f.read()
    if not NVDRIVER:
        raise FileNotFoundError("trace %s is stored in nvdriver, which is not configured" % t["name"])
    out = subprocess.run(["git", "-C", NVDRIVER, "show", t["git"]], capture_output=True, text=True, timeout=120)
    if out.returncode:
        raise FileNotFoundError(t["git"])
    return out.stdout

MAX_WRITES = None

def _trace_index(t):
    """(index, meta). index: {offset: {"reads", "writes", "first", "last", "writes_list"}}, where first/last are
    {kind, value, line, mark} and writes_list the first MAX_WRITES writes in order. meta: line count, accesses and
    contiguous spans of "Lost N events" marks."""
    key = (t["name"], t.get("path"), t.get("git"))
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
        if t.get("format") == "qemu-vfio":
            q = re.search(r"vfio_region_(read|write)\s+\([^)]*:region0\+0x([0-9a-fA-F]+),\s*(?:(0x[0-9a-fA-F]+),\s*)?(\d+)\)(?:\s*=\s*(0x[0-9a-fA-F]+))?", line)
            if not q:
                continue
            kind, off = ("R" if q.group(1) == "read" else "W"), int(q.group(2), 16)
            val = int(q.group(3) or q.group(5), 16)
            width = int(q.group(4))
        else:
            if len(p) < 3 or p[0] not in ("R", "W"):
                continue
            kind, off, val, width = p[0], int(p[1], 16), int(p[2], 16), None
        accesses += 1
        ev = {"kind": kind, "value": "0x%x" % val, "line": n, "mark": mark}
        if width is not None: ev["width"] = width
        e = idx.get(off)
        if e is None:
            e = idx[off] = {"reads": 0, "writes": 0, "first": ev, "last": ev, "first_read": None, "accesses_list": [], "writes_list": []}
        e["reads" if kind == "R" else "writes"] += 1
        e["last"] = ev
        if kind == "R" and e["first_read"] is None: e["first_read"] = ev
        e["accesses_list"].append(ev)
        if kind == "W":
            e["writes_list"].append({"line": n, "value": ev["value"], "mark": mark})
    spans = []
    for item in lost:
        if spans and item["line"] == spans[-1]["last_line"] + 1:
            spans[-1]["last_line"] = item["line"]
            spans[-1]["lost"] += item["lost"]
            spans[-1]["marks"].append({"line": item["line"], "mark": item["mark"], "lost": item["lost"]})
        else:
            spans.append({"first_line": item["line"], "last_line": item["line"],
                          "marks": [{"line": item["line"], "mark": item["mark"], "lost": item["lost"]}],
                          "lost": item["lost"]})
    meta = {"lines": n, "accesses": accesses, "segments_attributed": len(_segments(t)), "lost_events": sum(x["lost"] for x in lost), "lost_marks": spans}
    _trace_cache[key] = (idx, meta)
    return _trace_cache[key]

_segment_cache = {}

def _segments(t):
    """Attributed line ranges of a trace (nvdriver tools/map_trace_segments.py output), or []."""
    key = (t["name"], t.get("path"), t.get("segments_git"))
    if key not in _segment_cache:
        segs = []
        if t.get("segments_git") and NVDRIVER:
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
    """Per trace (once, not per register): line/access counts and contiguous lost-event spans."""
    out = []
    for t in TRACES:
        if chip and t.get("chip") and t["chip"].upper() != chip.upper():
            continue
        try:
            out.append({"trace": t["name"], "chip": t.get("chip"), **_trace_index(t)[1]})
        except (OSError, subprocess.SubprocessError) as e:
            out.append({"trace": t["name"], "error": str(e)})
    return out

def trace_first_reads(trace):
    """Return offset -> first-read value and source line from one configured trace."""
    matches = [t for t in TRACES if t["name"] == trace]
    if len(matches) != 1:
        raise ValueError("trace %r is not uniquely configured" % trace)
    t = matches[0]
    idx, _meta = _trace_index(t)
    return {off: {"value": int(row["first_read"]["value"], 16), "line": row["first_read"]["line"]}
            for off, row in idx.items() if row.get("first_read") is not None}

def _matches(record, value):
    role, data = record.get("role"), record.get("data")
    if role == "masked write":
        mask = record.get("mask")
        if mask is None or data is None: return False
        controlled = (~mask | data) & 0xffffffff
        return (value & controlled) == (data & controlled)
    if role in ("strap-indexed write", "strap-selected write"):
        for item in record.get("strap_values", []):
            if value == item["value"]: return item["strap_index"]
        vals = data if isinstance(data, list) else []
        return next((i for i, v in enumerate(vals) if value == v), None)
    if role in ("write", "sequence write"):
        vals = data if isinstance(data, list) else [data]
        return True if value in vals else False
    return False

REGISTER_SUMMARY_RULE = (
    "One row per static record and trace; a register can have several records, so several rows. row_counts: rows "
    "per status. registers_with_status: per status, the registers with at least one row of that status (a register "
    "with rows of two statuses is counted under both, so these do not sum to registers_total). register_status_sets: "
    "each register counted once under the exact set of statuses of its rows, joined with '+' in sorted order (for "
    "example 'written_diff+written_match': one record's operand was written and another's was not); these sum to "
    "registers_total. by_block_status_sets: the same per 4 KiB block. register_overlaps: registers with both a matching "
    "and a differing write, with only matching rows, and with a differing write and no match. mixed_registers: every "
    "register whose rows have more than one status, with each status. No status is ranked above another or omitted.")
STATUS_LEGEND = {
    "written_match": "at least one observed write to the register satisfies this record's operand (masked writes: "
                     "the bits the mask controls); not necessarily the first or last write: compare "
                     "first_observed_write with first_matching_write",
    "written_diff": "the register was written, but no observed write satisfies this record's operand",
    "written_unconstrained": "the record constrains no bit (R = (R & 0xffffffff) | 0); any observed write agrees, "
                             "which says nothing",
    "read_only": "the register was read and never written in the trace",
    "not_seen": "the register was neither read nor written in the trace",
    "partial": "the trace lost events, so absence or difference is not evidence; status_before_loss gives the "
               "status without that caveat",
    "not_statically_comparable_copy": "COPY record: the value comes from another register at run time",
    "not_statically_comparable_nv_copy": "NV_COPY record: the value comes from another register at run time",
    "not_statically_comparable_add": "ADD record: the value depends on the register's run-time contents",
}
ROWS_SHA256_SCHEME = ("SHA-256 of the compact JSON (separators ',' and ':', keys in reply order) of the list of every "
                      "comparison row from offset 0 to rows_total, in order: join the JSON rows of all pages and "
                      "hash; the same for every page and for format=tsv (it covers the JSON rows)")


def compare_initregs(records, chip, trace=None, image_identity=None, offset=0, limit=100):
    """Compare static firmware write operands with observed trace writes; never executes firmware semantics."""
    traces = [t for t in TRACES if t.get("chip") and chip and t["chip"].upper() == chip.upper()]
    if trace:
        traces = [t for t in traces if t["name"] == trace or t.get("path") == trace]
        if not traces and os.path.isfile(os.path.expanduser(trace)):
            traces = [{"name": os.path.basename(trace), "chip": chip, "path": os.path.expanduser(trace)}]
        if not traces: raise ValueError("trace %r is not configured for chip %s; valid traces: %s" % (trace, chip, ", ".join(t["name"] for t in TRACES)))
    if not traces:
        raise ValueError("no configured trace for chip %s; valid trace chips: %s" % (chip, ", ".join(sorted({t.get("chip", "unknown") for t in TRACES}))))
    image_identity = image_identity or {"chip": chip, "board": None}
    mismatches = [t for t in traces if t.get("chip") and image_identity.get("chip") and t["chip"].upper() != image_identity["chip"].upper()]
    requested_mismatch = bool(chip and image_identity.get("chip") and chip.upper() != image_identity["chip"].upper())
    rows = []
    for rec in records:
        if not ("write" in rec.get("role", "") or rec.get("role") in ("copy", "NV_COPY", "add")) or rec.get("register") is None: continue
        for t in traces:
            idx, meta = _trace_index(t)
            hit = idx.get(rec["register"], {"reads": 0, "writes": 0, "writes_list": []})
            written = hit["writes_list"]
            matched = []
            for ev in written:
                m = _matches(rec, int(ev["value"], 16))
                if m is True or (isinstance(m, int) and not isinstance(m, bool)): matched.append((ev, m))
            if rec.get("role") in ("copy", "NV_COPY", "add"):
                status = {"copy": "not_statically_comparable_copy", "NV_COPY": "not_statically_comparable_nv_copy", "add": "not_statically_comparable_add"}[rec.get("role")]
                matched = []
            unconstrained = (rec.get("role") == "masked write" and rec.get("mask") is not None
                             and rec.get("data") is not None and ((~rec["mask"] | rec["data"]) & 0xffffffff) == 0)
            if rec.get("role") in ("copy", "NV_COPY", "add"):
                ev, strap_match = None, None
            elif matched and unconstrained:
                # R = (R & 0xffffffff) | 0 constrains no bit: every observed value agrees, which says nothing.
                status = "written_unconstrained"
                ev, strap_match = matched[0]
            elif matched:
                status = "written_match"
                ev, strap_match = matched[0]
            elif hit["writes"]:
                status = "written_diff"; ev = None; strap_match = None
            elif hit["reads"]:
                status = "read_only"; ev = None; strap_match = None
            else:
                status = "not_available" if meta["lost_events"] else "not_seen"; ev = None; strap_match = None
            first_observed = written[0] if written else None
            seg = segment_at(t, ev["line"]) if ev else None
            observed_seg = segment_at(t, first_observed["line"]) if first_observed else None
            loss_spans = []
            if meta["lost_events"] and status in ("written_diff", "read_only", "not_seen", "not_available"):
                status_before_loss = "not_seen" if status == "not_available" else status
                status = "partial"
                loss_spans = meta["lost_marks"]
            basis = ("identity masked operation; any observed value is consistent" if rec.get("role") == "masked write"
                     and rec.get("mask") == 0xffffffff and rec.get("data") == 0 else None)
            row = {"static_firmware_evidence": {k: rec.get(k) for k in ("kind", "index", "offset", "opcode", "role", "register", "mask", "data", "source_register", "strap_values") if k in rec},
                   "observed_trace": {"trace": t["name"], "status": status, "reads": hit["reads"], "writes": hit["writes"],
                                      "first_matching_write": ev, "segment": seg, "first_observed_write": first_observed,
                                      "first_observed_segment": observed_seg,
                                      "trace_lost_events": meta["lost_events"],
                                      "lost_event_spans_before_possible_use": loss_spans,
                                      **({"status_before_loss": status_before_loss} if loss_spans else {}),
                                      **({"comparison_basis": basis} if basis else {})},
                   "inference": "static write expectation compared with observed BAR0 trace"}
            if strap_match is not None: row["observed_trace"]["matched_strap_index"] = strap_match
            rows.append(row)
    # Per-register summary. No status outranks another: a register with several records keeps every status its
    # rows have (REGISTER_SUMMARY_RULE). The registers' status sets partition the distinct registers.
    grouped = collections.defaultdict(set)
    row_counts = collections.defaultdict(collections.Counter)
    for row in rows:
        trace_name, status = row["observed_trace"]["trace"], row["observed_trace"]["status"]
        grouped[(trace_name, row["static_firmware_evidence"]["register"])].add(status)
        row_counts[trace_name][status] += 1
    with_status = collections.defaultdict(collections.Counter)
    status_sets = collections.defaultdict(collections.Counter)
    block_sets = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    mixed = collections.defaultdict(dict)
    overlaps = collections.defaultdict(lambda: dict.fromkeys(
        ("matching_and_differing_write", "matching_write_only", "differing_write_without_match"), 0))
    for (trace_name, reg), statuses in sorted(grouped.items()):
        key = "+".join(sorted(statuses))
        with_status[trace_name].update(statuses)
        status_sets[trace_name][key] += 1
        block_sets[trace_name]["0x%06x" % (reg & ~0xfff)][key] += 1
        if len(statuses) > 1:
            mixed[trace_name]["0x%x" % reg] = sorted(statuses)
        o = overlaps[trace_name]
        o["matching_and_differing_write"] += {"written_match", "written_diff"} <= statuses
        o["matching_write_only"] += statuses == {"written_match"}
        o["differing_write_without_match"] += "written_diff" in statuses and "written_match" not in statuses
    total = len(rows)
    # One hash over every row of the comparison in order, so a client joining pages can check it has them all.
    rows_sha256 = hashlib.sha256(json.dumps(rows, separators=(",", ":"), default=str, allow_nan=False)
                                 .encode()).hexdigest()
    rows = rows[offset:offset + limit]
    return {"chip": chip, "image_identity": image_identity,
            "identity_status": "cross_chip" if (mismatches or requested_mismatch) else "matched_chip_board_unverified",
            "identity_note": ("Cross-chip comparison refused: image chip %s, requested chip %s" % (image_identity.get("chip"), chip)) if requested_mismatch else (("Cross-chip comparison: image chip %s, trace chip(s) %s" % (image_identity.get("chip"), ", ".join(t.get("chip", "unknown") for t in mismatches))) if mismatches else "Chip identities match; trace board identity is not configured, so board match is unverified"),
            "trace_provenance": [{"name": t["name"], "chip": t.get("chip"), "resolved_commit": _trace_commit(t),
                                  **({"source_sha256": _trace_digest(t)} if t.get("path") else {})} for t in traces],
            "evidence_status": "partial" if meta_has_losses(traces) else "found",
            "rows_total": total, "offset": offset, "limit": limit, "next_offset": offset + limit if offset + limit < total else None,
            "rows_sha256": rows_sha256, "rows_sha256_scheme": ROWS_SHA256_SCHEME,
            "evidence_layers": {"static_firmware_evidence": "script operands only; not execution",
            "observed_trace": "stock BAR0 trace events", "inference": "comparison rule per opcode role"},
            "rows": rows,
            "row_counts": {t: dict(sorted(c.items())) for t, c in row_counts.items()},
            "registers_total": {t: sum(c.values()) for t, c in status_sets.items()},
            "registers_with_status": {t: dict(sorted(c.items())) for t, c in with_status.items()},
            "register_status_sets": {t: dict(sorted(c.items())) for t, c in status_sets.items()},
            "register_overlaps": {t: overlaps[t] for t in status_sets},
            "mixed_registers": {t: mixed.get(t, {}) for t in status_sets},
            "by_block_status_sets": {t: {b: dict(sorted(c.items())) for b, c in sorted(blocks.items())}
                                     for t, blocks in block_sets.items()},
            "register_summary_rule": REGISTER_SUMMARY_RULE, "status_legend": STATUS_LEGEND}

def _trace_commit(t):
    ref = t.get("git", "").split(":", 1)[0]
    if not ref or not NVDRIVER:
        return None
    try:
        p = subprocess.run(["git", "-C", NVDRIVER, "rev-parse", ref], capture_output=True, text=True, timeout=10)
        return p.stdout.strip() if p.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None

def _trace_digest(t):
    digest = hashlib.sha256()
    with open(os.path.expanduser(t["path"]), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def meta_has_losses(traces):
    return any(_trace_index(t)[1].get("lost_events", 0) for t in traces)

def trace_hits(address, chip=None, trace=None, query="all"):
    """Per trace: the same keys whether or not the address was accessed (zeros and nulls when it was not)."""
    out = []
    for t in TRACES:
        if chip and t.get("chip") and t["chip"].upper() != chip.upper():
            continue
        if trace and t["name"] != trace:
            continue
        try:
            idx, meta = _trace_index(t)
        except (OSError, subprocess.SubprocessError) as e:
            out.append({"trace": t["name"], "error": str(e)})
            continue
        e = idx.get(address) or {"reads": 0, "writes": 0, "first": None, "last": None, "first_read": None, "accesses_list": [], "writes_list": []}
        lost_between = None
        if e["first"]:
            lost_between = sum(x["lost"] for x in meta["lost_marks"] if e["first"]["line"] < x["first_line"] <= e["last"]["line"])
        seg_ids = []
        for ev in [e["first"], *e["writes_list"], e["last"]]:
            g = ev and segment_at(t, ev["line"])
            if g and g["id"] not in seg_ids:
                seg_ids.append(g["id"])
        out.append({"trace": t["name"], "chip": t.get("chip"), "reads": e["reads"], "writes": e["writes"], "first": e["first"], "first_read": e["first_read"], "last": e["last"],
                    "segments": [g for g in _segments(t) if g["id"] in seg_ids],
                    "writes_in_order": e["writes_list"], "writes_truncated": e["writes"] > len(e["writes_list"]),
                    "accesses": ([e["first_read"]] if query == "first_read" and e["first_read"] else
                                 e["accesses_list"] if query == "all_access" else []),
                    "lost_events_between_first_and_last": lost_between})
    return out

def block(text):
    """Top-level envytools block of a lookup name: PGRAPH.GPC_BROADCAST.X -> PGRAPH, PCOPY[0]+0x200 -> PCOPY."""
    if not text:
        return None
    return re.split(r"[.+\[ ]", text, maxsplit=1)[0] or None

def _check_trace_name(trace):
    """An unknown trace name is a caller error listing the valid names, never an empty or not_available answer."""
    if trace and not any(t.get("name") == trace for t in TRACES):
        raise ValueError("unknown trace %r; configured traces: %s" % (trace, ", ".join(t["name"] for t in TRACES) or "none"))

def register(chip, address, value=None, sources=("name", "nvdriver", "traces"), include_tools_tests=False, literal_index=None, trace=None, query="all", nvdriver_offset=0, nvdriver_limit=MAX_REFS):
    a = _addr(address)
    r = {"chip": chip, "address": "0x%x" % a}
    if "name" in sources:
        try:
            found = name(chip, a, value)
        except (OSError, subprocess.SubprocessError) as e:
            found = {"error": "envytools lookup failed: %s" % e}
        if isinstance(found, dict):  # envytools not configured or not built
            r.update(name=None, name_error=found["error"], block=None, name_on_other_chips=None)
            r["name_evidence_status"] = "not_available"
            r["name_evidence_reason"] = found["error"]
        else:
            r["name"] = found
            r["block"] = block(found)
            r["name_on_other_chips"] = None
            r["name_evidence_status"] = "found" if found else "not_found"
            if not found: r["name_evidence_scope"] = "envytools rnndb for requested chip and configured fallback chips"
        if r["name"] is None and "name_error" not in r:
            # rnndb often stops at Maxwell; the same address on an older chip is a lead, not a name for this chip.
            other = {c: name(c, a) for c in FALLBACK_CHIPS if c.upper() != str(chip).upper()}
            r["name_on_other_chips"] = {c: n for c, n in other.items() if n} or None
            if r["name_on_other_chips"]:
                r["block_on_other_chips"] = block(next(iter(r["name_on_other_chips"].values())))
        try:
            r["nvidia_names"] = nvidia_names(a)
            swref_error = None
        except OSError as e:
            r["nvidia_names"] = []
            swref_error = str(e)
        if not SWREF or swref_error:
            r["nvidia_names_evidence_status"] = "not_available"
            r["nvidia_names_evidence_reason"] = swref_error or "swref is not configured"
        else:
            r["nvidia_names_evidence_status"] = "found" if r["nvidia_names"] else "not_found"
            if not r["nvidia_names"]: r["nvidia_names_evidence_scope"] = "configured NVIDIA swref headers"
        fn = falcon_registers.falcon_names(a)
        if fn is not None:
            r["falcon_names"] = fn
    if "nvdriver" in sources:
        try:
            r["nvdriver"] = nvdriver_refs(a, include_tools_tests=include_tools_tests, literal_index=literal_index,
                                          offset=nvdriver_offset, limit=nvdriver_limit)
        except (OSError, subprocess.SubprocessError, RuntimeError) as e:
            r["nvdriver"] = {"evidence_status": "not_available", "reason": str(e)}
        if r["nvdriver"].get("evidence_status") == "not_available":
            r["nvdriver_semantic"] = {"evidence_status": "not_available", "reason": r["nvdriver"].get("reason", "nvdriver source unavailable")}
        else:
            try:
                import semantic  # named constants, BASE + OFFSET, strides/helpers; kept apart from literal hits
                sem_index = semantic.build(rev=r["nvdriver"].get("rev", NVDRIVER_REV))
                sem = semantic.references(a, index=sem_index, include_tests=include_tools_tests)
                sem["evidence_status"] = "found" if sem.get("count") else "not_found"
                sem["scope"] = "nvdriver semantic constants, offsets and bounded stride/helper analysis at " + str(sem.get("commit"))
                r["nvdriver_semantic"] = sem
            except (FileNotFoundError, OSError, subprocess.SubprocessError, RuntimeError) as e:
                r["nvdriver_semantic"] = {"evidence_status": "not_available", "reason": str(e)}
    if "traces" in sources:
        _check_trace_name(trace)
        r["traces"] = trace_hits(a, chip, trace, query)
        if any(t.get("error") for t in r["traces"]):
            r["traces_evidence_status"] = "not_available"
            r["traces_evidence_reason"] = "; ".join(t["error"] for t in r["traces"] if t.get("error"))
        else:
            hits = any(t.get("reads", 0) or t.get("writes", 0) for t in r["traces"])
            r["traces_evidence_status"] = "found" if hits else "not_found"
            if not hits: r["traces_evidence_scope"] = "matching configured trace(s) for requested chip"
    return r

def registers(chip, addresses, sources=("name", "traces"), include_tools_tests=False, trace=None, query="all", nvdriver_offset=0, nvdriver_limit=MAX_REFS):
    """Many addresses at once, with the layer note and the trace metadata given once."""
    try:
        literal_index = _nvdriver_index(NVDRIVER_REV, include_tools_tests) if "nvdriver" in sources else None
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        literal_index = {"_error": str(e)}
    if "traces" in sources:
        _check_trace_name(trace)
    out = {"chip": chip, "name_layer": "envytools rnndb (community reverse engineering)",
           "registers": [register(chip, a, None, sources, include_tools_tests, literal_index, trace, query,
                                           nvdriver_offset, nvdriver_limit) for a in addresses]}
    if "name" in sources:
        out["falcon_name_layer"] = falcon_registers.LAYER_NOTE
    if "traces" in sources:
        out["traces"] = traces_meta(chip)
    return out

TSV_COLUMNS = ("address", "name", "block", "block_on_other_chips", "name_on_other_chips", "trace", "reads", "writes", "first_line", "first_value",
               "first_mark", "last_line", "last_value", "last_mark", "written_values_in_order", "segments", "stock_symbols")

def rows(result):
    """Flat rows (one per register and trace) of a registers() result, for TSV or a python caller."""
    for r in result["registers"]:
        for t in r.get("traces") or [{}]:
            f, l = t.get("first") or {}, t.get("last") or {}
            yield {"address": r["address"], "name": r.get("name"), "block": r.get("block"),
                   "block_on_other_chips": r.get("block_on_other_chips"),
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
