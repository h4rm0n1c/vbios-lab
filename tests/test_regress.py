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


if __name__ == "__main__":
    unittest.main()
