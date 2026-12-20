"""P-state 4.0 "domain identity" layer: which public clock domain each clock index of a P-state 4.0
header maps to, under a named driver interpretation.

Two driver interpretations are kept apart, each with its own table and evidence keys:

  r580-178.04  Static reading (read-only Ghidra) of the 580.178.04 nv-kernel object: the selector
               table at 0x05d68be0 (blocks type 1, 3 and 4, stride 0xc4, 12-byte entries:
               key/index byte, id byte, u16 zero, public mask dword, extra dword), the lookup
               _nv000177rm (0x063eedb0) which addresses entry `key` directly and requires the
               stored byte at entry+0 to equal `key`, the header reader _nv000301rm (0x063ef030),
               and the domain-object builder _nv000185rm (0x063f2640) that walks the order field.
               Block type 1 in 580 holds ten entries (keys 0,1,3,4,5,6,7,8,10,11; slots 10 and 11
               zero), so direct indexing resolves only keys 0 and 1; keys 2..11 fail
               (stored_key_mismatch, status 0x1f) and _nv000185rm skips them silently.

  r470         The R470 (470.256.02) P-state 4.0 reader already in vbioslab/kepler.py (CLOCK_LISTS,
               pstate40_r470): selector -> clock list, clock entry k -> API domain at position k,
               no stored key/index byte and no block lookup.

The result keeps the raw representation, the walked order, per-position rows and the two public
list views (all walked domains, present-only). Driver interpretation is an argument
(`interpretation`), never silently chosen; `status` names the cases the r580-178.04 rule cannot
handle. Domain names are the three the existing kepler.py cites (MCLK 0x10, GPC2CLK 0x1000,
SYS2CLK 0x8000); other masks stay hex.
"""
from container import u32

R580 = "r580-178.04"
R470 = "r470"
INTERPRETATIONS = (R580, R470)
IND_KEYS = ("pstate40-domains", "pstate40-names")

# 580.178.04 block table at 0x05d68be0: type -> (max entries, [(key, id, mask, extra) per populated
# slot]). Slots past the populated entries are zero bytes in the object. The stored key byte is not
# equal to the slot position after slot 1 in block type 1.
BLOCKS_R580 = {
    1: {"max": 12, "slots": [
        (0, 0x0f, 0x8000, 0xffffffff), (1, 0x10, 0x10000, 0xffffffff), (3, 0x0d, 0x1000, 1),
        (4, 0x15, 0x2000, 0xffffffff), (5, 0x05, 0x10, 4), (6, 0x14, 0x100000, 8),
        (7, 0x07, 0x40, 0xffffffff), (8, 0x06, 0x20, 0xffffffff), (10, 0x13, 0x80000, 0xffffffff),
        (11, 0x0e, 0x4000, 0xffffffff)]},
    3: {"max": 9, "slots": [
        (0, 0x0d, 0x1000, 1), (1, 0x0e, 0x4000, 0xffffffff), (2, 0x15, 0x2000, 0xffffffff),
        (3, 0x05, 0x10, 4), (4, 0x0f, 0x8000, 0xffffffff), (5, 0x10, 0x10000, 0xffffffff),
        (6, 0x14, 0x100000, 8), (7, 0x13, 0x80000, 0xffffffff), (8, 0x07, 0x40, 0xffffffff)]},
    4: {"max": 8, "slots": [
        (0, 0x0d, 0x1000, 1), (1, 0x0e, 0x4000, 0xffffffff), (2, 0x05, 0x10, 4),
        (3, 0x0f, 0x8000, 0xffffffff), (4, 0x10, 0x10000, 0xffffffff), (5, 0x14, 0x100000, 8),
        (6, 0x13, 0x80000, 0xffffffff), (7, 0x07, 0x40, 0xffffffff)]},
}

# Public domain names as the existing kepler.py cites them (nvdriver master gsp_clk_offset.rs for MCLK;
# master gpu.rs GP100_* for GPC2CLK and SYS2CLK); other masks stay hex.
DOMAIN_NAMES = {0x10: "MCLK", 0x1000: "GPC2CLK", 0x8000: "SYS2CLK"}

# The R470 clock lists (470.256.02, R470_LISTS): selector -> API domain of clock entry k. Kept here
# as data so this module has no import cycle with kepler.py/tables.py; tests check it equals R470_LISTS.
R470_LISTS = {
    1: (0x8000, 0x10000, 0x20000, 0x1000, 0x2000, 0x10, 0x100000, 0x40, 0x20, 0x800, 0x80000, 0x4000),
    3: (0x1000, 0x4000, 0x2000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40),
    4: (0x1000, 0x4000, 0x10, 0x8000, 0x10000, 0x100000, 0x80000, 0x40)}


