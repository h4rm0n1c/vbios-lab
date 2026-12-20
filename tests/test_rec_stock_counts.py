"""0.9.1 recovery regressions from the consumer review (client/review/REVIEW.md): #3 the vbios_initregs_vs_trace
per-register summary, #4 stock_callsites function= attribution, #10 evidence_status/scope and slot notation on
stock_callsites caller=/slot= and stock_hal slot answers, #11 a hash over tool-paged initregs rows; and from the
upgrade exercise (upgrade/REPORT.md) C8, stock_hal key order depending on cache state, and D4, callsites-prepare
--status exiting 0 when not ready.

Shapes are the reviewer's saved replies: initregs rows and statuses from r/096..r/099 (GM107 image fd7bf204b922789a
against trace.20Y2jOXn: 0x61a868 has a matching and a differing record, 0x2070c an ADD and a write record), the
four r/T2 sites at displacement 0x128 whose receiver the server resolved to ConfidentialCompute, OBJUVM,
GraphicsManager and KernelDisplay while OBJGPIO is the object bound there, the r/010 and r/029 rows, and stock_hal
binder rows as stockhal.bind writes them (decimal string slot keys). Tests on the configured trace, image and
callsite index are skipped by name when those are missing.
"""
import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import evidence_index  # noqa: E402
import mcp_server  # noqa: E402
import registers  # noqa: E402
import reply  # noqa: E402
import stockhal  # noqa: E402
import tools_callsites  # noqa: E402


def _per_register(rows):
    """register -> set of row statuses, from the rows themselves."""
    out = {}
    for row in rows:
        out.setdefault(row["static_firmware_evidence"]["register"], set()).add(row["observed_trace"]["status"])
    return out


def _register_summary(result, trace):
    """The per-register status summary. The candidate (e0a0b21) called it register_counts and gave each register one
    status; it is read here only so that the test fails on the candidate by the counts, not by a missing key."""
    return result.get("registers_with_status", result.get("register_counts", {})).get(trace, {})


# GM107 records as initscript.registers gives them (r/096 static_firmware_evidence), reduced to four registers.
RECORDS = [
    {"kind": "called", "index": 3, "offset": 0x9a10, "opcode": "0x7a", "role": "write", "register": 0x61a868, "data": 0x1},
    {"kind": "called", "index": 5, "offset": 0x9c40, "opcode": "0x7a", "role": "write", "register": 0x61a868, "data": 0x7},
    {"kind": "called", "index": 4, "offset": 0x9b20, "opcode": "0x97", "role": "add", "register": 0x2070c,
     "mask": 0xffffff00, "data": 0xf7},
    {"kind": "called", "index": 4, "offset": 0x9b30, "opcode": "0x7a", "role": "write", "register": 0x2070c, "data": 0x1e6e},
    {"kind": "called", "index": 2, "offset": 0x9900, "opcode": "0x37", "role": "copy", "register": 0x9400,
     "source_register": 0x9410},
    {"kind": "called", "index": 2, "offset": 0x9910, "opcode": "0x7a", "role": "write", "register": 0xd68c, "data": 0x5},
]
TRACE = ("vfio_region_write  (0000:0a:00.0:region0+0x61a868, 0x1, 4)\n"
         "vfio_region_write  (0000:0a:00.0:region0+0x2070c, 0x1e6e, 4)\n"
         "vfio_region_write  (0000:0a:00.0:region0+0x9400, 0x3, 4)\n"
         "vfio_region_write  (0000:0a:00.0:region0+0xd68c, 0x6, 4)\n")


class TraceFile(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".log")
        with os.fdopen(fd, "w") as f:
            f.write(TRACE)
        self.saved = registers.TRACES
        registers.TRACES = [{"name": "q", "chip": "GM107", "path": self.path, "format": "qemu-vfio"}]
        registers._trace_cache.clear()

    def tearDown(self):
        registers.TRACES = self.saved
        registers._trace_cache.clear()
        os.unlink(self.path)


