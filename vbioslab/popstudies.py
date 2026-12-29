#!/usr/bin/env python3
"""The five population studies of nvdriver issues #1530 to #1534, from an inventory and study manifests.

    vbios-lab population INVENTORY.json --out DIR [--manifest TSV ...] [--study 1|2|3|4|5|all] [--include-identity-conflicts] [--no-figure]

(`vbios-lab population INVENTORY.json OUTDIR`, without --out, is the per-image population command.)

  study 1  #1530  table architecture: BIT tokens, 'P' sizes, table versions and statuses, sizes within a version
  study 2  #1531  operating points and power limits by generation and product class
  study 3  #1532  external power monitors in Power Sensors tables
  study 4  #1533  which decoded sections change between BIOS versions of one board identity
  study 5  #1534  InfoROM RI record presence and declared size, firmware containers (unit: distinct files)

Output: DIR/method.md and method.tsv (sample and exclusions), DIR/studyN/ with Markdown tables (tables.md),
TSV files and the figure of studies 1 to 4 (needs matplotlib). Output is sorted and does not depend on the order of
the inventory. Outputs name an image only by the first 12 hex digits of its legacy image's SHA-256; they hold no
path, file name, modification time, file SHA-256, hash of a later image or InfoROM location.

Study manifest: a TSV file with a header row and a `sha256` column (SHA-256 of the whole file, 64 hex digits).
Every other column is optional:
  origin   board-image | update-package | oem-system-firmware   (empty or absent: unspecified)
  stratum  retail | extreme-oc                                   (empty or absent: retail)
  vendor   listed board vendor   (the column `listed_manufacturer` is read when `vendor` is absent)
  model    listed model text     (the column `listed_model` is read when `model` is absent)
Several rows can name one file, in one or several manifests. origin: the best-ranked origin of its rows;
stratum: extreme-oc when any row says so; vendor, model: the first non-empty value in the order of --manifest
and of the rows. Other columns are ignored. An unknown origin or stratum value is an error.

Rules (the method section of #1530):
  - Legacy image: the first image of the chain when its code type is 0 (x86), identified by its SHA-256. Files
    without one are left out.
  - Relabelled files are left out: the P-state table version is that of an older generation than the
    generation of the device id (inventory.EXPECTED_PSTATE; e.g. a Pascal id with a 0x40 table).
  - One file per legacy image: origin board-image, then update-package, then oem-system-firmware, then
    unspecified; in a tie the lowest file SHA-256.
  - Product class from the catalogue name and label and the listed model (see `mobile` and `pclass`).
  - Studies 2 to 5 leave out the extreme-oc stratum; study 1 includes it. Studies 1 to 4 count legacy images (one
    file each); study 5 counts distinct files.
  - Boost unit: Virtual P-state 2.x clocks are in the domain-0 clock of the Clocks table's clocksHAL (perf.HAL):
    GPC2CLK values (HAL 0 to 2) are halved, GPCCLK values (HAL 3 and above) are used as they are.
  - Board identity (study 4): PCI device, version-aware subsystem and listed vendor; subsystems xxxx:0000 and
    0000:xxxx are placeholders and left out.
"""
import collections, csv, json, os, re, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpuslib import _records, unique
from inventory import EXPECTED_PSTATE
from perf import HAL
import identity

ORIGINS = ("board-image", "update-package", "oem-system-firmware")
ORANK = {o: i for i, o in enumerate(ORIGINS + ("unspecified",))}
STRATA = ("retail", "extreme-oc")
GORD = ["Curie", "Tesla", "Fermi", "Kepler", "Maxwell1", "Maxwell2", "Pascal", "Volta", "Turing", "unknown"]
STUDY_GENS = ("Fermi", "Kepler", "Maxwell1", "Maxwell2", "Pascal", "Volta")
CLASSES = ["GeForce desktop", "GeForce mobile", "Quadro desktop", "Quadro mobile", "datacenter", "mining"]
CLASS_LABEL = {"datacenter": "Datacenter", "mining": "Mining"}
STRUCTS = ["pstate", "virtual_pstate", "clock_domains", "voltage_map", "voltage", "voltage_device", "voltage_rail", "thermal",
           "power_policy", "power_sensors", "perf_test_spec", "factory_oc", "boost", "cstep", "display"]

def gkey(g):
    return GORD.index(g) if g in GORD else len(GORD)

# ---------------------------------------------------------------- study manifests

def load_study_manifests(paths):
    """({sha256: {origin, stratum, vendor, model, vendors}}, refused [(path, reason)], rows ignored)."""
    info, refused, ignored = {}, [], 0
    for number, m in enumerate(paths, 1):
        try:
            with open(m, newline="") as stream:
                rows = list(csv.DictReader(stream, delimiter="\t"))
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            refused.append((m, type(error).__name__)); continue
        if not rows or "sha256" not in rows[0]:
            refused.append((m, "no header with a sha256 column")); continue
        has = set(rows[0])
        vcol = "vendor" if "vendor" in has else "listed_manufacturer"
        mcol = "model" if "model" in has else "listed_model"
        for line, row in enumerate(rows, 2):
            sha = (row.get("sha256") or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                ignored += 1; continue
            o, s = (row.get("origin") or "").strip(), (row.get("stratum") or "").strip()
            if o and o not in ORIGINS:
                raise SystemExit(f"manifest {number} row {line}: origin {o!r} is not one of {', '.join(ORIGINS)}")
            if s and s not in STRATA:
                raise SystemExit(f"manifest {number} row {line}: stratum {s!r} is not one of {', '.join(STRATA)}")
            e = info.setdefault(sha, {"origins": set(), "stratum": "retail", "vendor": "", "model": "", "vendors": set()})
            if o: e["origins"].add(o)
            if s == "extreme-oc": e["stratum"] = "extreme-oc"
            v, md = (row.get(vcol) or "").strip(), (row.get(mcol) or "").strip()
            if v:
                e["vendors"].add(v); e["vendor"] = e["vendor"] or v
            if md: e["model"] = e["model"] or md
    for e in info.values():
        e["origin"] = min(e.pop("origins"), key=ORANK.get, default="unspecified")
    return info, refused, ignored

# ---------------------------------------------------------------- the corpus and its rules

class Corpus:
    def __init__(self, records, manifest=None, include_identity_conflicts=False):
        self.R = unique(records)                      # NVIDIA records, one per file SHA-256, in SHA-256 order
        self.M = manifest or {}
        self.include_identity_conflicts = include_identity_conflicts

    # record fields
    @staticmethod
    def inf(r): return r.get("inferred") or {}
    def gen(self, r): return self.inf(r).get("generation") or "unknown"
    def chip(self, r): return self.inf(r).get("family") or "unknown"
    def name(self, r): return self.inf(r).get("pci_ids_name") or ""
    def label(self, r): return self.inf(r).get("pci_ids_label") or ""
    @staticmethod
    def sub(r): return (r.get("subsystem") or {}).get("value") or r.get("subsystem_at_0x54")
    @staticmethod
    def ver(r):
        try: return r["decoded"]["bit"]["B"]["fields"]["bios_version_string"]
        except (KeyError, TypeError): return None
    @staticmethod
    def image_id(r):
        """How outputs name an image: the first 12 hex digits of the legacy image's SHA-256 (product-level). Never the
        file's SHA-256, the hashes of later images, a path or a file name: those can identify one board or one person."""
        return Corpus.legacy(r)[:12]
    @staticmethod
    def legacy(r):
        im = r.get("images") or []
        return im[0]["sha256"] if im and im[0].get("code_type") == 0 else None

    # manifest fields
    def _m(self, r): return self.M.get(r["sha256"], {})
    def origin(self, r): return self._m(r).get("origin", "unspecified")
    def extreme(self, r): return self._m(r).get("stratum") == "extreme-oc"
    def vendor(self, r): return self._m(r).get("vendor", "")
    def model(self, r): return self._m(r).get("model", "")
    def nvendors(self, r): return len(self._m(r).get("vendors", ()))

    # exclusions
    def relabelled(self, r):
        """The P-state table version belongs to an older generation than the device id's generation."""
        if identity.conflict(r):
            return not self.include_identity_conflicts
        want = EXPECTED_PSTATE.get(self.gen(r))
        got = ((r.get("decoded") or {}).get("pstate") or {}).get("version")
        return bool(want) and isinstance(got, int) and got < want

    # product class
    def mobile(self, r):
        """Catalogue (pci.ids) chip label with a mobile suffix (GK107M, GM204GLM, GP104BM); a catalogue name that is a
        notebook board code (NB1Q); "Mobile", "Max-Q" or "Mac Edition" in the catalogue name or listed model; a model
        number with an M or MX suffix; the GeForce MX series."""
        if self.label(r).endswith("M"): return True
        if re.fullmatch(r"NB\d[A-Z]?", self.name(r)): return True
        t = (self.name(r) + " " + self.model(r)).upper()
        return (any(k in t for k in ("MOBILE", "MAX-Q", "MAC EDITION")) or bool(re.search(r"\b\d{3,4}MX?\b", t))
                or "GEFORCE MX" in t)
    def pclass(self, r):
        if self.relabelled(r): return "relabelled"
        up = (self.name(r) + " " + self.label(r)).upper()
        if "TESLA" in up or "GRID" in up or self.chip(r) in ("GP100", "GK180", "GK210"): return "datacenter"
        if re.search(r"\bP10[246]-", up) or "CMP " in up: return "mining"
        mob = self.mobile(r)
        if "QUADRO" in up or "NVS" in up or self.label(r).endswith(("GL", "GLM")):
            return "Quadro mobile" if mob else "Quadro desktop"
        return "GeForce mobile" if mob else "GeForce desktop"

    def reps(self, keep_extreme=True):
        """One record per legacy image, relabelled files and files without a legacy image left out. Preference by
        origin (board-image, update-package, oem-system-firmware, unspecified), then the lowest file SHA-256."""
        best = {}
        for r in self.R:
            L = self.legacy(r)
            if not L or self.relabelled(r): continue
            k = (ORANK[self.origin(r)], r["sha256"])
            if L not in best or k < best[L][0]: best[L] = (k, r)
        out = sorted((v[1] for v in best.values()), key=lambda r: r["sha256"])
        return out if keep_extreme else [r for r in out if not self.extreme(r)]

# ---------------------------------------------------------------- output helpers

def tsv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(header); w.writerows(rows)

def md(header, rows):
    out = ["| " + " | ".join(map(str, header)) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(out) + "\n"

def hx(v): return "0x%02x" % v if isinstance(v, int) else "-"

def q(v, fmt="{:g}"):
    """median (min–max) of the values that are not None; '-' when there are none."""
    v = sorted(x for x in v if x is not None)
    if not v: return "-"
    return fmt.format(statistics.median(v)) + (" (" + fmt.format(v[0]) + "–" + fmt.format(v[-1]) + ")" if v[0] != v[-1] else "")

def pct(n, d): return f"{n} ({round(100 * n / d)} %)" if n and d else str(n)

class Doc:
    def __init__(self, title): self.parts = [f"# {title}\n"]
    def h(self, text): self.parts.append(f"\n## {text}\n")
    def p(self, text): self.parts.append(text + "\n")
    def t(self, header, rows): self.parts.append(md(header, rows))
    def write(self, path):
        with open(path, "w") as f: f.write("\n".join(self.parts))

# chart style (light mode)
SURF = "#fcfcfb"; INK = "#0b0b0b"; INK2 = "#52514e"; GRID = "#e1e0d9"; AXIS = "#c3c2b7"
CAT = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
SEQ = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95",
       "#104281", "#0d366b"]

def style(ax, fig):
    fig.patch.set_facecolor(SURF); ax.set_facecolor(SURF)
    for s in ("top", "right"): ax.spines[s].set_visible(False)
    for s in ("left", "bottom"): ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=9); ax.xaxis.label.set_color(INK2); ax.yaxis.label.set_color(INK2); ax.title.set_color(INK)

