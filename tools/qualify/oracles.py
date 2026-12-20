"""Oracle acceptance tasks (part 4) and the populated-cache upgrade check (part 5).

Each task asks the server a research question over real stdio and checks the answer against an oracle that does not
use vbios-lab code: QEMU log lines (zcat + regex), relocations in the stock object (llvm-objdump), nvdriver source
text, raw ROM bytes, the corpus index as plain JSON, envydis opcode tallies (census histogram vs extracted I/O), and
private binder runs in an empty cache. A task whose oracle input is missing reports NOT_AVAILABLE, never PASS.
"""
import collections
import gzip
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import mcpclient
import sandbox
from qualify import FAIL, NA, PASS, names_rejected, page_rows, walk

CHIP_RE = re.compile(r"^G[MPVKAF]\d{3}[A-Z]?$")
# Register helpers whose address argument is ECX (opus1 sampling of the stock object, F3): write side.
ECX_WRITE_HELPERS = ("_nv053912rm", "_nv053913rm")
WRITE_HELPER = "_nv053912rm"


class Context:
    def __init__(self, a, rep, spec, names, cfg, version, Session, live_home):
        self.a, self.rep, self.spec, self.names, self.cfg, self.version = a, rep, spec, names, cfg, version
        self.Session, self.live_home = Session, live_home
        self.sessions, self._index_facts, self._trace = {}, {}, None

    def session(self, key, index_src=None, caches=sandbox.CACHE_DIRS, extra=None, config=None):
        """One server per sandbox; key names the sandbox. config overrides keys of the copied configuration."""
        if key not in self.sessions:
            home, index = self.live_home(self.a, f"home-{key}", index_src=index_src, caches=caches)
            if config:
                p = home / ".config/vbios-lab/config.json"
                p.write_text(json.dumps({**json.loads(p.read_text()), **config}, indent=1))
            s = self.Session(self.a, home, extra, tag=key)
            s.index, s.home = index, home
            self.sessions[key] = s
        return self.sessions[key]

    def close(self):
        for s in self.sessions.values():
            s.close()

    def call(self, key, tool, args, timeout=600, **kw):
        s = self.session(key, **kw)
        try:
            return s.call(tool, args, timeout)
        except (TimeoutError, mcpclient.ServerDied) as e:
            return e

    def add(self, cid, defect, status, detail, reply=None):
        extra = {"defect": defect}
        if isinstance(reply, mcpclient.Reply):
            extra.update(bytes=reply.size, seconds=reply.seconds)
        return self.rep.add("oracle", cid, status, detail, **extra)


INDEX_REFUSED = re.compile(r"was written by|index (stamp|version)|ALLOW_INDEX_MISMATCH", re.I)


def _index_refused(ctx, cid, defect, r):
    """A corpus task cannot run when the server refuses the index for its stamp; that is the live gate's FAIL."""
    if isinstance(r, mcpclient.Reply) and r.is_error and INDEX_REFUSED.search(r.text or ""):
        ctx.add(cid, defect, NA, "server refuses the index for its stamp (see live/index-stamp); rerun with "
                "--fresh-index built by this tree", r)
        return True
    return False


def _failed(ctx, cid, defect, r):
    if isinstance(r, Exception):
        ctx.add(cid, defect, FAIL, f"{type(r).__name__}: {r}")
        return True
    return False


def payload_text(r):
    return r.text if isinstance(r.text, str) else json.dumps(r.payload, default=str)


# ------------------------------------------------------------------ oracle inputs

W_RE = re.compile(r"vfio_region_write\s+\([^)]*?region0\+0x([0-9a-fA-F]+),\s*0x([0-9a-fA-F]+),\s*(\d+)\)")
R_RE = re.compile(r"vfio_region_read\s+\([^)]*?region0\+0x([0-9a-fA-F]+),\s*(\d+)\)\s*=\s*0x([0-9a-fA-F]+)")


def tally_qemu(lines):
    """Per-register BAR0 read and write counts of QEMU vfio trace lines (QEMU's own trace-event formats)."""
    reads, writes = collections.Counter(), collections.Counter()
    for line in lines:
        if "region0+" not in line:
            continue
        m = W_RE.search(line)
        if m:
            writes[int(m.group(1), 16)] += 1
            continue
        m = R_RE.search(line)
        if m:
            reads[int(m.group(1), 16)] += 1
    return reads, writes


def trace_tally(ctx):
    """Per-register read/write counts straight from the configured QEMU log (real lines, no vbios-lab code)."""
    if ctx._trace is None:
        tr = next((t for t in ctx.cfg.get("traces") or [] if t.get("name") == ctx.names["trace"]), None)
        if not tr or not Path(tr["path"]).is_file():
            ctx._trace = {}
            return ctx._trace
        opener = gzip.open if tr["path"].endswith(".gz") else open
        with opener(tr["path"], "rt", errors="replace") as f:
            reads, writes = tally_qemu(f)
        ctx._trace = {"reads": reads, "writes": writes, "chip": tr.get("chip"), "path": tr["path"]}
    return ctx._trace


def objdump_function(ctx, fn):
    obj, tool = ctx.cfg.get("stock_object"), shutil.which("llvm-objdump-19") or shutil.which("llvm-objdump")
    if not (obj and Path(obj).is_file() and tool):
        return None
    p = subprocess.run([tool, "-d", "-r", "--no-show-raw-insn", f"--disassemble-symbols={fn}", obj],
                       capture_output=True, text=True, timeout=120)
    return p.stdout if p.returncode == 0 else None


def helper_sites(listing, helpers):
    """(kind, helper, ecx_immediate) per call/jmp in an llvm-objdump -dr listing whose relocation targets a helper.
    ecx_immediate is the immediate of the last instruction before it that writes ECX, when that was a mov of one."""
    out, last_ecx, pending = [], None, None
    for line in listing.splitlines():
        rel = re.search(r"R_X86_64_\w+\s+(\S+?)(?:[-+]0x[0-9a-f]+)?$", line)
        if rel and pending:
            if rel.group(1) in helpers:
                out.append((pending, rel.group(1), last_ecx))
            pending = None
            continue
        m = re.match(r"\s*[0-9a-f]+:\s+(\w+)\s*(.*)$", line)
        if not m:
            continue
        mnem, ops = m.group(1), m.group(2).split("#")[0].strip()
        pending = None
        if mnem.startswith("call") or mnem.startswith("jmp"):
            pending = "jmp" if mnem.startswith("jmp") else "call"
            continue
        dest = ops.rsplit(",", 1)[-1].strip() if "," in ops else ""
        if dest in ("%ecx", "%rcx", "%cx", "%cl"):
            imm = re.match(r"\$(0x[0-9a-f]+|\d+),", ops)
            last_ecx = int(imm.group(1), 0) if mnem.startswith("mov") and imm else ("non-constant", mnem)
    return out


