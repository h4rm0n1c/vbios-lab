"""Identity-conflict checks use synthetic inventory records only.

The rule flags two evidenced contradictions and nothing else. These tests pin both, and pin that images of the
same outer shape whose structures fit their claim are not flagged."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import identity
import coverage
import population
import profile as vprofile
import provenance


def record(generation="Pascal", pstate=0x40, file_kind="image-at-0", length=0xf000,
           p_version=2, p_size=0x30, bios_version="70.07.33.00.00", code_type=0,
           pstate_status="decoded", rel=0, checksum_valid=True, pstate_table=True, decoded_version=None,
           family="GP107"):
    return {
        "inferred": {"generation": generation, "family": family},
        "file_kind": file_kind,
        "images": [{"rel": rel, "length": length, "code_type": code_type, "complete": True}],
        "bit": {"checksum_valid": checksum_valid,
                "tokens": [{"id": "P", "version": p_version, "size": p_size}]},
        "decoded": {"pstate": {"version": pstate if decoded_version is None else decoded_version,
                               "status": pstate_status}},
        "observed": {"version_string": bios_version, "P": {"tables": {"0x00": {"version": pstate}}}
                     if pstate_table else {"tables": {}}},
    }


def kepler_anomaly(**kw):
    args = dict(generation="Kepler", pstate=0x35, p_version=1, p_size=0x19, pstate_status="unsupported",
                bios_version="62.92.84.00.06", family="GK110")
    args.update(kw)
    return record(**args)


class PascalCase(unittest.TestCase):
    def test_older_layout_under_a_pascal_id_is_flagged_with_claim_and_structure(self):
        image = record(); image.update(nvidia=True, sha256="a")
        c = identity.conflict(image)
        self.assertEqual(c["status"], "conflict")
        self.assertEqual((c["claimed_family"], c["claimed_generation"], c["structural_generation"]),
                         ("GP107", "Pascal", "pre-Pascal"))
        self.assertEqual(c["structure_signature"], {"pstate_header_version": 0x40, "bit_p_version": 2, "bit_p_size": 0x30})
        self.assertEqual(coverage.select_records([image])[1:], (1, 0))
        self.assertEqual(population.select_records([image])[1:], (1, 0))
        self.assertEqual(coverage.select_records([image], True)[1:], (0, 1))
        self.assertEqual(population.select_records([image], True)[1:], (0, 1))

    def test_both_evidenced_sizes_are_flagged(self):
        for size in (0x30, 0x44):
            self.assertEqual(identity.conflict(record(p_size=size))["status"], "conflict", hex(size))

    def test_genuine_pascal_shapes_of_the_same_outer_shape_are_not_flagged(self):
        # The 19 corpus images of this outer shape that fit a Pascal claim: P-state 0x50, BIT P v2 size 0x9c or 0xc4.
        for size in (0x9c, 0xc4):
            self.assertIsNone(identity.conflict(record(pstate=0x50, p_size=size)), hex(size))
        self.assertIsNone(identity.conflict(record(pstate=0x50, bios_version="70.01.01.00.01")))


class KeplerCase(unittest.TestCase):
    def test_the_one_evidenced_kepler_contradiction_is_flagged_as_a_kepler_claim(self):
        c = identity.conflict(kepler_anomaly())
        self.assertEqual((c["claimed_generation"], c["claimed_family"], c["structural_generation"]),
                         ("Kepler", "GK110", "pre-Kepler"))

    def test_genuine_kepler_shapes_are_not_flagged(self):
        for size in (0x44, 0x48, 0x50, 0x54, 0x58, 0x64, 0x68):
            self.assertIsNone(identity.conflict(record(generation="Kepler", pstate=0x40, p_size=size)), hex(size))

    def test_pstate_0x35_needs_the_undecoded_status_and_the_v1_token(self):
        self.assertIsNone(identity.conflict(kepler_anomaly(pstate_status="decoded")))
        self.assertIsNone(identity.conflict(kepler_anomaly(p_version=2)))
        self.assertIsNone(identity.conflict(kepler_anomaly(p_size=0x30)))


class NothingElseIsFlagged(unittest.TestCase):
    def test_other_generations_and_layouts_are_not_examined(self):
        # No rule exists for these; absence of a flag says nothing about them.
        for generation in ("Maxwell1", "Maxwell2", "Fermi", "Tesla", "Volta", "Curie", None):
            self.assertIsNone(identity.conflict(record(generation=generation)), generation)
        self.assertIsNone(identity.conflict(record(generation="Kepler", p_size=0x30)))
        self.assertIsNone(identity.conflict(record(p_size=0x68)))
        self.assertIsNone(identity.conflict({"inferred": {"generation": "Pascal"}}))

    def test_each_marker_of_the_rule_is_needed(self):
        for changes in (
            {"pstate_status": "unsupported"}, {"pstate_status": "truncated"}, {"pstate_status": "refused"},
            {"decoded_version": 0x50},                      # decoded and observed P-state versions disagree
            {"code_type": 3}, {"rel": 512}, {"length": 0x10000},
            {"p_version": 1}, {"p_size": 0x70}, {"pstate": 0x50},
            {"file_kind": "raw-ifr"}, {"checksum_valid": False}, {"pstate_table": False},
        ):
            with self.subTest(changes=changes):
                self.assertIsNone(identity.conflict(record(**changes)))

    def test_there_is_no_threshold_or_profile_table(self):
        for name in ("CLAIM_PROFILES", "OLDER_LAYOUTS", "MIN_PROFILE_IMAGES", "RANK"):
            self.assertFalse(hasattr(identity, name), name)
        self.assertEqual(sorted(identity.CASES), ["Kepler", "Pascal"])


class Surfaces(unittest.TestCase):
    def test_profile_text_names_the_claimed_generation(self):
        for rec, family, generation in ((record(), "GP107", "Pascal"), (kepler_anomaly(), "GK110", "Kepler")):
            line = [l for l in _profile_lines(rec) if "CONFLICT" in l]
            self.assertEqual(len(line), 1)
            self.assertIn(f"claims {family} / {generation}", line[0])
            for other in {"Pascal", "Kepler"} - {generation}:
                self.assertNotIn(other, line[0])

    def test_a_stale_stored_field_does_not_override_the_current_rule(self):
        import views
        genuine = record(pstate=0x50, p_size=0x9c)
        genuine["identity_conflict"] = {"status": "conflict", "claimed_generation": "Pascal", "claimed_family": "GP107",
                                        "structural_generation": "pre-Pascal (Fermi-era legacy BIOS)", "evidence": []}
        self.assertIsNone(identity.conflict(genuine))
        self.assertFalse(views.summary(genuine)["identity_conflict"])

    def test_provenance_reports_a_nonzero_conflict_category(self):
        image = record(); image.update(nvidia=True, sha256="ab" * 32, path="x.rom")
        out = provenance.check([image], [])
        self.assertEqual(len(out["identity-conflict"]), 1)
        self.assertIn("claimed Pascal/GP107", out["identity-conflict"][0])


class DuplicatePaths(unittest.TestCase):
    def test_a_conflicting_file_with_two_paths_counts_once(self):
        a = record(); a.update(nvidia=True, sha256="ef" * 32, path="one.rom")
        b = dict(a, path="two.rom")
        self.assertEqual(coverage.select_records([a, b])[1:], (1, 0))
        self.assertEqual(coverage.select_records([a, b], True)[1:], (0, 1))


class AggregateOptIn(unittest.TestCase):
    """The aggregate surfaces that exclude flagged images by default report the count and take the opt-in."""

    def flagged(self):
        image = record(); image.update(nvidia=True, sha256="cd" * 32, path="flagged.rom")
        return image

    def test_nvrs_diff_excludes_by_default_and_includes_on_request(self):
        import nvrs_diff
        from unittest import mock
        import nvrs
        # The bridge build is checked once before any image is compared (an unbuildable bridge is an error, not a
        # success with per-image failures); this test is about identity accounting, so the build is stubbed.
        with mock.patch.object(nvrs_diff, "_records", return_value=[self.flagged()]), \
             mock.patch.object(nvrs, "build", return_value=("bin", "rev", "src", False)):
            default = nvrs_diff.diff("index.json")
            included = nvrs_diff.diff("index.json", include_identity_conflicts=True)
        self.assertEqual((default["identity_conflicts_excluded"], default["identity_conflicts_included"],
                          default["compared_images"]), (1, 0, 0))
        self.assertIn("--include-identity-conflicts", default["identity_conflict_guidance"])
        self.assertEqual((included["identity_conflicts_excluded"], included["identity_conflicts_included"]), (0, 1))

    def test_firmware_census_excludes_by_default_and_includes_on_request(self):
        import firmware
        import mcp_server
        from unittest import mock
        seen = []
        def table(path, rust_devinit=False):
            seen.append(path)
            return {"status": "no_bit_header"}
        with mock.patch("corpuslib._records", return_value=[self.flagged()]), \
             mock.patch.object(mcp_server, "require_index", return_value="index.json"), \
             mock.patch.object(firmware, "_falcon_table", side_effect=table):
            default = firmware.census_ucodes()
            self.assertEqual(seen, [])
            included = firmware.census_ucodes(include_identity_conflicts=True)
        self.assertEqual(seen, ["flagged.rom"])
        self.assertEqual(default["bit_status_counts"]["no_bit_header"], 0)
        self.assertEqual(included["bit_status_counts"]["no_bit_header"], 1)


def _profile_lines(rec):
    return vprofile.conflict_lines({"identity_conflict": identity.conflict(rec)})


if __name__ == "__main__":
    unittest.main()