class RegisterSummaryTests(TraceFile):
    """#3: no register with a differing write or a not-comparable record may disappear from the summary."""

    def test_every_status_of_every_register_is_counted(self):
        result = registers.compare_initregs(RECORDS, "GM107", trace="q", limit=500)
        per_reg = _per_register(result["rows"])
        self.assertEqual(per_reg[0x61a868], {"written_match", "written_diff"})
        self.assertEqual(per_reg[0x2070c], {"written_match", "not_statically_comparable_add"})
        summary = _register_summary(result, "q")
        for status in ("written_match", "written_diff", "not_statically_comparable_add",
                       "not_statically_comparable_copy"):
            want = sum(status in s for s in per_reg.values())
            self.assertEqual(summary.get(status), want, f"{status}: summary {summary}")

    def test_status_sets_partition_the_registers_and_name_mixed_ones(self):
        result = registers.compare_initregs(RECORDS, "GM107", trace="q", limit=500)
        sets = result["register_status_sets"]["q"]
        self.assertEqual(sets, {"not_statically_comparable_add+written_match": 1, "not_statically_comparable_copy": 1,
                                "written_diff": 1, "written_diff+written_match": 1})
        self.assertEqual(sum(sets.values()), result["registers_total"]["q"])
        self.assertEqual(result["row_counts"]["q"], {"not_statically_comparable_add": 1, "not_statically_comparable_copy": 1,
                                                     "written_diff": 2, "written_match": 2})
        self.assertIn("written_match", result["status_legend"])
        self.assertIn("not necessarily the first", result["status_legend"]["written_match"])
        self.assertIn("No status is ranked", result["register_summary_rule"])
        self.assertNotIn("register_counts", result)

    def test_rows_hash_covers_every_page(self):
        whole = registers.compare_initregs(RECORDS, "GM107", trace="q", limit=500)
        joined, offset, hashes = [], 0, set()
        while offset is not None:
            page = registers.compare_initregs(RECORDS, "GM107", trace="q", offset=offset, limit=2)
            joined += json.loads(reply.dumps(page["rows"]))   # as the client receives them
            hashes.add(page.get("rows_sha256"))
            offset = page["next_offset"]
        self.assertEqual(hashes, {whole.get("rows_sha256")})
        self.assertEqual(hashlib.sha256(reply.dumps(joined).encode()).hexdigest(), whole["rows_sha256"])


def _configured_gm107():
    try:
        image = mcp_server.image_path("fd7bf204b922789a")
    except Exception:
        return None
    if not any(t["name"] == "trace.20Y2jOXn" and os.path.isfile(t.get("path", "")) for t in registers.TRACES):
        return None
    return image


GM107_IMAGE = _configured_gm107()   # resolved once: other test modules repoint mcp_server.INDEX at temporary files


@unittest.skipUnless(GM107_IMAGE, "GM107 image fd7bf204b922789a (corpus index) or trace.20Y2jOXn is not configured")
class ConfiguredGM107Tests(unittest.TestCase):
    """The reviewer's call r/096..r/099 (vbios_initregs_vs_trace image=fd7bf204b922789a chip=GM107): every aggregate
    is reproduced by counting the real rows of all pages."""

    def test_gm107_aggregates_are_reproduced_from_the_rows(self):
        r = mcp_server.t_initregs_vs_trace(GM107_IMAGE, "GM107", limit=500)
        rows, offset = list(r["rows"]), r["next_offset"]
        while offset is not None:
            page = mcp_server.t_initregs_vs_trace(GM107_IMAGE, "GM107", offset=offset, limit=500)
            rows += page["rows"]
            offset = page["next_offset"]
        t = "trace.20Y2jOXn"
        self.assertEqual(len(rows), r["rows_total"])
        per_reg = _per_register(rows)
        from collections import Counter
        self.assertEqual(_register_summary(r, t), dict(Counter(st for v in per_reg.values() for st in v)))
        self.assertEqual(r.get("row_counts", {}).get(t), dict(Counter(x["observed_trace"]["status"] for x in rows)))
        self.assertEqual(r["registers_total"][t], len(per_reg))
        self.assertEqual(r["register_status_sets"][t], dict(Counter("+".join(sorted(v)) for v in per_reg.values())))
        blocks = {}
        for reg, v in per_reg.items():
            blocks.setdefault("0x%06x" % (reg & ~0xfff), Counter())["+".join(sorted(v))] += 1
        self.assertEqual(r["by_block_status_sets"][t], {b: dict(c) for b, c in blocks.items()})
        self.assertEqual(r["mixed_registers"][t], {"0x%x" % reg: sorted(v) for reg, v in sorted(per_reg.items())
                                                   if len(v) > 1})
        self.assertEqual(r["register_overlaps"][t], {
            "matching_and_differing_write": sum({"written_match", "written_diff"} <= v for v in per_reg.values()),
            "matching_write_only": sum(v == {"written_match"} for v in per_reg.values()),
            "differing_write_without_match": sum("written_diff" in v and "written_match" not in v
                                                 for v in per_reg.values())})
        # The numbers the review derived from the same rows (REVIEW.md Task 5).
        self.assertEqual((len(rows), len(per_reg)), (1082, 679))
        self.assertEqual(_register_summary(r, t)["written_match"], 624)
        self.assertEqual(_register_summary(r, t)["written_diff"], 8)
        self.assertEqual(_register_summary(r, t)["not_statically_comparable_add"], 7)
        self.assertEqual(sum(any(s.startswith("not_statically") for s in v) for v in per_reg.values()), 15)
        self.assertEqual(r["register_overlaps"][t], {"matching_and_differing_write": 6, "matching_write_only": 608,
                                                     "differing_write_without_match": 2})
        self.assertEqual(hashlib.sha256(reply.dumps(json.loads(reply.dumps(rows))).encode()).hexdigest(),
                         r["rows_sha256"])


