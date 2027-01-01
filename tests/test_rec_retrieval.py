"""0.9.1 recovery, evidence retrieval under the reply budget: every reply the 64 KiB guard refuses can be retrieved
whole through further MCP requests (reply_part), and the parts join to exactly the reply the tool returns unpaged.

Each test sends the refused request through mcp_server.handle (the code path of a real tools/call), follows the
reply_too_large error's next_request and every next_requests/next_request it is given, checks that no reply is over
the budget, that pages are contiguous (offset, returned, total, next_offset) with no item missing or repeated, that
every part names the refusal's reply_id and result_sha256, and that the joined value is byte-identical (reply.dumps)
to the tool function's own result. SnapshotTests cover what the parts are read from: the refused reply itself (no
second run of the tool), refused for an unknown, expired, foreign or stale id, kept in bounded memory for a bounded
time. On 0.9.0 and on the 0.9.1 candidate 0d68c2d there is no such route: reply_part is an unknown argument and the
error names no next request, so these tests fail there.

The real-data classes use the configured inputs (corpus index and images, stock object with Unicorn Python, nvdriver
source) and are skipped by name when they are missing. Stock HAL runs go to a private cache.
"""
import hashlib, json, os, sys, tempfile, unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import mcp_server, reply  # noqa: E402

sys.modules.setdefault("mcp_server", mcp_server)
BUDGET = reply.DEFAULT_BUDGET
GV100 = "62a3a9e68f7d5c8cc88f624c61b6548065a9c06f3ad898338b6fe794176a8ac8"   # nvidia-titan-v-32768 (raw IFR)
GP104 = "00cc71a32fc36e7bc777bb1f36f2ab37a8b804da9aa37d4bd69fa4bac671f728"   # gainward-gtx-1070-8192 (raw IFR)


def sha(value):
    return hashlib.sha256(reply.dumps(value).encode()).hexdigest()


