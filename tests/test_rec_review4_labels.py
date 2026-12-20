"""Fourth consumer review: headline labels. stock_callsites function= states attribution before any count; nv_register
nvdriver counts say they are text matches and warn for small addresses (0x0: 14,444 lines)."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import registers

# Literal-index row shape (registers._nvdriver_index).
ROW = {"kind": "src", "file_class": "src", "path": "src/nvidia/src/gpu/a.rs", "line": 1, "text": "let x = 0x0;",
       "text_truncated": False, "text_chars": 12, "occurrences": 1, "literals": ["0x0"]}


class NvdriverLabelTests(unittest.TestCase):
    def test_small_address_warns_and_count_is_a_text_match(self):
        r = registers.nvdriver_refs(0x0, literal_index={0x0: [ROW], "_resolved_commit": "e4159100"})
        self.assertIn("not a count of references", r["count_counts"])
        self.assertIn("do not cite this count as register references", r["small_address_warning"])

    def test_register_sized_address_has_no_warning(self):
        row = dict(ROW, text="const X: u32 = 0x10a004;", literals=["0x10a004"])
        r = registers.nvdriver_refs(0x10a004, literal_index={0x10a004: [row], "_resolved_commit": "e4159100"})
        self.assertNotIn("small_address_warning", r)


class AttributionTests(unittest.TestCase):
    def test_function_reply_leads_with_attribution(self):
        import tools_callsites, inspect
        src = inspect.getsource(tools_callsites.t_stock_callsites)
        self.assertIn("attribution_status", src)
        self.assertIn("GPU object itself", src)


class VerificationFollowUpTests(unittest.TestCase):
    """Focused MCP verification of d9692e0 (D1, D2, D4)."""
    def test_tsv_notes_carry_the_warning_and_meaning(self):
        r = {"nvdriver": registers.nvdriver_refs(0x0, literal_index={0x0: [ROW], "_resolved_commit": "e4159100"})}
        notes = registers._notes(r, ("nvdriver",))
        self.assertIn("small_address_warning", notes)
        self.assertIn("not a count of references", notes)

    def test_candidates_are_not_called_non_calls(self):
        import inspect, tools_callsites
        src = inspect.getsource(tools_callsites.t_stock_callsites)
        self.assertNotIn("are not calls of", src)
        self.assertNotIn("candidates, not calls of", src)
        self.assertIn("not shown to be calls of", src)

    def test_no_binding_is_not_available(self):
        import inspect, tools_callsites
        src = inspect.getsource(tools_callsites.t_stock_callsites)
        self.assertIn('"not_available" if not bindings', src)


def _stock_configured():
    try:
        import stockhal
        c = stockhal.configured()
        return bool(c.get("stock_object")) and bool(c.get("unicorn_python"))
    except Exception:
        return False


@unittest.skipUnless(_stock_configured(), "stock object and Unicorn Python not configured")
class AttributionFollowUpTests(unittest.TestCase):
    """Second focused verification (8540045): caller=+object= attribution, conflicts on classes never run, proven on an
    inferred form. Real configured index; skips by name if the callsite index is not prepared."""
    def _run(self, obj):
        import mcp_server
        return obj in (mcp_server.t_stock_hal(function="_nv033954rm").get("cached_objects") or [])

    def _call(self, **kw):
        import tools_callsites
        r = tools_callsites.t_stock_callsites(**kw)
        if r.get("evidence_status") == "not_available" and "prepare" in r:
            self.skipTest("callsite index not prepared")
        return r

    def test_caller_object_rows_say_whether_the_binding_applies(self):
        r = self._call(caller="_nv057600rm", object="GraphicsManager")
        row = next(x for x in r["callsites"] if x["instruction"] == "0x64a5d31")
        self.assertTrue(row["slot_bindings_apply"].startswith("no: the receiver is resolved to KernelDisplay"))

    def test_conflict_on_a_class_never_run_is_not_a_negative(self):
        r = self._call(function="_nv033954rm")
        rows = {x["instruction"]: x["ownership"] for x in r["callsites_ownership_conflict"]}
        self.assertIn("not established", rows["0x64a5d31"])          # KernelDisplay: never has a stock_hal run
        # OBJUVM: the wording depends on whether this cache holds an OBJUVM run (prepared caches do).
        if self._run("OBJUVM"):
            self.assertIn("a call on another object", rows["0x6c067e6"])
        else:
            self.assertIn("not established", rows["0x6c067e6"])

    def test_negative_on_an_inferred_receiver_form_is_hedged(self):
        r = self._call(function="_nv033954rm", object="OBJGPIO")
        rows = {x["instruction"]: x["ownership"] for x in r["callsites_ownership_conflict"]}
        if self._run("OBJUVM"):
            self.assertIn("if OBJUVM's inferred call form is right", rows["0x6c067e6"])
        else:
            self.assertNotIn("a call on another object", rows["0x6c067e6"])
        self.assertIn("object applies to caller= and slot= only", r["object_ignored"])
        self.assertIn("resolver's GPU child-pointer chains", r["evidence"])

    def test_proven_on_an_inferred_form_says_so(self):
        r = self._call(function="_nv033954rm")
        self.assertEqual((r["attribution_status"], r["attribution_form_status"]), ("proven", "inferred"))
        self.assertIn("proven only if that form is right", r["attribution"])


if __name__ == "__main__":
    unittest.main()
