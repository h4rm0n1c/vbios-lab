"""Identity conflicts: two kinds of contradiction between a PCI id and the structures of an image, as found in one corpus.

PCI ids stay the claimed identity; `conflict()` never changes the inferred chip or generation.

What is flagged, and nothing else:

1. A Pascal PCI id on an image whose P-state table is version 0x40 with a BIT 'P' v2 token of size 0x30 or 0x44.
   Pascal images carry a version 0x50 P-state table. In the corpus this names seven images (GP106 and GP107 ids).
   The corpus index contains 19 images of the same outer shape that are not flagged.
2. A Kepler PCI id on an image whose P-state table is version 0x35 with a BIT 'P' v1 token of size 0x19. In the
   corpus this names one image (a GK110 id).

Both need a checksum-valid BIT directory and the outer shape above (a complete code-type-0 image of length 0xf000
at offset zero, in a file whose first image is at offset zero). A decoded P-state section must agree with the
observed version byte; version 0x35 is not decoded by vbios-lab, and its observed header byte is used as it stands.

This is not a classifier and it is not a corpus profile. There is no per-generation table, no threshold over
sample counts and no rule for any other generation or layout. An image that is not flagged is not thereby shown to
be genuine: raw-IFR files, other image shapes, missing or undecoded P-state tables and every claim other than
these two are not examined.
"""

# The only two contradictions the corpus evidences:
#   claimed generation -> (P-state header version, BIT 'P' token version) -> BIT 'P' token sizes, and what the
#   layout is older than.
CASES = {
    "Pascal": {"pstate_version": 0x40, "bit_p_version": 2, "bit_p_sizes": (0x30, 0x44), "structure": "pre-Pascal",
               "pstate_decoded": True,
               "note": "Pascal images carry a version 0x50 P-state table"},
    "Kepler": {"pstate_version": 0x35, "bit_p_version": 1, "bit_p_sizes": (0x19,), "structure": "pre-Kepler",
               "pstate_decoded": False,
               "note": "Kepler images carry a version 0x40 P-state table"},
}

SHAPE = "complete 61 KiB legacy image at offset 0"


def _observed(r):
    """(P-state header version, BIT 'P' token version, size) from validated BIT/P-state markers, or None."""
    bit = r.get("bit") or {}
    if bit.get("checksum_valid") is not True:
        return None
    p = next((token for token in bit.get("tokens", []) if token.get("id") == "P"), None)
    if p is None:
        return None
    pstate = ((r.get("observed") or {}).get("P") or {}).get("tables", {}).get("0x00")
    if not pstate or not isinstance(pstate.get("version"), int):
        return None
    return pstate["version"], p.get("version"), p.get("size")


def conflict(r):
    """Return a description of the contradiction, or None. None is not a statement that the image is genuine."""
    inferred = r.get("inferred") or {}
    claimed = inferred.get("generation")
    case = CASES.get(claimed)
    if not case:
        return None
    images = r.get("images") or []
    if (r.get("file_kind") != "image-at-0" or not images
            or images[0].get("code_type") != 0 or images[0].get("rel") != 0
            or images[0].get("length") != 0xf000 or images[0].get("complete") is not True):
        return None
    observed = _observed(r)
    if observed is None:
        return None
    version, bit_p_version, bit_p_size = observed
    if (version, bit_p_version) != (case["pstate_version"], case["bit_p_version"]) or bit_p_size not in case["bit_p_sizes"]:
        return None
    state = (r.get("decoded") or {}).get("pstate") or {}
    if case["pstate_decoded"]:
        # A decoded section must agree with the observed first table byte.
        if state.get("status") != "decoded" or state.get("version") != version:
            return None
    elif state.get("status") != "unsupported":
        return None
    return {
        "status": "conflict",
        "claimed_family": inferred.get("family"),
        "claimed_generation": claimed,
        "structural_generation": case["structure"],
        "structure_signature": {"pstate_header_version": version, "bit_p_version": bit_p_version,
                                 "bit_p_size": bit_p_size},
        "evidence": [f"observed P-state header v0x{version:02x} ({case['note']})",
                     f"BIT P v{bit_p_version} size 0x{bit_p_size:x}",
                     "checksum-valid BIT directory", SHAPE],
        "reason": f"A {claimed} PCI id on an image with a {case['structure']} P-state/BIT 'P' layout. "
                  "One of two contradictions evidenced in the corpus; not a general test.",
    }


def partition(records):
    """Return ([non-conflicts], [conflicts]) without mutating inventory records."""
    conflicts, other = [], []
    for record in records:
        (conflicts if conflict(record) else other).append(record)
    return other, conflicts
