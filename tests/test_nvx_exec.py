"""The parts of nvx-exec that need neither Unicorn nor a file of NVIDIA."""
import hashlib, lzma, os, struct, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_environ, _path = dict(os.environ), list(sys.path)
sys.path.insert(0, str(ROOT / "nvx"))
import nvx_exec as nx                                         # it sets VBIOSLAB_CONFIG and HOME for itself: not for the other tests
os.environ.clear()
os.environ.update(_environ)
sys.path[:] = _path

CARD = "PCIDEV 0a00 10de1380 0 fd000000 d000000c 0 e000000c 0 c001 0 1000000 10000000 0 2000000 0 80 0 nvidia\n"


def expansion_rom(device, before=0, bytes_=1024):
    """A file with one expansion ROM of this device after `before` other bytes."""
    rom = bytearray(bytes_)
    rom[:3], rom[0x18:0x1a] = b"\x55\xaa" + bytes([bytes_ // 512]), struct.pack("<H", 0x40)
    rom[0x40:0x58] = b"PCIR" + struct.pack("<HH6x", 0x10de, device)[:6] + b"\x18\0\0\0\0\3" + struct.pack("<H3xBxx", bytes_ // 512, 0x80)
    return b"\xee" * before + bytes(rom)


class Files(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def file(self, name, data):
        path = Path(self.folder.name) / name
        with (lzma.open(path, "wb") if name.endswith(".xz") else open(path, "wb")) as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        return str(path)


class Traces(Files):
    ROWS = "r 0 117000a2\nw e208 600\nr e208 601\nr 300000 PROM\nr 9010 KEY\nr 0 117000a3\n"

    def test_the_compact_form_reads_like_an_mmiotrace(self):
        long = "".join(f"{k.upper()} 4 {n}.0 1 {0xfd000000 + int(a, 16):#x} {int(v, 16):#x} 0x0 0\n"
                       for n, (k, a, v) in enumerate(w.split() for w in self.ROWS.splitlines()) if v not in ("PROM", "KEY"))
        for name in ("t.txt", "t.txt.xz"):
            card, first, _state, later = nx.read_mmiotrace(self.file(name, CARD + self.ROWS))
            self.assertEqual((card, first), ((0x1380, 0xfd000000), {0: 0x117000a2}))  # e208 was written before it was read
            self.assertEqual(later[0], [0x117000a2, 0x117000a3])
            want = nx.read_mmiotrace(self.file("m.txt", CARD + long))
            self.assertEqual((card, first, later), (want[0], want[1], want[3]))
            self.assertEqual(list(nx.trace_accesses(self.file(name, CARD + self.ROWS))), list(nx.trace_accesses(self.file("m.txt", CARD + long))))

    def test_the_shipped_recording_describes_its_card(self):
        path = ROOT / "nvx/recordings/gm107-start/trace.txt.xz"
        card = nx.mmiotrace_card(path)
        self.assertEqual((card["bus"], card["slot"], card["device"]), (0x0a, 0, 0x1380))
        self.assertEqual(card["bars"], [(0xfd000000, 0x1000000), (0xd0000000, 0x10000000), (0xe0000000, 0x2000000)])
        self.assertEqual(nx.read_mmiotrace(path)[1][0], 0x117000a2)

    def test_what_is_wrong_with_a_trace(self):
        for text, reason in ((self.ROWS, "no PCIDEV line"), (CARD + "hello\n", "nor in the compact form")):
            with self.assertRaisesRegex(nx.Missing, reason):
                nx.read_mmiotrace(self.file("t.txt", text))
        with self.assertRaisesRegex(nx.Missing, "not complete"):
            nx.mmiotrace_card(self.file("t.txt", "PCIDEV 0a00 10de1380 0 c001\n" + self.ROWS))
        cut = Path(self.file("whole.xz", (CARD + self.ROWS) * 99)).read_bytes()[:-10]
        path = self.file("cut", cut)
        os.rename(path, path + ".xz")
        for reader in (nx.read_mmiotrace, lambda p: list(nx.trace_accesses(p))):
            with self.assertRaisesRegex(nx.Missing, "cannot be read to its end"):
                reader(path + ".xz")
        with self.assertRaisesRegex(nx.Missing, "compact form has no times"):
            nx.read_mmiotrace(self.file("t.txt", CARD + self.ROWS), at=1.0)

    def test_all_missing_pci_facts_come_at_once(self):
        path = self.file("t.txt", "PCIDEV 0100 10de1380 10 f0000000 0 0 0 0 0 0 1000000 0 0 0 0 0 0 nvidia\nr 0 117000a2\n")
        with self.assertRaises(nx.Missing) as error:
            nx.pci_identity({0: 0x117000a2}, expansion_rom(0x13ba), nx.mmiotrace_card(path))
        for part in ("PCI subsystem", "PCI class", "BAR1", "BAR3"):
            self.assertIn(part, str(error.exception))


class StoredWorlds(unittest.TestCase):
    def test_a_message_does_not_make_the_stored_worlds_old(self):
        text = Path(nx.__file__).read_text()
        self.assertEqual(nx.world_code(text), nx.world_code(text.replace("building the world: ", "still at ")))
        self.assertNotEqual(nx.world_code(text), nx.world_code(text.replace("0xe208] = 0xffffffff", "0xe208] = 0xfffffffe")))


class Values(unittest.TestCase):
    def test_a_value_that_looks_hexadecimal_is_not_read_as_decimal(self):
        self.assertEqual(nx.pairs(["e208=0x600", "21c04=1", "10=0xffffffff"]), {0xe208: 0x600, 0x21c04: 1, 0x10: 0xffffffff})
        self.assertEqual(nx.pairs(["e208=a"]), {0xe208: 10})
        for text in ("e208=600", "e208=10", "e208=6ff", "e208=", "e208=-1", "e208=+10", "e208=0x100000000", "e208", "zz=1"):
            with self.assertRaises(nx.Missing):
                nx.pairs([text])


class PascalStart(Files):
    """pascal_start() and start_doubt(), with a file in the place of the public P40 recording."""

    def setUp(self):
        super().setUp()
        trace = Path(self.file("trace.txt.gz", b"not the recording"))
        for target, name, value in ((nx.fw.nvx_where, "P40_TRACE", trace), (nx.fw.nvx_where, "P40_ROM", trace.parent / "vbios.rom"),
                                    (nx, "P40_SHA256", hashlib.sha256(b"not the recording").hexdigest())):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_recorded_card_is_as_recorded(self):
        _trace, _rom, plan = nx.pascal_start("GP102", self.file("p40.rom", expansion_rom(0x1b38)))
        self.assertEqual(plan["words"], {})
        self.assertEqual(nx.pascal_assume(plan, {}), nx.P40_ASSUME)

    def test_another_card_gets_its_ids_and_nothing_else(self):
        _trace, _rom, plan = nx.pascal_start("GP104", self.file("p4.rom", expansion_rom(0x1bb3)))
        self.assertEqual({o: v for o, v in plan["words"].items() if o in (0, 0xa00, 0x88000)},
                         {0: 0x134000a1, 0xa00: 0x134a1000, 0x88000: 0x1bb310de})
        self.assertTrue(set(plan["words"]) <= {0, 0xa00, 0x88000, 0x88008, 0x8802c, 0x88040})
        self.assertEqual(nx.pascal_assume(plan, {0x10a0a4: 1, 5: 2}), {**nx.P40_ASSUME, 0x10a0a4: 1, 5: 2})
        _trace, _rom, plan = nx.pascal_start("GP102", self.file("ti.rom", expansion_rom(0x1b06)))
        self.assertNotIn(0, plan["words"])                                # the chip is the recorded one
        self.assertEqual(plan["words"][0x88000], 0x1b0610de)

    def test_what_is_refused(self):
        with self.assertRaisesRegex(nx.Missing, "needs --rom"):
            nx.pascal_start("GP104", None)
        with self.assertRaisesRegex(nx.Missing, "needs --rom"):
            nx.pascal_start("GP102", None)                                # and there is no deps/p40/vbios.rom
        with self.assertRaisesRegex(nx.Missing, "--chip is GP106"):
            nx.pascal_start("GP106", self.file("p4.rom", expansion_rom(0x1bb3)))
        with mock.patch.object(nx, "P40_SHA256", "0" * 64), self.assertRaisesRegex(nx.Missing, "not the public Tesla P40 recording"):
            nx.pascal_start("GP102", self.file("p40.rom", expansion_rom(0x1b38)))

    def test_a_success_on_a_failed_initialiser_is_marked(self):
        world = nx.World.__new__(nx.World)
        world.not_ran = ["_nv031502rm gpu 0 (all of load): fault", "_nv051860rm gpu Pmu-0x8 0: fault"]
        self.assertEqual(nx.broken_objects(world), {"Pmu"})               # a stage is not an object
        rec = dict(ok=True, **{"return": 0}, given=[bytes(4)], buffers=[(1, b"\1\0\0\0")], read_objects=["Pmgr"])
        self.assertEqual(nx.start_doubt(world, rec), "")
        self.assertIn("it read Pmu", nx.start_doubt(world, {**rec, "read_objects": ["Pmgr", "Pmu"]}))
        self.assertIn("nothing into its buffers", nx.start_doubt(world, {**rec, "buffers": [(1, bytes(4))]}))
        self.assertEqual(nx.start_doubt(world, {**rec, "return": 0x40, "buffers": [(1, bytes(4))]}), "")    # refusal_doubt
        world.not_ran = []
        self.assertEqual(nx.start_doubt(world, {**rec, "buffers": [(1, bytes(4))]}), "")


class OtherRom(Files):
    def world(self, rom, first, assumed=()):
        world = nx.World.__new__(nx.World)
        world.first, world.assumed, world.holds = dict(first), dict(assumed), {}
        world.other_rom = world.describe_rom(rom)
        world.swap_rom(rom)
        return world

    def test_the_recorded_prom_goes_and_e208_names_the_place(self):
        rom = self.file("k.rom", expansion_rom(0x13ba, before=0x600))
        world = self.world(rom, {0: 0x117000a2, 0x300000: 0xeb7baa55, 0x3ffffc: 1, 0x400000: 2})
        self.assertEqual(world.first, {0: 0x117000a2, 0x400000: 2, 0xe208: 0x601})
        self.assertEqual(world.holds[0xe208], 0xffffffff)
        self.assertEqual(world.other_rom, "k.rom (10de:13ba)")
        self.assertEqual(self.world(self.file("p.rom", expansion_rom(0x1380)), {}).first, {0xe208: 0})
        stray = self.world(self.file("s.rom", b"\x55\xaa" + bytes(0x5fe) + expansion_rom(0x13ba)), {})
        self.assertEqual(stray.first, {0xe208: 0x601})        # a 55 AA without a PCIR header is no image
        self.assertEqual(self.world(rom, {0xe208: 0x801}, {0xe208: 0x801}).first, {0xe208: 0x801})

    def test_a_file_that_cannot_be_the_vbios_of_a_gm107_card_is_refused(self):
        whole = expansion_rom(0x13ba)
        for name, data, reason in (("no image", b"text" * 99, "no expansion ROM"), ("no header", b"\x55\xaa" + bytes(0x100), "no expansion ROM"),
                                   ("header at the end", whole[:0x44], "no expansion ROM"), ("cut", whole[:0x200], "cut off"),
                                   ("Pascal", expansion_rom(0x1b81), "VBIOS of a GP104"), ("Maxwell 2", expansion_rom(0x13c0), "VBIOS of a GM204"),
                                   ("too long", whole + bytes(0x100000), "PROM window")):
            with self.subTest(name), self.assertRaisesRegex(nx.Missing, reason):
                self.world(self.file("x.rom", data), {})
        with self.assertRaisesRegex(nx.Missing, "No such file"):
            self.world("/nowhere.rom", {})

    def test_the_label_names_what_is_doubtful_in_the_file(self):
        self.assertIn("CHIP NOT KNOWN", self.world(self.file("u.rom", expansion_rom(0xfffe)), {}).other_rom)
        more = bytearray(expansion_rom(0x13ba))
        more[0x55] = 0                                        # not the last image, and none follows
        self.assertIn("INCOMPLETE", self.world(self.file("i.rom", bytes(more)), {}).other_rom)

    def test_the_first_line_of_a_reply_says_mixed_and_no_vbios(self):
        world = nx.World.__new__(nx.World)
        for name, value in dict(chip="GM107", trace="t", trace_time=None, ran=[], not_ran=[], other_rom="k.rom (10de:13ba)", has_vbios=True, assumed={},
                                answered={}, card=None, prepare_invented=set(), how="loaded").items():
            setattr(world, name, value)
        self.assertIn("MIXED: the registers of the recorded card with the VBIOS k.rom", world.short([]))
        self.assertNotIn("NO VBIOS", world.short([]))
        world.other_rom, world.has_vbios = "", False
        self.assertNotIn("MIXED", world.short([]))
        self.assertIn("NO VBIOS", world.short([]))
        world.not_ran = ["_nv031503rm gpu (all of preinit): limit", "_nv037356rm gpu OBJINFOROM: returned 0x56"]
        self.assertEqual(set(world.failed_objects()), {"gpu", "OBJINFOROM"})


class PascalLabel(unittest.TestCase):
    def test_only_gp107_says_that_it_does_not_work_yet(self):
        for chip in nx.PASCAL:
            world = nx.World.__new__(nx.World)
            for name, value in dict(chip=chip, pascal={"chip": chip, "rom": "k.rom", "words": {0: 1}, "subsystem": True}, not_ran=[], trace="t",
                                    trace_time=None, ran=[], other_rom="", has_vbios=True, assumed={}, answered={}, card=None,
                                    prepare_invented=set(), prepare_pmu=0, how="loaded").items():
                setattr(world, name, value)
            text = world.short([])
            self.assertIn("MIXED: the registers of a Tesla P40", text)
            self.assertEqual("GP107 DOES NOT WORK YET" in text, chip == "GP107", chip)


class RomWindow(unittest.TestCase):
    def test_a_value_by_hand_wins_over_the_rom_file(self):
        world = nx.World.__new__(nx.World)
        for name, value in dict(stored={}, supplied={}, assumed={}, latch=False, latched={}, link=0, pmu={"after": {}}, narrow=set(), identity={},
                                other_rom="k", first={0xe208: 0}, rom_flash=(bytes(range(16)), 0)).items():
            setattr(world, name, value)
        self.assertEqual(world.register(0x300004, 4), (0x07060504, nx.FROM_ROM))
        world.supplied = {0x300004: 0xaabbccdd}
        self.assertEqual(world.register(0x300004, 4), (0xaabbccdd, "supplied"))
        self.assertEqual(world.register(0x300005, 1), (0xcc, "supplied"))
        world.supplied, world.assumed = {}, {0x300008: 1}
        world.first.update(world.assumed)
        self.assertEqual(world.register(0x300008, 4), (1, "set by hand (--assume)"))


class Replies(unittest.TestCase):
    def test_memory_that_was_never_written_is_no_value(self):
        text = nx.buffer_text(struct.pack("<3I", 1, 0, 0xcccccccc), 24)
        self.assertIn("[0x0]=0x1, [0x8]=NEVER WRITTEN", text)
        self.assertNotIn("[0x8]=0xcccccccc", text)
        self.assertNotIn("NEVER", nx.buffer_text(struct.pack("<2I", 1, 0), 24))
        self.assertEqual(nx.buffer_text(bytes(8), 24), "all zero")

    def test_a_half_written_word_is_marked(self):
        self.assertIn("0xcccc0001 (its cc bytes: perhaps NEVER WRITTEN)", nx.buffer_text(bytes.fromhex("0100cccc"), 24))
        self.assertNotIn("NEVER", nx.buffer_text(bytes.fromhex("cc00cc00"), 24))

    def test_the_bytes_after_the_last_whole_word_are_shown(self):
        # Stock's reply to 0x2080014b (5 bytes) for the OBD object of a Quadro K2200: version 1.1.
        self.assertEqual(nx.buffer_text(bytes.fromhex("4f42440101"), 24), "[0x0]=0x144424f, [0x4]=0x1 (1 byte)")
        self.assertEqual(nx.buffer_text(bytes.fromhex("0000000000ff"), 24), "[0x4]=0xff00 (2 bytes)")
        self.assertEqual(nx.buffer_text(bytes.fromhex("000000cc"), 24), "[0x0]=0xcc000000")

    def test_what_the_caller_put_in_the_buffer_is_not_called_unwritten(self):
        self.assertEqual(nx.buffer_text(b"\xcc" * 4 + b"\1", 24, b"\xcc" * 4 + b"\0"), "[0x0]=0xcccccccc, [0x4]=0x1 (1 byte)")
        self.assertIn("NEVER WRITTEN", nx.buffer_text(b"\xcc" * 4, 24, bytes(4)))

    def test_a_cut_reply_says_how_much_is_missing(self):
        self.assertIn("6 MORE WORDS ARE NOT ZERO", nx.buffer_text(struct.pack("<30I", *[7] * 30), 24))
        self.assertNotIn("MORE", nx.buffer_text(struct.pack("<24I", *[7] * 24), 24))

    def test_a_refusal_after_a_failed_start_is_marked(self):
        world = types.SimpleNamespace(not_ran=["_nv059940rm gpu OBJVBIOS: limit"], failed_objects=lambda: {"OBJVBIOS": ["limit"]},
                                      attached=("gpu", "OBJINFOROM"), objects={"gpu": 1}, has_vbios=True, other_rom="",
                                      ran=[text for _name, text in nx.STAGES])
        text = nx.refusal_doubt(world, {"ok": True, "return": 0x56})
        for part in ("NOT EVIDENCE OF A REFUSAL", "OBJVBIOS", "deleted during its start: OBJINFOROM"):
            self.assertIn(part, text)
        self.assertEqual(nx.refusal_doubt(world, {"ok": True, "return": 0}), "")
        world.not_ran = []
        self.assertEqual(nx.refusal_doubt(world, {"ok": True, "return": 0x56}), "")
        world.other_rom = "k.rom (10de:13ba, INCOMPLETE: its chain of images goes past the end of the file)"
        self.assertIn("NOT EVIDENCE OF A REFUSAL", nx.refusal_doubt(world, {"ok": True, "return": 0x56}))
        self.assertEqual(nx.refusal_doubt(world, {"ok": True, "return": 0}), "")
        world.other_rom, world.ran = "", []
        self.assertIn("ran only the attach", nx.refusal_doubt(world, {"ok": True, "return": 0x56}))
        world.ran = [nx.STAGES[0][1]]
        self.assertIn("up to preinit", nx.refusal_doubt(world, {"ok": True, "return": 0x56}))
        world.has_vbios = False
        self.assertIn("no VBIOS image", nx.refusal_doubt(world, {"ok": True, "return": 0x56}))


if __name__ == "__main__":
    unittest.main()
