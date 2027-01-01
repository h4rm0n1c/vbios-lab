"""Tests of the 0.5.0 board decoders: GPIO, thermal tables, voltage policy, power topology / leakage, DCB 4.3 header,
board cross-references and init-script framing. All bytes are synthetic (built here)."""
import json, os, random, struct, subprocess, sys, time, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "vbioslab"), HERE]
import gpio, power, power_tables, therm, pwrpolicy, pwrtables, dcb43, initscript, display, synth, inventory, limits

def at(table, size=0x400, where=0x100):
    b = bytearray(size)
    b[where:where + len(table)] = table
    return bytes(b), where

def gpio41(pin, func, out_sel=0, in_sel=0, byte4=0xff, io=0, init=0, pwm=0):
    w = pin | io << 6 | init << 7 | func << 8 | out_sel << 16 | in_sel << 24 | pwm << 31
    return struct.pack("<IB", w, byte4)

class Gpio(unittest.TestCase):
    def test_v41_entries_names_and_hotplug(self):
        t = bytes([0x41, 6, 4, 5, 0, 0]) + gpio41(3, 0x07, in_sel=5) + gpio41(9, 0x51, byte4=0x5f) + \
            gpio41(0, 0xff) + gpio41(12, 0x09, io=1, pwm=1, out_sel=0x5c)
        b, a = at(t)
        s = gpio.gpio(b, 0, a)
        self.assertEqual(s["status"], "decoded")
        self.assertEqual(s["header"], {"header_size": 6, "entry_count": 4, "entry_size": 5, "ext_gpio_master_ptr": 0})
        self.assertEqual(s["unused_entries"], 1)
        e0, e1, e3 = s["entries"]
        self.assertEqual((e0["pin"], e0["function_name"], e0["function_envytools"], e0["input_hw_select"]), (3, "Hotplug A", "HPD_0", 5))
        self.assertEqual((e0["off_data"], e0["off_enable"], e0["on_data"], e0["on_enable"], e0["lock_pin"]), (1, 1, 1, 1, None))
        self.assertEqual((e1["lock_pin"], e1["off_data"], e1["off_enable"], e1["on_enable"]), (None, 1, 0, 0))
        self.assertIsNone(e3["pin"])                     # I/O type bit set: no pin (stock)
        self.assertTrue(e3["pwm"]); self.assertEqual(e3["output_hw_select"], 0x5c)
        self.assertEqual(s["hotplug_pins"], {"A": 3, "C": 9})

    def test_v40_no_pin_when_output_bits_are_1(self):
        w0 = 4 | 0x2b << 8 | 1 << 24 | 1 << 29 | 1 << 30
        w1 = 7 | 0x09 << 8 | 1 << 16 | 1 << 31
        b, a = at(bytes([0x40, 6, 2, 4, 0, 0]) + struct.pack("<II", w0, w1))
        s = gpio.gpio(b, 0, a)
        self.assertEqual([e["pin"] for e in s["entries"]], [4, None])
        self.assertEqual((s["entries"][0]["init_on"], s["entries"][0]["on_data"], s["entries"][0]["on_enable"]), (True, 1, 1))
        self.assertEqual(s["entries"][1]["function_envytools"], "FAN_PWM")

    def test_v3x_and_unusual_sizes(self):
        b, a = at(bytes([0x31, 6, 2, 2, 0, 0]) + struct.pack("<HH", 5 | 0x09 << 5 | 1 << 15, 0x3f << 5))
        s = gpio.gpio(b, 0, a)
        self.assertEqual((s["status"], len(s["entries"]), s["entries"][0]["pin"], s["unused_entries"]), ("decoded", 1, 5, 1))
        b, a = at(bytes([0x41, 6, 1, 6, 0, 0]) + gpio41(1, 0x07) + b"\x99")
        s = gpio.gpio(b, 0, a)
        self.assertIn([5, 1, 0x99], s["entries"][0]["unknown"]); self.assertIn("note", s)

    def test_refused_unsupported_truncated(self):
        b, a = at(bytes([0x41, 6, 2, 4, 0, 0]))
        self.assertEqual(gpio.gpio(b, 0, a)["status"], "refused")
        b, a = at(bytes([0x42, 6, 2, 5, 0, 0]))
        self.assertEqual(gpio.gpio(b, 0, a)["status"], "unsupported")
        self.assertEqual(gpio.gpio(b, 0, 0)["status"], "absent")
        self.assertEqual(gpio.gpio(bytes(0x20), 0, 0x40)["status"], "absent")
        t = bytes([0x41, 6, 3, 5, 0, 0]) + gpio41(1, 7) + gpio41(2, 8)
        b = bytes(0x100) + t
        self.assertEqual(gpio.gpio(b[:-3], 0, 0x100)["status"], "truncated")

