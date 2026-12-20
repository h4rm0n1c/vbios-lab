"""Every handler parameter is advertised in the tool's input schema.

The candidate's vbios_initregs_vs_trace returned page.next_offset but its schema lacked offset and limit, so the
server refused the next-page request ('unknown argument(s) limit') and rows past the first page were unreachable."""
import inspect, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import mcp_server


class SchemaCoversHandlerTests(unittest.TestCase):
    def test_every_handler_parameter_is_advertised(self):
        missing = {}
        for name, (fn, _desc, props, _req) in mcp_server.TOOLS.items():
            params = [p for p, v in inspect.signature(fn).parameters.items()
                      if v.kind not in (v.VAR_KEYWORD, v.VAR_POSITIONAL)]
            gap = [p for p in params if p not in props]
            if gap:
                missing[name] = gap
        self.assertEqual(missing, {})


if __name__ == "__main__":
    unittest.main()
