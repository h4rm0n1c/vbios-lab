#!/usr/bin/env python3
"""vbios-lab qualification harness.

    python3 tools/qualify/qualify.py --tree TREE [--parts hermetic,regress,live,transport,oracle,upgrade] [--work DIR]

Parts (each check ends PASS, FAIL or NOT_AVAILABLE; a build qualifies only when every check is PASS):
  hermetic   unit tests in a sandbox HOME (XDG and VBIOSLAB_* isolated), with an audit hook proving that no file
             under the user's ~/.cache or ~/.config was opened; --legacy-gate also replays today's gate envs
  regress    `python3 -m vbioslab regress` (known answers) in a configured sandbox HOME, with the same isolation audit
  live       configured inputs present, index stamp == server version, provenance of the tree under test
             (commit + dirty flag; a dirty or unverifiable tree is never reported as a clean commit)
  transport  real stdio JSON-RPC on the configured corpus: transport.json (budgets, default and realistic call per
             tool, unknown names, TSV round trip, paging)
  oracle     acceptance tasks C1-C11 against independent oracles (oracles.py)
  upgrade    caches and index left by 0.9.0 (copies) must be detected or rebuilt by the tree under test

The user's ~/.cache/vbios-lab and ~/.config/vbios-lab are only copied, never used in place. No network, no writes
outside --work. Exit status 0 only when every selected check passed.

Gate entries (vbios-lab set): "hermetic" = --parts hermetic with env VBIOSLAB_ENVYTOOLS (replaces unittest and
unittest-no-config); "regress" = --parts regress (replaces the bare `python3 -m vbioslab regress`, which used the user's
HOME); "qualify" = --parts live,transport,oracle,upgrade before a build is served or tagged.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mcpclient  # noqa: E402
import sandbox  # noqa: E402

PASS, FAIL, NA = "PASS", "FAIL", "NOT_AVAILABLE"


class Report:
    def __init__(self):
        self.rows = []

    def add(self, part, cid, status, detail="", **extra):
        detail = " ".join(str(detail).split())
        row = {"part": part, "id": cid, "status": status, "detail": detail, **extra}
        self.rows.append(row)
        size = f" {extra['bytes']}B" if "bytes" in extra else ""
        secs = f" {extra['seconds']:.1f}s" if isinstance(extra.get("seconds"), (int, float)) else ""
        print(f"{status:13} {part}/{cid}{size}{secs} {detail}"[:400], flush=True)
        return status == PASS

    def ok(self):
        # Fail closed: a run with no product check (only the environment check) never qualifies.
        product = [r for r in self.rows if r.get("part") != "environment"]
        return bool(product) and all(r["status"] == PASS for r in self.rows)


# ---------------------------------------------------------------- helpers

def subst(value, names):
    """Replace {name} placeholders in strings, recursively."""
    if isinstance(value, str):
        return re.sub(r"\{(\w+)\}", lambda m: str(names.get(m.group(1), m.group(0))), value)
    if isinstance(value, list):
        return [subst(v, names) for v in value]
    if isinstance(value, dict):
        return {k: subst(v, names) for k, v in value.items()}
    return value


def walk(obj):
    """Every dict nested in obj."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            yield o
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)


NONANSWER = ("not_found", "not_available", "partial")


def names_rejected(reply, name, control=None):
    """True when the reply is an error, or carries an error / evidence_status non-answer, that names `name`.
    An error that does not name the value counts only when `control()` (the same tool with valid input) succeeds,
    so an unrelated failure (index refused, missing module) is not mistaken for name validation."""
    if reply.is_error:
        if name in (reply.text or json.dumps(reply.msg)) or control is None:
            return True
        c = control()
        return isinstance(c, mcpclient.Reply) and not c.is_error
    for d in walk(reply.payload):
        # Per-source labels count too (nv_register: nvidia_names_evidence_status + nvidia_names_evidence_reason): the
        # name must then appear in that source's own reason/scope, not just anywhere in the reply.
        if ("error" in d and d["error"]) or d.get("evidence_status") in NONANSWER:
            if name in json.dumps(d):
                return True
        for k, v in d.items():
            if k.endswith("_evidence_status") and v in NONANSWER:
                stem = k[:-len("status")]
                if any(name in str(d.get(stem + s, "")) for s in ("reason", "scope")):
                    return True
    return False


def parse_tsv(text):
    """Strict TSV: newline row separators, one header, every row as wide as the header."""
    if not isinstance(text, str) or not text:
        return None, "no TSV text"
    rows = list(csv.reader(io.StringIO(text), delimiter="\t"))
    while rows and rows[-1] == []:
        rows.pop()
    if len(rows) < 1:
        return None, "empty TSV"
    width = len(rows[0])
    ragged = [i for i, r in enumerate(rows) if len(r) != width]
    if ragged:
        return None, f"ragged TSV: header has {width} columns, {len(ragged)} rows differ (first row {ragged[0]})"
    return rows, None


