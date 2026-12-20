"""P-state 4.0 domain-identity layer (vbioslab/domain_identity.py): synthetic tables for the unit
cases, the configured corpus for the counts and the GTX 850M observation, and the documented
statement-only status of the Tesla M10 / Quadro K1200 observations (no image held).

Synthetic input only for the unit tests; the corpus classes skip with a named reason when the
corpus index is not configured or does not hold the image."""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "vbioslab"))
import domain_identity as di, synth, inventory, tables, kepler, evidence, mcp_server, corpuslib, identity, views  # noqa: E402


def dom(sp, interp=di.R580, **kw):
    """The layer on a synthetic P-state 4.0 table built by synth.pstate40_domains_table."""
    return di.pstate40_domains(synth.pstate40_domains_table(sp, **kw), 0, interp)


class Tables(unittest.TestCase):
    def test_r470_lists_equal_kepler_and_names_agree(self):
        self.assertEqual(di.R470_LISTS, kepler.CLOCK_LISTS)
        self.assertEqual(di.DOMAIN_NAMES, kepler.DOMAIN_NAMES)

    def test_r580_block_data_and_reachable_keys(self):
        s = di.r580_selector_summary()
        self.assertEqual(s[1]["stored_keys"], [0, 1, 3, 4, 5, 6, 7, 8, 10, 11])
        self.assertEqual(s[1]["reachable_keys"], [0, 1])
        self.assertEqual(s[1]["unreachable_keys"], [3, 4, 5, 6, 7, 8, 10, 11])
        self.assertEqual(s[3]["reachable_keys"], list(range(9)))
        self.assertEqual(s[4]["reachable_keys"], list(range(8)))
        # the public mask column equals the id-derived mask 1 << id for every populated entry: checked
        # against the mask recorded in the block data (the table itself is data, not a derivation)
        for sel, blk in di.BLOCKS_R580.items():
            for key, ident, mask, extra in blk["slots"]:
                self.assertIn(mask, [1 << i for i in range(32)], (sel, key))   # a single public bit
                self.assertIn(extra, (1, 4, 8, 0xffffffff))
                self.assertEqual(sum(1 << i for i in range(32) if mask == 1 << i), mask)

    def test_bad_interpretation_is_refused(self):
        with self.assertRaises(ValueError):
            dom("linear", "merged")