class Thermal(unittest.TestCase):
    def test_device_short_and_long_entries(self):
        b, a = at(bytes([0x10, 4, 3, 3, 0x01, 0, 0, 0x45, 2, 0, 0x99, 0, 0]))
        s = therm.thermal_device(b, a)
        self.assertEqual(s["status"], "decoded")
        self.assertEqual([(e["class"], e["stock_type"]) for e in s["entries"]], [(1, 1), (0x45, 0xd), (0x99, None)])
        self.assertEqual(s["entries"][1]["i2c_device_index"], 2)
        self.assertTrue(s["entries"][2]["skipped_by_stock"])
        b, a = at(bytes([0x10, 4, 17, 1, 0x01, 0x07, 0]) + struct.pack("<IIHI", 1, 2, 3, 4))
        s = therm.thermal_device(b, a)
        self.assertEqual(s["entries"][0]["flags"], 7)
        b, a = at(bytes([0x10, 4, 10, 2, 0x01, 0x05]) + bytes(8) + bytes([0x45, 3]) + bytes(8))
        s = therm.thermal_device(b, a)                       # entry 10 bytes: stock reads 17 at each entry (not refused)
        self.assertEqual((s["status"], len(s["entries"]), s["entries"][1]["i2c_device_index"]), ("decoded", 2, 3))
        self.assertEqual(s["entries"][0]["flags"], 5); self.assertIn("into the next entry", s["note"])
        self.assertEqual(therm.thermal_device(b[:a + 4 + 10 + 16], a)["status"], "truncated")    # last entry needs 17

    def test_device_class_the_stock_parser_rejects(self):
        b, a = at(bytes([0x10, 4, 3, 2, 0x01, 0, 0, 0x20, 0, 0]))
        self.assertEqual(therm.thermal_device(b, a)["status"], "refused")
        b, a = at(bytes([0x10, 3, 3, 0]))
        self.assertEqual(therm.thermal_device(b, a)["status"], "refused")

    def test_channel_with_device_cross_reference(self):
        dev, a = at(bytes([0x10, 4, 3, 2, 0x01, 0, 0, 0x45, 1, 0]))
        devs = therm.thermal_device(dev, a)
        ch = bytes([0x10, 9, 5, 3, 0, 0, 0, 0, 0]) + bytes([1, 0, 1, 0x14, 7]) + bytes([1, 1, 0, 0, 0]) + bytes([0, 9, 9, 9, 9])
        b, a = at(ch)
        s = therm.thermal_channel(b, a, devs)
        self.assertEqual(s["status"], "decoded")
        e = s["entries"]
        self.assertEqual((e[0]["device_index"], e[0]["provider_index"], e[0]["channel_type"], e[0]["location"], e[0]["flags"], e[0]["device_class"]),
                         (0, 1, "PWR_SUPPLY", "external", 7, 1))
        self.assertEqual(e[1]["device_class"], 0x45)
        self.assertTrue(e[2]["skipped_by_stock"])
        bad = bytearray(ch); bad[9 + 3] = 0x85
        b, a = at(bytes(bad))
        self.assertEqual(therm.thermal_channel(b, a)["status"], "refused")
        b, a = at(bytes([0x10, 5, 5, 1]) + bytes(6))
        self.assertIn("no channel", therm.thermal_channel(b, a)["reason"])

    def test_adjustment_policy_monitor(self):
        b, a = at(bytes([0x10, 4, 5, 2]) + bytes([0]) + struct.pack("<hh", -16, 32) + bytes([1, 1, 0, 2, 0]))
        s = therm.thermal_adjustment(b, a)
        self.assertEqual(s["entries"][0], {"channel_index": 0, "word1": 0xfff0, "word3": 32, "scale": -0.0625,
                                             "offset_c": 0.125, "index": 0})
        pol = bytearray([0x10, 11, 0x1c, 2, 1, 2, 3]) + struct.pack("<H", 0x1234) + bytes([5, 3])
        e = bytearray(0x1c); e[0] = 1; e[1] = 2; struct.pack_into("<HHHI", e, 2, 10, 20, 30, 4 << 28 | 1 << 31 | 0x55 << 16 | 7)
        e[12], e[13] = 9, 8; struct.pack_into("<hhhhh", e, 14, 5, 2, -1, -3, -4); struct.pack_into("<I", e, 24, 3 << 16 | 0x77)
        pol += e + bytes([2]) + bytes(0x1b)
        b, a = at(bytes(pol))
        s = therm.thermal_policy(b, a)
        self.assertEqual(s["status"], "decoded")
        x = s["entries"][0]
        self.assertEqual((x["policy_type"], x["changes"], x["sampling_ms"], x["steps_down"], x["steps_up"]), (4, "power_limit", 7, 5, 5))
        self.assertEqual((x["thermal_channel_index"], x["offsets_c"]), (2, [5 / 32, 2 / 32, -1 / 32, -3 / 32, -4 / 32]))
        self.assertEqual((x["power_step_mw"], x["power_policy"], x["unknown"]), (0x77, "power_target_floor_index", [[12, 1, 9], [13, 1, 8], ["24 bits 16..17", 1, 3]]))
        h = s["header"]
        self.assertEqual((h["acoustic_policy_index"], h["platform_request_policy_index"], h["memory_policy_index"], h["slowdown_policy_index"]), (1, 2, 3, 5))
        self.assertEqual((h["hotspot_offset_c"], h["unknown"]), (0x1234 / 32, [[10, 1, 3]]))
        def changed(at, form, value):
            row = bytearray(pol); struct.pack_into(form, row, 11 + at, value)
            return therm.thermal_policy(*globals()["at"](bytes(row)))
        self.assertEqual(changed(8, "<I", 4 << 28)["entries"][0]["power_policy"], "power_target_index")
        y = changed(8, "<I", 3 << 28)["entries"][0]
        self.assertEqual((y["changes"], y["voltage_step_uv"], y["not_below_base_clock"]), ("voltage", 0x77, False))
        self.assertEqual(changed(16, "<h", 6)["status"], "refused")                                    # the second threshold is above the first
        self.assertTrue(s["entries"][1]["skipped_by_stock"])
        self.assertEqual(therm.thermal_policy(*at(bytes([0x20, 11, 0x28, 1])))["status"], "unsupported")
        self.assertEqual(therm.thermal_policy(*at(bytes([0x10, 6, 0x18, 17])))["status"], "refused")
        s = therm.thermal_monitor(*at(bytes([0x10, 4, 2, 3, 0, 5, 0xff, 1, 0x0b, 2])))
        self.assertEqual([(e["class"], e.get("stock_type")) for e in s["entries"]], [(0, 1), (0xff, None), (0xb, 0xc)])

    def test_version_2_tables(self):
        d2 = bytes([0x20, 10, 12, 1, 1, 7]) + struct.pack("<HH", 5, 6) + bytes([3, 4]) + struct.pack("<HII", 9, 1, 2)
        s = therm.thermal_device(*at(d2))
        self.assertEqual((s["status"], s["entries"][0]["stock_type"], s["header"]["byte5_flags"]), ("decoded", 0x16, 7))
        c2 = bytes([0x20, 9, 14, 1, 2]) + struct.pack("<HH", 1, 2) + bytes([2, 3]) + struct.pack("<III", 5, 6, 0xfff00010)
        s = therm.thermal_channel(*at(c2))
        self.assertEqual((s["entries"][0]["d6"], s["entries"][0]["d10_halves"]), (6, [16, -16]))

