"""0.9.1 recovery, third consumer review (review/REVIEW.md D3, D4, D6, D7, D10, D11): every count says what it counts.

The shapes come from the reviewer's saved replies (review/r/050_nvrs_diff.json, 056_fw_vbios_ucodes.json,
060/061_fw_program_census.json, 075-078_evidence_lookup.json):

- D3: nvrs_diff chip=GP104 gave 133 pmu.power_policies rows with classification "convention difference" whose own
  assessment says "[I] category (a): ... out-of-scope family comparison", and families.GP104.disagree = 133. The
  out-of-scope rows must be counted apart from agree/disagree in every total, and the classification must follow the
  assessment's category.
- D11: the thermal not_available reason was "nvdriver thermal-table unavailable: vbios-lab found no thermal table
  offset; nvdriver thermal-table unavailable: vbios-lab found no thermal table offset".
- D4: fw_vbios_ucodes distinct_payloads (GP104 PRE_OS 79) and fw_program_census programs (GP104 PRE_OS 12) had no
  definition of either unit.
- D7: fw_program_census pages at a fixed 24 KiB whatever max_reply_bytes says; decode_failures was 0 while '??'
  opcode forms exist.
- D6/D10: the refusal's result_sha256 could not verify a repeat call (evidence_lookup index.lookup_seconds changes)
  and reply_bytes differed from the parts' result_bytes with no explanation.
"""
import json
import os
import sys
import tempfile
import unittest
from collections import Counter
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import mcp_server  # noqa: E402
import nvrs_diff  # noqa: E402
import reply  # noqa: E402

sys.modules.setdefault("mcp_server", mcp_server)

# review/r/050_nvrs_diff.json, chip=GP104: family_fields.GP104 and the (vbios-lab, nvdriver) pairs of its 133
# disagreement rows (r/task4_gp104_disagreements.tsv).
GP104_IMAGES = 138
GP104_AGREE = {"containers.ifr_base": 128, "devinit.scripts_rom_off": 138, "devinit.scripts_size": 138,
               "devinit.tables_rom_off": 138, "pmu.power_policies": 2, "pmu.power_sensors": 135,
               "pmu.pstates": 135, "voltage.device_count": 128, "voltage.device_types_prefix4": 138}
GP104_POLICY_PAIRS = [((7, 5), 70), ((6, 4), 31), ((8, 6), 14), ((5, 3), 10), ((4, 3), 8)]
GP104_NOT_COMPARED = {"containers.ifr_base": 10, "pmu.power_policies": 3, "pmu.power_sensors": 3, "pmu.pstates": 3,
                      "voltage.device_count": 10}
REVIEW_THERMAL_REASON = "vbios-lab found no thermal table offset"   # nvrs.run_command's result in 050


def gp104_rows():
    """Per-image comparison rows with the counts and values of the reviewer's GP104 reply."""
    images = [f"{i:012x}" for i in range(GP104_IMAGES)]
    rows = {sha: [] for sha in images}
    for field, n in GP104_AGREE.items():
        for sha in images[:n]:
            rows[sha].append({"family": "GP104", "image_sha12": sha, "field": field, "agree": True,
                              "vbioslab": 1, "nvdriver": 1})
    pairs = [p for p, n in GP104_POLICY_PAIRS for _ in range(n)]
    for sha, (lab, nv) in zip(images[2:], pairs):
        rows[sha].append({"family": "GP104", "image_sha12": sha, "field": "pmu.power_policies", "agree": False,
                          "vbioslab": lab, "nvdriver": nv})
    skipped = {sha: {} for sha in images}
    for field, n in GP104_NOT_COMPARED.items():
        for sha in images[-n:]:
            skipped[sha][field] = "no comparable value was emitted by one or both parsers for this image"
    return images, rows, skipped