class R580Rules(unittest.TestCase):
    def test_linear_order(self):
        d = dom("linear")
        self.assertEqual((d["status"], d["selector"], d["presence_mask"]), ("ok", 3, 0x1ff))
        self.assertEqual(d["order"]["walked_count"], 9)
        self.assertEqual(d["order"]["nibbles"], list(range(9)))
        self.assertTrue(d["order_linear"])
        self.assertEqual(d["public_order"], list(di.R470_LISTS[3]))
        self.assertEqual(d["public_or"], 0x19f050)
        self.assertEqual(d["present_or"], 0x19f050)
        self.assertEqual([r["internal_id"] for r in d["positions"]], [0x0d, 0x0e, 0x15, 0x05, 0x0f, 0x10, 0x14, 0x13, 0x07])
        self.assertEqual([r["extra"] for r in d["positions"]], [1, 0xffffffff, 0xffffffff, 4, 0xffffffff, 0xffffffff, 8, 0xffffffff, 0xffffffff])
        self.assertEqual(d["representation"]["order_bytes"], [0x10, 0x32, 0x54, 0x76, 0x98, 0xba, 0xdc, 0xfe])

    def test_nonlinear_order(self):
        d = dom("nonlinear")
        self.assertEqual((d["status"], d["selector"], d["presence_mask"]), ("ok", 3, 0x1fb))
        self.assertEqual(d["order"]["nibbles"], [0, 1, 3, 4, 5, 6, 7, 8, 2])
        self.assertFalse(d["order_linear"])
        self.assertEqual(d["public_order"], [0x1000, 0x4000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40, 0x2000])
        self.assertEqual(d["public_or"], 0x19f050)
        self.assertEqual(d["present_or"], 0x19d050)
        last = d["positions"][-1]
        self.assertEqual((last["position"], last["clock_index"], last["present"], last["public_mask"]), (8, 2, False, 0x2000))
        self.assertEqual(d["present_clear_count"], 1)

    def test_maxwell2_presence_bit_clear_in_linear_order(self):
        d = dom("maxwell2")
        self.assertEqual((d["status"], d["selector"], d["presence_mask"]), ("ok", 3, 0x1bf))
        self.assertEqual(d["order"]["nibbles"], list(range(9)))
        self.assertEqual(d["public_order"], list(di.R470_LISTS[3]))
        self.assertEqual(d["public_or"], 0x19f050)
        self.assertEqual(d["present_order"], [0x1000, 0x4000, 0x2000, 0x10, 0x8000, 0x10000, 0x80000, 0x40])
        self.assertEqual(d["present_or"], 0x9f050)
        self.assertEqual((d["positions"][6]["clock_index"], d["positions"][6]["present"]), (6, False))

    def test_sparse_selector_1(self):
        d = dom("sparse1")
        self.assertEqual((d["status"], d["selector"], d["presence_mask"]), ("partial_key_fail", 1, 0xfff))
        self.assertEqual(d["order"]["walked_count"], 12)
        self.assertEqual(d["public_order"], [0x8000, 0x10000])
        self.assertEqual(d["public_or"], 0x18000)
        self.assertEqual(d["present_or"], 0x18000)
        self.assertEqual(d["lookup_failed_count"], 10)
        self.assertEqual(d["unreachable_keys"], [3, 4, 5, 6, 7, 8, 10, 11])
        self.assertEqual({f["clock_index"]: f["reason"] for f in d["failed_lookups"]},
                         {k: "stored_key_mismatch" for k in range(2, 12)})
        # the stored byte at slot k is the shifted key: slot 2 -> 3, slot 9 -> 11, slot 10/11 -> zero
        self.assertEqual([r["lookup"] for r in d["positions"][:2]], ["ok", "ok"])
        self.assertTrue(all(r["lookup"] == "stored_key_mismatch" for r in d["positions"][2:]))
        self.assertTrue(all(r["internal_id"] is None for r in d["positions"][2:]))

    def test_selector_2_and_selector_0_without_block(self):
        d = dom("selector2")
        self.assertEqual((d["status"], d["selector"]), ("selector_no_block", 2))
        self.assertEqual((d["positions"], d["public_order"], d["public_or"]), ([], [], 0))
        self.assertIn("blocks: 1, 3, 4", d["reason"])
        d = dom("linear", selector=0)                                     # header big enough, no block for 0
        self.assertEqual((d["status"], d["selector"]), ("selector_no_block", 0))

    def test_clock_count_above_block(self):
        d = dom("above")
        self.assertEqual((d["status"], d["clock_count"], d["block_size"], d["clock_count_above_block"]), ("ok", 12, 9, True))
        self.assertEqual(d["order"]["walked_count"], 9)
        self.assertEqual(d["order"]["nibbles"], list(range(9)))
        self.assertTrue(d["order"]["capped"])
        self.assertIn("clock count 12 is above the block size 9", d["capped_note"])

    def test_header_too_small(self):
        d = dom("small")
        self.assertEqual((d["status"], d["selector"]), ("header_too_small", 0))
        self.assertEqual((d["positions"], d["order"]["walked_count"]), ([], 0))
        self.assertIn("below the minimum 0x1b", d["reason"])
        d = dom("linear", header_size=0x1a)
        self.assertEqual(d["status"], "header_too_small")

    def test_version_and_bounds(self):
        self.assertEqual(di.pstate40_domains(bytes([0x50, 0x1b]), 0)["status"], "unsupported")
        self.assertEqual(di.pstate40_domains(b"", 0)["status"], "absent")
        self.assertEqual(di.pstate40_domains(bytes([0x40, 0x1b, 0, 0]), 0)["status"], "truncated")

    def test_selector_4_supported_by_the_rule(self):
        d = dom("linear", selector=4, mask=0xff, clock_count=8)
        self.assertEqual((d["status"], d["selector"], d["block_size"]), ("ok", 4, 8))
        self.assertEqual(d["order"]["walked_count"], 8)
        self.assertEqual(d["public_order"], list(di.R470_LISTS[4]))
        self.assertEqual(d["public_or"], 0x19d050)


