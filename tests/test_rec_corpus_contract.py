"""0.9.1 recovery: the corpus query contract and index provenance (C6, C7, C10, F15, F18 and selector defects).

The fixture is real: seven corpus ROMs named by SHA-256 (Tesla P40, two GTX 750 = 10de:1381, a GTX 750 Ti, two
GTX 1050 Ti with an identity conflict, a GTX 1070), inventoried by this vbios-lab into a temporary index. Their
paths are those of the configured corpus; when the files are absent the class is skipped with the reason. The
evidence-lookup paging test uses verbatim lines of a research note.
"""
import hashlib, json, os, shutil, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import corpuslib, inventory  # noqa: E402
import mcp_server  # noqa: E402

FIXTURE = {  # sha256 -> path in the configured corpus
    "7071feb3ffb6d3a9274184b1c1f3a65c580666ee8d1bfb5764bd91bd12a18c23":
        "~/nvidia-vbios-acquired-20261214/modbios/roms/dell-tesla-p40-23552-1737768504.rom",
    "05d7ca74c0a5f24b8dd5cbb2c335fb4ff877ccdcc5d6b4bd09c8b1817b260771":
        "~/nvidia-vbios-acquired-20261212/modbios/roms/asus-gtx-750-1024-1737771870.rom",
    "1af735ca44bbc52f48cf0fa0acc58817a31e85993b13461ca7fb413d21c5fe02":
        "~/nvidia-vbios-acquired-20261212/modbios/roms/palit-gtx-750-1024-1737771844.rom",
    "06c4b113d24a86ae211dae57d2e0d91b557a8145d281da612547c4f98d0253d9":
        "~/nvidia-vbios-acquired-20261212/modbios/roms/gigabyte-gtx-750-ti-2048-1737771557.rom",
    "16a346c9a5acf7f5879586a9fede61b955c4f347d1221fc70e91ac0991a92aa9":
        "~/nvidia-vbios-acquired-20261214/modbios/roms/nvidia-gtx-1050-ti-4096-1737770519.rom",
    "2d175b31993b97e3077aaf817e4ed74f8dd87f9dcc10fbbafaee04648869be16":
        "~/nvidia-vbios-acquired-20261214/modbios/roms/nvidia-gtx-1050-ti-4096-1737770284.rom",
    "00cc71a32fc36e7bc777bb1f36f2ab37a8b804da9aa37d4bd69fa4bac671f728":
        "~/nvidia-vbios-acquired-20261214/modbios/roms/gainward-gtx-1070-8192-1737770969.rom",
}
P40 = "7071feb3ffb6d3a9"
# The stamp of the configured corpus index found on 2026-12-20 (built by 0.7.0 and served by 0.9.x).
OLD_STAMP = "vbios-lab 0.7.0"
ALLOW = "VBIOSLAB_ALLOW_INDEX_MISMATCH"


def _fixture_paths():
    paths, missing = [], []
    for sha, p in FIXTURE.items():
        p = os.path.expanduser(p)
        try:
            with open(p, "rb") as f:
                ok = hashlib.sha256(f.read()).hexdigest() == sha
        except OSError:
            ok = False
        (paths if ok else missing).append(p)
    return paths, missing


class RealCorpusContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths, missing = _fixture_paths()
        if missing:
            raise unittest.SkipTest("real corpus ROMs not present or changed: " + ", ".join(missing))
        cls.tmp = tempfile.TemporaryDirectory()
        recs, _ = inventory.build(paths)
        cls.index = os.path.join(cls.tmp.name, "index.json")
        with open(cls.index, "w") as f:
            json.dump({"schema": inventory.SCHEMA, "tool": inventory.TOOL, "layers": {}, "records": recs}, f)
        # A copy of the same records under the stamp of an older vbios-lab (what the configured index carries).
        cls.stale = os.path.join(cls.tmp.name, "stale.json")
        with open(cls.stale, "w") as f:
            json.dump({"schema": inventory.SCHEMA, "tool": OLD_STAMP, "layers": {}, "records": recs}, f)
        cls.saved = mcp_server.INDEX
        mcp_server.INDEX = cls.index
        cls.recs = recs

    @classmethod
    def tearDownClass(cls):
        mcp_server.INDEX = cls.saved
        getattr(corpuslib, "_index_cache", {}).clear()
        cls.tmp.cleanup()

    # ---- C6: names and values are checked; a zero is never silent
    def test_unknown_has_section_is_an_error_that_names_the_index_name(self):
        with self.assertRaisesRegex(ValueError, r"memory_tables \(the profile's memory_tables is memory here\).*Valid names:.*power_topology"):
            mcp_server.t_census(where=["has:memory_tables"])
        with self.assertRaisesRegex(ValueError, "unknown section name.*pll_inf.*close: pll_info"):
            mcp_server.t_select(["version:pll_inf=1"])
        self.assertEqual(mcp_server.t_census(where=["has:memory"])["matched"], 5)  # the 2 identity conflicts excluded

    def test_device_ids_are_normalised_or_refused(self):
        for form in ("10de:1381", "0x1381", "1381", "10DE:1381"):
            self.assertEqual(mcp_server.t_select(["device=" + form])["count"], 2, form)
            self.assertEqual(mcp_server.t_find(device=form)["count"], 2, form)
        self.assertEqual(mcp_server.t_census(where=["device in 0x1381,0x1380"])["matched"], 3)
        with self.assertRaisesRegex(ValueError, "not a PCI device id"):
            mcp_server.t_find(device="13")  # was a substring match on every 10de:13xx (and 10de itself)
        with self.assertRaisesRegex(ValueError, "vendor"):
            mcp_server.t_select(["subsystem=0x854b"])

    def test_a_value_that_matches_nothing_lists_the_values_that_exist(self):
        out = mcp_server.t_census(where=["generation=Maxwell"])
        self.assertEqual(out["matched"], 0)
        self.assertEqual(out["evidence_status"], "not_found")
        (u,) = out["unmatched_conditions"]
        self.assertEqual(u["condition"], "generation=Maxwell")
        self.assertEqual({v["value"]: v["images"] for v in u["existing_values"]}, {"Pascal": 4, "Maxwell1": 3})
        found = mcp_server.t_find(chip="GM108")
        self.assertEqual(found["count"], 0)
        self.assertIn("GM107", [v["value"] for v in found["unmatched_conditions"][0]["existing_values"]])

    def test_an_unknown_field_is_an_error_in_select_too(self):
        with self.assertRaisesRegex(ValueError, "unknown field name.*pll_memory_limit "):
            mcp_server.t_select(["pll_memory_limit=1"])

    # ---- C7: the index stamp is checked and every corpus reply says what it was computed from
    def test_every_corpus_reply_carries_index_provenance(self):
        import tools_firmware
        replies = {"find": mcp_server.t_find(limit=0), "census": mcp_server.t_census(),
                   "select": mcp_server.t_select(["chip=GM107"], limit=0), "coverage": mcp_server.t_coverage(),
                   "ucodes": tools_firmware.fw_vbios_ucodes(census=True)}
        for name, r in replies.items():
            prov = r["index"]
            self.assertEqual(prov["path"], os.path.abspath(self.index), name)
            self.assertEqual((prov["tool"], prov["server_tool"], prov["version_match"]), (inventory.TOOL, inventory.TOOL, True), name)
            self.assertEqual((prov["records"], prov["distinct_nvidia_images"]), (7, 7), name)
            self.assertTrue(prov["built"], name)
            self.assertEqual(sum(x["records"] for x in prov["roots"]), 7, name)
        self.assertEqual({x["root"] for x in replies["census"]["index"]["roots"]},
                         {os.path.expanduser("~/nvidia-vbios-acquired-20261212"), os.path.expanduser("~/nvidia-vbios-acquired-20261214")})

    def test_an_index_from_another_version_is_refused_or_used_knowingly(self):
        import tools_firmware
        with mock.patch.object(mcp_server, "INDEX", self.stale), mock.patch.dict(os.environ, {ALLOW: ""}):
            for call in (lambda: mcp_server.t_find(), lambda: mcp_server.t_census(), lambda: mcp_server.t_select(["chip=GM107"]),
                         lambda: mcp_server.t_coverage(), lambda: tools_firmware.fw_vbios_ucodes(census=True)):
                with self.assertRaisesRegex(ValueError, "written by 'vbios-lab 0.7.0'.*Rebuild"):
                    call()
        with mock.patch.object(mcp_server, "INDEX", self.stale), mock.patch.dict(os.environ, {ALLOW: "1"}):
            out = mcp_server.t_census(where=["chip=GM107"])
        self.assertEqual(out["matched"], 3)
        self.assertFalse(out["index"]["version_match"])
        self.assertIn("used because VBIOSLAB_ALLOW_INDEX_MISMATCH=1", out["index"]["warning"])

    def test_a_wrong_schema_is_an_error_not_an_exit(self):
        bad = os.path.join(self.tmp.name, "bad.json")
        with open(bad, "w") as f:
            json.dump({"schema": "vbios-lab/inventory/1", "records": []}, f)
        with mock.patch.object(mcp_server, "INDEX", bad):
            with self.assertRaisesRegex(ValueError, "not a vbios-lab/inventory/2 file"):
                mcp_server.t_census()

    # ---- C10 / F15: unknown section and cite names are errors; every decoded table is a profile section
    def test_profile_unknown_section_is_an_error_listing_valid_names(self):
        with self.assertRaisesRegex(ValueError, r"unknown profile section\(s\): power_policy\. Valid names:.*\bpower\b"):
            mcp_server.t_profile(P40, sections=["power_topology", "power_policy", "power"])
        with self.assertRaisesRegex(ValueError, "memory_selected \\(needs `strap` or `row`\\)"):
            mcp_server.t_profile(P40, sections=["memory_selected"])

    def test_profile_exposes_every_decoded_table(self):
        out = mcp_server.t_profile(P40, sections=["power_topology", "voltage_policy", "power_leakage", "init_scripts"])
        self.assertEqual((out["power_topology"]["status"], out["power_topology"]["version"]), ("decoded", 0x20))
        for k in ("voltage_policy", "power_leakage", "init_scripts"):
            self.assertEqual(out[k]["status"], "decoded", k)
        self.assertEqual(out["image_ref"]["resolved_via"], "corpus index")
        listed = mcp_server.t_profile(P40)["sections"]
        p40 = next(r for r in self.recs if r["sha256"].startswith(P40))
        import profile as vprofile
        for k in p40["decoded"]:
            self.assertTrue(k in listed or k in getattr(vprofile, "SHOWN_AS", {}), k)

    def test_cite_unknown_key_is_an_error_listing_valid_keys(self):
        with self.assertRaisesRegex(ValueError, "unknown evidence key.*expansoin.*close: expansion.*Valid keys:"):
            mcp_server.t_cite(["expansion", "expansoin"])
        self.assertEqual(mcp_server.t_cite(["expansion"])["expansion"]["status"], "merged")

    # ---- F18: census and select give the same identity-conflict account
    def test_census_and_select_report_both_counts_for_the_same_conditions(self):
        census = mcp_server.t_census(where=["generation=Pascal"])
        select = mcp_server.t_select(["generation=Pascal"])
        self.assertEqual((census["matched"], select["count"]), (2, 4))
        for r in (census, select):
            b = r["identity_conflicts"]
            self.assertEqual((b["count_with_conflicts"], b["count_without_conflicts"], b["conflicts_matching"]), (4, 2, 2))
        self.assertIn("excluded", census["identity_conflicts"]["policy"])
        self.assertIn("included", select["identity_conflicts"]["policy"])

    # ---- selectors honoured or refused
    def test_find_limit_zero_returns_counts_only(self):
        out = mcp_server.t_find(limit=0)
        self.assertEqual((out["count"], out["returned"], out["images"]), (7, 0, []))
        with self.assertRaisesRegex(ValueError, "limit must be >= 0"):
            mcp_server.t_find(limit=-1)

    def test_ucodes_refuses_image_with_census(self):
        import tools_firmware
        with self.assertRaisesRegex(ValueError, "not both"):
            tools_firmware.fw_vbios_ucodes(image=P40, census=True)

    def test_read_says_when_the_length_was_limited(self):
        out = mcp_server.t_read(P40, 0, 1000, "image")
        self.assertEqual((out["length"], out["requested_length"]), (256, 1000))
        self.assertIn("1..256", out["note"])


