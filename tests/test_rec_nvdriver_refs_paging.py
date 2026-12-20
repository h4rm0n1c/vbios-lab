"""nv_register nvdriver references: the first 40 lines were all a reply could hold ("truncated": true) and there was
no route to the rest (475 addresses exceed 40 in nvdriver master; 0x0 has 60,678). nvdriver_offset/nvdriver_limit
page through every line."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import registers

# Shape of a literal-index hit (registers._nvdriver_index): path, line, text.
HITS = [{"path": "src/nvidia/src/gpu/f%d.rs" % (i % 7), "line": i + 1, "text": "write(0x88000, %d)" % i} for i in range(95)]
INDEX = {0x88000: HITS, "_resolved_commit": "0ec167a0"}


class NvdriverRefsPagingTests(unittest.TestCase):
    def test_pages_reconstruct_every_line_in_order(self):
        got, offset, pages = [], 0, 0
        while offset is not None:
            r = registers.nvdriver_refs(0x88000, literal_index=INDEX, offset=offset, limit=40)
            self.assertEqual(r["count"], 95)
            got += r["lines"]; offset = r["next_offset"]; pages += 1
        self.assertEqual(pages, 3)
        self.assertEqual([(l["path"], l["line"]) for l in got], [(h["path"], h["line"]) for h in HITS])

    def test_default_page_says_how_to_continue(self):
        r = registers.nvdriver_refs(0x88000, literal_index=INDEX)
        self.assertEqual((r["returned"], r["next_offset"], r["truncated"]), (40, 40, True))
        self.assertIn("nvdriver_offset=40", r["more"])

    def test_tool_accepts_the_inputs(self):
        import mcp_server
        props = mcp_server.TOOLS["nv_register"][2]
        self.assertIn("nvdriver_offset", props)
        self.assertIn("nvdriver_limit", props)


if __name__ == "__main__":
    unittest.main()