def index_facts(ctx, path):
    """Facts read from an index file as plain JSON (no vbios-lab code): stamp, unique NVIDIA records by device,
    records with decoded pll_info, decoded section names, and the decoded sections of each fixture image."""
    path = str(path)
    if path in ctx._index_facts:
        return ctx._index_facts[path]
    if not Path(path).is_file():
        return None
    with open(path) as f:
        data = json.load(f)
    seen = {}
    for r in data.get("records", []):
        if r.get("nvidia") and r.get("sha256") not in seen:
            seen[r["sha256"]] = r
    by_device, pll, sections, fixtures = collections.Counter(), 0, set(), {}
    wanted = {v for k, v in ctx.names.items() if k.endswith("_image") or k.endswith("_image_b")}
    for sha, r in seen.items():
        devs = {im.get("device") for im in r.get("images") or [] if isinstance(im.get("device"), int)}
        for d in devs:
            by_device[d] += 1
        dec = r.get("decoded") or {}
        if (dec.get("pll_info") or {}).get("status") == "decoded":
            pll += 1
        for k, v in dec.items():
            if k == "bit" and isinstance(v, dict):
                sections.update("bit." + t for t in v)
            else:
                sections.add(k)
        for w in wanted:
            if sha.startswith(w):
                fixtures[w] = {k: v.get("status") for k, v in dec.items() if isinstance(v, dict)}
    facts = {"stamp": data.get("tool"), "unique": len(seen), "by_device": by_device, "pll_decoded": pll,
             "sections": sections, "fixtures": fixtures}
    del data
    ctx._index_facts[path] = facts
    return facts


def rom_bit_tokens(path, offset=0):
    """BIT token ids from raw ROM bytes (BIT header 0xB8FF 'BIT\\0'; nouveau/envytools layout)."""
    b = Path(path).read_bytes()[offset:]
    if b[:2] != b"\x55\xaa":
        return None  # not a PCI option ROM image: nothing can be said
    i = b.find(b"\xff\xb8BIT\x00")
    if i < 0:
        return []  # a ROM without a BIT table has no BIT 'I' init scripts
    hsize, tsize, count = b[i + 8], b[i + 9], b[i + 10]
    toks = []
    for n in range(count):
        e = i + hsize + n * tsize
        toks.append(chr(b[e]))
    return toks


def stamp_of(path):
    with open(path, "rb") as f:
        m = re.search(rb'"tool"\s*:\s*"([^"]*)"', f.read(4096))
    return m.group(1).decode() if m else None


# ------------------------------------------------------------------ C1 trace writes

def c1(ctx):
    t = trace_tally(ctx)
    if not t:
        return ctx.add("C1-trace-totals", "C1", NA, "configured trace log missing")
    total = sum(t["reads"].values()) + sum(t["writes"].values())
    r = ctx.call("main", "nv_register", {"chip": t["chip"], "address": "0xe4fc", "sources": ["traces"],
                                          "trace": ctx.names["trace"]})
    if _failed(ctx, "C1-trace-totals", "C1", r):
        return
    metas = [d for d in walk(r.payload) if isinstance(d.get("accesses"), int) and "lines" in d]
    indexed = metas[0]["accesses"] if metas else None
    ctx.add("C1-trace-totals", "C1", PASS if indexed == total else FAIL,
            f"server indexed {indexed} BAR0 accesses; log has {sum(t['reads'].values())} reads + "
            f"{sum(t['writes'].values())} writes = {total}", r)
    rows = [d for d in walk(r.payload) if d.get("trace") == ctx.names["trace"] and isinstance(d.get("writes"), int)]
    got = (rows[0]["reads"], rows[0]["writes"]) if rows else None
    want = (t["reads"][0xe4fc], t["writes"][0xe4fc])
    ctx.add("C1-register-0xe4fc", "C1", PASS if got == want else FAIL,
            f"nv_register reads/writes {got}; log {want} (e.g. 'vfio_region_write (...region0+0xe4fc, 0xc80, 4)')", r)


# ------------------------------------------------------------------ C2 tail-call writers