def heatmap(rows_labels, M, labels, title, path, cell_text, figsize):
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt, numpy as np
    from matplotlib.colors import ListedColormap, BoundaryNorm
    fig, ax = plt.subplots(figsize=figsize, dpi=150); style(ax, fig)
    cmap = ListedColormap(["#f4f3ef"] + SEQ[1::2]); norm = BoundaryNorm([0, 1e-9, 0.2, 0.4, 0.6, 0.8, 0.95, 1.0001], cmap.N)
    ax.imshow(np.array(M), aspect="auto", cmap=cmap, norm=norm)
    for i in range(len(rows_labels)):
        for j in range(len(labels)):
            t = cell_text(i, j)
            if t is not None:
                ax.text(j, i, t[0], ha="center", va="center", fontsize=t[1], color="#ffffff" if M[i][j] > 0.6 else INK)
    ax.set_xticks(range(len(labels))); ax.set_xticklabels(labels); ax.xaxis.tick_top()
    ax.set_yticks(range(len(rows_labels))); ax.set_yticklabels(rows_labels, fontsize=8)
    for s_ in ax.spines.values(): s_.set_visible(False)
    ax.set_title(title, fontsize=9, loc="left", pad=34)
    fig.tight_layout(); fig.savefig(path, facecolor=SURF); plt.close(fig)

# ---------------------------------------------------------------- method (common): sample and exclusions

def method(C, out):
    R = C.R
    rel = [r for r in R if C.relabelled(r)]
    nol = [r for r in R if not C.legacy(r) and not C.relabelled(r)]
    rp = C.reps(); st = [r for r in rp if C.gen(r) in STUDY_GENS]
    rows = [("distinct NVIDIA files", "", len(R)),
            ("legacy images (x86 first image), all files", "", len({C.legacy(r) for r in R if C.legacy(r)})),
            ("files without an x86 first image", "", len(nol)),
            ("relabelled files", "", len(rel)),
            ("identity conflict files", "included explicitly" if C.include_identity_conflicts else "excluded by default",
             sum(bool(identity.conflict(r)) for r in R)),
            ("legacy images used (one file each)", "", len(rp))]
    rows += [("legacy images used, origin", o, n) for o, n in sorted(collections.Counter(C.origin(r) for r in rp).items(), key=lambda kv: ORANK[kv[0]])]
    rows += [("studies 1 to 4: legacy images", g, n) for g, n in sorted(collections.Counter(C.gen(r) for r in st).items(), key=lambda kv: gkey(kv[0]))]
    rows += [("studies 1 to 4: extreme-oc stratum", g, n) for g, n in sorted(collections.Counter(C.gen(r) for r in st if C.extreme(r)).items(), key=lambda kv: gkey(kv[0]))]
    tsv(f"{out}/method.tsv", ["count", "key", "n"], rows)
    by_sha = collections.defaultdict(set)
    for r in R:
        if C.legacy(r) and not C.relabelled(r): by_sha[C.legacy(r)].add(r["sha256"])
    files = {r["sha256"]: r for r in R}
    ties = 0
    for L, s in by_sha.items():
        rk = [ORANK[C.origin(files[h])] for h in s]
        ties += rk.count(min(rk)) > 1
    D = Doc("Sample and exclusions (common method, #1530)")
    D.t(["Count", "Key", "n"], [(a, b or "", c) for a, b, c in rows])
    D.p(f"\nLegacy images whose best origin is held by more than one file (lowest SHA-256 used): {ties}.")
    D.h("Files without an x86 first image (left out)")
    c = collections.Counter(("0x%02x" % r["images"][0]["code_type"] if r.get("images") else "no image", C.gen(r), C.chip(r), r.get("device")) for r in nol)
    D.t(["First code type", "Generation", "Chip", "Device", "Files"], [k + (n,) for k, n in sorted(c.items(), key=lambda kv: (kv[0][0], -kv[1], kv[0]))])
    D.h("Relabelled files (left out)")
    c = collections.Counter((r.get("device"), C.gen(r), hx(r["decoded"]["pstate"].get("version")), hx(EXPECTED_PSTATE.get(C.gen(r))),
                             (C.ver(r) or "?").split(".")[0] + ".xx") for r in rel)
    D.t(["Device", "Generation", "P-state version", "Generation's version", "BIOS version", "Files"], [k + (n,) for k, n in sorted(c.items())])
    D.h("Identity-conflict files")
    D.p(f"{sum(bool(identity.conflict(r)) for r in R)} files are "
        + ("included by --include-identity-conflicts." if C.include_identity_conflicts else
           "excluded by default; pass --include-identity-conflicts to include them."))
    D.h("Files and legacy images by generation (relabelled files left out)")
    t = collections.defaultdict(lambda: [0, set(), 0])
    for r in R:
        if C.relabelled(r): continue
        k = C.gen(r); t[k][0] += 1
        if C.legacy(r): t[k][1].add(C.legacy(r))
        else: t[k][2] += 1
    D.t(["Generation", "Files", "Legacy images", "No x86 first image"], [(g, t[g][0], len(t[g][1]), t[g][2]) for g in sorted(t, key=gkey)])
    D.h("Product class (studies 1 to 4, extreme-oc included)")
    c = collections.Counter((C.gen(r), C.pclass(r)) for r in st)
    D.t(["Generation", "Class", "Legacy images"], [(g, k, n) for (g, k), n in sorted(c.items(), key=lambda kv: (gkey(kv[0][0]), CLASSES.index(kv[0][1])))])
    D.write(f"{out}/method.md")

# ---------------------------------------------------------------- study 1 (#1530): table architecture

