"""Retrieving a reply that is over the reply budget, in parts, with nothing left out.

The server never cuts a reply: a tool reply over the budget is refused with `reply_too_large` (mcp_server.py). Narrower
arguments or a tool's own paging are the first route; this module is the fallback that works for every tool and
shape. When a reply is refused, the server keeps that whole reply in memory as a snapshot and gives it a `reply_id`;
further requests of the same tool with the same arguments plus the server argument `reply_part` read parts of it:

    reply_part={"id": ID, "path": P}                          outline of the value at P
    reply_part={"id": ID, "path": P, "offset": N[, "limit": K]}   page of the list, object or string at P

Parts are read from the snapshot only: a part request never runs the tool again, so every part of one id comes from
one answer, and fetching parts 2..N costs no tool time. A part request is refused (never served from another answer)
when the id is unknown or expired (`reply_part_expired`, naming the call that makes a new one), belongs to another
call (`reply_part_mismatch`), or when an input the snapshot was made from changed since (`reply_part_stale`; the
inputs checked are listed in the entry, see inputs()).

P is a JSON Pointer (RFC 6901) into the refused reply less its `vbios_lab` provenance object: "" is the whole reply,
"/callsites" a key, "/callsites/7" a list item; "~1" stands for "/" and "~0" for "~" in a key. An outline is the value
with its largest parts replaced by stubs {"$part": pointer, "type", "items", "bytes"} until it fits the budget;
everything not stubbed is the tool's own data, and `next_requests` names one page request per stub. A page holds as
many whole items as fit (list elements; [key, value] pairs of an object in the reply's key order; characters of a
string) with total, offset, returned and next_offset. An item over the budget on its own is refused with that item's
outline request. Every part carries `result_sha256` (SHA-256 of the whole reply's compact JSON, reply.dumps) and
`value_sha256` (of the value at P), so a client can check that what it joined is the refused reply.

Storage: this process's memory only (nothing is written to disk), at most STORE_ENTRIES snapshots and STORE_BYTES of
compact JSON together (parsed, about 7 times that: 10.5 MB of text took 71 MB), each for STORE_SECONDS from its
creation; the oldest is dropped first. A reply larger than STORE_BYTES is not kept and its refusal says so.
"""
import copy
import hashlib
import json
import os
import time
from collections import OrderedDict

import reply

PARAM = "reply_part"
DESCRIPTION = ("Fallback for a reply over the budget: {id, path} outlines the refused reply's value at a JSON Pointer "
               "(\"\" = all), {id, path, offset[, limit]} pages it; reply_too_large gives id and the first request.")
# Kept short: tools/list carries it once per tool. The shape is checked by check() and documented in docs/mcp-tools.md.
SCHEMA = {"type": "object", "description": DESCRIPTION}
STUB = "$part"
STRING_STUB_MIN = 512        # strings shorter than this are never stubbed
STORE_ENTRIES = 8
STORE_BYTES = 32 * 1024 * 1024
STORE_SECONDS = 900

_store = OrderedDict()          # reply_id -> Snapshot, oldest first


# ---- JSON Pointer --------------------------------------------------------------------------------

def _escape(token):
    return str(token).replace("~", "~0").replace("/", "~1")


def join(path, token):
    """The pointer of a child of `path`."""
    return path + "/" + _escape(token)


def tokens(path):
    """The reference tokens of a JSON Pointer; ValueError for one that does not start with '/' (or is not "")."""
    if not isinstance(path, str):
        raise ValueError("reply_part.path must be a string (a JSON Pointer such as \"\" or \"/rows\")")
    if path == "":
        return []
    if not path.startswith("/"):
        raise ValueError("reply_part.path %r is not a JSON Pointer: use \"\" for the whole reply or start with "
                         "\"/\", e.g. \"/%s\"" % (path, path))
    return [t.replace("~1", "/").replace("~0", "~") for t in path[1:].split("/")]


