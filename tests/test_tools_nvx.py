"""The MCP tools of nvx/ and the job runner. Expected links come from the shipped tables in nvx/data and from nvx/README.md,
not from the tools. No test needs a file of NVIDIA; the setup is replaced by an empty folder."""
import io
import json
import os
import sys
import tarfile
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "vbioslab"))
import mcp_server      # noqa: E402
import nvx_jobs as jobs      # noqa: E402
import tools_nvx as nvx      # noqa: E402

PY = sys.executable


class Folder(unittest.TestCase):
    """Jobs in a folder of the test, and a deps folder that holds nothing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.deps = os.path.join(self.tmp, "deps")
        os.mkdir(self.deps)
        for p in (mock.patch.object(jobs, "HOME", os.path.join(self.tmp, "jobs")), mock.patch.dict(os.environ, {"NVX_DEPS": self.deps})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [jobs.stop(j) for j in jobs.listing()])

    def call(self, name, **args):
        r = mcp_server._call_tool(name, args)
        return r.get("isError", False), json.loads(r["content"][0]["text"])

    def ready(self, *more):
        """The files whose presence says that setup.sh ran."""
        for name in ("nv-kernel.o_binary", "venv/bin/python3", "nvdriver", *more):
            path = os.path.join(self.deps, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "w").close()


class Jobs(Folder):
    def test_result_exit_status_and_pages(self):
        j = jobs.start("test", [[PY, "-c", "print(*range(5), sep=chr(10))"]])
        self.assertEqual(jobs.wait(j, 20), ("done", 0))
        self.assertEqual(jobs.output(j, 0, 2), {"lines": 5, "offset": 0, "output": ["0", "1"], "next_offset": 2})
        self.assertEqual(jobs.output(j, 4, 2), {"lines": 5, "offset": 4, "output": ["4"], "next_offset": None})

    def test_first_failure_ends_the_job(self):
        j = jobs.start("test", [[PY, "-c", "import sys; sys.exit('no such thing')"], [PY, "-c", "print('second')"]])
        self.assertEqual(jobs.wait(j, 20), ("failed", 1))
        self.assertEqual((jobs.output(j)["lines"], jobs.errors(j)), (0, ["no such thing"]))

    def test_missing_program_is_a_failure(self):
        j = jobs.start("test", [[os.path.join(self.tmp, "absent")]])
        self.assertEqual(jobs.wait(j, 20)[0], "failed")

    def test_stop_ends_the_children_too(self):
        mark = os.path.join(self.tmp, "child")
        j = jobs.start("test", [[PY, "-c", "import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)", mark]])
        end = time.monotonic() + 20
        while not (os.path.exists(mark) and os.path.getsize(mark)) and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual(jobs.state(j), ("running", None))
        self.assertEqual(jobs.stop(j), ("lost", None))
        with open(mark) as f:
            pid = f.read()
        while jobs._started(pid) and time.monotonic() < end:
            time.sleep(0.02)
        self.assertIsNone(jobs._started(pid))

    def test_reused_process_id_is_not_our_job(self):
        j = jobs.start("test", [[PY, "-c", "pass"]])
        jobs.wait(j, 20)
        os.remove(os.path.join(jobs.folder(j), "rc"))
        with open(os.path.join(jobs.folder(j), "pid"), "w") as f:
            f.write("%d 1" % os.getpid())                     # this process lives, but it began at another time
        self.assertEqual(jobs.state(j), ("lost", None))

    def test_id_is_never_a_path(self):
        for bad in ("../jobs", "/etc", "test-20260101-000000-zzzz", "test-20260101-000000-abcd"):
            with self.assertRaises(ValueError):
                jobs.folder(bad)

    def test_old_jobs_go_and_running_ones_stay(self):
        old, live = jobs.start("test", [[PY, "-c", "pass"]]), jobs.start("test", [[PY, "-c", "import time; time.sleep(60)"]])
        jobs.wait(old, 20)
        for j in (old, live):
            info = jobs.info(j)
            info["began"] -= (jobs.KEEP_DAYS + 1) * 86400
            with open(os.path.join(jobs.folder(j), "job.json"), "w") as f:
                json.dump(info, f)
        jobs.clean()
        self.assertEqual(jobs.listing(), [live])


class WithoutSetup(Folder):
    def test_runs_say_what_is_missing(self):
        for name, args in (("stock_run", {"function": "_nv028265rm"}), ("pmu_handler", {"what": "0d/00"}),
                           ("research_job", {"action": "start", "kind": "firmware_census"})):
            err, d = self.call(name, **args)
            self.assertFalse(err, d)
            self.assertEqual(d["evidence_status"], "not_available")
            self.assertIn("nv-kernel.o_binary", d["reason"])
            self.assertIn("setup.sh", d["how"])
        self.assertEqual(jobs.listing(), [])

    def test_facts_name_the_firmware_list(self):
        self.ready()
        _err, d = self.call("pmu_handler", what="pmu.gp102.0x114f698:0x138", view="facts")
        self.assertEqual(d["evidence_status"], "not_available")
        self.assertIn("firmware_census", d["how"])

    def test_wrong_input_is_an_error(self):
        self.ready("gm107/vbios.rom")
        for name, args in (("driver_model", {"item": "--help"}), ("driver_model", {"item": "reg:0x2140", "view": "path"}),
                           ("driver_model", {"item": "reg:0x2140", "depth": 7}), ("vbios_explain", {"what": "-x"}),
                           ("vbios_explain", {"what": "0x9161", "limit": 0}), ("stock_run", {"function": "--trace"}),
                           ("stock_run", {"function": "_nv028265rm", "args": ["--rom"]}), ("pmu_handler", {"what": "0d"}),
                           ("research_job", {"action": "start"}), ("research_job", {"action": "start", "kind": "compare_controls", "tree": "/"}),
                           ("research_job", {"action": "status", "job": "../x"}), ("research_job", {"action": "start", "kind": "none"})):
            err, d = self.call(name, **args)
            self.assertTrue(err, (name, args, d))
        self.assertEqual(jobs.listing(), [])


class Commands(Folder):
    """What the tools start, with a program in place of the real one."""

    def setUp(self):
        super().setUp()
        self.ready("gm107/vbios.rom", "nv-instructions.sqlite", "vbios/x", "census")
        self.seen = []

        def start(kind, commands, env=None, cwd=None):
            self.seen.append((kind, commands, env))
            return real(kind, [[PY, "-c", self.program]], env=env, cwd=cwd)
        real, self.program = jobs.start, "print('ran')"
        p = mock.patch.object(jobs, "start", start)
        p.start()
        self.addCleanup(p.stop)

    def test_stock_run_options(self):
        with mock.patch.dict(os.environ, {"VBIOSLAB_STOCK_OBJECT": "/of/the/server"}):
            _err, d = self.call("stock_run", function="_nv028265rm", args=["gpu"], before=["_nv1rm gpu"], change={"0x2140": "0x1"}, stage="init")
        self.assertEqual((d["evidence_status"], d["output"], d.get("job")), ("found", ["ran"], None))
        _kind, (command,), env = self.seen[0]
        self.assertEqual([os.path.basename(command[0]), *command[1:]],
                         ["nvx-exec", "run", "_nv028265rm", "gpu", "--before", "_nv1rm gpu", "--perturb", "2140=0x1", "--diff", "--stage", "init"])
        self.assertEqual(env["NVX_DEPS"], self.deps)
        self.assertNotIn("VBIOSLAB_STOCK_OBJECT", env)

    def test_stock_run_vector_takes_only_what_the_command_has(self):
        self.call("stock_run", function="_nv028265rm", change={"0x2140": "0x1"}, mode="vector")
        self.assertEqual(self.seen[0][1][0][1:], ["vector", "_nv028265rm", "--set", "2140=0x1"])
        err, _d = self.call("stock_run", function="_nv028265rm", mode="vector", before=["_nv1rm gpu"])
        self.assertTrue(err)
        self.assertEqual(len(self.seen), 1)

    def test_stock_run_with_another_rom(self):
        _err, d = self.call("stock_run", function="0x20800156", rom=__file__, assume={"0x21c04": 1})
        self.assertEqual(d["evidence_status"], "found")
        _kind, (command,), _env = self.seen[0]
        self.assertEqual(command[1:], ["run", "0x20800156", "--rom", os.path.abspath(__file__), "--assume", "21c04=0x1"])
        for bad in ({"rom": "/nowhere.rom"}, {"rom": __file__, "chip": "GV100"}):
            err, _d = self.call("stock_run", function="0x20800156", **bad)
            self.assertTrue(err)

    def test_stock_run_on_pascal(self):
        os.makedirs(os.path.join(self.deps, "p40"), exist_ok=True)
        open(os.path.join(self.deps, "p40/trace.txt.gz"), "w").close()
        self.call("stock_run", function="0x2080a618", chip="GP104", rom=__file__)
        _kind, (command,), _env = self.seen[0]
        self.assertEqual([os.path.basename(command[0]), *command[1:]],
                         ["nvx-exec", "run", "0x2080a618", "--chip", "GP104", "--rom", os.path.abspath(__file__)])
        self.call("stock_run", function="0x2080a618", chip="GP102")
        self.assertEqual(self.seen[1][1][0][1:], ["run", "0x2080a618", "--chip", "GP102"])
        for bad in ({"chip": "GP104"}, {"chip": "GP100", "rom": __file__}, {"chip": "GP102", "mode": "vector"}):
            err, _d = self.call("stock_run", function="0x2080a618", **bad)
            self.assertTrue(err, bad)
        os.unlink(os.path.join(self.deps, "p40/trace.txt.gz"))
        _err, d = self.call("stock_run", function="0x2080a618", chip="GP102")
        self.assertEqual(d["evidence_status"], "not_available")
        self.assertIn("p40/trace.txt.gz", d["how"])
        self.assertEqual(len(self.seen), 2)

    def test_a_value_that_can_be_read_two_ways_is_refused_before_a_run(self):
        for name in ("change", "assume"):
            for bad in ("600", " 10", "99999999", "zz", "", "0x100000000", "-1", "+10", "1_0", -1, None, True, 1.5):
                err, text = self.call("stock_run", function="0x20800156", **{name: {"0xe208": bad}})
                self.assertTrue(err, (name, bad))
            err, text = self.call("stock_run", function="0x20800156", **{name: {"0xe208": "600"}})
            self.assertIn("0x600", str(text))
            self.assertIn("0x258", str(text))
        self.assertEqual(self.seen, [])                       # nothing was started
        self.call("stock_run", function="x", assume={"e208": "0x600", "21c04": "a", "2140": 600})
        self.assertEqual(self.seen[0][1][0][-6:], ["--assume", "e208=0x600", "--assume", "21c04=0xa", "--assume", "2140=0x258"])

    def test_silent_success_is_not_a_negative_answer(self):
        self.program = "import sys; print('72 images', file=sys.stderr)"
        _err, d = self.call("research_job", action="start", kind="firmware_census")
        _err, d = self.call("research_job", action="status", job=d["job"]) if d["state"] == "running" else (_err, d)
        self.assertEqual((d["evidence_status"], d["state"], d["messages"]), ("found", "done", ["72 images"]))

    def test_differences_are_a_result_and_a_crash_is_not(self):
        tree = os.path.join(self.tmp, "tree")
        os.makedirs(os.path.join(tree, "src", "nvidia"))
        for program, want in (("import sys; print('60 differ'); sys.exit(1)", ("done", "found")),
                              ("print('60 differ'); 1 / 0", ("failed", "not_available")),
                              ("import sys; sys.exit(1)", ("failed", "not_available")),
                              ("import sys; print('60 differ'); sys.exit(2)", ("failed", "not_available"))):
            self.program = program
            for kind in ("compare_controls", "replay_requests"):
                _err, d = self.call("research_job", action="start", kind=kind, tree=tree)
                jobs.wait(d["job"], 20)
                _err, d = self.call("research_job", action="status", job=d["job"])
                self.assertEqual((d["state"], d["evidence_status"]), want, (program, kind))
                self.assertEqual("note" in d, want[0] == "done")
        self.program = "import sys; print('60 differ'); print('250 requests to run', file=sys.stderr); sys.exit(1)"
        _err, d = self.call("research_job", action="start", kind="replay_requests", tree=tree)
        jobs.wait(d["job"], 20)
        self.assertEqual(self.call("research_job", action="status", job=d["job"])[1]["state"], "done")
        _err, d = self.call("stock_run", function="_nv028265rm")       # here 1 always means that it did not work
        self.assertEqual(d["state"], "failed")

    def test_unknown_function_is_not_a_failed_run(self):
        self.program = "import sys; sys.exit('nvx-exec: x is not a function of the stock object (names look like _nv020176rm)')"
        _err, d = self.call("stock_run", function="x")
        self.assertEqual((d["evidence_status"], d.get("state")), ("not_found", None))
        self.program = "import sys; sys.exit('nvx-exec: something else')"
        _err, d = self.call("stock_run", function="x")
        self.assertEqual((d["evidence_status"], d["state"], d["errors"]), ("not_available", "failed", ["nvx-exec: something else"]))

    def test_slow_run_becomes_a_job(self):
        self.program = "import time; time.sleep(60)"
        with mock.patch.object(nvx, "WAIT", 1), mock.patch.object(nvx._reply, "__defaults__", (None, 1, False, 200)):
            _err, d = self.call("stock_run", function="_nv028265rm")
        self.assertEqual((d["evidence_status"], d["state"]), ("partial", "running"))
        _err, listed = self.call("research_job", action="list")
        self.assertEqual([r["job"] for r in listed["jobs"]], [d["job"]])
        _err, end = self.call("research_job", action="stop", job=d["job"])
        self.assertEqual((end["evidence_status"], end["state"]), ("not_available", "lost"))

    def test_one_long_job_at_a_time(self):
        self.program = "import time; time.sleep(60)"
        _err, a = self.call("research_job", action="start", kind="firmware_census")
        _err, b = self.call("research_job", action="start", kind="vbios_map")
        self.assertEqual((b["evidence_status"], b["job"]), ("not_available", a["job"]))
        self.assertEqual(len(self.seen), 1)

    def test_map_job_leaves_the_given_inputs_alone(self):
        self.call("research_job", action="start", kind="vbios_map")
        _kind, commands, _env = self.seen[0]
        written = [c[c.index(o) + 1] for c in commands for o in ("--out", "--work") if o in c]
        self.assertEqual(len(written), 3)
        self.assertTrue(all(w.startswith("{job}/") for w in written), written)


class Lookups(Folder):
    """The shipped model and map, unpacked as at the first question of a user who has no file of NVIDIA."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.home.cleanup)

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"HOME": self.home.name})
        p.start()
        self.addCleanup(p.stop)

    def table(self, name):
        with tarfile.open(os.path.join(HERE, "nvx/data/vbios-gm107.tar.xz")) as tar:
            member = next(m for m in tar.getmembers() if os.path.basename(m.name) == name)
            return [ln.rstrip("\n").split("\t") for ln in io.TextIOWrapper(tar.extractfile(member), "utf-8")]

    def test_byte_to_register(self):
        links = [r for r in self.table("links.tsv") if any("BITP+0x60.entry+0" in c for c in r) and any("0x419ed8" in c for c in r)]
        self.assertTrue(links)                                # the table itself has the link that is expected below
        _err, d = self.call("vbios_explain", what="0x9161")
        text = "\n".join(d["output"])
        self.assertEqual(d["evidence_status"], "found")
        self.assertIn("0x80000f90", text)
        self.assertRegex(text, r"\[T\] field:vb:BITP\+0x60\.entry\+0 affects reg:0x419ed8")
        self.assertIn("one start", d["limits"].lower())

    def test_grades_and_proven(self):
        _err, both = self.call("driver_model", item="reg:0x419ed8", limit=500)
        _err, proven = self.call("driver_model", item="reg:0x419ed8", proven=True, limit=500)
        self.assertEqual(both["evidence_status"], "found")
        self.assertLessEqual(set(proven["output"]), set(both["output"]))
        for grade in "TDEOPIBX":
            self.assertRegex(both["grades"], r"\b%s \(" % grade)

    def test_no_answer_is_not_a_wrong_answer(self):
        for name, key in (("driver_model", "item"), ("vbios_explain", "what")):
            err, d = self.call(name, **{key: "no_such_item"})
            self.assertFalse(err)
            self.assertEqual(d["evidence_status"], "not_found", d)
            self.assertIn("580.178.04" if name == "driver_model" else "GTX 750 Ti", d["scope"])
            self.assertEqual(d["asked"], "no_such_item")
            self.assertNotIn("output", d)

    def test_part_of_a_name_gives_candidates(self):
        _err, d = self.call("driver_model", item="_nv0003")
        self.assertEqual(d["evidence_status"], "partial")
        self.assertGreater(len(d["candidates"]), 1)

    def test_long_answer_has_pages(self):
        _err, d = self.call("driver_model", item="reg:0x419ed8", limit=1)
        self.assertEqual((len(d["output"]), d["next_offset"]), (1, 1))
        _err, rest = self.call("research_job", action="status", job=d["job"], offset=1, limit=500)
        self.assertEqual(rest["lines"], d["lines"])
        self.assertEqual(len(rest["output"]) + 1, d["lines"])

    def test_model_is_unpacked_once(self):
        a = nvx.model_folder()
        before = os.stat(os.path.join(a, "model.sqlite")).st_mtime_ns
        self.assertEqual((nvx.model_folder(), os.stat(os.path.join(a, "model.sqlite")).st_mtime_ns), (a, before))
        self.assertEqual(os.listdir(os.path.dirname(a)), [os.path.basename(a)])


if __name__ == "__main__":
    unittest.main()