class Power(unittest.TestCase):
    def test_voltage_policy_v1_types(self):
        t = bytearray([0x10, 5, 0x13, 4, 3])
        for typ, p0, p1, w in ((1, 0x02, 0, 0), (2, 0xffff0100, 50, 0x0201), (4, 0x01, 0x10020, 0), (9, 0, 0, 0)):
            t += bytes([typ]) + struct.pack("<IIIIH", p0, p1, 7, 8, w)
        s = pwrtables.voltage_policy(*at(bytes(t)))
        e = s["entries"]
        self.assertEqual(s["status"], "decoded")
        self.assertEqual(e[0]["voltage_domain"], 2)
        self.assertEqual((e[1]["master_domain"], e[1]["slave_domain"], e[1]["slave_minus_master_min_equation"], e[1]["slave_minus_master_max_equation"], e[1]["intermediate_settle_us"]),
                         (0, 1, 0x1ff, 0x2ff, 50))
        self.assertEqual((e[2]["word5"], e[2]["d9"], e[2]["d13"]), (0x20, 7, 8))
        self.assertTrue(e[3]["skipped_by_stock"])
        self.assertIn("not used", s["header"]["note"])
        t = bytearray([0x10, 5, 9, 1, 0, 2]) + struct.pack("<II", 0xffff0001, 0)
        e = pwrtables.voltage_policy(*at(bytes(t)))["entries"][0]
        self.assertEqual((e["slave_minus_master_min_equation"], e["slave_minus_master_max_equation"]), (None, None))

    def test_difference_between_two_rails(self):
        policy = {"entries": [{"type": 2, "slave_minus_master_min_equation": 0, "slave_minus_master_max_equation": 1}, {"type": 1}]}
        row = lambda value, **kw: dict({"name": "quadratic", "output_type": 4, "next": None, "coefficients_f32": [value, 0.0, 0.0], "out_range_f32": [0.0, 181250.0]}, **kw)
        pwrtables.rail_window(policy, {"equation_entries": [row(0.0), row(200000.0)]})
        self.assertEqual(policy["entries"][0]["slave_minus_master_mv"], [0.0, 181.25])      # the output range holds the second value
        self.assertNotIn("slave_minus_master_mv", policy["entries"][1])
        for bad in ([row(0.0)], [row(0.0), row(1.0, output_type=2)], [row(0.0), row(1.0, coefficients_f32=[1.0, 2.0, 0.0])],
                    [row(0.0), row(1.0, out_range_f32=[100000.0, 0.0])], []):
            entry = {"slave_minus_master_min_equation": 0, "slave_minus_master_max_equation": 1}
            pwrtables.rail_window({"entries": [entry]}, {"equation_entries": bad})
            self.assertNotIn("slave_minus_master_mv", entry)

    def test_voltage_policy_v2_and_refusals(self):
        t = bytes([0x20, 4, 5, 4]) + b"".join(bytes([k]) + struct.pack("<I", 0x11) for k in (0, 3, 4, 1))
        s = pwrtables.voltage_policy(*at(t))
        self.assertEqual([e["stock_type"] for e in s["entries"]], [7, 1, 0xff, 5])
        self.assertEqual(pwrtables.voltage_policy(*at(bytes([0x10, 5, 8, 1])))["status"], "refused")
        self.assertEqual(pwrtables.voltage_policy(*at(bytes([0x30, 5, 9, 1])))["status"], "unsupported")

    def test_power_topology_v2_with_relationships(self):
        t = bytearray([0x20, 6, 0x16, 2, 0x1b, 1])
        t += bytes([0x01, 0]) + struct.pack("<IIIII", 1, 2, 3, 0x0102, 0)
        t += bytes([0x14, 0xf5]) + struct.pack("<IIIII", 9, 8, 7, 0x07, 0x10)
        t += bytes([0x04, 3]) + struct.pack("<IIIIII", 1, 2, 3, 4, 5, 6) + bytes([0x0d])
        s = pwrtables.power_topology(*at(bytes(t)))
        self.assertEqual(s["status"], "decoded")
        c0, c1 = s["channels"]
        self.assertEqual((c0["sensor_index"], c0["provider_index"], c0["current_slope"], c0["current_offset_ma"]), (2, 1, 2 / 4096, 3))
        self.assertEqual((c1["type"], c1["rail_name"], [x["pstate"] for x in c1["pstates"]]), (4, "INPUT_TOTAL_BOARD", ["P8", "P16"]))
        self.assertEqual(s["header"]["total_board_channel_index"], 1)
        r = s["relationships"][0]
        self.assertEqual((r["type"], r["coefficients"], r["regulator_type"], r["flag"]), (4, [1, 2, 3, 4, 5, 6], 5, "no such channel"))
        self.assertEqual(s["relationship_offset"], 6 + 2 * 0x16)

    def test_power_topology_refusals(self):
        self.assertEqual(pwrtables.power_topology(*at(bytes([0x20, 6, 0x11, 1, 6, 0])))["status"], "refused")
        self.assertEqual(pwrtables.power_topology(*at(bytes([0x10, 6, 0x12, 1, 5, 0])))["status"], "refused")
        t = bytes([0x10, 6, 0x12, 1, 6, 0]) + bytes([0x05, 0]) + bytes(16)
        self.assertEqual(pwrtables.power_topology(*at(t))["status"], "refused")
        self.assertEqual(pwrtables.power_topology(b"\x20\x06", 0)["status"], "truncated")

    def test_power_leakage(self):
        t = bytearray([0x10, 5, 0x19, 3, 1])
        t += bytes([1]) + struct.pack("<HHfffII", 10, 20, 1.5, 2.0, 0.25, 7, 0)
        t += bytes([3]) + struct.pack("<HHIIIII", 0, 0, 5, 6, 0x00080004, 0, 0)
        t += bytes([0]) + bytes(0x18)
        s = pwrtables.power_leakage(*at(bytes(t)))
        self.assertEqual(s["status"], "decoded")
        self.assertEqual(s["entries"][0]["floats_5_9_13"], [1.5, 2.0, 0.25])
        self.assertEqual((s["entries"][1]["d13_low16"], s["entries"][1]["d13_high16"]), (4, 8))
        t[5] = 4
        self.assertEqual(pwrtables.power_leakage(*at(bytes(t)))["status"], "refused")
        self.assertEqual(pwrtables.power_leakage(*at(bytes([0x10, 5, 0x14, 1, 0])))["status"], "refused")
        t2 = bytes([0x20, 5, 0x19, 1, 0, 2]) + struct.pack("<IIIIII", 1, 2, 0x30004, 0x55, 0, 0)
        e = pwrtables.power_leakage(*at(t2))["entries"][0]
        self.assertEqual((e["d9_low16"], e["d9_high16"], e["d13_low8"]), (4, 3, 0x55))

    def test_truncation_and_mutation_never_raise(self):
        tables = [(therm.thermal_device, bytes([0x10, 4, 17, 2]) + bytes(34)), (therm.thermal_channel, bytes([0x10, 9, 5, 2]) + bytes(15)),
                  (therm.thermal_policy, bytes([0x10, 11, 0x28, 2]) + bytes(87)), (therm.thermal_monitor, bytes([0x10, 4, 2, 2, 1, 1, 2, 2])),
                  (therm.thermal_adjustment, bytes([0x10, 4, 5, 1, 0, 1, 2, 3, 4])),
                  (pwrtables.voltage_policy, bytes([0x10, 5, 0x13, 2, 0]) + bytes(38)),
                  (pwrtables.power_topology, bytes([0x20, 17, 0x1a, 2, 0x2e, 1, 0, 0, 0, 0, 0, 0, 0, 0xff, 9, 1, 0]) + bytes(0x34 + 0x2e + 9)),
                  (pwrtables.power_leakage, bytes([0x10, 5, 0x1d, 2, 0]) + bytes(58)),
                  (lambda b, a: gpio.gpio(b, 0, a), bytes([0x41, 6, 2, 5, 0, 0]) + bytes(10))]
        rnd = random.Random(5)
        statuses = ("decoded", "absent", "truncated", "refused", "unsupported")
        for fn, t in tables:
            if fn is not tables[-1][0]:                                                  # gpio at offset 0 is a null pointer
                self.assertEqual(fn(t, 0)["status"], "decoded", fn)
            for n in range(len(t) + 1):
                s = fn(t[:n], 0)
                self.assertIn(s["status"], statuses, (fn, n, s))
                if n < len(t) and n >= 4:
                    self.assertNotEqual(s["status"], "decoded", (fn, n))              # a cut table is never whole
            seen = set()
            for _ in range(200):
                m = bytearray(t)
                for _ in range(4):
                    m[rnd.randrange(len(m))] = rnd.randrange(256)
                s = fn(bytes(m), 0)
                self.assertIn(s["status"], statuses, fn); seen.add(s["status"])
                json.dumps(s, allow_nan=False)                                          # finite numbers only
                for k in s.get("evidence", []):
                    self.assertIn(k, __import__("evidence").CITES)
            self.assertTrue(seen - {"decoded"}, fn)                                     # mutations reach a refusal path

