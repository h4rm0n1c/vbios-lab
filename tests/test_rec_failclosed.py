"""The qualification harness fails closed: no product checks, or any FAIL/NOT_AVAILABLE, never qualifies."""
import subprocess, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/qualify"))
import qualify


class FailClosedTests(unittest.TestCase):
    def _rep(self, *rows):
        rep = qualify.Report.__new__(qualify.Report)
        rep.rows = [{"part": p, "id": i, "status": s} for p, i, s in rows]
        return rep

    def test_empty_or_environment_only_runs_do_not_qualify(self):
        self.assertFalse(self._rep().ok())
        self.assertFalse(self._rep(("environment", "toolchain-isolation", qualify.PASS)).ok())

    def test_any_fail_or_not_available_does_not_qualify(self):
        self.assertTrue(self._rep(("hermetic", "a", qualify.PASS)).ok())
        self.assertFalse(self._rep(("hermetic", "a", qualify.PASS), ("live", "b", qualify.NA)).ok())
        self.assertFalse(self._rep(("hermetic", "a", qualify.PASS), ("live", "b", qualify.FAIL)).ok())

    def test_unknown_part_exits_nonzero(self):
        p = subprocess.run([sys.executable, str(ROOT / "tools/qualify/qualify.py"), "--tree", str(ROOT), "--parts",
                            "nonsense"], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("unknown part", p.stderr)


class SandboxDisposalTests(unittest.TestCase):
    def test_homes_are_removed_and_logs_kept(self):
        import tempfile, sandbox
        with tempfile.TemporaryDirectory() as d:
            home = Path(d, "transport", "home-x")
            sandbox.make_home(home)
            sandbox.env_for(ROOT, home)                       # writes the shims marker into the HOME
            (home / ".cache/vbios-lab/big.json").write_text("x" * 1000)
            (home / sandbox.TOOLCHAIN_LOG).write_text("cargo build\t/x\tpython3\n")
            Path(d, "transport", "run.log").write_text("log")
            Path(d, "results.json").write_text("{}")
            freed = sandbox.dispose_homes(d)
            self.assertFalse(home.exists())
            self.assertGreaterEqual(freed, 1000)
            self.assertTrue(Path(d, "results.json").exists() and Path(d, "transport", "run.log").exists())
            self.assertIn("cargo build", Path(d, "transport", "home-x." + sandbox.TOOLCHAIN_LOG).read_text())


if __name__ == "__main__":
    unittest.main()
