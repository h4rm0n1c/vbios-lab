"""The power counter calculator (power_counter.py): words against the PMU firmware's own results, fields, refusals."""
import json, os, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import power_counter as pc   # noqa: E402

VECTORS = json.load(open(os.path.join(ROOT, "regress", "power-counter.json")))
# scale, shift and leakage current of each PMU image; found by comparing the code with GM107's
CODE = {"GM107": (0x12138, 0x12185, 0x1493f), "GM200": (0x160a9, 0x160f6, 0x18803), "GP100": (0x10c9e, 0x10ceb, 0x13501),
        "GP104": (0x1a582, 0x1a5cf, 0x1d5df)}


def entry(kind=5, instance=0, current=0, window=0x14, mode=3, leak=0, scale=1, extra=b"\0" * 8):
    return bytes([2, kind | instance << 4, current, 0, 0, window, 0, 0, 0, mode << 4, 0, leak, scale]) + extra

def board(*entries, equation=None, variables=()):
    rows = [{"class": 2, **pc.sensor(e)} for e in entries]
    return {"power_sensors": {"status": "decoded", "version": 0x20, "entries": rows},
            "power_leakage": {"status": "decoded", "entries": [
                equation or {"type": 2, "word1": 4096, "dwords_5_9_13": [913, 0x3e58, 0x1068], "d17": 0xffffa636},
                {"type": 3, "d5": 980000, "d9": 0x409f, "d13_low16": 833, "d13_high16": 108}]},
            "voltage_map": {"variables": list(variables)}}

def words(reply, n=0):
    return {int(r["address"], 16): int(r["value"], 16) for r in reply["counters"][n]["registers"]}

PASCAL = {"type": 5, "word1": 4096, "dwords_5_17": [913, 0x3e58, 0x1068, 0xffffa636], "d21_low16": 2}
FUSES = [{"name": "fuse", "fuse_id": 9, "scale_raw": 204800, "offset_raw": 0}, {"name": "fuse", "fuse_id": 11, "scale_raw": 204800, "offset_raw": 0},
         {"name": "sum", "variables": [0, 1]}]


class Arithmetic(unittest.TestCase):
    def test_scale_and_shift_are_the_firmwares(self):
        for v in VECTORS["scale"]:
            k = pc.per_square_volt(*v["fit"])
            self.assertEqual((k, pc.shift(k, v["current"])), (v["k"], v["shift"]))
            for uv, f in v["factor"].items():
                self.assertEqual(pc.scale(k, int(uv), v["current"]) << v["shift"] >> 12 & 0xff, f)

    def test_leakage_is_the_firmwares(self):
        self.assertGreater(len(VECTORS["leakage"]), 20)
        for v in VECTORS["leakage"]:
            self.assertEqual(pc.leakage(v["eq"], v["iddq"], v["uv"], v["t"], v["current"]), v["value"], v)

    def test_each_firmware_image_gives_the_same_results(self):
        import falcon_call as fc, pmu_images
        for chip, (scale, shift, leak) in CODE.items():
            with self.subTest(chip=chip):
                try:
                    loaded = fc.load(chip, pmu_images.image_of(chip))
                except (RuntimeError, OSError) as error:
                    self.skipTest("stock object or envytools not configured: %s" % error)
                cpu = fc.CallFalcon(loaded["rows"], loaded["dmem"])
                def call(at, regs, memory):
                    cpu.stack, cpu.call_frames, cpu.outcome, cpu.undefined = [], [], None, set(range(16)) - set(regs)
                    for a, v in enumerate(memory): cpu.supply(0x300000 + 4 * a, (v & 0xffffffff).to_bytes(4, "little"))
                    for r, v in regs.items(): cpu.regs[r] = v & 0xffffffff
                    cpu.sp = fc.STACK_TOP
                    fc.Falcon.write(cpu, cpu.sp - 4, 32, fc.RETURN_TO, at)
                    cpu.sp -= 4
                    stopped = cpu.run(start=at, budget=60000)
                    self.assertEqual(cpu.pc, fc.RETURN_TO, stopped["reason"])
                    return cpu.regs[10]
                for v in VECTORS["scale"]:
                    regs = {10: 0x300000, 11: 0x1000, 12: v["current"]}
                    self.assertEqual(call(shift, regs, (0, v["k"], 1300000)) & 0xff, v["shift"])
                    for uv in map(int, v["factor"]):
                        self.assertEqual(call(scale, {**regs, 13: uv}, (0, v["k"], 1300000)), pc.scale(v["k"], uv, v["current"]))
                for v in VECTORS["leakage"][::3]:
                    k0, k1, k2, k3, eff = v["eq"]
                    call(leak, {10: 0x300000, 11: v["uv"], 12: v["iddq"], 13: v["t"], 14: 0x300100}, (1 << 16, eff, k0, k1, k2, k3))
                    ma = int.from_bytes(cpu.dmem[0x300100:0x300104], "little")
                    self.assertEqual(pc.mul(ma, eff), pc.leakage(v["eq"], v["iddq"], v["uv"], v["t"], 1), v)