def c2(ctx):
    cases = [("0x10a004", "_nv052215rm"), ("0x2240c", "_nv031273rm")]
    for addr, fn in cases:
        cid = f"C2-tail-writer-{addr}"
        listing = objdump_function(ctx, fn)
        if listing is None:
            ctx.add(cid, "C2", NA, "stock object or llvm-objdump unavailable")
            continue
        sites = helper_sites(listing, (WRITE_HELPER,))
        proof = [s for s in sites if s[0] == "jmp" and s[2] == int(addr, 16)]
        if not proof:
            ctx.add(cid, "C2", NA, f"oracle did not find a jmp to {WRITE_HELPER} with ECX={addr} in {fn}: {sites}")
            continue
        r = ctx.call("main", "stock_register_refs", {"address": addr})
        if _failed(ctx, cid, "C2", r):
            continue
        writers = set()
        for d in walk(r.payload):
            if isinstance(d.get("writers"), list):
                writers.update(x if isinstance(x, str) else json.dumps(x) for x in d["writers"])
        ok = any(fn in w for w in writers)
        ctx.add(cid, "C2", PASS if ok else FAIL,
                f"objdump: {fn} sets ECX={addr} then tail-jumps to {WRITE_HELPER}; server writers "
                f"{sorted(writers)[:6]}{'...' if len(writers) > 6 else ''}", r)
    # F3 (inside C2): a sample of the writers listed for 0x1 must each really pass 0x1 in ECX to a write helper.
    r = ctx.call("main", "stock_register_refs", {"address": "0x1"})
    if _failed(ctx, "C2-false-writers-0x1", "C2", r):
        return
    writers = sorted({w for d in walk(r.payload) if isinstance(d.get("writers"), list) for w in d["writers"]
                      if isinstance(w, str)})
    sample = writers[:: max(1, len(writers) // 5)][:5]
    false = []
    for fn in sample:
        listing = objdump_function(ctx, fn)
        if listing is None:
            return ctx.add("C2-false-writers-0x1", "C2", NA, "llvm-objdump unavailable")
        if not any(s[2] == 1 for s in helper_sites(listing, ECX_WRITE_HELPERS)):
            false.append(fn)
    ctx.add("C2-false-writers-0x1", "C2", PASS if not false else FAIL,
            f"{len(writers)} writers listed for 0x1; sampled {len(sample)}, {len(false)} pass no ECX=0x1 to "
            f"{ECX_WRITE_HELPERS}: {false}", r)


# ------------------------------------------------------------------ C3 nvdriver constants

def volt_struct_fields(src):
    """Field initialisers of the struct literal in parse_vbios_volt_devices: {field: initialiser text}."""
    text = Path(src).read_text()
    m = re.search(r"fn parse_vbios_volt_devices\b(.*?)\n}\n", text, re.S)
    if not m:
        return None
    lit = re.search(r"=\s*([A-Z]\w*)\s*\{", m.group(1))  # `out[n] = VbiosVoltDevice {`
    if not lit:
        return None
    body, depth, items, cur = m.group(1)[lit.end():], 0, [], ""
    for ch in body:  # split the literal's top level on commas, stopping at its closing brace
        if ch == "{":
            depth += 1
        elif ch == "}":
            if depth == 0:
                break
            depth -= 1
        if ch == "," and depth == 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
    items.append(cur)
    out = {}
    for item in (x.strip() for x in items):
        if item:
            name, _, init = item.partition(":")
            out[name.strip()] = init.strip() or name.strip()  # shorthand `dev_type,` initialises from a local
    return out


def c3(ctx):
    src = Path(ctx.cfg.get("nvdriver_src") or "/") / "src/nvidia/src/gpu/pmu_volt.rs"
    if not src.is_file():
        return ctx.add("C3-constant-labels", "C3", NA, f"{src} missing")
    fields = volt_struct_fields(src) or {}
    const = sorted(k for k, v in fields.items() if re.fullmatch(r"0x[0-9a-fA-F_]+|\d[\d_]*|[A-Z][A-Z0-9_]+", v))
    if not const:
        return ctx.add("C3-constant-labels", "C3", NA, f"no constant initialisers found in {src}")
    r = ctx.call("main", "nvrs_vbios", {"image": ctx.names["gv100_image"], "commands": ["volt-devices"]})
    if _failed(ctx, "C3-constant-labels", "C3", r):
        return
    def labelled(field):
        for d in walk(r.payload):
            if field in d and "constant" in json.dumps(d[field]).lower():
                return True
            for k, v in d.items():
                if "constant" in k.lower() and field in json.dumps(v):
                    return True
                if isinstance(v, str) and field in v and "constant" in v.lower():  # e.g. the evidence note
                    return True
        return False
    unlabelled = [f for f in const if not labelled(f)]
    ctx.add("C3-constant-labels", "C3", PASS if not unlabelled else FAIL,
            f"nvdriver {src.name} fills {const} from constants, not the VBIOS table; unlabelled in nvrs_vbios: "
            f"{unlabelled}", r)
    r = ctx.call("main", "nvrs_diff", {"chip": "GV100"}, timeout=900)
    if _failed(ctx, "C3-diff-completeness", "C3", r):
        return
    text = payload_text(r)
    emitted = sorted(k for k in fields if k != "index")
    absent = [f for f in emitted if f not in text]
    ctx.add("C3-diff-completeness", "C3", PASS if not absent else FAIL,
            f"voltage fields nvdriver emits {emitted}; not listed as compared or not comparable: {absent}", r)


# ------------------------------------------------------------------ C4 census I/O reads

def census_cli(ctx, key):
    """Full census through the tree's CLI in a session's sandbox (same cache the server uses)."""
    s = ctx.session(key)
    out = ctx.a.work / f"census-{key}.json"
    env = sandbox.env_for(ctx.a.tree, s.home, {"VBIOSLAB_INDEX": str(s.index)})
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-m", "vbioslab", "program-census", "--out", str(out)], cwd=str(s.home),
                       env=env, capture_output=True, text=True, timeout=1800)
    if p.returncode or not out.is_file():
        return None, f"program-census rc={p.returncode}: {p.stderr[-300:]}", time.monotonic() - t0
    return json.loads(out.read_text()), None, time.monotonic() - t0


def census_tally(census):
    hist, ops = collections.Counter(), collections.Counter()
    for p in census.get("programs", []):
        for form, n in (p.get("opcode_histogram") or {}).items():
            mnem = form.split()[0]
            if mnem in ("iord", "iords", "iowr", "iowrs"):
                hist[mnem] += n
        for acc in p.get("io_accesses") or []:
            op = str(acc.get("operation") or acc.get("form") or "").split()[0]
            ops[op] += 1
    return hist, ops


def c4(ctx, key="main", cid="C4-io-read-tally"):
    census, err, secs = census_cli(ctx, key)
    if census is None:
        return ctx.add(cid, "C4", FAIL, err)
    hist, ops = census_tally(census)
    reads_h, reads_a = hist["iord"] + hist["iords"], ops["iord"] + ops["iords"] + ops["read"]
    writes_h, writes_a = hist["iowr"] + hist["iowrs"], ops["iowr"] + ops["iowrs"] + ops["write"]
    cache = (census.get("cache") or {}).get("status")
    ok = reads_h == reads_a and writes_h == writes_a and reads_h > 0
    ctx.rep.add("oracle" if key == "main" else "upgrade", cid, PASS if ok else FAIL,
                f"envydis opcode tally of reachable code: iord {reads_h}, iowr {writes_h}; extracted I/O accesses: "
                f"reads {reads_a}, writes {writes_a} (census cache {cache}, schema {census.get('schema')})",
                defect="C4", seconds=secs)


# ------------------------------------------------------------------ C5 initregs vs trace

def all_rows(ctx, key, tool, args, rows_key):
    """Every row of a possibly paged reply."""
    r = ctx.call(key, tool, args, timeout=900)
    if isinstance(r, Exception) or r.is_error or not isinstance(r.payload, dict):
        return r, None
    rows = r.payload.get(rows_key)
    page = r.payload.get("page") if isinstance(r.payload.get("page"), dict) else r.payload
    if isinstance(rows, list) and page.get("next_offset") is not None:
        more, _, err = page_rows(ctx.session(key), tool, args, page.get("limit") or 200, rows_key, 900)
        rows = more if not err else None
    return r, rows


def row_fields(row):
    """(register, status, reported writes) from a comparison row, tolerant of nesting."""
    reg = status = writes = None
    for d in walk(row):
        if reg is None and isinstance(d.get("register"), (int, str)) and "role" in d:
            reg = d["register"]
        if status is None and isinstance(d.get("status"), str) and ("trace" in d or "reads" in d):
            status, writes = d["status"], d.get("writes")
    if isinstance(reg, str):
        try:
            reg = int(reg, 0)
        except ValueError:
            reg = None
    return reg, status, writes


def c5(ctx):
    t = trace_tally(ctx)
    if not t:
        return ctx.add("C5-trace-consistency", "C5", NA, "configured trace log missing")
    r, rows = all_rows(ctx, "main", "vbios_initregs_vs_trace",
                       {"image": ctx.names["gm107_image"], "chip": t["chip"], "trace": ctx.names["trace"]}, "rows")
    if _failed(ctx, "C5-trace-consistency", "C5", r):
        pass
    elif rows is None:
        ctx.add("C5-trace-consistency", "C5", FAIL, f"no rows: {r.error_text() or 'paging failed'}", r)
    else:
        wrong, written, n = [], 0, 0
        for row in rows:
            reg, status, writes = row_fields(row)
            if reg is None or status is None:
                continue
            n += 1
            log_w = t["writes"][reg]
            written += status.startswith("written")
            if status in ("not_seen", "read_only") and log_w:
                wrong.append((hex(reg), status, log_w))
            elif isinstance(writes, int) and writes != log_w:
                wrong.append((hex(reg), f"writes={writes}", log_w))
        ctx.add("C5-trace-consistency", "C5", PASS if n and not wrong else FAIL,
                f"{n} rows, {written} written_*; {len(wrong)} contradict the log (register, reply, log writes): "
                f"{wrong[:4]}", r)
    # Identity precondition: a GP104 image against the GM107 trace must be refused or labelled cross-board.
    r = ctx.call("main", "vbios_initregs_vs_trace", {"image": ctx.names["gp104_image"], "chip": t["chip"],
                                                      "trace": ctx.names["trace"]})
    if not _failed(ctx, "C5-identity-precondition", "C5", r):
        text = payload_text(r)
        ok = r.is_error or re.search(r"cross[-_ ]?(board|chip)|identity[_ ]mismatch|chip[_ ]mismatch", text, re.I)
        ctx.add("C5-identity-precondition", "C5", PASS if ok else FAIL,
                "GP104 image (10de:1b81) vs GM107 trace: " + ("refused/labelled" if ok else
                "compared silently as if the same board"), r)
    # No trace for the chip: an error, not empty rows.
    r = ctx.call("main", "vbios_initregs_vs_trace", {"image": ctx.names["gp104_image"], "chip": "GP104"})
    if not _failed(ctx, "C5-no-trace-for-chip", "C5", r):
        ok = r.is_error or any(d.get("evidence_status") == "not_available" for d in walk(r.payload))
        ctx.add("C5-no-trace-for-chip", "C5", PASS if ok else FAIL,
                "no trace configured for GP104: " + ("not_available/error" if ok else
                f"empty answer {payload_text(r)[:120]}"), r)


# ------------------------------------------------------------------ C6 corpus query names and values

def c6(ctx):
    facts = index_facts(ctx, ctx.session("main").index)
    if not facts:
        return ctx.add("C6-device-forms", "C6", NA, "index unreadable")
    want = facts["by_device"][0x1381]
    a = ctx.call("main", "vbios_select", {"where": ["device=10de:1381"], "limit": 1})
    b = ctx.call("main", "vbios_select", {"where": ["device=0x1381"], "limit": 1})
    if _failed(ctx, "C6-device-forms", "C6", a) or _failed(ctx, "C6-device-forms", "C6", b) or \
            _index_refused(ctx, "C6-device-forms", "C6", a):
        return
    control = lambda: ctx.call("main", "vbios_census", {})
    ca = a.payload.get("count") if isinstance(a.payload, dict) else None
    cb = b.payload.get("count") if isinstance(b.payload, dict) else None
    ok = ca == want and (cb == want or names_rejected(b, "10de:1381"))
    ctx.add("C6-device-forms", "C6", PASS if ok else FAIL,
            f"index JSON: {want} images with device 0x1381; device=10de:1381 -> {ca}; device=0x1381 -> "
            f"{cb if not b.is_error else 'error'}", b)
    probes = [("where", "generation=Maxwell", "Maxwell"), ("where", "has:memory_tables", "memory_tables"),
              ("where", "has:pll_inf", "pll_inf")]
    for field, cond, name in probes:
        r = ctx.call("main", "vbios_census", {field: [cond]})
        if _failed(ctx, f"C6-{cond}", "C6", r) or _index_refused(ctx, f"C6-{cond}", "C6", r):
            continue
        known = name in facts["sections"]
        ok = names_rejected(r, name, control)
        ctx.add(f"C6-{cond}", "C6", PASS if ok else FAIL,
                f"'{name}' {'is' if known else 'is not'} a section/value in the index; reply "
                + ("rejects it naming valid values" if ok else f"is a silent answer {payload_text(r)[:100]}"), r)


# ------------------------------------------------------------------ C7 index stamp and fresh index

def stale_index(ctx):
    """An index built by another release: --stale-index, the configured one if its stamp differs, else the newest
    other inventory in the cache source whose stamp differs from the server version."""
    if ctx.a.stale_index:
        return ctx.a.stale_index
    want = f"vbios-lab {ctx.version}"
    if stamp_of(ctx.a.index) != want:
        return ctx.a.index
    others = sorted(Path(ctx.a.cache_src).glob("corpus-inventory*.json"), key=lambda p: p.stat().st_mtime,
                    reverse=True)
    return next((p for p in others if stamp_of(p) not in (None, want)), None)


STALE_WORDS = re.compile(r"stale|mismatch|differ|rebuil|older|out of date|outdated", re.I)


def check_stale_index(ctx, part, cid, key):
    idx = stale_index(ctx)
    if not idx:
        return ctx.rep.add(part, cid, NA, "no index with a different stamp available", defect="C7")
    stamp = stamp_of(idx)
    r = ctx.call(key, "vbios_census", {"where": ["has:pll_info"]}, index_src=idx)
    if isinstance(r, Exception):
        return ctx.rep.add(part, cid, FAIL, f"{type(r).__name__}: {r}", defect="C7")
    text = payload_text(r)
    ok = (stamp in text or (stamp or "").split()[-1] in text) and (r.is_error or STALE_WORDS.search(text))
    ctx.rep.add(part, cid, PASS if ok else FAIL,
                f"index stamped {stamp!r}, server {ctx.version}: reply " +
                ("refuses or flags the stamp" if ok else f"serves it silently: {text[:120]}"),
                defect="C7", bytes=r.size)


def c7(ctx):
    check_stale_index(ctx, "oracle", "C7-stale-index-detected", "stale")
    fresh = ctx.a.fresh_index or (ctx.a.index if stamp_of(ctx.a.index) == f"vbios-lab {ctx.version}" else None)
    if not fresh:
        return ctx.add("C7-fresh-index-count", "C7", NA,
                       f"no index built by {ctx.version} (pass --fresh-index; build: python3 -m vbioslab inventory)")
    facts = index_facts(ctx, fresh)
    r = ctx.call("fresh", "vbios_census", {"where": ["has:pll_info"]}, index_src=fresh)
    if _failed(ctx, "C7-fresh-index-count", "C7", r) or _index_refused(ctx, "C7-fresh-index-count", "C7", r):
        return
    p = r.payload if isinstance(r.payload, dict) else {}
    got = {p.get("matched"), (p.get("matched") or 0) + (p.get("excluded_identity_conflicts") or 0)}
    ctx.add("C7-fresh-index-count", "C7", PASS if facts["pll_decoded"] in got else FAIL,
            f"fresh index {fresh.name} ({facts['stamp']}): {facts['pll_decoded']} records decode pll_info; census "
            f"has:pll_info -> {p.get('matched')}", r)


# ------------------------------------------------------------------ C8 / C9 stock HAL

def binding_chips(payload, fn):
    chips = set()
    for d in walk(payload):
        for k, v in d.items():
            if CHIP_RE.match(k) and v == fn:
                chips.add(k)
            if CHIP_RE.match(k) and isinstance(v, dict) and fn in json.dumps(v.get("slots", {})):
                chips.add(k)
    return chips


def c8(ctx):
    fn, obj = "_nv050393rm", "Perf"
    # Oracle: a private binder run on every chip in an empty stock HAL cache.
    r0 = ctx.call("private", "stock_hal", {"object": obj, "compact": True}, caches=())
    if _failed(ctx, "C8-function-chips", "C8", r0):
        return
    want = binding_chips(r0.payload, fn)
    if not want:
        return ctx.add("C8-function-chips", "C8", NA, f"private {obj} run bound {fn} on no chip: {r0.error_text()}")
    r = ctx.call("main", "stock_hal", {"function": fn})
    if _failed(ctx, "C8-function-chips", "C8", r):
        return
    got = set()
    for d in walk(r.payload):
        if d.get("object") == obj and isinstance(d.get("tags"), list):
            got.update(d["tags"])
    missing = sorted(want - got)
    text = payload_text(r)
    partial = any(d.get("evidence_status") == "partial" for d in walk(r.payload)) and all(c in text for c in missing)
    ok = not missing or partial
    ctx.add("C8-function-chips", "C8", PASS if ok else FAIL,
            f"private run binds {fn} on {len(want)} chips; function= reply lists {sorted(got)}" +
            (f"; missing {missing} " + ("declared partial" if partial else "without saying so") if missing else ""), r)


def keyset(obj):
    return {k for d in walk(obj) for k in d}


def c9(ctx):
    base = {"object": "ClockManager", "tags": ["GV100"]}
    a = ctx.call("hal", "stock_hal", base, caches=())
    b = ctx.call("hal", "stock_hal", {**base, "fields": [0, 8]})
    c = ctx.call("hal", "stock_hal", base)
    for r in (a, b, c):
        if _failed(ctx, "C9-fields-leak", "C9", r):
            return
    leaked = sorted(keyset(c.payload) - keyset(a.payload))
    ctx.add("C9-fields-leak", "C9", PASS if not leaked else FAIL,
            f"same request before/after a fields= request: {len(a.text or '')} vs {len(c.text or '')} chars; "
            f"new keys {leaked[:6]}", c)


# ------------------------------------------------------------------ C10 profile names and coverage

def c10(ctx):
    img = ctx.names["gv100_image"]
    r = ctx.call("main", "vbios_profile", {"image": img, "sections": ["no_such_section"]})
    if not _failed(ctx, "C10-unknown-section", "C10", r):
        ok = names_rejected(r, "no_such_section", lambda: ctx.call("main", "vbios_profile", {"image": img}))
        ctx.add("C10-unknown-section", "C10", PASS if ok else FAIL,
                "unknown section " + ("rejected" if ok else f"answered {payload_text(r)[:100]}"), r)
    facts = index_facts(ctx, ctx.session("main").index)
    decoded = sorted(k for k, v in (facts or {}).get("fixtures", {}).get(img, {}).items() if v == "decoded")
    if not decoded:
        return ctx.add("C10-decoded-exposed", "C10", NA, f"index has no decoded sections for {img}")
    r = ctx.call("main", "vbios_profile", {"image": img})
    if _failed(ctx, "C10-decoded-exposed", "C10", r):
        return
    text = payload_text(r)
    hidden = [k for k in decoded if k not in text]
    ctx.add("C10-decoded-exposed", "C10", PASS if not hidden else FAIL,
            f"index decodes {len(decoded)} sections of {img}; profile neither exposes nor lists: {hidden}", r)


# ------------------------------------------------------------------ C11 missing sources

def c11(ctx):
    nvd = ctx.cfg.get("nvdriver")
    bad_rev = "no-such-rev-qualify"
    rc = subprocess.run(["git", "-C", str(nvd), "rev-parse", "--verify", "-q", bad_rev], capture_output=True).returncode
    r = ctx.call("badrev", "nv_register", {"chip": "GV100", "address": "0x10a004", "sources": ["nvdriver"]},
                 extra={"VBIOSLAB_NVDRIVER_REV": bad_rev})
    if not _failed(ctx, "C11-bad-nvdriver-rev", "C11", r):
        ok = rc != 0 and names_rejected(r, bad_rev)
        ctx.add("C11-bad-nvdriver-rev", "C11", PASS if ok else FAIL,
                f"git rev-parse {bad_rev} exit {rc}; reply " + ("reports the source unavailable" if ok else
                f"reads as a negative: {payload_text(r)[:140]}"), r)
    bad_swref = "/nonexistent/qualify-swref"
    r = ctx.call("noswref", "nv_register", {"chip": "GV100", "address": "0x1000", "sources": ["name"]},
                 extra={"VBIOSLAB_SWREF": bad_swref})
    if not _failed(ctx, "C11-missing-swref", "C11", r):
        ok = names_rejected(r, bad_swref) or names_rejected(r, "swref")
        ctx.add("C11-missing-swref", "C11", PASS if ok else FAIL,
                "swref directory missing; reply " + ("says so" if ok else f"reads as no names: {payload_text(r)[:140]}"), r)
    img = ctx.names["no_bit_i_image"]
    prof = ctx.call("main", "vbios_profile", {"image": img})
    path = None
    if isinstance(prof, mcpclient.Reply) and isinstance(prof.payload, dict):
        path = (prof.payload.get("identity") or {}).get("path")
    toks = rom_bit_tokens(path) if path and Path(path).is_file() else None
    if toks is None:
        ctx.add("C11-no-init-scripts", "C11", NA, f"cannot read BIT tokens of {img} ({path})")
    elif "I" in toks:  # (an empty list means no BIT table at all)
        ctx.add("C11-no-init-scripts", "C11", NA, f"fixture {img} has a BIT 'I' token after all: {toks}")
    else:
        r = ctx.call("main", "vbios_initregs", {"image": img, "limit": 5})
        if not _failed(ctx, "C11-no-init-scripts", "C11", r):
            p = r.payload if isinstance(r.payload, dict) else {}
            ok = r.is_error or any(d.get("evidence_status") == "not_available" for d in walk(p))
            ctx.add("C11-no-init-scripts", "C11", PASS if ok and p.get("complete") is not True else FAIL,
                    f"raw BIT tokens {''.join(toks) or 'none (no BIT table)'} (no 'I'); reply complete={p.get('complete')} "
                    f"evidence_status={[d.get('evidence_status') for d in walk(p) if 'evidence_status' in d][:3]}", r)
    r = ctx.call("main", "nv_register", {"chip": "GM107", "address": "0xe4fc", "sources": ["traces"],
                                          "trace": "no_such_trace"})
    if not _failed(ctx, "C11-unknown-trace", "C11", r):
        ok = names_rejected(r, "no_such_trace")
        ctx.add("C11-unknown-trace", "C11", PASS if ok else FAIL,
                "unknown trace " + ("rejected" if ok else f"answered {payload_text(r)[:120]}"), r)


# ------------------------------------------------------------------ consumer review 2026-12-21 (R1, R2, R5)

def r1(ctx):
    """evidence_lookup nvdriver: a name that exists in nvdriver source is found, and the count equals the lines git
    grep finds at the reply's commit (review #1: gddr5x_timings answered not_found 'every indexed line')."""
    nvd = ctx.cfg.get("nvdriver")
    q = "gddr5x_timings"
    r = ctx.call("main", "evidence_lookup", {"query": q, "limit": 200})
    if _failed(ctx, "R1-evidence-nvdriver-complete", "R1", r):
        return
    src = ((r.payload or {}).get("sources") or {}).get("nvdriver") or {}
    commit = src.get("commit")
    g = subprocess.run(["git", "-C", str(nvd), "grep", "-I", "-i", "-c", "-F", q, commit or "HEAD"],
                       capture_output=True, text=True)
    want = sum(int(l.rsplit(":", 1)[1]) for l in g.stdout.splitlines() if ":" in l)
    ok = commit and src.get("evidence_status") == "found" and src.get("count") == want
    ctx.add("R1-evidence-nvdriver-complete", "R1", PASS if ok else FAIL,
            f"git grep -i '{q}' at {str(commit)[:12]}: {want} lines; reply nvdriver {src.get('evidence_status')} "
            f"count {src.get('count')}", r)


def r2(ctx):
    """nv_register: no configured trace for the chip is not_available, not not_found; an unknown chip is an error."""
    chips = {str(t.get("chip", "")).upper() for t in ctx.cfg.get("traces") or []} | {"GV100"}  # GV100: git-stored trace
    chip = next(c for c in ("GP104", "GP102", "GM204", "TU102") if c not in chips)
    r = ctx.call("main", "nv_register", {"chip": chip, "address": "0x88000", "sources": ["traces"]})
    if not _failed(ctx, "R2-no-trace-not-available", "R2", r):
        st = (r.payload or {}).get("traces_evidence_status")
        ctx.add("R2-no-trace-not-available", "R2", PASS if st == "not_available" else FAIL,
                f"configured trace chips {sorted(chips)}; {chip} traces_evidence_status {st}", r)
    r = ctx.call("main", "nv_register", {"chip": "GX999", "address": "0x0", "sources": ["name"]})
    ok = r.is_error and "GX999" in (r.text or "")
    ctx.add("R2-unknown-chip-error", "R2", PASS if ok else FAIL,
            "unknown chip GX999 " + ("rejected" if ok else f"answered: {payload_text(r)[:140]}"), r)


def r5(ctx):
    """nv_register nvdriver rows: one row per source line (review #5: 60,678 rows were 14,444 lines); paging with
    nvdriver_offset/limit reconstructs `count` lines with no duplicate (path, line), and the semantic candidates page
    with them to candidate_count (0x18 has hundreds, which alone exceeded the budget before)."""
    rows, cands, offset, count, ccount, r = [], [], 0, None, None, None
    while offset is not None and len(rows) + len(cands) < 40000:
        r = ctx.call("main", "nv_register", {"chip": "GV100", "address": "0x18", "sources": ["nvdriver"],
                                              "nvdriver_offset": offset, "nvdriver_limit": 50})
        if _failed(ctx, "R5-nvdriver-lines-unique", "R5", r):
            return
        n = (r.payload or {}).get("nvdriver") or {}
        s = (r.payload or {}).get("nvdriver_semantic") or {}
        count, ccount = n.get("count"), s.get("candidate_count")
        rows += [(x.get("path"), x.get("line")) for x in n.get("lines") or []]
        cands += [json.dumps(c, sort_keys=True) for c in s.get("candidates") or []]
        nxt = [o for o in (n.get("next_offset"), s.get("next_offset")) if o is not None]
        offset = min(nxt) if nxt else None
    ok = count is not None and len(rows) == count == len(set(rows)) and ccount is not None and len(cands) == ccount
    ctx.add("R5-nvdriver-lines-unique", "R5", PASS if ok else FAIL,
            f"lines: count {count}, paged {len(rows)}, distinct (path, line) {len(set(rows))}; semantic candidates: "
            f"count {ccount}, paged {len(cands)}", r)


def r3(ctx):
    """vbios_initregs_vs_trace summary (owner ruling): overlapping classes are kept and every aggregate is reproduced
    by counting the rows themselves (review #3: the old summary hid 6 registers with a differing write)."""
    import collections
    t = trace_tally(ctx)
    if not t:
        return ctx.add("R3-summary-reconciles-with-rows", "R3", NA, "configured trace log missing")
    args = {"image": ctx.names["gm107_image"], "chip": t["chip"], "trace": ctx.names["trace"]}
    r, rows = all_rows(ctx, "main", "vbios_initregs_vs_trace", args, "rows")
    if _failed(ctx, "R3-summary-reconciles-with-rows", "R3", r) or rows is None:
        if rows is None and not isinstance(r, Exception):
            ctx.add("R3-summary-reconciles-with-rows", "R3", FAIL, "rows could not be paged", r)
        return
    trace = ctx.names["trace"]
    p = r.payload
    statuses = collections.defaultdict(set)
    row_counts = collections.Counter()
    for row in rows:
        reg, status, _w = row_fields(row)
        if reg is None or status is None:
            continue
        row_counts[status] += 1
        statuses[reg].add(status)
    with_status = collections.Counter(s for ss in statuses.values() for s in ss)
    sets = collections.Counter("+".join(sorted(ss)) for ss in statuses.values())
    both = sum(1 for ss in statuses.values() if {"written_match", "written_diff"} <= ss)
    got = {"row_counts": (p.get("row_counts") or {}).get(trace), "registers_with_status":
           (p.get("registers_with_status") or {}).get(trace), "registers_total": (p.get("registers_total") or {}).get(trace),
           "matching_and_differing": ((p.get("register_overlaps") or {}).get(trace) or {}).get("matching_and_differing_write")}
    want = {"row_counts": dict(row_counts), "registers_with_status": dict(with_status), "registers_total": len(statuses),
            "matching_and_differing": both}
    reply_sets = (p.get("register_status_sets") or {}).get(trace)
    sets_ok = isinstance(reply_sets, dict) and sum(v if isinstance(v, int) else len(v) for v in reply_sets.values()) == len(statuses)
    ok = got == want and sets_ok
    ctx.add("R3-summary-reconciles-with-rows", "R3", PASS if ok else FAIL,
            f"{len(rows)} rows, {len(statuses)} registers; recounted from rows {want}; reply {got}; status sets sum "
            f"{'= registers_total' if sets_ok else 'MISMATCH'} ({dict(sets)})", r)


def r4(ctx):
    """stock_callsites function= (owner ruling): proven, slot candidates and ownership conflicts are separate groups;
    no site is in two groups, each group's count equals its rows, and only resolved receivers are proven."""
    r = ctx.call("main", "stock_callsites", {"function": "_nv030444rm"})
    if _failed(ctx, "R4-callsite-groups", "R4", r):
        return
    p, problems, seen = r.payload or {}, [], {}
    groups = {"proven": "callsites_proven", "slot_candidates": "callsites_slot_candidates",
              "ownership_conflict": "callsites_ownership_conflict"}
    for g, key in groups.items():
        rows = p.get(key)
        if not isinstance(rows, list):
            problems.append(f"no {key} list"); continue
        if ((p.get("counts") or {}).get(g) or {}).get("callsites") != len(rows):
            problems.append(f"{g} count != rows ({len(rows)})")
        for row in rows:
            k = (row.get("caller"), row.get("instruction"))
            if k in seen:
                problems.append(f"{k} in {seen[k]} and {g}")
            seen[k] = g
            cls = (row.get("receiver") or {}).get("class")
            if g == "proven" and not cls:
                problems.append(f"proven site {k} has no resolved receiver")
            if g == "slot_candidates" and cls:
                problems.append(f"candidate {k} has a resolved receiver {cls}")
    total = sum(((p.get("counts") or {}).get(g) or {}).get("callsites", 0) for g in groups)
    ctx.add("R4-callsite-groups", "R4", PASS if not problems else FAIL,
            ("; ".join(problems[:4]) if problems else
             f"{total} sites: " + ", ".join(f"{g} {len(p.get(k) or [])}" for g, k in groups.items())
             + f"; direct_calls stated: {bool(p.get('direct_calls'))}"), r)


def r6(ctx):
    """stock_hal fields= over a bound slot (fresh review #1): every slot= answer that names a function must appear in
    fields= for the same offset as a function pointer, never as 'not written'."""
    r = ctx.call("main", "stock_hal", {"object": "ClockManager", "tags": ["GM107"], "max_reply_bytes": 1048576})
    if _failed(ctx, "R6-fields-bound-slots", "R6", r):
        return
    slots = ((r.payload or {}).get("tags") or {}).get("GM107", {}).get("slots") or {}
    sample = sorted(slots, key=lambda k: int(k, 16))[:3] + sorted(slots, key=lambda k: int(k, 16))[-2:]
    f = ctx.call("main", "stock_hal", {"object": "ClockManager", "tags": ["GM107"], "compact": True,
                                       "fields": [{"offset": s, "width": 8} for s in sample]})
    if _failed(ctx, "R6-fields-bound-slots", "R6", f):
        return
    rows = {x["offset"]: x for x in (((f.payload or {}).get("tags") or {}).get("GM107") or {}).get("fields") or []}
    bad = [s for s in sample if not any(p.get("function") == slots[s] for p in (rows.get(s) or {}).get("function_pointers") or [])]
    ctx.add("R6-fields-bound-slots", "R6", PASS if slots and not bad else FAIL,
            f"{len(slots)} bound slots; fields for {sample} report the bound function: "
            + ("all" if not bad else f"missing for {bad}"), f)


def r7(ctx):
    """nv_register with a lossy trace (fresh review #2): counts from a trace that lost events are partial, never found."""
    r = ctx.call("main", "nv_register", {"chip": "GV100", "address": "0x0", "sources": ["traces"]})
    if _failed(ctx, "R7-lossy-trace-partial", "R7", r):
        return
    p = r.payload or {}
    lost = sum(int(x.get("lost_events_between_first_and_last") or 0) for x in p.get("traces") or [])
    meta_lost = sum(int(m.get("lost_events") or 0) for m in p.get("trace_meta") or [] if isinstance(m, dict))
    st = p.get("traces_evidence_status")
    if not (lost or meta_lost):
        return ctx.add("R7-lossy-trace-partial", "R7", NA, "no lossy trace configured for GV100", r)
    ctx.add("R7-lossy-trace-partial", "R7", PASS if st == "partial" else FAIL,
            f"GV100 0x0: lost events between first and last {lost} (trace total {meta_lost}); status {st}", r)


def r8(ctx):
    """Third review D1/D2: a block+offset placeholder is not a register name, and a non-register NVIDIA symbol is not
    the register's NVIDIA name. Oracle: envytools `lookup` output itself (a placeholder is BLOCK+0xOFF where lookup at
    address - offset does not give BLOCK as a register) and the swref header's declared device ranges."""
    r = ctx.call("main", "nv_register", {"chip": "GM107", "address": "0x9ff0", "sources": ["name"]})
    if not _failed(ctx, "R8-placeholder-not-a-name", "R8", r):
        p = r.payload or {}
        ok = p.get("name") is None and p.get("name_evidence_status") == "not_found" and p.get("block")
        ctx.add("R8-placeholder-not-a-name", "R8", PASS if ok else FAIL,
                f"GM107 0x9ff0: name {p.get('name')!r}, block {p.get('block')!r}, status {p.get('name_evidence_status')}", r)
    r = ctx.call("main", "nv_register", {"chip": "GP104", "address": "0x0", "sources": ["name"]})
    if not _failed(ctx, "R8-register-names-apart", "R8", r):
        p = r.payload or {}
        st = p.get("nvidia_names_evidence_status")
        names = (p.get("nvidia_names") or {}).get("requested_family") if isinstance(p.get("nvidia_names"), dict) else None
        regs = [n for n in names or [] if n.get("address_space") == "inside_device_range"]
        ok = (st == "found") == bool(regs)
        ctx.add("R8-register-names-apart", "R8", PASS if ok else FAIL,
                f"GP104 0x0: {len(regs)} BAR0 register name(s) in the requested family; top-level status {st}", r)


def r9(ctx):
    """Third review D5: stock_register_refs not_found states what was not searched (same text as nv_register's
    stock_static), so it cannot read as 'the stock driver never accesses this register'."""
    r = ctx.call("main", "stock_register_refs", {"address": "0x0"})
    if _failed(ctx, "R9-register-refs-scope", "R9", r):
        return
    p = r.payload or {}
    ok = p.get("evidence_status") != "not_found" or bool(p.get("not_searched"))
    ctx.add("R9-register-refs-scope", "R9", PASS if ok else FAIL,
            f"status {p.get('evidence_status')}; not_searched {'present' if p.get('not_searched') else 'MISSING'}", r)


def r10(ctx):
    """Third review D3: nvrs_diff never counts an out-of-scope comparison as a disagreement. Every disagreement row is
    in scope, the family's disagree total equals its disagreement rows, and agree + disagree + out_of_scope +
    not_compared adds up per field to the images selected."""
    r = ctx.call("main", "nvrs_diff", {"chip": "GP104", "max_reply_bytes": 1048576}, timeout=900)
    if _failed(ctx, "R10-nvrs-diff-scope", "R10", r):
        return
    p, problems = r.payload or {}, []
    rows = [d for d in p.get("disagreements") or [] if str(d.get("family", "GP104")).upper() == "GP104"]
    oos = [d for d in rows if "out-of-scope" in json.dumps(d)]
    if oos:
        problems.append(f"{len(oos)} out-of-scope rows listed as disagreements")
    fam = (p.get("families") or {}).get("GP104") or {}
    if fam.get("disagree") != len(rows):
        problems.append(f"families.GP104.disagree {fam.get('disagree')} != {len(rows)} rows")
    ctx.add("R10-nvrs-diff-scope", "R10", PASS if not problems else FAIL,
            "; ".join(problems) or f"GP104: {len(rows)} in-scope disagreements, family totals {fam}", r)


def r11(ctx):
    """Fourth review: stock_callsites function= leads with attribution_status consistent with its groups, and states
    the GPU-receiver blind spot for a GPU-slot function."""
    r = ctx.call("main", "stock_callsites", {"function": "_nv030444rm"})
    if _failed(ctx, "R11-attribution-status", "R11", r):
        return
    p = r.payload or {}
    n = {g: len(p.get("callsites_" + g) or []) for g in ("proven", "slot_candidates", "ownership_conflict")}
    want = "proven" if n["proven"] else ("unproven" if sum(n.values()) else "none")
    keys = list(p)
    gpu = any(b.get("object") == "GPU" for b in p.get("bindings") or [])
    ok = (p.get("attribution_status") == want and keys.index("attribution_status") < keys.index("counts")
          and (not gpu or "GPU object itself" in (p.get("attribution") or "")))
    ctx.add("R11-attribution-status", "R11", PASS if ok else FAIL,
            f"groups {n}; attribution_status {p.get('attribution_status')} (want {want}); GPU-bound {gpu}", r)


def r12(ctx):
    """Fourth review: nvdriver literal counts are labelled text matches; a small address carries the warning."""
    out = {}
    for addr in ("0x0", "0x10a004"):
        r = ctx.call("main", "nv_register", {"chip": "GV100", "address": addr, "sources": ["nvdriver"],
                                              "nvdriver_limit": 1})
        if _failed(ctx, "R12-nvdriver-count-label", "R12", r):
            return
        out[addr] = (r.payload or {}).get("nvdriver") or {}
    ok = ("small_address_warning" in out["0x0"] and "small_address_warning" not in out["0x10a004"]
          and "not a count of references" in str(out["0x0"].get("count_counts")))
    ctx.add("R12-nvdriver-count-label", "R12", PASS if ok else FAIL,
            f"0x0 warning {'present' if 'small_address_warning' in out['0x0'] else 'MISSING'}; 0x10a004 warning "
            f"{'absent' if 'small_address_warning' not in out['0x10a004'] else 'PRESENT'}", r)


TASKS = {"C1": c1, "C2": c2, "C3": c3, "C4": c4, "C5": c5, "C6": c6, "C7": c7, "C8": c8, "C9": c9, "C10": c10,
         "C11": c11, "R1": r1, "R2": r2, "R3": r3, "R4": r4, "R5": r5, "R6": r6, "R7": r7, "R8": r8, "R9": r9, "R10": r10, "R11": r11, "R12": r12}


def run_all(ctx, only=None):
    try:
        for name, fn in TASKS.items():
            if only and name not in only:
                continue
            try:
                fn(ctx)
            except Exception as e:  # a broken task is a failed qualification, not a crash of the harness
                ctx.add(f"{name}-harness", name, FAIL, f"task raised {type(e).__name__}: {e}")
    finally:
        ctx.close()


# ------------------------------------------------------------------ part 5: upgrade over populated caches

def callsite_schemas(home):
    out = {}
    for p in sorted((Path(home) / ".cache/vbios-lab/callsites").glob("*.json")):
        try:
            with open(p) as f:
                out[p.name[:12]] = json.load(f).get("schema")
        except ValueError:
            out[p.name[:12]] = "unreadable"
    return out


def tree_constant(tree, module, name):
    m = re.search(rf"^{name}\s*=\s*(\d+)", (Path(tree) / "vbioslab" / module).read_text(), re.M)
    return int(m.group(1)) if m else None


def upgrade(ctx):
    """Seed a sandbox with the caches a 0.9.0 deployment leaves behind (copies of the user's caches, which the
    0.9.0-era servers wrote: callsite schema 7, census schema 12) and an index built by an older release, then run
    the tree under test: it must flag the index and must not serve the old callsite or census results."""
    try:
        key = "upgrade"
        s = ctx.session(key, index_src=stale_index(ctx) or ctx.a.index)
        before = {"index": stamp_of(s.index), "callsites": callsite_schemas(s.home),
                  "census": sorted(p.name[:12] for p in (s.home / ".cache/vbios-lab/program-census").glob("*.json"))}
        want_schema = tree_constant(ctx.a.tree, "tools_callsites.py", "_INDEX_SCHEMA")
        ctx.rep.add("upgrade", "seeded-state", PASS,
                    f"index {before['index']}; callsite caches {before['callsites']} (tree schema {want_schema}); "
                    f"census caches {before['census']}")
        check_stale_index(ctx, "upgrade", "index-stamp", key)
        listing = objdump_function(ctx, "_nv052215rm")
        r = ctx.call(key, "stock_register_refs", {"address": "0x10a004"})
        after = callsite_schemas(s.home)
        if isinstance(r, Exception):
            ctx.rep.add("upgrade", "callsite-schema", FAIL, str(r), defect="C2")
        else:
            writers = {w for d in walk(r.payload) if isinstance(d.get("writers"), list) for w in d["writers"]
                       if isinstance(w, str)}
            fresh = want_schema in after.values()
            proven = listing and any(x[0] == "jmp" and x[2] == 0x10a004 for x in helper_sites(listing, (WRITE_HELPER,)))
            ok = fresh and "_nv052215rm" in writers
            ctx.rep.add("upgrade", "callsite-schema", PASS if ok else FAIL if proven else NA,
                        f"cache schemas before {before['callsites']} after {after}; tree schema {want_schema}; "
                        f"0x10a004 writers {sorted(writers)} (objdump tail-call writer _nv052215rm)", defect="C2",
                        bytes=r.size)
        c4(ctx, key, "census-version")
    finally:
        ctx.close()
