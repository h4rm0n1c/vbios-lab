"""Seams between the 0.9.3 parts and what the MCP server says about them."""
import os
import subprocess
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402

LIBRARY_ONLY = ("falcon_exec", "falcon_unknown", "fw_dmem")


class LibraryOnlyTests(unittest.TestCase):
    def test_the_server_loads_no_library_only_module(self):
        # The executor's results are exploratory; no MCP reply can carry them if the server never loads it.
        code = ("import sys; sys.path.insert(0, 'vbioslab'); import mcp_server; "
                "mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}); "
                "print(' '.join(m for m in sys.modules if m.split('.')[-1] in %r))" % (LIBRARY_ONLY,))
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), "")
        for name in os.listdir(os.path.join(ROOT, "vbioslab")):
            if name.endswith(".py") and name[:-3] not in LIBRARY_ONLY:
                with open(os.path.join(ROOT, "vbioslab", name), encoding="utf-8") as stream:
                    self.assertNotRegex(stream.read(), r"(?m)^\s*(from|import)\b.*\b(%s)\b" % "|".join(LIBRARY_ONLY), name)


class AddressNoteTests(unittest.TestCase):
    def test_index_and_xref_replies_say_the_two_address_spaces(self):
        index = {"sha256": "0" * 64, "references": [], "dmem_accesses": [], "constants": [], "pointer_words": []}
        with mock.patch.object(firmware, "falcon_index", return_value=index):
            for reply in (firmware.falcon_xref("GP104", "x", address=0), firmware.falcon_xref("GP104", "x", start=0, end=1)):
                self.assertEqual(reply["address_note"], firmware.ADDRESS_NOTE)


if __name__ == "__main__":
    unittest.main()