def study1(C, out, figure=True):
    R = [r for r in C.reps() if C.gen(r) in STUDY_GENS]; G = list(STUDY_GENS)
    N = collections.Counter(C.gen(r) for r in R)
    D = Doc("Study 1 (#1530): table architecture and version diversity")
    D.p(f"Legacy images: {', '.join(f'{g} {N[g]}' for g in G)} (total {len(R)}); extreme-oc stratum included "
        f"({', '.join(f'{g} {n}' for g, n in sorted(collections.Counter(C.gen(r) for r in R if C.extreme(r)).items(), key=lambda kv: gkey(kv[0])))}).")
    bh = collections.Counter((C.gen(r), (r.get("bit") or {}).get("header_size"), (r.get("bit") or {}).get("token_size"), (r.get("bit") or {}).get("count")) for r in R)
    rows = [k + (n,) for k, n in sorted(bh.items(), key=lambda kv: (G.index(kv[0][0]), str(kv[0])))]
    tsv(f"{out}/bit_header.tsv", ["generation", "header_size", "token_size", "token_count", "images"], rows)
    D.h("BIT header"); D.t(["Generation", "Header size", "Token entry size", "Tokens", "Images"], rows)
    tok = collections.defaultdict(collections.Counter)
    for r in R:
        for t in (r.get("bit") or {}).get("tokens", []): tok[(t["id"], t["version"])][C.gen(r)] += 1
    rows = [(i, v) + tuple(tok[(i, v)][g] for g in G) for i, v in sorted(tok)]
    tsv(f"{out}/bit_tokens.tsv", ["token", "version"] + G, rows)
    ids = collections.Counter(i for i, _ in tok)
    D.h("BIT tokens with more than one version"); D.t(["Token", "Version"] + G, [x for x in rows if ids[x[0]] > 1])
    ps = collections.Counter((C.gen(r), (r["observed"].get("P") or {}).get("version"), (r["observed"].get("P") or {}).get("size")) for r in R)
    rows = [k + (n,) for k, n in sorted(ps.items(), key=lambda kv: (G.index(kv[0][0]), str(kv[0])))]
    tsv(f"{out}/bit_p.tsv", ["generation", "p_version", "p_size", "images"], rows)
    D.h("BIT 'P' version and data size"); D.t(["Generation", "Version", "Size", "Images"], rows)
    pend = collections.Counter()
    for r in R:
        toks = (r.get("bit") or {}).get("tokens", [])
        p = next((t for t in toks if t["id"] == "P"), None)
        if p is None: pend[(C.gen(r), "no 'P' token")] += 1; continue
        nxt = min((t["rel"] for t in toks if t["rel"] > p["rel"]), default=None)
        pend[(C.gen(r), "no later token" if nxt is None else ("at the 'P' data end" if nxt == p["rel"] + p["size"] else "elsewhere"))] += 1
    rows = [k + (n,) for k, n in sorted(pend.items(), key=lambda kv: (gkey(kv[0][0]), kv[0][1]))]
    tsv(f"{out}/bit_p_data_end.tsv", ["generation", "next_token_data", "images"], rows)
    D.p("\nWhere the data of the next BIT token starts:"); D.t(["Generation", "Next token data", "Images"], rows)
    tv, reasons, ev, sizes = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    for r in R:
        for s in STRUCTS:
            d = (r.get("decoded") or {}).get(s) or {}; st = d.get("status", "absent"); v = d.get("version")
            tv[(s, hx(v), st, C.gen(r))] += 1
            if st not in ("decoded", "absent"): reasons[(C.gen(r), s, st, hx(v), d.get("reason"))] += 1
            if st == "absent" and C.gen(r) in ("Pascal", "Volta") and s == "thermal": reasons[(C.gen(r), s, st, "-", d.get("reason"))] += 1
            for e in d.get("evidence", []) or []:
                if str(e).startswith("r470"): ev[(s, e)] += 1
            h = d.get("header") or {}
            if st == "decoded" and h:
                sizes[(C.gen(r), s, hx(v), h.get("header_size"), h.get("entry_size") or h.get("base_entry_size"))] += 1
    keys = sorted({k[:3] for k in tv})
    tsv(f"{out}/table_versions.tsv", ["structure", "version", "status"] + G, [list(k) + [tv[k + (g,)] for g in G] for k in keys])
    D.h("Table versions per generation")
    D.p("Each cell lists version and status (when not decoded); the number of images is given when the generation has "
        "more than one version or status, or when the table is absent on some images. '–': absent on every image.")
    vrows = []
    for s in STRUCTS:
        cells = []
        for g in G:
            parts = [(v, st, tv[(s2, v, st, g)]) for (s2, v, st) in keys if s2 == s and st != "absent" and tv[(s2, v, st, g)]]
            show = len(parts) > 1 or sum(n for _, _, n in parts) < N[g]
            cells.append("; ".join(f"{v}{'' if st == 'decoded' else ' ' + st}{f' ({n})' if show else ''}" for v, st, n in parts) or "–")
        vrows.append([s] + cells)
    D.t(["Structure"] + [f"{g} ({N[g]})" for g in G], vrows)
    rows = [k + (n,) for k, n in sorted(reasons.items(), key=str)]
    tsv(f"{out}/not_decoded.tsv", ["generation", "structure", "status", "version", "reason", "images"], rows)
    D.h("Not decoded: status and reason"); D.t(["Generation", "Structure", "Status", "Version", "Reason", "Images"], rows)
    rows = [k + (n,) for k, n in sorted(ev.items())]
    tsv(f"{out}/r470_evidence.tsv", ["structure", "evidence", "images"], rows)
    D.h("R470 evidence tags"); D.t(["Structure", "Evidence", "Images"], rows)
    grp = collections.defaultdict(collections.Counter)
    for (g, s, v, hs, es), c in sizes.items(): grp[(g, s, v)][(hs, es)] += c
    rows = []
    for k in sorted(grp, key=lambda k: (G.index(k[0]), k[1], k[2])):
        if len(grp[k]) > 1:
            rows += [k + (hs, es, n) for (hs, es), n in sorted(grp[k].items(), key=str)]
    tsv(f"{out}/size_variants.tsv", ["generation", "structure", "version", "header_size", "entry_size", "images"], rows)
    D.h("Header and entry sizes within one version (only versions with more than one size)")
    D.t(["Generation", "Structure", "Version", "Header size", "Entry size", "Images"], rows)
    bychip = collections.Counter((C.gen(r), C.chip(r), C.pclass(r), s, hx(((r.get("decoded") or {}).get(s) or {}).get("version")),
                                  ((r.get("decoded") or {}).get(s) or {}).get("status", "absent")) for r in R for s in STRUCTS)
    tsv(f"{out}/by_chip_class.tsv", ["generation", "chip", "class", "structure", "version", "status", "images"],
        [k + (n,) for k, n in sorted(bychip.items(), key=lambda kv: (gkey(kv[0][0]),) + tuple(map(str, kv[0][1:])))])
    vm = collections.Counter((C.gen(r), hx(r["decoded"].get("voltage", {}).get("version")), r["decoded"].get("voltage", {}).get("status", "absent"),
                              (r["decoded"].get("voltage", {}).get("fields") or {}).get("mode")) for r in R)
    rows = [k + (n,) for k, n in sorted(vm.items(), key=lambda kv: (gkey(kv[0][0]), str(kv[0])))]
    tsv(f"{out}/voltage_device_modes.tsv", ["generation", "version", "status", "mode", "images"], rows)
    D.h("Voltage Device Table: version, status and mode"); D.t(["Generation", "Version", "Status", "Mode", "Images"], rows)
    D.write(f"{out}/tables.md")
    if not figure: return
    import matplotlib; matplotlib.use("Agg")
    frows = []
    for (s, v) in sorted({(k[0], k[1]) for k in tv if k[2] != "absent"}):
        tot = [sum(tv[(s, v, st, g)] for st in ("decoded", "unsupported", "refused", "truncated", "located")) for g in G]
        dec = [tv[(s, v, "decoded", g)] + tv[(s, v, "located", g)] for g in G]
        if sum(tot): frows.append((f"{s} {v}", [t / N[g] if N[g] else 0 for t, g in zip(tot, G)], dec, tot))
    heatmap([r[0] for r in frows], [r[1] for r in frows], [f"{g}\n(n={N[g]})" for g in G],
            "Share of legacy images (%) that carry each table version; darker = larger share\n"
            "(* = present on some images but not decoded: unsupported or refused)", f"{out}/fig1_table_versions.png",
            lambda i, j: (f"{round(100 * frows[i][1][j])}" + ("" if frows[i][2][j] == frows[i][3][j] else "*"), 7) if frows[i][3][j] else None,
            (8.6, 0.32 * len(frows) + 1.7))

# ---------------------------------------------------------------- study 2 (#1531): operating points and power limits

def tgp_entry(r):
    pp = r["decoded"].get("power_policy", {})
    if pp.get("status") != "decoded": return None
    ti = pp["header"].get("tgp_index")
    return pp["entries"][ti] if ti is not None and ti < len(pp["entries"]) else None

