"""The server keeps no emulator and bounded caches.

stock_gpu_hal_slot and stock_gpu_children run Unicorn in a worker process that exits and cache what it returned.
The first class needs no private input: a stand-in for the worker's Python answers, crashes, fails or hangs on
request. The second runs the real stock object over MCP and is skipped when it is not configured.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE = os.path.join(HERE, "..", "vbioslab")
sys.path.insert(0, PACKAGE)
import corpuslib  # noqa: E402
import nvoc  # noqa: E402
import registers  # noqa: E402
import stockhal  # noqa: E402

# Stands in for the Unicorn Python: the arguments are `-I nvoc.py --emulate KIND TAG...`.
FAKE_PYTHON = """#!%s
import json, os, signal, sys, time
here = os.path.dirname(os.path.abspath(__file__))
kind, tags = sys.argv[4], sys.argv[5:]
mode = open(os.path.join(here, "mode")).read()
with open(os.path.join(here, "runs"), "a") as log:
    log.write(json.dumps([kind, tags]) + "\\n")
for n, tag in enumerate(tags):
    if n and mode == "crash-after-first":
        os.kill(os.getpid(), signal.SIGKILL)
    if n and mode == "error-after-first":
        print(json.dumps({"tag": tag, "error": ["RuntimeError", "stock call failed at 0x1 (?)"]}), flush=True)
        break
    if n and mode == "sleep-after-first":
        time.sleep(60)
    record = {"words": {"0x2e0": [4096, "_nvfake"], "0x2e8": [5, None]}}
    print(json.dumps({"tag": tag, "kind": "hal", "record": record}), flush=True)
    if kind == "children":
        print(json.dumps({"tag": tag, "kind": "children", "record": {"tag": tag, "count": 0, "children": [], "chip": 1}}),
              flush=True)