def resolve(doc, path):
    """The value at `path`; ValueError naming the valid keys or index range at the level that fails."""
    value, at = doc, ""
    for tok in tokens(path):
        if isinstance(value, dict):
            if tok not in value:
                keys = list(value)
                raise ValueError("reply_part.path %r: no key %r at %r; keys there: %s" % (
                    path, tok, at or "(root)", ", ".join(map(repr, keys[:60])) + (" ..." if len(keys) > 60 else "")))
            value = value[tok]
        elif isinstance(value, list):
            if not tok.isdigit() or int(tok) >= len(value) or (tok != "0" and tok.startswith("0")):
                raise ValueError("reply_part.path %r: %r at %r is a list of %d items; use an index 0..%d" % (
                    path, tok, at or "(root)", len(value), len(value) - 1))
            value = value[int(tok)]
        else:
            raise ValueError("reply_part.path %r: %r is a %s, which has no parts" % (path, at or "(root)",
                                                                                      type(value).__name__))
        at = join(at, tok)
    return value


# ---- sizes ---------------------------------------------------------------------------------------

def _esc(text):
    """Bytes of `text` once it is the content of a JSON string (how a reply's text sits in the JSON-RPC line)."""
    return len(json.dumps(text)) - 2


def _size(value, path, sizes):
    """Wire bytes of `value` inside the reply text, recording every container's and long string's size."""
    if isinstance(value, dict):
        n = 2 + max(len(value) - 1, 0)
        for k, v in value.items():
            n += _esc(json.dumps(str(k))) + 1 + _size(v, join(path, k), sizes)
        sizes[path] = n
        return n
    if isinstance(value, (list, tuple)):
        n = 2 + max(len(value) - 1, 0)
        for i, v in enumerate(value):
            n += _size(v, join(path, i), sizes)
        sizes[path] = n
        return n
    n = _esc(reply.dumps(value))
    if isinstance(value, str) and len(value) >= STRING_STUB_MIN:
        sizes[path] = n
    return n


def _kind(value):
    return "object" if isinstance(value, dict) else "list" if isinstance(value, (list, tuple)) else \
        "string" if isinstance(value, str) else type(value).__name__


def _stub(value, path, nbytes):
    return {STUB: path, "type": _kind(value), "items": len(value), "bytes": nbytes}


def _sha(value):
    return hashlib.sha256(reply.dumps(value).encode()).hexdigest()


# ---- inputs a snapshot was made from -------------------------------------------------------------

def _stat(path):
    try:
        st = os.stat(path)
        return [st.st_size, st.st_mtime_ns]
    except (OSError, TypeError, ValueError):
        return None


def _git_head(root):
    """The commit a checkout's HEAD names, read from .git without running git (None when not a checkout)."""
    try:
        git = os.path.join(root, ".git")
        if os.path.isfile(git):                                   # a worktree: "gitdir: PATH"
            with open(git) as f:
                git = os.path.join(root, f.read().split(":", 1)[1].strip())
        with open(os.path.join(git, "HEAD")) as f:
            head = f.read().strip()
        if not head.startswith("ref: "):
            return head
        ref = head[5:]
        common = git
        if os.path.isfile(os.path.join(git, "commondir")):
            with open(os.path.join(git, "commondir")) as f:
                common = os.path.join(git, f.read().strip())
        for base in (git, common):
            if os.path.isfile(os.path.join(base, ref)):
                with open(os.path.join(base, ref)) as f:
                    return f.read().strip()
        with open(os.path.join(common, "packed-refs")) as f:
            for line in f:
                if line.rstrip().endswith(" " + ref):
                    return line.split()[0]
    except (OSError, IndexError):
        pass
    return None


def _dir_listing(path):
    """Names, sizes and times of the files directly in a cache directory (None when absent)."""
    try:
        return sorted([e.name] + _stat(e.path) for e in os.scandir(path) if e.is_file())
    except (OSError, TypeError):
        return None