def name_of(mask):
    return DOMAIN_NAMES.get(mask)


def lookup_r580(selector, key):
    """The 580.178.04 _nv000177rm lookup for (selector, key): (ok, (id, mask, extra), reason). The
    lookup takes the type in ESI and the key in EDI, refuses types other than 1, 3, 4 with 0x1f,
    refuses key >= max with 0x1f, then indexes the block's slot `key` and requires the stored byte
    at entry+0 to equal `key` (0x1301100 and 0x1f otherwise). id == 0 and mask == 0 are refusals too
    (the object builder requests id and extra, mask NULL)."""
    blk = BLOCKS_R580.get(selector)
    if blk is None:
        return False, None, "selector_no_block"
    if key >= blk["max"]:
        return False, None, "key_ge_block_size"
    slots = blk["slots"]
    if key >= len(slots):
        return False, None, "stored_key_mismatch"
    k, ident, mask, extra = slots[key]
    if k != key:
        return False, None, "stored_key_mismatch"
    if ident == 0:
        return False, None, "id_zero"
    if mask == 0:
        return False, None, "mask_zero"
    return True, (ident, mask, extra), None


def lookup_r470(selector, key):
    """The R470 reading (R470_LISTS): clock entry k -> API domain at position k of the
    list, no stored key byte and no block lookup (the R470 size bounds are handled by the caller)."""
    lst = R470_LISTS.get(selector)
    if lst is None:
        return False, None, "selector_no_block"
    if key >= len(lst):
        return False, None, "key_ge_block_size"
    return True, (None, lst[key], None), None


def block_size(selector, interpretation):
    if interpretation == R580:
        blk = BLOCKS_R580.get(selector)
        return blk["max"] if blk else None
    lst = R470_LISTS.get(selector)
    return len(lst) if lst else None


def _sec(status, key, interp, evidence=None, **fields):
    out = {"status": status, "evidence": list(evidence) if evidence is not None else [key], "interpretation": interp}
    out.update(fields)
    return out


