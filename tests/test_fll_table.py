"""The FLL (NAFLL) table behind BIT 'C' v2 +0x10. Run: python3 -m unittest discover -s tests

Golden tables are the header and entries of three corpus images (SHA-256 prefix given), in a synthetic image.
Expected values were unpacked by hand from the bytes; the corpus class checks the bytes against the files.
The corpus class reads every image of the configured index with its own reader (BIT walk and struct.unpack)."""
import hashlib, json, os, struct, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import container, corpuslib, decode, evidence, inventory, mcp_server, selection, synth  # noqa: E402

AT = 0x1e00                                  # free space in the synthetic Pascal image
FIELDS = ("device_type", "clock_domain_raw", "fll_id", "lut_params", "vin_index_logic", "vin_index_sram",
          "fll_params", "min_freq_vfe_idx", "freq_ctrl_idx", "ref_freq_mhz", "ffr_cutoff_freq_mhz")
SPLIT = ("clock_domain", "lut_vselect", "lut_hysteresis_threshold", "mdiv", "skip_pldiv_below_dvco_min",
         "fll_params_remaining")

# (slot count, used records, the bytes of every unused slot).
GP107 = (9, ["010003290000021000040095012a03", "010004290001021000040195012a03",
             "010300290003023000040295012a03", "010102290003023000040395012a03"], "0000ff0000ffff0000ffff00000000")
GV100 = (10, ["010003280000ff1b00070095019501", "010004280001ff1b00070195019501", "010005280002ff1b00070295019501",
              "010006280003ff1b00070395019501", "010007280004ff1b00070495019501", "010008280005ff1b00070595019501",
              "010102280006ff3b00070695019501", "010300280006ff3b00070795019501", "01050a280006ff3b00070895019501"],
         "000fff0000ffff0000ffff00000000")
GP107_FFF0 = (9, ["01000329000002f0ff050095012a03", "01000429000102f0ff050195012a03",
                  "01030029000302f0ffff0295012a03", "01010229000302f0ffff0395012a03"], "0000ff0000ffffe0ffffff00000000")
GOLDEN_IMAGES = {"0886a5c72b635337": GP107, "62a3a9e68f7d5c8c": GV100, "23bcd3a8d0f9d34a": GP107_FFF0}


def table(golden, header=(0x10, 6, 15), max_min=0):
    count, records, unused = golden
    body = b"".join(bytes.fromhex(r) for r in records + [unused] * (count - len(records)))
    return bytes([*header, count]) + struct.pack("<H", max_min) + body


def image(data, at=AT, pointer=None):
    """The synthetic Pascal image (BIT 'C' version 2, 24 bytes) with `data` at `at` and 'C' dword 0x10 set."""
    rom = bytearray(synth.build(pascal=True))
    rom[at:at + len(data)] = data[:len(rom) - at]
    struct.pack_into("<I", rom, synth.C_ + 0x10, at if pointer is None else pointer)
    return bytes(rom)


def section_of(rom):
    return inventory.describe_bytes(rom)["decoded"]["fll_table"]


def values(row, names):
    return tuple(row[n] for n in names)


class Golden(unittest.TestCase):
    def check(self, golden, expected_fields, expected_split):
        s = section_of(image(table(golden)))
        self.assertEqual((s["status"], s["version"], s["rel"], s["pointer"]), ("decoded", 0x10, AT, AT))
        self.assertEqual(s["evidence"], ["bit-C", "fll10"])
        self.assertIn("not a reading of the stock driver", s["layout_note"])
        h = s["header"]
        self.assertEqual(values(h, ("header_size", "entry_size", "entry_count", "max_min_freq_mhz")),
                         (6, 15, golden[0], 0))
        self.assertEqual(h["raw"], "10060f%02x0000" % golden[0])
        used = len(golden[1])
        self.assertEqual([r["used"] for r in s["entries"]], [True] * used + [False] * (golden[0] - used))
        self.assertEqual([r["raw"] for r in s["entries"][:used]], golden[1])
        self.assertEqual([values(r, FIELDS) for r in s["entries"][:used]], expected_fields)
        self.assertEqual([values(r, SPLIT) for r in s["entries"][:used]], expected_split)
        for i, r in enumerate(s["entries"][used:], used):
            self.assertEqual(r, {"index": i, "used": False, "device_type": 0, "raw": golden[2]})

    def test_gp107(self):
        self.check(GP107,
                   [(1, 0, 3, 0x29, 0, 2, 0x10, 4, 0, 405, 810), (1, 0, 4, 0x29, 1, 2, 0x10, 4, 1, 405, 810),
                    (1, 3, 0, 0x29, 3, 2, 0x30, 4, 2, 405, 810), (1, 1, 2, 0x29, 3, 2, 0x30, 4, 3, 405, 810)],
                   [(0, 1, 10, 16, False, 0), (0, 1, 10, 16, False, 0),
                    (3, 1, 10, 16, True, 0), (1, 1, 10, 16, True, 0)])

    def test_gv100(self):
        self.check(GV100,
                   [(1, d, i, 0x28, v, 0xff, p, 7, c, 405, 405) for c, (d, i, v, p) in enumerate(
                       ((0, 3, 0, 0x1b), (0, 4, 1, 0x1b), (0, 5, 2, 0x1b), (0, 6, 3, 0x1b), (0, 7, 4, 0x1b),
                        (0, 8, 5, 0x1b), (1, 2, 6, 0x3b), (3, 0, 6, 0x3b), (5, 10, 6, 0x3b)))],
                   [(0, 0, 10, 27, False, 0)] * 6 + [(d, 0, 10, 27, True, 0) for d in (1, 3, 5)])

    def test_fff0_fll_params(self):
        self.check(GP107_FFF0,
                   [(1, 0, 3, 0x29, 0, 2, 0xfff0, 5, 0, 405, 810), (1, 0, 4, 0x29, 1, 2, 0xfff0, 5, 1, 405, 810),
                    (1, 3, 0, 0x29, 3, 2, 0xfff0, 0xff, 2, 405, 810), (1, 1, 2, 0x29, 3, 2, 0xfff0, 0xff, 3, 405, 810)],
                   [(0, 1, 10, 16, True, 0xffc0)] * 2 + [(3, 1, 10, 16, True, 0xffc0), (1, 1, 10, 16, True, 0xffc0)])

    def test_header_word_and_an_unused_slot_between_used_ones(self):
        s = section_of(image(table((3, [GP107[1][0], GP107[2], GP107[1][1]], GP107[2]), max_min=0x1234)))
        self.assertEqual(s["header"]["max_min_freq_mhz"], 0x1234)
        self.assertEqual([(r["index"], r["used"], r.get("fll_id")) for r in s["entries"]],
                         [(0, True, 3), (1, False, None), (2, True, 4)])


