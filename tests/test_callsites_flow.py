"""Second register-reference pass: constants across blocks, forwarding wrappers, and the lists that are only leads.
Synthetic code; no stock bytes."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vbioslab"))
import tools_callsites as tc  # noqa: E402

try:
    import capstone  # noqa: F401
except ImportError:
    capstone = None

CALL = "e8 00 00 00 00"


def flow(hexcode, relocs, entries=()):
    return tc._flow(bytes.fromhex(hexcode), 0, relocs, entries)


@unittest.skipIf(capstone is None, "Capstone is not installed")
class FlowTests(unittest.TestCase):
    def ecx(self, hexcode, at, entries=()):
        sites, _ = flow(hexcode, {at + 1: "_nv053912rm"}, entries)
        return sites[0][3].get("rcx")

    def test_a_constant_crosses_a_join_only_when_every_path_agrees(self):
        # mov ecx,K1; test eax,eax; je L; mov ecx,K2; L: call
        same = "b9 00 71 13 00 85 c0 74 05 b9 00 71 13 00 " + CALL + " c3"
        differ = "b9 00 71 13 00 85 c0 74 05 b9 04 71 13 00 " + CALL + " c3"
        self.assertEqual(self.ecx(same, 14), ("c", 0x137100))
        self.assertIsNone(self.ecx(differ, 14))

    def test_nothing_is_known_where_data_points_into_the_code(self):
        code = "b9 00 71 13 00 90 " + CALL + " c3"
        self.assertEqual(self.ecx(code, 6), ("c", 0x137100))
        self.assertIsNone(self.ecx(code, 6, entries=(5,)))

    def test_a_call_keeps_only_callee_saved_registers_and_index_stays_computed(self):
        # mov r12d,K; mov ecx,K; call other; call accessor -> ecx unknown; mov ecx,r12d; call accessor
        code = "41 bc 00 71 13 00 b9 00 71 13 00 " + CALL + " " + CALL + " 44 89 e1 " + CALL + " c3"
        sites, _ = flow(code, {12: "_x", 17: "_nv053912rm", 25: "_nv053912rm"})
        self.assertEqual([s[3].get("rcx") for s in sites[1:]], [None, ("c", 0x137100)])
        self.assertEqual(self.ecx("41 8d 8c 24 08 01 04 00 " + CALL + " c3", 8), ("s", 0x40108))

    def test_wrapper_needs_the_unchanged_argument(self):
        forward, _ = flow("89 d1 " + CALL + " c3", {3: "_nv053907rm"})              # mov ecx,edx
        changed, _ = flow("8d 4a 04 " + CALL + " c3", {4: "_nv053907rm"})           # lea ecx,[rdx+4]
        caller, _ = flow("ba 14 70 13 00 " + CALL + " c3", {6: "_nv000002rm"})       # mov edx,K
        functions = {"_nv000002rm": forward, "_nv000003rm": changed, "_nv000004rm": caller}
        self.assertEqual(tc._find_wrappers(functions), {"_nv000002rm": {"rdx": {"read"}}})
        out = tc._flow_refs({n: (0, s) for n, s in functions.items()}, {}, 0x1000, [])
        self.assertEqual([(r["caller"], r["helper"], r["address"], r["address_evidence"]) for r in out["flow_refs"] if r["status"] == "constant"],
                         [("_nv000004rm", "_nv000002rm", 0x137014, "via_wrapper")])

    def test_leads_are_never_readers_or_writers(self):
        index = {"register_refs": [{"instruction": 1, "caller": "_idx", "access": "write", "argument_evidence": "sampled",
                                    "status": "non-constant", "address": None, "expression": {"static_offset": 0x10a504}}],
                 "indirect_args": [["_ind", 0x10a504, 2, "rcx"]],
                 "constant_mentions": {str(0x10a504): ["_ind", "_idx", "_seen"]}}
        with patch.object(tc, "_index", return_value=index):
            out = tc.t_stock_register_refs("0x10a504")
        self.assertEqual((out["readers"], out["writers"], out["references"], out["evidence_status"]), ([], [], [], "not_found"))
        self.assertEqual([r["caller"] for r in out["non_constant_candidates"]], ["_idx"])
        self.assertEqual([r["caller"] for r in out["use_not_established"]["indirect_call_argument"]], ["_ind"])
        self.assertEqual(out["use_not_established"]["constant_in_function"], ["_seen"])


if __name__ == "__main__":
    unittest.main()
