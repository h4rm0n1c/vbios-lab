"""Idle and PCIe power tables, voltage sensors, frequency controllers. The bytes are tables of a GTX 1060 (GP106). Each expected value is what the
driver (580.178.04) had in its own objects after an offline start with that VBIOS, or a made case."""
import os, struct, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vbioslab"))
import clocks, lowpower

h = bytes.fromhex
INDEX = h("10060505f401" "0000000000" "0101010101" "0202020202" "0303030303" "04ffffffff")
PCIE = h("10050c05ff" "3ffdffff64880cfdf8bff8ff" "3ffdffff64880cfdf8fffcff" "01fdffff1ec803fdf85ffdff" "01fdffff1ec803fdf85ffdff" "00f8ffff000000fcf87fffff")
HOST = h("10040c02" "0459868005271b0b000000fc" "000000000b0b0b0b000000fc")
GRAPHICS = h("10080402ff0a0001" "f1ffffff" "e0ffffff")
MEMORY = h("10070802ff0a00" "fdffffff2f034b00" "c0ffffffffffffff")
GC6 = h("10050402ff" "ffffffff" "feffffff")
SENSORS = h("1009030409" "00280807" "010000" "010003" "0000ff" "01010a")
CONTROLLER = struct.pack("<BBHHiiiiiHHhh", 1, 0, 0x103, 0x100, 0, 0, 0, 0, 0, 76, 0, 0, 0)


class LowPower(unittest.TestCase):
    def test_index(self):
        t = lowpower.index(INDEX, 0)
        self.assertEqual((t["status"], t["header"]["base_sampling_period"]), ("decoded", 500))
        self.assertEqual([(e["pcie"], e["graphics"], e["memory"], e["gc6"]) for e in t["entries"]],
                         [(0, 0, 0, 0), (1, 1, 1, 1), (2, 2, 2, 2), (3, 3, 3, 3), (4, None, None, None)])

    def test_pcie(self):
        t = lowpower.pcie(PCIE, 0)
        self.assertEqual([tuple(e[k] for k in ("enabled", "aspm_l0s", "aspm_l1", "ltr_override", "ltr_snoop_ns", "ltr_no_snoop_ns")) for e in t["entries"]],
                         [(True, True, True, True, 102400, 102400)] * 2 + [(True, False, False, True, 30720, 30720)] * 2 + [(False, False, False, False, 0, 0)])
        self.assertEqual([tuple(e["register_0x8b900"].values()) for e in t["entries"]], [(1023, 5, 0), (1023, 7, 2), (1023, 10, 2), (1023, 10, 2), (1023, 11, 3)])
        self.assertIsNone(t["entries"][0]["link_width"])
        four = bytearray(PCIE); four[5 + 8] |= 3                                # code 3 = 4 lanes
        self.assertEqual(lowpower.pcie(bytes(four), 0)["entries"][0]["link_width"], 4)
        reserved = bytearray(PCIE); reserved[5 + 5] |= 0x1c                     # latency scale 7 is not defined
        self.assertIsNone(lowpower.pcie(bytes(reserved), 0)["entries"][0]["ltr_snoop_ns"])

    def test_host_bridge(self):
        first, second = lowpower.pcie_host(HOST, 0)["entries"]
        self.assertEqual((first["host_bridge"], [(p["preset"], p["hint"]) for p in first["presets"]]), ("8086:5904", [(5, 0), (7, 2), (11, 1), (11, 0)]))
        self.assertEqual((second["used"], second["host_bridge"]), (False, None))

    def test_graphics_memory_gc6(self):
        g, m = lowpower.graphics(GRAPHICS, 0), lowpower.memory(MEMORY, 0)
        self.assertEqual((g["header"]["idle_threshold_us"], g["header"]["adaptive_multiplier"], m["header"]["idle_threshold_us"]), (100, 1, 100))
        self.assertEqual([(e["enabled"], e["rail_gating"]) for e in g["entries"]], [(True, True), (False, False)])
        self.assertEqual([tuple(e[k] for k in ("enabled", "self_refresh", "clock_gating", "rail_gating", "dynamic_current_logic", "dynamic_current_sram"))
                          for e in m["entries"]], [(True, True, True, True, 815, 75), (False, False, False, False, None, None)])
        off = bytearray(MEMORY); off[7] &= 0xfe                                 # bit 0 clear: stock reads no other bit
        self.assertFalse(lowpower.memory(bytes(off), 0)["entries"][0]["self_refresh"])
        self.assertEqual([e["enabled"] for e in lowpower.gc6(GC6, 0)["entries"]], [True, False])

    def test_by_pstate(self):
        out = {"lpwr_index": lowpower.index(INDEX, 0), "lpwr_pcie": lowpower.pcie(PCIE, 0), "lpwr_graphics": lowpower.graphics(GRAPHICS, 0),
               "lpwr_memory": {"status": "absent"}}
        rows = lowpower.of_pstates({"entries": [{"pstate": 8, "lpwr_index": 0}, {"pstate": 0, "lpwr_index": 3}, {"pstate": None, "lpwr_index": 0},
                                                {"pstate": 5, "lpwr_index": 255}, {"pstate": 2}]}, out)
        self.assertEqual([(r["pstate"], r["pcie"]["aspm_l1"], r["graphics"] and r["graphics"]["enabled"], r["memory"], r["gc6"]) for r in rows],
                         [(8, True, True, None, None), (0, False, None, None, None)])
        self.assertEqual(lowpower.of_pstates(None, out), [])

    def test_bad_tables(self):
        for decoder, good in ((lowpower.index, INDEX), (lowpower.pcie, PCIE), (lowpower.pcie_host, HOST), (lowpower.graphics, GRAPHICS), (lowpower.memory, MEMORY),
                              (lowpower.gc6, GC6), (clocks.voltage_sensors, SENSORS), (clocks.frequency_controllers, h("10062201" "6400") + CONTROLLER)):
            with self.subTest(decoder.__name__):
                self.assertEqual(decoder(good, 0)["status"], "decoded")
                self.assertEqual(decoder(good[:-1], 0)["status"], "truncated")
                self.assertEqual(decoder(b"\x40" + good[1:], 0)["status"], "unsupported")
                self.assertEqual(decoder(good[:1] + b"\x01" + good[2:], 0)["status"], "refused")
                self.assertEqual(decoder(good[:2] + b"\x01" + good[3:], 0)["status"], "refused")
                for end in range(len(good)):
                    decoder(good[:end], 0)
                    decoder(good[:end], end)
        for decoder, good in ((lowpower.index, INDEX), (lowpower.pcie, PCIE)):
            self.assertEqual(decoder(good[:3] + b"\x06" + good[4:] + bytes(64), 0)["status"], "refused")      # stock takes five rows at most