class Refusals(unittest.TestCase):
    def test_truncated_table_keeps_whole_entries(self):
        rom = image(table(GP107))
        s = section_of(rom[:AT + 6 + 15 * 2 + 7])
        self.assertEqual((s["status"], [r["fll_id"] for r in s["entries"]]), ("truncated", [3, 4]))
        self.assertIn("entry 2 of 9", s["reason"])
        for end, at_least in ((AT + 2, "header"), (AT + 5, "header"), (AT, "outside")):
            s = section_of(rom[:end])
            self.assertEqual(s["status"], "truncated", end)
            self.assertIn(at_least, s["reason"])
            self.assertNotIn("entries", s)
        self.assertEqual(section_of(image(table(GP107), pointer=0x100000))["status"], "truncated")

    def test_wrong_version(self):
        s = section_of(image(table(GP107, header=(0x20, 6, 15))))
        self.assertEqual((s["status"], s["version"]), ("unsupported", 0x20))
        self.assertIn("0x20", s["reason"])
        self.assertNotIn("entries", s)

    def test_wrong_sizes_and_count(self):
        for header, count in (((0x10, 4, 15), 9), ((0x10, 7, 15), 9), ((0x10, 6, 14), 9), ((0x10, 6, 16), 9),
                              ((0x10, 6, 15), 33)):
            s = section_of(image(table((count, [], "00" * 15), header=header)))
            self.assertEqual(s["status"], "refused", (header, count))
            self.assertIn("header size %d, entry size %d, %d entries" % (header[1], header[2], count), s["reason"])
            self.assertNotIn("entries", s)

    def test_absent_without_bit_c_v2(self):
        for rom in (synth.build(), synth.build(kepler=True)):          # 'C' version 1
            s = section_of(rom)
            self.assertEqual((s["status"], s["evidence"]), ("absent", ["bit-C"]))
            self.assertIn("version 2", s["reason"])
        s = section_of(synth.build(pascal=True))                       # 'C' version 2, dword 0x10 is 0
        self.assertEqual(s["status"], "absent")
        self.assertIn("+0x10", s["reason"])

    def test_absent_when_the_token_is_too_short(self):
        b = image(table(GP107))
        bitdir = {"tokens": [{"id": "C", "version": 2, "size": 0x10, "rel": synth.C_}]}
        self.assertEqual(decode.fll_table(b, 0, (0, 0), bitdir)["status"], "absent")


class Integration(unittest.TestCase):
    def test_profile_section_index_record_and_citation(self):
        rom = image(table(GP107))
        rec = inventory.describe_bytes(rom)
        self.assertIn([0x10, 4, AT], rec["decoded"]["bit"]["C"]["unknown"])           # the token decode is unchanged
        self.assertIn("fll_table", selection.section_names([rec]))
        layer, status, source = evidence.CITES["fll10"]
        self.assertEqual((layer, status), ("public layout", "contested"))
        for part in ("30a11c940a50", "fll_descriptor_entry_10", "clk_fll.c", "#332"):
            self.assertIn(part, source)
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".rom") as stream:
            stream.write(rom)
            stream.flush()
            self.assertEqual(mcp_server.t_profile(stream.name)["sections"]["fll_table"], "decoded")
            full = mcp_server.t_profile(stream.name, sections=["fll_table"])["fll_table"]
        self.assertEqual(full, rec["decoded"]["fll_table"])


