#!/usr/bin/env python3
"""One register address, three sources: its name, nvdriver's code, and stock BAR0 traces.

    python3 -m vbioslab register CHIP ADDRESS [VALUE]
    python3 -m vbioslab register CHIP --tsv ADDRESS... | -      many addresses, one TSV row per register and trace
    from python3: sys.path.insert(0, "<vbios-lab>/vbioslab"); import registers; registers.registers("GV100", [...])

- name: envytools `lookup -a CHIP ADDRESS [VALUE]` over rnndb (layer "envytools says": community reverse
  engineering, not NVIDIA). With a value, lookup also names the fields. An address rnndb does not know comes back
  as `null`.
- nvidia_names: the NVIDIA-published names at the address in open-gpu-kernel-modules
  src/common/inc/swref/published, split into names from headers of the requested chip's family directory and all
  other headers (other chips, NVSwitch, bridges, display classes, nv_ref.h). Each name carries its family and chip
  directory and `address_space`: whether the header declares a device range (`/* RW--D */`) that holds the address.
  A name from another directory or outside a device range is not a name for this chip's BAR0. Sparse before Turing.
- chip: must be an envytools rnndb chipset variant, an NVIDIA swref chip directory or the chip of a configured
  trace (valid_chips()); anything else is an error that lists them. A chip that rnndb does not know gets no rnndb
  name (`not_available`), as `lookup` would decode it with no chip variant.
- falcon_names: for the PMU/PDAEMON Falcon block (0x10a000+offset), a separate attributed list of Falcon
  register names from explicit public/community sources (envytools, NVIDIA headers, libtegra/Switchbrew,
  nvdriver), each with source, licence, version, applicability, confidence, evidence status and fields.
  It never overwrites `name`; conflicting names and bitfields are both kept (falcon_registers.py).
- nvdriver: one cached literal index from `git grep` of every file under src/ and kernel-open/ at a fixed revision
  (default origin/master); this includes test, fixture, vector and documentation files inside src/ (counted per
  file class in `by_file_class`); the top-level tools/ and tests/ directories are opt-in. One row per source line
  with `occurrences` (literal tokens equal to the address on that line); text is cut at TEXT_MAX characters with
  `text_truncated`. Hits are text matches, so any constant that equals the address appears. nvdriver_semantic
  rows are candidates from text analysis, never confirmed references.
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
import pmu_images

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
TEXT_MAX = 220  # characters of a source line kept in an nvdriver row; longer lines carry text_truncated
# swref family directories of GPU chips, and the chip-name prefix of each family.
GPU_FAMILIES = {"GK": "kepler", "GM": "maxwell", "GP": "pascal", "GV": "volta", "TU": "turing", "GA": "ampere",
                "AD": "ada", "GH": "hopper", "GB": "blackwell", "GR": "rubin", "T23": "t23x"}
OTHER_SWREF_DIRS = {"nvswitch": "nvswitch", "br03": "pcie_bridge", "br04": "pcie_bridge", "pcie_switch": "pcie_bridge",
                    "disp": "display_class"}

def _addr(a):
    return int(a, 0) if isinstance(a, str) else int(a)

def chip_family(chip):
    """swref family directory of a chip name (GM107 -> maxwell), or None (pre-Kepler or unknown prefix)."""
    c = str(chip or "").upper()
    for prefix in sorted(GPU_FAMILIES, key=len, reverse=True):
        if c.startswith(prefix):
            return GPU_FAMILIES[prefix]
    return None

def rnndb_chips():
    """Chipset variants of the configured envytools rnndb (build/rnndb-generated/nvchipsets.xml), or None."""
    if not ENVY:
        return None
    try:
        with open(os.path.join(ENVY, "build", "rnndb-generated", "nvchipsets.xml")) as f:
            return re.findall(r'<value\b[^>]*\bname="([^"]+)"', f.read()) or None
    except OSError:
        return None

def swref_chips():
    """Chip directories of the configured swref tree (maxwell/gm107 -> GM107), or None."""
    if not SWREF or not os.path.isdir(SWREF):
        return None
    out = []
    for fam in GPU_FAMILIES.values():
        d = os.path.join(SWREF, fam)
        if os.path.isdir(d):
            out += [c.upper() for c in os.listdir(d) if os.path.isdir(os.path.join(d, c))]
    return sorted(out) or None

def valid_chips():
    """{source: chip names, or None when that source is not available}: the chips nv_register can answer for."""
    return {"envytools_rnndb": rnndb_chips(), "nvidia_swref": swref_chips(),
            "configured_traces": sorted({t["chip"].upper() for t in TRACES if t.get("chip")}) or None}

def check_chip(chip):
    """An unknown chip is a caller error listing the valid chips (never a name, never an empty trace answer).
    The rnndb chipset list is the broad one; without it (envytools not configured or rnndb-generated not built) the
    swref and trace lists alone would refuse real chips, so a chip in neither is accepted unchecked and the
    returned note ({"evidence_status": "not_available", "reason"}) goes into the reply as `chip_check`. Every source
    then still reports its own status (no rnndb name, no covering trace)."""
    lists = valid_chips()
    if str(chip).upper() in {c.upper() for v in lists.values() if v for c in v}:
        return None
    if lists["envytools_rnndb"] is None:
        return {"evidence_status": "not_available",
                "reason": "chip %s not checked: the envytools rnndb chipset list is not available (envytools not "
                          "configured or build/rnndb-generated/nvchipsets.xml missing), and it is in neither the swref "
                          "chip directories nor the configured trace chips" % chip}
    raise ValueError("unknown chip %r; valid chips are the envytools rnndb chipset variants, NVIDIA swref chip "
                     "directories and configured trace chips: %s" % (chip, "; ".join(
                         "%s: %s" % (k, ", ".join(v) if v else "not available") for k, v in lists.items())))

def name(chip, address, value=None):
    """envytools lookup text, or None when rnndb has no name for the address."""
    if not ENVY:
        return {"error": "envytools not configured (VBIOSLAB_ENVYTOOLS or \"envytools\" in %s)" % CONFIG_FILE}
    exe = os.path.join(ENVY, "build", "rnn", "lookup")
    if not os.path.exists(exe):
        return {"error": "envytools lookup not built at %s" % exe}
    variants = rnndb_chips()
    if variants is not None and str(chip).upper() not in {v.upper() for v in variants}:
        return {"error": "envytools rnndb has no chipset variant %s, so it gives no name for this chip (lookup would "
                         "decode the address with no chip variant); its newest variants are %s" % (chip, ", ".join(variants[-5:]))}
    env = dict(os.environ, RNN_PATH="%s:%s" % (os.path.join(ENVY, "rnndb"), os.path.join(ENVY, "build", "rnndb-generated")))
    args = [exe, "-a", chip, "%x" % address] + ([] if value is None else ["%x" % _addr(value)])
    out = subprocess.run(args, capture_output=True, text=True, env=env, timeout=30)
    if "doesn't exist in enum chipset" in out.stderr:
        return {"error": "envytools rnndb has no chipset variant %s: %s" % (chip, out.stderr.strip().splitlines()[0])}
    text = ANSI.sub("", out.stdout).strip()
    if out.returncode or not text or re.fullmatch(r"0x[0-9a-f]+", text.split(" => ")[0].strip()):
        return None
    # Without a value lookup decodes the fields of 0, which reads like an observation: keep the name only.
    return text if value is not None else text.split(" => ")[0].strip()

_RANGE_PLUS = re.compile(r"^(.*)\+(0x[0-9a-f]+|0)$")

def range_placeholder(chip, address, text):
    """envytools lookup prints `X+offset` in two cases (rnn/rnndec.c trymatch): a byte inside a wider register
    (PTIMER.TIME_LOW+0x2: X is a register) and, when no register matches, the enclosing array or block plus the offset
    (PTIMER+0xff0, PTIMER+0). The second is not a register name. Returns (range, offset) for it, else None. The two
    print alike, so X is a register only when lookup gives exactly X at address - offset."""
    m = _RANGE_PLUS.match(text.split(" => ")[0].strip()) if isinstance(text, str) else None
    if not m:
        return None
    rng, off = m.group(1), int(m.group(2), 16)
    base = name(chip, address - off) if off else None  # a register at its own address prints no "+0"
    return None if isinstance(base, str) and base == rng else (rng, off)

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

_RANGE = re.compile(r"^#define\s+(NV_\w+)\s+0x([0-9A-Fa-f]+):0x([0-9A-Fa-f]+)\s*/\*\s*[RWC-]{2}--D\s*\*/", re.M)
_ranges = {}

def _device_ranges(header):
    """Device ranges a swref header declares (`#define NV_PMC 0x00000FFF:0x00000000 /* RW--D */`)."""
    if header not in _ranges:
        try:
            with open(os.path.join(SWREF, header), errors="replace") as f:
                text = f.read()
        except OSError:
            text = ""
        _ranges[header] = [(m.group(1), int(m.group(3), 16), int(m.group(2), 16)) for m in _RANGE.finditer(text)]
    return _ranges[header]

def scoped_nvidia_names(chip, address):
    """nvidia_names(address) split by the requested chip's swref family. Each entry: family and chip directory,
    device class, and address_space: `inside_device_range` (the header declares a device range holding the
    address), `outside_declared_device_ranges` (the header's device ranges do not hold it: the define is an offset
    in another space, e.g. PCI config or a unit/context-relative offset) or `not_stated_by_header`."""
    fam = chip_family(chip)
    same, other = [], []
    for e in nvidia_names(address):
        parts = e["header"].split("/")
        top = parts[0] if len(parts) > 1 else None
        if top in GPU_FAMILIES.values():
            kind, chip_dir = "gpu", (parts[1] if len(parts) > 2 else None)
        elif top in OTHER_SWREF_DIRS:
            kind, chip_dir = OTHER_SWREF_DIRS[top], (parts[1] if len(parts) > 2 else None)
        else:
            kind, chip_dir = "all_chips_reference" if top is None else "other", None
        ranges = _device_ranges(e["header"])
        inside = [r for r in ranges if r[1] <= address <= r[2]]
        row = dict(e, family_dir=top, chip_dir=chip_dir, device_class=kind)
        if inside:
            row["address_space"] = "inside_device_range"
            row["device_range"] = {"name": inside[0][0], "first": "0x%x" % inside[0][1], "last": "0x%x" % inside[0][2]}
        elif ranges:
            row["address_space"] = "outside_declared_device_ranges"
            row["declared_device_ranges"] = [{"name": n, "first": "0x%x" % lo, "last": "0x%x" % hi} for n, lo, hi in ranges]
        else:
            row["address_space"] = "not_stated_by_header"
        if fam and top == fam:
            row["same_chip"] = bool(chip_dir and chip_dir.upper() == str(chip).upper())
            same.append(row)
        else:
            other.append(row)
    same.sort(key=lambda x: (not x["same_chip"], x["address_space"] != "inside_device_range", x["header"], x["name"]))
    family_dir = os.path.join(SWREF, fam) if SWREF and fam else None
    out = {"requested_chip": chip, "requested_family_dir": fam,
           "requested_family": same, "other_chips_and_devices": other,
           "note": "Names NVIDIA publishes at this numeric value in any swref header. Only `requested_family` comes "
                   "from the requested chip's family directory (`same_chip` marks its own chip directory); "
                   "`other_chips_and_devices` are other chips, NVSwitch, bridges, display classes and nv_ref.h, not "
                   "names for this chip. A name is a BAR0 register name only when `address_space` is "
                   "`inside_device_range`: `requested_family_register_evidence_status` covers those only, and "
                   "`requested_family_other_symbols_evidence_status` the other defines at this value (offsets in "
                   "another space such as PCI config, unit- or context-image-relative offsets)."}
    # A define equal to the value is a BAR0 register name only inside a device range its header declares; a
    # context-switch image offset (NV_CTXSW_*_OFFSET = 0) must never read as the register's NVIDIA name.
    regs = [x for x in same if x["address_space"] == "inside_device_range"]
    if family_dir and os.path.isdir(family_dir):
        out["requested_family_register_evidence_status"] = "found" if regs else "not_found"
        if not regs:
            out["requested_family_register_scope"] = (
                "swref headers under %s/: defines at this value inside a device range their header declares" % fam)
        out["requested_family_other_symbols_evidence_status"] = "found" if len(same) > len(regs) else "not_found"
        out["requested_family_other_symbols_count"] = len(same) - len(regs)
        out["requested_family_other_symbols_count_counts"] = (
            "defines in requested_family whose address_space is not inside_device_range: not BAR0 register names")
    else:
        for k in ("register", "other_symbols"):
            out["requested_family_%s_evidence_status" % k] = "not_available"
        out["requested_family_reason"] = ("swref has no %s/ directory for chip %s" % (fam, chip) if fam else
                                          "chip %s has no swref family directory (swref covers Kepler and later)" % chip)
    return out

def literal_pattern(address):
    """PCRE for a hex literal equal to address: any leading zeros, any underscores, any case."""
    digits = "%x" % address
    body = "_?".join(digits)
    return r"(?i)\b0x[0_]*" + body + r"\b"

NVREF_ENTRIES = 2  # about 60 MiB each, and the default revision moves with every fetch
_nvref_cache = {}  # (commit, include_tools_tests) -> literal index, least recently used first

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
    if key in _nvref_cache:
        _nvref_cache[key] = idx = _nvref_cache.pop(key)  # now the most recently used
        return idx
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
        per_value = {}  # one row per (line, value): the literal spellings and how many tokens on the line
        for match in re.finditer(r"(?i)\b0x[0-9a-f]+(?:_[0-9a-f]+)*\b", source_line):
            lit = match.group(0)
            try: value = int(lit.replace("_", ""), 16)
            except ValueError: continue
            e = per_value.setdefault(value, [0, []])
            e[0] += 1
            if lit not in e[1]: e[1].append(lit)
        if not per_value: continue
        base = {"kind": kind, "file_class": file_class(path), "path": path, "line": int(lineno),
                "text": source_line[:TEXT_MAX], "text_truncated": len(source_line) > TEXT_MAX,
                "text_chars": len(source_line)}
        for value, (n, lits) in per_value.items():
            idx.setdefault(value, []).append(dict(base, occurrences=n, literals=lits))
    idx["_resolved_commit"] = commit
    idx["_requested_rev"] = rev
    idx["_paths"] = paths
    while len(_nvref_cache) >= NVREF_ENTRIES:
        del _nvref_cache[next(iter(_nvref_cache))]
    _nvref_cache[key] = idx
    return idx

def nvdriver_refs(address, rev=None, limit=MAX_REFS, include_tools_tests=False, literal_index=None, offset=0):
    rev = rev or NVDRIVER_REV
    index = literal_index if literal_index is not None else _nvdriver_index(rev, include_tools_tests)
    if isinstance(index, dict) and index.get("_error"):
        return {"evidence_status": "not_available", "reason": index["_error"]}
    if index is None:
        return {"evidence_status": "not_available", "reason": "nvdriver not configured (VBIOSLAB_NVDRIVER or \"nvdriver\" in %s)" % CONFIG_FILE}
    rows, at = [], {}
    for h in index.get(address, []):  # one row per source line, whatever shape the index rows have
        key = (h["path"], h["line"])
        lits = list(h.get("literals") or ([h["literal"]] if h.get("literal") else []))
        if key in at:
            row = rows[at[key]]
            row["occurrences"] += h.get("occurrences", 1)
            row["literals"] += [l for l in lits if l not in row["literals"]]
            continue
        at[key] = len(rows)
        text = h.get("text", "")
        rows.append(dict(h, file_class=h.get("file_class") or file_class(h["path"]), occurrences=h.get("occurrences", 1),
                         literals=lits, text=text[:TEXT_MAX],
                         text_truncated=bool(h.get("text_truncated")) or len(text) > TEXT_MAX,
                         text_chars=h.get("text_chars", len(text))))
        rows[-1].pop("literal", None)
    files, by_class = {}, {}
    for r in rows:
        files[r["path"]] = files.get(r["path"], 0) + 1
        c = by_class.setdefault(r["file_class"], {"lines": 0, "occurrences": 0, "files": set()})
        c["lines"] += 1; c["occurrences"] += r["occurrences"]; c["files"].add(r["path"])
    paths = index.get("_paths") or (["src", "kernel-open"] + (["tools", "tests"] if include_tools_tests else []))
    commit = index.get("_resolved_commit", rev)
    return {"rev": commit, "requested_rev": index.get("_requested_rev", rev), "count": len(rows),
            "count_counts": "distinct source lines holding at least one hex literal equal to the address "
                            "(one row per line; `occurrences` counts the literal tokens on the line); a text match, "
                            "register use or not, so not a count of references to the register",
            **({"small_address_warning":
                "0x%x is a small value that occurs as an ordinary constant (zero, flags, indices, sizes): nearly all of "
                "these lines are unrelated to the register; do not cite this count as register references" % address}
               if address <= 0xff else {}),
            "occurrences": sum(r["occurrences"] for r in rows),
            "files": dict(sorted(files.items(), key=lambda kv: -kv[1])),
            "by_file_class": {k: {"lines": v["lines"], "occurrences": v["occurrences"], "files": len(v["files"])}
                              for k, v in sorted(by_class.items())},
            "file_classes": FILE_CLASSES,
            "evidence_status": "found" if rows else "not_found",
            "scope": "`git grep` for hex literals at nvdriver commit %s over every text file under %s; this includes "
                     "test, fixture, vector and documentation files inside src/ (see by_file_class)%s" % (
                         commit, ", ".join(p + "/" for p in paths),
                         "" if "tools" in paths else "; the top-level tools/ and tests/ directories only with "
                                                     "include_tools_tests=true"),
            "match": "text match: any hex literal whose value equals the address, register use or not",
            "lines": rows[offset:offset + limit],
            **_refs_page(len(rows), offset, limit)}

FILE_CLASSES = {
    "tools_tests": "a path component tools, tests, test or fixtures, or a file *_test.rs / *_tests.rs",
    "vectors": "otherwise a file *_vectors.rs or a path component vectors (recorded/test vector tables)",
    "docs": "otherwise .md, .txt, .rst or .adoc, a README* file, or a path component docs/doc",
    "src": "every other file (driver source)"}

def file_class(path):
    """Class of an nvdriver path for counting literal hits (FILE_CLASSES, first match wins)."""
    parts = path.split("/")
    dirs, base = parts[:-1], parts[-1]
    if any(p in ("tools", "tests", "test", "fixtures") for p in dirs) or base.endswith(("_test.rs", "_tests.rs")):
        return "tools_tests"
    if base.endswith("_vectors.rs") or "vectors" in dirs:
        return "vectors"
    if base.lower().endswith((".md", ".txt", ".rst", ".adoc")) or base.upper().startswith("README") \
            or any(p in ("docs", "doc") for p in dirs):
        return "docs"
    return "src"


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
    commit, spec = _git_spec_commit(t["git"])
    out = subprocess.run(["git", "-C", NVDRIVER, "show", spec], capture_output=True, text=True, timeout=120)
    if out.returncode:
        raise FileNotFoundError(t["git"])
    if commit:
        _git_read_commits[("trace", t["name"], t["git"])] = commit
    return out.stdout

_git_read_commits = {}  # (kind, trace name, REV:PATH) -> nvdriver commit the cached content was read at

def _git_spec_commit(spec):
    """REV:PATH -> (commit, COMMIT:PATH) so the content and the reported revision cannot drift apart."""
    ref, _, path = spec.partition(":")
    p = subprocess.run(["git", "-C", NVDRIVER, "rev-parse", "--verify", "-q", ref + "^{commit}"],
                       capture_output=True, text=True, timeout=30)
    if p.returncode or not p.stdout.strip():
        return None, spec
    return p.stdout.strip(), p.stdout.strip() + ":" + path

def trace_nvdriver_commits(t):
    """nvdriver commits the cached content of a git-stored trace and its segment map were read at."""
    out = {}
    if t.get("git") and ("trace", t["name"], t["git"]) in _git_read_commits:
        out["trace"] = _git_read_commits[("trace", t["name"], t["git"])]
    if t.get("segments_git") and ("segments", t["name"], t["segments_git"]) in _git_read_commits:
        out["segments"] = _git_read_commits[("segments", t["name"], t["segments_git"])]
    return out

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
            commit, spec = _git_spec_commit(t["segments_git"])
            out = subprocess.run(["git", "-C", NVDRIVER, "show", spec], capture_output=True, text=True, timeout=120)
            if not out.returncode and commit:
                _git_read_commits[("segments", t["name"], t["segments_git"])] = commit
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

def _traces_label():
    return ", ".join("%s (%s)" % (t["name"], t.get("chip") or "chip not set") for t in TRACES) or "none"

def _check_trace_name(trace, chip=None):
    """An unknown trace name is a caller error listing the valid names, never an empty or not_available answer; so is
    a named trace of another chip than the requested one."""
    if trace and not any(t.get("name") == trace for t in TRACES):
        raise ValueError("unknown trace %r; configured traces: %s" % (trace, ", ".join(t["name"] for t in TRACES) or "none"))
    if trace and chip:
        t = next(t for t in TRACES if t.get("name") == trace)
        if t.get("chip") and t["chip"].upper() != str(chip).upper():
            raise ValueError("trace %r is a %s trace, not %s; configured traces: %s" % (trace, t["chip"], chip, _traces_label()))

def covering_traces(chip, trace=None):
    """Configured traces that cover the chip (a trace without a chip covers any chip), optionally one named trace."""
    return [t for t in TRACES if (not chip or not t.get("chip") or t["chip"].upper() == str(chip).upper())
            and (not trace or t["name"] == trace)]

def _semantic_candidates(sem, include_tests, offset=0, limit=None):
    """semantic.references() as labelled candidates: a value match from text analysis, not a confirmed reference."""
    cands = sem.get("references") or []
    # semantic.references() returns every ambiguous row (no cap); they are paged like the candidates, so a page
    # never repeats rows another page already gave.
    amb = sem.get("ambiguous") or []
    return {"result_kind": "candidates", "commit": sem.get("commit"), "address": sem.get("address"),
            "candidate_count": len(cands),
            "count_counts": "distinct (path, line, via) candidates where a named constant, NAME + OFFSET or a "
                            "stride/helper family evaluates to the address",
            "candidate_lines": len({(c["path"], c["line"]) for c in cands}),
            "by_kind": sem.get("by_kind"),
            "label": "candidates from text analysis, not confirmed register references: any constant that merely "
                     "equals the address (status codes, zero values, enum members) is listed too",
            "note": sem.get("note"),
            "evidence_status": "found" if cands else "not_found",
            "scope": "nvdriver semantic constants, offsets and bounded stride/helper analysis at %s over src/ and "
                     "kernel-open/%s" % (sem.get("commit"), "" if include_tests else
                                         "; paths containing /tests/ or _tests are excluded unless include_tools_tests=true"),
            # Paged with the same nvdriver_offset/nvdriver_limit as the literal lines (an address such as 0x18 has
            # hundreds of candidates, which alone exceeded the reply budget whatever nvdriver_limit was).
            "candidates": cands[offset:offset + limit] if limit else cands,
            **({"offset": offset, "returned": len(cands[offset:offset + limit]),
                "next_offset": offset + limit if offset + limit < max(len(cands), len(amb)) else None} if limit else {}),
            "ambiguous_count": len(amb),
            "ambiguous_count_counts": "all (path, line, name) uses, in this scope, of a constant name defined with "
                                      "several values (one equal to the address) where the using file does not settle "
                                      "which applies; not capped. Paged with nvdriver_offset/nvdriver_limit like "
                                      "candidates; next_offset covers both lists",
            "ambiguous": amb[offset:offset + limit] if limit else amb,
            **({"ambiguous_returned": len(amb[offset:offset + limit])} if limit else {})}

def nvdriver_revisions(by_source):
    """The nvdriver commit behind each nvdriver-backed source of one reply, and whether they agree."""
    out = {"checkout": NVDRIVER, "requested_rev": NVDRIVER_REV, "by_source": by_source,
           "consistent": len(set(by_source.values())) <= 1}
    if not out["consistent"]:
        out["warning"] = ("nvdriver sources in this reply were read at different commits: %s" %
                          ", ".join("%s %s" % (k, (v or "unknown")[:12]) for k, v in by_source.items()))
    return out

def register(chip, address, value=None, sources=("name", "nvdriver", "traces"), include_tools_tests=False, literal_index=None, trace=None, query="all", nvdriver_offset=0, nvdriver_limit=MAX_REFS):
    unchecked = check_chip(chip)
    a = _addr(address)
    r = {"chip": chip, "address": "0x%x" % a}
    if unchecked:
        r["chip_check"] = unchecked
    if pmu_images.BLOCK + 0x1000 <= a < pmu_images.BLOCK + 0x1800 and str(chip).upper() in pmu_images.CHIPS:
        r["pmu_port"] = pmu_images.register(a, chip)      # the firmware's address of a register that the host sees elsewhere
    if "name" in sources:
        try:
            found = name(chip, a, value)
        except (OSError, subprocess.SubprocessError) as e:
            found = {"error": "envytools lookup failed: %s" % e}
        if isinstance(found, dict):  # envytools not configured or not built, or rnndb has no such chip variant
            r.update(name=None, name_error=found["error"], block=None, name_on_other_chips=None)
            r["name_evidence_status"] = "not_available"
            r["name_evidence_reason"] = found["error"]
        else:
            placeholder = range_placeholder(chip, a, found)
            if placeholder:
                # lookup found no register, only the enclosing block (PTIMER+0xff0): a location, never a name.
                r["name"] = None
                r["block"] = block(placeholder[0])
                r["name_on_other_chips"] = None
                r["name_evidence_status"] = "not_found"
                r["name_evidence_scope"] = (
                    "envytools rnndb for %s has no register at this address in block %s (lookup gives only the "
                    "enclosing range %s at offset 0x%x, which is not a register name); name_on_other_chips gives "
                    "the names the configured fallback chips have there, if any" % (chip, r["block"], placeholder[0], placeholder[1]))
            else:
                r["name"] = found
                r["block"] = block(found)
                r["name_on_other_chips"] = None
                r["name_evidence_status"] = "found" if found else "not_found"
                if not found: r["name_evidence_scope"] = "envytools rnndb for requested chip and configured fallback chips"
        if r["name"] is None and "name_error" not in r:
            # rnndb often stops at Maxwell; the same address on an older chip is a lead, not a name for this chip.
            other = {c: name(c, a) for c in FALLBACK_CHIPS if c.upper() != str(chip).upper()}
            r["name_on_other_chips"] = {c: n for c, n in other.items()
                                        if isinstance(n, str) and n and not range_placeholder(c, a, n)} or None
            if r["name_on_other_chips"]:
                r["block_on_other_chips"] = block(next(iter(r["name_on_other_chips"].values())))
        try:
            r["nvidia_names"] = scoped_nvidia_names(chip, a)
            swref_error = None
        except OSError as e:
            r["nvidia_names"] = {"requested_family": [], "other_chips_and_devices": []}
            swref_error = str(e)
        if not SWREF or swref_error:
            r["nvidia_names_evidence_status"] = "not_available"
            r["nvidia_names_evidence_reason"] = swref_error or "swref is not configured"
        else:
            nn = r["nvidia_names"]
            # BAR0 register names of the requested family only; other symbols at the value have their own status.
            r["nvidia_names_evidence_status"] = nn["requested_family_register_evidence_status"]
            others = len(nn["other_chips_and_devices"])
            if nn["requested_family_register_evidence_status"] == "not_found":
                r["nvidia_names_evidence_scope"] = (
                    "BAR0 register names (defines inside a declared device range) in swref headers under %s/ (the "
                    "requested chip's family); %d other symbol(s) at this value in requested_family are not BAR0 "
                    "register names (requested_family_other_symbols_evidence_status) and %d name(s) from other chips "
                    "and devices are listed apart" % (nn["requested_family_dir"], nn["requested_family_other_symbols_count"], others))
            elif nn["requested_family_register_evidence_status"] == "not_available":
                r["nvidia_names_evidence_reason"] = "%s; %d name(s) from other chips and devices are listed apart" % (
                    nn["requested_family_reason"], others)
        fn = falcon_registers.falcon_names(a)
        if fn is not None:
            r["falcon_names"] = fn
    revisions = {}
    if "nvdriver" in sources:
        try:
            r["nvdriver"] = nvdriver_refs(a, include_tools_tests=include_tools_tests, literal_index=literal_index,
                                          offset=nvdriver_offset, limit=nvdriver_limit)
        except (OSError, subprocess.SubprocessError, RuntimeError) as e:
            r["nvdriver"] = {"evidence_status": "not_available", "reason": str(e)}
        if r["nvdriver"].get("evidence_status") == "not_available":
            r["nvdriver_semantic"] = {"evidence_status": "not_available", "reason": r["nvdriver"].get("reason", "nvdriver source unavailable")}
        else:
            revisions["nvdriver"] = r["nvdriver"].get("rev")
            try:
                import semantic  # named constants, BASE + OFFSET, strides/helpers; kept apart from literal hits
                sem_index = semantic.build(rev=r["nvdriver"].get("rev", NVDRIVER_REV))
                sem = semantic.references(a, index=sem_index, include_tests=include_tools_tests)
                r["nvdriver_semantic"] = _semantic_candidates(sem, include_tools_tests, nvdriver_offset, nvdriver_limit)
                revisions["nvdriver_semantic"] = sem.get("commit")
            except (FileNotFoundError, OSError, subprocess.SubprocessError, RuntimeError) as e:
                r["nvdriver_semantic"] = {"evidence_status": "not_available", "reason": str(e)}
    if "traces" in sources:
        _check_trace_name(trace, chip)
        cover = covering_traces(chip, trace)
        if not cover:
            # Nothing was searched: "not_found" here would read as "stock never touches this register on CHIP".
            r["traces"] = []
            r["traces_evidence_status"] = "not_available"
            r["traces_evidence_reason"] = ("no configured trace covers chip %s, so no trace was searched; configured "
                                           "traces: %s" % (chip, _traces_label()))
        else:
            r["traces"] = trace_hits(a, chip, trace, query)
            if any(t.get("error") for t in r["traces"]):
                r["traces_evidence_status"] = "not_available"
                r["traces_evidence_reason"] = "; ".join(t["error"] for t in r["traces"] if t.get("error"))
            else:
                hits = any(t.get("reads", 0) or t.get("writes", 0) for t in r["traces"])
                lossy = [m for m in traces_meta(chip) if m.get("lost_events") and (not trace or m["trace"] == trace)]
                # A trace that lost events gives lower bounds only: a count (writes: 0, reads: N), a first/last access
                # or an absence can all be wrong, so any lossy trace makes the answer partial, found or not.
                r["traces_evidence_status"] = "partial" if lossy else "found" if hits else "not_found"
                names = ", ".join(t["name"] for t in cover)
                if hits and lossy:
                    r["traces_evidence_coverage"] = (
                        "accesses seen, but %s lost events: reads/writes counts and first/last accesses are lower bounds "
                        "or may be missing (a count of 0 is not evidence of no access); lost events between this "
                        "register's first and last access are in each trace's lost_events_between_first_and_last" % (
                            ", ".join("%s %d" % (m["trace"], m["lost_events"]) for m in lossy)))
                elif not hits and lossy:
                    r["traces_evidence_coverage"] = "no access seen in %s, but %s lost events, so absence is not evidence" % (
                        names, ", ".join("%s %d" % (m["trace"], m["lost_events"]) for m in lossy))
                elif not hits:
                    r["traces_evidence_scope"] = "configured trace(s) for chip %s: %s" % (chip, names)
            for t in cover:
                for k, c in trace_nvdriver_commits(t).items():
                    revisions["traces[%s].%s" % (t["name"], k)] = c
    if revisions:
        r["nvdriver_revisions"] = nvdriver_revisions(revisions)
    return r

def registers(chip, addresses, sources=("name", "traces"), include_tools_tests=False, trace=None, query="all", nvdriver_offset=0, nvdriver_limit=MAX_REFS):
    """Many addresses at once, with the layer note and the trace metadata given once."""
    unchecked = check_chip(chip)
    if "traces" in sources:
        _check_trace_name(trace, chip)
    try:
        literal_index = _nvdriver_index(NVDRIVER_REV, include_tools_tests) if "nvdriver" in sources else None
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        literal_index = {"_error": str(e)}
    out = {"chip": chip, "sources": list(sources), "name_layer": "envytools rnndb (community reverse engineering)",
           "registers": [register(chip, a, None, sources, include_tools_tests, literal_index, trace, query,
                                           nvdriver_offset, nvdriver_limit) for a in addresses]}
    if unchecked:
        out["chip_check"] = unchecked
    if "name" in sources:
        out["falcon_name_layer"] = falcon_registers.LAYER_NOTE
    if "traces" in sources:
        out["traces"] = traces_meta(chip)
    return out

TSV_COLUMNS = ("address", "name", "block", "block_on_other_chips", "name_on_other_chips", "trace", "reads", "writes", "first_line", "first_value",
               "first_mark", "last_line", "last_value", "last_mark", "written_values_in_order", "segments", "stock_symbols",
               # added in 0.9.1 so that no requested source is dropped from the TSV:
               "first_kind", "last_kind", "first_read_line", "first_read_value", "lost_events_between_first_and_last",
               "name_status", "nvidia_names_status", "nvidia_names_requested_family", "nvidia_names_other", "falcon_names",
               "nvdriver_status", "nvdriver_rev", "nvdriver_lines", "nvdriver_occurrences", "nvdriver_by_file_class",
               "nvdriver_files", "nvdriver_offset", "nvdriver_returned", "nvdriver_next_offset",
               "nvdriver_semantic_status", "nvdriver_semantic_candidates", "nvdriver_revisions",
               "stock_static_status", "stock_static_readers", "stock_static_writers", "stock_static_references",
               "stock_static_non_constant_candidates", "traces_status", "source_notes")
TSV_TABLES = {
    "nvdriver_lines": ("address", "path", "line", "file_class", "kind", "occurrences", "literals", "text_truncated",
                       "text_chars", "text"),
    "nvdriver_semantic": ("address", "kind", "path", "line", "via", "bound", "values", "text"),
    "trace_writes": ("address", "trace", "line", "value", "mark"),
    "trace_accesses": ("address", "trace", "line", "kind", "value", "width", "mark"),
    "trace_segments": ("address", "trace", "id", "first_line", "last_line", "stage", "engine", "original_symbols",
                       "confidence", "rust_status", "rust_modules"),
}
TSV_LAYOUT = ("`tsv`: one row per register and trace (one row with empty trace columns when traces were not requested "
              "or no trace covers the chip); `<source>_status` columns give each source's evidence_status, "
              "`not_requested` when the source was not selected, and `source_notes` its reason, scope or coverage. "
              "List data is in side tables keyed by address, present when their source was selected: "
              "nvdriver_lines_tsv (the requested nvdriver page), nvdriver_semantic_tsv (candidates and ambiguous rows), "
              "trace_writes_tsv, trace_accesses_tsv (query=first_read/all_access) and trace_segments_tsv. "
              "Cells: empty = null or not requested; JSON for nested values; backslash, tab, CR and LF are escaped as "
              "\\\\, \\t, \\r, \\n.")

def _cell(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        v = json.dumps(v, sort_keys=False)
    return str(v).replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")

def _source_status(r, src, sources):
    if src not in sources:
        return "not_requested"
    if src in ("name", "traces"):
        return r.get(src + "_evidence_status")
    return (r.get(src) or {}).get("evidence_status")

def _notes(r, sources):
    """Reason, scope and coverage of every selected source, so a status in the TSV is never without its basis."""
    notes = []
    for src, selected in (("name", "name"), ("nvidia_names", "name"), ("traces", "traces")):
        if selected in sources:
            for k in ("reason", "scope", "coverage"):
                if r.get("%s_evidence_%s" % (src, k)):
                    notes.append("%s %s: %s" % (src, k, r["%s_evidence_%s" % (src, k)]))
    for src, selected in (("nvdriver", "nvdriver"), ("nvdriver_semantic", "nvdriver"), ("stock_static", "stock_static")):
        d = r.get(src) if selected in sources else None
        for k in ("reason", "scope", "coverage", "limits", "label", "not_searched", "observed_in_traces",
                  "count_counts", "small_address_warning"):
            if isinstance(d, dict) and d.get(k):
                notes.append("%s %s: %s" % (src, k, d[k]))
    if (r.get("nvdriver_revisions") or {}).get("warning"):
        notes.append("nvdriver_revisions: " + r["nvdriver_revisions"]["warning"])
    return " | ".join(notes)

def rows(result):
    """Flat rows (one per register and trace) of a registers() result, for TSV or a python caller. Sources that were
    not requested have status `not_requested` and empty value columns."""
    sources = result.get("sources") or ("name", "nvdriver", "traces", "stock_static")
    for r in result["registers"]:
        nn = r.get("nvidia_names") if isinstance(r.get("nvidia_names"), dict) else {}
        nv = r.get("nvdriver") or {}
        sem = r.get("nvdriver_semantic") or {}
        ss = r.get("stock_static") or {}
        per_register = {
            "name_status": _source_status(r, "name", sources),
            "nvidia_names_status": "not_requested" if "name" not in sources else r.get("nvidia_names_evidence_status"),
            "nvidia_names_requested_family": ";".join("%s@%s[%s]" % (n["name"], n["header"], n["address_space"])
                                                      for n in nn.get("requested_family", [])),
            "nvidia_names_other": ";".join("%s@%s[%s]" % (n["name"], n["header"], n["address_space"])
                                           for n in nn.get("other_chips_and_devices", [])),
            "falcon_names": r.get("falcon_names"),
            "nvdriver_status": _source_status(r, "nvdriver", sources), "nvdriver_rev": nv.get("rev"),
            "nvdriver_lines": nv.get("count"), "nvdriver_occurrences": nv.get("occurrences"),
            "nvdriver_by_file_class": nv.get("by_file_class"), "nvdriver_files": nv.get("files"),
            "nvdriver_offset": nv.get("offset"), "nvdriver_returned": nv.get("returned"),
            "nvdriver_next_offset": nv.get("next_offset"),
            "nvdriver_semantic_status": "not_requested" if "nvdriver" not in sources else sem.get("evidence_status"),
            "nvdriver_semantic_candidates": sem.get("candidate_count"),
            "nvdriver_revisions": (r.get("nvdriver_revisions") or {}).get("by_source"),
            "stock_static_status": _source_status(r, "stock_static", sources),
            "stock_static_readers": ",".join(ss.get("readers") or []), "stock_static_writers": ",".join(ss.get("writers") or []),
            "stock_static_references": ss.get("references"), "stock_static_non_constant_candidates": ss.get("non_constant_candidates"),
            "traces_status": _source_status(r, "traces", sources), "source_notes": _notes(r, sources)}
        for t in r.get("traces") or [{}]:
            f, l, fr = t.get("first") or {}, t.get("last") or {}, t.get("first_read") or {}
            yield {"address": r["address"], "name": r.get("name"), "block": r.get("block"),
                   "block_on_other_chips": r.get("block_on_other_chips"),
                   "name_on_other_chips": json.dumps(r.get("name_on_other_chips")) if r.get("name_on_other_chips") else "",
                   "trace": t.get("trace", ""), "reads": t.get("reads", ""), "writes": t.get("writes", ""),
                   "first_line": f.get("line", ""), "first_value": f.get("value", ""), "first_mark": f.get("mark", ""),
                   "last_line": l.get("line", ""), "last_value": l.get("value", ""), "last_mark": l.get("mark", ""),
                   "written_values_in_order": ",".join(w["value"] for w in t.get("writes_in_order") or []),
                   "segments": ";".join("%d:%s" % (g["id"], g["stage"]) for g in t.get("segments") or []),
                   "stock_symbols": ",".join(dict.fromkeys(x for g in t.get("segments") or [] for x in g["original_symbols"])),
                   "first_kind": f.get("kind", ""), "last_kind": l.get("kind", ""),
                   "first_read_line": fr.get("line", ""), "first_read_value": fr.get("value", ""),
                   "lost_events_between_first_and_last": t.get("lost_events_between_first_and_last"),
                   **per_register}

def table_rows(result):
    """{table: [row dicts]} of the list data rows() cannot hold (TSV_TABLES), for the sources that were selected."""
    sources = result.get("sources") or ()
    out = {}
    if "nvdriver" in sources:
        out["nvdriver_lines"], out["nvdriver_semantic"] = [], []
    if "traces" in sources:
        out["trace_writes"], out["trace_accesses"], out["trace_segments"] = [], [], []
    for r in result["registers"]:
        a = r["address"]
        if "nvdriver" in sources:
            for h in (r.get("nvdriver") or {}).get("lines") or []:
                out["nvdriver_lines"].append(dict(h, address=a))
            sem = r.get("nvdriver_semantic") or {}
            for c in sem.get("candidates") or []:
                out["nvdriver_semantic"].append(dict(c, address=a))
            for c in sem.get("ambiguous") or []:
                out["nvdriver_semantic"].append(dict(c, address=a, kind="ambiguous"))
        if "traces" in sources:
            for t in r.get("traces") or []:
                for w in t.get("writes_in_order") or []:
                    out["trace_writes"].append(dict(w, address=a, trace=t.get("trace")))
                for e in t.get("accesses") or []:
                    out["trace_accesses"].append(dict(e, address=a, trace=t.get("trace")))
                for g in t.get("segments") or []:
                    out["trace_segments"].append(dict(g, address=a, trace=t.get("trace")))
    return out

def tsv_tables(result):
    """{"registers": TSV of rows(), "<table>": TSV of each TSV_TABLES table for the selected sources}."""
    out = {"registers": "\n".join(["\t".join(TSV_COLUMNS)] + ["\t".join(_cell(row[c]) for c in TSV_COLUMNS)
                                                             for row in rows(result)])}
    for name_, items in table_rows(result).items():
        cols = TSV_TABLES[name_]
        out[name_] = "\n".join(["\t".join(cols)] + ["\t".join(_cell(it.get(c)) for c in cols) for it in items])
    return out

def main(argv=None):
    """register CHIP ADDRESS [VALUE] | register CHIP --tsv ADDRESS... (or - to read addresses from stdin)"""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[1] == "--tsv":
        addrs = argv[2:]
        if addrs == ["-"]:
            addrs = sys.stdin.read().split()
        print(tsv_tables(registers(argv[0], addrs))["registers"])
        return 0
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    print(json.dumps(register(argv[0], argv[1], argv[2] if len(argv) == 3 else None), indent=1))
    return 0

if __name__ == "__main__":
    sys.exit(main())