class Client:
    """A client that only does what the replies tell it: follow next_request(s) until the reply is whole."""

    def __init__(self, test, budget=BUDGET):
        self.test, self.budget, self.calls, self.max_bytes, self.results = test, budget, 0, 0, set()

    def send(self, name, arguments):
        res = mcp_server.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                 "params": {"name": name, "arguments": arguments}})
        size = reply.wire_size(res, 7)
        self.calls += 1
        self.max_bytes = max(self.max_bytes, size)
        budget = arguments.get("max_reply_bytes", reply.DEFAULT_BUDGET)
        self.test.assertLessEqual(size, budget, "a reply over the budget left the server")
        return json.loads(res["content"][0]["text"]), bool(res.get("isError"))

    def first(self, name, arguments):
        """The whole reply of a call, through reply_part when the call is refused."""
        body, err = self.send(name, arguments)
        if not err:
            body.pop("vbios_lab")
            return body, False
        self.test.assertEqual(body["error"]["type"], "reply_too_large", body["error"].get("message"))
        nxt = body["error"]["next_request"]
        self.test.assertEqual(nxt["name"], name)
        self.reply_id = body["error"]["reply_id"]
        self.test.assertEqual(nxt["arguments"]["reply_part"], {"id": self.reply_id, "path": ""})
        self.results.add(body["error"]["result_sha256"])
        self.test.assertIn(json.dumps(nxt["arguments"]["reply_part"], separators=(",", ":")),
                           body["error"]["message"], "the message names the exact next request")
        return self.outline(nxt), True

    def _part(self, req):
        self.test.assertEqual(req["arguments"]["reply_part"]["id"], self.reply_id)
        body, err = self.send(req["name"], req["arguments"])
        if not err:
            meta = body["reply_part"]
            self.test.assertEqual(meta["id"], self.reply_id)
            self.results.add(meta["result_sha256"])
            self.test.assertEqual(len(self.results), 1, "the parts come from one result")
        return body, err

    def outline(self, req):
        body, err = self._part(req)
        self.test.assertFalse(err, body)
        meta, value = body["reply_part"], body["value"]
        self.test.assertEqual(meta["kind"], "outline")
        wanted = {r["arguments"]["reply_part"]["path"]: r for r in body.get("next_requests", [])}
        self.test.assertEqual(len(wanted), meta["stubs"])

        def fill(v):
            if isinstance(v, dict) and "$part" in v and set(v) == {"$part", "type", "items", "bytes"}:
                got = self.pages(wanted.pop(v["$part"]))
                self.test.assertEqual(len(got), v["items"])
                return got
            if isinstance(v, dict):
                return {k: fill(x) for k, x in v.items()}
            if isinstance(v, list):
                return [fill(x) for x in v]
            return v
        value = fill(value)
        self.test.assertEqual(wanted, {}, "every stub is in the outline")
        self.test.assertEqual(sha(value), meta["value_sha256"])
        return value

    def pages(self, req):
        out, expected, kind, total = [], 0, None, None
        while req is not None:
            body, err = self._part(req)
            if err:   # one item over the budget on its own: its outline, then the rest of the value
                self.test.assertEqual(body["error"]["type"], "reply_part_too_large", body)
                e = body["error"]
                self.test.assertEqual(e["offset"], expected, "the refused item is the next one")
                kind, total = e["value_type"], total if total is not None else e["total"]
                item_path = e["next_request"]["arguments"]["reply_part"]["path"]
                self.test.assertTrue(item_path.endswith("/" + str(e["key"]).replace("~", "~0").replace("/", "~1")))
                item = self.outline(e["next_request"])
                out.append([e["key"], item] if kind == "object" else item)
                expected += 1
                req = body["error"].get("then")
                continue
            meta = body["reply_part"]
            self.test.assertEqual(meta["kind"], "page")
            self.test.assertEqual(meta["offset"], expected, "pages are contiguous")
            kind, total = meta["type"], total if total is not None else meta["total"]
            self.test.assertEqual(meta["total"], total)
            chunk = body["text"] if kind == "string" else body["items"]
            self.test.assertEqual(meta["returned"], len(chunk))
            self.test.assertGreater(meta["returned"], 0)
            out.extend(chunk)
            expected += len(chunk)
            self.test.assertEqual(meta["next_offset"], expected if expected < total else None)
            req = body.get("next_request")
            self.test.assertEqual(req is None, meta["next_offset"] is None)
        self.test.assertEqual(expected, total, "no item missing or repeated")
        if kind == "object":
            keys = [k for k, _ in out]
            self.test.assertEqual(len(keys), len(set(keys)))
            return dict(out)
        return "".join(out) if kind == "string" else out


def library(name, arguments):
    """The tool's own result, unpaged, as the server would send it (without provenance)."""
    result = mcp_server.TOOLS[name][0](**arguments)
    body = dict(result) if isinstance(result, dict) and "vbios_lab" not in result else {"result": result}
    return json.loads(reply.dumps(body))


class RetrievalCase(unittest.TestCase):
    def whole(self, name, arguments, must_refuse=True, budget=BUDGET):
        client = Client(self, budget)
        args = dict(arguments)
        if budget != BUDGET:
            args["max_reply_bytes"] = budget
        got, refused = client.first(name, args)
        if must_refuse:
            self.assertTrue(refused, "%s %s fits the budget; the test needs a refused query" % (name, arguments))
        want = library(name, arguments)
        self.assertEqual(sha(got), sha(want), "the parts join to the unpaged result")
        if refused:
            self.assertEqual(client.results, {sha(want)})
        return client, want


CONFIGURED_INDEX = os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json"))


def _real_corpus():
    from unittest import mock
    try:
        with mock.patch.object(mcp_server, "INDEX", CONFIGURED_INDEX):
            return os.path.isfile(CONFIGURED_INDEX) and all(
                os.path.isfile(mcp_server.image_path(sha[:16])) for sha in (GP104, GV100))
    except Exception:
        return False


def _real_stock():
    import stockhal
    paths = stockhal.configured()
    return all(paths.get(k) and os.path.exists(paths[k]) for k in ("stock_object", "unicorn_python"))


def _real_nvdriver():
    import registers
    return bool(registers.NVDRIVER) and os.path.isdir(registers.NVDRIVER)