def independent(b):
    """(table file offset, header tuple, [record tuples]) read without the decoder, or None without the pointer."""
    base = container.locate_base(b)[0]
    bit = b.find(b"\xff\xb8BIT\x00", base)
    while bit >= 0 and sum(b[bit:bit + b[bit + 8]]) % 256:
        bit = b.find(b"\xff\xb8BIT\x00", bit + 1)
    if bit < 0:
        return None
    hs, ts, n = b[bit + 8:bit + 11]
    for t in range(bit + hs, bit + hs + ts * n, ts):
        if b[t] == ord("C"):
            break
    else:
        return None
    version, size, data = struct.unpack_from("<BHH", b, t + 1)
    if version != 2 or size < 0x14:
        return None
    ptr = struct.unpack_from("<I", b, base + data + 0x10)[0]
    if not ptr:
        return None
    image0, delta = container.expansion(b, base)
    a = base + ptr + (delta if image0 and ptr > image0 else 0)
    head = struct.unpack_from("<BBBBH", b, a)
    return a - base, head, [struct.unpack_from("<BBBHBBHBBHH", b, a + 6 + 15 * i) for i in range(head[3])]


class Corpus(unittest.TestCase):
    """Every distinct image of the configured index. VBIOSLAB_FLL_CENSUS may name the census results.json."""
    @classmethod
    def setUpClass(cls):
        if not os.path.exists(mcp_server.INDEX):
            raise unittest.SkipTest("corpus index not configured (VBIOSLAB_INDEX or ~/.cache/vbios-lab/corpus-inventory.json)")
        cls.got, cls.want = {}, {}
        for r in corpuslib.unique(corpuslib.records(mcp_server.INDEX)):
            b = corpuslib.file_bytes(r)
            expected = independent(b)
            corpuslib._cache.clear()
            d = decode.fll_table(b, r["prefix_bytes"], (r["expansion"]["image0_end"], r["expansion"]["delta"]), r["bit"])
            if d["status"] != "absent":
                cls.got[r["sha256"]] = d
            if expected:
                cls.want[r["sha256"]] = expected
        if not cls.want:
            raise unittest.SkipTest("the corpus index holds no image with an FLL table pointer")

    def test_every_table_agrees_with_an_independent_reading(self):
        self.assertEqual(set(self.got), set(self.want))
        for sha, (rel, head, records) in self.want.items():
            d = self.got[sha]
            self.assertEqual((d["status"], d["rel"], d["version"]), ("decoded", rel, head[0]), sha)
            self.assertEqual(values(d["header"], ("header_size", "entry_size", "entry_count", "max_min_freq_mhz")),
                             head[1:], sha)
            self.assertEqual(len(d["entries"]), len(records), sha)
            for row, x in zip(d["entries"], records):
                self.assertEqual((row["used"], row["device_type"]), (x[0] != 0, x[0]), sha)
                if x[0]:
                    self.assertEqual(values(row, FIELDS), x, sha)
                    hysteresis, vselect = divmod(x[3] % 64, 4)
                    self.assertEqual(values(row, SPLIT), (x[1] % 32, vselect, hysteresis, x[6] % 32,
                                                          x[6] // 32 % 2 == 1, x[6] - x[6] % 64), sha)

    def test_the_golden_tables_are_the_bytes_of_their_images(self):
        for prefix, golden in GOLDEN_IMAGES.items():
            found = [d for sha, d in self.got.items() if sha.startswith(prefix)]
            if not found:
                self.skipTest("image %s not in the corpus index" % prefix)
            self.assertEqual(found[0]["header"]["raw"] + "".join(e["raw"] for e in found[0]["entries"]),
                             table(golden).hex(), prefix)

    def test_agrees_with_the_census(self):
        path = os.environ.get("VBIOSLAB_FLL_CENSUS")
        if not path:
            self.skipTest("VBIOSLAB_FLL_CENSUS (census results.json) not set")
        with open(path) as stream:
            images = [r for r in json.load(stream)["images"] if "records" in r]
        self.assertEqual(len(images), 357)
        self.assertEqual(set(self.got), {r["sha256"] for r in images})
        for r in images:
            d = self.got[r["sha256"]]
            used = [row for row in d["entries"] if row["used"]]
            self.assertEqual([(row["index"], row["raw"]) for row in used],
                             [(x["i"], x["bytes"]) for x in r["records"]], r["sha256"])
            self.assertEqual((d["header"]["entry_count"], d["header"]["raw"][8:]), (r["n"], r["hdr_extra"]))
            self.assertEqual([(x["clock_domain"], x["fll_id"], x["mdiv"], x["ref_freq_mhz"], x["ffr_cutoff_freq_mhz"],
                               [x["vin_index_logic"], x["vin_index_sram"]]) for x in used],
                             [(x["dom"], x["id"], x["K"], x["M"], x["r13"], x["vin"]) for x in r["records"]])


if __name__ == "__main__":
    unittest.main()
