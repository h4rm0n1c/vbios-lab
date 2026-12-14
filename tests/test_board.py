"""Tests of the 0.5.0 board decoders: GPIO, thermal tables, voltage policy, power topology / leakage, DCB 4.3 header,
board cross-references and init-script framing. All bytes are synthetic (built here)."""
import os, random, struct, subprocess, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import gpio, therm, pwrtables, dcb43, initscript, display, synth, inventory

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
        b, a = at(bytes([0x10, 4, 10, 1]) + bytes(10))
        self.assertEqual(therm.thermal_device(b, a)["status"], "refused")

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
        self.assertEqual((e[0]["device_index"], e[0]["provider_index"], e[0]["byte3_low"], e[0]["byte3_bit4"], e[0]["device_class"]),
                         (0, 1, 4, 1, 1))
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
        self.assertEqual(s["entries"][0], {"channel_index": 0, "word1": 0xfff0, "word3": 32, "index": 0})
        pol = bytearray([0x10, 11, 0x1c, 2, 1, 2, 3]) + struct.pack("<H", 0x1234) + bytes([5, 3])
        e = bytearray(0x1c); e[0] = 1; e[1] = 2; struct.pack_into("<HHHI", e, 2, 10, 20, 30, 4 << 28 | 1 << 31 | 0x55 << 16 | 7)
        e[12], e[13] = 9, 8; struct.pack_into("<hhhhh", e, 14, -1, 2, -3, 4, -5); struct.pack_into("<I", e, 24, 3 << 16 | 0x77)
        pol += e + bytes([2]) + bytes(0x1b)
        b, a = at(bytes(pol))
        s = therm.thermal_policy(b, a)
        self.assertEqual(s["status"], "decoded")
        x = s["entries"][0]
        self.assertEqual((x["policy_type"], x["d8_bit31"], x["d8_low16"], x["d8_bits16_19"], x["d8_bits20_23"]), (4, 1, 7, 5, 5))
        self.assertEqual((x["byte12"], x["byte13"], x["s16_14_22"]), (9, 8, [-1, 2, -3, 4, -5]))
        self.assertEqual((x["d24_low16"], x["d24_bit16"], x["d24_bit17"]), (0x77, 1, 1))
        self.assertEqual(s["header"]["word7"], 0x1234); self.assertEqual(s["header"]["byte10_bits"], [1, 1])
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
        self.assertEqual(e[0]["byte0"], 2)
        self.assertEqual((e[1]["pair"], e[1]["index_a"], e[1]["index_b"], e[1]["word5"]), ([0, 1], 0x1ff, 0x2ff, 50))
        self.assertEqual((e[2]["word5"], e[2]["d9"], e[2]["d13"]), (0x20, 7, 8))
        self.assertTrue(e[3]["skipped_by_stock"])
        self.assertIn("not used", s["header"]["note"])
        t = bytearray([0x10, 5, 9, 1, 0, 2]) + struct.pack("<II", 0xffff0001, 0)
        e = pwrtables.voltage_policy(*at(bytes(t)))["entries"][0]
        self.assertEqual((e["index_a"], e["index_b"]), (0xffff, 0xffff))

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
        self.assertEqual((c0["sensor_index"], c0["provider_index"], c0["sel"]), (2, 1, 0))
        self.assertEqual((c1["type"], c1["sel"], c1["index_a"], c1["index_b"]), (4, 1, 8, 0x10))
        r = s["relationships"][0]
        self.assertEqual((r["type"], r["dwords"], r["byte26_low3"]), (4, [1, 2, 3, 4, 5, 6], 5))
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
        for fn, t in tables:
            for n in range(len(t) + 1):
                s = fn(t[:n], 0)
                self.assertIn(s["status"], ("decoded", "absent", "truncated", "refused", "unsupported"), (fn, n, s))
            for _ in range(200):
                m = bytearray(t)
                for _ in range(4):
                    m[rnd.randrange(len(m))] = rnd.randrange(256)
                fn(bytes(m), 0)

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

    def test_header_35_fields(self):
        h = bytearray([0x41, 35, 0, 8]) + struct.pack("<HI", 0x10, display.DCB_SIG) + struct.pack("<6H", 1, 2, 3, 4, 5, 6)
        h += bytes([1]) + struct.pack("<HHII", 7, 8, 9, 10)
        x, _ = dcb43.header(*at(bytes(h)))
        self.assertEqual((x["gpio_ptr"], x["connector_ptr"], x["switched_outputs_ptr"], x["connector_patch_ptr"]), (1, 6, 8, 10))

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
        b, bd = self.image([bytes([0x74, 1, 0, 0xb2, 1, 2, 3, 0x71]), bytes([0x7b, 0, 0, 0, 0, 0, 0x71])])
        s = initscript.scripts(b, 0, (0, 0), bd)
        self.assertEqual(s["status"], "partial")
        self.assertEqual((s["main_scripts"][0]["opcodes"], s["main_scripts"][0]["stop_opcode"]), (1, "0xb2"))
        self.assertEqual(s["main_scripts"][1]["stop_opcode"], "AND")
        self.assertEqual(s["stop_opcodes"], ["0xb2", "AND"])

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

class Integration(unittest.TestCase):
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