# ---------------------------------------------------------------------------------------------- stock_callsites

def _site(instruction, displacement, caller, receiver=None, chain=None):
    """An index row as the 580.178.04 index (schema 8) stores it: integers, receiver with provenance."""
    return {"caller": caller, "displacement": displacement, "instruction": instruction, "kind": "call_thunk",
            "register": "RDI", "source_instruction": instruction - 7,
            "receiver": ({"class": receiver, "provenance": "resolved: " + chain} if receiver else
                         {"class": None, "provenance": "unresolved: thunk receiver register is not derived from a "
                                                       "known GPU child offset"})}


CHAIN = "RDI -> [arg0+0x158] -> [subdevice+0xe0] (GPU) -> [GPU+0x%x] (%s)"
SITES = [
    _site(0x6687a3a, 0x128, "_nv039961rm", "ConfidentialCompute", CHAIN % (0x23c0, "ConfidentialCompute")),  # r/T2
    _site(0x6c06be6, 0x128, "_nv058143rm", "OBJUVM", CHAIN % (0x22f0, "OBJUVM")),
    _site(0x6869598, 0x128, "_nv058135rm", "GraphicsManager", CHAIN % (0x1fb8, "GraphicsManager")),
    _site(0x64a5b31, 0x128, "_nv057600rm", "KernelDisplay", CHAIN % (0x1f58, "KernelDisplay")),
    _site(0x6600010, 0x128, "_nv012000rm", "OBJGPIO", CHAIN % (0x20d8, "OBJGPIO")),        # receiver is the bound object
    _site(0x6654704, 0x28, "_nv012273rm"),                                                 # unresolved
    _site(0x6654904, 0x2e0, "_nv012273rm"),
]
TAGS = ["GM107", "GP104"]
SEARCHED = {"function": "_nv037826rm", "evidence_status": "found",
            "bindings": [{"object": "Graphics", "slot": "0x28", "tags": TAGS, "form": "obj_gpu", "form_status": "inferred"},
                         {"object": "OBJGPIO", "slot": "0x128", "tags": TAGS, "form": "obj_rm_gpu",
                          "form_status": "verified"}],
            "scope": "completed cached runs of 50 objects (stock_hal seeds and NVOC classes with hal_binders) on the "
                     "requested tags",
            "coverage": {"requested_tags": TAGS, "objects_searched": 50, "objects_complete": 50}}
NO_BINDING = {**SEARCHED, "function": "_nvZZZZZZrm", "bindings": [], "evidence_status": "not_found"}
SYMBOLS = {"status": "available", "image_base": 0x616f810,
           "name_to_address": {"_nv037826rm": 1, "_nv030444rm": 2, "_nv012273rm": 3, "_nv039961rm": 4}}


class CallsiteEnv(unittest.TestCase):
    def setUp(self):
        index = {"sites": [dict(s) for s in SITES], "evidence": "indirect memory displacement matches are candidates [I]"}
        for p in (mock.patch.object(tools_callsites, "_index", return_value=index),
                  mock.patch.object(evidence_index, "_symbol_map", return_value=SYMBOLS)):
            p.start()
            self.addCleanup(p.stop)


def _callers(rows):
    return sorted(r["caller"] for r in rows)