def op_row(C, r):
    """Per-image values of study 2. Boost: Virtual P-state 0x400 entry (0x10: the row of header byte 16, raw / 2;
    2.x: TURBO_BOOST, in the domain-0 clock of the clocksHAL: GPC2CLK halved, GPCCLK as it is)."""
    d = r["decoded"]; g = C.gen(r)
    row = dict(image=C.image_id(r), gen=g, chip=C.chip(r), cls=C.pclass(r), extreme_oc=C.extreme(r), device=r["device"], sub=C.sub(r),
               bios=C.ver(r), vendor=C.vendor(r), name=C.name(r), origin=C.origin(r))
    vp = d.get("virtual_pstate", {})
    if vp.get("status") == "decoded" and vp.get("version") == 0x10:
        e = vp["entries"]; i = vp["header"]["byte16_vpstate_0x400_selector"]
        if i is not None and i < len(e) and e[i]: row["boost"] = e[i]["clock_raw"] / 2
    elif vp.get("status") == "decoded":
        idx = vp["header"]["indices"]; e = vp["entries"]; tb = idx.get("turbo_boost")
        hal = (d.get("clock_domains", {}).get("header") or {}).get("clocks_hal")
        if hal in HAL:
            div = 1000 // HAL[hal][1]                 # kHz per MHz of domain 0: 500 (GPC2CLK) -> halve, 1000 (GPCCLK) -> as is
            row["boost_domain"] = HAL[hal][0]
            if tb is not None and tb < len(e): row["boost"] = e[tb]["clock_mhz"][0] / div
        else:
            row["boost_domain"] = "clocksHAL unknown"
    foc = d.get("factory_oc", {})
    if foc.get("status") == "decoded":
        s = foc.get("semantic", {}); row["foc_active"] = bool(s.get("factory_boost_khz") or s.get("gpc_delta_khz"))
        row["foc_delta"] = (s.get("gpc_delta_khz") or 0) / 1000
        if s.get("factory_boost_khz") and "boost" in row and row.get("boost_domain") == "GPC2CLK":
            row["foc_over_turbo"] = s["factory_boost_khz"] / 1000 - 2 * row["boost"]
    ps = d.get("pstate", {})
    if ps.get("status") == "decoded":
        if ps.get("version") == 0x40:
            p0 = [x for x in ps.get("entries", []) if x.get("pstate_id") == 15]; row["has_p0"] = bool(p0)
            mc = ps.get("p0_memory_clock_mhz") or (p0 and p0[0].get("memory_clock_mhz"))
            if mc: row["p0_mclk"] = mc
        elif ps.get("p0"):
            row["p0_mclk"] = ps["p0"].get("mclk_mhz"); row["has_p0"] = True
    pp = d.get("power_policy", {})
    if pp.get("status") == "decoded":
        ti = pp["header"].get("tgp_index"); n = len(pp["entries"])
        if ti is None or ti >= n: row["tgp_state"] = "index 0xff" if ti == 255 else "index out of range"
        else:
            e = pp["entries"][ti]
            if e.get("skipped_by_stock") or not e.get("rated"): row["tgp_state"] = "entry skipped or zero"
            else: row.update(tgp_state="tgp", tgp_min=e["min"] / 1000, tgp=e["rated"] / 1000, tgp_max=e["max"] / 1000)
    else: row["tgp_state"] = "table " + str(pp.get("status"))
    v = d.get("voltage", {})
    if v.get("status") == "decoded":
        f = v["fields"]; row.update(vdt_mode=f.get("mode"), vdt_hz=f.get("pwm_frequency_hz"), vdt_min=(f.get("min_uv") or 0) / 1000, vdt_max=(f.get("max_uv") or 0) / 1000)
    else: row["vdt_status"] = f"{v.get('status', 'absent')} {hx(v.get('version'))}"
    return row

S2_GENS = ("Kepler", "Maxwell1", "Maxwell2", "Pascal", "Volta")

def no_fallback(row):
    """nvdriver master replaces its fixed 150/300/300 W power limits on these boards only (#1531, "For nvdriver")."""
    n = row["name"].upper()
    return row["chip"] == "GV11B" or ("P100" in n and "PCIE" in n) or ("V100" in n and "PCIE" in n)

def study2(C, out, figure=True):
    rows = [op_row(C, r) for r in C.reps() if C.gen(r) in S2_GENS]
    keys = sorted({k for r in rows for k in r})
    tsv(f"{out}/per_image.tsv", keys, [["" if r.get(k) is None else r.get(k) for k in keys] for r in rows])
    FAC = [r for r in rows if not r["extreme_oc"]]
    D = Doc("Study 2 (#1531): operating points, memory clocks, voltage devices and power limits")
    N = collections.Counter(r["gen"] for r in FAC)
    D.p(f"Legacy images: {', '.join(f'{g} {N[g]}' for g in S2_GENS)} (total {len(FAC)}); extreme-oc stratum left out "
        f"({sum(r['extreme_oc'] for r in rows)} images).")
    D.p("\nValues are medians with the minimum and maximum in brackets; (n) when fewer images than the row have the value. "
        "Boost in SM MHz. TGP in W. TGP states: valid / index 0xff / skipped, zero or out-of-range entry / Power Policy not decoded or absent.")
    grp = collections.defaultdict(list)
    for r in FAC: grp[(r["gen"], r["cls"])].append(r)
    trows, mrows = [], []
    for k in sorted(grp, key=lambda k: (GORD.index(k[0]), CLASSES.index(k[1]))):
        L = grp[k]; c = collections.Counter(r["tgp_state"] for r in L)
        nb, n0 = sum(1 for r in L if r.get("boost")), sum(1 for r in L if r.get("p0_mclk"))
        states = (c["tgp"], c["index 0xff"], c["entry skipped or zero"] + c["index out of range"], sum(v for kk, v in c.items() if kk.startswith("table")))
        b, p0 = q([r.get("boost") for r in L]), q([r.get("p0_mclk") for r in L])
        tsvrow = [k[0], k[1], len(L), b, nb, p0, n0, q([r.get("tgp") for r in L]), q([r.get("tgp_max") for r in L]), *states]
        trows.append(tsvrow)
        mrows.append([k[0], CLASS_LABEL.get(k[1], k[1]), len(L), b + (f" ({nb})" if nb < len(L) else ""), p0 + (f" ({n0})" if n0 < len(L) else ""),
                      tsvrow[7], tsvrow[8], " / ".join(map(str, states))])
    tsv(f"{out}/operating_points.tsv", ["generation", "class", "images", "boost_mhz", "boost_n", "p0_memory_mhz", "p0_n", "tgp_default_w", "tgp_max_w",
                                        "tgp_valid", "tgp_index_0xff", "tgp_entry_skipped_zero_or_out_of_range", "power_policy_not_decoded_or_absent"], trows)
    D.h("Operating points and power limits by generation and product class")
    D.t(["Gen", "Class", "Images", "Boost", "P0 memory", "TGP default", "TGP maximum", "Valid / 0xff / skipped / not decoded"], mrows)
    D.h("Details")
    det = collections.Counter((r["gen"], r["cls"], r["tgp_state"]) for r in FAC if r["tgp_state"].startswith("table"))
    D.t(["Gen", "Class", "Power Policy", "Images"], [k + (n,) for k, n in sorted(det.items(), key=str)])
    D.p("\nSkipped, zero or out-of-range TGP entry:")
    D.t(["Image", "Name", "Vendor", "BIOS"], [(r["image"], r["name"], r["vendor"], r["bios"]) for r in FAC if r["tgp_state"] in ("entry skipped or zero", "index out of range")])
    D.p("\nP0: images with a P-state table and no P0 entry:")
    D.t(["Image", "Device", "Subsystem", "Vendor", "BIOS", "Origin"], [(r["image"], r["device"], r["sub"], r["vendor"], r["bios"], r["origin"]) for r in rows if r.get("has_p0") is False])
    D.p("\nBoost domain of Virtual P-state 2.x (clocksHAL):")
    D.t(["Gen", "Domain 0", "Images"], [k + (n,) for k, n in sorted(collections.Counter((r["gen"], r["boost_domain"]) for r in FAC if "boost_domain" in r).items(), key=str)])
    D.h("Factory OC table (Pascal and Volta)")
    P = [r for r in FAC if r["gen"] in ("Pascal", "Volta")]
    act = [r for r in P if r.get("foc_active")]
    a, t = collections.Counter((r["gen"], r["cls"]) for r in act), collections.Counter((r["gen"], r["cls"]) for r in P)
    D.t(["Gen", "Class", "Active", "Images"], [(g, c, a[(g, c)], n) for (g, c), n in sorted(t.items(), key=lambda kv: (gkey(kv[0][0]), CLASSES.index(kv[0][1])))])
    nvm = [r for r in P if r["vendor"].lower() == "nvidia"]
    D.p(f"\nListed vendor NVIDIA: {len(nvm)} images, {sum(1 for r in nvm if r.get('foc_active'))} active.")
    D.t(["Image", "Gen", "Class", "Name", "Active"], [(r["image"], r["gen"], r["cls"], r["name"], bool(r.get("foc_active"))) for r in nvm])
    sv = [r for r in act if (r["sub"] or "").startswith("10de:")]
    D.p(f"\nActive with subsystem vendor 10de: {len(sv)}; by listed vendor: " + ", ".join(f"{v or '?'} {n}" for v, n in sorted(collections.Counter(r["vendor"] for r in sv).items(), key=lambda kv: (-kv[1], kv[0]))))
    ov = sorted((r["foc_over_turbo"], r["image"], r["name"], r["vendor"], r["bios"], r["tgp_state"]) for r in act if "foc_over_turbo" in r)
    if ov:
        D.p(f"\nFactory boost target minus TURBO_BOOST (GPC2CLK MHz), active images: {ov[0][0]:g} to {ov[-1][0]:g}. Largest values:")
        D.t(["MHz", "Image", "Name", "Vendor", "BIOS", "TGP state"], [(f"{x[0]:g}",) + x[1:] for x in ov[::-1][:3]])
    D.h("Voltage Device Table 0x50 (header fields)")
    c = collections.Counter((r["gen"], r.get("vdt_mode"), r.get("vdt_hz"), r.get("vdt_min"), r.get("vdt_max")) for r in FAC if "vdt_mode" in r)
    vrows = [(g, m, hz if hz is not None else "", f"{mn:g}", f"{mx:g}", n) for (g, m, hz, mn, mx), n in sorted(c.items(), key=lambda kv: (gkey(kv[0][0]), str(kv[0][1:])))]
    tsv(f"{out}/voltage_device.tsv", ["generation", "mode", "pwm_hz", "min_mv", "max_mv", "images"], vrows)
    D.t(["Gen", "Mode", "PWM Hz", "Min mV", "Max mV", "Images"], vrows)
    c = collections.Counter((r["gen"], r.get("vdt_status")) for r in FAC if "vdt_mode" not in r)
    D.p("\nNot decoded: " + ", ".join(f"{g} {s}: {n}" for (g, s), n in sorted(c.items(), key=str)))
    D.h("Values outside the retail range")
    D.p("TGP maximum of 500 W or more (extreme-oc stratum left out):")
    D.t(["Image", "Name", "Vendor", "BIOS", "TGP min / default / max (W)", "Origin"],
        [(r["image"], r["name"], r["vendor"], r["bios"], f"{r['tgp_min']:g} / {r['tgp']:g} / {r['tgp_max']:g}", r["origin"]) for r in FAC if (r.get("tgp_max") or 0) >= 500])
    D.p("\nTGP minimum of 1 W or less:")
    D.t(["Image", "Name", "Vendor", "BIOS", "TGP min (W)", "Origin"], [(r["image"], r["name"], r["vendor"], r["bios"], f"{r['tgp_min']:g}", r["origin"]) for r in FAC if r.get("tgp_min") is not None and r["tgp_min"] <= 1])
    D.p("\nExtreme-oc stratum (left out above):")
    D.t(["Image", "Gen", "Name", "BIOS", "Boost", "TGP min / default / max (W)"],
        [(r["image"], r["gen"], r["name"], r["bios"], f"{r['boost']:g}" if r.get("boost") else "-",
          f"{r['tgp_min']:g} / {r['tgp']:g} / {r['tgp_max']:g}" if r.get("tgp") else r["tgp_state"]) for r in rows if r["extreme_oc"]])
    valid = [r for r in FAC if r.get("tgp")]
    mob = [r for r in FAC if r["cls"].endswith("mobile")]
    D.h("Counts")
    D.p(f"- Images with a valid TGP entry: {len(valid)}; TGP default more than 30 W from 300 W: {sum(1 for r in valid if abs(r['tgp'] - 300) > 30)}.")
    fb = [r for r in valid if not no_fallback(r)]
    D.p(f"- The same, without the boards on which nvdriver master does not use its 150/300/300 W fallback (GV11B, Tesla P100 PCIe, "
        f"Tesla V100 PCIe): {len(fb)}; more than 30 W from 300 W: {sum(1 for r in fb if abs(r['tgp'] - 300) > 30)}.")
    D.p(f"- Mobile images: {len(mob)}; with TGP index 0xff: {sum(1 for r in mob if r['tgp_state'] == 'index 0xff')}.")
    D.write(f"{out}/tables.md")
    if not figure: return
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt, random
    random.seed(1)
    cats = [("GeForce desktop", CAT[0]), ("Quadro desktop", CAT[1]), ("datacenter", CAT[2])]
    fig, ax = plt.subplots(figsize=(8, 4.3), dpi=150); style(ax, fig)
    for gi, g in enumerate(S2_GENS):
        for ci, (c, col) in enumerate(cats):
            vals = [r["tgp"] for r in FAC if r["gen"] == g and r["cls"] == c and r.get("tgp")]
            if not vals: continue
            y = [gi + (ci - 1) * 0.22 + random.uniform(-0.06, 0.06) for _ in vals]
            ax.scatter(vals, y, s=14, color=col, alpha=0.75, edgecolors=SURF, linewidths=0.6, label=c)
            ax.plot([statistics.median(vals)] * 2, [gi + (ci - 1) * 0.22 - 0.1, gi + (ci - 1) * 0.22 + 0.1], color=INK, lw=2)
    ax.set_yticks(range(len(S2_GENS))); ax.set_yticklabels(S2_GENS); ax.invert_yaxis()
    ax.set_xlabel("Power Policy TGP default (rated) value, W (log scale)"); ax.set_xscale("log")
    ax.set_xticks([20, 50, 100, 200, 300, 500, 1000]); ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax.grid(axis="x", color=GRID, lw=0.8); ax.set_axisbelow(True)
    h, l = ax.get_legend_handles_labels(); d = {}
    for hh, ll in zip(h, l): d.setdefault(ll, hh)
    ax.legend(d.values(), d.keys(), frameon=False, fontsize=8, loc="lower right", labelcolor=INK2)
    ax.set_title("TGP default per legacy image: GeForce desktop, Quadro desktop and datacenter only\n"
                 "(extreme-OC BIOS set excluded; black tick = median)", fontsize=9, loc="left")
    fig.tight_layout(); fig.savefig(f"{out}/fig2_tgp_default.png", facecolor=SURF); plt.close(fig)

