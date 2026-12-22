"""fw_index / fw_xref / fw_disasm address spaces: payload offsets and Falcon IMEM addresses.

The synthetic image needs no local source. It models an LS image: a bootloader below app_start_offset 0x100 loaded
at IMEM 0x5e00, then the application at IMEM 0. The stock checks run where the stock object is configured;
tools/qualify/fw_address.py recomputes every start on all four stock LS images.
"""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402
import registers  # noqa: E402
import tools_firmware  # noqa: E402

LISTING = """
00000000: 7e 10 5e 00           lcall 0x5e10
00000010: f8 00                 ret
00000100: 7e 20 00 00        C  lcall 0x20
00000104: f8 00                 ret
00000110: 89 18 13 00           mov $r9 0x1318
00000114: bf 99                 ld b32 $r9 D[$r9]
00000120: 89 98 13 00           mov $r9 0x1398
00000124: bf 99                 ld b32 $r10 D[$r9]
00000126: 89 20 00 00           mov $r9 0x20
0000012a: f4 0e 06              bra 0x130
00000130: 3e 30 00 00           lbra 0x30
00000134: 7e 41 00 00           lcall 0x41
00000138: f8 00                 ret
"""


def layout_record(image_size):
    """A minimal nvfw_ls_desc_v2 with no overlays, for an image of image_size bytes."""
    record = bytearray(0x290)
    # secure, bootloader start/size/imem/entry, app start/size/imem offset/imem entry
    struct.pack_into("<9I", record, 0x50, 0, 0, 0xff, 0x5e00, 0x5e00, 0x100, image_size - 0x100, 0, 0)
    return bytes(record)


def stock_rows(descriptor="0x114f698"):
    image = bytearray(0x200)
    struct.pack_into("<I", image, 0x180, 0x20)    # the IMEM address of the function at payload 0x120
    struct.pack_into("<I", image, 0x184, 0x120)   # its payload offset: not a function pointer
    common = {"chip": "GP104", "evidence": "synthetic"}
    return [{**common, "id": "image", "name": "PMU LS image", "descriptor": descriptor, "sha256": "ab" * 32,
             "_data": bytes(image)},
            {**common, "id": "layout", "name": "layout", "descriptor": "0x114f680", "sha256": "cd" * 32,
             "_data": layout_record(len(image))}]


class SyntheticAddressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rows = stock_rows()
        for patcher in (patch.object(firmware, "_stock_records", lambda chip: self.rows),
                        patch.object(firmware, "_envydis", lambda *a: LISTING),
                        patch.object(firmware.tempfile, "gettempdir", lambda: self.tmp.name)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def index(self):
        return tools_firmware.fw_index("GP104", "image")

    def test_starts_and_containing_functions_are_payload_offsets(self):
        index = self.index()
        # 0x10: bootloader's own call; 0x120: lcall 0x20; 0x141: a call target with no row in the listing.
        self.assertEqual(index["functions"], ["0x0", "0x10", "0x100", "0x120", "0x141"])
        self.assertEqual(index["starts_not_decoded"], ["0x141"])
        self.assertEqual([(a["pc"], a["function"]) for a in index["dmem_accesses"]],
                         [(0x114, 0x100), (0x124, 0x120)])

    def test_absolute_targets_are_converted_and_relative_ones_are_not(self):
        targets = {e["pc"]: e["target"] for e in self.index()["edges"]}
        self.assertEqual(targets, {0: 0x10, 0x100: 0x120, 0x12a: 0x130, 0x130: 0x130, 0x134: 0x141})

    def test_the_absolute_bra_encoding_is_converted(self):
        # Same text, same target 0x20: only the bytes tell the absolute form (f4 20) from a pc-relative one (f4 0e).
        # envydis adds a remark for the bits that it does not know, after the target.
        for code, text, target in (("f4 20 20", "bra 0x20", 0x120), ("f5 20 20 00", "bra 0x20", 0x120),
                                   ("f4 e0 20", "bra 0x20 [unknown: 00 c0 00]", 0x120), ("f4 0e 20", "bra 0x20", 0x20)):
            with self.subTest(code=code):
                listing = f"00000110: {code}              {text}\n"
                with patch.object(firmware, "_envydis", lambda *a: listing):
                    space = firmware._ls_address_space(self.rows[0], self.rows)
                    edges = firmware._falcon_index_data(bytes(0x200), "", space=space)["edges"]
                self.assertEqual([e["target"] for e in edges], [target])

    def test_riscv_and_metadata_records_are_refused(self):
        self.rows[0]["isa"] = "riscv"
        with self.assertRaisesRegex(ValueError, "RISC-V"):
            self.index()
        with self.assertRaisesRegex(ValueError, "not identified as a code image"):
            tools_firmware.fw_index("GP104", "layout")

    def test_data_words_are_imem_function_pointers(self):
        self.assertEqual(self.index()["pointer_words"], [{"offset": 0x180, "value": 0x20, "target": 0x120}])

    def test_xref_takes_either_space_and_replies_with_both(self):
        by_payload = tools_firmware.fw_xref("GP104", "image", address="0x120")
        by_imem = tools_firmware.fw_xref("GP104", "image", address="0x20", space="imem")
        for reply in (by_payload, by_imem):
            self.assertEqual(reply["code_address"], {"payload": "0x120", "imem": "0x20"})
            self.assertEqual(reply["references_to"], [{"pc": 0x100, "target": 0x120, "kind": "call",
                                                       "pc_imem": 0, "target_imem": 0x20}])
            self.assertEqual([x["offset"] for x in reply["data_words"]], [0x180])
        self.assertEqual([x["pc_imem"] for x in by_payload["constants_loaded_as_imem"]], [0x26])
        self.assertEqual([x["pc"] for x in by_imem["constants_loaded"]], [0x126])
        boot = tools_firmware.fw_xref("GP104", "image", address="0x10")
        self.assertEqual(boot["code_address"], {"payload": "0x10", "imem": "0x5e10"})
        access = tools_firmware.fw_xref("GP104", "image", start="0x1398", end="0x139c")["accesses"][0]
        self.assertEqual((access["pc_imem"], access["function_imem"]), (0x24, 0x20))

    def test_an_imem_address_of_both_areas_reports_the_bootloader_reading(self):
        # An application that reaches past the bootloader's IMEM 0x5e00-0x5eff, as in the stock images.
        self.rows[0]["_data"] = bytes(0x6200)
        self.rows[1]["_data"] = layout_record(0x6200)
        other = {"payload": "0x10", "area": "bootloader"}
        reply = tools_firmware.fw_xref("GP104", "image", address="0x5e10", space="imem")["code_address"]
        self.assertEqual((reply["payload"], reply["imem"]), ("0x5f10", "0x5e10"))
        self.assertLessEqual(other.items(), reply["other_reading"].items())
        reply = tools_firmware.fw_disasm("stock", "image", "GP104", 0x5e10, 16, space="imem")
        self.assertEqual(reply["offset"], "0x5f10")
        self.assertLessEqual(other.items(), reply["other_reading"].items())
        reply = tools_firmware.fw_xref("GP104", "image", address="0x20", space="imem")
        self.assertNotIn("other_reading", reply["code_address"])

    def test_a_bootloader_address_beyond_the_application_is_the_bootloaders(self):
        reply = tools_firmware.fw_xref("GP104", "image", address="0x5e10", space="imem")
        self.assertEqual(reply["code_address"], {"payload": "0x10", "imem": "0x5e10"})
        self.assertEqual([x["pc"] for x in reply["references_to"]], [0])

    def test_an_address_outside_the_image_gets_no_code_address(self):
        reply = tools_firmware.fw_xref("GP104", "image", address="0x1398")  # a DMEM address is still answered
        self.assertEqual((reply["code_address"]["payload"], reply["code_address"]["imem"]), (None, None))
        self.assertEqual([x["pc"] for x in reply["accesses"]], [0x124])
        for address in ("0x100", "0x999999"):  # the application's IMEM ends at 0x100
            with self.assertRaisesRegex(ValueError, "outside this image"):
                tools_firmware.fw_xref("GP104", "image", address=address, space="imem")

    def test_space_is_refused_for_a_dmem_range(self):
        with self.assertRaisesRegex(ValueError, "address only"):
            tools_firmware.fw_xref("GP104", "image", start=0, end=4, space="imem")

    def test_a_changed_layout_is_not_answered_from_the_cache(self):
        self.assertNotIn("0x140", self.index()["functions"])
        record = bytearray(self.rows[1]["_data"])
        struct.pack_into("<I", record, 0x50 + 8 * 4, 0x40)
        self.rows[1]["_data"] = bytes(record)
        self.assertIn("0x140", self.index()["functions"])

    def test_an_application_not_loaded_at_imem_0_is_refused(self):
        record = bytearray(self.rows[1]["_data"])
        struct.pack_into("<I", record, 0x50 + 7 * 4, 0x100)
        self.rows[1]["_data"] = bytes(record)
        with self.assertRaisesRegex(RuntimeError, "checked only for 0"):
            self.index()

    def test_unknown_load_address_keeps_operands_and_says_so(self):
        self.rows = stock_rows(descriptor="0x1234")
        index = self.index()
        self.assertEqual(index["address_space"]["status"], "unknown")
        self.assertIn("IMEM load address unknown", index["address_note"])
        self.assertEqual({e["pc"]: e["target"] for e in index["edges"]}[0x100], 0x20)
        self.assertEqual(index["functions"], ["0x0"])
        reply = tools_firmware.fw_xref("GP104", "image", address="0x20")
        self.assertIsNone(reply["code_address"]["imem"])
        for call in (lambda: tools_firmware.fw_xref("GP104", "image", address="0x20", space="imem"),
                     lambda: tools_firmware.fw_disasm("stock", "image", "GP104", 0, 16, space="imem")):
            with self.assertRaisesRegex(ValueError, "unknown"):
                call()

    def test_disasm_offset_in_either_space(self):
        for offset, space in ((0x120, "payload"), (0x20, "imem")):
            reply = tools_firmware.fw_disasm("stock", "image", "GP104", offset, 16, space=space)
            self.assertEqual((reply["offset"], reply["imem_offset"]), ("0x120", "0x20"))
            self.assertIn("not converted", reply["address_note"])
        with self.assertRaisesRegex(ValueError, "payload or imem"):
            tools_firmware.fw_disasm("stock", "image", "GP104", 0, 16, space="virtual")

    def test_a_record_without_a_descriptor_is_indexed_with_an_unknown_base(self):
        # The GSP boot and booter payloads are files: their rows have no descriptor key.
        del self.rows[0]["descriptor"]
        for name in ("image", "GSP Falcon generic bootloader", "SEC2 Booter Load", "SEC2 Booter Unload"):
            with self.subTest(name=name):
                self.rows[0]["name"] = name
                self.assertEqual(tools_firmware.fw_index("GP104", name)["address_space"]["status"], "unknown")

    def test_an_index_cache_of_the_earlier_format_is_not_read(self):
        self.index()
        cache, = (Path(self.tmp.name) / "vbios-lab-firmware" / "index").iterdir()
        cache.write_text('{"schema": 0, "functions": []}')
        self.assertEqual(self.index()["schema"], 0)    # the name of this format is read
        with patch.object(firmware, "INDEX_FORMAT", firmware.INDEX_FORMAT + 1):
            self.assertEqual(self.index()["schema"], firmware.INDEX_FORMAT)


def _real_stock():
    try:
        return (firmware._cfg_path("VBIOSLAB_STOCK_OBJECT", "stock_object").is_file() and
                (firmware._cfg_path("VBIOSLAB_ENVYTOOLS", "envytools") / "build/envydis/envydis").exists())
    except RuntimeError:
        return False


@unittest.skipUnless(_real_stock(), "stock object or envydis is not configured")
class StockAddressTests(unittest.TestCase):
    def test_ls_images_take_their_offset_from_the_descriptor(self):
        # image record, app_start_offset, share of call targets that must follow a ret / exit / branch row
        for chip, image, app in (("GP104", "0x114f698", 0x100), ("GV100", "0x114f6f8", 0x100),
                                 ("GP104", "0x1153af0", 0x200), ("GV100", "0x1153b38", 0x200)):
            with self.subTest(image=image):
                rows = firmware._stock_records(chip)
                row = next(r for r in rows if r["descriptor"] == image)
                data = row["_data"]
                # Built here: falcon_index could answer from a cache that earlier code wrote.
                index = firmware._falcon_index_data(data, row["sha256"], "fuc5" if chip == "GP104" else "fuc6",
                                                    firmware._ls_address_space(row, rows))
                self.assertEqual(index["address_space"]["app_start_offset"], app)
                listing = firmware._parse_falcon_listing(firmware._envydis(index["isa"], data, 0, len(data)))
                after_end = {b["pc"] for a, b in zip(listing, listing[1:])
                             if a["asm"].split()[0] in ("ret", "iret", "exit", "lbra", "bra", "mpopret",
                                                        "mpopaddret")}
                starts = [int(x, 16) for x in index["functions"]]
                self.assertGreater(sum(s in after_end for s in starts) / len(starts), 0.85)


if __name__ == "__main__":
    unittest.main()