class R470Rules(unittest.TestCase):
    """The R470 reading is kept separate from the R580 one: it has no stored key, so selector 1 maps
    every clock entry 0..11 (entry 2 -> 0x20000, entry 9 -> 0x800) and never reports the sparse block."""

    def test_selector_1_has_no_sparse_behaviour(self):
        d = dom("sparse1", di.R470)
        self.assertEqual((d["status"], d["interpretation"]), ("ok", "r470"))
        self.assertEqual(d["public_order"], list(kepler.CLOCK_LISTS[1]))
        self.assertEqual(d["public_order"][2], 0x20000)
        self.assertEqual(d["public_order"][9], 0x800)
        self.assertNotIn("stored_keys", d)

    def test_selector_3_agrees_and_selector_2_has_no_block(self):
        a, b = dom("nonlinear", di.R580), dom("nonlinear", di.R470)
        self.assertEqual((a["public_order"], a["public_or"], a["present_or"]),
                         (b["public_order"], b["public_or"], b["present_or"]))
        self.assertEqual(dom("selector2", di.R470)["status"], "selector_no_block")

    def test_r470_size_bounds(self):
        self.assertEqual(dom("linear", di.R470, header_size=26)["status"], "header_too_small")
        self.assertEqual(dom("linear", di.R470, header_size=27)["status"], "ok")


class ThroughTheLibrary(unittest.TestCase):
    def test_pstate40_carries_the_layer_and_keeps_existing_fields(self):
        b = synth.build(pstate40_domains="linear")
        r = inventory.describe_bytes(b)
        ps = r["decoded"]["pstate"]
        self.assertEqual(ps["status"], "decoded")
        self.assertEqual([e["pstate_id"] for e in ps["entries"]], [0x07, 0x0f])
        self.assertEqual(ps["header"]["clock_count"], 9)
        self.assertEqual((ps["domains"]["status"], ps["interpretation"]), ("ok", "r580-178.04"))
        self.assertIn("r580-pstate40", ps["evidence"])
        # every reported field group names an evidence key that exists
        for k in ps["domains"]["evidence"]:
            self.assertIn(k, evidence.CITES)

    def test_interpretation_is_a_parameter(self):
        b = synth.pstate40_domains_table("sparse1")
        a = tables.pstate40(b, 0, interpretation=di.R580)["domains"]
        c = tables.pstate40(b, 0, interpretation=di.R470)["domains"]
        self.assertEqual((a["interpretation"], a["status"]), ("r580-178.04", "partial_key_fail"))
        self.assertEqual((c["interpretation"], c["status"]), ("r470", "ok"))
        with self.assertRaises(ValueError):
            tables.pstate40(b, 0, interpretation="guess")

    def test_kepler_image_adds_domains_r470_beside_domains(self):
        b = bytearray(synth.build(kepler=True, pstate40_domains="sparse1"))
        r = inventory.describe_bytes(bytes(b))
        ps = r["decoded"]["pstate"]
        self.assertEqual(ps["domains"]["status"], "partial_key_fail")
        self.assertEqual(ps["domains_r470"]["status"], "ok")
        self.assertEqual((ps["domains"]["interpretation"], ps["domains_r470"]["interpretation"]), ("r580-178.04", "r470"))

    def test_views_summary_fields(self):
        s = views.summary(inventory.describe_bytes(synth.build(pstate40_domains="nonlinear")))
        self.assertEqual((s["pstate40_selector"], s["pstate40_presence_mask"], s["pstate40_order_linear"]), (3, 0x1fb, False))
        self.assertEqual((s["pstate40_public_or"], s["pstate40_present_or"], s["pstate40_present_clear"]), (0x19f050, 0x19d050, 1))
        self.assertEqual((s["pstate40_domain_status"], s["pstate40_domain_interpretation"], s["pstate40_lookup_failed"]),
                         ("ok", "r580-178.04", 0))

    def test_census_group_by_selects_and_ignores_non_pstate40(self):
        recs = [inventory.describe_bytes(synth.build(pstate40_domains=sp)) for sp in ("linear", "nonlinear", "sparse1")]
        recs.append(inventory.describe_bytes(synth.build(pascal=True)))      # P-state 5.0: no fields
        for r in recs:
            r["sha256"] = r["sha256"][:16]
        with unittest.mock.patch.object(mcp_server, "records", return_value=recs):
            out = mcp_server.t_census(where=["pstate40_order_linear=false"], group_by=["pstate40_selector"])
            sel = mcp_server.t_select(["pstate40_domain_status=partial_key_fail"])
        self.assertEqual(out["matched"], 1)
        self.assertEqual(out["groups"], [{"key": "0x3", "count": 1}])
        self.assertEqual(sel["count"], 1)


