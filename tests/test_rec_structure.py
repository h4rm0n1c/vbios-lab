"""0.9.1 recovery, server structure: no input ends the server (F13), JSON-RPC error codes, compact replies (H3),
provenance in every tool reply, the reply budget, argument checks, the closed tool catalogue with described inputs
and honest annotations, and the shared evidence_status helpers.

The protocol tests drive `vbioslab/mcp_server.py` as a black box over real stdio with the byte sequences that ended
the 0.9.0 server (a JSON number, an empty batch, a non-UTF-8 line, a decoder's sys.exit on a file with no PCI ROM
image, an index of another schema), so a copy of this file placed in the 0.9.0 tree runs against 0.9.0 unchanged.
"""
import json, os, subprocess, sys, tempfile, textwrap, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.join(HERE, "..", "vbioslab")
SERVER = os.path.join(PKG, "mcp_server.py")
sys.path.insert(0, PKG)
import inventory, synth  # noqa: E402

PING = b'{"jsonrpc":"2.0","id":99,"method":"ping"}'


def call(i, name, **arguments):
    return json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}).encode()


def serve(lines, env=None, argv=None, timeout=120):
    """Run the server on `lines` (bytes); return (replies by id, every stdout line, stdout bytes, stderr text)."""
    proc = subprocess.run(argv or [sys.executable, SERVER], input=b"\n".join(lines) + b"\n", capture_output=True,
                          timeout=timeout, env={**os.environ, **(env or {})})
    raw = proc.stdout.splitlines()
    parsed = []
    for line in raw:
        try:
            parsed.append(json.loads(line))
        except ValueError:
            parsed.append({"_unparsed": line.decode(errors="replace")})
    flat = [m for x in parsed for m in (x if isinstance(x, list) else [x])]
    by_id = {m.get("id"): m for m in flat if isinstance(m, dict) and m.get("id") is not None}
    return by_id, flat, proc.stdout, proc.stderr.decode(errors="replace")


def tool_body(rep):
    """The JSON object inside a tools/call reply's text content."""
    return json.loads(rep["result"]["content"][0]["text"])


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.image = os.path.join(cls.tmp.name, "plain.rom")
        with open(cls.image, "wb") as f:
            f.write(synth.build(full=True, pascal=True))
        cls.index = os.path.join(cls.tmp.name, "index.json")
        recs, _ = inventory.build([cls.image])
        with open(cls.index, "w") as f:
            json.dump({"schema": inventory.SCHEMA, "tool": inventory.TOOL, "layers": {}, "records": recs}, f)
        cls.env = {"VBIOSLAB_INDEX": cls.index}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


class NoInputEndsTheServer(Fixture):
    """F13. On 0.9.0 each of these ended the process, so the ping after it was never answered."""

    def test_non_object_lines_and_bad_utf8_get_an_error_and_the_server_answers_on(self):
        for bad, code in ((b"5", -32600), (b'"tools/list"', -32600), (b"[]", -32600), (b"\xff\xfe", -32700)):
            with self.subTest(line=bad):
                by_id, flat, _out, err = serve([bad, PING])
                self.assertIn(99, by_id, "server ended on %r: %s" % (bad, err[-300:]))
                self.assertEqual(flat[0]["id"], None)
                self.assertEqual(flat[0]["error"]["code"], code)
                if bad == b"\xff\xfe":
                    self.assertIn("not UTF-8", flat[0]["error"]["message"])

    def test_malformed_json_gets_a_parse_error_reply(self):
        by_id, flat, _out, _err = serve([b'{"jsonrpc":"2.0","id":3,"method":', PING])
        self.assertEqual(flat[0]["error"]["code"], -32700)  # 0.9.0 sent nothing at all
        self.assertIn(99, by_id)

    def test_a_batch_is_answered_as_a_batch(self):
        _by_id, _flat, out, _err = serve([b"[" + PING + b"," + PING.replace(b"99", b"98") + b"]"])
        self.assertEqual(sorted(m["id"] for m in json.loads(out.splitlines()[0])), [98, 99])

    def test_decoder_sys_exit_on_a_file_without_a_pci_rom_image_is_a_tool_error(self):
        zeros = os.path.join(self.tmp.name, "zeros.rom")  # a blank (erased or failed) dump
        with open(zeros, "wb") as f:
            f.write(b"\0" * 4096)
        by_id, _flat, _out, err = serve([call(1, "vbios_initregs", image=zeros), PING])
        self.assertIn(1, by_id, err[-300:])
        self.assertTrue(by_id[1]["result"]["isError"])
        self.assertIn("no PCI ROM image", by_id[1]["result"]["content"][0]["text"])
        self.assertIn(99, by_id)

    def test_an_index_of_another_schema_is_a_tool_error(self):
        old = os.path.join(self.tmp.name, "old-index.json")
        with open(old, "w") as f:
            json.dump({"schema": "vbios-lab/inventory/1", "records": []}, f)
        by_id, _flat, _out, err = serve([call(1, "vbios_find", text="x"), PING], env={"VBIOSLAB_INDEX": old})
        self.assertIn(1, by_id, err[-300:])
        self.assertTrue(by_id[1]["result"]["isError"])
        self.assertIn("not a vbios-lab/inventory/2 file", by_id[1]["result"]["content"][0]["text"])
        self.assertIn(99, by_id)

    def test_output_written_to_stdout_by_a_tool_or_its_child_does_not_corrupt_the_stream(self):
        # A print in a library and a child process that inherits stdout (fw_disasm's `cmake --build` does).
        wrapper = os.path.join(self.tmp.name, "noisy_server.py")
        with open(wrapper, "w") as f:
            f.write(textwrap.dedent("""
                import subprocess, sys
                sys.path.insert(0, %r)
                import mcp_server
                def noisy():
                    print("library chatter")
                    subprocess.run(["echo", "child chatter"])
                    return {"ok": True}
                mcp_server.TOOLS["noisy"] = (noisy, "test tool", {}, [])
                mcp_server.main()
            """ % os.path.abspath(PKG)))
        by_id, flat, _out, err = serve([call(1, "noisy"), PING], argv=[sys.executable, wrapper])
        self.assertFalse([m for m in flat if "_unparsed" in m], "non-JSON on the protocol stream")
        self.assertIn(1, by_id)
        self.assertIn("child chatter", err)


