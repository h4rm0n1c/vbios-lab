import hashlib
import os
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
from vbioslab import ls_layout


def _real_stock():
    """The stock object and Unicorn Python are configured (the same check as tests/test_rec_retrieval.py)."""
    try:
        import stockhal
        paths = stockhal.configured()
        return all(paths.get(k) and os.path.exists(paths[k]) for k in ("stock_object", "unicorn_python"))
    except Exception:
        return False


def descriptor(version, imem, dmem, rows=()):
    rowbase = {"v1": 0x8c, "v2": 0x90, "legacy": 0x88}[version]
    b = bytearray(rowbase + 8 * len(rows) + 4)
    struct.pack_into("<4I", b, 0, 0x290, 0x48900, 4, 0x02498436)
    if version == "v2":
        struct.pack_into("<14I", b, 0x50, *([0] * 14))
        struct.pack_into("<II", b, 0x88, imem, dmem)
    elif version == "v1":
        struct.pack_into("<13I", b, 0x50, *([0] * 13))
        struct.pack_into("<II", b, 0x84, imem, dmem)
    else:
        struct.pack_into("<I", b, 0x84, imem)
    for i, row in enumerate(rows): struct.pack_into("<II", b, rowbase + 8*i, *row)
    return bytes(b)


class LSLayoutTests(unittest.TestCase):
    def test_v2_descriptor_fields_and_extended_rows(self):
        rows = [(0x3900 + i * 8, 8) for i in range(99)]
        rows[1] = (0x3a00, 0x80)
        b = descriptor("v2", 99, 23, rows)
        got = ls_layout.decode(b, "v2")
        self.assertEqual(got["fields"]["descriptor_size"], 0x290)
        self.assertEqual(got["fields"]["image_size"], 0x48900)
        self.assertEqual(got["fields"]["app_version"], 0x02498436)
        self.assertEqual((got["nb_imem_overlays"], got["nb_dmem_overlays"]), (99, 23))
        self.assertEqual(got["table_offset"], 0x90)
        self.assertEqual(got["imem_rows"][1], {"id": 1, "start": 0x3a00, "size": 0x80, "end": 0x3a80})

    def test_v1_and_legacy_split_descriptor_layouts(self):
        v1 = ls_layout.decode(descriptor("v1", 46, 14, [(0x100 + i * 8, 8) for i in range(46)]), "v1")
        legacy = ls_layout.decode(descriptor("legacy", 11, 0, [(0x200 + i * 8, 8) for i in range(11)]), "legacy")
        self.assertEqual((v1["nb_imem_overlays"], v1["nb_dmem_overlays"], v1["table_offset"]), (46, 14, 0x8c))
        self.assertIsNone(legacy["nb_dmem_overlays"])
        self.assertEqual(legacy["table_offset"], 0x88)

    @unittest.skipUnless(_real_stock(), "stock object and Unicorn Python are not configured")
    def test_held_out_stock_layout_records(self):
        # Uses the configured stock extractor and validates the recorded vectors, including GP104 -> GV100.
        gp = ls_layout.stock("GP104", "0x114f680")
        gv = ls_layout.stock("GV100", "0x114f6e0")
        gp_sec = ls_layout.stock("GP104", "0x1153b08")
        gv_sec = ls_layout.stock("GV100", "0x1153b50")
        self.assertEqual((gp["length"], gp["nb_imem_overlays"], gp["nb_dmem_overlays"]), (940, 99, 23))
        self.assertEqual((gv["length"], gv["nb_imem_overlays"], gv["nb_dmem_overlays"]), (900, 94, 25))
        self.assertEqual((gp_sec["version"], gp_sec["nb_imem_overlays"], gp_sec["nb_dmem_overlays"]), (1, 46, 14))
        self.assertEqual((gv_sec["version"], gv_sec["nb_imem_overlays"], gv_sec["nb_dmem_overlays"]), (1, 46, 11))
        self.assertEqual(gp["fields"]["app_resident_data_offset"], 0x31200)
        self.assertEqual(gv["fields"]["app_resident_data_offset"], 0x2bc00)
        self.assertEqual(gv["imem_rows"][0]["start"], 0x3600)
        self.assertEqual(gv["imem_rows"][-1]["end"], 0x2bb93)

    @unittest.skipUnless(_real_stock(), "stock object and Unicorn Python are not configured")
    def test_stock_overlay_matcher_and_both_negative_controls(self):
        gp = ls_layout.stock_fingerprints("GP104", "SEC2")
        gv = ls_layout.stock_fingerprints("GV100", "SEC2")
        result = ls_layout.compare(gp, gv, trials=1000)
        self.assertEqual((len(gp), len(gv), len(result["matches"])), (46, 46, 46))
        self.assertGreater(result["mean"], result["controls"]["shuffled"]["max"])
        self.assertGreater(result["mean"], result["controls"]["size_matched_random"]["max"])

    def test_overlay_controls_are_deterministic(self):
        rows = [{"size": 10, "ops": ["a", "b", "c"], "calls": [], "ports": [], "imm": []},
                {"size": 20, "ops": ["x", "y", "z"], "calls": [], "ports": [], "imm": []}]
        result = ls_layout.compare(rows, rows, trials=20)
        self.assertGreaterEqual(result["mean"], 0)
        self.assertEqual(result["controls"]["trials"], 20)
        self.assertEqual(result, ls_layout.compare(rows, rows, trials=20))

    def test_auto_selects_the_only_matching_layout(self):
        self.assertEqual(ls_layout.decode(descriptor("v1", 46, 14, [(0x100 + i * 8, 8) for i in range(46)]), "auto")["version"], 1)
        self.assertEqual(ls_layout.decode(descriptor("v2", 99, 23, [(0x3900 + i * 8, 8) for i in range(99)]), "auto")["version"], 2)
        # A high first row start makes the v1/v2 count readings implausible, leaving only legacy.
        self.assertEqual(ls_layout.decode(descriptor("legacy", 11, 0, [(0x2000 + i * 8, 8) for i in range(11)]), "auto")["version"], 0)

    def test_auto_refuses_ambiguous_record(self):
        # An all-zero 656-byte record satisfies legacy, v1 and v2 equally: never guess.
        with self.assertRaises(ValueError) as caught:
            ls_layout.decode(b"\0" * 656, "auto")
        message = str(caught.exception)
        self.assertIn("pass layout=", message)
        for candidate in ("legacy", "v1", "v2"):
            self.assertIn(candidate, message)

    def test_auto_refuses_when_no_layout_matches(self):
        with self.assertRaisesRegex(ValueError, "cannot choose a layout automatically"):
            ls_layout.decode(b"\xff" * 0x90, "auto")

    def test_explicit_layout_is_checked_against_structure(self):
        # The qualification oracle F6-wrong-layout-v1-as-v2: a v1-shaped record asked for as v2.
        v1 = descriptor("v1", 46, 14, [(0x100 + i * 8, 8) for i in range(46)])
        with self.assertRaisesRegex(ValueError, "not zero for v2"):
            ls_layout.decode(v1, "v2")
        with self.assertRaisesRegex(ValueError, "not zero for legacy"):
            ls_layout.decode(v1, "legacy")

    def test_layout_basis_says_what_was_verified(self):
        v1 = descriptor("v1", 46, 14, [(0x100 + i * 8, 8) for i in range(46)])
        self.assertTrue(ls_layout.decode(v1, "auto")["layout_basis"].startswith("auto: only v1"))
        self.assertIn("no other layout fits", ls_layout.decode(v1, "v1")["layout_basis"])
        ambiguous = ls_layout.decode(b"\0" * 656, "v1")
        self.assertIn("structure also fits", ambiguous["layout_basis"])
        self.assertIn("v2", ambiguous["layout_basis"])

    def test_real_split_descriptors_select_one_layout(self):
        root = Path("/home/harri/macbook-air-debian/wk/falcon9.out/fw-linux-firmware")
        files = sorted(root.glob("**/desc*.bin")) if root.is_dir() else []
        if not files:
            self.skipTest("linux-firmware split descriptors are not present")
        for path in files:
            data = path.read_bytes()
            got = ls_layout.decode(data, "auto", name=path.name)
            expected = "legacy" if len(data) == 652 else "v1"
            self.assertEqual({0: "legacy", 1: "v1", 2: "v2"}[got["version"]], expected, path)
            if len(data) == 656:
                with self.assertRaises(ValueError):
                    ls_layout.decode(data, "v2", name=path.name)

    def _real_split_files(self):
        root = Path("/home/harri/macbook-air-debian/wk/falcon9.out/fw-linux-firmware")
        files = sorted(root.glob("**/desc*.bin")) if root.is_dir() else []
        if not files:
            self.skipTest("linux-firmware split descriptors are not present")
        return files

    def test_known_split_descriptors_report_the_verified_loader(self):
        for path in self._real_split_files():
            data = path.read_bytes()
            known = ls_layout.known_provenance(hashlib.sha256(data).hexdigest())
            self.assertIsNotNone(known, path)
            got = ls_layout.decode(data, "auto", name=path.name)
            self.assertEqual({0: "legacy", 1: "v1", 2: "v2"}[got["version"]], known["layout"], path)
            self.assertTrue(got["layout_basis"].startswith("independently verified: "), path)
            self.assertIn(known["nouveau"], got["layout_basis"])
            agreed = ls_layout.decode(data, known["layout"], name=path.name)
            self.assertTrue(agreed["layout_basis"].startswith("independently verified: "), path)

    def test_forced_layout_contradicting_a_known_descriptor_is_refused(self):
        path = self._real_split_files()[0]
        data = path.read_bytes()
        known = ls_layout.known_provenance(hashlib.sha256(data).hexdigest())
        other = next(c for c in ("legacy", "v1", "v2") if c != known["layout"])
        with self.assertRaises(ValueError) as caught:
            ls_layout.decode(data, other)
        message = str(caught.exception)
        self.assertIn("independently verified", message)
        self.assertIn(known["nouveau"], message)

    def test_descriptor_not_in_the_table_keeps_its_structural_basis(self):
        v1 = descriptor("v1", 46, 14, [(0x100 + i * 8, 8) for i in range(46)])
        self.assertIsNone(ls_layout.known_provenance(hashlib.sha256(v1).hexdigest()))
        self.assertTrue(ls_layout.decode(v1, "auto")["layout_basis"].startswith("auto: only v1"))
        self.assertIn("no other layout fits", ls_layout.decode(v1, "v1")["layout_basis"])

    def test_known_descriptor_table_entries_are_complete(self):
        paths = []
        for digest, entry in ls_layout.KNOWN_SPLIT_DESCRIPTORS.items():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertIn(entry["layout"], ("legacy", "v1", "v2"))
            self.assertTrue(entry["paths"])
            self.assertTrue(all(p.startswith("nvidia/") and p.endswith(".bin") for p in entry["paths"]))
            self.assertIn("nvkm/", entry["nouveau"])
            paths.extend(entry["paths"])
        self.assertEqual(len(paths), len(set(paths)), "a linux-firmware path belongs to exactly one descriptor")

    @unittest.skipUnless(_real_stock(), "stock object and Unicorn Python are not configured")
    def test_stock_layout_basis_is_the_record_table(self):
        self.assertEqual(ls_layout.stock("GP104", "0x114f680")["layout_basis"], "stock record table")

    def test_fw_layout_tool_provenance(self):
        from vbioslab.tools_ls_layout import fw_layout
        with patch("vbioslab.tools_ls_layout.ls_layout.stock", return_value={"source": "stock-derived", "sha256": "a"*64,
                   "descriptor": "0x1", "imem_rows": [], "nb_imem_overlays": 0, "nb_dmem_overlays": 0}):
            result = fw_layout(chip="GP104", descriptor="0x1")
        self.assertEqual(result["evidence_status"], "decoded")
        self.assertEqual(result["provenance"]["descriptor_sha256"], "a"*64)

    def test_firmware_tools_fix_layout_hint_disassembly_and_pagination(self):
        import firmware
        from vbioslab import tools_firmware
        record = {"id": "1", "name": "plain record", "descriptor": "0x1", "decoded_size": 1,
                  "stored_size": 1, "sha256": "a"*64, "_data": b"x"}
        with patch.object(firmware, "_stock_records", return_value=[record]):
            info = tools_firmware.fw_info(source="stock", chip="GP104", image="0x1")
        self.assertIn("not fields", info["falcon_layout"])
        with patch.object(firmware, "_stock_records", return_value=[{"descriptor": "0x1", "name": "PMU LS layout", "_data": b"x"}]):
            with self.assertRaisesRegex(ValueError, "use fw_layout"):
                tools_firmware.fw_disasm(source="stock", chip="GP104", image="0x1")
        with patch.object(firmware, "_stock_records", return_value=[{"descriptor": "0x114f680", "name": "descriptor 0x114f680", "_data": b"x"}]):
            with self.assertRaisesRegex(ValueError, "use fw_layout"):
                tools_firmware.fw_disasm(source="stock", chip="GP104", image="0x114f680")
        rows = [{"index": i} for i in range(5)]
        with patch.object(firmware, "vbios_ucodes", return_value={"images": rows, "count": 5}):
            page = tools_firmware.fw_vbios_ucodes(image="rom", offset=2, limit=2)
        self.assertEqual([r["index"] for r in page["images"]], [2, 3])
        self.assertEqual(page["page"]["next_offset"], 4)


if __name__ == "__main__": unittest.main()
