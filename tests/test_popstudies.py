"""Population studies (popstudies.py) on synthetic inventories only: records from synth images, varied in memory.
Run: python3 -m unittest discover -s tests"""
import copy, csv, hashlib, json, os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vbioslab"))
import synth, inventory, popstudies as ps   # noqa: E402

def h(text):
    return hashlib.sha256(text.encode()).hexdigest()

MARKER = "/home/SECRET_USER/private-vbios-folder"     # must never reach an output
MTIME = 1765432109876543210
BASE = {}
def base(kind):
    """A record of a synthetic image (kind: maxwell, pascal, kepler, full), built once."""
    if kind not in BASE:
        kw = {"maxwell": dict(power=True), "pascal": dict(pascal=True), "kepler": dict(kepler=True), "full": dict(full=True)}[kind]
        BASE[kind] = inventory.describe_bytes(synth.build(**kw), f"{kind}.rom")
    return BASE[kind]

def rec(kind, name, legacy=None, device=None, generation=None, family=None, pci_name=None, label=None, sub=None, bios=None, code_type=None):
    """A copy of a synthetic record with a new file SHA-256 (from `name`) and the given fields changed."""
    r = copy.deepcopy(base(kind))
    r["sha256"], r["path"], r["mtime_ns"] = h(name), f"{MARKER}/{name}.rom", MTIME
    r["images"][0]["sha256"] = h("legacy:" + (legacy or name))
    if code_type is not None: r["images"][0]["code_type"] = code_type
    if device: r["device"] = device
    inf = r["inferred"]
    for k, v in (("generation", generation), ("family", family), ("pci_ids_name", pci_name), ("pci_ids_label", label)):
        if v is not None: inf[k] = v
    if sub: r["subsystem"] = {"value": sub}
    if bios: r["decoded"]["bit"]["B"]["fields"]["bios_version_string"] = bios
    return r

def text(path, mode="r"):
    with open(path, mode) as stream:
        return stream.read()

def manifest_info(rows):
    """{sha256: info} from manifest rows given as dicts (through the real loader)."""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "m.tsv")
        keys = sorted({k for r in rows for k in r})
        with open(p, "w", newline="") as f:
            w = csv.DictWriter(f, keys, delimiter="\t"); w.writeheader(); w.writerows(rows)
        info, refused, _ = ps.load_study_manifests([p])
    assert not refused
    return info