class ErrorCodes(Fixture):
    def test_unknown_method_is_32601_and_unknown_tool_is_32602(self):
        by_id, flat, _out, _err = serve([
            b'{"jsonrpc":"2.0","id":1,"method":"resources/list"}',
            b'{"jsonrpc":"2.0","method":"notifications/whatever"}',
            call(2, "vbios_lookup"), PING])
        self.assertEqual(by_id[1]["error"]["code"], -32601)
        self.assertEqual(by_id[2]["error"]["code"], -32602)
        self.assertIn("vbios_locate", by_id[2]["error"]["message"])  # names the tools
        self.assertEqual(len(flat), 3)  # no reply to the notification

    def test_unknown_or_out_of_enum_arguments_name_the_valid_ones_before_running(self):
        by_id, _flat, _out, _err = serve([call(1, "vbios_read", image=self.image, offset=0, lenght=4),
                                          call(2, "vbios_locate", image=self.image, offset=0, space="rom"),
                                          call(3, "vbios_read", image=self.image)], env=self.env)
        texts = {i: by_id[i]["result"]["content"][0]["text"] for i in (1, 2, 3)}
        self.assertTrue(all(by_id[i]["result"].get("isError") for i in (1, 2, 3)))
        self.assertIn("did you mean length", texts[1])
        self.assertIn("pointer, image, file", texts[2])
        self.assertIn("missing required argument(s) offset", texts[3])


class ReplyShape(Fixture):
    def test_tool_text_is_compact_json_with_a_small_provenance_object(self):
        by_id, _flat, _out, _err = serve([call(1, "vbios_locate", image=self.image, offset=0, space="image"),
                                          call(2, "vbios_read", image=self.image, offset=0, length=999999)],
                                         env=self.env)
        text = by_id[1]["result"]["content"][0]["text"]
        body = json.loads(text)
        self.assertEqual(text, json.dumps(body, separators=(",", ":")))  # H3: no indentation, no spaces
        stamp = body["vbios_lab"]
        from _version import __version__
        self.assertEqual(stamp["version"], __version__)
        head = subprocess.run(["git", "-C", PKG, "rev-parse", "HEAD"], capture_output=True, text=True)
        if head.returncode == 0:
            self.assertEqual(stamp["commit"], head.stdout.strip()[:12])
            porcelain = subprocess.run(["git", "-C", PKG, "status", "--porcelain", "--", "."],
                                       capture_output=True, text=True).stdout
            self.assertEqual(stamp["dirty"], bool(porcelain.strip()))
        self.assertRegex(stamp["code"], r"^[0-9a-f]{12}$")
        self.assertRegex(stamp["config"], r"^[0-9a-f]{12}$")
        self.assertLess(len(json.dumps(stamp, separators=(",", ":"))), 200)
        self.assertIn("vbios_lab", tool_body(by_id[2]))  # also on successful clamped reads and on errors

    def test_an_over_budget_reply_is_an_error_with_its_size_never_a_cut_answer(self):
        sections = ["operating_points", "memory", "power", "voltage_map", "display", "power_sensors"]
        small = call(1, "vbios_profile", image=self.image, sections=sections, max_reply_bytes=4096)
        large = call(2, "vbios_profile", image=self.image, sections=sections, max_reply_bytes=1048576)
        by_id, _flat, out, _err = serve([small, large, call(3, "vbios_read", image=self.image, offset=0,
                                                              max_reply_bytes=10)], env=self.env)
        self.assertTrue(by_id[1]["result"].get("isError"), by_id[1])
        error = tool_body(by_id[1])["error"]
        self.assertEqual(error["type"], "reply_too_large")
        self.assertEqual(error["budget_bytes"], 4096)
        self.assertIn("path", error["narrow"])  # how to narrow
        self.assertIn("nothing was returned", error["message"])
        self.assertNotIn("isError", by_id[2]["result"])
        line2 = [l for l in out.splitlines() if json.loads(l)["id"] == 2][0]
        self.assertEqual(error["reply_bytes"], len(line2) + 1)  # the size reported is the size of the answer
        self.assertIn("max_reply_bytes must be an integer from", by_id[3]["result"]["content"][0]["text"])