def inputs(tool, args):
    """{name: state} of what a tool's answer is made from, cheap to recompute: this package's code, the config file,
    the corpus index, the stock object, configured traces, the git HEAD of configured checkouts, files named in the
    arguments, and for tools that read them the stock HAL bind cache and the evidence caches. Not covered: other
    cache contents, files inside checkouts without a commit, and anything a tool reads that is not listed here."""
    import mcp_server, registers, stockhal
    out = {"code": [[os.path.relpath(p, reply.PACKAGE)] + (_stat(p) or []) for p in reply._package_files()],
           "config": [reply._config_file(), _stat(reply._config_file())],
           "corpus_index": [mcp_server.INDEX, _stat(mcp_server.INDEX)]}
    paths = stockhal.configured()
    out["stock_object"] = [paths.get("stock_object"), _stat(paths.get("stock_object"))]
    out["traces"] = [[t.get("name"), _stat(os.path.expanduser(t.get("path") or ""))] for t in registers.TRACES]
    for key in ("nvdriver", "nvdriver_src", "swref", "envytools"):
        root = registers._CFG.get(key) or (paths.get(key) if isinstance(paths, dict) else None)
        if root:
            root = os.path.expanduser(root)
            out["checkout_" + key] = [root, _git_head(root)]
    named = []
    for key in ("image", "image_a", "image_b", "paths", "trace", "index_path", "firmware_root"):
        values = args.get(key)
        for v in values if isinstance(values, list) else [values]:
            if not isinstance(v, str):
                continue
            path = os.path.expanduser(v)
            if not os.path.exists(path) and key.startswith("image"):
                try:
                    path = mcp_server.image_path(v)
                except Exception:      # noqa: BLE001 - an unresolvable name is recorded as such
                    path = None
            named.append([key, v, path, _stat(path) if path else None])
    out["named_files"] = named
    if tool in ("stock_hal", "stock_callsites", "stock_gpu_children", "stock_gpu_hal_slot"):
        out["stockhal_cache"] = _dir_listing(stockhal._cache_dir())
    if tool.startswith("evidence_"):
        import evidence_index
        out["evidence_caches"] = [_dir_listing(str(evidence_index.CACHE_DIR)),
                                  _dir_listing(str(evidence_index._index_cache_root()))]
    return out


def _changed(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


# ---- snapshots of refused replies ----------------------------------------------------------------

class Snapshot:
    """One refused reply as JSON data (tuples become lists, other values strings, exactly as reply.dumps sends them),
    the call that made it, the inputs it was made from, and its digest; values' digests are kept as asked for."""

    def __init__(self, tool, args, body):
        text = reply.dumps(body)
        self.tool, self.args, self.key = tool, json.loads(reply.dumps(args)), _key(tool, args)
        self.doc = json.loads(text)
        self.bytes = len(text)
        self.sha256 = hashlib.sha256(text.encode()).hexdigest()
        self.id = hashlib.sha256((self.key + "\0" + self.sha256).encode()).hexdigest()[:20]
        self.inputs = inputs(tool, args)
        self.created = time.time()
        self._values = {}

    def value_sha256(self, path, value):
        if path not in self._values:
            self._values[path] = _sha(value)
        return self._values[path]

    def expires_in(self):
        return max(0, int(self.created + STORE_SECONDS - time.time()))


def _key(tool, args):
    return reply.dumps([tool, args])


def keep(tool, args, body):
    """Store a refused reply; returns its Snapshot, or None when it is larger than STORE_BYTES."""
    snap = Snapshot(tool, args, body)
    if snap.bytes > STORE_BYTES:
        return None
    _store.pop(snap.id, None)
    _store[snap.id] = snap
    while len(_store) > STORE_ENTRIES or sum(x.bytes for x in _store.values()) > STORE_BYTES:
        _store.popitem(last=False)
    return snap


def _expire():
    now = time.time()
    for rid in [rid for rid, x in _store.items() if now - x.created > STORE_SECONDS]:
        del _store[rid]


def stored():
    """(entries, bytes) held now, after dropping expired snapshots."""
    _expire()
    return len(_store), sum(x.bytes for x in _store.values())


def find(tool, args, rid):
    """(snapshot, None) for a part request, or (None, (error type, message, detail)) when it must be refused."""
    _expire()
    rerun = {"name": tool, "arguments": dict(args)}
    snap = _store.get(rid)
    if snap is None:
        return None, ("reply_part_expired",
                      "no stored reply %r: it expired (replies are kept %d s), was dropped for newer ones (at most %d "
                      "replies, %d bytes), or the server restarted; repeat the call to get a new reply_id: %s"
                      % (rid, STORE_SECONDS, STORE_ENTRIES, STORE_BYTES, reply.dumps(rerun)), {"rerun_request": rerun})
    if snap.key != _key(tool, args):
        return None, ("reply_part_mismatch",
                      "reply %r belongs to another call (%s %s); a part request repeats that call's tool and "
                      "arguments" % (rid, snap.tool, reply.dumps(snap.args)),
                      {"reply_tool": snap.tool, "reply_arguments": snap.args})
    changed = _changed(snap.inputs, inputs(tool, args))
    if changed:
        del _store[rid]
        return None, ("reply_part_stale",
                      "inputs of reply %r changed since it was made (%s), so its remaining parts could differ from "
                      "the parts already read; repeat the call for a new reply_id: %s"
                      % (rid, ", ".join(changed), reply.dumps(rerun)), {"changed": changed, "rerun_request": rerun})
    return snap, None


# ---- requests ------------------------------------------------------------------------------------

def check(part):
    """The validated reply_part argument (id, path, offset or None, limit or None); ValueError otherwise."""
    if not isinstance(part, dict):
        raise ValueError("reply_part must be an object {id, path[, offset[, limit]]}")
    unknown = set(part) - {"id", "path", "offset", "limit"}
    if unknown:
        raise ValueError("reply_part takes id, path, offset and limit; not %s" % ", ".join(sorted(unknown)))
    if not isinstance(part.get("id"), str) or not part["id"]:
        raise ValueError("reply_part needs id: the reply_id of the reply_too_large error (repeat the call to get one)")
    if "path" not in part:
        raise ValueError("reply_part needs path (\"\" for the whole reply)")
    tokens(part["path"])
    offset, limit = part.get("offset"), part.get("limit")
    for name, v, low in (("offset", offset, 0), ("limit", limit, 1)):
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < low):
            raise ValueError("reply_part.%s must be an integer >= %d" % (name, low))
    if limit is not None and offset is None:
        raise ValueError("reply_part.limit needs offset (a page); without offset the request is an outline")
    return part["id"], part["path"], offset, limit


