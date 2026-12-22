"""Tests for vbioslab.fw_dmem (DMEM placement / refs / dispatch tables)."""
import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import firmware  # noqa: E402
import ls_layout  # noqa: E402
import fw_dmem  # noqa: E402


def _envydis_built():
    try:
        return (firmware._cfg_path("VBIOSLAB_ENVYTOOLS", "envytools") / "build/envydis/envydis").exists()
    except RuntimeError:
        return False


def _stock_object_configured():
    """The stock object and the nvdriver extractor, resolved as firmware._stock_records resolves them."""
    try:
        obj = firmware._cfg_path("VBIOSLAB_STOCK_OBJECT", "stock_object")
        src = firmware._cfg_path("VBIOSLAB_NVDRIVER_SRC", "nvdriver_src")
    except RuntimeError:
        return False
    return obj.is_file() and (src / "tools/extract_gv100_firmware.py").is_file()


def _stock_pmu(chip, image_name):
    rows = firmware._stock_records(chip)
    hits = [r for r in rows if r.get("name") == image_name]
    if len(hits) != 1:
        raise AssertionError(f"expected 1 {chip} {image_name}, got {len(hits)}")
    return hits[0]


class FwDmemSyntheticTests(unittest.TestCase):
    def test_placement_refuses_no_nb_dmem_overlays(self):
        layout = {'format': 'nvfw_ls_desc', 'version': 0, 'nb_dmem_overlays': None,
                  'fields': {'app_start_offset': 0, 'app_size': 0x100, 'app_resident_data_offset': 0,
                             'app_resident_data_size': 0x10}}
        res = fw_dmem.placement(bytes(0x200), layout)
        self.assertEqual(res['status'], 'refused')
        self.assertIn('no nb_dmem_overlays', res['reason'])

    def test_placement_refuses_no_candidate(self):
        layout = {'format': 'nvfw_ls_desc_v2', 'version': 2, 'nb_dmem_overlays': 3,
                  'fields': {'app_start_offset': 0, 'app_size': 0x100, 'app_resident_data_offset': 0,
                             'app_resident_data_size': 0x20}}
        img = bytes(0x200)  # all zeros, first u32 != res_size
        res = fw_dmem.placement(img, layout)
        self.assertEqual(res['status'], 'refused')
        self.assertIn('no placement candidate', res['reason'])

    def test_placement_refuses_non_monotonic(self):
        nb = 3
        res_size = 0x10
        flat_end = 0x40
        vals = [res_size, 0x30, 0x20]  # non-monotonic
        dmem = struct.pack('<' + 'I' * nb, *vals) + bytes(0x100)
        layout = {'format': 'nvfw_ls_desc_v2', 'version': 2, 'nb_dmem_overlays': nb,
                  'fields': {'app_start_offset': 0, 'app_size': res_size + flat_end,
                             'app_resident_data_offset': 0, 'app_resident_data_size': res_size}}
        res = fw_dmem.placement(dmem, layout)
        self.assertEqual(res['status'], 'refused')
        self.assertIn('non-monotonic', res['reason'])
        self.assertIn('table', res)

    def test_placement_accepts_monotonic(self):
        nb = 3
        res_size = 0x10
        flat_end = 0x40
        vals = [res_size, 0x20, 0x30]
        dmem = struct.pack('<' + 'I' * nb, *vals) + bytes(0x100)
        layout = {'format': 'nvfw_ls_desc_v2', 'version': 2, 'nb_dmem_overlays': nb,
                  'fields': {'app_start_offset': 0, 'app_size': res_size + flat_end,
                             'app_resident_data_offset': 0, 'app_resident_data_size': res_size}}
        res = fw_dmem.placement(dmem, layout)
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['table']['dmem_off'], 0)
        self.assertEqual(len(res['regions']), 3)
        self.assertEqual(res['regions'][0]['dmem_start'], res_size)
        self.assertEqual(res['regions'][-1]['dmem_end'], res_size + flat_end)


def _listing(*asm, base=0x100, at=0x300):
    """Synthetic envydis -n text; each instruction is 4 bytes."""
    return "".join(f"{at + 4 * i:08x}: 00 00 00 00           {a}\n" for i, a in enumerate(asm))


def _refs(*asm):
    insns = fw_dmem.parse_disassembly(_listing(*asm), addr_adjust=-0x200)
    region = {'overlay': 0, 'dmem_start': 0x1000, 'dmem_end': 0x2000, 'size': 0x1000}
    return fw_dmem.dmem_refs(insns, [region])


