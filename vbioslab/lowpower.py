"""Idle and PCIe power tables behind BIT 'P' version 2 on Pascal and Volta: the Low Power Index table (P+0x74), the PCIe tables
(P+0x78, P+0x7c), and the tables of the graphics (P+0x80), memory (P+0x84) and GC6 (P+0x8c) idle features. Each P-state names one row of the
index, and the index names one row in each of the other tables (docs/low-power.md).

Versions, sizes and bit positions follow the stock 580.178.04 parsers (evidence.py "lpwr-*" keys). Names are from NVIDIA's nvgpu where it
has the field, or from the register that stock writes. Everything else stays in `unknown`.
"""
from container import u16
from evidence import section, unsupported
from therm import _end, head, rows

MAX_ROWS = 5                                    # stock refuses a larger count in each of these tables
LINK_WIDTH = {1: 1, 2: 2, 3: 4, 4: 8, 5: 12, 6: 16}


def _ref(v):
    return None if v == 0xff else v

def _bits(v, known, top):
    """[[bit, value]] of the bits below `top` that have no name."""
    return [[k, v >> k & 1] for k in range(top) if k not in known]

def _ltr(value, scale):
    """A PCIe latency (value x 32^scale ns), or None for a scale that PCI Express does not define."""
    return value << 5 * scale if scale < 6 else None

def _open(b, a, key, headers, entry_ok, versions=(0x10,)):
    """(header fields, None) or (None, the section that says why not)."""
    h = head(b, a, key)
    if isinstance(h, dict):
        return None, h
    v, hs, es, n = h
    hdr = {"header_size": hs, "entry_size": es, "entry_count": n}
    if v not in versions:
        return None, unsupported([key], "version 0x%02x (only %s)" % (v, ", ".join("0x%02x" % x for x in versions)), version=v)
    why = ("header size %d" % hs if not headers(hs) else "entry size %d" % es if n and not entry_ok(es) else
           "%d rows (stock: at most %d)" % (n, MAX_ROWS) if n > MAX_ROWS else None)
    if why:
        return None, section("refused", [key], version=v, header=hdr, reason=why)
    if not _end(b, a, hs):
        return None, section("truncated", [key], version=v, header=hdr)
    return dict(hdr, version=v), None

def _close(b, a, key, hdr, fmt, one, **more):
    v = hdr.pop("version")
    ents, status = rows(b, a, hdr["header_size"], hdr["entry_size"], hdr["entry_count"], key, fmt, one)
    return section(status, [key], version=v, header=hdr, entries=ents, **more)

def index(b, a):
    """P+0x74: for each row, the row to use in the other tables."""
    hdr, bad = _open(b, a, "lpwr-index", lambda hs: hs >= 6, lambda es: es >= 5)
    if bad:
        return bad
    hdr["base_sampling_period"] = u16(b, a + 4)
    es = hdr["entry_size"]

    def one(i, e):
        return {"pcie": _ref(e[0]), "graphics": _ref(e[1]), "memory": _ref(e[2]), "deep_idle": _ref(e[3]), "gc6": _ref(e[4]),
                "unknown": [[k, 1, e[k]] for k in range(5, es)]}
    return _close(b, a, "lpwr-index", hdr, "%db" % es, one)

def pcie(b, a):
    """P+0x78: PCI Express power settings."""
    hdr, bad = _open(b, a, "lpwr-pcie", lambda hs: hs >= 5, lambda es: es >= 12, (0x10, 0x11))
    if bad:
        return bad
    hdr["default_index"] = _ref(b[a + 4])
    hdr["unknown"] = [[k, 1, b[a + k]] for k in range(5, hdr["header_size"])]

    def one(i, e):
        f, t, w = e[0], e[4], e[8]
        return {"enabled": bool(f & 1), "aspm_l0s": bool(f & 2), "aspm_l1": bool(f & 4), "ltr_override": bool(f & 0x100),
                "ltr_snoop_ns": _ltr(t & 0x3ff, t >> 10 & 7), "ltr_no_snoop_ns": _ltr(t >> 13 & 0x3ff, t >> 23 & 7),
                "link_width": LINK_WIDTH.get(w & 7),
                "register_0x8b900": {"25:16": w >> 3 & 0x3ff, "31:28": w >> 13 & 0xf, "27:26": w >> 17 & 3},
                "unknown": _bits(f, (0, 1, 2, 8), 11)}
    return _close(b, a, "lpwr-pcie", hdr, "3d", one)

