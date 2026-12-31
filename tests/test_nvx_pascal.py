"""The comparison of nvx-pascal, on replies made here: no file of NVIDIA, no world."""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nvx"))
import nvx_pascal as pascal  # noqa: E402


def reply(size, *words):
    """A reply of `size` bytes with these (offset, format, value)."""
    data = bytearray(size)
    for at, form, value in words:
        struct.pack_into("<" + form, data, at, value)
    return dict(data=data.hex(), why="")


def replies():
    sensor, other = 0x10, 0x10 + 2 * 0x3dc
    return {
        "0x2080a618": reply(0x400, (4, "I", 0b100), (0x58 + 2 * 0xe4 + 8, "I", 1000), (0x58 + 2 * 0xe4 + 12, "I", 2000),
                            (0x58 + 2 * 0xe4 + 16, "I", 3000)),
        "0x2080852a": reply(0x200, (4, "I", 1), (0x38 + 8, "i", 60 * 256), (0x38 + 12, "i", 80 * 256), (0x38 + 16, "i", 90 * 256)),
        "0x2080853a": reply(0x20, (4, "I", 0b11)),
        "0x2080a610": reply(0x10 + 3 * 0x3dc, (8, "I", 0b101), (sensor, "I", 0x4e), (sensor + 0x12, "H", 1280), (sensor + 0x14, "H", 1280),
                            (sensor + 0x16, "H", 512), (sensor + 0x18, "H", 0x7407), (other, "I", 7)),
    }


def profile():
    return {"power": {"entries": [{"skipped_by_stock": True}, {"skipped_by_stock": True}, {"min": 1000, "rated": 2000, "max": 3000}]},
            "thermal_policy": {"entries": [{"index": 0, "limit_min_c": 60.0, "limit_rated_c": 80.0, "limit_max_c": 90.0}]},
            "thermal_channel": {"entries": [{"class": 1}, {"class": 1}, {"skipped_by_stock": True}]},
            "power_sensors": {"entries": [{"device": {"type": 0x4e}, "shunt_raw": [1280, 1280, 512], "config": 0x7407},
                                          {"skipped_by_stock": True}, {"class": 2}]}}


class Comparison(unittest.TestCase):
    def verdicts(self, replies, profile):
        return {name: verdict for name, verdict, _detail in pascal.compare(replies, profile)}

    def test_equal(self):
        self.assertEqual(self.verdicts(replies(), profile()),
                         dict.fromkeys(("power policy", "temperature policy", "channel mask", "INA3221 sensors"), "equal"))

    def test_a_chip_that_does_not_work_yet_is_never_equal(self):
        rows = pascal.compare(replies(), profile(), "GP107 DOES NOT WORK YET: x")
        self.assertEqual({verdict for _name, verdict, _detail in rows}, {"not usable"})
        changed = profile()
        changed["power"]["entries"][2].update(max=3001)
        self.assertEqual(pascal.compare(replies(), changed, "x")[0][1], "different")

    def test_each_table_sees_a_difference(self):
        for table, change in (("power policy", lambda p: p["power"]["entries"][2].update(max=3001)),
                              ("power policy", lambda p: p["power"]["entries"][0].clear()
                               or p["power"]["entries"][0].update(min=0, rated=0, max=0)),
                              ("temperature policy", lambda p: p["thermal_policy"]["entries"][0].update(limit_max_c=91.0)),
                              ("channel mask", lambda p: p["thermal_channel"]["entries"].pop(1)),
                              ("INA3221 sensors", lambda p: p["power_sensors"]["entries"][0]["shunt_raw"].reverse()),
                              ("INA3221 sensors", lambda p: p["power_sensors"]["entries"][0].update(config=0x6407)),
                              ("INA3221 sensors", lambda p: p["power_sensors"]["entries"].pop(2))):
            changed = profile()
            change(changed)
            got = self.verdicts(replies(), changed)
            self.assertEqual(got.pop(table), "different", table)
            self.assertEqual(set(got.values()), {"equal"}, table)

    def test_a_reply_without_entries_is_not_agreement(self):
        empty = {number: reply(len(bytes.fromhex(r["data"]))) for number, r in replies().items()}
        empty["0x2080853a"] = dict(data=None, why="status 0x40")
        rows = pascal.compare(empty, {})
        self.assertEqual({verdict for _name, verdict, _detail in rows}, {"no answer"})
        self.assertIn("status 0x40", [detail for _name, _verdict, detail in rows])


if __name__ == "__main__":
    unittest.main()
