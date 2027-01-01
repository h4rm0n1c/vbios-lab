import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import initscript
import synth


SCRIPT = synth.ITOK + 0x40


def image_with(code, condition_ptr=0, conditions=()):
    rom = bytearray(synth.build(pascal=True, board=True))
    rom[SCRIPT:SCRIPT + len(code)] = code
    if condition_ptr:
        struct.pack_into("<H", rom, synth.ITOK + 6, condition_ptr)
        for i, row in enumerate(conditions):
            at = condition_ptr + i * 12
            if at + 12 <= len(rom): struct.pack_into("<III", rom, at, *row)
    return bytes(rom)


class InitRegisterTests(unittest.TestCase):
    def parse(self, code, condition_ptr=0, conditions=()):
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(image_with(code, condition_ptr, conditions)); f.flush()
            return initscript.registers(f.name)

    def test_direct_write_and_masked_write(self):
        out = self.parse(b"\x7a" + struct.pack("<II", 0x1234, 0x55) +
                         b"\x6e" + struct.pack("<III", 0x2340, 0xff00, 0x1200) + b"\x71")
        self.assertEqual([r["role"] for r in out["records"]], ["write", "masked write"])
        self.assertEqual(out["records"][1]["mask"], 0xff00)
        self.assertEqual(out["records"][1]["data"], 0x1200)
        self.assertEqual(out["summary"]["writes"], 2)
        self.assertEqual(out["summary"]["write_only"]["distinct_registers"], 2)
        self.assertEqual(out["summary"]["write_only"]["by_block"], {"0x001000": 1, "0x002000": 1})
        self.assertEqual(out["summary"]["read_only"]["distinct_registers"], 0)

    def test_sequence_write(self):
        code = b"\x58" + struct.pack("<IBII", 0x4000, 2, 0x11, 0x22) + b"\x71"
        rows = self.parse(code)["records"]
        self.assertEqual([(r["register"], r["data"]) for r in rows], [(0x4000, 0x11), (0x4004, 0x22)])
        self.assertEqual(rows[0]["role"], "sequence write")

    def test_strap_indexed_values(self):
        strap_count = 7
        values = list(range(1, 15))
        code = b"\x8f" + struct.pack("<IBB", 0x5000, 8, 2) + struct.pack("<14I", *values) + b"\x71"
        rows = self.parse(code)["records"]
        self.assertEqual([r["register"] for r in rows], [0x5000, 0x5008])
        self.assertEqual([r["data"] for r in rows], [values[:strap_count], values[strap_count:]])
        self.assertTrue(all(r["role"] == "strap-selected write" for r in rows))
        self.assertTrue(rows[0]["strap_dependent"])
        self.assertEqual(rows[0]["strap_values"], [{"strap_index": i, "value": v} for i, v in enumerate(values[:strap_count])])

    def test_register_array_reiterate(self):
        # Two target addresses followed by two two-value data groups.
        code = b"\xaf\x02\x02" + struct.pack("<6I", 0x6000, 0x6004, 0x11, 0x22, 0x33, 0x44) + b"\x71"
        rows = self.parse(code)["records"]
        self.assertEqual([(r["register"], r["data"]) for r in rows],
                         [(0x6000, [0x11, 0x33]), (0x6004, [0x22, 0x44])])
        self.assertTrue(all(r["role"] == "write" for r in rows))

    def test_condition_read_and_conditional_write(self):
        code = b"\x75\x01\xac" + struct.pack("<III", 0x1000, 0xff, 0x05) + \
               b"\x7a" + struct.pack("<II", 0x1004, 2) + b"\x72\x7a" + struct.pack("<II", 0x1008, 3) + b"\x71"
        rows = self.parse(code)["records"]
        self.assertEqual([r["role"] for r in rows], ["read for condition", "write", "write"])
        self.assertEqual([r["conditional"] for r in rows], [True, True, False])

    def test_condition_table_references_and_unreferenced_rows(self):
        rows = [(0xe8d0, 0x10, 0x10), (0x1234, 0xff, 0x11), (0x5678, 0x0f, 0x03)]
        code = b"\x75\x00\x56\x02\x01\xb1\x01\x01\x71"
        out = self.parse(code, 0x1d00, rows)
        records = out["records"]
        table = [r for r in records if r["kind"] == "condition_table"]
        refs = [r for r in records if r.get("condition_id") is not None and r["kind"] != "condition_table"]
        self.assertEqual([r["index"] for r in table], [0, 1, 2])
        self.assertEqual([r["register"] for r in table], [0xe8d0, 0x1234, 0x5678])
        self.assertEqual([(r["opcode"], r["condition_id"], r["register"]) for r in refs],
                         [("0x75", 0, 0xe8d0), ("0x56", 2, 0x5678), ("0xb1", 1, 0x1234)])
        self.assertEqual(out["summary"]["condition_table_status"], "decoded")

    def test_condition_table_bounds(self):
        code = b"\x75\x01\x71"
        out = self.parse(code, 0x1ff8, [(0x1000, 0xff, 0)])
        self.assertEqual(out["summary"]["condition_table_status"], "truncated")
        self.assertFalse(any(r["kind"] == "condition_table" for r in out["records"]))
        self.assertFalse(any(r.get("condition_id") == 1 for r in out["records"]))

    def test_register_copy_read_role(self):
        code = b"\x90" + struct.pack("<II", 0x2000, 0x3000) + b"\x71"
        rows = self.parse(code)["records"]
        self.assertEqual([r["role"] for r in rows], ["read", "copy"])
        self.assertEqual([r["register"] for r in rows], [0x2000, 0x3000])
        self.assertEqual(rows[1]["source_register"], 0x2000)

    def test_index_byte_array_copy_fields(self):
        code = b"\x96" + struct.pack("<IBBBIIB", 0x1000, 2, 0xf0, 3, 0x2000, 0xff00, 4) + b"\x71"
        rows = self.parse(code)["records"]
        dest = next(r for r in rows if r["register"] == 0x2000)
        self.assertEqual(dest["role"], "copy")
        self.assertEqual((dest["source_register"], dest["source_shift"], dest["source_mask"],
                          dest["destination_mask"], dest["destination_shift"]), (0x1000, 2, 0xf0, 0xff00, 4))

    def test_hbm_port_length_and_unknown_opcode(self):
        write = b"\x7a" + struct.pack("<II", 0x2000, 9) + b"\x71"
        # bit counts 72, 32 and 33 take 3, 1 and 2 dwords per item; two items in the second case
        for head, size in ((b"\xb2\xff\xff\xff\xff\x12\x48\x01", 14), (b"\xb2\x01\x00\x00\x00\x0b\x20\x02", 12), (b"\xb2" + bytes(5) + b"\x21\x01", 10)):
            out = self.parse(head + bytes([0x7a]) * size + write)
            self.assertTrue(out["complete"])
            self.assertEqual([r["register"] for r in out["records"]], [0x2000])
        out = self.parse(b"\xb6" + bytes(5) + write)
        self.assertEqual((out["complete"], out["scripts"][0]["stop_opcode"], out["scripts"][0]["stop_offset"]), (False, "0xb6", SCRIPT))
        self.assertEqual(out["summary"]["write_only"]["distinct_registers"], 0)

    def test_boot_condition_block(self):
        inner = b"\x7a" + struct.pack("<II", 0x2000, 7)
        after = b"\x7a" + struct.pack("<II", 0x3000, 8) + b"\x71"
        rows = self.parse(b"\x3a\x0c\x0a" + inner + b"\x72" + after)["records"]
        self.assertEqual([(r["register"], r["conditional"]) for r in rows], [(0x2000, True), (0x3000, False)])
        c = rows[0]["in_script_conditions"][0]
        self.assertEqual((c["generic_id"], c["test"], c["negated"]), (12, "HBM code in the fuses is 0x41", False))
        # skipped: an unknown id, a block that does not end in RESUME, a block that its opcodes do not fill
        for block in (b"\x3a\x12\x0a" + inner + b"\x72", b"\x3a\x08\x09" + inner, b"\x3a\x08\x0b" + inner + b"\x72\x7a"):
            self.assertEqual([r["register"] for r in self.parse(block + after)["records"]], [0x3000])

    def test_boot_program_opcode_table(self):
        text = b"\x001b\x001b1w\x002b\x003b\x002d\x002w\x00"          # offsets: 1b = 1, 2b = 9, 2d = 15
        pairs = b"\x33\x01\x36\x00\x38\x00\x3a\x09\x7a\x0f\xff\x00\x00"
        data = b"\x11" * 7 + pairs + text
        data += bytes(-len(data) % 4) + struct.pack("<5I", 0x200, 0x210, 0x220, 0x230, 0x240)
        table = initscript.interpreter(bytes(0x400) + data, 0x400)
        self.assertEqual(table, {0x33: ("1b", 0x200), 0x36: ("", 0x210), 0x38: ("", 0x220), 0x3a: ("2b", 0x230), 0x7a: ("2d", 0x240)})
        self.assertIsNone(initscript.interpreter(bytes(0x400) + data[:-4], 0x400))                 # a handler is missing
        self.assertIsNone(initscript.interpreter(bytes(0x400) + data, 0x23f))                      # not the code size
        self.assertIsNone(initscript.interpreter(bytes(0x800), 0x400))

    def test_call_path_conditions_include_negation_and_row(self):
        main = b"\x75\x00\x38\x5b" + struct.pack("<H", 0x1d00) + b"\x71"
        rom = bytearray(image_with(main, 0x1e00, [(0x1000, 0xff, 1)]))
        rom[0x1d00:0x1d0a] = b"\x7a" + struct.pack("<II", 0x2000, 7) + b"\x71"
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(rom); f.flush(); out = initscript.registers(f.name)
        row = next(r for r in out["records"] if r.get("register") == 0x2000)
        step = row["call_path_conditions"][0][0]
        gate = step["conditions"][0]
        self.assertEqual((step["opcode"], step["name"]), ("0x5b", "SUB_DIRECT"))
        self.assertEqual((gate["condition_id"], gate["register"], gate["mask"], gate["value"], gate["negated"]),
                         (0, 0x1000, 0xff, 1, True))

    def test_condition_register_outside_bar0_is_suspect(self):
        out = self.parse(b"\x75\x00\x71", 0x1d00, [(0x4061c030, 0xff, 1)])
        row = next(r for r in out["records"] if r["kind"] == "condition_table")
        self.assertTrue(row["suspect_register"])
        self.assertEqual(out["summary"]["condition_table_bound"]["rows"], 1)

    def test_layout_mismatch_emits_no_operands(self):
        # INIT_COPY has a stock fixed part that differs from its XML layout.
        code = b"\x37" + bytes(10) + b"\x71"
        out = self.parse(code)
        self.assertEqual(out["records"], [])
        self.assertEqual(out["summary"]["layout_mismatch"][0]["opcode"], "0x37")

    def test_operand_offsets_are_walk_framing_offsets(self):
        code = b"\x7a" + struct.pack("<II", 0x1234, 1) + b"\x6e" + \
               struct.pack("<III", 0x5678, 0xffffffff, 2) + b"\x71"
        rom = image_with(code)
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(rom); f.flush()
            b, base, exp, bd, _end = initscript._read_image(f.name)
            sec = initscript.scripts(b, base, exp, bd)
            script = sec["main_scripts"][0]
            walked = initscript.walk(b, base, script["rel"], sec["strap_data_count"])
            starts, at = [], base + script["rel"]
            for op in walked["ops"]:
                starts.append(at)
                n, why = initscript.length(b, at, sec["strap_data_count"])
                self.assertIsNone(why); at += n
            rows = initscript.registers(f.name)["records"]
            self.assertEqual([r["offset"] for r in rows], [starts[0] - base, starts[1] - base])
            self.assertEqual([r["file_offset"] for r in rows], starts[:2])
            self.assertEqual([b[r["file_offset"]] for r in rows], [0x7a, 0x6e])

    def test_image_and_file_offsets_differ_for_prefixed_rom(self):
        code = b"\x7a" + struct.pack("<II", 0x1234, 1) + b"\x71"
        rom = image_with(code)
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            prefix = b"prefix-rom!"
            f.write(prefix + rom); f.flush()
            row = initscript.registers(f.name)["records"][0]
            self.assertEqual(row["offset"], SCRIPT)
            self.assertEqual(row["file_offset"], len(prefix) + SCRIPT)


if __name__ == "__main__":
    unittest.main()
