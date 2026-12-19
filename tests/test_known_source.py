"""Known-source validation group (optional; needs envytools envyas/envydis).

Three things are kept separate in names and assertions:
  1. assembly agreement: Nouveau fuc sources assembled with envyas match the
     prebuilt kernel headers byte for byte (encodings only);
  2. execution versus source/doc expectation: Nouveau routines and snippets
     whose result is determined by the source or by envytools hw/falcon docs;
  3. decode agreement with envydis: envydis decodes the code sections and the
     assembled snippets completely.

Sources are vendored unmodified under tests/known_source/nouveau (MIT subset:
PMU, GR, CE; see tests/known_source/ATTRIBUTION.md). The tests skip with a
named reason when envyas/envydis or the vendored sources are absent. The
`g98.fuc0s` SEC source is excluded (GPL-2.0-or-later notice in the source,
SPDX MIT in its generated header; also not assemblable by envyas f102b823,
which has no cprecmac opcode).
"""
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
from falcon_exec import Falcon  # noqa: E402

KNOWN = os.path.join(HERE, "known_source")
SOURCES = os.path.join(KNOWN, "nouveau", "nvkm")
SNIPPETS = os.path.join(KNOWN, "snippets")

IMAGES = [
    ("subdev/pmu/fuc/gf100.fuc3", "fuc3"),
    ("subdev/pmu/fuc/gt215.fuc3", "fuc3"),
    ("subdev/pmu/fuc/gf119.fuc4", "fuc4"),
    ("subdev/pmu/fuc/gk208.fuc5", "fuc5"),
    ("engine/gr/fuc/gpcgf100.fuc3", "fuc3"),
    ("engine/gr/fuc/gpcgf117.fuc3", "fuc3"),
    ("engine/gr/fuc/gpcgk104.fuc3", "fuc3"),
    ("engine/gr/fuc/gpcgk110.fuc3", "fuc3"),
    ("engine/gr/fuc/gpcgk208.fuc5", "fuc5"),
    ("engine/gr/fuc/gpcgm107.fuc5", "fuc5"),
    ("engine/gr/fuc/hubgf100.fuc3", "fuc3"),
    ("engine/gr/fuc/hubgf117.fuc3", "fuc3"),
    ("engine/gr/fuc/hubgk104.fuc3", "fuc3"),
    ("engine/gr/fuc/hubgk110.fuc3", "fuc3"),
    ("engine/gr/fuc/hubgk208.fuc5", "fuc5"),
    ("engine/gr/fuc/hubgm107.fuc5", "fuc5"),
    ("engine/ce/fuc/gf100.fuc3", "fuc3"),
    ("engine/ce/fuc/gt215.fuc3", "fuc3"),
]


def _envytools_dir():
    """Return (envytools dir, reason) for the configured envytools tree."""
    candidates = []
    if os.environ.get("VBIOSLAB_ENVYTOOLS"):
        candidates.append(os.path.expanduser(os.environ["VBIOSLAB_ENVYTOOLS"]))
    try:
        import registers  # standard vbioslab config (VBIOSLAB_ENVYTOOLS or config json)
        cfg = registers._CFG.get("envytools")
        if cfg:
            candidates.append(os.path.expanduser(cfg))
    except Exception:
        pass
    if not candidates:
        return None, "envytools not configured (set VBIOSLAB_ENVYTOOLS to an envytools tree)"
    for base in candidates:
        envyas = os.path.join(base, "build", "envydis", "envyas")
        envydis = os.path.join(base, "build", "envydis", "envydis")
        if os.path.isfile(envyas) and os.path.isfile(envydis):
            return base, None
    return None, ("envytools envyas/envydis are not built in the configured tree(s): %s"
                  % ", ".join(candidates))


def _tool(path, name):
    if not os.path.isfile(path):
        raise unittest.SkipTest("%s is missing from the configured envytools tree" % name)
    return path


def _parse_falcon_rows(text):
    """Parse envydis -n -i output; strip the B/C target markers envydis prints."""
    rows = []
    for line in text.splitlines():
        m = re.match(r"^([0-9a-f]+):\s+((?:[0-9a-f]{2} )+)\s*(.*)$", line.strip())
        if not m:
            continue
        asm = re.sub(r"^[BC]{1,2}\s+", "", m.group(3).strip())
        rows.append({"pc": int(m.group(1), 16), "size": len(m.group(2).split()), "asm": asm})
    return rows


def _decode_rows(envydis, code, variant):
    p = subprocess.run([envydis, "-m", "fuc", "-V", variant, "-n", "-i"],
                       input=code, capture_output=True, timeout=60)
    if p.returncode:
        raise AssertionError("envydis failed: %s" % p.stderr.decode(errors="replace")[:400])
    text = p.stdout.decode(errors="replace")
    return _parse_falcon_rows(text), text


