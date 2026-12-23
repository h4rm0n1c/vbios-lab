"""PMU memory scripts (memseq.py)."""
import contextlib, io, json, os, random, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import memseq as m   # noqa: E402

FIXTURE = os.path.join(ROOT, "regress", "memseq-p40.json")
P40 = dict(m.read(FIXTURE))
SMALL = [(0x20, [1, 0]), (0x21, [0x9a0200, 1, 0x9a0300, 2]), (0x2e, [1000]), (0, [0x20000]), (1, [0x137390]), (0x15, [0x20000, 0xfa00]),
         (0x20, [0, 0]), (0x16, [0])]

def tmp(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False); f.write(text); f.close()
    return f.name

def trace(words, base=0x380800200000, t=10.0, order=None, step=1e-5):
    rows = [(base + 8 * i, words[2 * i] | (words[2 * i + 1] if 2 * i + 1 < len(words) else 0) << 32) for i in range((len(words) + 1) // 2)]
    if order: order.shuffle(rows)
    return ["W 8 %.6f 5 0x%x 0x%x 0x0 0" % (t + step * i, a, v) for i, (a, v) in enumerate(rows)]


class Format(unittest.TestCase):
    def test_round_trip_and_size(self):
        self.assertEqual({n: (len(s), 4 * len(m.encode(s)), m.result_bytes(s)) for n, s in P40.items()},
                         {"INIT": (35, 640, 48), "UP": (62, 1264, 48), "DOWN": (41, 1068, 48)})
        for s in P40.values():
            self.assertEqual(m.decode(m.encode(s)), s); self.assertEqual(m.check(s), [])

    def test_malformed_words_are_refused(self):
        w = m.encode(SMALL)
        for bad in (w[:-1], [0] + w, w[:3] + [0xffff0021] + w[4:]):
            with self.assertRaises(m.Refused): m.decode(bad)

    def test_check_names_the_problem(self):
        self.assertIn("no end step", m.check(SMALL[:-1])[0])
        self.assertIn("0x36", m.check(SMALL[:1] + [(0x36, [0])] + SMALL[1:])[0])
        self.assertIn("pairs", m.check([(0x21, [1])] + SMALL)[0])
        self.assertEqual(m.check(SMALL + SMALL[:2]), ["2 steps after the end step 7: they do not run"])

    def test_malformed_steps_are_refused_and_steps_after_the_end_do_not_count(self):
        for bad in ((0x15, [1]), (0x21, [1, 2, 3]), (0x00, [])):
            with self.assertRaisesRegex(m.Refused, "step 1"): m.writes(SMALL[:1] + [bad] + SMALL[1:])
        self.assertEqual(m.writes(SMALL + [(0x21, [9, 9])]), m.writes(SMALL))

    def test_poll_uses_the_last_value_and_register(self):
        polls = [e for e in m.events(P40["UP"]) if e["do"] == "poll"]
        self.assertEqual((polls[0]["register"], polls[0]["mask"], polls[0]["value"]), (0x137390, 0x20000, 0x20000))
        self.assertEqual((polls[3]["register"], polls[3]["mask"], polls[3]["value"], polls[3]["timeout_ns"]), (0x904974, 0xf, 0, 500000))


class Sources(unittest.TestCase):
    def read(self, text):
        path = tmp(text)
        try: return m.read(path)
        finally: os.unlink(path)

    def test_trace_without_an_address_and_out_of_order(self):
        rng = random.Random(1)
        lines = trace(m.encode(P40["INIT"]), order=rng) + ["W 8 10.5 5 0x380800016538 0x12345678 0x0 0"] + trace(m.encode(P40["UP"]), t=11.0, order=rng)
        self.assertEqual([s for _, s in self.read("\n".join(lines))], [P40["INIT"], P40["UP"]])

    def test_a_half_written_script_is_not_reported(self):
        self.assertEqual(len(m.from_trace(trace(m.encode(P40["UP"]))[:-1])), 0)
        lines = trace(m.encode(P40["UP"]))
        late = [x.replace(" 10.", " 10.", 1) for x in lines]
        head, tail = late[60:], ["W 8 10.004000 " + " ".join(x.split()[3:]) for x in late[:60]]
        self.assertEqual([s for _, s in m.from_trace(head + tail)], [P40["UP"]])

    def test_two_whole_scripts_in_one_buffer_are_both_reported(self):
        lines = trace(m.encode(P40["INIT"])) + trace(m.encode(P40["UP"]), t=10.01)
        self.assertEqual([s for _, s in m.from_trace(lines)], [P40["INIT"], P40["UP"]])

    def test_a_script_completed_by_old_words_is_marked(self):
        lines = trace(m.encode(P40["UP"]))
        part = [(n, s) for n, s in m.from_trace(lines + trace(m.encode(P40["UP"][:-9] + [(0x2e, [77])] + P40["UP"][-8:]), t=11.0)[:-4])]
        self.assertEqual(part[0][1], P40["UP"]); self.assertEqual(len(part), 2); self.assertRegex(part[1][0], r"\+old\d+$")
        same = m.from_trace(lines + ["W 4 11.0" + lines[5][len("W 8 10.000050"):].replace(lines[5].split()[5], hex(int(lines[5].split()[5], 16) & 0xffffffff))])
        self.assertEqual([s for _, s in same], [P40["UP"]])

    def test_ordinary_writes_are_not_a_script(self):
        rng = random.Random(2)
        self.assertEqual(m.from_trace(trace([rng.getrandbits(32) for _ in range(4000)])), [])

    def test_listing_and_source(self):
        listing = "  1.0 @77 cmd q0 unit 0x02 seq 0x18\n      script after a 6-word head:\n" + "".join("        %s\n" % x for x in (
            "op20(0x1, 0x0)", "[0x10f200]=0x00000001", "delay(1000)", "op00(0x2)", "op01(0x137390)", "op15(0x2, 0xfa00)", "op16(0x0)"))
        (name, s), = self.read(listing)
        self.assertEqual((name, s[1], s[-1]), ("@77", (0x21, [0x10f200, 1]), (0x16, [0])))
        words = m.encode(SMALL)
        src = "pub const A: [u32; %d] = [%s];\nconst B: [u32; 2] = [1, 2];" % (len(words), ", // x 0x5\n".join("0x%04x_%04x" % (w >> 16, w & 0xffff) for w in words))
        self.assertEqual(self.read(src), [("A", SMALL)])
        self.assertEqual(self.read("/* " + src.replace(" A:", " OLD:") + " */\n" + src), [("A", SMALL)])

    def test_nothing_found_is_an_error(self):
        with self.assertRaisesRegex(m.Refused, "no memory script"): self.read("hello")
        for bad in ("{not json", '{"scripts": [[1, 2]]}', '{"A": [[1]]}'):
            with self.assertRaisesRegex(m.Refused, "JSON"): self.read(bad)
        with self.assertRaisesRegex(m.Refused, "INIT, UP, DOWN"): m.pick(FIXTURE)


class Compare(unittest.TestCase):
    def test_maxwell_and_pascal_names_join(self):
        other = [(op, [0x10f000 | x & 0xfff if x >> 12 == 0x9a0 else x for x in a]) for op, a in SMALL]
        self.assertEqual({r[0] for r in m.align(SMALL, other)}, {"="})
        rows = m.align(SMALL, SMALL[:2] + SMALL[3:])
        self.assertEqual([(k, x["do"]) for k, x, _ in rows if k != "="], [("-", "delay")])

    def test_state_keeps_the_value_across_scripts(self):
        rows = [r for r in m.states([("UP", P40["UP"]), ("DOWN", P40["DOWN"])]) if r["register"] == 0x9a033c]
        self.assertEqual([(r["script"], r["before"], r["after"], r["changed"]) for r in rows],
                         [("UP", None, 0x4001ff, None), ("DOWN", 0x4001ff, 0x4007ff, 0x600)])

    def test_label_against_the_image(self):
        import mcp_server
        try: rom = mcp_server.image_path("e0a79d1f36572f77")
        except (OSError, ValueError): rom = ""
        if not os.path.isfile(rom): self.skipTest("Tesla P40 image not in VBIOSLAB_INDEX")
        ev, n = m.label(P40["UP"], rom, 0, 3615)
        self.assertEqual((n["equal"], n["differs"]), (17, 0))
        wrong = [(op, [x ^ 1 if a[k - 1] == 0x9a0290 and k else x for k, x in enumerate(a)]) for op, a in P40["UP"]]
        self.assertEqual(m.label(wrong, rom, 0, 3615)[1]["differs"], 1)

    def test_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.assertEqual(m.main(["diff", FIXTURE + "#UP", FIXTURE + "#DOWN", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["a"], "UP")
        with contextlib.redirect_stderr(io.StringIO()): self.assertEqual(m.main(["show", FIXTURE]), 1)


class Malformed(unittest.TestCase):
    def test_list_shows_the_problems_and_show_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "odd.json")
            with open(path, "w") as f: json.dump({"A": [[32, [1, 0]], [33, [100]], [22, [0]]]}, f)
            out = io.StringIO()
            with contextlib.redirect_stdout(out): code = m.main(["list", path])
            self.assertEqual(code or 0, 0); self.assertIn("step 1: a write step needs register and value pairs", out.getvalue())
            with self.assertRaises(m.Refused): m.writes([(33, [100])])


class Interpreter(unittest.TestCase):
    """Needs the stock object and envytools, as falcon-call does."""
    def run_or_skip(self, *a, **k):
        try: return m.execute(*a, **k)
        except (OSError, RuntimeError, ValueError) as x:
            if isinstance(x, m.Refused): raise
            self.skipTest("stock PMU image not available: %s" % x)

    def test_captured_scripts_are_accepted(self):
        for name, s in P40.items():
            r = self.run_or_skip(s)
            self.assertTrue(r["accepted"], r["reason"]); self.assertEqual(r["script_writes"], r["script_writes_done_in_order"], name)
            self.assertEqual((r["polls"], r["poll_reads"]), (sum(e["do"] == "poll" for e in m.events(s)),) * 2, name)

    def test_broken_scripts_are_refused(self):
        s = P40["INIT"]
        for steps, size, pc in ((s[:-1], None, "0x12982"), (s, 0, "0x12982"), (s, 0x2c, "0x12982"),
                                (s[:3] + [(0x21, [0x10a250, 1])] + s[3:], None, "0x26c3"), (s[:3] + [(0x21, [0x9a0200])] + s[3:], None, "0x1290d")):
            r = self.run_or_skip(steps, size)
            self.assertEqual((r["accepted"], r["pc"]), (False, pc))


if __name__ == "__main__":
    unittest.main()
