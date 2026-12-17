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


def image_with(code):
    rom = bytearray(synth.build(pascal=True, board=True))
    rom[SCRIPT:SCRIPT + len(code)] = code
    return bytes(rom)


class InitRegisterTests(unittest.TestCase):
    def parse(self, code):
        with tempfile.NamedTemporaryFile(suffix=".rom") as f:
            f.write(image_with(code)); f.flush()
            return initscript.registers(f.name)

    def test_direct_write_and_masked_write(self):
        out = self.parse(b"\x7a" + struct.pack("<II", 0x1234, 0x55) +
                         b"\x6e" + struct.pack("<III", 0x2340, 0xff00, 0x1200) + b"\x71")
        self.assertEqual([r["role"] for r in out["records"]], ["write", "masked write"])
        self.assertEqual(out["records"][1]["mask"], 0xff00)
        self.assertEqual(out["records"][1]["data"], 0x1200)
        self.assertEqual(out["summary"]["writes"], 2)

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
        self.assertTrue(all(r["role"] == "strap-indexed write" for r in rows))

    def test_condition_read_and_conditional_write(self):
        code = b"\x75\x01\xac" + struct.pack("<III", 0x1000, 0xff, 0x05) + \
               b"\x7a" + struct.pack("<II", 0x1004, 2) + b"\x72\x7a" + struct.pack("<II", 0x1008, 3) + b"\x71"
        rows = self.parse(code)["records"]
        self.assertEqual([r["role"] for r in rows], ["read for condition", "write", "write"])
        self.assertEqual([r["conditional"] for r in rows], [True, True, False])

    def test_register_copy_read_role(self):
        code = b"\x90" + struct.pack("<II", 0x2000, 0x3000) + b"\x71"
        rows = self.parse(code)["records"]
        self.assertEqual([r["role"] for r in rows], ["read", "write"])
        self.assertEqual([r["register"] for r in rows], [0x2000, 0x3000])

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
            b, base, exp, bd = initscript._read_image(f.name)
            sec = initscript.scripts(b, base, exp, bd)
            script = sec["main_scripts"][0]
            walked = initscript.walk(b, base, script["rel"], sec["strap_data_count"])
            starts, at = [], base + script["rel"]
            for op in walked["ops"]:
                starts.append(at)
                n, why = initscript.length(b, at, sec["strap_data_count"])
                self.assertIsNone(why); at += n
            rows = initscript.registers(f.name)["records"]
            self.assertEqual([r["offset"] for r in rows], [starts[0], starts[1]])
            self.assertEqual([b[r["offset"]] for r in rows], [0x7a, 0x6e])


if __name__ == "__main__":
    unittest.main()