class Dcb43(unittest.TestCase):
    def header43(self, hs=53):
        h = bytearray([0x43, hs, 1, 8]) + struct.pack("<IIIIIIII", 0x200, display.DCB_SIG, 0x300, 0, 0, 0, 0x340, 0x380)
        h += bytes([0xc0]) + struct.pack("<IIII", 0, 0, 0x11, 0x22)
        return h + bytes(max(0, hs - len(h)))

    def test_header_fields(self):
        b, a = at(self.header43())
        h, why = dcb43.header(b, a)
        self.assertIsNone(why)
        self.assertEqual((h["ccb_ptr"], h["gpio_ptr"], h["i2c_devices_ptr"], h["connector_ptr"], h["flags"], h["connector_patch_ptr"],
                          h["pointer_width"]), (0x200, 0x300, 0x340, 0x380, 0xc0, 0x22, 32))
        b, a = at(self.header43(hs=0x34))
        self.assertIsNone(dcb43.header(b, a)[0])
        self.assertIsNone(dcb43.header(self.header43()[:40], 0)[0])

    def test_dcb43_board_with_gpio_cross_reference(self):
        b = bytearray(0x1000)
        struct.pack_into("<H", b, 0x36, 0x100)
        b[0x100:0x100 + 53] = self.header43()
        struct.pack_into("<II", b, 0x100 + 53, 0x01001306, 0x10)            # DP, CCB 0, heads 3, connector 1
        b[0x200:0x208] = bytes([0x41, 6, 1, 4, 0, 0]) ; struct.pack_into("<I", b, 0x206, 0x1f | 2 << 5)
        b[0x380:0x38c] = bytes([0x40, 4, 2, 4]) + struct.pack("<II", 0x00ff, 0x2000 | 0x1000 | 0x46)
        b[0x300:0x306] = bytes([0x41, 6, 2, 5, 0, 0]); b[0x306:0x310] = gpio41(4, 0x07) + gpio41(8, 0x08)
        b = bytes(b)
        d = display.dcb(b, 0)
        self.assertEqual(d["status"], "decoded"); self.assertIn("dcb43", d["evidence"])
        self.assertEqual(d["outputs"][0]["type_name"], "DP")
        import decode
        g = decode.gpio_section(b, 0)
        self.assertEqual(g["hotplug_pins"], {"A": 4, "B": 8})
        x = dcb43.xref(d, g)["outputs"][0]
        self.assertEqual((x["connector_type"], x["aux_port"], x["hotplug"], x["hotplug_gpio_pins"]),
                         (0x46, 2, ["A", "B"], {"A": 4, "B": 8}))

    def ids(self, rows, ver=0x40, ports=None, conns=None):
        """rows: (type, CCB port, location) in DCB order -> {index: ID bit}."""
        outs = [{"index": i, "type": t, "i2c": p, "location": loc, "connector": i} for i, (t, p, loc) in enumerate(rows)]
        ports = {str(k): {"access": 5} for k in range(10)} | {str(k): {"access": 6} for k in range(10, 14)} if ports is None else ports
        got = dcb43.display_ids(outs, {str(k): {"type": v} for k, v in (conns or {}).items()}, ver, ports, 16)
        return {i: m.bit_length() - 1 for i, m in got.items()}

    # The expected IDs below are stock's own replies (control 0x73028b) for GM107 images, the marked ones for a patched copy.
    def test_display_ids_follow_the_ports(self):
        self.assertEqual(self.ids([(0, 0, 0), (2, 1, 0), (2, 6, 0)]), {0: 0, 1: 8, 2: 9})

    def test_display_ids_of_four_displayport_connectors(self):
        rows = [(6, 10, 0), (2, 6, 0), (6, 12, 0), (2, 8, 0), (6, 13, 0), (2, 9, 0)]
        off_chip = [(6, 10, 2)] + rows[1:]                                                          # patched copy
        self.assertEqual(self.ids(off_chip), {0: 13, 1: 8, 2: 11, 3: 9, 4: 12, 5: 10})
        mixed = [(6, 15, 0), rows[1], rows[2], (3, 8, 0), rows[4], rows[5]]                         # patched copy
        self.assertEqual(self.ids(mixed), {0: 8, 1: 9, 2: 12, 3: 10, 4: 13, 5: 11})

    def test_display_ids_of_outputs_without_a_port_and_of_lvds(self):                               # patched copies
        self.assertEqual(self.ids([(0, 0, 0), (2, 1, 0), (2, 15, 0)]), {0: 0, 1: 9, 2: 8})
        self.assertEqual(self.ids([(0, 0, 0), (2, 1, 0), (3, 6, 0)]), {0: 0, 1: 9, 2: 8})
        self.assertEqual(self.ids([(0, 15, 0), (2, 1, 0), (3, 6, 0)]), {0: 0, 1: 9, 2: 8})

    def test_no_display_id_for_wfd(self):
        self.assertEqual(self.ids([(2, 1, 0), (8, 15, 1)], conns={1: 0x70}), {0: 8})
    def test_output_resource_and_protocol(self):
        r = lambda t, m, l: tuple(dcb43.resource({"type": t, "or_mask": m, "sor_links": l, "location": 0}).values())
        self.assertEqual(r(0, 2, 0), ("DAC", 1, "RGB_CRT", 0))
        self.assertEqual(r(2, 1, 3), ("SOR", 0, "DUAL_TMDS", 5))
        self.assertEqual(r(2, 2, 1), ("SOR", 1, "SINGLE_TMDS_A", 1))
        self.assertEqual(r(3, 2, 1), ("SOR", 1, "LVDS_CUSTOM", 0))
        self.assertEqual(r(6, 2, 1), ("SOR", 1, "DP_A", 8))

    def test_header_35_fields(self):
        h = bytearray([0x41, 35, 0, 8]) + struct.pack("<HI", 0x10, display.DCB_SIG) + struct.pack("<6H", 1, 2, 3, 4, 5, 6)
        h += bytes([1]) + struct.pack("<HHII", 7, 8, 9, 10)
        x, _ = dcb43.header(*at(bytes(h)))
        self.assertEqual((x["gpio_ptr"], x["connector_ptr"], x["switched_outputs_ptr"], x["connector_patch_ptr"]), (1, 6, 8, 10))