def tsv_text(reply):
    p = reply.payload
    if isinstance(p, str):
        return p
    if isinstance(p, dict):
        return p.get("tsv")
    return None


def canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)


def _dig(payload, path):
    """(rows, holder) for a dotted rows path such as 'sources.nvdriver.hits'; holder is the dict holding the rows."""
    holder = payload
    keys = path.split(".")
    for k in keys[:-1]:
        holder = holder.get(k) if isinstance(holder, dict) else None
    return (holder.get(keys[-1]) if isinstance(holder, dict) else None), holder


def _page_args(args, limit, offset, page_param=None):
    """Paging inputs: top-level limit/offset, or one paging object (stock_field_writers uses page={limit, offset}
    because its offset input is an object byte offset)."""
    if page_param:
        return {**args, page_param: {"limit": limit, "offset": offset}}
    return {**args, "limit": limit, "offset": offset}


def _page_info(payload, holder):
    """The dict that carries next_offset/total: the rows' own holder when it pages itself (evidence_lookup per
    source), else payload['page'], else the payload."""
    if isinstance(holder, dict) and "next_offset" in holder and holder is not payload:
        return holder
    return payload.get("page") if isinstance(payload.get("page"), dict) else payload


TOTAL_KEYS = ("total", "total_rows", "matched")


def _total(info, payload, total_key=None):
    for k in ((total_key,) if total_key else TOTAL_KEYS):
        for d in (info, payload):
            if isinstance(d, dict) and isinstance(d.get(k), int):
                return d[k]
    return None


def page_rows(client, tool, args, limit, rows_key, timeout, max_pages=5000, page_param=None, total_key=None):
    """Follow a tool's paging to the end. Returns (rows, pages, error); page_rows.total holds the last reported
    total, for when no unpaged reference fits the reply budget."""
    offset, rows, pages = 0, [], 0
    page_rows.total = None
    while pages < max_pages:
        r = client.call(tool, _page_args(args, limit, offset, page_param), timeout)
        pages += 1
        if r.is_error or not isinstance(r.payload, dict):
            return rows, pages, f"page at offset {offset}: {r.error_text() or 'non-JSON reply'}"
        got, holder = _dig(r.payload, rows_key)
        if not isinstance(got, list):
            return rows, pages, f"page at offset {offset} has no '{rows_key}' list"
        if len(got) > limit:
            return rows, pages, f"limit {limit} ignored: page at offset {offset} returned {len(got)} rows"
        rows.extend(got)
        page = _page_info(r.payload, holder)
        tot = _total(page, r.payload, total_key)
        if tot is not None:
            page_rows.total = tot
        if "next_offset" in page:
            nxt = page["next_offset"]
            if nxt is None:
                return rows, pages, None
            if nxt <= offset:
                return rows, pages, f"next_offset {nxt} does not advance from {offset}"
            offset = nxt
        else:
            if not got:
                return rows, pages, None
            offset += len(got)
    return rows, pages, f"more than {max_pages} pages"


# ---------------------------------------------------------------- part 1: hermetic gate

LEGACY_GATES = {  # today's nvx gate entries for vbios-lab (~/.config/nvx/gates.json), replayed for comparison
    "unittest": {"VBIOSLAB_ENVYTOOLS": "{envytools_build}", "VBIOSLAB_REQUIRE_OPTIONAL": "envytools"},
    "unittest-no-config": {"VBIOSLAB_CONFIG": "/nonexistent"},
}


def run_unittests(tree, env, cwd, log):
    t0 = time.monotonic()
    with open(log, "wb") as f:
        p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], cwd=tree, env=env,
                           stdout=f, stderr=subprocess.STDOUT, timeout=3600)
    tail = Path(log).read_text(errors="replace").strip().splitlines()[-3:]
    return p.returncode, time.monotonic() - t0, " | ".join(tail)


def summarise_audit(records, limit=4, strip=None):
    paths, writes = {}, 0
    for r in records:
        writes += bool(r.get("mode") and set(r["mode"]) & set("wax+")) or r["event"] in ("os.mkdir", "os.rename",
                                                                                         "os.remove", "shutil.rmtree")
        for p in r["paths"]:
            paths.setdefault(p, r["event"])
    sample = sorted(p.replace(strip, "~") if strip else p for p in paths)[:limit]
    return len(records), len(paths), sample, writes


PARTS = ("hermetic", "regress", "live", "transport", "oracle", "upgrade")