def pcie_host(b, a):
    """P+0x7c: PCI Express settings for one host bridge in each row. The PMU firmware uses it; the driver only copies it."""
    hdr, bad = _open(b, a, "lpwr-pcie-host", lambda hs: hs >= 4, lambda es: es >= 12)
    if bad:
        return bad

    def one(i, e):
        t = e[8]
        used = bool(e[0] or e[2])
        return {"used": used, "host_bridge": "%04x:%04x" % (e[2], e[0]) if used else None,
                "presets": [{"preset": e[k] & 0xf, "hint": e[k] >> 4 & 7} for k in (4, 5, 6, 7)],
                "latency_ns": [_ltr(t & 0x3ff, t >> 10 & 7), _ltr(t >> 13 & 0x3ff, t >> 23 & 7)],
                "unknown": [[12, 1, e[12]]] if 12 in e else []}
    return _close(b, a, "lpwr-pcie-host", hdr, "2w4b1d1b" if hdr["entry_size"] >= 13 else "2w4b1d", one)

def graphics(b, a):
    """P+0x80: switch off parts of the graphics engine when it has no work."""
    hdr, bad = _open(b, a, "lpwr-gr", lambda hs: hs in (8, 10, 12), lambda es: es >= 4)
    if bad:
        return bad
    hs = hdr["header_size"]
    hdr.update(default_index=_ref(b[a + 4]), idle_threshold_us=u16(b, a + 5) * 10, adaptive_multiplier=b[a + 7],
               unknown=[[k, 1, b[a + k]] for k in range(8, hs)])

    def one(i, e):
        return {"enabled": bool(e[0] & 1), "rail_gating": bool(e[0] & 0x11 == 0x11),
                "unknown": _bits(e[0], (0, 4), 9) + [[k, 1, e[k]] for k in e if k]}
    es = hdr["entry_size"]
    return _close(b, a, "lpwr-gr", hdr, "1d%db" % (es - 4) if es > 4 else "1d", one)

def memory(b, a):
    """P+0x84: put the memory system to sleep when nothing uses it."""
    hdr, bad = _open(b, a, "lpwr-ms", lambda hs: hs >= 7, lambda es: es in (8, 9, 15, 16))
    if bad:
        return bad
    hdr.update(default_index=_ref(b[a + 4]), idle_threshold_us=u16(b, a + 5) * 10,
               unknown=[[k, 1, b[a + k]] for k in range(7, hdr["header_size"])])

    def one(i, e):
        on = e[0] & 1
        return {"enabled": bool(on), "self_refresh": bool(on and e[0] & 4), "clock_gating": bool(on and e[0] & 8),
                "rail_gating": bool(on and e[0] & 0x20),
                "dynamic_current_logic": None if e[4] == 0xffff else e[4], "dynamic_current_sram": None if e[6] == 0xffff else e[6],
                "unknown": _bits(e[0], (0, 2, 3, 5), 14) + [[k, 1, e[k]] for k in e if k > 7]}
    es = hdr["entry_size"]
    return _close(b, a, "lpwr-ms", hdr, "1d2w%db" % (es - 8) if es > 8 else "1d2w", one)

def gc6(b, a):
    """P+0x8c: the GC6 state (the GPU is off, the memory keeps its data)."""
    hdr, bad = _open(b, a, "lpwr-gc6", lambda hs: hs in (5, 10, 0x3a), lambda es: es >= 4)
    if bad:
        return bad
    hdr.update(default_index=_ref(b[a + 4]), unknown=[[k, 1, b[a + k]] for k in range(5, hdr["header_size"])])

    def one(i, e):
        return {"enabled": bool(e[0] & 1), "unknown": _bits(e[0], (0,), 6)}
    return _close(b, a, "lpwr-gc6", hdr, "1d", one)

def of_pstates(pstates, out):
    """[{pstate, pcie, graphics, memory, gc6}]: what each P-state allows, through its row of the index. None when a table is absent."""
    table = {k: {e["index"]: e for e in (out.get(n) or {}).get("entries") or []} if (out.get(n) or {}).get("status") == "decoded" else {}
             for k, n in (("index", "lpwr_index"), ("pcie", "lpwr_pcie"), ("graphics", "lpwr_graphics"), ("memory", "lpwr_memory"), ("gc6", "lpwr_gc6"))}
    res = []
    for p in (pstates or {}).get("entries") or []:
        row = table["index"].get(p.get("lpwr_index")) if p.get("pstate") is not None else None
        if row is None:
            continue
        r = {"pstate": p["pstate"], "lpwr_index": p["lpwr_index"]}
        for k in ("pcie", "graphics", "memory", "gc6"):
            e = table[k].get(row[k])
            r[k] = e and {n: v for n, v in e.items() if n not in ("index", "unknown", "register_0x8b900")}
        res.append(r)
    return res