# ---------------------------------------------------------------- study 3 (#1532): power monitors

TOPO = ["INA3221", "other device only", "no class-1 entry", "not decoded or absent"]

def dtype(e):
    d = e.get("device")
    if not d: return "no I2C device"
    return d.get("type_name") or ("type 0x%02x" % d.get("type", 0))

def marker(raw, fx):
    """Zero or out-of-range channel value: zero, 0xffff, 0xff00 (8.8 form only), other value with u16 bit 14 set."""
    if raw == 0: return "zero"
    if raw == 0xffff: return "0xffff"
    if fx and raw == 0xff00: return "0xff00"
    if raw & 0x4000: return "bit14 other"
    return None

def study3(C, out, figure=True):
    ALL = [r for r in C.reps() if C.gen(r) in STUDY_GENS]
    R = [r for r in ALL if not C.extreme(r)]; G = list(STUDY_GENS)
    N = collections.Counter(C.gen(r) for r in R)
    D = Doc("Study 3 (#1532): external power monitors in Power Sensors tables")
    D.p(f"Legacy images: {', '.join(f'{g} {N[g]}' for g in G)} (total {len(R)}); extreme-oc stratum left out ({sum(C.extreme(r) for r in ALL)} images).")
    st_ = collections.Counter((C.gen(r), r["decoded"].get("power_sensors", {}).get("status", "absent"), hx(r["decoded"].get("power_sensors", {}).get("version"))) for r in R)
    D.h("Power Sensors table status"); D.t(["Gen", "Status", "Version", "Images"], [k + (n,) for k, n in sorted(st_.items(), key=lambda kv: (gkey(kv[0][0]), str(kv[0])))])
    topo, flag, devimg, sets, nomon, byname = (collections.Counter() for _ in range(6))
    rowsx = []
    for r in R:
        ps = r["decoded"].get("power_sensors", {}); g = C.gen(r); c = C.pclass(r)
        if ps.get("status") != "decoded":
            topo[(g, "not decoded or absent")] += 1; continue
        ents = [e for e in ps["entries"] if e]
        for e in ents:
            if e.get("class"): flag[(g, "class %d" % e["class"], dtype(e) if e["class"] == 1 else "", bool(e.get("shunt_fx8_8")))] += 1
        c1 = [e for e in ents if e.get("class") == 1]
        types = sorted({dtype(e) for e in c1})
        topo[(g, "INA3221" if "INA3221" in types else ("other device only" if c1 else "no class-1 entry"))] += 1
        if not c1: nomon[(g, C.chip(r), c, C.name(r))] += 1
        for t in types: devimg[(g, c, t)] += 1
        byname[(g, C.name(r), "+".join(types) or "-")] += 1
        if c1: sets[(g, " ".join(f"{dtype(e)}@{hx((e.get('device') or {}).get('address_7bit'))}" for e in c1))] += 1
        for e in c1:
            rowsx.append(dict(image=C.image_id(r), gen=g, cls=c, name=C.name(r), device=r["device"], bios=C.ver(r), dev=dtype(e),
                              fx=bool(e.get("shunt_fx8_8")), raw=" ".join("%#06x" % x for x in e.get("shunt_raw", []))))
    cols = ["image", "gen", "cls", "name", "device", "bios", "dev", "fx", "raw"]
    tsv(f"{out}/class1_entries.tsv", cols, [[x[k] for k in cols] for x in rowsx])
    trows = [[g, N[g]] + [topo[(g, k)] for k in TOPO] for g in G]
    tsv(f"{out}/topology.tsv", ["generation", "images"] + TOPO, trows)
    D.h("Topology (share of legacy images)")
    D.t(["Generation", "Class-1 entry with INA3221", "Class-1 entry with another device only", "No class-1 entry", "Table not decoded or absent"],
        [[f"{g} ({N[g]})"] + [pct(topo[(g, k)], N[g]) for k in TOPO] for g in G])
    rows = [k + (n,) for k, n in sorted(devimg.items(), key=lambda kv: (gkey(kv[0][0]), CLASSES.index(kv[0][1]) if kv[0][1] in CLASSES else 99, kv[0][2]))]
    tsv(f"{out}/device_types.tsv", ["generation", "class", "device_type", "images"], rows)
    D.h("Images per device type on class-1 entries"); D.t(["Gen", "Class", "Device type", "Images"], rows)
    rows = [k + (n,) for k, n in sorted(byname.items(), key=lambda kv: (gkey(kv[0][0]), kv[0][1], kv[0][2]))]
    tsv(f"{out}/device_types_by_name.tsv", ["generation", "name", "class1_device_types", "images"], rows)
    rows = [k + (n,) for k, n in sorted(sets.items(), key=lambda kv: (gkey(kv[0][0]), kv[0][1]))]
    tsv(f"{out}/class1_sets.tsv", ["generation", "class1_entries_type_at_address", "images"], rows)
    D.h("Class-1 entry sets (device type @ I2C address)"); D.t(["Gen", "Entries", "Images"], rows)
    rows = [k + (n,) for k, n in sorted(nomon.items(), key=lambda kv: (gkey(kv[0][0]), kv[0][1:]))]
    tsv(f"{out}/no_class1.tsv", ["generation", "chip", "class", "name", "images"], rows)
    D.h("No class-1 entry"); D.t(["Gen", "Chip", "Class", "Name", "Images"], rows)
    rows = [k + (n,) for k, n in sorted(flag.items(), key=lambda kv: (gkey(kv[0][0]), str(kv[0][1:])))]
    tsv(f"{out}/fixed_point_flag.tsv", ["generation", "entry_class", "class1_device_type", "flag_set", "entries"], rows)
    D.h("Fixed-point flag (entry byte 2, bit 0): entries")
    f2 = collections.Counter()
    for (g, ec, _, s), n in flag.items(): f2[(g, ec, s)] += n
    D.t(["Generation", "Class-1 clear", "Class-1 set", "Class-2 clear", "Class-2 set"],
        [[g] + [f2[(g, ec, s)] for ec in ("class 1", "class 2") for s in (False, True)] for g in G if any(f2[(g, ec, s)] for ec in ("class 1", "class 2") for s in (False, True))])
    D.p("\nBy class-1 device type:"); D.t(["Gen", "Entry class", "Device type", "Flag set", "Entries"], rows)
    mk, mkimg, shunts = collections.Counter(), collections.defaultdict(set), collections.Counter()
    for x in rowsx:
        raws = [int(v, 16) for v in x["raw"].split()]
        if x["dev"] == "INA3221":
            shunts[(x["gen"], "8.8" if x["fx"] else "integer", "/".join(f"{(v / 256 if x['fx'] else v):g}" for v in raws))] += 1
        for v in raws:
            m = marker(v, x["fx"])
            if m and x["dev"] == "INA3221": mk[(x["gen"], m)] += 1; mkimg[(x["gen"], m)].add((x["image"], x["name"], x["bios"]))
    rows = [k + (n,) for k, n in sorted(shunts.items(), key=lambda kv: (gkey(kv[0][0]), -kv[1], kv[0][1:]))]
    tsv(f"{out}/ina3221_shunt_sets.tsv", ["generation", "form", "shunts_mohm_or_raw", "entries"], rows)
    D.h("Shunt values on INA3221 entries (mOhm; integer form: raw u16)"); D.t(["Gen", "Form", "Values", "Entries"], rows)
    rows = [(g, m, n, len(mkimg[(g, m)])) for (g, m), n in sorted(mk.items(), key=lambda kv: (gkey(kv[0][0]), kv[0][1]))]
    tsv(f"{out}/channel_values.tsv", ["generation", "value", "channels", "images"], rows)
    D.h("Zero or out-of-range channel values on INA3221 entries"); D.t(["Gen", "Value", "Channels", "Images"], rows)
    irows = [(g, m) + x for (g, m) in sorted(mkimg, key=lambda k: (gkey(k[0]), k[1])) for x in sorted(mkimg[(g, m)])]
    tsv(f"{out}/channel_value_images.tsv", ["generation", "value", "image", "name", "bios"], irows)
    D.t(["Gen", "Value", "Image", "Name", "BIOS"], irows)
    D.write(f"{out}/tables.md")
    if not figure: return
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    K = list(zip(TOPO, (CAT[0], CAT[1], CAT[2], CAT[6])))
    fig, ax = plt.subplots(figsize=(8, 3.7), dpi=150); style(ax, fig); used = set()
    for i, g in enumerate(G):
        left = 0
        for k, col in K:
            v = topo[(g, k)] / N[g] if N[g] else 0
            if v:
                ax.barh(i, v, left=left, color=col, edgecolor=SURF, linewidth=2, height=0.6, label=None if k in used else k); used.add(k)
                if v > 0.06: ax.text(left + v / 2, i, f"{round(100 * v)}%", ha="center", va="center", fontsize=7.5, color="#ffffff" if k in ("INA3221", "not decoded or absent") else INK)
                left += v
    ax.set_yticks(range(len(G))); ax.set_yticklabels([f"{g} (n={N[g]})" for g in G]); ax.invert_yaxis()
    ax.set_xlim(0, 1); ax.set_xticks([0, .25, .5, .75, 1]); ax.set_xticklabels(["0%", "25%", "50%", "75%", "100%"])
    ax.legend(frameon=False, fontsize=8, ncol=4, loc="upper left", bbox_to_anchor=(0, -0.14), labelcolor=INK2)
    ax.set_title("Power Sensors table: class-1 entry with an INA3221, another device, or none (share of legacy images)", fontsize=9, loc="left")
    fig.tight_layout(); fig.savefig(f"{out}/fig3_power_monitor.png", facecolor=SURF); plt.close(fig)