""" % sys.executable

TAGS = ["GM107", "GV100"]


class WorkerAndCache(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = pathlib.Path(temp.name)
        fake = self.dir / "python"
        fake.write_text(FAKE_PYTHON)
        fake.chmod(0o755)
        (self.dir / "object").write_bytes(b"stock object A")
        env = mock.patch.dict(os.environ, {
            "VBIOSLAB_UNICORN_PYTHON": str(fake), "VBIOSLAB_STOCK_OBJECT": str(self.dir / "object"),
            "VBIOSLAB_STOCKHAL_CACHE": str(self.dir / "cache")})
        env.start()
        self.addCleanup(env.stop)
        # An emulator made in this process is the defect.
        here = mock.patch.object(nvoc, "Runner", side_effect=AssertionError("emulator made in the server process"))
        here.start()
        self.addCleanup(here.stop)
        self.mode("ok")

    def mode(self, text):
        (self.dir / "mode").write_text(text)

    def runs(self):
        log = self.dir / "runs"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def entries(self):
        return sorted((self.dir / "cache" / "gpu-hal").glob("*"))

    def test_one_worker_for_all_chips_and_none_on_repeat(self):
        first = nvoc.gpu_hal_slot("0x2e0", TAGS)
        self.assertEqual(first["tags"]["GV100"], {"function": "_nvfake", "address": "0x1000"})
        self.assertEqual(self.runs(), [["hal", TAGS]])
        self.assertEqual(nvoc.gpu_hal_slot("0x2e0", TAGS), first)
        # another slot of the same object, and a zero slot, need no emulator either
        self.assertEqual(nvoc.gpu_hal_slot("0x2e8", ["GV100"])["tags"]["GV100"], {"function": None, "address": "0x5"})
        self.assertEqual(nvoc.gpu_hal_slot(0, ["GM107"])["tags"]["GM107"], {"function": None, "address": None})
        self.assertEqual(len(self.runs()), 1)
        nvoc.gpu_hal_slot("0x2e0", ["GP102", "GM107"])
        self.assertEqual(self.runs()[1], ["hal", ["GP102"]], "only the chip that is not cached runs")

    def test_children_are_cached_and_also_answer_slots(self):
        first = nvoc.gpu_children(TAGS)
        self.assertEqual(nvoc.gpu_children(TAGS), first)
        # one key order for a new and a cached record, the one 0.9.5 answered from its cache
        self.assertEqual(list(first["tags"]["GM107"]), ["children", "chip", "count", "tag"])
        nvoc.gpu_hal_slot("0x2e0", TAGS)
        self.assertEqual(self.runs(), [["children", TAGS]])

    def test_another_stock_object_is_run_again(self):
        nvoc.gpu_hal_slot("0x2e0", TAGS)
        (self.dir / "object").write_bytes(b"stock object B")
        nvoc.gpu_hal_slot("0x2e0", TAGS)
        self.assertEqual(len(self.runs()), 2)

    def test_changed_runner_code_is_run_again(self):
        nvoc.gpu_hal_slot("0x2e0", TAGS)
        with mock.patch.object(nvoc, "_code_digest", return_value="other code"):
            nvoc.gpu_hal_slot("0x2e0", TAGS)
        self.assertEqual(len(self.runs()), 2)

    def test_failures_are_raised_and_not_stored(self):
        cases = [("error-after-first", "stock call failed at 0x1"), ("crash-after-first", "exit -9"),
                 ("sleep-after-first", "exceeded 2 s")]
        for n, (mode, text) in enumerate(cases):
            with self.subTest(mode), mock.patch.dict(os.environ, {"VBIOSLAB_GPU_RUN_TIMEOUT": "2"}):
                (self.dir / "object").write_bytes(b"object %d" % n)
                before = len(self.entries())
                self.mode(mode)
                with self.assertRaisesRegex(RuntimeError, text):
                    nvoc.gpu_hal_slot("0x2e0", TAGS)
                self.assertEqual(len(self.entries()), before + 1, "only the completed chip is stored")
                self.mode("ok")
                nvoc.gpu_hal_slot("0x2e0", TAGS)
                self.assertEqual(self.runs()[-1], ["hal", TAGS[1:]], "the failed chip runs again")

    def test_damaged_cache_files_are_not_answers(self):
        good = nvoc.gpu_hal_slot("0x2e0", ["GM107"])
        entry, = self.entries()
        text = entry.read_text()
        for damaged in (text[:len(text) // 2], "", "[]", "null", text.replace("_nvfake", "_nvother")):
            with self.subTest(damaged=damaged[:20]):
                entry.write_text(damaged)
                before = len(self.runs())
                self.assertEqual(nvoc.gpu_hal_slot("0x2e0", ["GM107"]), good)
                self.assertEqual(len(self.runs()), before + 1)
        self.assertEqual(self.entries(), [entry], "no temporary file is left")

    def test_interrupted_write_leaves_no_entry(self):
        with mock.patch.object(nvoc.os, "replace", side_effect=OSError("disk full")):
            nvoc.gpu_hal_slot("0x2e0", ["GM107"])
        self.assertEqual(self.entries(), [])

    def test_bad_requests_start_no_worker(self):
        for slot, tags in (("0x2e1", TAGS), ("0x2e0", ["NO_SUCH_CHIP"]), ("0x10000", TAGS)):
            with self.subTest(slot=slot, tags=tags), self.assertRaises(Exception) as caught:
                nvoc.gpu_hal_slot(slot, tags)
            self.assertNotIsInstance(caught.exception, AssertionError)
        self.assertEqual(self.runs(), [])


class BoundedCaches(unittest.TestCase):
    def test_file_cache_has_a_byte_limit(self):
        import hashlib
        with tempfile.TemporaryDirectory() as temp:
            records = []
            for n in range(6):
                path = os.path.join(temp, str(n))
                body = bytes([n]) * (100 if n < 5 else 500)
                pathlib.Path(path).write_bytes(body)
                records.append({"path": path, "sha256": hashlib.sha256(body).hexdigest(), "body": body})
            corpuslib._cache.clear()
            self.addCleanup(corpuslib._cache.clear)
            with mock.patch.object(corpuslib, "CACHE_BYTES", 300, create=True):
                for record in records[:3] + records[:1] + records[3:]:
                    self.assertEqual(corpuslib.file_bytes(record), record["body"])
                    self.assertLessEqual(sum(map(len, corpuslib._cache.values())), 300)
            # 0 was used again before 3 and 4 came, so 1 and 2 were dropped; 5 is larger than the limit
            self.assertEqual(set(corpuslib._cache), {records[n]["sha256"] for n in (0, 3, 4)})

    def test_nvdriver_literal_indexes_are_limited(self):
        def git(command, **_kw):
            out = command[-1].split("^")[0] + "\n" if "rev-parse" in command else ""
            return subprocess.CompletedProcess(command, 0, out, "")
        with mock.patch.object(registers, "NVDRIVER", "/nvdriver"), mock.patch.object(registers, "_nvref_cache", {}), \
                mock.patch.object(registers.subprocess, "run", side_effect=git):
            for rev in ("a", "b", "a", "c"):
                registers._nvdriver_index(rev)
            self.assertEqual([commit for commit, _ in registers._nvref_cache], ["a", "c"])


def _memory_kib(pid):
    with open(f"/proc/{pid}/status") as stream:
        fields = dict(line.split(":", 1) for line in stream)
    return sum(int(fields[key].split()[0]) for key in ("VmRSS", "VmSwap"))


@unittest.skipUnless(all(stockhal.configured().values()) and os.path.isdir("/proc/self"),
                     "stock object, Unicorn Python and nvdriver are not configured")
class RealServer(unittest.TestCase):
    """30 slot calls over MCP stdio, failed ones among them: no Unicorn in the server and flat memory."""

    def test_server_keeps_no_emulator_over_30_calls(self):
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, VBIOSLAB_STOCKHAL_CACHE=temp)
            server = subprocess.Popen([sys.executable, os.path.join(PACKAGE, "mcp_server.py")], env=env,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.addCleanup(server.wait)
            self.addCleanup(server.stdin.close)
            self.addCleanup(server.stdout.close)

            def call(n, arguments):
                request = {"jsonrpc": "2.0", "id": n, "method": "tools/call",
                           "params": {"name": "stock_gpu_hal_slot", "arguments": arguments}}
                server.stdin.write((json.dumps(request) + "\n").encode())
                server.stdin.flush()
                return json.loads(server.stdout.readline())["result"]

            good = call(0, {"slot": "0x2e0", "tags": TAGS})
            self.assertFalse(good.get("isError"), good)
            start = _memory_kib(server.pid)
            for n in range(1, 31):
                arguments = ({"slot": "0x2e0", "tags": ["NO_SUCH_CHIP"]} if n % 5 == 0 else
                             {"slot": "0x10000", "tags": TAGS} if n % 7 == 0 else
                             {"slot": hex(0x2e0 + 8 * n), "tags": [list(stockhal.ALL_TAGS)[n % 3]]})
                call(n, arguments)
            with open(f"/proc/{server.pid}/maps") as stream:
                self.assertNotIn("libunicorn", stream.read())
            self.assertLess(_memory_kib(server.pid) - start, 20 * 1024)


if __name__ == "__main__":
    unittest.main()
