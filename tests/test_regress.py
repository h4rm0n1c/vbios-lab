import unittest

from vbioslab.regress import run_cases


class RegressRunnerTests(unittest.TestCase):
    def test_tiny_fake_case_set_pass_fail_skip_and_filter(self):
        cases = [
            {"id": "good", "sources": [], "expected": {"value": 7}},
            {"id": "bad", "sources": [], "expected": {"value": 8}},
            {"id": "skip", "sources": ["not-a-real-source"], "expected": {"value": 9}},
        ]
        results = run_cases(cases, handlers={"good": lambda _c: {"value": 7},
                                             "bad": lambda _c: {"value": 6},
                                             "skip": lambda _c: self.fail("skipped handler ran")})
        self.assertEqual([r["status"] for r in results], ["PASS", "FAIL", "SKIP"])
        self.assertIn("unknown source", results[2]["reason"])
        selected = run_cases(cases, only=["good"], handlers={"good": lambda _c: {"value": 7}})
        self.assertEqual([r["id"] for r in selected], ["good"])

    def test_fixtures_are_facts_only_and_match_cases(self):
        import re
        from vbioslab import regress
        cases = {c["id"]: c for c in regress.load_cases()}
        sem = cases["semantic-refs"]["expected"]
        rows = regress._fixture_rows(sem["computed_fixture"])
        self.assertEqual(len(rows), sem["computed_rows"])
        self.assertLessEqual(sem["computed_resolving_min"], len(rows))
        self.assertTrue(all(re.fullmatch(r"0x[0-9a-f]+", r["addr"]) for r in rows))
        gate = cases["gating-trace"]["expected"]
        self.assertEqual(len(regress._fixture_rows(gate["fixture"])), gate["table_rows"])
        for f in (regress.ROOT / "regress").iterdir():
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("/home/", text, f.name)
            self.assertIsNone(re.search(r"[0-9a-fA-F]{64,}", text), f.name)  # no image bytes

    def test_sourceless_cases_pass_and_fail_for_the_stated_reason(self):
        from unittest import mock
        from vbioslab import regress
        only = ["binder-forms-table", "stock-prerequisites-schema"]
        self.assertEqual([r["status"] for r in regress.run_cases(only=only)], ["PASS", "PASS"])
        import stockhal
        rows = {b: dict(r) for b, r in stockhal.FORM_ROWS.items()}
        rows["_nv006035rm"]["form"] = "obj_rm_gpu"          # a flipped verified form
        with mock.patch.dict(stockhal.FORM_ROWS, rows, clear=True):
            r = regress.run_cases(only=["binder-forms-table"])[0]
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["actual"]["verified"]["_nv006035rm"], "obj_rm_gpu")
        rows = {b: dict(r) for b, r in stockhal.FORM_ROWS.items()}
        rows["_nv006035rm"]["status"] = "unverified"        # a verified row quietly downgraded
        with mock.patch.dict(stockhal.FORM_ROWS, rows, clear=True):
            r = regress.run_cases(only=["binder-forms-table"])[0]
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["actual"]["unverified_rows"], 10)


if __name__ == "__main__":
    unittest.main()
