"""Upgrade exercise findings (wk/vbl-final/upgrade/REPORT.md): the stamp refusal must give a runnable rebuild command
with the index's roots (C1); a new inventory records its roots and build time; nvrs tools that cannot build the bridge
say so once and actionably (C2, C3)."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vbioslab"))
import corpuslib


class StampRefusalTests(unittest.TestCase):
    def test_refusal_names_the_exact_rebuild_command(self):
        with tempfile.TemporaryDirectory() as d:
            recs = [{"path": f"/corpus/a/{i}.rom", "sha256": "%064x" % i, "nvidia": True} for i in range(3)] + \
                   [{"path": "/corpus/b/x.rom", "sha256": "f" * 64, "nvidia": True}]
            idx = Path(d, "corpus-inventory.json")
            idx.write_text(json.dumps({"schema": "vbios-lab/inventory/2", "tool": "vbios-lab 0.9.0", "records": recs}))
            _h, _r, prov = corpuslib.load_index(str(idx))
            os.environ.pop(corpuslib.ALLOW_MISMATCH_ENV, None)
            with self.assertRaises(ValueError) as cm:
                corpuslib.check_stamp(prov)
        msg = str(cm.exception)
        self.assertIn(f"python3 -m vbioslab inventory {idx} /corpus/a /corpus/b", msg)
        self.assertNotIn("index.roots", msg)
        self.assertIn("4 files", msg)

    def test_inventory_records_roots(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "roms"); src.mkdir(); Path(src, "not-a-rom.bin").write_bytes(b"\0" * 64)
            out = Path(d, "inv.json")
            p = subprocess.run([sys.executable, "-m", "vbioslab", "inventory", str(out), str(src)], cwd=ROOT,
                               capture_output=True, text=True, env={**os.environ, "HOME": d})
            self.assertEqual(p.returncode, 0, p.stderr[-400:])
            head = json.loads(out.read_text())
        self.assertEqual(head["roots"], [{"root": str(src), "records": 1}])
        self.assertNotIn("built", head)   # byte-identical output for identical inputs


class BridgeBuildFailureTests(unittest.TestCase):
    """Real shape (upgrade/evidence sbx-pop toolchain log): cargo build --release --manifest-path
    <HOME>/.cache/vbios-lab/nvrs-bridge/Cargo.toml in nvdriver-master-ro, exit 97 (no toolchain)."""
    def _fake_run(self, calls):
        def run(cmd, *a, **k):
            calls.append(cmd[0])
            if cmd[0] == "git":
                return subprocess.CompletedProcess(cmd, 0, "" if "status" in cmd else "0ec167a0a3c1994945d9\n", "")
            raise subprocess.CalledProcessError(97, cmd, "", "qualification sandbox: cargo is disabled")
        return run

    def test_one_build_attempt_and_an_actionable_error(self):
        import nvrs
        calls = []
        with tempfile.TemporaryDirectory() as d, patch.object(nvrs, "nvdriver_source", return_value=Path(d)), \
             patch.object(nvrs.subprocess, "run", side_effect=self._fake_run(calls)), patch.dict(nvrs._BUILD_FAILED, clear=True):
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "Build it once with: cd .* && cargo build --release"):
                    nvrs.build(cache_dir=Path(d, "bridge"))
        self.assertEqual(calls.count("cargo"), 1)

    def test_nvrs_diff_is_not_a_success_without_the_bridge(self):
        import nvrs, nvrs_diff
        with tempfile.TemporaryDirectory() as d:
            idx = Path(d, "inv.json")
            idx.write_text(json.dumps({"schema": "vbios-lab/inventory/2", "tool": "x", "records": [
                {"path": "/x.rom", "sha256": "a" * 64, "nvidia": True, "inferred": {"family": "GV100"}}]}))
            with patch.object(nvrs, "build", side_effect=RuntimeError("the nvrs bridge ... Build it once with: x")):
                with self.assertRaisesRegex(RuntimeError, "Build it once"):
                    nvrs_diff.diff(str(idx), "GV100")


if __name__ == "__main__":
    unittest.main()
