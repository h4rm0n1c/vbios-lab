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


if __name__ == "__main__":
    unittest.main()