def run_diff(images, rows, skipped, family="GP104"):
    records = [{"path": sha, "sha256": sha + "0" * 52, "inferred": {"family": family}} for sha in images]
    profiles = {sha: {"identity": {"sha256": sha + "0" * 52, "family_inferred": family}} for sha in images}
    with mock.patch.object(nvrs_diff, "_records", return_value=records), \
            mock.patch.object(nvrs_diff, "unique", side_effect=lambda r: r), \
            mock.patch.object(nvrs_diff.identity, "partition", side_effect=lambda r: (r, [])), \
            mock.patch("nvrs.build"), \
            mock.patch.object(nvrs_diff.vprofile, "build", side_effect=lambda path: profiles[path]), \
            mock.patch.object(nvrs_diff, "run_command", return_value={"nvdriver_commit": None, "result": {}}), \
            mock.patch.object(nvrs_diff, "_comparison_rows",
                              side_effect=lambda p, r, fam: (rows[p["identity"]["sha256"][:12]],
                                                             skipped[p["identity"]["sha256"][:12]])):
        return nvrs_diff.diff("index.json", family)


class NvrsDiffScopeTests(unittest.TestCase):
    """D3: out-of-scope comparisons are neither agreements nor disagreements, and say so in every total."""

    @classmethod
    def setUpClass(cls):
        cls.images, rows, skipped = gp104_rows()
        cls.out = run_diff(cls.images, rows, skipped)

    def test_gp104_has_no_disagreements_only_out_of_scope_rows(self):
        out = self.out
        self.assertEqual(out["disagreements"], [], "out-of-scope rows are not disagreements")
        self.assertEqual(out["families"]["GP104"]["disagree"], 0)
        self.assertEqual(out["families"]["GP104"]["out_of_scope"], 405)            # 3 pmu fields x 135 images
        self.assertEqual(out["families"]["GP104"]["out_of_scope_values_differ"], 133)
        self.assertEqual(out["families"]["GP104"]["agree"], 1080 - 272)            # the in-scope agreements
        self.assertEqual(out["totals"], dict(out["families"]["GP104"]))
        self.assertEqual(out["fields"]["pmu.power_policies"],
                         {"agree": 0, "disagree": 0, "out_of_scope": 135, "out_of_scope_values_differ": 133})
        self.assertEqual(out["family_fields"]["GP104"]["pmu.pstates"]["out_of_scope"], 135)
        self.assertEqual(out["tables"]["pmu"]["fields_compared"], 0)
        self.assertEqual(out["tables"]["pmu"]["out_of_scope_rows"], 405)
        self.assertEqual(out["tables"]["pmu"]["disagreements_by_class"], {})
        self.assertEqual(len(out["out_of_scope_differences"]), 133)
        for key in ("agree", "disagree", "out_of_scope", "out_of_scope_values_differ", "sum"):
            self.assertIn(key, out["count_legend"])

    def test_every_field_adds_up_to_the_images_selected(self):
        for field, counts in self.out["fields"].items():
            nc = self.out["not_compared"].get(field, {}).get("images", 0)
            self.assertEqual(counts["agree"] + counts["disagree"] + counts["out_of_scope"] + nc, GP104_IMAGES, field)

    def test_classification_follows_the_assessment_category(self):
        rows = self.out["disagreements"] + self.out["out_of_scope_differences"]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual("category (a)" in row["assessment"],
                             row["classification"] == nvrs_diff.OUT_OF_SCOPE_CLASS, row)
            self.assertNotEqual(row["classification"], "convention difference")
        self.assertEqual(Counter((r["vbioslab"], r["nvdriver"]) for r in self.out["out_of_scope_differences"]),
                         Counter(dict(GP104_POLICY_PAIRS)))

    def test_gv100_policy_mismatch_stays_a_disagreement(self):
        rows = {"a" * 12: [{"family": "GV100", "image_sha12": "a" * 12, "field": "pmu.power_policies",
                            "agree": False, "vbioslab": 7, "nvdriver": 6}]}
        out = run_diff(["a" * 12], rows, {"a" * 12: {}}, family="GV100")
        self.assertEqual(out["families"]["GV100"]["disagree"], 1)
        self.assertEqual(out["out_of_scope_differences"], [])
        self.assertEqual(out["disagreements"][0]["classification"], "nvdriver bug candidate")
        self.assertNotIn("category (a)", out["disagreements"][0]["assessment"])

    def test_cli_summary_counts_out_of_scope_apart(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(nvrs_diff, "diff", return_value=self.out), \
                mock.patch("builtins.print") as printed:
            nvrs_diff.main(["--chip", "GP104", "--out", tmp])
        summary = json.loads(printed.call_args[0][0])
        self.assertEqual((summary["disagreements"], summary["out_of_scope_differences"]), (0, 133))


class NvrsDiffThermalReasonTests(unittest.TestCase):
    """D11: one reason that says which side lacks what."""

    def test_missing_thermal_offset_reason_is_stated_once(self):
        with tempfile.NamedTemporaryFile(suffix=".rom") as rom:
            rom.write(b"\0" * 1024)
            rom.flush()
            profile = {"identity": {"sha256": "b" * 64, "path": rom.name, "size": 1024},
                       "containers": {"images": [], "prefix_bytes": 0}, "thermal": {"status": "absent"}}
            unavailable = {"status": "unavailable", "reason": "not part of this test"}
            rust = {c: {"result": dict(unavailable)} for c in ("rom", "devinit", "volt-devices", "pmu-groups")}
            rust["thermal-table"] = {"nvdriver_commit": None,
                                     "result": {"status": "unavailable", "reason": REVIEW_THERMAL_REASON}}
            with mock.patch.object(nvrs_diff.initscript, "load", return_value={}):
                _rows, skipped = nvrs_diff._comparison_rows(profile, rust, "GP104")
        for field in ("thermal.records", "thermal.version", "thermal.declared"):
            reason = skipped[field]
            self.assertEqual(reason.count("thermal table offset"), 1, reason)
            self.assertNotIn("nvdriver thermal-table unavailable", reason)
            self.assertIn("vbios-lab's thermal decode found no BIT P thermal table offset", reason)
            self.assertIn("was not run", reason)


def census_fixture():
    """A census with the reviewer's opcode-form shapes (060: '??  mov', '???', '?? ??  sbb b8') and decode_failures 0."""
    def prog(pid, forms):
        return {"program_id": pid, "family_id": "F0001", "engine": ["PMU"], "application": ["PRE_OS"],
                "chips": ["GP104"], "identity": {"code_size": 64}, "opcode_histogram": forms,
                "corpus_image_identities": [], "reachable_code": {"coverage": 0.1}}
    programs = [prog("1d53317f83fb", {"mov": 3, "??                 mov": 1}),
                prog("3d9fad7f5d82", {"???": 2, "add b32": 1}),
                prog("caa323770afe", {"?? ??           sbb b8": 1}),
                prog("df10267d6f18", {"mov": 1, "ret": 1})]
    return {"schema": 14, "algorithm": "falcon-program-census-14", "programs": programs, "program_count": 4,
            "decode_successes": 4, "decode_failures": [], "families": [{"family_id": "F0001",
            "members": [p["program_id"] for p in programs]}], "source_stats": {}}


class FirmwareUnitTests(unittest.TestCase):
    """D4 and D7: programs and payloads are defined in both replies; decode_failures says what it counts."""

    def setUp(self):
        import tools_program_census as tpc
        self.tpc = tpc
        for patcher in (mock.patch.object(tpc, "_check_vbios_index", return_value=None),
                        mock.patch.object(tpc, "_input_fingerprint", return_value=("fixture", 0.0)),
                        mock.patch.object(tpc.program_census, "build_census", side_effect=lambda **_: census_fixture())):
            patcher.start()
            self.addCleanup(patcher.stop)
        tpc._CENSUS_CACHE_KEY = None

    def test_overview_defines_programs_and_decode_failures(self):
        out = self.tpc.fw_program_census(sources=["stock"])
        self.assertEqual(out["totals"]["decode_failures"], 0)
        self.assertEqual(out["totals"]["programs_with_unknown_opcode_forms"], 3)
        defs = out["count_definitions"]
        self.assertIn("IMEM code alone", defs["programs"])
        self.assertIn("programs <= payloads", defs["programs"])
        self.assertIn("'??'", defs["decode_failures"])
        self.assertLess(len(json.dumps(self.tpc.census_overview(census_fixture()))), 4096)

    def test_programs_view_defines_both_units_and_its_fixed_page_budget(self):
        out = self.tpc.fw_program_census(view="programs", chip="GP104", engine="PMU", sources=["stock"])
        defs = out["count_definitions"]
        self.assertIn("payload_sha256", defs["payload"])
        self.assertIn("DMEM data", defs["payload"])
        self.assertIn("IMEM code bytes alone", defs["program"])
        self.assertIn("programs <= distinct_payloads", defs["relation"])
        self.assertIn("max_reply_bytes does not raise it", out["budget_note"])
        one = self.tpc.fw_program_census(view="program", program_id="1d53317f83fb", sources=["stock"])
        self.assertIn("program", one["count_definitions"])

    def test_catalogue_says_max_reply_bytes_does_not_raise_the_page(self):
        import tool_catalogue
        self.assertIn("max_reply_bytes does not raise", tool_catalogue.entry("fw_program_census")["params"]["limit"])

    def test_ucode_census_defines_payloads(self):
        import corpuslib
        import firmware
        import identity
        table = {"chip": "GP104", "status": "decoded",
                 "table": {"expansion_adjusted": False, "version": 1, "header_size": 6, "record_size": 6, "count": 1,
                           "descriptor_version": 1, "descriptor_size": 48},
                 "images": [{"descriptor_pointer": "0x100", "application_id": 1, "application": "PRE_OS",
                             "target_id": 1, "target": "PMU", "descriptor_version": 1, "descriptor_size": 48,
                             "payload_sha256": "ab" * 32}]}
        with mock.patch.object(mcp_server, "require_index", return_value="index.json"), \
                mock.patch.object(corpuslib, "_records", return_value=[{"path": "x.rom", "sha256": "c" * 64}]), \
                mock.patch.object(corpuslib, "unique", side_effect=lambda r: r), \
                mock.patch.object(identity, "partition", side_effect=lambda r: (r, [])), \
                mock.patch.object(firmware, "_falcon_table", return_value=table):
            out = firmware.census_ucodes()
        self.assertEqual(out["families_app_ids"][0]["distinct_payloads"], 1)
        defs = out["count_definitions"]
        self.assertIn("payload_sha256", defs["payload"])
        self.assertIn("IMEM code bytes alone", defs["program"])
        self.assertIn("programs <= distinct_payloads", defs["relation"])


class RefusalHashScopeTests(unittest.TestCase):
    """D6 and D10, with the evidence_lookup PMC_BOOT_0 shape: a volatile index.lookup_seconds field."""

    def test_refusal_names_what_is_hashed_and_what_each_byte_count_measures(self):
        fn, desc, props, req = mcp_server.TOOLS["evidence_lookup"]
        seconds = iter([3.349, 2.494])

        def lookup(**_kw):
            hits = [{"source": "github", "location": f"issue/{i}", "text": "PMC_BOOT_0 " + "x" * 300}
                    for i in range(260)]
            return {"query": "PMC_BOOT_0", "hits": hits, "index": {"lookup_seconds": next(seconds)}}

        with mock.patch.dict(mcp_server.TOOLS, {"evidence_lookup": (lookup, desc, props, req)}):
            res = mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                     "params": {"name": "evidence_lookup", "arguments": {"query": "PMC_BOOT_0"}}})
            err = json.loads(res["content"][0]["text"])["error"]
            self.assertEqual(err["type"], "reply_too_large")
            self.assertGreater(err["reply_bytes"], err["result_bytes"])
            self.assertIn("JSON-RPC response line", err["byte_counts"])
            self.assertIn("result_sha256 hashes", err["byte_counts"])
            self.assertIn("binds the reply_part route", err["hash_scope"])
            self.assertIn("lookup_seconds", err["hash_scope"])
            self.assertIn("only the reply_part route is bound to result_sha256", err["message"])
            part = mcp_server.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                      "params": {"name": "evidence_lookup",
                                                 "arguments": err["next_request"]["arguments"]}})
            meta = json.loads(part["content"][0]["text"])["reply_part"]
            self.assertEqual((meta["result_sha256"], meta["result_bytes"]), (err["result_sha256"], err["result_bytes"]))


if __name__ == "__main__":
    unittest.main()