class MechanismTests(RetrievalCase):
    """The route itself, on a real decoder's output for a synthetic image (runs with no configured inputs)."""

    @classmethod
    def setUpClass(cls):
        import synth
        cls.tmp = tempfile.TemporaryDirectory()
        folder = os.path.join(cls.tmp.name, "a" * 200)       # the path is a part of the refusal: a long one must fit too
        os.mkdir(folder)
        cls.image = os.path.join(folder, "synth.rom")
        with open(cls.image, "wb") as f:
            f.write(synth.build(full=True, pascal=True))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_refused_profile_is_retrieved_whole_at_the_smallest_budget(self):
        args = {"image": self.image}
        sections = [k for k in library("vbios_profile", args)["sections"]]
        client, want = self.whole("vbios_profile", {"image": self.image, "sections": sections},
                                  budget=reply.MIN_BUDGET)
        self.assertGreater(client.calls, 2)

    def test_stock_fields_no_arguments(self):
        """The bundled stock field registry (no configured input): 66,856 bytes unfiltered in 0d68c2d."""
        client, want = self.whole("stock_fields", {})
        self.assertEqual(want["count"], len(want["fields"]))

    def test_part_arguments_are_checked(self):
        client = Client(self, reply.MIN_BUDGET)
        refused, _ = client.send("vbios_profile", {"image": self.image, "sections": ["operating_points"],
                                                   "max_reply_bytes": reply.MIN_BUDGET})
        rid = refused["error"]["reply_id"]
        for part, text in (({"path": ""}, "needs id"), ({"id": rid, "offset": 0}, "needs path"),
                           ({"id": rid, "path": "x"}, "not a JSON Pointer"),
                           ({"id": rid, "path": "", "limit": 3}, "needs offset"),
                           ({"id": rid, "path": "", "offset": -1}, ">= 0"),
                           ({"id": rid, "path": "", "bogus": 1}, "takes id, path, offset and limit"),
                           ({"id": rid, "path": "/nope"}, "keys there: 'identity'")):
            body, err = client.send("vbios_profile", {"image": self.image, "sections": ["operating_points"],
                                                      "max_reply_bytes": reply.MIN_BUDGET, "reply_part": part})
            self.assertTrue(err)
            self.assertEqual(body["error"]["type"], "invalid_argument")
            self.assertIn(text, body["error"]["message"])

    def test_every_tool_advertises_reply_part(self):
        import tool_catalogue
        for tool in mcp_server.tools_list():
            self.assertIn("reply_part", tool["inputSchema"]["properties"], tool["name"])
        self.assertEqual(tool_catalogue.audit(mcp_server.TOOLS), [])