class VoltageSelect(unittest.TestCase):
    """Voltage device table 0x10, type 1: a code on GPIO pins (stock _nv000275rm). Expected codes are worked out by hand."""
    def entry(self, rail, pins, lo, hi, base, step):
        e = struct.pack("<BBHIIIII", 1, rail, 20, pins, lo, hi, base & 0x3fffff, step & 0x3fffff)
        return power.voltage_device(bytes([0x10, 4, len(e), 1]) + e, 0)["entries"][0]

    def test_codes_and_pins_of_both_rails(self):
        # (1200000 - 487500) / 6250 = 114
        e = self.entry(0, 0xff, 487500, 1200000, 487500, 6250)
        self.assertIsNone(e["pwm_frequency_hz"])
        self.assertEqual((e["vid"]["code_min"], e["vid"]["code_max"]), (0, 114))
        self.assertEqual(e["vid"]["pins"], [0x04, 0x05, 0x06, 0x1a, 0x73, 0x74, 0x75, 0x76])
        # pins 1..3 only: code 2 = 812500 uV, code 14 = 887500 uV
        e = self.entry(1, 0x0e, 812500, 887500, 800000, 6250)
        self.assertEqual((e["vid"]["code_min"], e["vid"]["code_max"], e["vid"]["pins"]), (2, 14, [0xbc, 0xbd, 0xbe]))

    def test_negative_step_and_fixed_pin(self):
        # (700000 - 1500000) / -12500 = 64, (1000000 - 1500000) / -12500 = 40
        e = self.entry(0, 0x7f, 700000, 1000000, 1500000, -12500)
        self.assertEqual((e["vid"]["code_min"], e["vid"]["code_max"]), (40, 64))
        # pin 7 always set: code 128 = 700000 uV, code 130 = 712500 uV, from base -100000
        e = self.entry(0, 0x807f, 700000, 712500, -100000, 6250)
        self.assertEqual((e["vid"]["fixed"], e["vid"]["code_min"], e["vid"]["code_max"]), (0x80, 128, 130))

    def test_refusals(self):
        for pins, step in ((0x05, 6250), (0x00, 6250), (0x8080, 6250), (0xff, 0)):   # gap, no pin, overlap, no step
            self.assertIsNone(self.entry(0, pins, 800000, 800000, 800000, step)["vid"])
        self.assertIsNone(self.entry(0, 0x0f, 800000, 900000, 800000, 6250)["vid"])     # code 16 needs pin 4

class InitScripts(unittest.TestCase):
    """Synthetic scripts: opcode framing only (the walker never evaluates an opcode)."""
    def image(self, scripts, strap=4, table_extra=()):
        b = bytearray(0x2000)
        bitdir = {"tokens": [{"id": "I", "version": 1, "size": 0x1c, "rel": 0x100},
                             {"id": "M", "version": 2, "size": 3, "rel": 0x140}]}
        b[0x140] = strap
        struct.pack_into("<H", b, 0x100, 0x180)
        o = 0x400
        for k, s in enumerate(list(scripts) + list(table_extra)):
            struct.pack_into("<H", b, 0x180 + 2 * k, o)
            b[o:o + len(s)] = s; o += len(s) + 16
        return bytes(b), bitdir

    def test_lengths_and_sequences(self):
        s0 = bytes([0x7a]) + bytes(8) + bytes([0x58]) + bytes(4) + bytes([2]) + bytes(8) + bytes([0x8f]) + bytes(4) + bytes([4, 2]) + bytes(2 * 4 * 4) \
             + bytes([0x87, 1]) + bytes(16) + bytes([0x3a, 3, 5]) + bytes(5) + bytes([0x3a, 1, 9]) + bytes([0xaf, 1, 2]) + bytes(8 + 8) \
             + bytes([0x4e, 0, 0, 3]) + bytes(3) + bytes([0x5b]) + struct.pack("<H", 0x1000) + bytes([0x6b, 1, 0x71])
        s1 = bytes([0x74, 1, 0, 0x71])
        b, bd = self.image([s0, s1])
        b = bytearray(b); b[0x1000:0x1002] = bytes([0x72, 0x71]); b = bytes(b)
        s = initscript.scripts(b, 0, (0, 0), bd, keep_ops=True)
        self.assertEqual(s["status"], "decoded")
        m0 = s["main_scripts"][0]
        self.assertEqual([initscript.name(x) for x in m0["ops"]],
                         ["ZM_REG", "REG_ARRAY", "XMEMSEL_ZM_NV_REG_ARRAY", "XMEMSEL_PLLID", "GENERIC_CONDITION",
                          "GENERIC_CONDITION", "NV_REG_ARRAY_REITERATE", "ZM_AUTOINC_I2CREG", "SUB_DIRECT", "SUB", "DONE"])
        self.assertEqual(m0["bytes"], len(s0))
        self.assertEqual(m0["condition_blocks_skipped"], 1)
        self.assertEqual([c["rel"] for c in s["called_scripts"]], [0x1000])
        self.assertEqual(s["strap_data_count"], 4)
        self.assertNotIn("ops", initscript.scripts(b, 0, (0, 0), bd)["main_scripts"][0])

    def test_unknown_opcode_stops_the_walk(self):
        b, bd = self.image([bytes([0x74, 1, 0, 0xb6, 1, 2, 3, 0x71]), bytes([0x7b, 0, 0, 0, 0, 0, 0x71])])
        s = initscript.scripts(b, 0, (0, 0), bd)
        self.assertEqual(s["status"], "partial")
        self.assertEqual((s["main_scripts"][0]["opcodes"], s["main_scripts"][0]["stop_opcode"]), (1, "0xb6"))
        self.assertEqual(s["main_scripts"][1]["stop_opcode"], "AND")
        self.assertEqual(s["stop_opcodes"], ["0xb6", "AND"])

    def test_public_layout_opcode_and_ends(self):
        b, bd = self.image([bytes([0xb3, 1, 2, 2]) + bytes(6) + bytes([0x6c, 0x99])])
        m = initscript.scripts(b, 0, (0, 0), bd)["main_scripts"][0]
        self.assertTrue(m["complete"]); self.assertEqual(m["end"], "end (EOS)")
        self.assertEqual(m["framed_by_public_layout"], ["ZM_ALTERNATING16_I2CREG"])
        self.assertEqual(m["stock_interpreter_rejects"], ["ZM_ALTERNATING16_I2CREG"])

    def test_strap_count_needed_and_truncation(self):
        b, bd = self.image([bytes([0x87, 1]) + bytes(16) + bytes([0x71])])
        bd["tokens"] = bd["tokens"][:1]
        s = initscript.scripts(b, 0, (0, 0), bd)
        self.assertEqual((s["status"], s["main_scripts"][0]["stop_opcode"]), ("partial", "XMEMSEL_PLLID"))
        b, bd = self.image([bytes([0x7a]) + bytes(8) + bytes([0x71])])
        s = initscript.scripts(b[:0x405], 0, (0, 0), bd)
        self.assertEqual(s["status"], "partial")
        self.assertEqual(initscript.scripts(b, 0, (0, 0), {"tokens": []})["status"], "absent")

    def test_compare_reports_opcode_names_only(self):
        b1, bd = self.image([bytes([0x74, 1, 0, 0x7a]) + bytes(8) + bytes([0x71]), bytes([0x71])])
        b2, _ = self.image([bytes([0x74, 1, 0, 0x6e]) + bytes(12) + bytes([0x7a]) + bytes(8) + bytes([0x71])])
        sa = initscript.scripts(b1, 0, (0, 0), bd, keep_ops=True)
        sb = initscript.scripts(b2, 0, (0, 0), bd, keep_ops=True)
        rows = initscript.compare(sa, sb)
        self.assertFalse(rows[0]["same_sequence"])
        self.assertEqual(rows[0]["changes"], {"replace": 0, "delete": 0, "insert": 1})
        self.assertEqual(rows[0]["first_difference"]["b"], ["NV_REG"])
        self.assertEqual(rows[0]["opcode_count_delta"], {"NV_REG": 1})
        self.assertEqual(rows[1], {"script": 1, "only_in": "A"})
        self.assertTrue(initscript.compare(sa, sa)[0]["same_sequence"])