def part_hermetic(a, rep):
    tree, work = a.tree, a.work / "hermetic"
    work.mkdir(parents=True, exist_ok=True)
    watch = sandbox.watched_roots(sandbox.REAL_HOME)
    # no-config: empty HOME, nothing configured (replaces gate unittest-no-config).
    # configured: copied configuration and caches in the sandbox HOME, plus the gate's envytools build (replaces gate
    # unittest); tests that need real inputs use them from the copy, so the user's own cache is never written.
    variants = [("no-config", {"VBIOSLAB_CONFIG": "/nonexistent"}, False)]
    if not (a.envytools_gate and Path(a.envytools_gate).is_dir()):
        rep.add("hermetic", "unittest-configured", NA, "no envytools build (--envytools-gate / $VBIOSLAB_ENVYTOOLS)")
    else:
        variants.append(("configured", {"VBIOSLAB_ENVYTOOLS": a.envytools_gate,
                                        "VBIOSLAB_REQUIRE_OPTIONAL": "envytools"}, True))
    for name, extra, configured in variants:
        home = work / f"home-{name}"
        if configured:
            sandbox.make_home(home, config=sandbox.absolute_config(a.config), caches=sandbox.CACHE_DIRS,
                              cache_src=a.cache_src, index_src=a.index)
        else:
            sandbox.make_home(home)
        log = work / f"audit-{name}.jsonl"
        log.unlink(missing_ok=True)
        env = sandbox.env_for(tree, home, extra, audit_log=log, watch=watch)
        rc, secs, tail = run_unittests(tree, env, tree, work / f"unittest-{name}.log")
        n, distinct, sample, writes = summarise_audit(sandbox.read_audit(log))
        rep.add("hermetic", f"unittest-{name}", PASS if rc == 0 else FAIL, f"rc={rc}: {tail}", seconds=secs)
        rep.add("hermetic", f"isolation-{name}", PASS if n == 0 else FAIL,
                f"{n} accesses ({distinct} paths, {writes} writes) under the user's ~/.cache/vbios-lab or "
                f"~/.config/vbios-lab" + (f": {sample}" if n else "") + f"; audit log {log}")
    if a.legacy_gate:
        # Replay today's gate environments with a stand-in user HOME (copied config + caches), watching it.
        decoy = work / "home-legacy-user"
        sandbox.make_home(decoy, config=sandbox.absolute_config(a.config), caches=(), cache_src=a.cache_src,
                          index_src=a.index)
        dwatch = sandbox.watched_roots(decoy, sandbox.REAL_HOME)
        for name, extra in LEGACY_GATES.items():
            if "{envytools_build}" in json.dumps(extra) and not a.envytools_gate:
                rep.add("hermetic", f"legacy-gate-{name}", NA, "no envytools build given (--envytools-gate)")
                continue
            extra = subst(extra, {"envytools_build": a.envytools_gate})
            log = work / f"audit-legacy-{name}.jsonl"
            log.unlink(missing_ok=True)
            env = sandbox.env_for(tree, decoy, extra, audit_log=log, watch=dwatch, inherit=sandbox.KEEP_ENV)
            # The legacy gates set neither XDG nor a private HOME; only HOME differs (stand-in) so nothing real is used.
            for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
                env.pop(k, None)
            rc, secs, tail = run_unittests(tree, env, tree, work / f"unittest-legacy-{name}.log")
            n, distinct, sample, writes = summarise_audit(sandbox.read_audit(log), 6, str(decoy))
            rep.add("hermetic", f"legacy-gate-{name}", PASS if n == 0 else FAIL,
                    f"today's gate env (rc={rc}): {n} accesses ({distinct} paths, {writes} writes) to the user's "
                    f"vbios-lab cache/config (stand-in HOME)" + (f": {sample}" if n else ""), seconds=secs)


def part_regress(a, rep):
    """`python3 -m vbioslab regress` (the known-answer gate) in a configured sandbox HOME. It used to run with the user's
    HOME and could write the live ~/.cache/vbios-lab (a schema-8 callsite index appeared there at 19:42 on 2026-12-20)."""
    tree, work = a.tree, a.work / "regress"
    work.mkdir(parents=True, exist_ok=True)
    home = work / "home"
    sandbox.make_home(home, config=sandbox.absolute_config(a.config), caches=sandbox.CACHE_DIRS,
                      cache_src=a.cache_src, index_src=a.index)
    log = work / "audit.jsonl"
    log.unlink(missing_ok=True)
    env = sandbox.env_for(tree, home, {"VBIOSLAB_ENVYTOOLS": a.envytools_gate} if a.envytools_gate else {},
                          audit_log=log, watch=sandbox.watched_roots(sandbox.REAL_HOME))
    t0 = time.monotonic()
    with open(work / "regress.log", "wb") as f:
        p = subprocess.run([sys.executable, "-m", "vbioslab", "regress"], cwd=tree, env=env, stdout=f,
                           stderr=subprocess.STDOUT, timeout=3600)
    tail = " | ".join((work / "regress.log").read_text(errors="replace").strip().splitlines()[-3:])
    rep.add("regress", "regress", PASS if p.returncode == 0 else FAIL, f"rc={p.returncode}: {tail[:400]}",
            seconds=time.monotonic() - t0)
    n, distinct, sample, writes = summarise_audit(sandbox.read_audit(log))
    rep.add("regress", "isolation-regress", PASS if n == 0 else FAIL,
            f"{n} accesses ({distinct} paths, {writes} writes) under the user's ~/.cache/vbios-lab or ~/.config/vbios-lab"
            + (f": {sample}" if n else "") + f"; audit log {log}")