class Words(unittest.TestCase):
    def test_gm107_words_of_the_captured_card(self):
        """GTX 750 Ti, stock 580.178.04 (docs/power-counter.md): the words that hold no value of the chip."""
        w = words(pc.words(board(entry()), "GM107", 1050, 45.5625, leakage_ma=1500))
        self.assertEqual(w, {0x20154: 0xb000000e, 0x202e8: 0x800 | 153, 0x20270: 0x600000, 0x202b0: 0x600000, 0x20170: 0,
                             0x20190: 0, 0x201c0: 0, 0x201f0: 0, 0x202f4: 903})

    def test_pascal_words(self):
        """Configuration and extra words by _nv059273rm; the leakage current is a sum of two fuse fields."""
        extra = (0x1ff | 5 << 9 | 0x101 << 12 | 3 << 21).to_bytes(4, "little") + (0x12 | 1 << 9 | 8 << 12).to_bytes(4, "little")
        b = board(entry(kind=6, instance=2, current=1, window=0x17, mode=1, extra=extra), equation=PASCAL, variables=FUSES)
        r = pc.words(b, "GP107", 1050, 45.5625, fuses={9: 10, 11: 20})
        w = words(r)
        self.assertEqual((w[0x2015c], w[0x20360], w[0x2036c]), (0xa2000017, 0x310151ff, 0x81012))
        self.assertNotIn(0x20278, w)
        self.assertEqual(w[0x202fc], words(pc.words(b, "GP107", 1050, 45.5625, leakage_ma=1500))[0x202fc])
        self.assertEqual(r["counters"][0]["value_register"], {"address": "0x020338", "mask": "0x000fffff", "unit": "mA"})
        self.assertEqual(r["counters"][0]["leakage_fuse_fields"], [9, 11])

    def test_pascal_without_extra_words(self):
        """Bit 25 stays 0: the configuration words of four Tesla P100 counters, two cards under stock (apollo-mg, P100_POINTS)."""
        for instance, window, want in ((0, 0x17, 0xb0000017), (1, 0x08, 0xb0000008)):
            b = board(entry(kind=6, instance=instance, current=1, window=window), equation=PASCAL, variables=FUSES)
            w = words(pc.words(b, "GP100", 700, 30))
            self.assertEqual((w[0x20154 + 4 * instance], w[0x20358 + 4 * instance]), (want, 0))

    def test_the_reply_does_not_repeat_the_leakage_current(self):
        for given in ({"leakage_ma": 1237}, {"fuses": {9: 1237}}):
            self.assertNotIn("1237", json.dumps(pc.words(board(entry()), "GM107", 1050, 40, **given)))

    def test_without_a_leakage_current_only_that_word_is_missing(self):
        r = pc.words(board(entry()), "GM107", 1050, 40)["counters"][0]
        self.assertIn("fuse field 9", r["leakage_refused"])
        self.assertEqual(len(r["registers"]), 8)

    def test_refusals(self):
        for b, family, text in ((board(entry()), "GV100", "derived for"), (board(entry(kind=6)), "GM107", "device type"),
                                (board(entry(window=5)), "GM107", "window code"), (board(entry(window=28)), "GM107", "window code"),
                                (board(entry(instance=2)), "GM107", "instance"), (board(entry(scale=0)), "GM107", "scale equation"),
                                (board(entry(leak=9)), "GM107", "leakage equation"), (board(), "GM107", "no power counter")):
            with self.assertRaisesRegex(pc.Refused, text):
                pc.words(b, family, 1000, 40, leakage_ma=1000)
        pc.words(board(entry(instance=2)), "GM206", 1000, 40, leakage_ma=1000)
        for mv, t, ma in ((0, 40, 1), (1000, 400, 1), (1000, 40, 0), (1000, 40, -5), (float("nan"), 40, 1), (1000, 40, float("nan"))):
            with self.assertRaises(pc.Refused): pc.words(board(entry()), "GM107", mv, t, leakage_ma=ma)


