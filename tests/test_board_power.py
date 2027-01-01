"""The board power calculator (board_power.py): values against the PMU firmware's own results and real cards, and NVML's rule."""
import copy, os, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import struct   # noqa: E402
import board_power as bp, pwrpolicy, pwrtables   # noqa: E402

SENSOR, SUM, FIXED, STATES = 1, 2, 3, 4


def topology(version, channels, relationships, header=b""):
    """channels: (type, rail, microvolts, slope, offset, dword 14, dword 18); relationships: (type, channel, factor)"""
    head = bytes([version, 6 + len(header), 18 if version < 0x20 else 22, len(channels), 6, len(relationships)]) + header
    body = b""
    for t, rail, uv, slope, offset, d14, d18 in channels:
        body += struct.pack("<2B2IiI", t, rail, uv, slope, offset, d14) + (struct.pack("<I", d18) if version >= 0x20 else b"")
    return pwrtables.power_topology(head + body + b"".join(struct.pack("<2Bi", *r) for r in relationships), 0)

def decoded(t, policy=0x30, hide=False, project=None, build=None):
    return {"power_topology": t, "power_policy": {"status": "decoded", "version": policy, "header": {"hide_board_power": hide}},
            "bit": {"i": {"fields": {"board_project": project, "build_number": build}}},
            "power_sensors": {"status": "decoded", "entries": []}}

def run(t, readings=None, pstate=None, family="GP104", generation="Pascal", **kw):
    return bp.board_power(decoded(t, **kw), family, generation, readings, pstate)

def mw(r):
    return [c.get("mw") for c in r["channels"]]

def sample(mw, ma, mv):
    return {"mw": mw, "ma": ma, "mv": mv}

def plain(rail, *pair, t=SENSOR, slope=4096, offset=0, uv=12000000):
    return (t, rail, uv, slope, offset, pair[0] | pair[1] << 8, 0)

M10 = topology(0x10, [plain(0xf6, 0, 0, slope=0x104a, offset=-460), plain(0xf9, 0, 1, slope=0x104e, offset=-460),
                      plain(0xf5, 0, 1, t=SUM, offset=6000), plain(1, 2, 2, t=SUM)], [(1, 0, 4096), (1, 1, 4096), (1, 0, 0xccd)])


class Table1(unittest.TestCase):
    def test_a_tesla_m10_is_as_in_the_replies_of_the_driver(self):
        """Control 0x2080a613 of stock 580.196.07 on dies of two Tesla M10: channels 0 and 1, the board and the rail."""
        t = copy.deepcopy(M10)
        for c in t["channels"][:2]: c.update(power_slope=1.0, power_offset_mw=0)          # the reply has the channels after slope and offset
        for first, second, board, rail in ((4157, 6642, 16799, 3326), (3860, 6647, 16507, 3088), (4360, 6751, 17111, 3488),
                                           (1532, 935, 8467, 1226), (1483, 886, 8369, 1186), (1285, 937, 8222, 1028)):
            r = run(t, {"0.0": first, "0.1": second}, family="GM107", generation="Maxwell1")
            self.assertEqual((mw(r), r["board_power"]), ([first, second, board, rail], {"mw": board}))

    def test_slope_and_offset_act_on_the_power(self):
        self.assertEqual(mw(run(M10, {"0.0": 1956, "0.1": 1368}, family="GM107", generation="Maxwell1")), [1531, 934, 8465, 1225])
        t = topology(0x10, [plain(0xf6, 0, 0), plain(0xf9, 0, 1), plain(0xf5, 0, 1, t=SUM)], [(1, 0, 4096), (1, 1, -4096)])
        self.assertEqual(run(t, {"0.0": 1, "0.1": 2}, family="GM107", generation="Maxwell1")["board_power"], {"mw": 0})
        t = topology(0x10, [plain(0xf6, 0, 0), plain(0xf9, 0, 1), plain(0xf5, 0, 1, t=SUM)], [(1, 0, 4096), (1, 1, 4096)])
        r = run(t, {"0.0": 0xffffffff, "0.1": 0xffffffff}, family="GM107", generation="Maxwell1")
        self.assertIn("32 bits", r["board_power"]["no_value"])
        self.assertEqual(mw(run(M10, {"0.0": 100, "0.1": 0}, family="GM107", generation="Maxwell1")), [0, 0, 6000, 0])