class Catalogue(unittest.TestCase):
    def tools(self):
        by_id, _flat, _out, _err = serve([b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'])
        return {t["name"]: t for t in by_id[1]["result"]["tools"]}

    def test_every_advertised_input_has_a_description(self):
        missing = [(n, k) for n, t in self.tools().items() for k, spec in t["inputSchema"]["properties"].items()
                   if not spec.get("description")]
        self.assertEqual(missing, [])

    def test_the_tool_list_stays_inside_the_reply_budget(self):
        _by_id, _flat, out, _err = serve([b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'])
        spec = json.load(open(os.path.join(os.path.dirname(SERVER), "..", "tools", "qualify", "transport.json")))
        self.assertLessEqual(len(out), spec["budgets"]["tools_list_bytes"])

    def test_annotations_say_which_tools_write_run_programs_or_use_the_network(self):
        tools = self.tools()
        for name in ("evidence_refresh", "stock_hal", "nvrs_vbios", "fw_index", "fw_program_census", "nv_register",
                     "stock_callsites", "evidence_lookup", "stock_gpu_children"):
            self.assertFalse(tools[name]["annotations"]["readOnlyHint"], name)
            self.assertIn("Effects:", tools[name]["description"])
        self.assertTrue(tools["evidence_refresh"]["annotations"]["openWorldHint"])
        self.assertIn("network", tools["evidence_refresh"]["description"])
        for name in ("vbios_profile", "vbios_read", "vbios_census", "stock_fields", "stock_register_refs",
                     "stock_field_writers"):
            self.assertTrue(tools[name]["annotations"]["readOnlyHint"], name)
            self.assertFalse(tools[name]["annotations"]["openWorldHint"], name)

    def test_the_catalogue_is_closed_and_complete(self):
        import mcp_server, tool_catalogue
        self.assertEqual(tool_catalogue.audit(mcp_server.TOOLS), [])

    def test_a_module_that_imports_mcp_server_gets_the_running_instance(self):
        # firmware.py and tools_callsites.py `import mcp_server`; run as a script, 0.9.0 loaded a second copy with
        # its own corpus index (another ~1.2 GB) and its own stock_hal result cache.
        code = ("import os, runpy, sys; sys.stdin = open(os.devnull); "
                "g = runpy.run_path(%r, run_name='__main__'); import mcp_server; "
                "sys.exit(0 if mcp_server.TOOLS is g['TOOLS'] else 3)" % os.path.abspath(SERVER))
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])


class EvidenceStatusHelpers(unittest.TestCase):
    def test_constructors_and_checker(self):
        import reply
        self.assertEqual(reply.not_found("all 1210 indexed images", count=0),
                         {"evidence_status": "not_found", "scope": "all 1210 indexed images", "count": 0})
        self.assertEqual(reply.not_available("stock object not configured")["reason"], "stock object not configured")
        self.assertEqual(reply.partial({"cached": ["GP104"], "not_run": ["GV100"]})["evidence_status"], "partial")
        self.assertEqual(reply.searched([], "chips GP104")["evidence_status"], "not_found")
        self.assertEqual(reply.searched([1], "chips GP104")["evidence_status"], "found")
        good = {"rows": [reply.found(v=1), reply.not_found("x")], "summary": reply.partial("half")}
        self.assertEqual(reply.violations(good), [])
        bad = {"rows": [{"evidence_status": "not_found"}, {"evidence_status": "unavailable", "reason": "r"}]}
        problems = reply.violations(bad)
        self.assertEqual(len(problems), 2)
        self.assertIn("$.rows[0]", problems[0])
        self.assertIn("'scope'", problems[0])

    def test_unknown_name_lists_the_valid_values(self):
        import reply
        with self.assertRaises(ValueError) as cm:
            reply.require_known("section", "power_topolgy", ["power_topology", "memory_tables"])
        self.assertIn("memory_tables, power_topology", str(cm.exception))
        self.assertIn("did you mean power_topology", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
