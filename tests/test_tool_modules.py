"""vbioslab/tools_*.py modules register MCP tools without editing mcp_server.py."""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import mcp_server  # noqa: E402


class ToolModuleTests(unittest.TestCase):
    def test_every_tool_has_the_four_part_form(self):
        for name, spec in mcp_server.TOOLS.items():
            fn, desc, props, req = spec
            self.assertTrue(callable(fn), name)
            self.assertIsInstance(desc, str, name)
            self.assertTrue(set(req) <= set(props), name)


if __name__ == "__main__":
    unittest.main()