def _parse_header(path):
    with open(path, encoding="utf-8") as f:
        text = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
    arrays = []
    for m in re.finditer(r"static uint32_t (\w+)\[\] = \{(.*?)\};", text, re.S):
        vals = [int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+", m.group(2))]
        arrays.append((m.group(1), struct.pack("<" + "I" * len(vals), *vals)))
    return arrays


def _preprocess_sources(src_dir, wrapper, tmpdir):
    """Copy a fuc source directory into tmpdir, changing the source's own
    `/*\\n*/` continuation marker to `;` in the copy (originals untouched),
    then run GNU cpp. Return preprocessed text."""
    scratch = os.path.join(tmpdir, "src_" + os.path.basename(src_dir))
    os.makedirs(scratch, exist_ok=True)
    for name in os.listdir(src_dir):
        p = os.path.join(src_dir, name)
        if not os.path.isfile(p):
            continue
        if name.endswith((".fuc", ".fuc3", ".fuc4", ".fuc5", ".fuc0s")) or name == "os.h":
            with open(p, "rb") as f:
                data = f.read().replace(b"/*\n*/", b";")
            with open(os.path.join(scratch, name), "wb") as f:
                f.write(data)
    p = subprocess.run(["cpp", "-E", "-P", "-nostdinc", "-I", scratch,
                        os.path.join(scratch, wrapper)], capture_output=True, timeout=60)
    if p.returncode:
        raise AssertionError("cpp failed for %s: %s" % (wrapper, p.stderr.decode(errors="replace")[:400]))
    return p.stdout


def _envyas(envytools, preprocessed, variant, fmt, out_path):
    envyas = _tool(os.path.join(envytools, "build", "envydis", "envyas"), "envyas")
    p = subprocess.run([envyas, "-m", "fuc", "-V", variant, fmt, "-o", out_path],
                       input=preprocessed, capture_output=True, timeout=60)
    if p.returncode:
        raise AssertionError("envyas failed: %s" % p.stderr.decode(errors="replace")[:400])
    if fmt == "-i":
        with open(out_path, "rb") as f:
            return f.read()
    with open(out_path, encoding="utf-8") as f:
        return f.read()


class _KnownSourceBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.isdir(SOURCES):
            raise unittest.SkipTest("vendored Nouveau fuc sources are missing at tests/known_source/nouveau/nvkm")
        cls.envytools, reason = _envytools_dir()
        if not cls.envytools:
            raise unittest.SkipTest(reason)
        cls.envydis = _tool(os.path.join(cls.envytools, "build", "envydis", "envydis"), "envydis")
        cls.envyas = _tool(os.path.join(cls.envytools, "build", "envydis", "envyas"), "envyas")
        if not shutil.which("cpp"):
            raise unittest.SkipTest("C preprocessor cpp is not available")
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "tmp", None):
            cls.tmp.cleanup()


class AssemblyAgreementTests(_KnownSourceBase):
    """Category 1: assembled bytes equal the prebuilt kernel header bytes."""

    def _assemble_image(self, rel, variant):
        src_dir = os.path.join(SOURCES, os.path.dirname(rel))
        wrapper = os.path.basename(rel)
        pre = _preprocess_sources(src_dir, wrapper, self.tmp.name)
        out = os.path.join(self.tmp.name, rel.replace("/", "_") + ".bin")
        return _envyas(self.envytools, pre, variant, "-i", out)

    def test_all_18_buildable_images_match_headers_byte_for_byte(self):
        matched = 0
        for rel, variant in IMAGES:
            with self.subTest(image=rel):
                got = self._assemble_image(rel, variant)
                header = os.path.join(SOURCES, rel + ".h")
                arrays = _parse_header(header)
                self.assertEqual(len(arrays), 2)
                self.assertTrue(arrays[0][0].endswith("_data") and arrays[1][0].endswith("_code"))
                exp = b"".join(data for _, data in arrays)
                if got != exp:
                    n = min(len(got), len(exp))
                    at = next((i for i in range(n) if got[i] != exp[i]), n)
                    self.fail("%s: first differing byte at 0x%x (assembled %s, header %s; lengths %d/%d)"
                              % (rel, at,
                                 got[at:at + 1].hex() or "-", exp[at:at + 1].hex() or "-",
                                 len(got), len(exp)))
                matched += 1
        self.assertEqual(matched, 18)

    def test_vendored_sources_are_unmodified_and_metadata_recorded(self):
        # Provenance files exist and the source text is the MIT subset.
        self.assertTrue(os.path.isfile(os.path.join(KNOWN, "ATTRIBUTION.md")))
        self.assertTrue(os.path.isfile(os.path.join(KNOWN, "LICENSES.tsv")))
        self.assertFalse(os.path.exists(os.path.join(SOURCES, "engine", "sec", "fuc", "g98.fuc0s")))