# ---------------------------------------------------------------- study 4 (#1533): evolution between BIOS versions

SECT = STRUCTS + ["inforom"]
SECT_LABEL = {"pstate": "P-state", "virtual_pstate": "Virtual P-state", "clock_domains": "Clock domains", "voltage_map": "Voltage map",
              "voltage": "Voltage Device Table", "voltage_device": "Voltage Device 1.x", "voltage_rail": "Voltage Rail 1.x", "thermal": "Thermal",
              "power_policy": "Power policy", "power_sensors": "Power sensors", "perf_test_spec": "PERF TEST SPEC", "factory_oc": "Factory OC",
              "boost": "Boost", "cstep": "Clock step", "display": "Display (DCB)", "inforom": "InfoROM declaration"}
DROP = {"rel", "evidence", "note", "r470_note", "reason"}

def position(k, v):
    """A table position or pointer, left out of the comparison: `rel`, `*_rel`, `*_ptr`, or an integer `*_file`."""
    return k in DROP or k.endswith(("_rel", "_ptr")) or (k.endswith("_file") and type(v) is int)

def norm(x):
    if isinstance(x, dict): return {k: norm(v) for k, v in sorted(x.items()) if not position(k, v)}
    if isinstance(x, list): return [norm(v) for v in x]
    return x

def vkey(v):
    try: return tuple(int(p, 16) for p in v.split("."))
    except (ValueError, AttributeError): return (999,)

def tokset(r): return tuple(sorted((t["id"], t["version"]) for t in (r.get("bit") or {}).get("tokens", [])))
def placeholder(s): return (not s) or s.endswith(":0000") or s.startswith("0000:")
def extreme_tgp(r):
    e = tgp_entry(r); return bool(e and (e["rated"] >= 800000 or e["max"] >= 800000))
def same(a, b): return json.dumps(norm(a), sort_keys=True) == json.dumps(norm(b), sort_keys=True)

NONCOMPARABLE_STATUSES = {"undecoded", "refused", "unsupported"}

def noncomparable(a, b):
    """A pair is not comparable for a section when neither side decoded it."""
    sa = (a or {}).get("status", "absent")
    sb = (b or {}).get("status", "absent")
    return sa in NONCOMPARABLE_STATUSES and sb in NONCOMPARABLE_STATUSES

def identities(C, R, with_vendor=True):
    grp = collections.defaultdict(list)
    for r in R:
        s = C.sub(r)
        if placeholder(s) or not C.ver(r): continue
        grp[(r["device"], s, C.vendor(r) or "?") if with_vendor else (r["device"], s)].append(r)
    return grp

def pairs_of(C, grp):
    pairs, reduced = [], []
    for k in sorted(grp):
        byv = {}
        for r in sorted(grp[k], key=lambda r: r["sha256"]):
            if C.ver(r) in byv: reduced.append((k, C.ver(r), byv[C.ver(r)], r))
            byv.setdefault(C.ver(r), r)
        vs = sorted(byv, key=vkey)
        for a, b in zip(vs, vs[1:]):
            ra, rb = byv[a], byv[b]
            nc = [s for s in SECT if noncomparable(ra["decoded"].get(s), rb["decoded"].get(s))]
            ch = [s for s in SECT if s not in nc and not same(ra["decoded"].get(s, {}), rb["decoded"].get(s, {}))]
            if tokset(ra) != tokset(rb): ch.append("BIT token set")
            if (ra["observed"].get("P") or {}).get("size") != (rb["observed"].get("P") or {}).get("size"): ch.append("BIT 'P' size")
            hsa = (ra["decoded"].get("virtual_pstate", {}).get("header") or {}).get("header_size")
            hsb = (rb["decoded"].get("virtual_pstate", {}).get("header") or {}).get("header_size")
            ta, tb = tgp_entry(ra), tgp_entry(rb)
            pairs.append(dict(gen=C.gen(ra), key=k, a=a, b=b, ra=ra, rb=rb, changed=ch, not_comparable=nc, same_branch=a[:8] == b[:8],
                              extreme=extreme_tgp(ra) or extreme_tgp(rb), vp_hs=(hsa, hsb) if hsa != hsb else None,
                              tgp_changed=(ta is not None or tb is not None) and not same(ta or {}, tb or {})))
    return pairs, reduced