class Hardening(unittest.TestCase):
    def test_power_topology_short_v2_channel_type4(self):
        """M4: a v2 channel entry of 0x12..0x15 bytes is read '2b4d'; a type-4 channel uses 0 for the dwords 18 / 22."""
        for cs in (0x12, 0x13, 0x14, 0x15):
            t = bytes([0x20, 6, cs, 1, 6, 0, 4]) + bytes(cs - 1) + bytes(6)
            s = pwrtables.power_topology(t, 0)
            c = s["channels"][0]
            self.assertEqual((s["status"], c["type"], c["pstates"]), ("decoded", 4, [{"pstate_id": 0, "pstate": "P15", "power_mw": 0}] * 2))
            self.assertIn("not read", c["short_entry"])
        s = pwrtables.power_topology(bytes([0x20, 6, 0x12, 1, 6, 0, 4]) + bytes(0x11), 0)      # the review's repro
        self.assertEqual((s["status"], s["channels"][0]["pstates"][1]["pstate"]), ("decoded", "P15"))

    def test_power_topology_v2_selector_and_type0(self):
        def topo(b0, b1=0):
            return bytes([0x20, 6, 0x16, 1, 6, 0]) + bytes([b0, b1]) + bytes(0x14)
        self.assertEqual(pwrtables.power_topology(topo(0x24), 0)["status"], "decoded")          # type 4, selector 2: not checked
        self.assertEqual(pwrtables.power_topology(topo(0x21), 0)["status"], "refused")          # type 1, selector 2
        self.assertEqual(pwrtables.power_topology(topo(0x30, 0x50), 0)["status"], "decoded")    # type 0 is skipped
        self.assertEqual(pwrtables.power_topology(topo(0x04, 0x50), 0)["status"], "refused")    # byte 1 0x50

    def test_power_leakage_float_not_finite(self):
        """L1: NaN / infinity become None (JSON has no such numbers)."""
        t = bytes([0x10, 5, 0x15, 1, 0, 1, 0, 0, 0, 0]) + struct.pack("<III", 0x7fc00000, 0x7f800000, 0x3fc00000) + bytes(4)
        s = pwrtables.power_leakage(*at(t))
        self.assertEqual(s["entries"][0]["floats_5_9_13"], [None, None, 1.5])
        json.dumps(s, allow_nan=False)

    def test_power_sensors_header_past_the_file(self):
        """M5: a header size past the end of the file gives 'truncated', not an exception."""
        import power, kepler
        t = bytes([0x20, 40, 13, 1]) + bytes(10)
        self.assertEqual(power.power_sensors(t, 0)["status"], "truncated")
        self.assertEqual(kepler.power_sensors(t, 0, 0, "Kepler")["status"], "truncated")
        self.assertEqual(power.voltage_device(bytes([0x10, 40, 24, 1]) + bytes(10), 0)["status"], "truncated")

    def test_voltage_policy_byte4(self):
        s = pwrtables.voltage_policy(*at(bytes([0x20, 5, 5, 1, 9, 3, 0, 0, 0, 0])))
        self.assertIn("not read", s["header"]["note"])
        s = pwrtables.voltage_policy(*at(bytes([0x10, 5, 9, 1, 9, 1]) + bytes(8)))
        self.assertIn("stores 0", s["header"]["note"])

    def init_image(self, mains, subs=0, ops=20000):
        """BIT 'I' with `mains` script-table entries; every script is `ops` SUB_DIRECT opcodes (to `subs` distinct
        targets) and DONE. Bytes are synthetic."""
        size = 0x400 + 3 * ops + 16 + (subs + 1) * 0x10
        b = bytearray(size)
        bd = {"tokens": [{"id": "I", "version": 1, "size": 0x1c, "rel": 0x100}, {"id": "M", "version": 2, "size": 3, "rel": 0x140}]}
        struct.pack_into("<H", b, 0x100, 0x180)
        for k in range(mains):
            struct.pack_into("<H", b, 0x180 + 2 * k, 0x400)
        o = 0x400
        tail = 0x400 + 3 * ops + 16
        for k in range(ops):
            b[o] = 0x5b; struct.pack_into("<H", b, o + 1, tail + 0x10 * (k % subs) if subs else 0x400); o += 3
        b[o] = 0x71
        for k in range(subs):
            b[tail + 0x10 * k] = 0x71
        return bytes(b), bd

    def test_init_script_time_bound(self):
        """M3: 256 main scripts of 20000 opcodes, with SUB_DIRECT fan-out, decode within the time bound; the image
        opcode budget marks the result partial."""
        for mains, subs in ((256, 0), (256, 256)):
            b, bd = self.init_image(mains, subs)
            t = time.time()
            s = initscript.scripts(b, 0, (0, 0), bd)
            self.assertLess(time.time() - t, 2.0, (mains, subs))
            self.assertEqual((len(s["main_scripts"]), s["main_scripts"][-1]["opcodes"]), (256, 20000))
        b, bd = self.init_image(1, 300, ops=3000)
        s = initscript.scripts(b, 0, (0, 0), bd)
        self.assertEqual((s["status"], len(s["called_scripts"])), ("decoded", 256))
        # 12 distinct starts in one run of END_REPEAT (1 byte): 12 x 20000 opcodes pass the 200000 budget
        n, ops = 12, 20100
        b = bytearray(0x400 + ops + 16)
        struct.pack_into("<H", b, 0x100, 0x180)
        b[0x400:0x400 + ops] = bytes([0x36]) * ops; b[0x400 + ops] = 0x71
        for k in range(n):
            struct.pack_into("<H", b, 0x180 + 2 * k, 0x400 + k)
        s = initscript.scripts(bytes(b), 0, (0, 0), bd)
        self.assertEqual(s["status"], "partial"); self.assertIn("budget", s["opcode_budget"])
        self.assertLessEqual(sum(m["opcodes"] for m in s["main_scripts"]), initscript.MAX_IMAGE_OPS)