class DecodeAgreementTests(_KnownSourceBase):
    """Category 3: envydis decoding of the prebuilt code and of snippets."""

    def test_envydis_decodes_all_18_prebuilt_code_sections_completely(self):
        for rel, variant in IMAGES:
            with self.subTest(image=rel):
                arrays = dict(_parse_header(os.path.join(SOURCES, rel + ".h")))
                code = next(v for k, v in arrays.items() if k.endswith("_code"))
                rows, text = _decode_rows(self.envydis, code, variant)
                self.assertTrue(rows)
                covered = sum(r["size"] for r in rows)
                self.assertEqual(covered, len(code), "decoded byte count differs from code length")
                bad = [l for l in text.splitlines() if "[unknown" in l or "[incomplete" in l]
                self.assertLessEqual(len(bad), 1, bad[:3])
                if bad:
                    # Only the trailing zero alignment padding may be left as a partial instruction.
                    pc = int(re.match(r"^([0-9a-f]+):", bad[0].strip()).group(1), 16)
                    self.assertTrue(all(b == 0 for b in code[pc:]), "incomplete decode is not trailing zero padding")

    def test_envydis_print_forms_for_predicate_and_immediate_operands(self):
        # These are the printed spellings the interpreter must accept when rows
        # come from envydis rather than hand-written test rows.
        cases = {
            "bset $flags $p2\nexit\n": "bset $flags $p2",
            "bra $p1 0x4\nexit\n": "bra $p1 0x4",
            "bra not $p1 0x4\nexit\n": "bra not $p1 0x4",
            "xbit $r1 $flags $p1\nexit\n": "xbit $r1 $flags $p1",
            "cmp b32 $r1 -0x1\nexit\n": "cmp b32 $r1 -0x1",
            "cmps b32 $r1 -0x1\nexit\n": "cmps b32 $r1 -0x1",
        }
        for src, expected in cases.items():
            with self.subTest(src=src.strip()):
                out = os.path.join(self.tmp.name, "dec_%d.bin" % abs(hash(src)))
                code_asm = _envyas(self.envytools, src.encode(), "fuc5", "-i", out)
                rows, _ = _decode_rows(self.envydis, code_asm, "fuc5")
                self.assertEqual(rows[0]["asm"], expected)


class DocumentedSnippetTests(_KnownSourceBase):
    """Category 2a: snippets with expected result from envytools hw/falcon docs."""
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not os.path.isdir(SNIPPETS):
            raise unittest.SkipTest("vendored snippet files are missing at tests/known_source/snippets")

    def _run_case(self, case):
        path = os.path.join(SNIPPETS, case["id"] + ".asm")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        out = os.path.join(self.tmp.name, "snip_%s_%s.bin" % (case["id"], case.get("variant", "fuc5")))
        variant = case.get("variant", "fuc5")
        code = _envyas(self.envytools, src.encode(), variant, "-i", out)
        rows, _ = _decode_rows(self.envydis, code, variant)
        emu = Falcon(rows, dmem_size=case.get("dmem_size", 0x100))
        emu.sp = case.get("setup", {}).get("sp", 0x80)
        for addr, data in case.get("setup", {}).get("dmem_bytes", {}).items():
            emu.dmem[addr:addr + len(data)] = data
            emu.known[addr:addr + len(data)] = b"\1" * len(data)
        for k, v in case.get("setup", {}).get("regs", {}).items():
            emu.regs[k] = v & 0xffffffff
        for k, v in case.get("setup", {}).get("flags", {}).items():
            emu.flags[k] = v
        for k, v in case.get("setup", {}).get("preds", {}).items():
            emu.predicates[k] = v
        for k, v in case.get("setup", {}).get("ctrl", {}).items():
            emu.control_flags[k] = v
        res = emu.run(budget=300)
        return emu, res

    def _assert_case(self, case):
        emu, res = self._run_case(case)
        msg = "%s: interpreter stopped with %r" % (case["id"], res["reason"])
        self.assertTrue(res["reason"].startswith("unsupported exit at PC"), msg)
        exp = case["expect"]
        for k, v in exp.get("regs", {}).items():
            self.assertEqual(emu.regs[k], v & 0xffffffff, "%s: r%d; %s" % (case["id"], k, msg))
        if "flags" in exp:
            self.assertEqual(emu.flags, exp["flags"], "%s: flags; %s" % (case["id"], msg))
        if "preds" in exp:
            self.assertEqual(emu.predicates, exp["preds"], "%s: predicates; %s" % (case["id"], msg))
        for k, v in exp.get("ctrl", {}).items():
            self.assertEqual(emu.control_flags[k], v, "%s: $flags.%s; %s" % (case["id"], k, msg))
        if "sp" in exp:
            self.assertEqual(emu.sp, exp["sp"], "%s: sp; %s" % (case["id"], msg))
        for addr, data in exp.get("dmem_bytes", {}).items():
            self.assertEqual(bytes(emu.dmem[addr:addr + len(data)]), data,
                             "%s: D[0x%x]; %s" % (case["id"], addr, msg))