def _bases(res):
    return [r['base_const'] for g in res['regions'] for f in g['functions'] for r in f['refs']]


def _layout(app_start, res_off=0x40, res_size=0x20, app_size=0x400, nb=3):
    return {'format': 'nvfw_ls_desc_v2', 'version': 2, 'nb_dmem_overlays': nb,
            'fields': {'app_start_offset': app_start, 'app_size': app_size,
                       'app_resident_data_offset': res_off, 'app_resident_data_size': res_size}}


def _image(layout, vals):
    f = layout['fields']
    img = bytearray(f['app_start_offset'] + f['app_size'])
    struct.pack_into('<%dI' % len(vals), img, f['app_start_offset'] + f['app_resident_data_offset'], *vals)
    return bytes(img)


class FwDmemDefUseTests(unittest.TestCase):
    def test_sethi_keeps_the_low_half(self):
        self.assertEqual(_bases(_refs("mov $r9 0x1234", "sethi $r9 0x0", "ld b32 $r1 D[$r9]")), [0x1234])
        # envydis prints the sethi operand already shifted
        self.assertEqual(_bases(_refs("mov $r9 0x1234", "sethi $r9 0x20000", "ld b32 $r1 D[$r9]")), [])
        res = _refs("mov $r9 0x1234", "sethi $r9 0x0", "ld b32 $r1 D[$r9]")
        self.assertEqual(res['control']['total_dmem_range_immediate_loads'], 1)
        self.assertEqual(res['control']['dmem_range_loads_never_used_as_d_base'], 0)

    def test_other_register_writes_drop_the_constant(self):
        for writer in ("extr $r9 $r2 0x0:0x3", "iord $r9 I[$r2]", "neg b32 $r9", "mulu $r9 $r2 0x4",
                       "clear b8 $r9", "mov b8 $r9 $r2"):
            with self.subTest(writer=writer):
                self.assertEqual(_bases(_refs("mov $r9 0x1234", writer, "ld b32 $r1 D[$r9]")), [])

    def test_calls_drop_caller_saved_constants_only(self):
        self.assertEqual(_bases(_refs("mov $r10 0x1234", "lcall 0x900", "ld b32 $r1 D[$r10]")), [])
        self.assertEqual(_bases(_refs("mov $r3 0x1234", "lcall 0x900", "ld b32 $r1 D[$r3]")), [0x1234])

    def test_register_plus_register_operands(self):
        self.assertEqual(_bases(_refs("mov $r9 0x1234", "ld b8 $r1 D[$r9+$r2]")), [0x1234])
        self.assertEqual(_bases(_refs("mov $r9 0x1234", "st b8 D[$r2+$r9] $r1")), [0x1234])

    def test_refs_outside_overlays_are_returned(self):
        res = _refs("mov $r9 0x40", "ld b32 $r1 D[$r9]")
        self.assertEqual([r['base_const'] for r in res['refs_outside_overlays']], [0x40])


class FwDmemImageTests(unittest.TestCase):
    def test_addresses_follow_app_start_offset(self):
        layout = _layout(0x200)
        img = _image(layout, [0x20, 0x30, 0x34])
        # disassembled at base 0x100: payload 0x204 is code, payload 0x100 precedes the app
        text = (_listing("mov $r9 0x24", "ld b32 $r1 D[$r9]", at=0x304)
                + _listing("mov $r9 0x24", "ld b32 $r1 D[$r9]", at=0x200))
        res = fw_dmem.analyze(img, layout=layout, disasm_text=text)
        refs = [r for g in res['dmem_refs']['regions'] for f in g['functions'] for r in f['refs']]
        self.assertEqual([(r['imem'], r['payload_off']) for r in refs], [(0x8, 0x208)])
        self.assertEqual(res['dmem_refs']['insn_count'], 2)

    def test_placement_refuses_out_of_range_single_candidate(self):
        layout = _layout(0, res_off=0, res_size=0x10, app_size=0x50)
        res = fw_dmem.placement(_image(layout, [0x10, 0x20, 0x9999]), layout)
        self.assertEqual(res['status'], 'refused')
        self.assertIn('out of range', res['reason'])

    def test_placement_refuses_short_resident_data(self):
        layout = _layout(0, res_off=0, res_size=0x8, nb=3)
        res = fw_dmem.placement(_image(layout, [0x8]), layout)
        self.assertEqual(res['status'], 'refused')

    def test_placement_refuses_truncated_image(self):
        layout = _layout(0, res_off=0, res_size=0x10, app_size=0x400)
        res = fw_dmem.placement(_image(layout, [0x10, 0x20, 0x30])[:0x100], layout)
        self.assertEqual(res['status'], 'refused')
        self.assertIn('truncated', res['reason'])


