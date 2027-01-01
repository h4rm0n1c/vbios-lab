"""The comparison of nvx-pascal: on stock's recorded replies to tables made here (regress/power-tables-stock.json), and on replies made here. No file of NVIDIA, no world."""
import json
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "nvx"), str(ROOT / "vbioslab"), str(ROOT / "tests")]
import nvx_pascal as pascal  # noqa: E402
import power_tables  # noqa: E402
import pwrpolicy  # noqa: E402
import pwrtables  # noqa: E402

RECORDED = json.loads((ROOT / "regress/power-tables-stock.json").read_text())


def recorded(name):
    """Stock's reply to the table `name`."""
    data = bytearray(RECORDED[name]["size"])
    for at, piece in RECORDED[name]["reply"].items():
        data[int(at, 16):int(at, 16) + len(piece) // 2] = bytes.fromhex(piece)
    return bytes(data)


def table(name):
    return getattr(power_tables, name)(*RECORDED[name].get("sizes", []))


def reply(size, *words):
    """A reply of `size` bytes with these (offset, format, value)."""
    data = bytearray(size)
    for at, form, value in words:
        struct.pack_into("<" + form, data, at, value)
    return dict(data=data.hex(), why="")


def replies():
    sensor, other, channel = 0x10, 0x10 + 2 * 0x3dc, 0x30 + 0x2c
    return {
        "0x2080a618": dict(data=recorded("version2").hex(), why=""),
        "0x2080a612": reply(0x3000, (0, "B", 1), (8, "I", 0b10), (0xc, "I", 2), (0x10, "B", 1), (0x1c + 0x13c, "B", 3), (0x1d + 0x13c, "B", 0xf5), (0x1c + 0x13c + 0xc, "I", 4096),
                            (0x1c + 0x13c + 0x10, "i", -250), (0x1c + 0x13c + 0x18, "I", 4096), (0x1c + 0x13c + 0x21, "B", 2)),
        "0x2080852a": reply(0x200, (4, "I", 1), (0x38 + 8, "i", 60 * 256), (0x38 + 12, "i", 80 * 256), (0x38 + 16, "i", 90 * 256)),
        "0x2080853a": reply(0x200, (4, "I", 0b10), (0x24, "I", 0xffffff01), (0x28, "B", 0xff), (channel + 1, "B", 3), (channel + 2, "B", 1), (channel + 0x14, "i", 256),
                            (channel + 0x18, "i", -512), (channel + 0x22, "B", 4), (channel + 0x24, "B", 2)),
        "0x2080a610": reply(0x10 + 3 * 0x3dc, (8, "I", 0b101), (sensor, "I", 0x4e), (sensor + 0x12, "H", 1280), (sensor + 0x14, "H", 1280), (sensor + 0x16, "H", 512),
                            (sensor + 0x18, "H", 0x7407), (sensor + 0x1a, "H", 0x7c), (sensor + 0x1c, "B", 23), (sensor + 0x1e, "H", 4096), (other, "I", 7)),
    }


def profile():
    primary = dict.fromkeys(("GPU_MAX", "BOARD", "MEMORY", "PWR_SUPPLY"))
    return {"power": pwrpolicy.power_policy(table("version2"), 0),
            "power_topology": {"version": 0x10, "header": {"total_board_channel_index": 1}, "relationships": [],
                               "channels": [{"skipped_by_stock": True}, {"type": 1, "kind": "sensor", "rail": 0xf5, "power_slope": 1.0, "power_offset_mw": -250, "sensor_index": 2, "provider_index": 0}]},
            "thermal_policy": {"entries": [{"index": 0, "limit_min_c": 60.0, "limit_rated_c": 80.0, "limit_max_c": 90.0}]},
            "thermal_adjustment": {"entries": [{"channel_index": 1, "scale": 1.0, "offset_c": -2.0}]},
            "thermal_channel": {"header": {"primary_channels": {"GPU_AVG": 1, **primary}},
                                "entries": [{"skipped_by_stock": True}, {"class": 1, "channel_type": "MEMORY", "location": "external", "target_gpu": 0, "flags": 4, "device_index": 2, "provider_index": 0}]},
            "power_sensors": {"entries": [{"device": {"type": 0x4e}, "shunt_raw": [1280, 1280, 512], "config": 0x7407, "mask_enable": 0x7c, "gpio_function": 23}, {"skipped_by_stock": True}, {"class": 2}]}}


NAMES = tuple(name for name, _number, _read in pascal.TABLES)


class Comparison(unittest.TestCase):
    def verdicts(self, replies, profile):
        return {name: verdict for name, verdict, _detail in pascal.compare(replies, profile)}

    def test_equal(self):
        self.assertEqual(pascal.compare(replies(), profile())[0][1:], ("equal", "5 entries, mask 0x1f"))
        self.assertEqual(self.verdicts(replies(), profile()), dict.fromkeys(NAMES, "equal"))

    def test_a_chip_that_does_not_work_yet_is_never_equal(self):
        rows = pascal.compare(replies(), profile(), "GP107 DOES NOT WORK YET: x")
        self.assertEqual({verdict for _name, verdict, _detail in rows}, {"not usable"})
        changed = profile()
        changed["power"]["entries"][2].update(max=3001)
        self.assertEqual(pascal.compare(replies(), changed, "x")[0][1], "different")

    def test_each_table_sees_a_difference(self):
        for table, change in (("power policy", lambda p: p["power"]["entries"][2].update(max=3001)),
                              ("power policy fields", lambda p: p["power"]["entries"][0].update(channel_index=1)),
                              ("power topology", lambda p: p["power_topology"]["channels"][1].update(power_offset_mw=250)),
                              ("power topology", lambda p: p["power_topology"]["header"].update(total_board_channel_index=None)),
                              ("temperature policy", lambda p: p["thermal_policy"]["entries"][0].update(limit_max_c=91.0)),
                              ("thermal channels", lambda p: p["thermal_channel"]["entries"].pop(1)),
                              ("thermal channels", lambda p: p["thermal_channel"]["header"]["primary_channels"].update(BOARD=0)),
                              ("thermal channels", lambda p: p["thermal_adjustment"]["entries"][0].update(offset_c=2.0)),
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


class StockReplies(unittest.TestCase):
    """Each table of tests/power_tables.py has its own value in each field, and stock's reply to it is recorded."""
    def differences(self, name, data):
        """What differs between stock's reply to the table and our decode of `data`."""
        if name == "topology2":
            return pascal.differences(*pascal.power_topology(recorded(name), {"power_topology": pwrtables.power_topology(data, 0)}))
        profile = {"power": pwrpolicy.power_policy(data, 0)}
        return {**pascal.differences(*pascal.power_policy(recorded(name), profile)), **pascal.differences(*pascal.power_policy_fields(recorded(name), profile))}

    def test_the_decoder_says_what_stock_says(self):
        for name in RECORDED:
            if name != "about":
                self.assertEqual(self.differences(name, table(name)), {}, name)

    # What stock's reply does not repeat: (row, bytes), row -1 = header, row -2 = the tables behind the rows.
    SILENT = {
        "version2": [(-1, (0, 4, 6, 8, 11, 12)),                             # low version bits, sampling, count of rows that are not used
                     (0, (0xf, 0x11, 0x12))],                                # scales, and 0x12, which the reply gives without a name
        "version3": [(-1, (0, 0x23, 0x24)),                                  # low version bits, count of rows that are not used, 0x24 without a name
                     (0, (0xf, 0x11, 0x12, 0x17, 0x29)),                     # as above; 0x17: channel of the rail that is off; 0x29: 0 and 1 are the same
                     (1, (0x29,)), (2, (0x22,)),                             # 0x22 bit 0: read for classes 2, 3, 6 and 10 only
                     (3, (0x22, 0x29)), (4, (0x29, 0x2a)), (7, (0x29,)),     # 0x2a: size or divisor of the filter
                     (10, (0x22, 0x29, 0x2a)), (13, (0xe, 0xf, 0x11, 0x12, 0x29, 0x2a)), (14, (0xf, 0x11, 0x12, 0x29)), (15, (0x29,)),
                     (-2, (0x99, 0x9c, 0x9d, 0x9e))],                        # violation row 0: word 3, dword 5
        "topology2": [(-1, (0, 5))] +                                        # low version bits, count of rows that are not used
                     [(i, (3, 4)) for i in (0, 1, 3, 4, 5, 6, 7, 8, 10, 11, 14)] + [(i, (2, 3, 4)) for i in (15, 16, 17, 18)] +     # voltage of a channel that is measured
                     [(i, (7,)) for i in (2, 9, 12)] + [(13, (2, 3, 7))]}    # slope of a channel that is estimated; type 6

    def test_a_change_of_any_byte_is_seen(self):
        for name in RECORDED:
            if name == "about":
                continue
            data, silent = table(name), []
            for at in (i for i, x in enumerate(data) if x):
                changed = bytearray(data)
                changed[at] ^= 1
                try:
                    if not self.differences(name, bytes(changed)):
                        silent.append(at)
                except (KeyError, TypeError, IndexError):      # a refused table has no such rows
                    pass
            header, size, count = data[1:4]
            start = lambda row: {-1: 0, -2: header + size * count}.get(row, header + size * row)
            self.assertEqual(silent, sorted(start(row) + at for row, places in self.SILENT[name] for at in places), name)


if __name__ == "__main__":
    unittest.main()