class SnapshotTests(RetrievalCase):
    """What parts are read from (owner conditions for reply_part): the refused reply itself, byte for byte; one id per
    refused reply, refused when unknown, expired, foreign or stale, never mixed with another answer; memory only,
    bounded in count, bytes and time; no second run of the tool for parts 2..N. Uses the bundled stock field registry
    and a synthetic image's real decode, so it runs with nothing configured."""

    @classmethod
    def setUpClass(cls):
        import synth
        cls.tmp = tempfile.TemporaryDirectory()
        cls.image = os.path.join(cls.tmp.name, "synth.rom")
        with open(cls.image, "wb") as f:
            f.write(synth.build(full=True, pascal=True))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        import retrieval
        retrieval._store.clear()

    def refuse(self, client, name, args):
        body, err = client.send(name, args)
        self.assertTrue(err)
        self.assertEqual(body["error"]["type"], "reply_too_large")
        return body["error"]

    def test_parts_join_to_exactly_the_refused_reply(self):
        client, want = self.whole("stock_fields", {})
        unrefused, err = client.send("stock_fields", {"max_reply_bytes": reply.MAX_BUDGET})
        self.assertFalse(err)
        unrefused.pop("vbios_lab")
        self.assertEqual(reply.dumps(unrefused), reply.dumps(want))
        self.assertEqual(client.results, {sha(unrefused)})

    def test_parts_never_run_the_tool_again(self):
        from unittest import mock
        fn, desc, props, req = mcp_server.TOOLS["stock_fields"]
        runs = []

        def counted(**kw):
            runs.append(kw)
            return fn(**kw)
        client = Client(self)
        with mock.patch.dict(mcp_server.TOOLS, {"stock_fields": (counted, desc, props, req)}):
            got, refused = client.first("stock_fields", {})
        self.assertTrue(refused)
        self.assertGreater(client.calls, 2)
        self.assertEqual(len(runs), 1, "parts 2..N are read from the stored reply")
        self.assertEqual(sha(got), sha(library("stock_fields", {})))

    def test_unknown_and_foreign_ids_are_refused(self):
        client = Client(self)
        a = self.refuse(client, "stock_fields", {})
        b = self.refuse(client, "stock_fields", {"chip": "GM107"})
        self.assertNotEqual(a["reply_id"], b["reply_id"])
        body, err = client.send("stock_fields", {"reply_part": {"id": b["reply_id"], "path": ""}})
        self.assertEqual(body["error"]["type"], "reply_part_mismatch")
        self.assertEqual(body["error"]["reply_arguments"], {"chip": "GM107"})
        body, err = client.send("stock_fields", {"reply_part": {"id": "0" * 20, "path": ""}})
        self.assertEqual(body["error"]["type"], "reply_part_expired")
        self.assertEqual(body["error"]["rerun_request"], {"name": "stock_fields", "arguments": {}})

    def test_a_changed_input_refuses_the_remaining_parts(self):
        client = Client(self, reply.MIN_BUDGET)
        args = {"image": self.image, "sections": ["operating_points"], "max_reply_bytes": reply.MIN_BUDGET}
        e = self.refuse(client, "vbios_profile", args)
        first, err = client.send("vbios_profile", e["next_request"]["arguments"])
        self.assertFalse(err)
        st = os.stat(self.image)
        os.utime(self.image, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))   # the image is rewritten
        body, err = client.send("vbios_profile", e["next_request"]["arguments"])
        self.assertTrue(err)
        self.assertEqual(body["error"]["type"], "reply_part_stale")
        self.assertEqual(body["error"]["changed"], ["named_files"])
        rerun = body["error"]["rerun_request"]
        self.assertEqual(rerun["arguments"], {"image": self.image, "sections": ["operating_points"]})
        again = self.refuse(client, "vbios_profile", dict(rerun["arguments"], max_reply_bytes=reply.MIN_BUDGET))
        body, err = client.send("vbios_profile", again["next_request"]["arguments"])
        self.assertFalse(err, body)

    def test_storage_is_bounded_in_count_and_bytes(self):
        import retrieval
        from unittest import mock
        client = Client(self, reply.MIN_BUDGET)
        chips = ["GM107", "GM108", "GM200", "GM204", "GM206", "GP100", "GP102", "GP104", "GP106"]
        ids = [self.refuse(client, "stock_fields", {"chip": c, "max_reply_bytes": reply.MIN_BUDGET})["reply_id"]
               for c in chips]
        entries, held = retrieval.stored()
        self.assertEqual(entries, retrieval.STORE_ENTRIES)
        self.assertLessEqual(held, retrieval.STORE_BYTES)
        body, _ = client.send("stock_fields", {"chip": chips[0], "max_reply_bytes": reply.MIN_BUDGET,
                                               "reply_part": {"id": ids[0], "path": ""}})
        self.assertEqual(body["error"]["type"], "reply_part_expired", "the oldest is dropped first")
        body, err = client.send("stock_fields", {"chip": chips[-1], "max_reply_bytes": reply.MIN_BUDGET,
                                                 "reply_part": {"id": ids[-1], "path": ""}})
        self.assertFalse(err)
        with mock.patch.object(retrieval, "STORE_BYTES", 1000):
            e = self.refuse(client, "stock_fields", {})
        self.assertNotIn("reply_id", e)
        self.assertIn("too large (over 1000 bytes) to keep", e["message"])

    def test_an_expired_id_names_the_call_that_makes_a_new_one(self):
        import retrieval
        from unittest import mock
        client = Client(self)
        e = self.refuse(client, "stock_fields", {})
        later = retrieval.time.time() + retrieval.STORE_SECONDS + 1
        with mock.patch.object(retrieval.time, "time", return_value=later):
            body, err = client.send("stock_fields", e["next_request"]["arguments"])
        self.assertEqual(body["error"]["type"], "reply_part_expired")
        self.assertIn("repeat the call", body["error"]["message"])
        self.assertEqual(body["error"]["rerun_request"], {"name": "stock_fields", "arguments": {}})
        again = self.refuse(client, "stock_fields", body["error"]["rerun_request"]["arguments"])
        body, err = client.send("stock_fields", again["next_request"]["arguments"])
        self.assertFalse(err)

    def test_the_refusal_names_the_narrower_routes_first(self):
        e = self.refuse(Client(self), "stock_fields", {})
        message = e["message"]
        self.assertLess(message.index("ask for less: give object, offset or chip"), message.index("fallback"))
        self.assertIsNone(e["paging"], "stock_fields' offset is an object offset, not paging")
        self.assertNotIn("page with", message)
        import tool_catalogue
        paged = sorted(n for n in mcp_server.TOOLS if tool_catalogue.PAGING.get(n))
        self.assertEqual(paged, ["evidence_lookup", "fw_program_census", "fw_vbios_ucodes", "nv_register", "research_job",
                                 "stock_field_writers", "stock_gpu_children",
                                 "vbios_initregs", "vbios_initregs_vs_trace"])