class FunctionAttributionTests(CallsiteEnv):
    """#4 (owner decision): function= keeps every site at a bound slot, in three labelled groups: proven (receiver
    resolved to the bound object), slot candidates (receiver unresolved) and ownership conflicts (receiver resolved to
    another class, or not established as the bound object); only proven is attribution."""

    def test_sites_are_split_into_proven_candidate_and_conflict_groups(self):
        with mock.patch.object(mcp_server, "t_stock_hal", return_value=SEARCHED):
            r = tools_callsites.t_stock_callsites(function="_nv037826rm")
        self.assertEqual(_callers(r["callsites_proven"]), ["_nv012000rm"])
        self.assertEqual(_callers(r["callsites_slot_candidates"]), ["_nv012273rm"])
        self.assertEqual(_callers(r["callsites_ownership_conflict"]),
                         ["_nv039961rm", "_nv057600rm", "_nv058135rm", "_nv058143rm"])
        self.assertNotIn("callsites", r)               # no list mixes the groups
        counts = r["counts"]
        self.assertEqual((counts["proven"]["callsites"], counts["slot_candidates"]["callsites"],
                          counts["ownership_conflict"]["callsites"], counts["sites_at_bound_slots"]), (1, 1, 4, 6))
        self.assertEqual(counts["ownership_conflict"]["by_displacement"], {"0x128": 4})
        for row in r["callsites_ownership_conflict"]:
            # The stub stock_hal reply lists no cached runs, so no conflict class was run: each row must say that
            # what the receiver's slot holds is not established (second focused verification of 8540045).
            self.assertIn("not shown to be a call of _nv037826rm", row["ownership"])

    def test_receiver_of_an_unnamed_seed_slot_is_kept_as_unestablished_ownership(self):
        searched = {**SEARCHED, "bindings": [{"object": "_nv006021rm", "slot": "0x2e0", "tags": TAGS,
                                              "form": "obj_gpu", "form_status": "verified"}]}
        index = {"sites": [_site(0x6654904, 0x2e0, "_nv012273rm", "Pmu", CHAIN % (0x2120, "Pmu"))],
                 "evidence": "candidates"}
        with mock.patch.object(mcp_server, "t_stock_hal", return_value=searched), \
             mock.patch.object(tools_callsites, "_index", return_value=index):
            r = tools_callsites.t_stock_callsites(function="_nv037826rm")
        (row,) = r["callsites_ownership_conflict"]
        self.assertIn("have no known class", row["ownership"])
        self.assertEqual(r["counts"]["proven"]["callsites"], 0)

    def test_counts_and_direct_calls_say_what_they_cover(self):
        with mock.patch.object(mcp_server, "t_stock_hal", return_value=SEARCHED):
            r = tools_callsites.t_stock_callsites(function="_nv037826rm")
        self.assertIn("not a count of calls of _nv037826rm", r["counts"]["what"])
        self.assertIn("only proven is attribution", r["counts"]["what"])
        self.assertIn("candidates, not shown to be calls of _nv037826rm", r["counts"]["slot_candidates"]["what"])
        self.assertIs(r["direct_calls"]["included"], False)
        self.assertIn("scope", r)

    def test_function_rows_use_the_hex_notation_of_slot_rows(self):
        # r/010 (function=) had decimal integers where r/029 (slot=) had hex strings for the same sites.
        with mock.patch.object(mcp_server, "t_stock_hal", return_value=SEARCHED):
            by_function = tools_callsites.t_stock_callsites(function="_nv037826rm")
        by_slot = tools_callsites.t_stock_callsites(slot="0x28")
        f = by_function["callsites_slot_candidates"][0]
        s = by_slot["callsites"][0]
        for key in ("instruction", "source_instruction", "displacement"):
            self.assertEqual(f[key], s[key], key)
        self.assertEqual(f["displacement"], "0x28")

    def test_unknown_function_is_an_error_not_an_empty_answer(self):
        # r/129: function=_nvZZZZZZrm answered not_found exactly as a real function that is never bound.
        with mock.patch.object(mcp_server, "t_stock_hal", return_value=NO_BINDING):
            with self.assertRaisesRegex(ValueError, "unknown function '_nvZZZZZZrm'"):
                tools_callsites.t_stock_callsites(function="_nvZZZZZZrm")