def _flags(c=False, o=False, s=False, z=False):
    return {"c": c, "o": o, "s": s, "z": z}


def _preds(index):
    p = [False] * 8
    p[index] = True
    return p


# Expected values are derived from the source-level documentation quoted in the
# docstring of each expectedFailure test and from the doc fields in the report,
# never from running Falcon.  `xfail` marks a documented-semantics disagreement
# or an unsupported documented instruction found in this worker's check.
CASES = [
    # ---- arithmetic sized forms and flags (arith.rst) ----
    dict(id="add_b8_overflow",
         expect=dict(regs={1: 0x12340080}, flags=_flags(o=True, s=True))),
    dict(id="add_b16_overflow",
         expect=dict(regs={1: 0x12348000}, flags=_flags(o=True, s=True))),
    dict(id="add_b32_overflow",
         expect=dict(regs={1: 0x80000000}, flags=_flags(o=True, s=True))),
    dict(id="add_b32_carry",
         expect=dict(regs={1: 0}, flags=_flags(c=True, z=True))),
    dict(id="adc_b8_carryin", setup=dict(flags=dict(c=True)),
         expect=dict(regs={1: 0x12340000}, flags=_flags(c=True, z=True))),
    dict(id="sub_b8_borrow",
         expect=dict(regs={1: 0x123400ff}, flags=_flags(c=True, s=True))),
    dict(id="sbb_b16_borrow", setup=dict(flags=dict(c=True)),
         expect=dict(regs={1: 0x1234ffff}, flags=_flags(c=True, s=True))),
    dict(id="sub_b8_signed_overflow",
         expect=dict(regs={1: 0x1234007f}, flags=_flags(o=True))),
    dict(id="and_flags_zero", setup=dict(flags=_flags(True, True, True, True)),
         expect=dict(regs={1: 0}, flags=_flags(z=True))),
    dict(id="or_flags", setup=dict(flags=_flags(True, True, True, True)),
         expect=dict(regs={1: 0x800}, flags=_flags())),
    dict(id="xor_flags", setup=dict(flags=_flags(c=True, o=True, s=True)),
         expect=dict(regs={1: 0}, flags=_flags(z=True))),
    # ---- shifts: counts, carry, sizes (arith.rst) ----
    dict(id="shl_b8_flags", expect=dict(regs={1: 0x12340002}, flags=_flags(c=True))),
    dict(id="shr_b16_flags", expect=dict(regs={1: 0x12344000}, flags=_flags(c=True))),
    dict(id="sar_b32_flags", expect=dict(regs={1: 0xc0000000}, flags=_flags(c=True, s=True))),
    dict(id="shl_b32_count0", setup=dict(flags=_flags(True, True, False, True)),
         expect=dict(regs={1: 0x80000001}, flags=_flags(s=True))),
    dict(id="shl_b8_count_masked",
         expect=dict(regs={3: 0xaaaaaa02}, flags=_flags(c=True))),
    dict(id="shlc_b32", xfail=True, setup=dict(flags=dict(c=True)),
         expect=dict(regs={1: 0x80000003}, flags=_flags(s=True))),
    dict(id="shrc_b16", xfail=True, setup=dict(flags=dict(c=True)),
         expect=dict(regs={1: 0x1234c000}, flags=_flags(c=True, s=True))),
    # ---- compare (arith.rst) ----
    dict(id="cmpu_b32_equal", setup=dict(flags=dict(o=True, s=True)),
         expect=dict(regs={1: 5, 2: 5}, flags=_flags(o=True, s=True, z=True))),
    dict(id="cmp_b32_signed", setup=dict(flags=dict(o=True, z=True)),
         expect=dict(regs={1: 0xffffffff, 2: 1}, flags=_flags(s=True))),
    dict(id="cmp_b32_overflow",
         expect=dict(regs={1: 0x7fffffff, 2: 0xffffffff}, flags=_flags(c=True, o=True, s=True))),
    dict(id="cmps_b32_neg_lt_pos", xfail=True, setup=dict(flags=dict(o=True, s=False)),
         expect=dict(regs={1: 0xffffffff, 2: 1}, flags=_flags(c=True, o=True, s=False))),
    dict(id="cmps_b32_pos_gt_neg", xfail=True, setup=dict(flags=dict(o=True, s=True)),
         expect=dict(regs={1: 1, 2: 0xffffffff}, flags=_flags(o=True, s=True))),
    dict(id="cmp_b32_imm_neg", xfail=True, setup=dict(flags=_flags(False, True, True, True)),
         expect=dict(regs={1: 1}, flags=_flags(c=True))),
    dict(id="cmps_b32_imm_neg", xfail=True, setup=dict(flags=dict(o=True, s=True)),
         expect=dict(regs={1: 1}, flags=_flags(o=True, s=True))),
    # ---- sign extension, bitfields, multiply (arith.rst) ----
    dict(id="mov_imm_neg_i8", expect=dict(regs={1: 0xffffff80}, flags=_flags())),
    dict(id="mov_imm_neg_i16", expect=dict(regs={1: 0xffff8000}, flags=_flags())),
    dict(id="sext_bit7", setup=dict(flags=dict(c=True)),
         expect=dict(regs={1: 0x12340081, 2: 0xffffff81}, flags=_flags(c=True, s=True))),
    dict(id="sext_bit0_zero",
         expect=dict(regs={2: 0}, flags=_flags(z=True))),
    dict(id="extr_unsigned", setup=dict(flags=dict(c=True, o=True)),
         expect=dict(regs={1: 0x15, 2: 0xffff00a8}, flags=_flags(c=True, o=True))),
    dict(id="extrs_signed", setup=dict(flags=dict(c=True, o=True)),
         expect=dict(regs={1: 0xffffff95}, flags=_flags(c=True, o=True, s=True))),
    dict(id="muls_positive", setup=dict(flags=_flags(True, True, True, True)),
         expect=dict(regs={3: 0xfffffffe}, flags=_flags(True, True, True, True))),
    dict(id="mulu_16bit", setup=dict(flags=_flags(True, True, True, True)),
         expect=dict(regs={3: 0x06260060}, flags=_flags(True, True, True, True))),
    dict(id="muls_negative_imm", xfail=True,
         expect=dict(regs={3: 0xfffffffe}, flags=_flags())),
    # ---- unary (arith.rst) ----
    dict(id="not_b8_flags", setup=dict(flags=_flags(True, True, False, True)),
         expect=dict(regs={1: 0x123400f0}, flags=_flags(c=True, s=True))),
    dict(id="neg_b8_min", setup=dict(flags=_flags(c=True)),
         expect=dict(regs={1: 0x12340080}, flags=_flags(c=True, o=True, s=True))),
    dict(id="hswap_b16", setup=dict(flags=_flags(True, True, False, True)),
         expect=dict(regs={1: 0x1234cdab}, flags=_flags(c=True, s=True))),
    dict(id="setf_b32", xfail=True, setup=dict(flags=_flags(True, True, False, True)),
         expect=dict(regs={1: 0x80000000}, flags=_flags(c=True, s=True))),
    # ---- division / modulus (arith.rst) ----
    dict(id="div_mod_basic", setup=dict(flags=_flags(True, True, True, True)),
         expect=dict(regs={1: 14, 4: 2}, flags=_flags(True, True, True, True))),
    dict(id="div_mod_zero", expect=dict(regs={1: 0xffffffff, 3: 0x1234}, flags=_flags())),
    # ---- byte / word memory (data.rst) ----
    dict(id="ld_b8_b16", setup=dict(dmem_bytes={0x10: bytes.fromhex("44332211")}),
         expect=dict(regs={1: 0x44, 3: 0x3344})),
    dict(id="ld_b16_index",
         setup=dict(dmem_bytes={0x10: bytes.fromhex("44332211ddccbbaa")}),
         expect=dict(regs={1: 0x1122})),
    dict(id="st_b8_preserve", setup=dict(dmem_bytes={0x10: bytes.fromhex("44332211")}),
         expect=dict(regs={1: 0xab, 2: 0x10},
                     dmem_bytes={0x10: bytes.fromhex("44ab2211")})),
    dict(id="st_b16_index", setup=dict(dmem_bytes={0x10: bytes.fromhex("44332211ddcc")}),
         expect=dict(regs={1: 0xbeef},
                     dmem_bytes={0x10: bytes.fromhex("4433efbeddcc")})),
    dict(id="ld_st_sp_disp",
         expect=dict(regs={1: 0xdead, 5: 0xdeadbeef}, sp=0x80,
                     dmem_bytes={0x84: bytes.fromhex("efbeadde")})),
    # ---- call / ret / branch (branch.rst) ----
    dict(id="call_ret_direct", expect=dict(regs={0: 1, 1: 2}, sp=0x80)),
    dict(id="call_ret_register", expect=dict(regs={0: 1, 1: 2}, sp=0x80)),
    dict(id="bra_register", expect=dict(regs={0: 2})),
    dict(id="branch_signed_l", expect=dict(regs={0: 2})),
    dict(id="branch_predicate", xfail=True, setup=dict(preds={1: True}),
         expect=dict(regs={0: 2})),
    dict(id="branch_not_predicate", xfail=True, setup=dict(preds={1: False}),
         expect=dict(regs={0: 2})),
    dict(id="ret_manual", xfail=True, expect=dict(regs={0: 5}, sp=0x80)),
    # ---- predicates, flags bits (isa.rst, arith.rst) ----
    dict(id="bset_predicate", xfail=True, setup=dict(preds={2: False}),
         expect=dict(preds=_preds(2))),
    dict(id="bclr_predicate", xfail=True, setup=dict(preds={1: True}),
         expect=dict(preds=[False] * 8)),
    dict(id="bset_flag_c", expect=dict(flags=_flags(c=True))),
    dict(id="xbit_flag_z", setup=dict(flags=dict(z=True, s=True)),
         expect=dict(regs={1: 1}, flags=_flags())),
    dict(id="xbit_predicate", xfail=True, setup=dict(preds={1: True}),
         expect=dict(regs={1: 1}, flags=_flags())),
    dict(id="xbit_register", xfail=True,
         expect=dict(regs={1: 1}, flags=_flags())),
    dict(id="bset_register", xfail=True, expect=dict(regs={1: 8})),
    # ---- interrupt flags (isa.rst, intr.rst, proc.rst) ----
    dict(id="bclr_ie0", setup=dict(ctrl={"ie0": True}),
         expect=dict(ctrl={"ie0": False}, regs={1: 1})),
    dict(id="bset_ie0_no_pending", xfail=True, setup=dict(ctrl={"ie0": False}),
         expect=dict(ctrl={"ie0": True}, regs={1: 1})),
    dict(id="btgl_ie0_no_pending", xfail=True, setup=dict(ctrl={"ie0": False}),
         expect=dict(ctrl={"ie0": True}, regs={1: 1})),
    dict(id="sleep_p0_clear", xfail=True, setup=dict(preds={0: False}),
         expect=dict(regs={1: 1})),
    dict(id="mov_flags_to_reg", xfail=True, setup=dict(flags=dict(c=True, z=True)),
         expect=dict(regs={1: 0x900})),
    dict(id="mov_reg_to_flags", xfail=True,
         expect=dict(flags=_flags(c=True))),
    # ---- stack (data.rst) ----
    dict(id="add_sp_reg", xfail=True, expect=dict(sp=0x84)),
    dict(id="add_sp_imm", expect=dict(sp=0x7c)),
    dict(id="push_pop",
         expect=dict(regs={1: 0x12345678, 2: 0x12345678}, sp=0x80,
                     dmem_bytes={0x7c: bytes.fromhex("78563412")})),
    dict(id="ins_bitfield", xfail=True, expect=dict(regs={1: 0x12345638})),
    # ---- mpop/mpush: documented gap, not a semantic expectation (skipped test) ----
]

