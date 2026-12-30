"""vbioslab.mcp_server: the MCP tools over the existing decoders. All fixtures are synthetic (synth.py)."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import container, inventory, synth  # noqa: E402
import mcp_server  # noqa: E402

SERVER = os.path.join(HERE, "..", "vbioslab", "mcp_server.py")


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.plain = os.path.join(cls.tmp.name, "plain.rom")
        cls.wrapped = os.path.join(cls.tmp.name, "wrapped.rom")
        with open(cls.plain, "wb") as f:
            f.write(synth.build(full=True, pascal=True))
        with open(cls.wrapped, "wb") as f:
            f.write(synth.build(full=True, pascal=True, nvgi=True))
        cls.prefixed = os.path.join(cls.tmp.name, "prefixed.rom")
        with open(cls.prefixed, "wb") as f:
            f.write(b"\0" * 4 + synth.build(full=True, pascal=True))
        cls.index = os.path.join(cls.tmp.name, "index.json")
        recs, _ = inventory.build([cls.plain, cls.wrapped])
        with open(cls.index, "w") as f:
            json.dump({"schema": inventory.SCHEMA, "tool": inventory.TOOL, "layers": {}, "records": recs}, f)
        mcp_server.INDEX = cls.index

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_locate_agrees_with_the_container_rules(self):
        for path in (self.plain, self.wrapped):
            p = mcp_server.vprofile.build(path)
            c = p["containers"]
            base = c.get("prefix_bytes") or 0
            exp = (c["expansion"]["image0_end"], c["expansion"]["delta"])
            for name, where in mcp_server._pointers(p).items():
                stored = int(where["stored"], 16)
                loc = mcp_server.t_locate(path, stored, "pointer")
                self.assertEqual(int(loc["image_offset"], 16), container.resolve(stored, exp), name)
                self.assertEqual(int(loc["file_offset"], 16), container.resolve(stored, exp) + base, name)
                self.assertIn(name, loc["tables_at"])
                # The three coordinate spaces round-trip.
                self.assertEqual(mcp_server.t_locate(path, loc["file_offset"], "file")["image_offset"], loc["image_offset"])
                self.assertEqual(mcp_server.t_locate(path, loc["image_offset"], "image")["file_offset"], loc["file_offset"])

    def test_expansion_shift_is_strict_like_stock(self):
        # _nv060038rm: `if (+0x1250 < ptr) ptr += +0x124c`; a pointer equal to image0_end does not move.
        self.assertEqual(container.resolve(0x2000, (0x2000, 0x200)), 0x2000)
        self.assertEqual(container.resolve(0x2001, (0x2000, 0x200)), 0x2201)

    def test_a_prefix_without_an_ifr_header_still_moves_file_offsets(self):
        loc = mcp_server.t_locate(self.prefixed, 0, "image")
        self.assertEqual(loc["image_base"], "0x4")
        self.assertTrue(mcp_server.t_read(self.prefixed, 0, 2, "image")["hex"] == "55aa")

    def test_objvbios_values_agree_with_the_decoded_bit_fields(self):
        import objvbios
        for path in (self.plain, self.wrapped, self.prefixed):
            dec = mcp_server.vprofile.build(path)["bit"]["decoded"]
            named = [r for r in objvbios.MAP if r.get("vbioslab_name") and r.get("objvbios_offset")]
            checked = 0
            for v in objvbios.values(path, named)["fields"]:
                tok = dec.get(v["token"]) or {}
                ours = (tok.get("fields") or {}).get(v["vbioslab_name"])
                if v["present"] and tok.get("version") == v["version"] and isinstance(ours, int):
                    self.assertEqual(int(v["stored"], 16), ours, (path, v))
                    checked += 1
            self.assertGreater(checked, 0, path)

    def test_objvbios_lookup_by_offset_name_and_function(self):
        import objvbios
        self.assertEqual({r["vbioslab_name"] for r in objvbios.lookup("0x3f4")}, {"memory_clock_table_ptr"})
        self.assertTrue(all("_nv060038rm" in r["consumers"] for r in objvbios.lookup("_nv060038rm")))
        self.assertTrue(objvbios.lookup("memory_clock_table_ptr"))
        self.assertEqual(objvbios.p2_field_count(0x9c), 39)

    def test_census_accepts_in_as_one_string_and_never_exits(self):
        one = mcp_server.t_census(where=["file_kind in raw-ifr,image-at-0"])
        self.assertEqual(one["matched"], 2)  # the index holds plain + wrapped
        with self.assertRaises(ValueError):
            mcp_server.t_census(where=["not a condition!!"])
        with self.assertRaisesRegex(ValueError, "file_knd"):
            mcp_server.t_census(where=["file_knd=raw-ifr"])

    def test_census_excludes_conflicts_unless_explicitly_requested(self):
        def rec(conflict):
            return {"sha256": "a" if conflict else "b", "path": "synthetic", "nvidia": True,
                    "inferred": {"family": "GP107", "generation": "Pascal"},
                    "file_kind": "image-at-0", "images": [{"rel": 0, "length": 0xf000, "code_type": 0, "complete": True}],
                    "bit": {"checksum_valid": True, "tokens": [{"id": "P", "version": 2, "size": 0x30}]},
                    "decoded": {"pstate": {"version": 0x40 if conflict else 0x50, "status": "decoded"}},
                    "observed": {"P": {"tables": {"0x00": {"version": 0x40 if conflict else 0x50}}}}}
        with mock.patch.object(mcp_server, "records", return_value=[rec(True), rec(False)]):
            default = mcp_server.t_census(where=["generation=Pascal"])
            explicit = mcp_server.t_census(where=["generation=Pascal", "identity_conflict=true"])
        self.assertEqual((default["matched"], default["excluded_identity_conflicts"]), (1, 1))
        self.assertIn("excluded by default", default["warning"])
        self.assertEqual((explicit["matched"], explicit["excluded_identity_conflicts"]), (1, 0))

    def test_find_and_select_report_conflicts_even_beyond_limit(self):
        def rec(conflict):
            return {"sha256": "a" if conflict else "b", "path": "synthetic", "nvidia": True,
                    "inferred": {"family": "GP107", "generation": "Pascal"},
                    "file_kind": "image-at-0", "images": [{"rel": 0, "length": 0xf000, "code_type": 0, "complete": True}],
                    "bit": {"checksum_valid": True, "tokens": [{"id": "P", "version": 2, "size": 0x30}]},
                    "decoded": {"pstate": {"version": 0x40 if conflict else 0x50,
                                             "status": "decoded"}},
                    "observed": {"P": {"tables": {"0x00": {"version": 0x40 if conflict else 0x50}}}}}
        with mock.patch.object(mcp_server, "records", return_value=[rec(True), rec(False)]):
            found = mcp_server.t_find(generation="Pascal", limit=1)
            only_bad = mcp_server.t_find(generation="Pascal", identity_conflict=True)
            selected = mcp_server.t_select(["generation=Pascal"], limit=1)
        self.assertEqual((found["count"], found["identity_conflict_count"], len(found["images"])), (2, 1, 1))
        self.assertIn("beyond limit", found["warning"])
        self.assertEqual(only_bad["count"], 1)
        self.assertEqual((selected["count"], selected["identity_conflict_count"], len(selected["images"])), (2, 1, 1))
        self.assertIn("beyond limit", selected["warning"])

    def test_stock_address_maps_text_and_lists_relocations(self):
        import stockhal, evidence_index
        with tempfile.NamedTemporaryFile() as obj:
            header = [0, 0, 0, 0, 0x100, 0x40]
            rodata = [0, 0, 0, 0x2000, 0x200, 0x20]
            parsed = {"sections": {".text": (1, header), ".rela.text": (2, header), ".rodata": (3, rodata),
                                   ".rela.rodata": (4, header)},
                      "iter_relocations": lambda name: iter([(0x10, 9, 4, -4)])}
            parser = mock.Mock(parse_elf64_rm_object=mock.Mock(return_value=parsed))
            with mock.patch.object(stockhal, "configured", return_value={"stock_object": obj.name, "nvdriver": "/fake"}), \
                 mock.patch.object(evidence_index, "_nvdriver", return_value="/fake"), \
                 mock.patch.object(evidence_index, "_symbol_map", return_value={"status": "available", "image_base": 0x616f810}), \
                 mock.patch.dict(sys.modules, {"_pf_hal_channel_elf": parser}):
                mapped = mcp_server.t_stock_address(address="0x616f820")
                reverse = mcp_server.t_stock_address(section=".text", offset="0x10")
                ro_map = mcp_server.t_stock_address(address="0x6171820")
                ro_reverse = mcp_server.t_stock_address(section=".rodata", offset="0x10")
        self.assertEqual(mapped["section_offset"], "0x10")
        self.assertEqual(mapped["file_offset"], "0x110")
        self.assertEqual(mapped["relocations_in_next_16_bytes"][0]["type"], 4)
        self.assertEqual(reverse["ghidra_address"], "0x616f820")
        self.assertEqual(ro_map["section"], ".rodata")
        self.assertEqual(ro_map["file_offset"], "0x210")
        self.assertEqual(ro_reverse["ghidra_address"], "0x6171820")

    def test_stock_address_names_missing_nvdriver(self):
        import stockhal, evidence_index
        with tempfile.NamedTemporaryFile() as obj, \
             mock.patch.object(stockhal, "configured", return_value={"stock_object": obj.name}), \
             mock.patch.object(evidence_index, "_nvdriver", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "VBIOSLAB_NVDRIVER"):
                mcp_server.t_stock_address(address="0x1000")

    def test_stock_control_dossier_uses_only_cached_open_pr_diffs(self):
        import stockhal, evidence_index
        with tempfile.TemporaryDirectory() as tmp:
            cache = os.path.join(tmp, "github.json")
            with open(cache, "w") as f:
                json.dump({"updated_at": "2026-12-18T00:00:00Z", "items": [
                    {"number": 17, "state": "OPEN", "is_pull_request": True, "html_url": "https://example/pr/17",
                     "title": "control", "diff": "0x20809001 _nv057541rm"},
                    {"number": 18, "state": "CLOSED", "is_pull_request": True, "diff": "0x20809001"},
                ]}, f)
            stock_result = {"query": "0x20809001", "controls": [{"id": 545849345, "handler": "_nv057541rm"}]}
            with mock.patch.object(stockhal, "stock_controls", return_value=stock_result), \
                 mock.patch.object(stockhal, "configured", return_value={"nvdriver_src": tmp}), \
                 mock.patch.object(evidence_index, "_github_cache_path", return_value=__import__("pathlib").Path(cache)), \
                 mock.patch.object(evidence_index, "CFG", {"github_repo": "org/repo"}), \
                 mock.patch.object(mcp_server.shutil, "which", return_value="/usr/bin/rg"), \
                 mock.patch.object(mcp_server.subprocess, "run", return_value=mock.Mock(returncode=0, stderr="", stdout=os.path.join(tmp, "gpu.rs"))):
                out = mcp_server.t_stock_control("0x20809001", dossier=True)
        self.assertEqual(out["dossier"]["handlers"], ["_nv057541rm"])
        self.assertEqual([p["number"] for p in out["dossier"]["open_prs_cached_diffs"]], [17])
        self.assertEqual(out["dossier"]["source_locations"][0]["path"], os.path.join(tmp, "gpu.rs"))
        self.assertIsNotNone(out["dossier"]["github_cache_age_hours"])

    def test_stock_control_dossier_says_when_source_search_is_unavailable(self):
        import stockhal
        stock_result = {"query": "0x20809001", "controls": [{"id": 545849345, "handler": "_nv057541rm"}]}
        with tempfile.TemporaryDirectory() as tmp:
            for cfg, which, word in (({}, "/usr/bin/rg", "nvdriver_src"), ({"nvdriver_src": tmp}, None, "ripgrep")):
                with mock.patch.object(stockhal, "stock_controls", return_value=dict(stock_result)), \
                     mock.patch.object(stockhal, "configured", return_value=cfg), \
                     mock.patch.object(mcp_server.shutil, "which", return_value=which):
                    out = mcp_server.t_stock_control("0x20809001", dossier=True)
                self.assertEqual(out["dossier"]["source_locations"], [])
                self.assertIn(word, out["dossier"]["source_locations_note"])

    def test_missing_corpus_index_names_how_to_build_it(self):
        with mock.patch.object(mcp_server, "INDEX", "/nonexistent/index.json"):
            with self.assertRaisesRegex(FileNotFoundError, "inventory OUT.json.*VBIOSLAB_INDEX"):
                mcp_server.records()

    def test_every_corpus_tool_names_the_missing_index(self):
        import firmware
        with mock.patch.object(mcp_server, "INDEX", "/nonexistent/index.json"):
            for call in (lambda: mcp_server.t_coverage(), lambda: mcp_server.t_nvrs_diff(), lambda: mcp_server.t_find(),
                         lambda: mcp_server.t_census(), lambda: mcp_server.t_select(["chip=GP104"]),
                         lambda: firmware.census_ucodes()):
                with self.assertRaisesRegex(FileNotFoundError, "corpus index not found.*VBIOSLAB_INDEX"):
                    call()
            with self.assertRaisesRegex(ValueError, "SHA-256 prefix of at least 8 hex digits"):
                mcp_server.image_path("aa")

    def test_stock_field_writers_accepts_caller_and_instruction_filters(self):
        index = {"field_writers": [
            {"caller": "_nv000001rm", "instruction": 0x100, "displacement": 0x20, "width": 4},
            {"caller": "_nv000002rm", "instruction": 0x200, "displacement": 0x20, "width": 4},
        ]}
        with mock.patch("tools_callsites._index", return_value=index):
            result = __import__("tools_callsites").t_stock_field_writers("0x20", caller="_NV000001RM", address="0x100")
        self.assertEqual(len(result["writers"]), 1)
        self.assertEqual(result["writers"][0]["caller"], "_nv000001rm")

    def test_stock_hal_compact_fields_omits_full_binding_dump(self):
        import stockhal
        payload = {"object": "MemorySystem", "binders": ["_nv005937rm"],
                   "tags": {"GM107": {"slots": {"16": "_nv044610rm"}, "properties": []}}}
        with tempfile.NamedTemporaryFile() as obj:
            run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=json.dumps(payload), stderr=""))
            with mock.patch.object(stockhal, "configured", return_value={"unicorn_python": sys.executable,
                                                                            "stock_object": obj.name}), \
                 mock.patch.object(mcp_server.subprocess, "run", run):
                mcp_server._stock_hal_results.clear()
                result = mcp_server.t_stock_hal(object="MemorySystem", tags=["GM107"], fields=["0x10"], compact=True)
        self.assertNotIn("slots", result)
        self.assertNotIn("properties", result)
        self.assertIn("fields", result["tags"]["GM107"])

    def test_objvbios_says_why_a_field_is_absent(self):
        import objvbios
        rows = [r for r in objvbios.MAP if r["token"] == "P" and r["version"] == 2 and r["field_index"] == 80]
        (v,) = objvbios.values(self.plain, rows)["fields"]
        self.assertFalse(v["present"])
        self.assertTrue(v["absent_reason"])

    def test_pairwise_and_coverage_return_their_command_output(self):
        r = mcp_server.t_pairwise(self.plain, self.wrapped)
        self.assertEqual(r["status"], 0)
        self.assertIn("-- raw", r["output"])
        c = mcp_server.t_coverage()
        self.assertIn("total", c["output"])

    def test_wrapped_image_reports_its_ifr_base(self):
        loc = mcp_server.t_locate(self.wrapped, 0, "image")
        self.assertEqual(loc["file_kind"], "raw-ifr")
        self.assertGreater(int(loc["image_base"], 16), 0)
        self.assertEqual(int(loc["file_offset"], 16), int(loc["image_base"], 16))

    def test_read_is_bounded_and_matches_the_file(self):
        r = mcp_server.t_read(self.wrapped, 0, 1000, "image")
        self.assertEqual(r["length"], mcp_server.MAX_READ)
        with open(self.wrapped, "rb") as f:
            f.seek(int(r["file_offset"], 16))
            self.assertEqual(f.read(mcp_server.MAX_READ).hex(), r["hex"])
        self.assertTrue(r["hex"].startswith("55aa"))

    def test_profile_sections_and_default_summary(self):
        p = mcp_server.t_profile(self.plain)
        self.assertIn("bit_pointers", p)
        self.assertIn("memory_tables", p["sections"])
        sec = mcp_server.t_profile(self.plain, sections=["memory_tables"])
        self.assertEqual(set(sec), {"identity", "memory_tables"})

    def test_initregs_paging_tsv_and_default_limit(self):
        rom = bytearray(synth.build(pascal=True, board=True))
        code = b"\x7a" + __import__("struct").pack("<II", 0x1000, 1) + b"\x7a" + __import__("struct").pack("<II", 0x1004, 2) + b"\x7a" + __import__("struct").pack("<II", 0x1008, 3) + b"\x71"
        rom[synth.ITOK + 0x40:synth.ITOK + 0x40 + len(code)] = code
        path = os.path.join(self.tmp.name, "initregs.rom")
        with open(path, "wb") as f: f.write(rom)
        default = mcp_server.t_initregs(path)
        first = mcp_server.t_initregs(path, limit=2)
        second = mcp_server.t_initregs(path, offset=first["next_offset"], limit=2, format="tsv")
        self.assertEqual(default["limit"], 25)
        self.assertEqual(first["limit"], 2)
        self.assertEqual(first["next_offset"], 2)
        self.assertEqual([r["register"] for r in first["records"]], ["0x1000", "0x1004"])
        self.assertIn("register", second["tsv"])
        trace_path = os.path.join(self.tmp.name, "join.trace")
        with open(trace_path, "w") as f:
            f.write("MARK 0 bind\nW 1000 0x1 1\nW 1004 0x99 2\nMARK 0 Lost 5 events.\nMARK 1 work\n")
        saved = mcp_server.registers.TRACES
        mcp_server.registers.TRACES = [{"name": "synthetic-join", "chip": "GP107", "path": trace_path}]
        mcp_server.registers._trace_cache.clear()
        try:
            joined = mcp_server.t_initregs_vs_trace(path, "GP107", format="tsv")
            self.assertEqual(joined["registers_with_status"]["synthetic-join"],
                             {"partial": 2, "written_match": 1})
            self.assertIn("static_firmware_evidence", joined["evidence_layers"])
            self.assertIn("status", joined["tsv"])
        finally:
            mcp_server.registers.TRACES = saved
            mcp_server.registers._trace_cache.clear()

    def test_path_returns_one_subtree_and_lists_keys_on_a_bad_step(self):
        whole = mcp_server.vprofile.build(self.plain)
        self.assertEqual(mcp_server.t_profile(self.plain, path="memory_tables.token")["value"], whole["memory_tables"]["token"])
        with self.assertRaises(KeyError) as cm:
            mcp_server.t_profile(self.plain, path="memory_tables.nope")
        self.assertIn("token", str(cm.exception))

    def test_containers_give_hex_images_and_stock_expansion_fields(self):
        for path in (self.plain, self.wrapped):
            c = mcp_server.t_profile(path)["containers"]
            self.assertTrue(all(i["offset"].startswith("0x") for i in c["images"]))
            self.assertEqual(c["images"][0]["kind"], "legacy x86 (image 0)")
            self.assertTrue(c["stock_objvbios"]["pointers_resolve_alike"], c["stock_objvbios"])

    def test_find_census_select_cite(self):
        self.assertEqual(mcp_server.t_find(text="wrapped")["count"], 1)
        census = mcp_server.t_census(group_by=["file_kind"])
        self.assertEqual(census["matched"], 2)
        self.assertEqual(sorted(g["key"] for g in census["groups"]), ["image-at-0", "raw-ifr"])
        self.assertEqual(mcp_server.t_select(["has:bit.P"])["count"], 2)
        self.assertEqual(mcp_server.t_cite(["expansion"])["expansion"]["status"], "merged")
        sha = mcp_server.t_find(text="plain")["images"][0]["sha256"]
        self.assertEqual(mcp_server.image_path(sha[:12]), self.plain)
        with self.assertRaisesRegex(ValueError, r"below decoded\.bit.*|below decoded: .*pll_info"):
            mcp_server.t_census(group_by=["decoded.no_such_section.x"])
        with self.assertRaisesRegex(ValueError, "summary fields: .*generation"):
            mcp_server.t_census(group_by=["no_such_field"])

    def test_conditions_that_no_image_can_answer_are_errors(self):
        for where, text in ((["chip>=GM107"], "compares numbers"), (["version:bit.P>=abc"], "compares numbers"), (["file_kind>=1"], "has text"),
                            (["images>=1"], "is a list"), (["decoded.pll_info=1"], "is a table")):
            with self.assertRaisesRegex((ValueError, SystemExit), text):
                mcp_server.t_census(where)
        for args in ({"where": "chip=GM107"}, {"group_by": "chip"}):
            self.assertIn("must be an array", mcp_server._argument_problem("vbios_census", args))
        with self.assertRaisesRegex(ValueError, r"below bit\.P: .*version"):
            mcp_server.t_census(group_by=["bit.P.versio"])
        self.assertIn("must be text, not 1", mcp_server._argument_problem("vbios_census", {"where": [1]}))
        self.assertIn("image must be text, not 5", mcp_server._argument_problem("vbios_profile", {"image": 5}))
        for tool, args in (("stock_address", {"address": 102168592}), ("stock_nvoc_class", {"class_id": 0xc36f}), ("stock_gpu_children", {"tags": [1]})):
            self.assertIsNone(mcp_server._argument_problem(tool, args), tool)
        self.assertIn("[[1050, 2039]]", mcp_server._argument_problem("vbios_vf_curve", {"image": "x", "pairs": "1050,2039"}))

    def test_a_section_version_answers_the_same_in_every_form(self):
        count = lambda c: mcp_server.t_census([c])["matched"]
        groups = {g["key"]: g["count"] for g in mcp_server.t_census(group_by=["bit.P.version"])["groups"]}
        value, n = next((k, v) for k, v in groups.items() if k != "(missing)")
        for form in ("bit.P.version=%s", "version:bit.P=%s", "bit.P.version in 99,%s", "version:bit.P in 99,%s"):
            self.assertEqual(count(form % value), n, form)
        self.assertEqual(count("!bit.P.version=" + value), sum(groups.values()) - n)
        with self.assertRaisesRegex(ValueError, "compares numbers"):
            mcp_server.t_census(["version:bit.P in 1,x"])

    def test_groups_show_quantities_as_decimal_numbers(self):
        keys = lambda f: {g["key"] for g in mcp_server.t_census(group_by=[f])["groups"]}
        self.assertTrue(all(k.isdigit() for k in keys("size")), keys("size"))

    def test_identical_copies_are_one_image(self):
        real, rows = mcp_server.records, [{"sha256": "ab" * 32, "path": "/nowhere/copy"}, {"sha256": "ab" * 32, "path": self.plain},
                                          {"sha256": "cd" * 32, "path": self.wrapped}, {"sha256": "cd" * 31 + "ce", "path": self.plain}]
        mcp_server.records = lambda: rows
        try:
            self.assertEqual(mcp_server.image_path("ab" * 32), self.plain)       # the copy that exists
            with self.assertRaisesRegex(ValueError, "matches 2 different"):
                mcp_server.image_path("cd" * 8)
        finally:
            mcp_server.records = real

    def test_stdio_protocol(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "vbios_locate", "arguments": {"image": self.wrapped, "offset": 0, "space": "image"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}]
        out = subprocess.run([sys.executable, SERVER], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                             capture_output=True, text=True, timeout=60, env={**os.environ, "VBIOSLAB_INDEX": self.index})
        replies = {m["id"]: m for m in map(json.loads, out.stdout.splitlines())}
        self.assertEqual(sorted(replies), [1, 2, 3, 4])  # no reply to the notification
        instructions = replies[1]["result"]["instructions"]
        self.assertIn("runs use recorded call forms", instructions)
        self.assertIn("contradict verified rows", instructions)
        self.assertIn("contradict recorded class data", instructions)
        self.assertIn("unverified or inferred", instructions)
        hints = {t["name"]: t["annotations"] for t in replies[2]["result"]["tools"]}
        self.assertTrue(hints["vbios_profile"]["readOnlyHint"])  # pure reads only (tool_catalogue.py)
        self.assertFalse(hints["evidence_refresh"]["readOnlyHint"])
        self.assertTrue(hints["evidence_refresh"]["openWorldHint"])
        self.assertIn("raw-ifr", replies[3]["result"]["content"][0]["text"])
        self.assertIn("error", replies[4])


if __name__ == "__main__":
    unittest.main()