class Manifest(unittest.TestCase):
    def test_columns_and_precedence(self):
        a, b = h("a"), h("b")
        with tempfile.TemporaryDirectory() as d:
            m1, m2 = os.path.join(d, "1.tsv"), os.path.join(d, "2.tsv")
            with open(m1, "w") as f:
                f.write("sha256\torigin\tstratum\tlisted_manufacturer\tlisted_model\n")
                f.write(f"{a}\toem-system-firmware\t\t\t\n{a}\tupdate-package\tretail\tVendorOne\tModel 1\n-\t\t\t\t\n")
            with open(m2, "w") as f:
                f.write(f"sha256\torigin\tstratum\tvendor\tmodel\n{a}\t\textreme-oc\tVendorTwo\tModel 2\n{b.upper()}\t\t\t\t\n")
            info, refused, ignored = ps.load_study_manifests([m1, m2])
        self.assertEqual((refused, ignored), ([], 1))
        self.assertEqual(info[a]["origin"], "update-package")         # best-ranked origin of the rows
        self.assertEqual(info[a]["stratum"], "extreme-oc")            # any row
        self.assertEqual((info[a]["vendor"], info[a]["model"]), ("VendorOne", "Model 1"))   # first non-empty, in --manifest order
        self.assertEqual(info[a]["vendors"], {"VendorOne", "VendorTwo"})
        self.assertEqual((info[b]["origin"], info[b]["stratum"]), ("unspecified", "retail"))

    def test_refusals(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.tsv")
            with open(p, "w") as f: f.write("path\tsize\nx.rom\t1\n")
            self.assertEqual(ps.load_study_manifests([p])[1], [(p, "no header with a sha256 column")])
            with open(p, "w") as f: f.write(f"sha256\torigin\n{h('a')}\tforum-post\n")
            with self.assertRaises(SystemExit): ps.load_study_manifests([p])
            with open(p, "w") as f: f.write(f"sha256\tstratum\n{h('a')}\tln2\n")
            with self.assertRaises(SystemExit): ps.load_study_manifests([p])

class Rules(unittest.TestCase):
    def test_dedup_preference(self):
        R = [rec("maxwell", "oem", legacy="L"), rec("maxwell", "board-z", legacy="L"), rec("maxwell", "board-y", legacy="L"),
             rec("maxwell", "update", legacy="L"), rec("maxwell", "x1", legacy="M"), rec("maxwell", "x2", legacy="M"),
             rec("maxwell", "unspec", legacy="N"), rec("maxwell", "oem-n", legacy="N")]
        info = manifest_info([{"sha256": h("oem"), "origin": "oem-system-firmware"}, {"sha256": h("board-z"), "origin": "board-image"},
                              {"sha256": h("board-y"), "origin": "board-image"}, {"sha256": h("update"), "origin": "update-package"},
                              {"sha256": h("oem-n"), "origin": "oem-system-firmware"}])
        C = ps.Corpus(R, info)
        got = {r["images"][0]["sha256"]: r["sha256"] for r in C.reps()}
        self.assertEqual(got[h("legacy:L")], min(h("board-z"), h("board-y")))   # board image first; tie: lowest SHA-256
        self.assertEqual(got[h("legacy:M")], min(h("x1"), h("x2")))             # no origin given: lowest SHA-256
        self.assertEqual(got[h("legacy:N")], h("oem-n"))                        # a given origin ranks before unspecified
        C2 = ps.Corpus(R, {k: v for k, v in info.items() if k != h("board-z") and k != h("board-y")})
        self.assertEqual({r["images"][0]["sha256"]: r["sha256"] for r in C2.reps()}[h("legacy:L")], h("update"))

    def test_exclusions(self):
        efi = rec("maxwell", "efi", code_type=3)
        pas_old = rec("maxwell", "relabelled", device="10de:1c82", generation="Pascal", family="GP107", pci_name="GeForce GTX 1050 Ti", label="GP107")
        kep_g92 = rec("maxwell", "g92", device="10de:1004", generation="Kepler", family="GK110")
        kep_g92["decoded"]["pstate"]["version"] = 0x35
        newer = rec("maxwell", "newer-table", generation="Fermi")                # a newer table than the generation's: not relabelled
        ok = [rec("pascal", "pascal"), rec("kepler", "kepler"), rec("maxwell", "maxwell")]
        C = ps.Corpus([efi, pas_old, kep_g92, newer] + ok)
        self.assertEqual([C.relabelled(r) for r in (pas_old, kep_g92, newer, *ok)], [True, True, False, False, False, False])
        self.assertEqual(C.pclass(pas_old), "relabelled")
        self.assertEqual({r["sha256"] for r in C.reps()}, {h("newer-table"), h("pascal"), h("kepler"), h("maxwell")})
        ext = rec("maxwell", "ln2")
        C = ps.Corpus([ext] + ok, manifest_info([{"sha256": h("ln2"), "stratum": "extreme-oc"}]))
        self.assertIn(h("ln2"), {r["sha256"] for r in C.reps()})
        self.assertNotIn(h("ln2"), {r["sha256"] for r in C.reps(keep_extreme=False)})

    def test_mobile_classifier(self):
        cases = [  # (pci name, label, listed model) -> class
            (("GeForce GTX 1080", "GP104", ""), "GeForce desktop"),
            (("GeForce GTX 680M", "GK104M", ""), "GeForce mobile"),           # label suffix
            (("GeForce 940MX", "GM108", ""), "GeForce mobile"),               # model number with MX
            (("GeForce GTX 675MX", "GK104", ""), "GeForce mobile"),
            (("GeForce MX150", "GP108", ""), "GeForce mobile"),               # MX series
            (("GeForce GT 650M Mac Edition", "GK107", ""), "GeForce mobile"),
            (("GeForce GTX 1050 Ti Max-Q", "GP107", ""), "GeForce mobile"),
            (("NB1Q", "GK107", ""), "GeForce mobile"),                        # notebook board code
            (("Quadro P620", "GP107GL", "Quadro P620 Mobile"), "Quadro mobile"),   # listed model
            (("Quadro P620", "GP107GL", ""), "Quadro desktop"),
            (("Quadro M2000M", "GM107GLM", ""), "Quadro mobile"),
            (("Tesla P4", "GP104GL", ""), "datacenter"), (("GRID K2", "GK104GL", ""), "datacenter"),
            (("P106-090", "GP106", ""), "mining")]
        R = [rec("pascal", f"c{i}", pci_name=n, label=l) for i, ((n, l, _), _) in enumerate(cases)]
        C = ps.Corpus(R, manifest_info([{"sha256": h(f"c{i}"), "model": m} for i, ((_, _, m), _) in enumerate(cases)]))
        by = {r["sha256"]: r for r in C.R}
        self.assertEqual([C.pclass(by[h(f"c{i}")]) for i in range(len(cases))], [c for _, c in cases])

    def test_hal_unit_rule(self):
        p2 = rec("pascal", "hal2"); C = ps.Corpus([p2])
        tb = p2["decoded"]["virtual_pstate"]["header"]["indices"]["turbo_boost"]
        raw = p2["decoded"]["virtual_pstate"]["entries"][tb]["clock_mhz"][0]
        row = ps.op_row(C, p2)
        self.assertEqual((row["boost"], row["boost_domain"]), (raw / 2, "GPC2CLK"))      # HAL 2: GPC2CLK, halved
        p3 = rec("pascal", "hal3", generation="Volta"); p3["decoded"]["clock_domains"]["header"]["clocks_hal"] = 3
        row = ps.op_row(C, p3)
        self.assertEqual((row["boost"], row["boost_domain"]), (raw, "GPCCLK"))           # HAL 3: GPCCLK, as it is
        p0 = rec("pascal", "hal0"); p0["decoded"]["clock_domains"]["header"]["clocks_hal"] = 0
        self.assertEqual(ps.op_row(C, p0)["boost"], raw / 2)
        px = rec("pascal", "nohal"); px["decoded"]["clock_domains"] = {"status": "absent"}
        row = ps.op_row(C, px)
        self.assertNotIn("boost", row); self.assertEqual(row["boost_domain"], "clocksHAL unknown")
        m = rec("maxwell", "vp10"); v = m["decoded"]["virtual_pstate"]
        i = v["header"]["byte16_vpstate_0x400_selector"]
        self.assertEqual(ps.op_row(C, m)["boost"], v["entries"][i]["clock_raw"] / 2)     # 0x10: row of header byte 16

    def test_position_fields_are_not_changes(self):
        a = {"x": 1, "rel": 5, "table_ptr": 9, "area_rel": 3, "area_file": 0x1000, "jffs_at_area_file": True, "evidence": ["e"]}
        b = dict(a, rel=6, table_ptr=10, area_rel=4, area_file=0x2000, evidence=["f"])
        self.assertTrue(ps.same(a, b))
        self.assertFalse(ps.same(a, dict(a, jffs_at_area_file=False)))       # a flag named *_file is a value
        self.assertFalse(ps.same(a, dict(a, x=2)))

class Identity(unittest.TestCase):
    def test_structural_identity_conflicts_are_excluded_unless_opted_in(self):
        r = rec("pascal", "structural-conflict", generation="Pascal", family="GP107")
        r["file_kind"] = "image-at-0"
        r["images"][0].update(rel=0, length=0xf000, code_type=0, complete=True)
        r["bit"]["checksum_valid"] = True
        p = next(t for t in r["bit"]["tokens"] if t["id"] == "P")
        p.update(version=2, size=0x30)
        r["decoded"]["pstate"].update(version=0x40, status="decoded")
        r["observed"]["P"]["tables"]["0x00"].update(version=0x40)
        default = ps.Corpus([r])
        opted_in = ps.Corpus([r], include_identity_conflicts=True)
        self.assertTrue(default.relabelled(r))
        self.assertFalse(default.reps())
        self.assertFalse(opted_in.relabelled(r))
        self.assertEqual(len(opted_in.reps()), 1)

    def corpus(self):
        def v(name, bios, sub="1462:3170", vendor="VendorA", tgp=None, **kw):
            r = rec("maxwell", name, sub=sub, bios=bios, **kw)
            if tgp is not None:
                pp = r["decoded"]["power_policy"]; pp["entries"][pp["header"]["tgp_index"]]["rated"] = tgp
            return r, {"sha256": r["sha256"], "vendor": vendor}
        items = [v("a1", "82.07.10.00.01"), v("a2", "82.07.0A.00.02", tgp=50000), v("a3", "82.07.10.00.01"),   # a3: same version as a1
                 v("a4", "82.07.10.00.02"),                                                                   # only moved: no change
                 v("b1", "82.07.10.00.01", vendor="VendorB"), v("b2", "82.07.32.00.01", vendor="VendorB"),
                 v("p1", "82.07.10.00.01", sub="1462:0000"), v("p2", "82.07.32.00.01", sub="1462:0000"),        # placeholder subsystem
                 v("x1", "82.07.10.00.01", sub="1043:0001"), v("x2", "82.07.32.00.01", sub="1043:0001", tgp=900000)]
        R = [r for r, _ in items]
        R[3]["decoded"]["power_policy"]["rel"] = 0x1234                         # a table that moved keeps its content
        info = manifest_info([m for _, m in items] + [{"sha256": h("x1"), "stratum": "extreme-oc"}])
        return ps.Corpus(R, info)

    def test_pairs(self):
        C = self.corpus()
        R = C.reps(keep_extreme=False)
        grp = ps.identities(C, R)
        self.assertEqual(sorted(grp), [("10de:1380", "1043:0001", "VendorA"), ("10de:1380", "1462:3170", "VendorA"), ("10de:1380", "1462:3170", "VendorB")])
        pairs, reduced = ps.pairs_of(C, grp)
        self.assertEqual([(k[1], v, a["sha256"], b["sha256"]) for k, v, a, b in reduced], [("1462:3170", "82.07.10.00.01", min(h("a1"), h("a3")), max(h("a1"), h("a3")))])
        got = {(x["key"][2], x["a"], x["b"]): x for x in pairs}
        self.assertEqual(sorted(got), [("VendorA", "82.07.0A.00.02", "82.07.10.00.01"), ("VendorA", "82.07.10.00.01", "82.07.10.00.02"),
                                       ("VendorB", "82.07.10.00.01", "82.07.32.00.01")])     # numeric version order; vendors never paired
        first = got[("VendorA", "82.07.0A.00.02", "82.07.10.00.01")]
        self.assertEqual(first["changed"], ["power_policy"]); self.assertTrue(first["tgp_changed"]); self.assertFalse(first["same_branch"])
        moved = got[("VendorA", "82.07.10.00.01", "82.07.10.00.02")]
        self.assertEqual(moved["changed"], []); self.assertTrue(moved["same_branch"])
        nv = ps.pairs_of(C, ps.identities(C, R, with_vendor=False))[0]
        self.assertEqual([(x["a"], x["b"]) for x in nv], [("82.07.0A.00.02", "82.07.10.00.01"), ("82.07.10.00.01", "82.07.10.00.02"),
                                                         ("82.07.10.00.02", "82.07.32.00.01")])   # without the vendor, a and b are one identity

class Commands(unittest.TestCase):
    def test_tables_of_each_study(self):
        R = [rec("maxwell", "m1", sub="1462:3170", bios="82.07.10.00.01"), rec("maxwell", "m2", sub="1462:3170", bios="82.07.32.00.01"),
             rec("maxwell", "m-copy", legacy="m1", sub="1462:3170", bios="82.07.10.00.01"),
             rec("pascal", "p1"), rec("kepler", "k1"), rec("full", "f1"), rec("maxwell", "efi", code_type=3),
             rec("maxwell", "relabelled", device="10de:1c82", generation="Pascal", family="GP107"), rec("kepler", "ln2", sub="10de:0001")]
        pp = R[1]["decoded"]["power_policy"]; pp["entries"][pp["header"]["tgp_index"]]["rated"] = 50000
        with tempfile.TemporaryDirectory() as d:
            inv, man, out = os.path.join(d, "inv.json"), os.path.join(d, "m.tsv"), os.path.join(d, "out")
            with open(inv, "w") as f: json.dump({"schema": "vbios-lab/inventory/2", "tool": "synthetic", "records": R}, f)
            with open(man, "w") as f:
                f.write("sha256\torigin\tstratum\tvendor\tmodel\n")
                f.write(f"{h('m-copy')}\toem-system-firmware\t\tVendorA\t\n{h('m1')}\tboard-image\t\tVendorA\t\n{h('m2')}\tboard-image\t\tVendorA\t\n")
                f.write(f"{h('ln2')}\tboard-image\textreme-oc\tVendorC\t\n")
            done = subprocess.run([sys.executable, "-m", "vbioslab", "population", inv, "--manifest", man, "--out", out],
                                  cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            read = lambda p: list(csv.reader(text(os.path.join(out, p)).splitlines(), delimiter="\t"))
            method = {(r[0], r[1]): r[2] for r in read("method.tsv")[1:]}
            self.assertEqual(method[("distinct NVIDIA files", "")], "9")
            self.assertEqual((method[("files without an x86 first image", "")], method[("relabelled files", "")]), ("1", "1"))
            self.assertEqual(method[("legacy images used (one file each)", "")], "6")
            self.assertEqual((method[("studies 1 to 4: legacy images", "Maxwell1")], method[("studies 1 to 4: extreme-oc stratum", "Kepler")]), ("3", "1"))
            tv = {tuple(r[:3]): r[3:] for r in read("study1/table_versions.tsv")}
            hdr = read("study1/table_versions.tsv")[0][3:]
            self.assertEqual(dict(zip(hdr, tv[("pstate", "0x40", "decoded")])), {"Fermi": "0", "Kepler": "2", "Maxwell1": "3", "Maxwell2": "0", "Pascal": "0", "Volta": "0"})
            self.assertEqual(tv[("pstate", "0x50", "decoded")][hdr.index("Pascal")], "1")
            op = {(r[0], r[1]): r for r in read("study2/operating_points.tsv")[1:]}
            self.assertEqual(op[("Maxwell1", "GeForce desktop")][2:5], ["3", "1000", "3"])      # extreme-oc Kepler left out
            self.assertEqual(op[("Pascal", "GeForce desktop")][3], "1550")                    # GPC2CLK halved
            self.assertEqual(op[("Kepler", "GeForce desktop")][2], "1")
            topo = {r[0]: r[1:] for r in read("study3/topology.tsv")}
            self.assertEqual(topo["generation"], ["images", "INA3221", "other device only", "no class-1 entry", "not decoded or absent"])
            self.assertEqual(topo["Pascal"], ["1", "1", "0", "0", "0"])
            self.assertEqual(topo["Maxwell1"][0], "3"); self.assertEqual(topo["Maxwell1"][4], "1")   # the --full image has no Power Sensors
            sc = {r[0]: r[1:] for r in read("study4/section_changes.tsv")}
            i = sc["section"].index("Maxwell1_changed"); n = sc["section"].index("Maxwell1_pairs")
            self.assertEqual((sc["power_policy"][i], sc["power_policy"][n], sc["pstate"][i]), ("1", "1", "0"))
            pairs = read("study4/pairs.tsv")
            self.assertEqual([r[3:6] for r in pairs[1:]], [["VendorA", "82.07.10.00.01", "82.07.32.00.01"]])
            ri = {(r[0], r[1]): r[2:] for r in read("study5/ri_present.tsv")[1:]}                 # unit: files
            self.assertEqual(ri[("Maxwell1", "GeForce desktop")], ["1", "4"])          # m1, m2, m-copy, f1 (only f1 has an RI record)
            self.assertEqual(ri[("all", "origin oem-system-firmware")], ["0", "1"])
            sizes = read("study5/declared_size.tsv")
            self.assertEqual(sizes[0][3:], ["0x400"]); self.assertEqual(sizes[1][:4], ["Maxwell1", "GeForce desktop", "unspecified", "1"])
            wv = {r[0]: r[1] for r in read("study5/wrapper_variants.tsv")[1:]}
            self.assertEqual((wv["legacy images in more than one file"], wv["files of these legacy images"]), ("1", "2"))
            for k in "12345":
                self.assertTrue(os.path.exists(os.path.join(out, f"study{k}", "tables.md")))
            self.assertIn(h("legacy:m1")[:12], text(os.path.join(out, "study2", "per_image.tsv")))   # images named by the legacy image
            # nothing that identifies a file or a person: paths, names, mtimes, file hashes, hashes of later images
            secrets = [MARKER, "SECRET_USER", "private-vbios-folder", ".rom", str(MTIME), "area_rel", "area_file", "isbn_rel", "jffs", "aligned"]
            inf = next(r for r in R if r["decoded"]["inforom"].get("status") == "located")["decoded"]["inforom"]
            secrets += ["0x%x" % inf["area_rel"], "0x%x" % inf["area_file"], "0x%x" % inf["isbn_rel"]]   # no InfoROM location
            for r in R:
                secrets += [r["sha256"], r["sha256"][:12]] + [i["sha256"][:12] for i in r["images"][1:]]
            self.assertTrue(any(len(r["images"]) > 1 for r in R))
            texts = {"stdout": done.stdout, "stderr": done.stderr}
            for root, _, files in os.walk(out):
                for name in files:
                    texts[name] = text(os.path.join(root, name), "rb").decode("latin-1")
            self.assertGreater(len(texts), 20)
            for where, body in texts.items():
                for secret in secrets:
                    self.assertNotIn(secret, body, f"{secret} in {where}")
            self.assertIn("| Maxwell1 | GeForce desktop | 3 |", text(os.path.join(out, "study2", "tables.md")))

    def test_usage_and_old_form(self):
        done = subprocess.run([sys.executable, "-m", "vbioslab", "population", "x.json", "--out", "o", "--study", "6"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)

if __name__ == "__main__":
    unittest.main()