class SyntheticCallsiteRetrievalTests(RetrievalCase):
    """The refusal/paging route over a small prepared callsite index: deterministic, no stock object needed."""

    def setUp(self):
        import tools_callsites
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.obj = os.path.join(self.tmp.name, "stock.o")
        body = b"synthetic stock object"
        with open(self.obj, "wb") as f:
            f.write(body)
        digest = hashlib.sha256(body).hexdigest()
        self.cache = os.path.join(self.tmp.name, "callsites")
        os.makedirs(self.cache)
        sites = [{"caller": "_nv%06drm" % i, "displacement": 0x28, "instruction": 0x6000000 + i,
                  "kind": "call", "register": "RAX",
                  "receiver": {"class": None, "provenance": "unresolved: synthetic receiver"}}
                 for i in range(80)]
        index = {"schema": tools_callsites._INDEX_SCHEMA, "object_sha256": digest, "image_base": 0x6000000,
                 "sites": sites, "field_writers": [], "register_refs": [], "evidence": "synthetic"}
        path = os.path.join(self.cache, "%s.schema%d.json" % (digest, tools_callsites._INDEX_SCHEMA))
        with open(path, "w") as f:
            json.dump(index, f)
        for p in (patch.dict(os.environ, {"VBIOSLAB_CALLSITES_CACHE": self.cache}),
                  patch.object(tools_callsites.stockhal, "configured", return_value={"stock_object": self.obj})):
            p.start()
            self.addCleanup(p.stop)
        tools_callsites._PROCESS_INDEX.clear()
        tools_callsites._PROCESS_SIGNATURES.clear()
        self.addCleanup(tools_callsites._PROCESS_INDEX.clear)
        self.addCleanup(tools_callsites._PROCESS_SIGNATURES.clear)

    def test_prepared_index_refuses_then_pages_whole(self):
        client, want = self.whole("stock_callsites", {"slot": "0x28"}, budget=reply.MIN_BUDGET)
        self.assertEqual(len(want["callsites"]), 80)
        self.assertGreater(client.calls, 1)