class Limits(unittest.TestCase):
    """Expected values: stock's replies (0x2080a61c and 0x2080852a) for the GTX 750 image 05d7ca74, run offline."""
    POWER = {"status": "decoded", "header": {"tgp_index": 2}, "tgp_mw": {"min": 30000, "rated": 38500, "max": 50000, "class": 1}}
    # entry words +2, +4, +6 of the two used rows and an unused row
    THERMAL = bytes([0x10, 6, 28, 3, 0, 255]) + b"".join(struct.pack("<2B3H", c, 0, *w) + struct.pack("<I", 0xa1220064) + bytes([255, 255])
              + struct.pack("<5h", 32000, 96, 32, -2, -194) + bytes(4) for c, w in ((1, (2560, 1920, 3040)), (1, (3040, 3040, 3040)), (0, (0, 0, 0))))

    def test_power_and_temperature_equal_to_stock(self):
        b, a = at(self.THERMAL)
        r = limits.limits({"power_policy": self.POWER, "thermal_policy": therm.thermal_policy(b, a)})
        self.assertEqual(r["power_mw"], {"min": 30000, "default": 38500, "max": 50000})
        self.assertEqual([(t["min"], t["default"], t["max"]) for t in r["temperature_c"]], [(60, 80, 95), (95, 95, 95)])
        self.assertEqual(r["evidence"], ["limits-power", "limits-temperature"])

    @staticmethod
    def writes(*rows, conditional=False, role="masked write"):
        return [{"kind": "called", "index": 0, "register": r, "role": "write" if m is None else role, "mask": m, "data": v,
                 "conditional": conditional, "call_path_conditions": [[]]} for r, m, v in rows]
    # The writes of a GTX 1070 image. Its limits in published nvidia-smi output: slowdown 96, shutdown 99.
    GP104 = ((0x204a0, None, 0xb00), (0x20054, None, 0x8406e00), (0x20054, 0xfffe0007, 0x6300), (0x2070c, None, 0xe106e00),
             (0x20714, None, 0xe106d00), (0x20718, None, 0x2106b00))

    def test_slowdown_and_shutdown(self):
        r = limits.limits({}, self.writes(*self.GP104), "Pascal")
        self.assertEqual((r["slowdown_c"], r["shutdown_c"], r["evidence"]), (96, 99, ["limits-protection"]))
        v100 = ((0x204a0, None, 0x1600), (0x20054, None, 0x8646900), (0x2070c, None, 0xe606900), (0x20714, None, 0xe606800),
                (0x20718, None, 0x2606600))                                                         # Tesla V100 PCIe: 87, 90
        for policy, bit_i, want in (({"header": {"hotspot_offset_c": 15}}, {}, (87, 90)), ({"header": {"hotspot_offset_c": 9.5}}, {}, (92.5, 95.5)),
                                    ({"header": {"hotspot_offset_c": 9.5}}, {"board_project": "G500-0200", "build_number": 0x01573cce}, (87, 90)),
                                    ({"header": {"hotspot_offset_c": 9.5}}, {"board_project": "G500-0200", "build_number": 0x01573ccf}, (92.5, 95.5))):
            r = limits.limits({"thermal_policy": policy, "bit": {"i": {"fields": bit_i}}}, self.writes(*v100), "Volta")
            self.assertEqual((r["slowdown_c"], r["shutdown_c"]), want)

    def test_slowdown_and_shutdown_of_maxwell(self):
        # Writes of a GTX 750 Ti image. The recording of the card ends with 0x1e65, 0x0e63 and 0x0260 in events 3, 5 and 6: 101, 99, 96.
        plain = self.writes((0x2070c, None, 0x1e6e), (0x20714, None, 0xe6c), (0x20718, None, 0x269), (0x2071c, None, 0x66), (0x20798, None, 0x268))
        less9 = self.writes(*((0x20700 + 4 * n, 0xffffff00, 0xf7) for n in (3, 5, 6, 7)), role="add")
        r = limits.limits({}, plain + less9, "Maxwell1")
        self.assertEqual((r["slowdown_c"], r["shutdown_c"]), (96, 101))
        self.assertEqual(initscript.settled(plain + less9, 0x2070c), 0x1e65)
        copied = self.writes((0x2070c, 0xffffff00, None), conditional=True)                              # GM20x: a value of the card
        r = limits.limits({}, plain + copied + less9, "Maxwell2")
        self.assertEqual((r["slowdown_c"], r["shutdown_c"], r["shutdown_unless_card_c"]), (96, None, 101))
        self.assertEqual(limits.limits({}, plain[:-1] + less9, "Maxwell1")["status"], "absent")          # enable word unknown

    def test_no_protection_temperature_without_proof(self):
        self.assertEqual(limits.limits({}, self.writes(*self.GP104), "Kepler")["status"], "absent")
        self.assertEqual(limits.limits({}, self.writes(*self.GP104, conditional=True), "Pascal")["status"], "absent")
        self.assertEqual(limits.limits({}, self.writes((0x20054, 0xfffe0000, 0x6300 | 7)), "Pascal"),
                         limits.limits({}, self.writes((0x20054, None, 0x6300)), "Pascal"))
        self.assertEqual(limits.limits({}, self.writes((0x20054, 0xffffff00, 0x63)), "Pascal")["status"], "absent")
        self.assertNotIn("slowdown_c", limits.limits({}, self.writes(*self.GP104[1:]), "Pascal"))   # hotspot offset unknown

    def test_the_limit_of_each_supply(self):
        # made tables (tests/power_tables.py); 1,001 W and 5,001 W are stock's "no limit"
        policy, topology = pwrpolicy.power_policy(power_tables.version3(), 0), pwrtables.power_topology(power_tables.topology2(), 0)
        rows = {r["policy"]: r for r in limits.limits({"power_policy": policy, "power_topology": topology})["supply_limits"]}
        self.assertEqual(rows[2], {"rail": "INPUT_TOTAL_BOARD", "policy": 2, "class": 1, "min_mw": 125000, "rated_mw": 245000, "max_mw": 260000})
        self.assertEqual((rows[3]["rail"], rows[3]["rated_mw"]), ("INPUT_PEX12V", 66000))
        self.assertEqual((rows[4]["rail"], rows[4]["rated_mw"]), ("INPUT_EXT12V_8PIN0", 240000))
        self.assertEqual((rows[13]["rail"], rows[13]["max_ma"]), ("OUTPUT_NVVDD", 205000))
        self.assertTrue({0, 1, 14}.isdisjoint(rows))
        self.assertNotIn("supply_limits", limits.limits({"power_policy": policy}))

    def test_step_limits_that_rise(self):
        made = power_tables.version3()
        header, size, count, wide = made[1], made[2], made[3], 0x53
        rows = [bytearray(made[header + i * size:header + (i + 1) * size].ljust(wide, b"\0")) for i in range(count)]
        made = made[:2] + bytes([wide]) + made[3:header]
        self.assertEqual(pwrpolicy.power_policy(made + b"".join(rows), 0)["entries"][2]["step_limits"], [45001])
        rows[2][0x2e:0x36] = (10001).to_bytes(4, "little") + (10002).to_bytes(4, "little")
        table = made + b"".join(rows)
        policy = pwrpolicy.power_policy(bytes(table), 0)
        self.assertEqual(policy["status"], "refused")
        self.assertIn("entry 2", policy["reason"])

    def test_the_policy_that_stock_adds(self):
        policy = pwrpolicy.power_policy(power_tables.version3(), 0)
        old = {"board_project": "G413-0000", "build_number": 0x13ce95b}
        self.assertEqual(pwrpolicy.added_by_stock(policy, old), {"policy": 16, "copy_of": 15})      # rows 16 to 19 have class 0
        for other in ({}, dict(old, build_number=0x13ce95c), dict(old, build_number=None), dict(old, board_project="G413-0005")):
            self.assertIsNone(pwrpolicy.added_by_stock(policy, other))
        skipped = [i for i, r in enumerate(policy["entries"]) if r["skipped_by_stock"]]
        for index in [255] + skipped:
            self.assertIsNone(pwrpolicy.added_by_stock(dict(policy, header={"power_target_index": index}), old))
        self.assertIsNone(pwrpolicy.added_by_stock({}, old))
        fermi = {"status": "decoded", "header": {}, "entries": [{"index": 0}]}            # its rows have no "skipped_by_stock"
        for bit_i in ({}, old):
            self.assertIsNone(pwrpolicy.added_by_stock(fermi, bit_i))

    def test_no_power_limit(self):
        for table, text in (({"status": "decoded", "header": {"tgp_index": 255}, "tgp_mw": None}, "not supported"),
                            ({"status": "decoded", "header": {"tgp_index": 20}, "tgp_mw": None}, "entry 20 is not in"),
                            ({"status": "decoded", "header": {"tgp_index": 2}, "tgp_mw": {"min": 0, "rated": 0, "max": 0}}, "zeros")):
            r = limits.limits({"power_policy": table, "thermal_policy": {"status": "absent"}})
            self.assertIsNone(r["power_mw"]); self.assertIn(text, r["power_note"])
        self.assertEqual(limits.limits({})["status"], "absent")

    def test_the_reply_says_why_a_limit_is_missing(self):
        old = {"status": "decoded", "header": {"tgp_index": None}, "tgp_mw": None}                      # a power policy 1.x of Kepler
        r = limits.limits({"power_policy": old, "thermal_policy": {"status": "absent", "reason": "pointer outside the file"}}, (), "Kepler")
        self.assertEqual(r["status"], "absent"); self.assertIn("no field for the board limit", r["reason"]); self.assertIn("outside the file", r["reason"])
        r = limits.limits({"power_policy": self.POWER, "thermal_policy": {"status": "absent", "reason": "pointer outside the file"}}, (), "Pascal")
        self.assertEqual(r["temperature_note"], "thermal policy table: pointer outside the file")
        self.assertIn("slowdown_c and shutdown_c", r["protection_note"])
        self.assertIn("Maxwell to Volta only", limits.limits({"power_policy": self.POWER}, (), "Kepler")["protection_note"])
        r = limits.limits({"power_policy": self.POWER}, (), "Fermi")
        self.assertEqual(r["status"], "absent"); self.assertIn("Fermi is not supported", r["reason"])

    def test_a_cut_image_is_said(self):
        r = limits.limits({"power_policy": self.POWER, "init_scripts": {"status": "partial"}}, (), "Pascal")
        self.assertIn("did not read completely (partial)", r["protection_note"])
        x = dcb43.xref({"status": "truncated", "outputs": []}, None, "Pascal")
        self.assertEqual(x["status"], "truncated"); self.assertIn("cut off", x["display_id_note"])

    def test_the_display_id_rule_is_marked_for_old_chips(self):
        d = {"status": "decoded", "outputs": []}
        self.assertIn("assumption", dcb43.xref(d, None, "Tesla")["display_id_note"])
        self.assertNotIn("display_id_note", dcb43.xref(d, None, "Pascal"))