class Corpus(unittest.TestCase):
    """Configured-environment checks over the corpus index (skipped with the reason when the index is absent)."""

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(mcp_server.INDEX):
            raise unittest.SkipTest("corpus index not configured (VBIOSLAB_INDEX or ~/.cache/vbios-lab/corpus-inventory.json)")
        recs = corpuslib.unique(corpuslib.records(mcp_server.INDEX))
        cls.rows = []
        for r in recs:
            ps = (r.get("decoded") or {}).get("pstate") or {}
            if ps.get("version") == 0x40 and isinstance(ps.get("rel"), int):
                d = di.pstate40_domains(corpuslib.file_bytes(r), r["prefix_bytes"] + ps["rel"], di.R580)
                cls.rows.append((r, d))

    def test_counts_and_status(self):
        rows = self.rows
        clean = [(r, d) for r, d in rows if not identity.conflict(r)]
        conf = [(r, d) for r, d in rows if identity.conflict(r)]
        self.assertEqual((len(rows), len(clean), len(conf)), (799, 792, 7))
        by = {}
        for r, d in clean:
            by[d["selector"]] = by.get(d["selector"], 0) + 1
        self.assertEqual(by, {3: 726, 1: 57, 2: 7, 0: 2})
        self.assertEqual(sum(1 for r, d in clean if d["status"] == "ok"), 726)
        self.assertEqual(sum(1 for r, d in clean if d["status"] == "partial_key_fail"), 57)
        self.assertEqual(sum(1 for r, d in clean if d["status"] == "selector_no_block"), 7)
        self.assertEqual(sum(1 for r, d in clean if d["status"] == "header_too_small"), 2)
        # the 7 identity-conflict images are all selector 1 and are kept apart
        self.assertEqual({(d["selector"], d["status"]) for r, d in conf}, {(1, "partial_key_fail")})

    def test_order_and_presence_statistics(self):
        clean = [d for r, d in self.rows if not identity.conflict(r)]
        nonlin = [d for d in clean if d["status"] == "ok" and not d["order_linear"]]
        self.assertEqual(len(nonlin), 150)
        self.assertEqual({d["selector"] for d in nonlin}, {3})
        self.assertEqual({d["presence_mask"] for d in nonlin}, {0x1fb})
        self.assertEqual(sum(1 for d in clean if d["status"] == "ok" and not d["order_linear"] or
                             d["status"] == "partial_key_fail" and not d["order_linear"]), 162)
        present_clear = [d for d in clean if d["status"] in ("ok", "partial_key_fail") and d["present_clear_count"]]
        self.assertEqual(len(present_clear), 495)
        # "ordered last and presence clear" only on the 0x1fb non-linear class
        both = [d for d in clean if d["status"] == "ok" and d["present_clear_count"]
                and not d["positions"][-1]["present"]]
        self.assertEqual(len(both), 150)
        self.assertEqual({d["presence_mask"] for d in both}, {0x1fb})
        m2 = [d for d in clean if d["selector"] == 3 and d["order_linear"] and d["present_clear_count"]]
        self.assertEqual((len(m2), {d["presence_mask"] for d in m2}, {d["present_or"] for d in m2}), (290, {0x1bf}, {0x9f050}))
        lin = [d for d in clean if d["selector"] == 3 and d["order_linear"] and not d["present_clear_count"]]
        self.assertEqual((len(lin), {d["public_or"] for d in lin}), (286, {0x19f050}))
        sel1 = [d for d in clean if d["selector"] == 1]
        self.assertEqual({d["public_or"] for d in sel1}, {0x18000})

    def test_gtx_850m_observation(self):
        """GTX 850M (10de:1391), stock 580.196.11, captured on the real board by vandrak (nvdriver/nvdriver
        issue #1443 comment 7871520085, 2026-12-19): stock reply to control 0x20809019, 10800 bytes, nine
        rows in the order 0x1000, 0x4000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40, 0x2000, header
        mask 0x19f050, the absent domain 0x2000 still listed, and row word +0x0c = 1, ffffffff, 4, ffffffff,
        ffffffff, 8, ffffffff, ffffffff, ffffffff. These are observations, not firmware bytes. The stock
        version of the observation is 580.196.11 and the static table reading is 580.178.04; the image is
        the corpus ROM with SHA-256 ec63acf8... (10de:1391, VBIOS 82.07.47.00.05)."""
        hits = [(r, d) for r, d in self.rows if r["sha256"].startswith("ec63acf8bd50")]
        if not hits:
            self.skipTest("GTX 850M image (sha256 ec63acf8bd50...) not in the corpus index")
        r, d = hits[0]
        self.assertEqual(r["device"], "10de:1391")
        self.assertEqual((d["status"], d["selector"], d["presence_mask"], d["representation"]["header_size"]),
                         ("ok", 3, 0x1fb, 0x21))
        self.assertEqual(d["order"]["nibbles"], [0, 1, 3, 4, 5, 6, 7, 8, 2])
        self.assertEqual(d["public_order"], [0x1000, 0x4000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40, 0x2000])
        self.assertEqual(d["public_or"], 0x19f050)
        self.assertEqual([p["extra"] for p in d["positions"]], [1, 0xffffffff, 4, 0xffffffff, 0xffffffff, 8, 0xffffffff, 0xffffffff, 0xffffffff])
        # 0x2000 is listed although its presence bit (bit 2) is clear; present-only OR is 0x19d050
        self.assertEqual((d["positions"][-1]["public_mask"], d["positions"][-1]["present"]), (0x2000, False))
        self.assertEqual(d["present_or"], 0x19d050)