@unittest.skipUnless(_real_stock(), "stock object and Unicorn Python are not configured")
class StockRetrievalTests(RetrievalCase):
    """stock_hal object-only and stock_callsites replies are 61 KB to 12.9 MB on the configured 580.178.04 object;
    in 0d68c2d no argument combination returns them whole (slot=0x28 alone is 1.3 MB, over the maximum budget)."""

    def require_callsite_index(self):
        """The stock_callsites cases need a prepared index of this schema; skip by name instead of failing on the
        budget assertion when the mutable research cache has none (or another schema's)."""
        import tools_callsites
        try:
            state = tools_callsites._index_readiness()
        except Exception as exc:
            self.skipTest("the stock callsite index is not available: %s; run `%s`" % (
                exc, tools_callsites.PREPARE_COMMAND))
        if state.get("status") != "prepared":
            self.skipTest("the stock callsite index is %s (%s): run `%s`" % (
                state.get("status"), state.get("found") or state.get("reason") or state.get("path"),
                tools_callsites.PREPARE_COMMAND))

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved = os.environ.get("VBIOSLAB_STOCKHAL_CACHE")
        os.environ["VBIOSLAB_STOCKHAL_CACHE"] = cls.tmp.name     # stock_hal object runs write here only
        mcp_server._stock_hal_results.clear()

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("VBIOSLAB_STOCKHAL_CACHE")
        if cls.saved is not None:
            os.environ["VBIOSLAB_STOCKHAL_CACHE"] = cls.saved
        mcp_server._stock_hal_results.clear()
        cls.tmp.cleanup()

    def test_stock_hal_object_only_all_tags(self):
        client, want = self.whole("stock_hal", {"object": "ClockManager"})
        self.assertEqual(len(want["tags"]), 12)
        self.assertGreater(len(want["slots"]), 100)

    def test_an_item_over_the_budget_is_outlined(self):
        """At the smallest budget one chip's bindings (an object member) are over the budget on their own: the
        page refuses that item, names its key, its outline request and the page after it."""
        args = {"object": "ClockManager", "max_reply_bytes": reply.MIN_BUDGET}
        client = Client(self, reply.MIN_BUDGET)
        refused, _ = client.send("stock_hal", args)
        rid = refused["error"]["reply_id"]
        body, err = client.send("stock_hal", dict(args, reply_part={"id": rid, "path": "/tags", "offset": 0}))
        self.assertTrue(err)
        e = body["error"]
        self.assertEqual((e["type"], e["value_type"], e["key"], e["offset"], e["total"]),
                         ("reply_part_too_large", "object", "GM107", 0, 12))
        self.assertEqual(e["next_request"]["arguments"]["reply_part"], {"id": rid, "path": "/tags/GM107"})
        self.assertEqual(e["then"]["arguments"]["reply_part"], {"id": rid, "path": "/tags", "offset": 1})
        self.whole("stock_hal", {"object": "ClockManager"}, budget=reply.MIN_BUDGET)

    def test_stock_callsites_slot_over_the_maximum_budget(self):
        self.require_callsite_index()
        client, want = self.whole("stock_callsites", {"slot": "0x28"})
        self.assertGreater(len(want["callsites"]), 4000)
        self.assertGreater(len(reply.dumps(want)), reply.MAX_BUDGET)

    def test_stock_callsites_caller_and_function(self):
        self.require_callsite_index()
        self.whole("stock_callsites", {"slot": "0x40", "object": "ClockManager"})
        self.whole("stock_callsites", {"function": "_nv037810rm"}, must_refuse=False)


@unittest.skipUnless(_real_corpus(), "the configured corpus index or its images are missing")
class CorpusRetrievalTests(RetrievalCase):
    """Whole sections, one image's ucode table and corpus lists over the configured index (other test modules point
    mcp_server.INDEX at their own fixtures, so this class sets it for its run)."""

    @classmethod
    def setUpClass(cls):
        from unittest import mock
        cls.patch = mock.patch.object(mcp_server, "INDEX", CONFIGURED_INDEX)
        cls.patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()

    def test_profile_whole_section(self):
        self.whole("vbios_profile", {"image": GP104[:16], "sections": ["memory_tables"]})

    def test_one_image_ucode_table(self):
        # One image's table runs the nvdriver Rust bridge from the temp directory; a missing bridge would be built
        # with cargo on first use, which a test must not do.
        bridge = os.path.join(tempfile.gettempdir(), "vbios-lab-nvrs-bridge", "target", "release", "nvrs-bridge")
        if not os.path.isfile(bridge):
            self.skipTest("the nvrs bridge is not built in %s (this test does not build it)" % os.path.dirname(bridge))
        client, want = self.whole("fw_vbios_ucodes", {"image": GV100[:16]}, budget=reply.MIN_BUDGET)   # about 4.5 KB
        self.assertGreater(len(want["images"]), 0)

    def test_corpus_lists_without_a_limit(self):
        # The server refuses an index written by another version, so there is no corpus list to page.
        import corpuslib
        prov = corpuslib.load_index(CONFIGURED_INDEX)[2]
        if not prov.get("version_match") and os.environ.get(corpuslib.ALLOW_MISMATCH_ENV) != "1":
            self.skipTest("the configured corpus index was written by %s; rebuild it to run this" % prov.get("tool"))
        client, want = self.whole("vbios_find", {"limit": 100000})
        self.assertEqual(want["returned"], want["count"])
        self.whole("vbios_census", {"group_by": ["chip", "generation", "file_kind", "bios_version"], "limit": 100000})
        client, want = self.whole("vbios_select", {"where": [], "limit": 100000})
        self.assertEqual(len(want["images"]), want["count"])


