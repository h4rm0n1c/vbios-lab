"""Follow a `reply_too_large` refusal through `reply_part` and rebuild the whole reply (qualification part 3).

The refusal carries `reply_id`, `result_sha256` and `next_request` (the outline of the whole value). Outlines hold
stubs {"$part", "type", "items", "bytes"}; each stub is read in pages (`items` or `text`) whose `reply_part` metadata
gives total/offset/returned/next_offset; an item too large on its own is refused with `reply_part_too_large`, which
names its own outline request and `then`, the request after it. The rebuilt value must hash to `result_sha256`.
"""
import hashlib
import json
import time


def sha(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), default=str).encode()).hexdigest()


class Crawl:
    def __init__(self, sess, timeout, budget):
        self.sess, self.timeout, self.budget = sess, timeout, budget
        self.calls = self.pages = self.item_outlines = 0
        self.max_bytes = 0
        self.ids, self.sha256s = set(), set()

    def send(self, req):
        r = self.sess.call(req["name"], req["arguments"], self.timeout)
        self.calls += 1
        self.max_bytes = max(self.max_bytes, r.size)
        if r.size > req["arguments"].get("max_reply_bytes", self.budget):
            raise AssertionError(f"part reply {r.size} B over the budget")
        body = r.payload if isinstance(r.payload, dict) else {}
        meta = body.get("reply_part") or (body.get("error") or {})
        if meta.get("result_sha256"):
            self.sha256s.add(meta["result_sha256"])
        if meta.get("id") or meta.get("reply_id"):
            self.ids.add(meta.get("id") or meta.get("reply_id"))
        return body, r.is_error

    def outline(self, req):
        body, err = self.send(req)
        if err:
            raise AssertionError(f"outline refused: {json.dumps(body)[:200]}")
        wanted = {q["arguments"]["reply_part"]["path"]: q for q in body.get("next_requests", [])}

        def fill(v):
            if isinstance(v, dict) and set(v) == {"$part", "type", "items", "bytes"}:
                got = self.pages_of(wanted.pop(v["$part"]))
                if len(got) != v["items"]:
                    raise AssertionError(f"stub {v['$part']}: {len(got)} items, outline says {v['items']}")
                return got
            if isinstance(v, dict):
                return {k: fill(x) for k, x in v.items()}
            if isinstance(v, list):
                return [fill(x) for x in v]
            return v

        value = fill(body["value"])
        if wanted:
            raise AssertionError(f"next_requests not used by any stub: {sorted(wanted)[:3]}")
        if body["reply_part"].get("value_sha256") and sha(value) != body["reply_part"]["value_sha256"]:
            raise AssertionError(f"value at {body['reply_part'].get('path')!r} does not hash to value_sha256")
        return value

    def pages_of(self, req):
        out, expected, kind, total = [], 0, None, None
        while req is not None:
            body, err = self.send(req)
            if err:
                e = body.get("error") or {}
                if e.get("type") != "reply_part_too_large" or e.get("offset") != expected:
                    raise AssertionError(f"page refused: {json.dumps(e)[:200]}")
                kind, total = e["value_type"], e["total"] if total is None else total
                self.item_outlines += 1
                item = self.outline(e["next_request"])
                out.append([e["key"], item] if kind == "object" else item)
                expected += 1
                req = e.get("then")
                continue
            m = body["reply_part"]
            self.pages += 1
            kind, total = m["type"], m["total"] if total is None else total
            chunk = body["text"] if kind == "string" else body["items"]
            if m["offset"] != expected or m["total"] != total or m["returned"] != len(chunk) or not chunk:
                raise AssertionError(f"page metadata inconsistent at offset {expected}: {json.dumps(m)[:200]}")
            out.extend(chunk)
            expected += len(chunk)
            if m["next_offset"] != (expected if expected < total else None):
                raise AssertionError(f"next_offset {m['next_offset']} after {expected} of {total}")
            req = body.get("next_request")
        if expected != total:
            raise AssertionError(f"read {expected} of {total} items")
        if kind == "object":
            if len({k for k, _ in out}) != len(out):
                raise AssertionError("duplicate keys across object pages")
            return dict(out)
        return "".join(out) if kind == "string" else out


def reconstruct(sess, refusal, timeout, budget):
    """(ok, detail, stats) for one reply_too_large refusal payload."""
    e = refusal.get("error") or {}
    if e.get("type") != "reply_too_large":
        return False, f"not a reply_too_large refusal: {e.get('type')}", {}
    if not e.get("next_request") or not e.get("result_sha256"):
        return False, "refusal names no reply_part request or result_sha256", {}
    c = Crawl(sess, timeout, budget)
    t0 = time.monotonic()
    try:
        doc = c.outline(e["next_request"])
    except (AssertionError, KeyError, TypeError) as exc:
        return False, f"reply_part route failed after {c.calls} calls: {exc}", {"calls": c.calls}
    stats = {"calls": c.calls, "pages": c.pages, "item_outlines": c.item_outlines, "max_part_bytes": c.max_bytes,
             "parts_seconds": round(time.monotonic() - t0, 2), "joined_bytes": len(json.dumps(doc, separators=(",", ":"), default=str))}
    problems = []
    if sha(doc) != e["result_sha256"]:
        problems.append("joined value does not hash to result_sha256")
    if c.sha256s - {e["result_sha256"]}:
        problems.append(f"parts report other result_sha256 values: {sorted(c.sha256s)[:3]}")
    if c.ids - {e.get("reply_id")}:
        problems.append(f"parts report other reply ids: {sorted(c.ids)[:3]}")
    detail = ("; ".join(problems) if problems else
              f"rebuilt {stats['joined_bytes']} B exactly (sha256 {e['result_sha256'][:12]}) in {c.calls} part calls, "
              f"{stats['parts_seconds']}s, largest part {c.max_bytes} B")
    return not problems, detail, stats