class Tool(unittest.TestCase):
    def test_malformed_fuses_are_refused(self):
        from tools_power_counter import t_power_counter
        for fuses in ({"nine": 1}, {None: 1}, {1.5: 1}, {"9": "1"}, {"9": -1}, {"9": True}, [9]):
            r = t_power_counter("none.rom", 1000, 40, fuses=fuses)
            self.assertEqual(r["evidence_status"], "not_available", fuses)
            self.assertIn("whole numbers", r["reason"])


class Sensing(unittest.TestCase):
    def kind(self, *entries, version=0x20, **more):
        return pc.power_sensing({"power_sensors": {"status": "decoded", "version": version, "entries": list(entries)}}, "Maxwell1")

    def test_kinds(self):
        chip = {"class": 1, "device": {"type": 0x4e, "type_name": "INA3221", "address_7bit": 64}}
        counter, skipped = {"class": 2, **pc.sensor(entry())}, {"class": 0}
        self.assertEqual([self.kind(*e)["kind"] for e in ((chip, skipped), (counter,), (skipped, chip, counter), (skipped,), ({"class": 3},))],
                         ["sensor chip", "counter", "both", "none", "unknown"])
        r = self.kind(chip, counter)
        self.assertEqual((r["sensor_chips"][0]["chip"], r["counters"][0]["device_name"]), ("INA3221", "BA12HW"))

    def test_a_table_of_version_0x10(self):
        ina219 = {"type": 0x4c, "type_name": "INA219", "address_7bit": 72}
        used = {"byte1": 255, "skipped_by_r470": False, "device": ina219, "shunt_raw": 5}
        no_sensor = {"byte1": 1, "skipped_by_r470": False, "device": {"type": 1}, "note": "no sensor"}
        r = self.kind({"byte1": 0, "skipped_by_r470": True}, used, no_sensor, version=0x10)
        self.assertEqual((r["kind"], r["sensor_chips"], r["unused_entries"]),
                         ("sensor chip", [{"index": 1, "chip": "INA219", "address_7bit": 72}], 2))
        self.assertEqual(self.kind(no_sensor, version=0x10)["kind"], "none")

    def test_a_missing_table_is_not_an_answer(self):
        r = pc.power_sensing({"power_sensors": {"status": "refused", "reason": "bad"}}, "Pascal")
        self.assertEqual(r["status"], "absent")
        self.assertNotIn("kind", r)


class Qualification(unittest.TestCase):
    def test_every_tool_has_a_transport_check(self):
        # The release qualification calls each tool over MCP; a tool without an entry there stops it at its last part.
        import mcp_server
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "qualify", "transport.json")
        with open(path) as f:
            self.assertEqual(set(json.load(f)["tools"]), set(mcp_server.TOOLS))


if __name__ == "__main__":
    unittest.main()