class Clocks(unittest.TestCase):
    def test_sensors(self):
        t = clocks.voltage_sensors(SENSORS, 0)
        self.assertEqual((t["header"]["intercept_uv"], t["header"]["slope_uv_per_code"]), (450000, 10000))
        self.assertEqual([(e["sensor"], e["voltage_domain"]) for e in t["entries"]], [("SYS", 0), ("GPC0", 0), ("SRAM", 1)])

    def test_scale_fields(self):
        # nvgpu clk_vin.c: slope XX.YYY mV, intercept ZZZ.W mV
        word = 9 << 10 | 250 | 400 << 18 | 7 << 14
        t = clocks.voltage_sensors(SENSORS[:5] + struct.pack("<I", word) + SENSORS[9:], 0)["header"]
        self.assertEqual((t["slope_uv_per_code"], t["intercept_uv"]), (9250, 400700))
        t = clocks.voltage_sensors(SENSORS[:4] + b"\x11" + struct.pack("<I", 0x7f | 0x10 << 7) + SENSORS[9:], 0)["header"]
        self.assertEqual((t["gain"], t["offset"]), (-1, -16))
        self.assertNotIn("intercept_uv", t)

    def test_controllers(self):
        unused = bytes([0, 0xff]) + bytes(32)
        t = clocks.frequency_controllers(h("10062202" "6400") + unused + CONTROLLER, 0, {"entries": [{"domain": "GPC2CLK"}]})
        self.assertEqual(t["header"]["sampling_period_ms"], 100)
        row, = t["entries"]
        self.assertEqual((row["index"], row["type"], row["clock_domain"], row["controller"], row["frequency_of"], row["poison_on_slowdown"], row["frequency_cap_mhz"]),
                         (1, "PI", "GPC2CLK", "GPC0", "min", True, 76))
        made = struct.pack("<BBHHiiiiiHHhh", 1, 9, 0x309, 5, -2, 3, 4, -12500, 6250, 76, 20, 1, -1)
        row, = clocks.frequency_controllers(h("10062201" "6400") + made, 0)["entries"]
        self.assertEqual((row["clock_domain"], row["controller"], row["frequency_of"], row["slowdown_percent_min"], row["poison_on_slowdown"]), (9, "GPCS", "avg", 5, False))
        self.assertEqual([row[k] for k in ("gain_proportional", "gain_integral", "integral_decay", "voltage_delta_min_uv", "voltage_delta_max_uv",
                                           "frequency_cap_below_vmin_mhz", "hysteresis_up_mhz", "hysteresis_down_mhz")], [-2, 3, 4, -12500, 6250, 20, 1, -1])


if __name__ == "__main__":
    unittest.main()