GM107_IMAGE = "05d7ca74c0a5f24b"   # an IFR GM107 image of the corpus, compared with the configured GM107 trace


def _gm107_trace():
    import registers
    return any(t.get("chip") == "GM107" and os.path.isfile(os.path.expanduser(t.get("path", "")))
               for t in registers.TRACES)


@unittest.skipUnless(_real_corpus() and _gm107_trace(), "the corpus index or a configured GM107 trace is missing")
class TraceRetrievalTests(RetrievalCase):
    """vbios_initregs_vs_trace computes every compared row but 0d68c2d's schema has no offset or limit: rows after
    the first 25 (of 1,081 for this image) cannot be asked for."""

    @classmethod
    def setUpClass(cls):
        from unittest import mock
        cls.patch = mock.patch.object(mcp_server, "INDEX", CONFIGURED_INDEX)
        cls.patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()

    def test_own_paging_reaches_every_row(self):
        client, rows, offset, total = Client(self), [], 0, None
        while offset is not None:
            body, err = client.send("vbios_initregs_vs_trace", {"image": GM107_IMAGE, "chip": "GM107",
                                                                "offset": offset, "limit": 25})
            self.assertFalse(err, body)
            total = body["rows_total"]
            rows += body["rows"]
            offset = body["next_offset"]
        self.assertGreater(total, 25)
        self.assertEqual(len(rows), total)
        first = library("vbios_initregs_vs_trace", {"image": GM107_IMAGE, "chip": "GM107", "limit": 500})
        self.assertEqual(sha(rows[:500]), sha(first["rows"]))

    def test_widest_page_is_retrieved_whole(self):
        self.whole("vbios_initregs_vs_trace", {"image": GM107_IMAGE, "chip": "GM107", "limit": 500})


class LocalSourceRetrievalTests(RetrievalCase):
    """Tools over other configured sources; each test is skipped by name when its source is not configured."""

    def test_every_nvgpu_macro(self):
        import nvgpu_hw
        if not nvgpu_hw.configured_root():
            self.skipTest("nvgpu headers are not configured (VBIOSLAB_NVGPU_HW / nvgpu_hw)")
        client, want = self.whole("nvgpu_hw", {"name": "_", "limit": 100000})
        self.assertGreater(len(reply.dumps(want)), reply.MAX_BUDGET)

    def test_stock_falcon_index(self):
        if not _real_stock():
            self.skipTest("stock object is not configured")
        try:
            library("fw_index", {"chip": "GV100", "image": "0x1153b38"})
        except (RuntimeError, OSError) as exc:
            self.skipTest("stock firmware or envydis is not available: %s" % exc)
        self.whole("fw_index", {"chip": "GV100", "image": "0x1153b38"})


@unittest.skipUnless(_real_nvdriver(), "nvdriver source is not configured")
class RegisterRetrievalTests(RetrievalCase):
    def test_one_register_with_many_source_references(self):
        # nvdriver lines and semantic candidates page with nvdriver_offset/limit (default 40); the largest page is still
        # over the budget for this address and is read whole through reply_part.
        client, want = self.whole("nv_register", {"address": "0x1000", "chip": "GV100", "nvdriver_limit": 1000})
        # 0.9.1: semantic matches are labelled candidates (result_kind), not headlined as references.
        self.assertEqual(want["nvdriver_semantic"]["result_kind"], "candidates")
        self.assertGreater(want["nvdriver_semantic"]["candidate_count"], 1000)
        self.assertEqual(len(want["nvdriver_semantic"]["candidates"]), 1000)


if __name__ == "__main__":
    unittest.main()
