"""Regression checks against an image from the configured corpus index."""
import json
import os
import sys
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(HERE, "vbioslab"))
import nvrs
import nvrs_diff
import profile as vprofile


def configured_record():
    path = os.environ.get("VBIOSLAB_INDEX", os.path.expanduser("~/.cache/vbios-lab/corpus-inventory.json"))
    if not os.path.isfile(path):
        return None
    from corpuslib import _records, unique
    for record in unique(_records(path)):
        if record.get("path") and os.path.isfile(record["path"]):
            return record
    return None


class NvrsRecoveryTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("VBIOSLAB_NVDRIVER_SRC"), "nvdriver_src not configured")
    def test_real_bridge_provenance_and_voltage_field_sources(self):
        record = configured_record()
        if not record:
            self.skipTest("configured corpus image unavailable")
        result = nvrs.nvrs_vbios(record["path"], ["volt-devices"])["commands"][0]
        self.assertRegex(result["nvdriver_commit"], r"^[0-9a-f]{40}$")
        self.assertTrue(os.path.isabs(result["nvdriver_tree"]))
        self.assertIsInstance(result["nvdriver_dirty"], bool)
        self.assertIn("BIT P[20]", result["evidence"])
        self.assertIn("nvdriver constants", result["evidence"])
        parsed = result["result"]
        if parsed.get("status") == "parsed":
            for device in parsed["devices"]:
                for field in ("pwm_period_raw", "min_uv", "max_uv", "volt_step_uv"):
                    self.assertIn(field, device)

    @unittest.skipUnless(os.environ.get("VBIOSLAB_NVDRIVER_SRC"), "nvdriver_src not configured")
    def test_diff_accounts_for_fields_and_missing_transform(self):
        record = configured_record()
        if not record:
            self.skipTest("configured corpus image unavailable")
        profile = vprofile.build(record["path"])
        if not profile.get("identity"):
            self.skipTest("configured image has no profile identity")
        results = {command: nvrs.run_command(record["path"], command) for command in
                   ("rom", "devinit", "volt-devices", "pmu-groups", "thermal-table")}
        rows, skipped = nvrs_diff._comparison_rows(profile, results, profile["identity"].get("family_inferred") or "unknown")
        self.assertEqual(set(nvrs_diff.FIELD_SPECS), {r["field"] for r in rows} | set(skipped))
        for field in ("voltage.pwm_period_raw", "voltage.min_uv", "voltage.max_uv", "voltage.volt_step_uv"):
            self.assertIn(field, skipped)
            self.assertIn("constant", skipped[field])
        results["thermal-table"] = {"nvdriver_commit": None, "result": {"status": "unavailable", "reason": "regression missing-input case"}}
        rows, skipped = nvrs_diff._comparison_rows(profile, results, profile["identity"].get("family_inferred") or "unknown")
        self.assertFalse(any(r["field"].startswith("thermal.") for r in rows))
        self.assertIn("unavailable: regression missing-input case", skipped["thermal.records"])

    def test_default_vbios_call_is_bounded_and_explicit_full_detail_remains(self):
        with patch.object(nvrs, "run_command", return_value={"result": {"status": "parsed"}}) as run:
            result = nvrs.nvrs_vbios("image.rom")
            self.assertEqual([x["command"] for x in result["commands"]], ["devinit"])
            run.assert_called_once_with("image.rom", "devinit")
            full = nvrs.nvrs_vbios("image.rom", ["devinit", "rom", "pmu-groups", "volt-devices", "thermal-table"])
            self.assertEqual(len(full["commands"]), 5)


if __name__ == "__main__":
    unittest.main()