def pstate40_domains(b, a, interpretation=R580):
    """The domain-identity layer for the P-state 4.0 table at file offset `a`.

    `interpretation` is "r580-178.04" (the static 580.178.04 rule: selector table, order field,
    direct key lookup) or "r470" (the existing kepler.py reader: selector -> clock list by
    position). The result is a section dict whose `status` is one of:

      ok                        all walked positions resolved
      partial_key_fail          some walked positions failed lookup (e.g. the selector-1 sparse block)
      key_fail                  every walked position failed lookup
      selector_no_block         selector has no block in this interpretation (type 2, type 0, ...)
      header_too_small          header size below the minimum (0x1b for 580, 27 bytes for R470)
      unsupported / truncated / absent   version is not 0x40 / header past the file / pointer outside

    The two interpretations are never merged: the table and the lookup rules of the named driver
    are the only ones applied, and `interpretation` is echoed in the result.
    """
    if interpretation not in INTERPRETATIONS:
        raise ValueError("interpretation must be one of %s, not %r" % (", ".join(INTERPRETATIONS), interpretation))
    ev_key = "r580-pstate40" if interpretation == R580 else "r470-pstate40"
    ind_keys = list(IND_KEYS)
    key = ev_key
    if b is None or not 0 <= a < len(b):
        return _sec("absent", key, interpretation, evidence=[key] + ind_keys, reason="pointer outside the file")
    v = b[a]
    if v != 0x40:
        return _sec("unsupported", key, interpretation, evidence=[key] + ind_keys, version=v,
                    reason="P-state table version 0x%02x, not 0x40 (this layer is P-state 4.0 only)" % v)
    if a + 0x1b > len(b):
        return _sec("truncated", key, interpretation, evidence=[key] + ind_keys, version=v,
                    reason="header end 0x1b is past the end of the file")
    d7 = u32(b, a + 7)
    order_bytes = list(b[a + 0x13:a + 0x1b])
    q = int.from_bytes(bytes(order_bytes), "little")
    nibbles = [(q >> (4 * i)) & 0xf for i in range(16)]
    hs, cc = b[a + 1], b[a + 4]
    sel, pmask = d7 & 0xff, (d7 >> 8) & 0xffff
    raw = {"header_size": hs, "dword7": d7, "order_bytes": order_bytes, "selector": sel,
           "presence_mask": pmask, "order_nibbles": nibbles, "clock_count": cc, "entry_count": b[a + 5]}
    out = _sec("ok", key, interpretation, version=v, representation=raw,
               evidence=[key] + [x for x in ind_keys if x not in (key,)], evidence_by_field={
        "representation.header_size": [key], "representation.dword7": [key],
        "representation.order_bytes": [key], "selector": [key], "presence_mask": [key],
        "order_nibbles": [key], "positions": [key], "public_order": [key], "public_or": [key],
        "present_order": [key], "present_or": [key]})
    minimum = 0x1b if interpretation == R580 else 27
    if hs < minimum:
        out.update(status="header_too_small", selector=sel, presence_mask=pmask, order_linear=None,
                   reason="header size 0x%02x is below the minimum 0x%02x" % (hs, minimum),
                   order={"walked_count": 0, "nibbles": [], "capped": False, "block_size": None,
                          "clock_count": cc, "linear": None},
                   positions=[], public_order=[], public_or=0, present_order=[], present_or=0,
                   extra_order=[], internal_ids=[], failed_lookups=[], lookup_failed_count=0)
        return out
    bmax = block_size(sel, interpretation)
    out["block_size"] = bmax
    out["clock_count"] = cc
    out["clock_count_above_block"] = bool(bmax is not None and cc > bmax)
    if bmax is None:
        known = sorted(BLOCKS_R580 if interpretation == R580 else R470_LISTS)
        out.update(status="selector_no_block", selector=sel, presence_mask=pmask, order_linear=None,
                   reason="selector %d has no block in %s (blocks: %s)" % (sel, interpretation, ", ".join(map(str, known))),
                   order={"walked_count": 0, "nibbles": [], "capped": False, "block_size": None,
                          "clock_count": cc, "linear": None},
                   positions=[], public_order=[], public_or=0, present_order=[], present_or=0,
                   extra_order=[], internal_ids=[], failed_lookups=[], lookup_failed_count=0)
        return out
    walked = min(cc, bmax)
    out["order"] = {"walked_count": walked, "nibbles": nibbles[:walked], "block_size": bmax,
                    "clock_count": cc, "capped": cc > bmax, "linear": nibbles[:walked] == list(range(walked))}
    out["order_linear"] = out["order"]["linear"]
    out["selector"], out["presence_mask"] = sel, pmask
    positions, failed = [], []
    lookup = lookup_r580 if interpretation == R580 else lookup_r470
    for i in range(walked):
        k = nibbles[i]
        ok, ent, why = lookup(sel, k)
        row = {"position": i, "clock_index": k, "present": bool(pmask >> k & 1)}
        if ok:
            ident, mask, extra = ent
            row.update(internal_id=ident, public_mask=mask, domain_name=name_of(mask), extra=extra, lookup="ok")
        else:
            row.update(internal_id=None, public_mask=None, domain_name=None, extra=None, lookup=why)
            failed.append({"position": i, "clock_index": k, "reason": why})
        positions.append(row)
    out["positions"] = positions
    out["failed_lookups"] = failed
    out["lookup_failed_count"] = len(failed)
    ok_rows = [r for r in positions if r["lookup"] == "ok"]
    out["public_order"] = [r["public_mask"] for r in ok_rows]
    out["present_order"] = [r["public_mask"] for r in ok_rows if r["present"]]
    or_all = or_present = 0
    for r in ok_rows:
        or_all |= r["public_mask"]
        if r["present"]:
            or_present |= r["public_mask"]
    out["public_or"], out["present_or"] = or_all, or_present
    out["extra_order"] = [r["extra"] for r in ok_rows]
    out["internal_ids"] = [r["internal_id"] for r in ok_rows]
    out["present_clear_count"] = sum(1 for r in positions if not r["present"])
    out["extra_facts"] = ("extra is 1 on id 0x0d (mask 0x1000), 4 on id 0x05 (mask 0x10) and 8 on "
                          "id 0x14 (mask 0x100000), 0xffffffff otherwise; its meaning is not established")
    if cc > bmax:
        out["capped_note"] = ("clock count %d is above the block size %d: %d nibbles walked (min)"
                              % (cc, bmax, walked))
    if failed:
        out["status"] = "partial_key_fail" if ok_rows else "key_fail"
    if interpretation == R580:
        strk = [e[0] for e in BLOCKS_R580[sel]["slots"]]
        out["stored_keys"] = strk
        out["unreachable_keys"] = [k for k in strk if k >= len(strk) or strk[k] != k]
    return out