class CallerAndSlotStatusTests(CallsiteEnv):
    """#10: caller= and slot= answers carry evidence_status and scope; an unknown caller is an error."""

    def test_caller_without_indirect_sites_is_not_found_with_scope(self):
        r = tools_callsites.t_stock_callsites(caller="_nv030444rm")      # r/009
        self.assertEqual(r["callsites"], [])
        self.assertEqual(r.get("evidence_status"), "not_found")
        self.assertIn("inside the stock function _nv030444rm", r.get("scope", ""))
        self.assertIs(r["direct_calls"]["included"], False)
        self.assertEqual(reply.violations(r), [])

    def test_unknown_caller_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "unknown caller '_nvZZZZZZrm'"):   # r/011
            tools_callsites.t_stock_callsites(caller="_nvZZZZZZrm")

    def test_slot_answer_has_status_scope_and_counts(self):
        r = tools_callsites.t_stock_callsites(slot="0x2e0")             # r/029
        self.assertEqual(r.get("evidence_status"), "found")
        self.assertIn("on any receiver", r.get("scope", ""))
        self.assertEqual(r["counts"]["callsites"], 1)
        empty = tools_callsites.t_stock_callsites(slot="0x7777")
        self.assertEqual(empty.get("evidence_status"), "not_found")
        self.assertEqual(reply.violations(empty), [])


# ---------------------------------------------------------------------------------------------- stock_hal

class StockHalEnv(unittest.TestCase):
    """A stand-in stock object and Unicorn path; the binder process is replaced by serve(data)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        obj, py = os.path.join(self.tmp.name, "object"), os.path.join(self.tmp.name, "python")
        for path in (obj, py):
            open(path, "w").close()
        saved = (stockhal.configured, mcp_server.subprocess.run, os.environ.get("VBIOSLAB_STOCKHAL_CACHE"))

        def restore():
            stockhal.configured, mcp_server.subprocess.run, cache = saved
            if cache is None:
                os.environ.pop("VBIOSLAB_STOCKHAL_CACHE", None)
            else:
                os.environ["VBIOSLAB_STOCKHAL_CACHE"] = cache
            mcp_server._stock_hal_results.clear()
            self.tmp.cleanup()
        self.addCleanup(restore)
        stockhal.configured = lambda: {"stock_object": obj, "unicorn_python": py, "nvdriver": None}
        os.environ["VBIOSLAB_STOCKHAL_CACHE"] = os.path.join(self.tmp.name, "cache")
        mcp_server._stock_hal_results.clear()
        # ClockManager's GM107 run as stockhal.bind prints it: decimal string keys (r/002: "1000" ... "288").
        slots = {"1000": "_nv019771rm", "1008": "_nv021010rm", "288": "_nv005870rm", "296": "_nv005871rm",
                 "992": "_nv019770rm"}
        data = {"object": "_nv005859rm", "binders": ["_nv005859rm"], "form": "obj_rm_gpu", "forms": {},
                "form_status": "verified", "form_basis": "BASIS", "classes": ["Therm"], "object_sha256": "f",
                "evidence": "executed stock binder in Unicorn [D]", "tags": {"GM107": {"slots": slots, "properties": []}}}
        self.serve(data)

    def serve(self, data):
        mcp_server._stock_hal_results.clear()
        mcp_server.subprocess.run = lambda cmd, **k: types.SimpleNamespace(returncode=0, stdout=json.dumps(data), stderr="")


class StockHalSlotTests(StockHalEnv):
    """#10/#12: stock_hal slot not_found carries scope; per-tag slot tables use hex keys in numeric order."""

    def test_slot_not_found_states_its_scope(self):
        r = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"], slot="0x7d0")      # r/006
        self.assertEqual(r["evidence_status"], "not_found")
        self.assertIn("_nv005859rm", r.get("scope", ""))
        self.assertIn("GM107", r.get("scope", ""))
        self.assertEqual(reply.violations(r), [])

    def test_per_tag_slot_tables_are_hex_in_numeric_order(self):
        r = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"])
        keys = list(r["tags"]["GM107"]["slots"])
        self.assertEqual(keys, ["0x120", "0x128", "0x3e0", "0x3e8", "0x3f0"])
        self.assertEqual([row["slot"] for row in r["slots"]], keys)
        again = mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107"], slot="0x120")   # cache not converted
        self.assertEqual(again["tags"], {"GM107": "_nv005870rm"})