def study4(C, out, figure=True):
    ALL = [r for r in C.reps() if C.gen(r) in STUDY_GENS]
    R = [r for r in ALL if not C.extreme(r)]; G = list(STUDY_GENS)
    grp = identities(C, R); pairs, reduced = pairs_of(C, grp)
    grp_nv = identities(C, R, False); pairs_nv, _ = pairs_of(C, grp_nv)
    tot = collections.Counter(x["gen"] for x in pairs)
    multi = {k: L for k, L in grp.items() if len({C.ver(r) for r in L}) >= 2}
    ids = collections.Counter(C.gen(L[0]) for L in multi.values())
    D = Doc("Study 4 (#1533): which decoded sections change between BIOS versions of one board identity")
    D.p(f"Legacy images: {len(R)} (extreme-oc stratum left out: {sum(C.extreme(r) for r in ALL)}).")
    D.h("Identities and pairs")
    D.t(["Count", "n"], [
        ("identities (device, subsystem, vendor) with two or more versions", f"{sum(ids.values())} (" + ", ".join(f"{g} {ids[g]}" for g in G if ids[g]) + ")"),
        ("consecutive pairs", f"{len(pairs)} (" + ", ".join(f"{g} {tot[g]}" for g in G if tot[g]) + ")"),
        ("without the vendor in the key: identities with two or more versions", sum(1 for L in grp_nv.values() if len({C.ver(r) for r in L}) >= 2)),
        ("without the vendor in the key: pairs", len(pairs_nv)),
        ("legacy images with more than one listed vendor", sum(1 for r in R if C.nvendors(r) > 1)),
        ("identities with two or more versions whose subsystem equals the device", sum(1 for k in multi if k[1] == k[0])),
        ("images left out because they share a BIOS version within an identity", len(reduced)),
        ("of these, with decoded content identical to the image kept", sum(1 for _, _, a, b in reduced if all(same(a["decoded"].get(s, {}), b["decoded"].get(s, {})) for s in SECT)))])
    chg = collections.Counter((x["gen"], s) for x in pairs for s in x["changed"])
    nc_count = collections.Counter((x["gen"], s) for x in pairs for s in x["not_comparable"])
    present = collections.defaultdict(set)                 # sections that some image of the generation has ('–' otherwise)
    for r in R:
        for s in SECT:
            if (r["decoded"].get(s) or {}).get("status", "absent") != "absent": present[C.gen(r)].add(s)
    S = SECT + ["BIT token set", "BIT 'P' size"]
    tsv(f"{out}/section_changes.tsv", ["section"] + [f"{g}_changed" for g in G] + [f"{g}_not_comparable" for g in G] + [f"{g}_pairs" for g in G],
        [[s] + [chg[(g, s)] for g in G] + [nc_count[(g, s)] for g in G] + [tot[g] for g in G] for s in S])
    GG = [g for g in G if tot[g]]
    def cell(g, ss):
        if all(s in SECT and s not in present[g] for s in ss): return "–"
        n = [chg[(g, s)] for s in ss]
        if len(ss) > 1: return " / ".join(map(str, n))
        return pct(n[0], tot[g]) if tot[g] >= 10 else str(n[0])
    rows_md = [("P-state", ["pstate"]), ("Virtual P-state", ["virtual_pstate"]), ("Clock domains", ["clock_domains"]), ("Voltage map", ["voltage_map"])]
    D.h("Share of consecutive pairs in which a section changes")
    D.p("A section changes when its decoded content differs after table positions and pointers are removed. Percentages for columns "
        "with 10 or more pairs. '–': no image of the generation has the section.")
    mrows = []
    for label, ss in rows_md: mrows.append([label] + [cell(g, ss) for g in GG])
    vd = []
    for g in GG:
        if all(s not in present[g] for s in ("voltage", "voltage_device")): vd.append("–"); continue
        n = sum(1 for x in pairs if x["gen"] == g and {"voltage", "voltage_device"} & set(x["changed"]))
        vd.append(pct(n, tot[g]) if tot[g] >= 10 else str(n))
    mrows.append(["Voltage Device Table / Voltage Device 1.x"] + vd)
    for label, ss in [("Voltage Rail 1.x", ["voltage_rail"]), ("Thermal", ["thermal"]), ("Power policy", ["power_policy"]), ("Power sensors", ["power_sensors"]),
                      ("PERF TEST SPEC", ["perf_test_spec"]), ("Factory OC", ["factory_oc"]), ("Boost / clock step", ["boost", "cstep"]),
                      ("Display (DCB)", ["display"]), ("InfoROM declaration", ["inforom"]), ("BIT token set", ["BIT token set"]), ("BIT 'P' data size", ["BIT 'P' size"])]:
        mrows.append([label] + [cell(g, ss) for g in GG])
    nc = collections.Counter(x["gen"] for x in pairs if not x["changed"])
    mrows.append(["Section pairs not comparable (both undecoded/refused/unsupported)"] + [str(sum(nc_count[(g, s)] for s in SECT)) for g in GG])
    mrows.append(["No decoded change"] + [str(sum(1 for x in pairs if x["gen"] == g and not x["changed"] and not x["not_comparable"])) for g in GG])
    D.t(["Section"] + [f"{g} ({tot[g]})" for g in GG], mrows)
    D.h("New branch vs rebuild")
    D.p("Pairs with a change in P-state, Virtual P-state or Power Policy content. New branch: the first three version fields change.")
    brows = []
    for g in G:
        for sb in (False, True):
            L = [x for x in pairs if x["gen"] == g and x["same_branch"] == sb]
            brows.append((g, "rebuild (same branch)" if sb else "new branch", sum(1 for x in L if set(x["changed"]) & {"pstate", "virtual_pstate", "power_policy"}), len(L)))
    D.t(["Gen", "Kind", "Changed", "Pairs"], brows)
    D.h("Power Policy")
    D.t(["Gen", "Power Policy changes", "TGP entry changes", "Pairs", "Power Policy changes without extreme-TGP pairs", "Pairs without extreme-TGP pairs"],
        [(g, chg[(g, "power_policy")], sum(1 for x in pairs if x["gen"] == g and x["tgp_changed"]), tot[g],
          sum(1 for x in pairs if x["gen"] == g and not x["extreme"] and "power_policy" in x["changed"]), sum(1 for x in pairs if x["gen"] == g and not x["extreme"])) for g in GG])
    ex = [x for x in pairs if x["extreme"]]
    D.p(f"\nPairs that involve an image with a TGP default or maximum of 800 W or more: {len(ex)}.")
    D.t(["Device", "Subsystem", "Vendor", "From", "To", "Power Policy changes"], [x["key"] + (x["a"], x["b"], "power_policy" in x["changed"]) for x in ex])
    vh = collections.Counter((x["gen"],) + x["vp_hs"] for x in pairs if x["vp_hs"])
    D.h("Virtual P-state header size changes")
    D.t(["Gen", "From", "To", "Pairs"], [k + (n,) for k, n in sorted(vh.items(), key=lambda kv: (gkey(kv[0][0]), str(kv[0])))])
    D.h("BIT token set changes")
    D.t(["Device", "Subsystem", "Vendor", "From", "To"], [x["key"] + (x["a"], x["b"]) for x in pairs if "BIT token set" in x["changed"]])
    D.write(f"{out}/tables.md")
    prow = sorted(pairs, key=lambda x: (G.index(x["gen"]), x["key"], vkey(x["a"])))
    tsv(f"{out}/pairs.tsv", ["gen", "device", "subsystem", "vendor", "from", "to", "same_branch", "extreme_tgp", "tgp_entry_changed", "vp_header_sizes", "changed", "not_comparable"],
        [[x["gen"], *x["key"], x["a"], x["b"], x["same_branch"], x["extreme"], x["tgp_changed"], "%s->%s" % x["vp_hs"] if x["vp_hs"] else "",
          ";".join(x["changed"]) or "-", ";".join(x["not_comparable"]) or "-"] for x in prow])
    if not figure or not GG: return
    M = [[chg[(g, s)] / tot[g] for g in GG] for s in S]
    heatmap(S, M, [f"{g}\n({tot[g]} pairs)" for g in GG],
            "Consecutive BIOS versions of one board identity: % of pairs where a decoded section changes\n(columns with few pairs are not representative)",
            f"{out}/fig4_section_changes.png", lambda i, j: (f"{round(100 * M[i][j])}", 7.5), (7.4, 0.34 * len(S) + 1.6))

# ---------------------------------------------------------------- study 5 (#1534): InfoROM presence and declared size, containers

CHAIN_NAMES = {0x00: "x86", 0x03: "EFI", 0xe0: "E0", 0x70: "70"}

def file_row(C, r):
    """Per-file values of study 5. InfoROM: only whether an RI record is located and the size it declares; no
    location, area, alignment or JFFS field is read."""
    inf = r["decoded"].get("inforom") or {}
    ri = inf.get("status") == "located"
    return dict(image=C.image_id(r), gen=C.gen(r), chip=C.chip(r), cls=C.pclass(r), origin=C.origin(r), name=C.name(r), device=r["device"],
                bios=C.ver(r), container=r.get("file_kind"), ifr=bool((r.get("ifr") or {}).get("present")),
                chain="+".join(CHAIN_NAMES.get(i["type"], "%02x" % i["type"]) for i in r.get("chain") or []),
                ri=ri, size=hex(inf["size"]) if ri and inf.get("size") else "", legacy=C.legacy(r))