def r580_selector_summary():
    """The static 580.178.04 selector table as data: {selector: {max, stored_keys, reachable_keys,
    unreachable_keys}}. Used by docs and tests; no image bytes."""
    out = {}
    for sel, blk in sorted(BLOCKS_R580.items()):
        strk = [e[0] for e in blk["slots"]]
        reach = [k for k in range(blk["max"]) if lookup_r580(sel, k)[0]]
        out[sel] = {"max": blk["max"], "stored_keys": strk, "reachable_keys": reach,
                    "unreachable_keys": [k for k in strk if k not in reach]}
    return out


def main(argv=None):
    """python3 -m vbioslab pstate40-domains FILE [--interpretation r580-178.04|r470] [--json]

    Prints the domain-identity section of FILE's P-state 4.0 table under the named driver
    interpretation (default r580-178.04; stated in the output). Needs no corpus index."""
    import json, sys
    argv = list(sys.argv[1:] if argv is None else argv)
    interp, as_json, path = R580, False, None
    it = iter(argv)
    for arg in it:
        if arg == "--interpretation":
            interp = next(it, None)
        elif arg == "--json":
            as_json = True
        elif path is None:
            path = arg
        else:
            print(__doc__); return 2
    if path is None or interp not in INTERPRETATIONS:
        print("usage: vbios-lab pstate40-domains FILE [--interpretation %s] [--json]" % "|".join(INTERPRETATIONS))
        return 2
    import inventory
    with open(path, "rb") as stream:
        b = stream.read(inventory.MAX_FILE + 1)
    r = inventory.describe_bytes(b, path)
    ps = (r.get("decoded") or {}).get("pstate") or {}
    if not ps:
        print("no P-state section (%s)" % ("no NVIDIA image" if not r.get("nvidia") else "no P-state pointer"), file=sys.stderr)
        return 1
    if ps.get("status") == "unsupported":
        print("P-state table version 0x%02x: this layer is P-state 4.0 only" % ps.get("version", 0), file=sys.stderr)
        return 1
    rel = ps.get("rel")
    dom = pstate40_domains(b, r["prefix_bytes"] + rel, interp) if isinstance(rel, int) else _sec(
        "absent", "r580-pstate40" if interp == R580 else "r470-pstate40", interp, reason="no P-state pointer")
    out = {"path": path, "device": r.get("device"), "identity_conflict": bool(r.get("identity_conflict")),
           "pstate_version": ps.get("version"), "domains": dom}
    if as_json:
        print(json.dumps(out, indent=1))
        return 0
    rd = dom.get("representation") or {}
    print("device %s  interpretation %s  status %s" % (r.get("device"), interp, dom.get("status")))
    if "selector" in rd:
        print("header size %d  dword7 0x%08x  selector %d  presence mask 0x%04x  order bytes %s" % (
            rd["header_size"], rd["dword7"], rd["selector"], rd["presence_mask"],
            " ".join("%02x" % x for x in rd["order_bytes"])))
    od = dom.get("order") or {}
    if od.get("nibbles"):
        print("order walked %d nibbles: %s%s" % (od["walked_count"], " ".join("%x" % n for n in od["nibbles"]),
                                                 "  (clock count above block: %s)" % dom.get("clock_count_above_block")
                                                 if dom.get("clock_count_above_block") else ""))
    for r_ in dom.get("positions") or []:
        m = r_.get("public_mask")
        print("  pos %d clock index %d  %s  %s" % (
            r_["position"], r_["clock_index"], "present" if r_["present"] else "ABSENT",
            ("id %s  mask %s%s  extra %s" % ("0x%02x" % r_["internal_id"] if r_.get("internal_id") is not None else "(none in r470)",
                                            "0x%x" % m if m is not None else "-",
                                            " (%s)" % r_["domain_name"] if r_.get("domain_name") else "",
                                            "0x%08x" % r_["extra"] if r_.get("extra") is not None else "(none)"))
             if r_["lookup"] == "ok" else "lookup failed: " + r_["lookup"]))
    print("public order: %s  OR 0x%x" % (" ".join("0x%x" % m for m in dom.get("public_order") or []) or "-", dom.get("public_or", 0)))
    print("present only: %s  OR 0x%x" % (" ".join("0x%x" % m for m in dom.get("present_order") or []) or "-", dom.get("present_or", 0)))
    if dom.get("reason"):
        print("reason: " + dom["reason"])
    if dom.get("capped_note"):
        print("note: " + dom["capped_note"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
