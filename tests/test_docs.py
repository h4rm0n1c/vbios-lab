"""The documentation matches the server's own registry: every tool, every input, every data file."""
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import mcp_server  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def sections(text):
    """{heading line: body} for the ### sections of docs/mcp-tools.md."""
    parts = re.split(r"^### ", text, flags=re.M)[1:]
    return {p.split("\n", 1)[0]: p.split("\n", 1)[1] for p in parts}


class ToolDocumentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = sections(read("docs", "mcp-tools.md"))
        cls.readme = read("README.md")
        cls.mcp = cls.readme[cls.readme.index("## As an MCP server"):cls.readme.index("### Local sources")]

    def section_of(self, tool):
        hits = [body for head, body in self.page.items() if "`%s`" % tool in head]
        self.assertEqual(len(hits), 1, "%s needs exactly one section heading in docs/mcp-tools.md" % tool)
        return hits[0]

    def test_every_registered_tool_is_in_the_readme_and_has_a_section(self):
        for name in mcp_server.TOOLS:
            self.assertIn("`%s`" % name, self.mcp, "%s is missing from README 'As an MCP server'" % name)
            self.section_of(name)

    def test_every_input_of_every_tool_is_described_in_its_section(self):
        for name, (_fn, _desc, props, _req) in mcp_server.TOOLS.items():
            body = self.section_of(name)
            for prop in props:
                self.assertIn("`%s`" % prop, body, "input %s of %s is not described" % (prop, name))

    def test_the_page_documents_no_tool_that_does_not_exist(self):
        for head in self.page:
            for name in re.findall(r"`([a-z0-9_]+)`", head):
                self.assertIn(name, mcp_server.TOOLS, name)

    def test_the_server_lists_every_registered_tool(self):
        reply = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        listed = {t["name"] for t in reply["tools"]}
        self.assertEqual(listed, set(mcp_server.TOOLS))
        for t in reply["tools"]:
            self.assertTrue(t["description"].strip(), t["name"])

    def test_stock_hal_description_names_its_refusals(self):
        desc = mcp_server.TOOLS["stock_hal"][1]
        for word in ("form_status", "form_basis", "on_class", "refused", "verified", "unverified", "inferred", "not executed"):
            self.assertIn(word, desc)


class DataFileDocumentationTests(unittest.TestCase):
    def test_every_data_file_is_named_in_a_doc(self):
        docs = read("README.md") + "".join(read("docs", f) for f in os.listdir(os.path.join(ROOT, "docs"))
                                           if f.endswith(".md"))
        files = [f for d in ("vbioslab", "regress") for f in os.listdir(os.path.join(ROOT, d))
                 if f.endswith((".json", ".tsv", ".txt")) and os.path.isfile(os.path.join(ROOT, d, f))]
        self.assertTrue(files)
        for f in files:
            self.assertIn(f, docs, "%s is not named in README or docs/" % f)

    def test_version_strings_agree(self):
        import inventory
        version = re.search(r"^Version (\d+\.\d+\.\d+)", read("README.md"), re.M).group(1)
        self.assertEqual(inventory.TOOL, "vbios-lab " + version)
        info = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["serverInfo"]
        self.assertEqual(info["version"], version)
        self.assertIn("## " + version, read("README.md"))

    def test_the_regression_case_list_in_the_readme_is_the_case_file(self):
        import regress
        listed = set(re.findall(r"`([a-z0-9][a-z0-9.-]*)`", read("README.md").split("Current cases:")[1].split("## How it is built")[0]))
        self.assertEqual(listed, {c["id"] for c in regress.load_cases()})


if __name__ == "__main__":
    unittest.main()


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("VBIOSLAB_")}
        env["HOME"] = os.path.join(ROOT, "nonexistent-home")
        return subprocess.run([sys.executable, "-m", "vbioslab", *args], cwd=ROOT, env=env, capture_output=True, text=True)

    def test_a_missing_input_ends_with_one_line_not_a_traceback(self):
        for args in (("nvrs-diff",), ("coverage", "/nonexistent.json"), ("profile", "/nonexistent.rom"),
                     ("nvoc", "children", "--tags", "GP104")):
            done = self.run_cli(*args)
            self.assertEqual(done.returncode, 1, args)
            self.assertNotIn("Traceback", done.stderr, args)
            self.assertEqual(len(done.stderr.strip().splitlines()), 1, (args, done.stderr))
            if args[0] == "nvrs-diff":
                self.assertIn("VBIOSLAB_INDEX", done.stderr)

    def test_the_documented_commands_exist(self):
        import re
        usage = read("vbioslab", "__main__.py")
        for command in re.findall(r"python3 -m vbioslab ([a-z-]+)", read("docs", "nvoc.md") + read("docs", "firmware.md")):
            self.assertIn("-m vbioslab " + command, usage, command)