def study5(C, out, figure=True):
    """Unit: distinct files (files of one legacy image can differ in their InfoROM information and container)."""
    ALLF = [r for r in C.R if C.gen(r) in STUDY_GENS and C.legacy(r) and not C.relabelled(r)]
    rows = [file_row(C, r) for r in ALLF if not C.extreme(r)]
    G = list(STUDY_GENS)
    cols = ["image", "gen", "chip", "cls", "origin", "name", "device", "bios", "container", "ifr", "chain", "ri", "size"]
    tsv(f"{out}/per_file.tsv", cols, [[x[k] for k in cols] for x in sorted(rows, key=lambda x: (G.index(x["gen"]), x["image"], x["origin"], x["container"], x["chain"], x["size"]))])
    N = collections.Counter(x["gen"] for x in rows)
    D = Doc("Study 5 (#1534): InfoROM presence and declared size, and firmware containers")
    D.p(f"Unit: distinct files. {len(rows)} files with {len({x['legacy'] for x in rows})} legacy images: "
        + ", ".join(f"{g} {N[g]}" for g in G) + f"; extreme-oc stratum left out ({len(ALLF) - len(rows)} files). Origins: "
        + ", ".join(f"{o} {n}" for o, n in sorted(collections.Counter(x["origin"] for x in rows).items(), key=lambda kv: ORANK[kv[0]])) + ".")
    def ratio(sel):
        c = collections.defaultdict(lambda: [0, 0])
        for x in rows:
            k = sel(x); c[k][1] += 1; c[k][0] += x["ri"]
        return c
    D.h("1. InfoROM RI record present (files with RI / files)")
    c = ratio(lambda x: (x["gen"], x["cls"]))
    D.t(["Generation"] + [CLASS_LABEL.get(k, k) for k in CLASSES], [[g] + ["%d / %d" % tuple(c[(g, k)]) if (g, k) in c else "–" for k in CLASSES] for g in G])
    rows1 = [(g, k, *c[(g, k)]) for g in G for k in CLASSES if (g, k) in c]
    c = ratio(lambda x: (x["gen"], x["chip"]))
    D.p("\nBy chip:"); D.t(["Generation", "Chip", "With RI", "Files"], [k + tuple(c[k]) for k in sorted(c, key=lambda k: (gkey(k[0]), k[1]))])
    rows1 += [(g, "chip " + ch, *c[(g, ch)]) for g, ch in sorted(c, key=lambda k: (gkey(k[0]), k[1]))]
    c = ratio(lambda x: x["origin"])
    D.p("\nBy origin:"); D.t(["Origin", "With RI", "Files"], [(o, *c[o]) for o in sorted(c, key=ORANK.get)])
    rows1 += [("all", "origin " + o, *c[o]) for o in sorted(c, key=ORANK.get)]
    c = ratio(lambda x: (x["gen"], x["cls"], x["origin"]))
    rows1 += [(g, f"{k} / {o}", *c[(g, k, o)]) for g, k, o in sorted(c, key=lambda k: (gkey(k[0]), CLASSES.index(k[1]) if k[1] in CLASSES else 99, ORANK[k[2]]))]
    tsv(f"{out}/ri_present.tsv", ["generation", "stratum", "files_with_ri", "files"], rows1)
    D.h("2. Declared InfoROM size (files with an RI record)")
    sizes = sorted({x["size"] for x in rows if x["ri"]}, key=lambda v: int(v, 16) if v else -1)
    s = collections.Counter((x["gen"], x["cls"], x["origin"], x["size"]) for x in rows if x["ri"])
    keys = sorted({k[:3] for k in s}, key=lambda k: (gkey(k[0]), CLASSES.index(k[1]) if k[1] in CLASSES else 99, ORANK[k[2]]))
    srows = [[g, CLASS_LABEL.get(k, k), o] + [s[(g, k, o, z)] or "–" for z in sizes] for g, k, o in keys]
    tsv(f"{out}/declared_size.tsv", ["generation", "class", "origin"] + [z or "none" for z in sizes], [[v if v != "–" else 0 for v in r] for r in srows])
    D.t(["Generation", "Class", "Origin"] + [z or "none" for z in sizes], srows)
    s = collections.Counter((x["gen"], x["cls"], x["name"], x["origin"], x["size"]) for x in rows if x["ri"])
    nrows = [k + (n,) for k, n in sorted(s.items(), key=lambda kv: (gkey(kv[0][0]), str(kv[0][1:])))]
    tsv(f"{out}/declared_size_by_name.tsv", ["generation", "class", "name", "origin", "declared_size", "files"], nrows)
    D.h("3. Firmware containers")
    c = collections.Counter((x["gen"], x["origin"], x["container"], x["ifr"]) for x in rows)
    crows = [k + (n,) for k, n in sorted(c.items(), key=lambda kv: (gkey(kv[0][0]), ORANK[kv[0][1]], str(kv[0][2:])))]
    tsv(f"{out}/containers.tsv", ["generation", "origin", "container", "ifr_prefix", "files"], crows)
    D.p("Container kind and IFR prefix:"); D.t(["Generation", "Origin", "Container", "IFR prefix", "Files"], crows)
    c = collections.Counter((x["gen"], x["origin"], x["chain"]) for x in rows)
    tsv(f"{out}/chain_types.tsv", ["generation", "origin", "chain_image_types", "files"],
        [k + (n,) for k, n in sorted(c.items(), key=lambda kv: (gkey(kv[0][0]), ORANK[kv[0][1]], -kv[1], kv[0][2]))])
    D.p("\nChain image types, in order (board images; files):")
    orow = []
    for g in G:
        L = sorted(((n, ch) for (g2, o, ch), n in c.items() if g2 == g and o == "board-image"), key=lambda t: (-t[0], t[1]))
        if L: orow.append([g, f"{L[0][1]} ({L[0][0]})", ", ".join(f"{ch} ({n})" for n, ch in L[1:]) or "–"])
    D.t(["Generation", "Most common", "Other orders"], orow)
    byL = collections.defaultdict(list)
    for x in rows: byL[x["legacy"]].append(x)
    multi = {L: xs for L, xs in byL.items() if len(xs) > 1}
    diff = {L: xs for L, xs in multi.items() if len({(x["ri"], x["size"]) for x in xs}) > 1}
    wv = [("legacy images in more than one file", len(multi)), ("files of these legacy images", sum(len(v) for v in multi.values())),
          ("of these legacy images: container kind differs", sum(1 for xs in multi.values() if len({x["container"] for x in xs}) > 1)),
          ("of these legacy images: chain image types differ", sum(1 for xs in multi.values() if len({x["chain"] for x in xs}) > 1)),
          ("of these legacy images: origin differs", sum(1 for xs in multi.values() if len({x["origin"] for x in xs}) > 1)),
          ("of these legacy images: RI presence or declared size differs", len(diff))]
    tsv(f"{out}/wrapper_variants.tsv", ["count", "n"], wv)
    D.p("\nWrapper variants (several files, one legacy image):"); D.t(["Count", "n"], wv)
    D.p("\nLegacy images whose files differ in RI presence or declared size:")
    D.t(["Image", "Name", "BIOS", "Origin", "Container", "Chain", "RI", "Declared size"],
        [(x["image"], x["name"], x["bios"], x["origin"], x["container"], x["chain"], x["ri"], x["size"] or "-") for L in sorted(diff) for x in sorted(diff[L], key=lambda x: (ORANK[x["origin"]], x["size"]))])
    D.h("4. What update packages and system-firmware copies leave out")
    chips = {x["chip"] for x in rows if x["origin"] == "board-image" and x["ri"]}
    c = collections.defaultdict(collections.Counter)
    for x in rows:
        if x["chip"] not in chips: continue
        k = c[x["origin"]]; k["files"] += 1; k["ri"] += x["ri"]; k["efi"] += "EFI" in x["chain"].split("+"); k["ifr"] += x["ifr"]
    lrows = [(o, c[o]["files"], c[o]["ri"], c[o]["efi"], c[o]["ifr"]) for o in sorted(c, key=ORANK.get)]
    tsv(f"{out}/left_out.tsv", ["origin", "files", "with_ri", "with_efi_image", "with_ifr_prefix"], lrows)
    D.p("For chips with at least one board image with an RI record (files):")
    D.t(["Origin", "Files", "With RI record", "With EFI image", "With IFR prefix"], lrows)
    D.p("\nUpdate packages:")
    D.t(["Image", "Name", "BIOS", "Container", "Chain", "RI", "Declared size"],
        [(x["image"], x["name"], x["bios"], x["container"], x["chain"], x["ri"], x["size"] or "-") for x in sorted(rows, key=lambda x: (x["name"], x["image"])) if x["origin"] == "update-package"])
    D.write(f"{out}/tables.md")

# ---------------------------------------------------------------- command

STUDIES = {"1": study1, "2": study2, "3": study3, "4": study4, "5": study5}

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    pos, man, out, which, fig, it = [], [], None, "all", True, iter(argv)
    for a in it:
        if a == "--manifest": man.append(next(it, None))
        elif a == "--out": out = next(it, None)
        elif a == "--study": which = next(it, None)
        elif a == "--no-figure": fig = False
        elif a == "--include-identity-conflicts": pass
        else: pos.append(a)
    if len(pos) != 1 or not out or None in man or which not in ("all", *STUDIES):
        print(__doc__); return 2
    info, refused, ignored = load_study_manifests(man)
    for i, (m, why) in enumerate(refused):
        print(f"manifest {man.index(m) + 1} (in --manifest order) refused: {why}", file=sys.stderr)
    if refused: return 1
    C = Corpus(_records(pos[0]), info, include_identity_conflicts="--include-identity-conflicts" in argv)
    os.makedirs(out, exist_ok=True)
    method(C, out)
    for k in sorted(STUDIES) if which == "all" else [which]:
        d = os.path.join(out, f"study{k}"); os.makedirs(d, exist_ok=True)
        STUDIES[k](C, d, fig)
    named = sum(1 for r in C.R if r["sha256"] in info)
    print(f"{len(C.R)} distinct files, {named} named in a manifest ({ignored} manifest rows without a SHA-256 ignored); "
          f"{len(C.reps())} legacy images used")
    return 0

if __name__ == "__main__":
    sys.exit(main())