def request(tool, args, budget_arg, rid, path, offset=None, limit=None):
    """The exact tools/call params of a part request."""
    part = {"id": rid, "path": path}
    if offset is not None:
        part["offset"] = offset
    if limit is not None:
        part["limit"] = limit
    arguments = dict(args)
    if budget_arg is not None:
        arguments["max_reply_bytes"] = budget_arg
    arguments[PARAM] = part
    return {"name": tool, "arguments": arguments}


def _fits(body, budget, request_id):
    return reply.wire_size(reply.text_result(body), request_id) <= budget


def outline(doc, path, budget, make_body, request_id=0):
    """The value at `path` with its largest parts stubbed until make_body(value, stubs) fits the budget.
    Returns (value, stubs); when nothing smaller fits, the value itself is one stub (to be paged)."""
    whole = resolve(doc, path)
    value = copy.deepcopy(whole)
    sizes = {}
    total = _size(value, path, sizes)
    stubs = []
    stub_cost = 400                    # a stub plus its entry in next_requests, roughly

    def body_size(v):
        return reply.wire_size(reply.text_result(make_body(v, stubs)), request_id)

    while True:
        current = body_size(value)
        if current <= budget:
            return value, stubs
        excess = current - budget
        cands = [(p, n) for p, n in sizes.items() if p != path and n > stub_cost
                 and not any(p == s or p.startswith(s + "/") for s, _ in stubs)]
        if not cands:
            stubs[:] = [(path, total)]
            return _stub(whole, path, total), stubs
        # one stub that removes the excess, the smallest such (keeps the most data inline); else the largest
        # part, descending into a child that holds at least half of it
        enough = [c for c in cands if c[1] - stub_cost >= excess]
        if enough:
            chosen = min(enough, key=lambda c: (c[1], c[0]))
        else:
            chosen = max(cands, key=lambda c: (c[1], c[0]))
            while True:
                kids = [(p, n) for p, n in cands if p.startswith(chosen[0] + "/")
                        and "/" not in p[len(chosen[0]) + 1:] and n * 2 >= chosen[1]]
                if not kids:
                    break
                chosen = max(kids, key=lambda c: (c[1], c[0]))
        p, n = chosen
        rel = tokens(p)[len(tokens(path)):]
        parent = value
        for tok in rel[:-1]:
            parent = parent[int(tok)] if isinstance(parent, list) else parent[tok]
        key = int(rel[-1]) if isinstance(parent, list) else rel[-1]
        parent[key] = _stub(parent[key], p, n)
        stubs.append((p, n))
        saved = n - _esc(reply.dumps(parent[key]))
        for a in sizes:                  # ancestors shrink by what the stub saved
            if p.startswith(a + "/") or a == path:
                sizes[a] -= saved