class Table2(unittest.TestCase):
    def test_a_sensor_row_corrects_the_current(self):
        """Results of the PMU function of stock 580.178.04, run offline."""
        for slope, offset, s, want in ((0x0fe0, -100, (50000, 4150, 12048), (48409, 4018)), (0x1000, 400, (81234, 6740, 12052), (86051, 7140)),
                                       (0x1000, 217, (9000, 750, 12000), (11604, 967)), (0x1000, -750, (6000, 500, 12000), (0, 0)),
                                       (0x1aab, 0, (40000, 3333, 12001), (66666, 5555))):
            r = run(topology(0x20, [plain(0xf5, 0, 0, slope=slope, offset=offset)], []), {"0.0": sample(*s)})
            self.assertEqual(r["board_power"], sample(*want, s[2]))

    def test_a_sum_corrects_the_current_of_its_sums(self):
        readings = {"0.0": sample(50000, 4150, 12048), "0.1": sample(9000, 750, 12000)}
        for slope, offset, want in ((0x1000, 0, (55609, 4618, 12042)), (0x1000, 400, (60427, 5018, 12042)), (0x0fe0, -100, (53972, 4482, 12042))):
            t = topology(0x20, [plain(0xf6, 0, 0, slope=0x0fe0, offset=-100), plain(0xf9, 0, 1), plain(0xf5, 0, 1, t=SUM, slope=slope, offset=offset)],
                         [(1, 0, 4096), (1, 1, 0xccd)])
            self.assertEqual(run(t, readings)["board_power"], sample(*want))

    def test_a_sum_below_zero_or_without_current_has_no_power(self):
        for first, second, offset, want in (((12000, 1000, 12000), (6000, 500, 12000), 0, (0, 0, 0)), ((12000, 1000, 12000), (6000, 500, 12000), 400, (0, 400, 0)),
                                            ((12000, 1000, 12000), (5500, 1100, 5000), 0, (0, 100, 0)), ((5000, 1000, 5000), (12000, 1000, 12000), 400, (0, 400, 0))):
            t = topology(0x20, [plain(0xf6, 0, 0), plain(0xf9, 0, 1), plain(0xf5, 0, 1, t=SUM, offset=offset)], [(1, 0, -4096), (1, 1, 4096)])
            self.assertEqual(run(t, {"0.0": sample(*first), "0.1": sample(*second)})["board_power"], sample(*want))

    def test_estimates(self):
        """PMU 0x1caf0 and 0x1caaa of the GP104 image, run offline; P5 and P0 as on a GTX 1050."""
        t = topology(0x20, [(STATES, 0xf5, 3300000, 0, 0, 10 | 1700 << 8, 15 | 3230 << 8)], [])
        for p, want in (("P0", (3230, 1000)), ("P4", (3230, 1000)), ("P5", (1700, 1000)), ("P8", (1700, 1000))):
            self.assertEqual(run(t, pstate=p)["board_power"], sample(*want, 3300))
        t = topology(0x20, [(STATES, 0xf5, 12000000, 0, 0, 10 | 23916 << 8, 13 | 23917 << 8)], [])
        self.assertEqual(run(t, pstate="P5")["board_power"], sample(23916, 2000, 12000))
        self.assertEqual(run(t, pstate="P1")["board_power"], sample(0, 0, 12000))                  # faster than both
        self.assertIn("P-state", run(t)["board_power"]["no_value"])
        t = topology(0x20, [plain(0xf5, 0, 0, t=FIXED, offset=1152, uv=3300000)], [])
        self.assertEqual(run(t)["board_power"], sample(3802, 1152, 3300))

    def test_the_faster_state_first_is_refused(self):
        t = topology(0x20, [(STATES, 0xf5, 3300000, 0, 0, 15 | 1700 << 8, 10 | 3230 << 8)], [])
        self.assertIn("refuses", run(t, pstate=0)["board_power"]["no_value"])