# ---------------------------------------------------------------- part 2: live configuration

def read_stamp(index):
    with open(index, "rb") as f:
        head = f.read(4096).decode("utf-8", "replace")
    m = re.search(r'"tool"\s*:\s*"([^"]*)"', head)
    return m.group(1) if m else None


def git(tree, *args):
    p = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True)
    return p.returncode, p.stdout.rstrip("\n"), p.stderr.strip()


def tree_provenance(tree, claimed=None, repo=None):
    """Commit and dirty flag of the code under test. Never reports a clean commit it cannot prove."""
    rc, top, _ = git(tree, "rev-parse", "--show-toplevel")
    if rc == 0 and Path(top).resolve() == Path(tree).resolve():
        _, head, _ = git(tree, "rev-parse", "HEAD")
        _, status, _ = git(tree, "status", "--porcelain", "--untracked-files=normal")
        changed = [l[3:] for l in status.splitlines() if l.strip()]
        _, diff, _ = git(tree, "diff", "HEAD")
        return {"kind": "git-worktree", "commit": head, "dirty": bool(changed), "changed": changed[:20],
                "changed_count": len(changed),
                "diff_sha256": hashlib.sha256(diff.encode()).hexdigest() if changed else None}
    if not (claimed and repo):
        return {"kind": "plain-directory", "commit": None, "dirty": None,
                "reason": "not a git work tree and no --claimed-commit/--repo to verify against"}
    rc, listing, err = git(repo, "ls-tree", "-r", claimed)
    if rc:
        return {"kind": "plain-directory", "commit": None, "dirty": None, "reason": f"cannot list {claimed}: {err}"}
    want = {}
    for line in listing.splitlines():
        meta, path = line.split("\t", 1)
        want[path] = meta.split()[2]
    have = [str(p.relative_to(tree)) for p in Path(tree).rglob("*") if p.is_file()
            and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    # Absolute paths: inside another repository git would resolve relative ones against that repository's top.
    hashes = subprocess.run(["git", "hash-object", "--no-filters", "--stdin-paths"],
                            input="\n".join(str(Path(tree, p)) for p in have), cwd=tree,
                            capture_output=True, text=True).stdout.split()
    got = dict(zip(have, hashes))
    differ = sorted(p for p in set(want) & set(got) if want[p] != got[p])
    missing, extra = sorted(set(want) - set(got)), sorted(set(got) - set(want))
    dirty = bool(differ or missing or extra)
    _, full, _ = git(repo, "rev-parse", claimed)
    return {"kind": "snapshot", "claimed_commit": full, "commit": full if not dirty else None, "dirty": dirty,
            "differ": differ[:20], "missing": missing[:20], "extra": extra[:20],
            "verified_files": len(set(want) & set(got)) - len(differ)}


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def configured_inputs(cfg):
    items = [(k, cfg.get(k)) for k in sandbox.PATH_KEYS]
    items += [(f"research_dirs[{i}]", d) for i, d in enumerate(cfg.get("research_dirs") or [])]
    items += [(f"traces[{t.get('name')}]", t.get("path")) for t in cfg.get("traces") or [] if isinstance(t, dict)]
    return items


def part_live(a, rep, server_version):
    cfg = sandbox.absolute_config(a.config)
    missing = [f"{k}={v}" for k, v in configured_inputs(cfg) if not v or not Path(v).exists()]
    rep.add("live", "configured-inputs", PASS if not missing else FAIL,
            f"{len(configured_inputs(cfg))} configured paths" + (f"; missing: {missing}" if missing else " present"))
    stamp = read_stamp(a.index) if Path(a.index).is_file() else None
    want = f"vbios-lab {server_version}"
    rep.add("live", "index-stamp", PASS if stamp == want else FAIL,
            f"index {a.index} stamp {stamp!r}, server {want!r}")
    prov = tree_provenance(a.tree, a.claimed_commit, a.repo)
    git_ok = prov.get("commit") and prov.get("dirty") is False
    rep.add("live", "provenance", PASS if git_ok else FAIL,
            ("clean commit " + prov["commit"]) if git_ok else
            f"refusing to report a clean commit: {json.dumps(prov)[:300]}", provenance=prov)
    nv = {}
    for key in ("nvdriver", "nvdriver_src"):
        if cfg.get(key) and Path(cfg[key]).is_dir():
            _, head, _ = git(cfg[key], "rev-parse", "HEAD")
            _, st, _ = git(cfg[key], "status", "--porcelain", "--untracked-files=no")
            nv[key] = {"commit": head, "dirty": bool(st.strip())}
    record = {"server_version": server_version, "tree": str(a.tree), "tree_provenance": prov,
              "config_sha256": hashlib.sha256(Path(a.config).read_bytes()).hexdigest(),
              "index": {"path": str(a.index), "stamp": stamp, "bytes": Path(a.index).stat().st_size if stamp else None},
              "stock_object_sha256": file_sha256(cfg["stock_object"]) if Path(cfg.get("stock_object") or "/").is_file() else None,
              "checkouts": nv, "python": sys.version.split()[0]}
    (a.work / "provenance.json").write_text(json.dumps(record, indent=1))
    rep.add("live", "provenance-recorded", PASS, f"{a.work / 'provenance.json'}")


# ---------------------------------------------------------------- part 3: transport contract

class Session:
    """A server on a sandbox HOME; restarted after a timeout or death so later checks still run."""

    def __init__(self, a, home, extra_env=None, tag="s"):
        self.a, self.home, self.extra, self.tag, self.n = a, home, extra_env or {}, tag, 0
        self.client = None

    def get(self):
        if self.client is None or not self.client.alive():
            if self.client:
                self.client.close()
            self.n += 1
            env = sandbox.env_for(self.a.tree, self.home, {"VBIOSLAB_INDEX": str(self.index), **self.extra})
            self.client = mcpclient.Client(self.a.tree, env, str(self.home),
                                           str(self.a.work / f"server-{self.tag}.stderr"))
            self.init = self.client.start()
        return self.client

    def call(self, tool, args, timeout):
        try:
            return self.get().call(tool, args, timeout)
        except (TimeoutError, mcpclient.ServerDied):
            self.client.close()
            self.client = None
            raise

    def close(self):
        if self.client:
            self.client.close()
            self.client = None


def live_home(a, name, index_src=None, caches=sandbox.CACHE_DIRS):
    home = a.work / name
    index = sandbox.make_home(home, config=sandbox.absolute_config(a.config), caches=caches, cache_src=a.cache_src,
                              index_src=index_src or a.index)
    return home, index


def part_transport(a, rep, spec, names, sess):
    b = spec["budgets"]
    c = sess.get()
    t0 = time.monotonic()
    tl = c.request("tools/list", {}, b["seconds"])
    tools = {t["name"]: t for t in tl.payload.get("tools", [])} if isinstance(tl.payload, dict) else {}
    rep.add("transport", "tools/list", PASS if tools and tl.size <= b["tools_list_bytes"] else FAIL,
            f"{len(tools)} tools, budget {b['tools_list_bytes']}", bytes=tl.size, seconds=time.monotonic() - t0)
    uncovered = sorted(set(tools) - set(spec["tools"]))
    stale = sorted(set(spec["tools"]) - set(tools))
    rep.add("transport", "catalogue-closed", PASS if not uncovered else FAIL,
            f"tools without a transport entry: {uncovered}" if uncovered else
            "every advertised tool has an entry" + (f" (entries for absent tools: {stale})" if stale else ""))
    for name in sorted(tools):
        props = tools[name].get("inputSchema", {}).get("properties", {})
        pageable = ("offset" in props and "limit" in props) or "page" in props
        if pageable and not any(p["tool"] == name for p in spec["paging"]):
            rep.add("transport", f"paging-declared/{name}", FAIL, "pageable tool without a paging check")
        fmt = props.get("format", {}).get("enum", [])
        if "tsv" in fmt and not any(t["tool"] == name for t in spec["tsv"]):
            rep.add("transport", f"tsv-declared/{name}", FAIL, "tool advertises TSV without a round-trip check")

    def timed(tool, args, label, error_ok=None):
        try:
            r = sess.call(tool, args, b["seconds"] + 90)
        except TimeoutError as e:
            return rep.add("transport", label, FAIL, f"no reply in {b['seconds'] + 90}s ({e})", seconds=b["seconds"] + 90)
        except mcpclient.ServerDied as e:
            return rep.add("transport", label, FAIL, f"server died: {e}")
        problems, note = [], None
        refusal = r.payload if r.is_error and isinstance(r.payload, dict) else {}
        if r.rpc_error:
            problems.append(f"JSON-RPC error {r.error_text()}")
        elif (refusal.get("error") or {}).get("type") == "reply_too_large":
            # The guard is a backstop: a refusal passes only if the whole reply is rebuilt exactly from its parts.
            import reply_parts
            ok, detail, stats = reply_parts.reconstruct(sess, refusal, b["seconds"] + 90, b["reply_bytes"])
            note = f"refused at {refusal['error'].get('reply_bytes')} B; {detail} (first call {r.seconds:.1f}s)"
            if not ok:
                problems.append(note)
        elif r.is_error and not error_ok:
            problems.append(f"isError: {r.error_text()}")
        if r.size > b["reply_bytes"]:
            problems.append(f"reply {r.size} B > budget {b['reply_bytes']}")
        if r.seconds > b["seconds"]:
            problems.append(f"{r.seconds:.1f}s > budget {b['seconds']}s")
        return rep.add("transport", label, FAIL if problems else PASS, "; ".join(problems) or note or
                       ("error accepted: " + error_ok if r.is_error else "ok"), bytes=r.size, seconds=r.seconds)

    for name in sorted(tools):
        entry = spec["tools"].get(name)
        if not entry:
            continue
        if "skip" in entry:
            rep.add("transport", f"call/{name}", PASS, f"not called by design: {entry['skip']}", skipped=True)
            continue
        timed(name, subst(entry["default"], names), f"default/{name}", entry.get("default_error_ok"))
        timed(name, subst(entry["realistic"], names), f"realistic/{name}")

    # reply_part identity (owner decision 3): a part request for an unknown id or for a different call is refused.
    probe = spec.get("reply_part_probe")
    if probe:
        args = subst(probe["args"], names)
        r = sess.call(probe["tool"], args, b["seconds"] + 90)
        err = (r.payload.get("error") or {}) if isinstance(r.payload, dict) else {}
        if err.get("type") != "reply_too_large":
            rep.add("transport", "reply_part/identity", FAIL, f"probe {probe['tool']} was not refused: "
                    f"{(r.error_text() or f'{r.size} B reply')[:160]}")
        else:
            bad = sess.call(probe["tool"], {**args, "reply_part": {"id": "qualify-no-such-id", "path": ""}}, 60)
            other = sess.call(probe["other_tool"], {**subst(probe["other_args"], names),
                                                    "reply_part": {"id": err["reply_id"], "path": ""}}, 60)
            kinds = [((x.payload.get("error") or {}).get("type") if isinstance(x.payload, dict) else None) for x in (bad, other)]
            ok = kinds[0] in ("reply_part_expired", "reply_part_mismatch") and kinds[1] == "reply_part_mismatch"
            rep.add("transport", "reply_part/identity", PASS if ok else FAIL,
                    f"unknown id -> {kinds[0]}; id of a {probe['tool']} reply used for {probe['other_tool']} -> {kinds[1]}")

    for probe in spec["unknown_names"]:
        args = subst(probe["args"], names)
        label = f"unknown/{probe['tool']}:{probe['name']}"
        try:
            r = sess.call(probe["tool"], args, b["seconds"] + 90)
        except (TimeoutError, mcpclient.ServerDied) as e:
            rep.add("transport", label, FAIL, str(e), defect=probe.get("defect"))
            continue
        entry = spec["tools"].get(probe["tool"], {})

        def control(entry=entry, tool=probe["tool"]):
            try:
                return sess.call(tool, subst(entry["realistic"], names), b["seconds"] + 90) if "realistic" in entry else None
            except (TimeoutError, mcpclient.ServerDied):
                return None
        ok = names_rejected(r, probe["name"], control)
        named = probe["name"] in (r.text or json.dumps(r.payload, default=str))
        rep.add("transport", label, PASS if ok else FAIL,
                f"rejected ({'names it' if named else 'error does not name the value'})" if ok else
                f"answered as if valid: {json.dumps(r.payload, default=str)[:160]}", bytes=r.size, defect=probe.get("defect"))

    for probe in spec["robustness"]:
        label = f"robust/{probe['id']}"
        try:
            if "raw" in probe:
                cl = sess.get()
                cl.p.stdin.write((probe["raw"] + "\n").encode())
                deadline = time.monotonic() + 10
                got = None
                while time.monotonic() < deadline and got is None:
                    nl = cl.buf.find(b"\n")
                    if nl >= 0:
                        got = json.loads(bytes(cl.buf[:nl]))
                        del cl.buf[:nl + 1]
                        break
                    if cl.sel.select(max(0, deadline - time.monotonic())):
                        chunk = os.read(cl.p.stdout.fileno(), 1 << 16)
                        if not chunk:
                            break
                        cl.buf.extend(chunk)
                    else:
                        break
                alive = cl.alive() and not cl.request("ping", {}, 10).rpc_error
                ok = bool(got and got.get("error", {}).get("code") == -32700) and alive
                rep.add("transport", label, PASS if ok else FAIL,
                        f"reply={json.dumps(got)[:120] if got else None}, alive={alive}", defect=probe.get("defect"))
            else:
                r = sess.call(probe["tool"], subst(probe["args"], names), 60)
                alive = sess.get().alive()
                rep.add("transport", label, PASS if r.is_error and alive else FAIL,
                        f"isError={r.is_error} alive={alive}", defect=probe.get("defect"))
        except (TimeoutError, mcpclient.ServerDied, OSError) as e:
            rep.add("transport", label, FAIL, f"{type(e).__name__}: {e}", defect=probe.get("defect"))
            sess.close()

    for t in spec["tsv"]:
        label = f"tsv/{t['tool']}"
        if t["tool"] not in tools:
            continue
        args = subst(t["args"], names)
        try:
            rj = sess.call(t["tool"], {**args, "format": "json"}, 300)
            rt = sess.call(t["tool"], {**args, "format": "tsv"}, 300)
        except (TimeoutError, mcpclient.ServerDied) as e:
            rep.add("transport", label, FAIL, str(e))
            continue
        if "count" in t["rows"]:
            expected = t["rows"]["count"]
        else:
            got = rj.payload.get(t["rows"]["json_key"]) if isinstance(rj.payload, dict) else None
            expected = len(got) if isinstance(got, list) else None
        rows, err = parse_tsv(tsv_text(rt))
        problems = [err] if err else []
        if rows is not None and expected is not None and len(rows) - 1 != expected:
            problems.append(f"{len(rows) - 1} data rows, expected {expected} (rows of the JSON reply)")
        if expected is None:
            problems.append("cannot establish the expected row count from the JSON reply")
        if isinstance(rt.payload, dict) and isinstance(rt.payload.get(t["rows"].get("json_key", "records")), list):
            problems.append("TSV reply also carries the full JSON rows (duplicated output)")
        if rt.size > b["reply_bytes"]:
            problems.append(f"TSV reply {rt.size} B > budget")
        rep.add("transport", label, FAIL if problems else PASS, "; ".join(p for p in problems if p) or
                f"{expected} rows round-trip, {len(rows[0])} columns", bytes=rt.size)

    for p in spec["paging"]:
        label = f"paging/{p['tool']}"
        props = tools.get(p["tool"], {}).get("inputSchema", {}).get("properties", {})
        pp, tk = p.get("page_param"), p.get("total_key")
        if (pp or "offset") not in props:
            rep.add("transport", label, PASS, "tool has no paging parameter in this build; nothing to page", skipped=True)
            continue
        args = subst(p["args"], names)
        try:
            if "first" in p:               # a call whose reply names what is paged (a job)
                got = sess.call(p["first"]["tool"], subst(p["first"]["args"], names), 300).payload
                args[p["first"]["key"]] = got[p["first"]["key"]]
            rows, pages, err = page_rows(sess, p["tool"], args, p["limit"], p["rows_key"], 300, page_param=pp,
                                         total_key=tk)
            ref = sess.call(p["tool"], _page_args(args, p["full_limit"], 0, pp), 600)
        except (TimeoutError, mcpclient.ServerDied) as e:
            rep.add("transport", label, FAIL, str(e))
            continue
        problems = [err] if err else []
        keys = [canon(r) for r in rows]
        # Reference: the unpaged set when the server returns it whole; otherwise (budget refusal) the reported total.
        full, total = None, page_rows.total
        if isinstance(ref.payload, dict) and not ref.is_error:
            rows_full, holder = _dig(ref.payload, p["rows_key"])
            ref_total = _total(_page_info(ref.payload, holder), ref.payload, tk)
            total = ref_total if ref_total is not None else total
            if isinstance(rows_full, list) and (total is None or len(rows_full) == total):
                full = rows_full
        if full is not None:
            if [canon(r) for r in full] != keys:
                problems.append(f"pages ({len(keys)} rows) differ from the unpaged set ({len(full)} rows)")
        elif isinstance(total, int):
            # No unpaged set fits the budget: page again on a different grid. Real data can hold identical rows
            # (GM107 initregs has 5), so uniqueness is no test; two grids agreeing row for row, at the total, is.
            if total != len(keys):
                problems.append(f"pages hold {len(keys)} rows, reported total {total}")
            try:
                other, _, err2 = page_rows(sess, p["tool"], args, max(1, p["limit"] // 3 + 1), p["rows_key"], 300,
                                           page_param=pp, total_key=tk)
            except (TimeoutError, mcpclient.ServerDied) as e:
                other, err2 = None, str(e)
            if err2 or [canon(r) for r in other] != keys:
                problems.append(f"paging with limit {max(1, p['limit'] // 3 + 1)} gives a different set"
                                + (f" ({err2})" if err2 else f" ({len(other)} rows)"))
        else:
            problems.append("no total and no unpaged reference: completeness unverifiable")
        rep.add("transport", label, FAIL if problems else PASS, "; ".join(problems) or
                f"{pages} pages reconstruct all {len(keys)} rows exactly")
    return tools


# ---------------------------------------------------------------- main

def server_version(a, home, index):
    s = Session(a, home, tag="version")
    s.index = index
    try:
        s.get()
        info = s.init.payload.get("serverInfo", {}) if isinstance(s.init.payload, dict) else {}
        return info.get("version")
    finally:
        s.close()


def _run_parts(a, rep, spec, parts):
    if "hermetic" in parts:
        part_hermetic(a, rep)
    if "regress" in parts:
        part_regress(a, rep)
    version = None
    if set(parts) & {"live", "transport", "oracle", "upgrade"}:
        home, index = live_home(a, "home-version", caches=())
        version = server_version(a, home, index)
    if "live" in parts:
        part_live(a, rep, version)
    cfg = sandbox.absolute_config(a.config)
    names = dict(spec["fixtures"], nvdriver_src=cfg.get("nvdriver_src", ""))
    if "transport" in parts:
        home, index = live_home(a, "home-transport")
        names["sandbox_config_file"] = str(home / ".config/vbios-lab/config.json")
        sess = Session(a, home, tag="transport")
        sess.index = index
        try:
            part_transport(a, rep, spec, names, sess)
        finally:
            sess.close()
    if "oracle" in parts or "upgrade" in parts:
        import oracles
        ctx = oracles.Context(a, rep, spec, names, cfg, version, Session, live_home)
        if "oracle" in parts:
            oracles.run_all(ctx, a.only.split(",") if a.only else None)
        if "upgrade" in parts:
            oracles.upgrade(ctx)
    return version


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tree", required=True, type=lambda p: Path(p).resolve())
    ap.add_argument("--parts", default="hermetic,regress,live,transport,oracle,upgrade")
    ap.add_argument("--work", type=lambda p: Path(p).resolve(), default=None,
                    help="sandboxes, logs and results.json (default: $TMPDIR/vbios-lab-qualify/<tree hash>)")
    ap.add_argument("--config", type=Path, default=sandbox.USER_CONFIG, help="configuration to copy (read only)")
    ap.add_argument("--cache-src", type=Path, default=sandbox.USER_CACHE, help="caches to copy (read only)")
    ap.add_argument("--index", type=Path, default=Path(os.environ.get("VBIOSLAB_INDEX") or sandbox.USER_CACHE / "corpus-inventory.json"),
                    help="corpus index copied into sandboxes (default: $VBIOSLAB_INDEX, else the user's)")
    ap.add_argument("--stale-index", type=Path, default=None,
                    help="an index built by an older release, for the upgrade part (default: newest other stamp)")
    ap.add_argument("--fresh-index", type=Path, default=None,
                    help="an index built by the tree under test (C7 oracle); default: --index when its stamp matches")
    ap.add_argument("--claimed-commit", default=None, help="commit a non-git tree claims to be (verified file by file)")
    ap.add_argument("--repo", type=Path, default=None, help="repository holding --claimed-commit")
    ap.add_argument("--envytools-gate", default=os.environ.get("VBIOSLAB_ENVYTOOLS"),
                    help="envytools build with envydis for the configured unit tests (default: $VBIOSLAB_ENVYTOOLS)")
    ap.add_argument("--legacy-gate", action="store_true", help="also replay today's gate envs (hermetic part)")
    ap.add_argument("--keep-sandboxes", action="store_true",
                    help="keep the sandbox HOMEs (cache/index copies, about 1 GB each) after the run; by default they are "
                         "removed once results.json, logs and audit logs are written")
    ap.add_argument("--only", default=None, help="comma-separated oracle ids (oracle part)")
    a = ap.parse_args(argv)
    # Outside the tree by default, so the run itself never makes the tree under test dirty.
    a.work = a.work or Path(tempfile.gettempdir()) / "vbios-lab-qualify" / hashlib.sha256(str(a.tree).encode()).hexdigest()[:12]
    a.work.mkdir(parents=True, exist_ok=True)
    parts = a.parts.split(",")
    unknown = [p for p in parts if p not in PARTS]
    if unknown or not parts:
        ap.error(f"unknown part(s) {unknown}; parts: {','.join(PARTS)}")
    spec = json.loads((HERE / "transport.json").read_text())
    rep = Report()
    print(f"qualify {a.tree} parts={parts} work={a.work}", flush=True)
    t0 = time.monotonic()
    version = None
    try:
        version = _run_parts(a, rep, spec, parts)
    except Exception as exc:  # fail closed: a harness error is a FAIL row, and the sandboxes are still disposed
        import traceback
        rep.add("harness", "harness-error", FAIL, f"{type(exc).__name__}: {exc} | " +
                traceback.format_exc().strip().splitlines()[-3][:200])
    calls = sandbox.toolchain_calls(a.work)
    rep.add("environment", "toolchain-isolation", FAIL if calls else PASS,
            (f"{len(calls)} cargo/rustc/rustup call(s) blocked in sandboxes: " + "; ".join(f"{Path(h).name}: {l}" for h, l in calls[:5]))
            if calls else "no cargo/rustc/rustup call in any sandbox (shims block builds and toolchain downloads)")
    out = a.work / "results.json"
    out.write_text(json.dumps({"tree": str(a.tree), "server_version": version, "parts": parts,
                               "seconds": round(time.monotonic() - t0, 1), "qualified": rep.ok(),
                               "checks": rep.rows}, indent=1, default=str))
    if not a.keep_sandboxes:
        freed = sandbox.dispose_homes(a.work)
        print(f"sandboxes removed: {freed / 1e9:.1f} GB (results, logs and audit logs kept)", flush=True)
    counts = {s: sum(r["status"] == s for r in rep.rows) for s in (PASS, FAIL, NA)}
    print(f"{'QUALIFIED' if rep.ok() else 'NOT QUALIFIED'}: {counts} in {time.monotonic() - t0:.0f}s; {out}")
    return 0 if rep.ok() else 1


if __name__ == "__main__":
    sys.exit(main())