def items(value, offset):
    """(kind, total, the items from offset) of a pageable value."""
    if isinstance(value, dict):
        pairs = list(value.items())
        return "object", len(pairs), [[k, v] for k, v in pairs[offset:]]
    if isinstance(value, (list, tuple)):
        return "list", len(value), list(value[offset:])
    if isinstance(value, str):
        return "string", len(value), value[offset:]
    raise ValueError("a %s has no items to page; ask for its outline (reply_part without offset)" % type(value).__name__)


def page(value, offset, limit, budget, make_body, request_id=0):
    """(kind, total, chunk): chunk is the longest run of whole items from offset, at most limit, that fits the
    budget; it is empty when the item at offset alone does not fit."""
    kind, total, rest = items(value, offset)
    if offset > total:
        raise ValueError("reply_part.offset %d is past the end: the value has %d items" % (offset, total))
    cap = len(rest) if limit is None else min(limit, len(rest))

    def fits(k):
        return _fits(make_body(kind, total, rest[:k]), budget, request_id)

    if fits(cap):
        return kind, total, rest[:cap]
    lo, hi = 0, cap                    # the answer is in [lo, hi): fits(hi) is false
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if fits(mid):
            lo = mid
        else:
            hi = mid
    return kind, total, rest[:lo]


ORDER = {"list": "the list order of the reply", "object": "the key order of the reply",
         "string": "character order of the string"}


def serve(tool, args, budget_arg, budget, part, snap, provenance, request_id=0):
    """The body (and whether it is an error) of a reply_part request on a stored Snapshot."""
    rid, path, offset, limit = part
    doc = snap.doc
    value = resolve(doc, path)
    common = {"id": rid, "path": path, "result_sha256": snap.sha256, "result_bytes": snap.bytes,
              "value_sha256": snap.value_sha256(path, value), "expires_in_seconds": snap.expires_in()}

    def req(p, o=None, lim=None):
        return request(tool, args, budget_arg, rid, p, o, lim)

    if offset is None:
        def make_body(v, stubs):
            meta = dict(common, kind="outline", type=_kind(resolve(doc, path)),
                        stubs=len(stubs), note="each stub {\"$part\": pointer} is fetched with the request in "
                        "next_requests (a page from offset 0); everything else is the reply's own data")
            body = {PARAM: meta, "value": v}
            if stubs:
                body["next_requests"] = [req(p, 0) for p, _ in stubs]
            body["vbios_lab"] = provenance
            return body
        v, stubs = outline(doc, path, budget, make_body, request_id)
        return make_body(v, stubs), False

    def make_body(kind, total, chunk):
        returned = len(chunk)
        nxt = offset + returned if offset + returned < total else None
        meta = dict(common, kind="page", type=kind, total=total, offset=offset, limit=limit, returned=returned,
                    next_offset=nxt, order=ORDER[kind])
        body = {PARAM: meta, ("text" if kind == "string" else "items"): chunk}
        if nxt is not None:
            body["next_request"] = req(path, nxt, limit)
        body["vbios_lab"] = provenance
        return body
    kind, total, chunk = page(value, offset, limit, budget, make_body, request_id)
    if not chunk and offset < total:
        key = list(value)[offset] if kind == "object" else offset
        if kind == "string":
            return error_body("reply_part_too_large", "not even one character fits the budget; raise "
                              "max_reply_bytes", provenance), True
        return error_body("reply_part_too_large",
                          "item %d of %r is over the %d-byte budget on its own; get its outline with the "
                          "next_request, then continue this value at offset %d" % (offset, path, budget, offset + 1),
                          provenance, value_type=kind, total=total, offset=offset, key=key,
                          next_request=req(join(path, key)),
                          then=req(path, offset + 1, limit) if offset + 1 < total else None), True
    return make_body(kind, total, chunk), False


def error_body(kind, message, provenance, **detail):
    return {"error": {"type": kind, "message": message, **{k: v for k, v in detail.items() if v is not None}},
            "vbios_lab": provenance}