class StockHalKeyOrderTests(StockHalEnv):
    """C8: the same ClockManager answer hashed 8bd3a54b... after an on-demand bind and 2464bd2a... from the prepared
    cache, because stockhal.bind returns each tag as {slots, properties} and its cache file is written with sorted
    keys ({properties, slots})."""

    def test_same_answer_serialises_the_same_from_either_path(self):
        base = {"object": "_nv005859rm", "binders": ["_nv005859rm"], "form": "obj_rm_gpu", "forms": {},
                "form_status": "verified", "form_basis": "BASIS", "classes": ["Therm"], "object_sha256": "f",
                "evidence": "executed stock binder in Unicorn [D]"}
        slots, props = {"288": "_nv005870rm", "1000": "_nv019771rm"}, [{"offset": 32, "hex": "01"}]
        on_demand = dict(base, tags={"GM107": {"slots": slots, "properties": props},
                                     "GP104": {"slots": slots, "properties": props}})
        from_cache = json.loads(json.dumps(dict(base, tags={"GP104": {"properties": props, "slots": slots},
                                                            "GM107": {"properties": props, "slots": slots}}),
                                           sort_keys=False))
        texts = []
        for data in (on_demand, from_cache):
            self.serve(data)
            texts.append(reply.dumps(mcp_server.t_stock_hal(binder="_nv005859rm", tags=["GM107", "GP104"])))
        self.assertEqual(hashlib.sha256(texts[0].encode()).hexdigest(), hashlib.sha256(texts[1].encode()).hexdigest())


class PrepareStatusExitTests(unittest.TestCase):
    """D4: README says exit status 1 means something is still not prepared; --status exited 0 regardless."""

    def run_status(self, ready):
        report = {"ready": ready, "index": {"status": "prepared" if ready else "absent"},
                  "bindings": {"status": "complete"}, "prepare": tools_callsites.PREPARE_COMMAND}
        out = __import__("io").StringIO()
        with mock.patch.object(tools_callsites, "readiness", return_value=report), \
             __import__("contextlib").redirect_stdout(out):
            return tools_callsites.main(["--status"])

    def test_status_exit_code_follows_readiness(self):
        self.assertEqual(self.run_status(False), 1)
        self.assertEqual(self.run_status(True), 0)

    def test_command_line_status_without_an_index_exits_1(self):
        import subprocess
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if not k.startswith(("VBIOSLAB_", "XDG_"))}
            env.update(HOME=home, TMPDIR=home, PYTHONUSERBASE=__import__("site").getuserbase())
            p = subprocess.run([sys.executable, "-m", "vbioslab", "callsites-prepare", "--status"],
                               cwd=os.path.join(HERE, ".."), env=env, capture_output=True, text=True, timeout=120)
        self.assertFalse(json.loads(p.stdout)["ready"], p.stderr[-400:])
        self.assertEqual(p.returncode, 1, p.stderr[-400:])


def _callsite_index_ready():
    try:
        return tools_callsites._index_readiness().get("status") == "prepared"
    except Exception:
        return False


@unittest.skipUnless(_callsite_index_ready(), "the stock callsite index is not prepared for a configured stock object")
class ConfiguredCallsiteTests(unittest.TestCase):
    """The reviewer's calls r/008..r/025 (function=_nv037826rm) and r/010 (function=_nv030444rm)."""

    def answer(self, function):
        r = tools_callsites.t_stock_callsites(function=function)
        if r["evidence_status"] == "partial":
            self.skipTest("stock_hal bindings are incomplete in this cache (run callsites-prepare)")
        return r

    def test_nv037826rm_groups(self):
        r = self.answer("_nv037826rm")
        self.assertEqual(_callers(r["callsites_ownership_conflict"]),
                         ["_nv039961rm", "_nv057600rm", "_nv058135rm", "_nv058143rm"])
        self.assertEqual(r["counts"]["proven"]["callsites"], 0)
        self.assertEqual(r["counts"]["slot_candidates"]["callsites"], 4831)
        self.assertEqual(r["counts"]["slot_candidates"]["by_displacement"], {"0x28": 4359, "0x128": 472})
        self.assertEqual(r["counts"]["sites_at_bound_slots"], 4835)     # the review's joined total

    def test_nv030444rm_groups(self):
        r = self.answer("_nv030444rm")
        self.assertEqual((r["counts"]["proven"]["callsites"], r["counts"]["slot_candidates"]["callsites"],
                          r["counts"]["ownership_conflict"]["callsites"]), (0, 117, 0))
        self.assertEqual(r["counts"]["slot_candidates"]["distinct_callers"], 95)


if __name__ == "__main__":
    unittest.main()
