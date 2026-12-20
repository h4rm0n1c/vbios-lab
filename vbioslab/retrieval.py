"""Retrieving a reply that is over the reply budget, in parts, with nothing left out.

The server never cuts a reply: a tool reply over the budget is refused with `reply_too_large` (mcp_server.py). This
module is the route to the whole of such a reply through further requests of the same tool with the same arguments
plus the server argument `reply_part`:

    reply_part={"path": P}                       outline of the value at P
    reply_part={"path": P, "offset": N}          page of the list, object or string at P, from item N
    reply_part={"path": P, "offset": N, "limit": K}   the same, at most K items

P is a JSON Pointer (RFC 6901) into the reply the tool would have sent without the budget, less its `vbios_lab`
provenance object: "" is the whole reply, "/callsites" a key, "/callsites/7" a list item; "~1" stands for "/" and
"~0" for "~" in a key.

An outline is the value with its largest parts replaced by stubs {"$part": pointer, "type", "items", "bytes"} until
it fits the budget; everything not stubbed is the tool's own data. Each stub is fetched with a page request (named
exactly in `next_requests`); a page holds as many whole items as fit (list elements; [key, value] pairs of an object
in the tool's key order; characters of a string), with total, offset, returned and next_offset. An item that alone
is over the budget is refused with the outline request for that item.

Every part reply carries `result_sha256`, the SHA-256 of the whole reply's compact JSON (reply.dumps), and
`value_sha256` for the value at P, so a client can check that the parts it joined are the reply, unchanged between
requests. The last few whole replies are kept in memory (`MEMO_*`), so the requests of one retrieval do not rerun
a slow tool; `computed` says whether a part came from a run of this call or from that memo.
"""
import copy
import hashlib
import json
import time
from collections import OrderedDict

import reply

PARAM = "reply_part"
DESCRIPTION = ("Get a reply over the budget in parts: {path} outlines the value at a JSON Pointer (\"\" = all), "
               "{path, offset[, limit]} pages it; reply_too_large names the first request (docs/mcp-tools.md).")
# Kept short: tools/list carries it once per tool. The shape is checked by check() and documented in docs/mcp-tools.md.
SCHEMA = {"type": "object", "description": DESCRIPTION}
STUB = "$part"
STRING_STUB_MIN = 512        # strings shorter than this are never stubbed
MEMO_ENTRIES = 8
MEMO_BYTES = 256 * 1024 * 1024
MEMO_SECONDS = 1800

_memo = OrderedDict()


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


# ---- memo of whole replies -----------------------------------------------------------------------

def _key(tool, args):
    stamp = reply.provenance().stamp
    return reply.dumps([tool, args, stamp.get("code"), stamp.get("config")])


class Whole:
    """One whole reply as JSON data (tuples become lists, other values strings, exactly as reply.dumps sends
    them), with its digest and the digests of values asked for, so the parts of one retrieval are cheap."""

    def __init__(self, body):
        text = reply.dumps(body)
        self.doc = json.loads(text)
        self.bytes = len(text)
        self.sha256 = hashlib.sha256(text.encode()).hexdigest()
        self.at = time.time()
        self._values = {}

    def value_sha256(self, path, value):
        if path not in self._values:
            self._values[path] = _sha(value)
        return self._values[path]


def remember(tool, args, body):
    """Keep a whole reply for part requests of the same tool and arguments; returns it as a Whole."""
    whole = body if isinstance(body, Whole) else Whole(body)
    if whole.bytes <= MEMO_BYTES:
        key = _key(tool, args)
        _memo.pop(key, None)
        _memo[key] = whole
        while len(_memo) > MEMO_ENTRIES or sum(w.bytes for w in _memo.values()) > MEMO_BYTES:
            _memo.popitem(last=False)
    return whole


def recall(tool, args):
    """The remembered Whole reply of this tool and arguments, or None (none, or older than MEMO_SECONDS)."""
    key = _key(tool, args)
    whole = _memo.get(key)
    if whole is None:
        return None
    if time.time() - whole.at > MEMO_SECONDS:
        _memo.pop(key, None)
        return None
    _memo.move_to_end(key)
    return whole


# ---- requests ------------------------------------------------------------------------------------

def check(part):
    """The validated reply_part argument (path, offset or None, limit or None); ValueError otherwise."""
    if not isinstance(part, dict):
        raise ValueError("reply_part must be an object {path[, offset[, limit]]}")
    unknown = set(part) - {"path", "offset", "limit"}
    if unknown:
        raise ValueError("reply_part takes path, offset and limit; not %s" % ", ".join(sorted(unknown)))
    if "path" not in part:
        raise ValueError("reply_part needs path (\"\" for the whole reply)")
    tokens(part["path"])
    offset, limit = part.get("offset"), part.get("limit")
    for name, v, low in (("offset", offset, 0), ("limit", limit, 1)):
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < low):
            raise ValueError("reply_part.%s must be an integer >= %d" % (name, low))
    if limit is not None and offset is None:
        raise ValueError("reply_part.limit needs offset (a page); without offset the request is an outline")
    return part["path"], offset, limit


def request(tool, args, budget_arg, path, offset=None, limit=None):
    """The exact tools/call params of a part request."""
    part = {"path": path}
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


def serve(tool, args, budget_arg, budget, part, whole, computed, provenance, request_id=0):
    """The body (and whether it is an error) of a reply_part request on a Whole reply."""
    path, offset, limit = part
    doc = whole.doc
    value = resolve(doc, path)
    common = {"path": path, "result_sha256": whole.sha256, "result_bytes": whole.bytes,
              "value_sha256": whole.value_sha256(path, value), "computed": computed}
    if offset is None:
        def make_body(v, stubs):
            meta = dict(common, kind="outline", type=_kind(resolve(doc, path)),
                        stubs=len(stubs), note="each stub {\"$part\": pointer} is fetched with the request in "
                        "next_requests (a page from offset 0); everything else is the reply's own data")
            body = {PARAM: meta, "value": v}
            if stubs:
                body["next_requests"] = [request(tool, args, budget_arg, p, 0) for p, _ in stubs]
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
            body["next_request"] = request(tool, args, budget_arg, path, nxt, limit)
        body["vbios_lab"] = provenance
        return body
    kind, total, chunk = page(value, offset, limit, budget, make_body, request_id)
    if not chunk and offset < total:
        key = list(value)[offset] if kind == "object" else offset
        item = join(path, key)
        if kind == "string":
            return error_body("reply_part_too_large", "not even one character fits the budget; raise "
                              "max_reply_bytes", provenance), True
        nxt = request(tool, args, budget_arg, item)
        return error_body("reply_part_too_large",
                          "item %d of %r is over the %d-byte budget on its own; get its outline with the "
                          "next_request, then continue this value at offset %d" % (offset, path, budget, offset + 1),
                          provenance, value_type=kind, total=total, offset=offset, key=key, next_request=nxt,
                          then=request(tool, args, budget_arg, path, offset + 1, limit) if offset + 1 < total
                          else None), True
    return make_body(kind, total, chunk), False


def error_body(kind, message, provenance, **detail):
    return {"error": {"type": kind, "message": message, **{k: v for k, v in detail.items() if v is not None}},
            "vbios_lab": provenance}