class FwDmemDispatchTests(unittest.TestCase):
    layout = _layout(0, res_off=0, res_size=0x10, app_size=0x2000)
    region = [{'overlay': 0, 'dmem_start': 0x1000, 'dmem_end': 0x2000, 'size': 0x1000}]

    def _tables(self, ids, asm=()):
        img = bytearray(0x2000)
        for i, n in enumerate(ids):
            struct.pack_into('<III', img, 0x1000 + 12 * i, n, 0x2000 + 4 * i, 0)
        insns = fw_dmem.parse_disassembly(_listing(*asm), addr_adjust=-0x100)
        return fw_dmem.dispatch_tables(bytes(img), self.layout, insns, self.region)

    def test_code_targets_carry_payload_offsets(self):
        layout = _layout(0x200, res_off=0x40, res_size=0x10, app_size=0x2000)
        img = bytearray(0x2200)
        for i in range(3):
            struct.pack_into('<III', img, 0x240 + 0x1000 + 12 * i, i + 1, 0x2000 + 4 * i, 0)
        text = _listing("mov $r13 0x1000", "lcall 0x900", "mov $r9 0x1000", "ld b32 $r1 D[$r9]", at=0x400)
        insns = fw_dmem.parse_disassembly(text, addr_adjust=-0x300)
        out = fw_dmem.dispatch_tables(bytes(img), layout, insns, self.region)
        rec = out['tables'][0]['records'][0]
        self.assertEqual((rec['handler_payload_off'], rec['f2_payload_off']), (0x2200, None))
        self.assertEqual(out['calls_after_dmem_immediate'][0]['dispatcher_payload_off'], 0xb00)
        func = fw_dmem.dmem_refs(insns, self.region)['regions'][0]['functions'][0]
        self.assertEqual(func['func_payload_off'] - func['func_imem'], 0x200)

    def test_repeated_ids_are_not_a_dispatch_table(self):
        self.assertEqual(self._tables([0, 0, 0, 0])['tables'], [])
        self.assertEqual(len(self._tables([1, 2, 3])['tables']), 1)

    def test_operands_the_scan_did_not_list_are_reported(self):
        # 0x1024 starts the fourth record (a table joined to the first); 0x1800 holds no record run
        out = self._tables([1, 2, 3, 4, 5], ("mov $r13 0x1000", "lcall 0x900", "mov $r13 0x1024", "lcall 0x900",
                                             "mov $r13 0x1800", "lcall 0x900", "mov $r13 0x1900", "lcall 0xa00"))
        self.assertFalse(out['complete'])
        self.assertEqual([(u['dmem_va'], u['inside_table']) for u in out['unlisted_dispatcher_operands']],
                         [(0x1024, 0x1000), (0x1800, None)])   # 0xa00 takes no listed table
        self.assertEqual(out['tables'][0]['operands_inside'], [0x1024])

    def test_call_association_stops_at_calls_and_overwrites(self):
        calls = self._tables([1, 2, 3], ("mov $r13 0x1000", "lcall 0x900", "lcall 0xa00"))
        self.assertEqual([c['dispatcher'] for c in calls['calls_after_dmem_immediate']], [0x900])
        calls = self._tables([1, 2, 3], ("mov $r13 0x1000", "mov b32 $r13 $r2", "lcall 0x900"))
        self.assertEqual(calls['calls_after_dmem_immediate'], [])
        calls = self._tables([1, 2, 3], ("mov $r13 0x1000", "sethi $r13 0x0", "lcall 0x900"))
        self.assertEqual([c['matches_reported_table'] for c in calls['calls_after_dmem_immediate']], [True])


@unittest.skipUnless(_stock_object_configured(), "stock object is not configured")
class FwDmemStockPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gp104_img = _stock_pmu('GP104', 'PMU LS image')
        cls.gp104_layout = ls_layout.stock('GP104', '0x114f680')
        cls.gv100_img = _stock_pmu('GV100', 'PMU LS image')
        cls.gv100_layout = ls_layout.stock('GV100', '0x114f6e0')

    def test_gp104_placement(self):
        res = fw_dmem.placement(self.gp104_img['_data'], self.gp104_layout)
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['table']['dmem_off'], 0x2744)
        self.assertEqual(res['table']['count'], 23)
        self.assertTrue(res['table']['mono'])

    def test_gv100_placement(self):
        res = fw_dmem.placement(self.gv100_img['_data'], self.gv100_layout)
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['table']['dmem_off'], 0x2868)
        self.assertEqual(res['table']['count'], 25)
        self.assertTrue(res['table']['mono'])