for _c in CASES:
    _id = _c["id"]

    def _make_test(case):
        def test(self):
            self._assert_case(case)
        name = "test_" + case["id"]
        if case.get("xfail"):
            test = unittest.expectedFailure(test)
        return name, test

    _name, _fn = _make_test(_c)
    setattr(DocumentedSnippetTests, _name, _fn)


class DocumentationGapTests(_KnownSourceBase):
    """Instructions/behaviours for which the documentation defines no expected result."""

    def test_mpush_mpop_register_order_is_a_documentation_gap(self):
        self.skipTest("documentation gap: envytools docs/hw/falcon never mentions mpush/mpop/mpopret; "
                      "register count/order is not determined")

    def test_bra_register_immediate_equality_form_is_a_documentation_gap(self):
        self.skipTest("documentation gap: isa.rst lists bra 0x/1x encodings only in the table; "
                      "branch.rst does not define bra bW $rN imm e/ne")

    def test_unaligned_dmem_is_a_documentation_gap(self):
        self.skipTest("documentation gap: data.rst says unaligned accesses are unsupported and cause "
                      "botched reads/writes; no architectural expected value")

    def test_sleeping_state_and_interrupt_delivery_is_not_modelled(self):
        self.skipTest("no execution ground truth: SLEEPING state, interrupt delivery and trap "
                      "delivery in a real system are outside this group")