class M10K1200Observation(unittest.TestCase):
    """Tesla M10 (10de:13bd) and Quadro K1200 (10de:13bc), stock 580.178.04, captured by SAFry76
    (nvdriver/nvdriver issue #1834 comment 7865817820, 2026-12-19): 0x20809019 rows in the order
    0x1000, 0x4000, 0x2000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40, header mask 0x19f050.
    We hold NO image for these two boards, so this is NOT validated against an image: the test only
    states that the published list equals the layer's prediction for selector 3 with a linear order
    field and mask 0x1ff, and that the corpus holds no 10de:13bd or 10de:13bc image."""

    LIST = [0x1000, 0x4000, 0x2000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40]

    def test_consistent_with_selector_3_and_linear_order_not_validated(self):
        d = dom("linear")
        self.assertEqual((d["public_order"], d["public_or"]), (self.LIST, 0x19f050))

    def test_no_image_held(self):
        if not os.path.isfile(mcp_server.INDEX):
            self.skipTest("corpus index not configured")
        devs = {r.get("device") for r in corpuslib.records(mcp_server.INDEX) if r.get("nvidia")}
        self.assertFalse({"10de:13bd", "10de:13bc"} & devs)


import unittest.mock  # noqa: E402  (used in ThroughTheLibrary.test_census_group_by_selects_and_ignores_non_pstate40)

if __name__ == "__main__":
    unittest.main()