@unittest.skipUnless(_stock_object_configured(), "stock object is not configured")
@unittest.skipUnless(_envydis_built(), "envytools envydis is not configured or built")
class FwDmemStockDisasmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gp104_img = _stock_pmu('GP104', 'PMU LS image')
        cls.gp104_layout = ls_layout.stock('GP104', '0x114f680')
        cls.gv100_img = _stock_pmu('GV100', 'PMU LS image')
        cls.gv100_layout = ls_layout.stock('GV100', '0x114f6e0')
        cls.gp104_dis = fw_dmem.disassemble_listing(cls.gp104_img['_data'], isa='fuc6', base=0x100)
        cls.gv100_dis = fw_dmem.disassemble_listing(cls.gv100_img['_data'], isa='fuc6', base=0x100)

    def test_gp104_d848_11_sites_24b_stride(self):
        res = fw_dmem.analyze(self.gp104_img['_data'], layout=self.gp104_layout, isa='fuc6',
                              addr_adjust=-0x200, disasm_text=self.gp104_dis)
        refs = res['dmem_refs']
        d848 = []
        for reg in refs['regions']:
            for fn in reg['functions']:
                for r in fn['refs']:
                    if r['base_const'] == 0xd848:
                        d848.append(r)
        self.assertEqual(len(d848), 11)
        # 24-byte stride evidence: most have shl 3 (index*8) after 3*index => 24B; one indexed case.
        shl3 = [r for r in d848 if r.get('shl') == 3]
        self.assertGreaterEqual(len(shl3), 10)
        # all reads
        self.assertTrue(all(r['kind'] == 'read' for r in d848))

    def test_gp104_d800_dispatch_table(self):
        res = fw_dmem.analyze(self.gp104_img['_data'], layout=self.gp104_layout, isa='fuc6',
                              addr_adjust=-0x200, disasm_text=self.gp104_dis)
        tables = {t['dmem_va']: t for t in res['dispatch_tables']['tables']}
        self.assertIn(0xd800, tables)
        t = tables[0xd800]
        self.assertEqual(t['count'], 6)
        self.assertEqual([r['id'] for r in t['records']], [1, 2, 3, 4, 5, 6])
        handlers = [r['handler'] for r in t['records']]
        self.assertEqual(handlers, [0x2a866, 0x2a943, 0x2a7d4, 0x2a72b, 0x2aa01, 0x2aacb])

    def test_gp104_func0b_size_0xd8(self):
        # coordinator-verified: func 0xb sets payload size 0xd8 (payload 0x261a1 / disasm 0x262a1 / IMEM 0x260a1)
        insns = fw_dmem.parse_disassembly(self.gp104_dis, addr_adjust=-0x200)
        hit = [i for i in insns if i['payload_off'] == 0x261a1]
        self.assertEqual([(i['imem'], i['mn'], i['opstr']) for i in hit], [(0x260a1, 'mov', '$r0 0xd8')])

    def test_unlisted_dispatcher_operands(self):
        for chip, img, layout, dis, want in (
                ('GP104', self.gp104_img, self.gp104_layout, self.gp104_dis, [(0xc930, 0xc900), (0xd300, None)]),
                ('GV100', self.gv100_img, self.gv100_layout, self.gv100_dis, [(0xd730, 0xd700), (0xe400, None)])):
            with self.subTest(chip=chip):
                out = fw_dmem.analyze(img['_data'], layout=layout, disasm_text=dis)['dispatch_tables']
                self.assertEqual([(u['dmem_va'], u['inside_table'])
                                  for u in out['unlisted_dispatcher_operands']], want)

    def test_gv100_e900_dispatch_table(self):
        res = fw_dmem.analyze(self.gv100_img['_data'], layout=self.gv100_layout, isa='fuc6',
                              addr_adjust=-0x200, disasm_text=self.gv100_dis)
        tables = {t['dmem_va']: t for t in res['dispatch_tables']['tables']}
        self.assertIn(0xe900, tables)
        t = tables[0xe900]
        self.assertEqual(t['count'], 7)
        self.assertEqual([r['id'] for r in t['records']], [1, 2, 3, 4, 5, 6, 7])


if __name__ == '__main__':
    unittest.main()