class Integration(unittest.TestCase):
    def test_board_image_integrated(self):
        """A synthetic Pascal image that carries every board table, a GPIO table and an init script."""
        d = inventory.describe_bytes(bytes(synth.build(pascal=True, board=True)))["decoded"]
        for k in ("gpio", "board_xref", "init_scripts", "thermal_device", "thermal_channel", "thermal_policy",
                  "voltage_policy", "power_topology", "power_leakage", "thermal_adjustment", "thermal_monitor"):
            self.assertEqual(d[k]["status"], "decoded", k)
        self.assertEqual(d["gpio"]["hotplug_pins"], {"A": 3, "C": 9})
        self.assertEqual([o["hotplug_gpio_pins"] for o in d["board_xref"]["outputs"]], [{"A": 3}, {"B": None}])
        self.assertEqual((d["init_scripts"]["complete"], d["init_scripts"]["main_scripts"][0]["opcodes"]), (1, 3))
        self.assertEqual(d["thermal_channel"]["entries"][0]["device_class"], 1)
        self.assertEqual((d["thermal_policy"]["entries"][0]["policy_type"], d["power_leakage"]["entries"][0]["d5"]), (1, 77))
        self.assertEqual(d["power_topology"]["channels"][0]["sensor_index"], 2)
        self.assertNotIn("r470_note", d["board_xref"])

    def test_inventory_record_has_the_board_sections(self):
        for kw in ({}, {"pascal": True}, {"kepler": True}):
            r = inventory.describe_bytes(bytes(synth.build(**kw)))
            d = r["decoded"]
            for k in ("gpio", "board_xref", "init_scripts", "thermal_device", "thermal_channel", "thermal_policy",
                      "voltage_policy", "power_topology", "power_leakage", "thermal_adjustment", "thermal_monitor"):
                self.assertIn(k, d)
                self.assertIn(d[k]["status"], ("decoded", "absent", "truncated", "refused", "unsupported", "partial"), k)

    def test_cli(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a.rom")
            with open(p, "wb") as f:
                f.write(bytes(synth.build()))
            done = subprocess.run([sys.executable, "-m", "vbioslab", "initscripts", p, p], cwd=os.path.join(HERE, ".."),
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn('"A"', done.stdout)

if __name__ == "__main__":
    unittest.main()