class Refusals(unittest.TestCase):
    def test_what_the_firmware_reading_does_not_cover(self):
        rows = [plain(0xf6, 0, 0), plain(0xf9, 0, 1), plain(0xf5, 0, 1, t=SUM)]
        rel = [(1, 0, 4096), (1, 1, 4096)]
        both = {"0.0": sample(1000, 100, 10000), "0.1": sample(2000, 200, 10000)}
        self.assertEqual(run(topology(0x20, rows, rel), both)["board_power"], sample(3000, 300, 10000))
        for change, word in ((lambda t: t["channels"][1].update(type=5), "type 5"), (lambda t: t["channels"][1].update(type=2, relationship_range=[0, 0]), "sum of a sum"),
                             (lambda t: t["relationships"][1].update(type=2), "relationship type 2"), (lambda t: t["relationships"][1].update(channel_index=9), "not in use"),
                             (lambda t: t["channels"][2].update(relationship_range=[1, 0]), "empty"), (lambda t: t["channels"][1].update(power_slope=1.0), "slope and offset on the power")):
            t = topology(0x20, rows, rel); change(t)
            self.assertIn(word, run(t, {"0.0": both["0.0"]} if word in ("type 5", "sum of a sum") else both)["board_power"]["no_value"])

    def test_missing_readings(self):
        t = topology(0x20, [plain(0xf6, 0, 0), plain(0xf9, 0, 1, offset=5), plain(0xf5, 0, 1, t=SUM)], [(1, 0, 4096), (1, 1, 4096)])
        r = run(t)
        self.assertEqual([(i["reading"], i["needed_for_board_power"]) for i in r["inputs"]], [("0.0", True), ("0.1", True)])
        self.assertIn("sensor 0, input 0", r["board_power"]["no_value"])
        self.assertEqual(mw(run(t, {"0.0": 7, "0.1": 7})), [7, None, None])                        # a sum needs the current, an offset too
        for bad in ({"0.2": 1}, {"x": 1}, {"0.0": -1}, {"0.0": True}, {"0.0": {"ma": 1}}, {"0.0": 1.5}, [1]):
            with self.assertRaises(bp.Refused): run(t, bad)
        for bad in ("P16", "x", True, -1):
            with self.assertRaises(bp.Refused): run(t, pstate=bad)

    def test_no_estimate_for_chips_that_were_not_read(self):
        t = topology(0x20, [plain(0xf5, 0, 0, t=FIXED, offset=1152, uv=3300000)], [])
        self.assertIn("not read", run(t, family="GV100", generation="Volta")["board_power"]["no_value"])
        with self.assertRaises(bp.Refused): run(t, family="GK104", generation="Kepler")


class Shown(unittest.TestCase):
    T = topology(0x20, [plain(0xf5, 0, 0)], [])

    def state(self, t=None, family="GP107", generation="Pascal", **kw):
        return bp.summary(decoded(t or self.T, **kw), generation, family)["nvidia_smi_power"]

    def test_the_checks_of_nvml(self):
        self.assertEqual(self.state(), "shown")
        self.assertEqual(self.state(hide=True), "not shown")
        self.assertEqual(self.state(hide=True, policy=0x20), "shown")                               # NVML asks only from version 0x30
        self.assertEqual(self.state(topology(0x20, [plain(1, 0, 0)], [])), "not shown")
        self.assertEqual(self.state(generation="Kepler"), "not known")
        self.assertEqual(self.state({"status": "refused", "reason": "bad"}), "not known")

    def test_the_generation_names_are_those_of_the_decoder(self):
        import catalogue
        for family in ("GM107", "GM108", "GM200", "GM204", "GM206", "GP100", "GP102", "GP107", "GV100"):
            self.assertEqual(bp.summary(decoded(self.T), catalogue.generation_of(family), family)["nvidia_smi_power"], "shown")

    def test_the_boards_that_the_driver_changes(self):
        old = {"project": "G210-0000", "build": 0x01582e60}
        self.assertEqual(self.state(**old), "not shown")
        self.assertEqual(self.state(family="GP106", **old), "shown")
        self.assertEqual(self.state(project="G210-0000", build=0x01582e61), "shown")
        self.assertEqual(self.state(project="G212-0502", build=0x015d3b1a), "not shown")
        self.assertEqual(self.state(project="G212-0503", build=0x015d3b1a), "shown")

    def test_header_bit(self):
        for size, byte, want in ((0x26, 1, True), (0x26, 2, False), (0x25, 1, None)):
            image = bytearray(size + 0x2e); image[:4] = bytes([0x30, size, 0x2e, 1]); image[0x25] = byte
            h = pwrpolicy.power_policy(bytes(image), 0)["header"]
            self.assertEqual(h.get("hide_board_power"), want)
            self.assertEqual([x for x in h["unknown"] if x[0] == 0x25 and x[2]], [[0x25, 1, 2]] if byte == 2 else [])

    def test_two_sensors_are_flagged(self):
        t = topology(0x20, [plain(0xf6, 0, 0), plain(0xf9, 1, 0), plain(0xf5, 0, 1, t=SUM)], [(1, 0, 4096), (1, 1, 4096)])
        s = bp.summary(decoded(t), "Maxwell2", "GM200")
        self.assertEqual(s["board_power_sensors"], [0, 1]); self.assertIn("2 sensors", s["flag"])
        self.assertNotIn("flag", bp.summary(decoded(self.T), "Pascal", "GP107"))


class Tool(unittest.TestCase):
    def test_a_refusal_is_a_reply(self):
        from unittest import mock
        import mcp_server, tools_board_power
        with mock.patch.object(mcp_server, "image_path", lambda p: p), mock.patch.object(bp, "from_file", side_effect=bp.Refused("no")):
            self.assertEqual(tools_board_power.t_board_power("x"), {"evidence_status": "not_available", "reason": "no"})


if __name__ == "__main__":
    unittest.main()