class SourceDerivedRoutineTests(_KnownSourceBase):
    """Category 2b: results of Nouveau routines derived from their source."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._cache = {}

    def _image(self, rel, variant):
        key = (rel, variant)
        if key in self._cache:
            return self._cache[key]
        src_dir = os.path.join(SOURCES, os.path.dirname(rel))
        pre = _preprocess_sources(src_dir, os.path.basename(rel), self.tmp.name)
        listing = _envyas(self.envytools, pre, variant, "-a",
                          os.path.join(self.tmp.name, rel.replace("/", "_") + ".lst"))
        labels = {m.group(2): int(m.group(1), 16)
                  for m in re.finditer(r"/\* 0x([0-9a-f]+): (\w+) \*/", listing)}
        arrays = dict(_parse_header(os.path.join(SOURCES, rel + ".h")))
        data = next(v for k, v in arrays.items() if k.endswith("_data"))
        code = next(v for k, v in arrays.items() if k.endswith("_code"))
        rows, _ = _decode_rows(self.envydis, code, variant)
        out = (labels, data, code, rows)
        self._cache[key] = out
        return out

    def _run(self, rel, variant, label, regs=None, setup_dmem=None):
        labels, data, code, rows = self._image(rel, variant)
        rs = list(rows) + [
            {"pc": 0x8000, "size": 4, "asm": "call 0x%x" % labels[label]},
            {"pc": 0x8004, "size": 1, "asm": "exit"},
        ]
        emu = Falcon(rs, dmem_size=0x10000)
        emu.dmem[:len(data)] = data
        emu.known[:len(data)] = b"\1" * len(data)
        emu.sp = 0x4000
        for k, v in (regs or {}).items():
            emu.regs[k] = v & 0xffffffff
        if setup_dmem:
            setup_dmem(emu)
            emu.trace["dmem"].clear()
        res = emu.run(start=0x8000, budget=4000)
        return emu, res

    def test_source_mulu32_32_64_expected_from_source(self):
        # arith.fuc:mulu32_32_64 is a 32x32 -> 64 multiply: A=$r14, B=$r13,
        # return low=$r12, high=$r11 (source comments and code lines 49-92).
        for rel, variant in (("subdev/pmu/fuc/gf100.fuc3", "fuc3"),
                             ("subdev/pmu/fuc/gk208.fuc5", "fuc5")):
            for a, b in ((0x12345678, 0x9abcdef0), (0xffffffff, 0xffffffff),
                         (0x80000000, 0x80000000), (0, 123)):
                with self.subTest(image=rel, a=hex(a), b=hex(b)):
                    emu, res = self._run(rel, variant, "mulu32_32_64", {14: a, 13: b})
                    got = emu.regs[12] | (emu.regs[11] << 32)
                    self.assertEqual(got, (a * b) & 0xffffffffffffffff, res["reason"])
                    self.assertTrue(res["reason"].startswith("unsupported exit"), res["reason"])
                    self.assertEqual(emu.sp, 0x4000)

    def test_source_ticks_from_ns_us_to_us_expected_from_source(self):
        # kernel.fuc:ticks_from_ns calls mulu(ns, HW_TICKS_PER_US), divides the
        # low word by 1000, and on high-word overflow divides ns by 1000 first;
        # ticks_from_us returns us*HW_TICKS_PER_US or 0 if the high word is nonzero;
        # ticks_to_us divides ticks by HW_TICKS_PER_US (unsigned div).
        # HW_TICKS_PER_US is 203 in gf100.fuc3 and 324 in gk208.fuc5 wrappers.
        for rel, variant, ticks in (("subdev/pmu/fuc/gf100.fuc3", "fuc3", 203),
                                    ("subdev/pmu/fuc/gk208.fuc5", "fuc5", 324)):
            for us in (0, 1, 5000, 0x1000000):
                with self.subTest(image=rel, us=us):
                    emu, res = self._run(rel, variant, "ticks_from_us", {14: us})
                    prod = us * ticks
                    self.assertEqual(emu.regs[14], prod if prod < 2**32 else 0, res["reason"])
                    self.assertTrue(res["reason"].startswith("unsupported exit"), res["reason"])
            for ns in (0, 1, 1000, 1000003, 0xffffffff):
                with self.subTest(image=rel, ns=ns):
                    emu, res = self._run(rel, variant, "ticks_from_ns", {14: ns})
                    prod = ns * ticks
                    exp = (prod // 1000) if prod < 2**32 else ((ns // 1000) * ticks)
                    self.assertEqual(emu.regs[14], exp & 0xffffffff, res["reason"])
                    self.assertTrue(res["reason"].startswith("unsupported exit"), res["reason"])
            for t in (0, 1, ticks - 1, ticks, 1000003):
                with self.subTest(image=rel, t=t):
                    emu, res = self._run(rel, variant, "ticks_to_us", {14: t})
                    self.assertEqual(emu.regs[14], t // ticks, res["reason"])
                    self.assertTrue(res["reason"].startswith("unsupported exit"), res["reason"])

    @unittest.expectedFailure
    def test_source_find_table_walk_expected_from_source(self):
        # kernel.fuc:find starts at #proc_list_head (0x58 from the process data
        # layout in the header comments/symbols), tests D[$r8+#proc_id] against
        # $r14, advances by #proc_size (0x58), stops at #proc_list_tail (0x268),
        # sets $p1 on success and returns the entry pointer in $r14.
        # PROCESS order after proc_kern: host, memx, perf, i2c, test, idle.
        # This currently fails at bset $flags $p1 (envydis prints $p1; the
        # interpreter parser expects p1) - see REPORT finding.
        labels, _, _, _ = self._image("subdev/pmu/fuc/gf100.fuc3", "fuc3")
        head, tail, step = labels["proc_list_head"], labels["proc_list_tail"], 0x58
        expected = {
            0x54534f48: (head + 0 * step, True),   # PROC_HOST
            0x584d454d: (head + 1 * step, True),   # PROC_MEMX
            0x46524550: (head + 2 * step, True),   # PROC_PERF
            0x5f433249: (head + 3 * step, True),   # PROC_I2C_
            0x54534554: (head + 4 * step, True),   # PROC_TEST
            0x454c4449: (head + 5 * step, True),   # PROC_IDLE
            0x52544e49: (tail, False),             # PROC_KERN is not in the list
            0xdeadbeef: (tail, False),
        }
        self.assertEqual((head, tail, (tail - head) // step), (0x58, 0x268, 6))
        for name, (addr, ok) in expected.items():
            with self.subTest(name=hex(name)):
                emu, res = self._run("subdev/pmu/fuc/gf100.fuc3", "fuc3", "find", {14: name})
                self.assertTrue(res["reason"].startswith("unsupported exit"), res["reason"])
                self.assertEqual((emu.regs[14], emu.predicates[1]), (addr, ok), res["reason"])

    def test_source_send_proc_queue_pointer_arithmetic_expected_from_source(self):
        # kernel.fuc:send_proc (0x2d1 in gf100.fuc3): with qget=$r8, qput=$r9,
        # space iff ($r8 ^ 4) != $r9; entry = $r14 + #proc_queue(0x18) +
        # (($r9 & 3) << #proc_qlen(4)); writes proc_id/message/data0/data1 at
        # +0/+4/+8/+0xc; PUT = ($r9+1) & 0xf at $r14+#proc_qput(0x10); then
        # bset $flags $p2 (where the interpreter currently stops).
        labels, _, _, _ = self._image("subdev/pmu/fuc/gf100.fuc3", "fuc3")
        P = 0x1000

        def setup(emu):
            emu.write(P + 0x00, 32, 0x54534f48, 0)   # proc id
            emu.write(P + 0x10, 32, 2, 0)            # proc_qput
            emu.write(P + 0x14, 32, 2, 0)            # proc_qget
            emu.write(0x2000, 32, 0x52544e49, 0)     # current process proc_id
            emu.trace["dmem"].clear()

        emu, res = self._run("subdev/pmu/fuc/gf100.fuc3", "fuc3", "send_proc",
                             {14: P, 15: 0x2000, 13: 0x111, 12: 0x222, 11: 0x333}, setup)
        entry = P + 0x18 + ((2 & 3) << 4)
        words = [int.from_bytes(emu.dmem[entry + 4 * i:entry + 4 * i + 4], "little") for i in range(4)]
        self.assertEqual(words, [0x52544e49, 0x111, 0x222, 0x333], res["reason"])
        self.assertEqual(int.from_bytes(emu.dmem[P + 0x10:P + 0x14], "little"), 3, res["reason"])
        # The current interpreter also stops at the final bset $flags $p2
        # (finding reported separately; functional writes above already match).

    def test_source_gr_queue_put_expected_from_source(self):
        # engine/gr/fuc/com.fuc:queue_put: queue pointer $r13; GET at +0, PUT at +4;
        # full iff (GET ^ 8) == PUT; store command/data at
        # $r13 + 8 + ((PUT & 7) << 3); then PUT = (PUT + 1) & 0xf.
        for rel, variant in (("engine/gr/fuc/gpcgk104.fuc3", "fuc3"),
                             ("engine/gr/fuc/gpcgk208.fuc5", "fuc5")):
            for start, cmd, data in ((0, 0x1111, 0x2222), (7, 0xaaaa, 0xbbbb)):
                with self.subTest(image=rel, put=start):
                    Q = 0x1000

                    def setup(emu, start=start):
                        emu.write(Q + 0, 32, 0, 0)
                        emu.write(Q + 4, 32, start, 0)
                        emu.trace["dmem"].clear()

                    emu, res = self._run(rel, variant, "queue_put",
                                         {13: Q, 14: cmd, 15: data}, setup)
                    self.assertTrue(res["reason"].startswith("unsupported exit"), res["reason"])
                    off = Q + 8 + ((start & 7) << 3)
                    self.assertEqual(int.from_bytes(emu.dmem[off:off + 4], "little"), cmd)
                    self.assertEqual(int.from_bytes(emu.dmem[off + 4:off + 8], "little"), data)
                    self.assertEqual(int.from_bytes(emu.dmem[Q + 4:Q + 8], "little"), (start + 1) & 0xf)


if __name__ == "__main__":
    unittest.main()
