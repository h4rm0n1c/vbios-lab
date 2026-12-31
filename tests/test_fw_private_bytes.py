"""No reply holds firmware bytes: every tool that answers from a firmware record, on the synthetic images."""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402
import reply  # noqa: E402
import tools_firmware  # noqa: E402
import tools_program_census  # noqa: E402
from tests.test_firmware import _envydis_built, synthetic_rom  # noqa: E402


def private(value, path="reply"):
    """The places of a reply that hold a private name or raw bytes."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return [path]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in
                (([f"{path}.{k}"] if str(k).startswith("_") else []) + private(v, f"{path}.{k}"))]
    if isinstance(value, (list, tuple)):
        return [p for i, v in enumerate(value) for p in private(v, f"{path}[{i}]")]
    return []


class PrivateBytesTests(unittest.TestCase):
    def rom(self, **kind):
        f = tempfile.NamedTemporaryFile(suffix=".rom", delete=False)
        f.write(synthetic_rom(**kind))
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_vbios_record_replies(self):
        for kind in ({}, {"v2": True}, {"v3": True}):
            path = self.rom(**kind)
            table = firmware._falcon_table(path, rust_devinit=False)
            self.assertIn("_data", table["images"][0])                      # the record does hold the bytes
            self.assertEqual("_dmem" in table["images"][0], bool(kind))
            with patch.object(firmware, "_nvdriver_crosscheck"):
                replies = {"fw_list": tools_firmware.fw_list(source="vbios", image=path),
                           "fw_info": tools_firmware.fw_info(source="vbios", image=path),
                           "fw_info ucode": tools_firmware.fw_info(source="vbios", image=path, ucode="index:0"),
                           "fw_vbios_ucodes": tools_firmware.fw_vbios_ucodes(image=path)}
            for name, got in replies.items():
                with self.subTest(tool=name, **kind):
                    self.assertEqual(private(got), [])
                    reply.dumps(got)

    def test_stock_record_replies(self):
        record = {"id": "1", "name": "PMU image", "descriptor": "0x1", "bundle": 0, "tag": None, "flags": 0,
                  "decoded_size": 4, "stored_size": 4, "sha256": "a" * 64, "evidence": "synthetic",
                  "_data": b"code", "_dmem": b"data"}
        with patch.object(firmware, "_stock_records", return_value=[record]):
            for got in (tools_firmware.fw_list(source="stock", chip="GP104"),
                        tools_firmware.fw_info(source="stock", chip="GP104", image="0x1")):
                self.assertEqual(private(got), [])

    @unittest.skipUnless(_envydis_built(), "envydis is not built")
    def test_program_census_reply(self):
        path = self.rom(v3=True)
        fd, index = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump({"schema": "vbios-lab/inventory/2", "tool": "vbios-lab 0.0.0", "layers": [],
                       "records": [{"path": path, "sha256": "b" * 64, "device": "0x1db1",
                                    "nvidia": True}]}, f)
        self.addCleanup(os.unlink, index)
        tools_program_census._CENSUS_CACHE.clear()
        self.addCleanup(tools_program_census._CENSUS_CACHE.clear)
        with patch.dict(os.environ, {"VBIOSLAB_ALLOW_INDEX_MISMATCH": "1"}):
            summary = tools_program_census.fw_program_census(sources=["vbios"], index_path=index)
            programs = tools_program_census.fw_program_census(sources=["vbios"], index_path=index, view="programs")
        self.assertEqual(summary["totals"]["programs"], 1)               # the synthetic image was read
        for got in (summary, programs):
            self.assertEqual(private(got), [])
            reply.dumps(got)

    @unittest.skipUnless(_envydis_built(), "envydis is not built")
    def test_vbios_disassembly_reply(self):
        with patch.object(firmware, "_nvdriver_crosscheck"):
            got = tools_firmware.fw_disasm(source="vbios", image=self.rom(), length=16)
        self.assertEqual(private(got), [])

    def test_bytes_are_refused_on_the_wire(self):
        for value in (b"x", bytearray(b"x"), memoryview(b"x")):
            with self.assertRaises(TypeError):
                reply.dumps({"a": [value]})

    def test_a_tool_that_returns_bytes_is_an_error_not_a_reply(self):
        import mcp_server
        tool = (lambda **_: {"data": b"secret"},) + tuple(mcp_server.TOOLS["fw_list"][1:])
        with patch.dict(mcp_server.TOOLS, {"fw_list": tool}):
            got = mcp_server._call_tool("fw_list", {})
        self.assertTrue(got["isError"])
        self.assertNotIn("secret", got["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