class EvidenceLookupPaging(unittest.TestCase):
    """250 research lines (verbatim lines of a research note about 0x2240c) exceed the 200-hit cap."""
    LINES = ["`0x2240c` bit 1 is clear (`:1256-1259`), image-field decode (`:1264-1298`), VGA/display fuse check",
             "run_pre_init        (level>=3)  cold POST if 0x2240c bit1 clear",
             "`0xd604` latch, and the final `0x2240c = 2`. Conditions and INIT_NOT/RESUME gating select the same branches as stock."]

    def setUp(self):
        import evidence_index as ei
        self.ei = ei
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        os.mkdir(os.path.join(root, "research"))
        with open(os.path.join(root, "research", "note.md"), "w") as f:
            f.write("\n".join(self.LINES[i % 3] for i in range(250)) + "\n")
        self.patches = [mock.patch.object(ei, "LOCAL_ROOT", __import__("pathlib").Path(root)),
                        mock.patch.object(ei, "_nvdriver", return_value=None),
                        mock.patch.object(ei, "_research_dirs", return_value=[os.path.join(root, "research")]),
                        mock.patch.object(ei, "CFG", {}),
                        mock.patch.object(ei, "_index_cache_root", return_value=__import__("pathlib").Path(root) / "cache")]
        for p in self.patches:
            p.start()
        ei._INDEX_CACHE = ei._GH_DATA = ei._CONTEXT_CACHE = None

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.ei._INDEX_CACHE = self.ei._GH_DATA = self.ei._CONTEXT_CACHE = None
        self.tmp.cleanup()

    def test_cap_is_disclosed_and_every_hit_can_be_paged(self):
        import tools_evidence
        with mock.patch.dict(os.environ, {"VBIOSLAB_GITHUB_REPO": ""}):
            with self.assertRaisesRegex(ValueError, "limit must be 1..200.*offset"):
                tools_evidence.t_evidence_lookup("0x2240c", limit=500)
            first = tools_evidence.t_evidence_lookup("0x2240c", limit=200)
            rest = tools_evidence.t_evidence_lookup("0x2240c", limit=200, offset=first["sources"]["research"]["next_offset"])
        r1, r2 = first["sources"]["research"], rest["sources"]["research"]
        self.assertEqual((r1["count"], r1["returned"], r1["next_offset"], r1["truncated"]), (250, 200, 200, True))
        self.assertEqual((r2["returned"], r2["offset"], r2["next_offset"], r2["truncated"]), (50, 200, None, False))
        self.assertEqual((first["paging"]["limit"], first["paging"]["max_limit"]), (200, 200))
        locations = [h["location"] for h in r1["hits"] + r2["hits"]]
        self.assertEqual(len(set(locations)), 250)


if __name__ == "__main__":
    unittest.main()
