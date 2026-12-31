"""MCP bindings for bounded stock and VBIOS firmware inspection."""
import firmware

S = {"type": "string"}
I = {"type": ["integer", "string"]}


def fw_list(source="stock", chip=None, image=None):
    if source == "stock":
        if not chip:
            raise ValueError(f"stock source requires chip ({firmware.STOCK_CHIPS})")
        return firmware.stock_list(chip)
    if source == "vbios":
        if not image:
            raise ValueError("vbios source requires image")
        return firmware.vbios_ucodes(image)
    raise ValueError("source must be stock or vbios")


def fw_info(source="stock", image=None, chip=None, ucode=None):
    if source == "stock":
        if not image or not chip:
            raise ValueError("stock fw_info requires chip and image selector")
        return firmware.stock_info(chip, image)
    if source == "vbios":
        ref = image
        if not ref:
            raise ValueError("vbios fw_info requires image (VBIOS path or corpus hash)")
        result = firmware.vbios_ucodes(ref)
        if ucode is not None:
            selector = str(ucode).lower()
            rows = result.get("images", [])
            if selector.startswith("index:") and selector[6:].isdigit():
                hits = [r for r in rows if r.get("index") == int(selector[6:])]
            elif selector.startswith("app:") and selector[4:].isdigit():
                hits = [r for r in rows if r.get("application_id") == int(selector[4:])]
            elif selector.isdigit():
                hits = [r for r in rows if r.get("application_id") == int(selector)]
            else:
                hits = [r for r in rows if selector in (str(r.get("application_id", "")).lower(),
                        str(r.get("application", "")).lower(), str(r.get("descriptor_pointer", "")).lower())]
            if len(hits) != 1:
                raise ValueError(f"ucode selector {ucode!r} matched {len(hits)} table rows")
            result["images"] = hits
            result["count"] = 1
        return result
    raise ValueError("source must be stock or vbios")


def fw_disasm(source="vbios", image=None, chip=None, offset=0, length=64, space="payload"):
    if not image:
        raise ValueError("image is required")
    n = int(length, 0) if isinstance(length, str) else int(length)
    if n > firmware.MAX_DISASM:
        raise ValueError(f"length must be <= {firmware.MAX_DISASM} bytes")
    if source == "stock":
        if not chip:
            raise ValueError("stock disassembly requires chip")
        rows = firmware._stock_records(chip)
        hits = [r for r in rows if image.lower() in (r.get("descriptor", "").lower(), r.get("name", "").lower())]
        if len(hits) == 1 and (hits[0].get("descriptor", "").lower() in firmware.LS_LAYOUT_DESCRIPTORS or
                               "LS layout" in hits[0].get("name", "")):
            raise ValueError("selected record is an LS layout descriptor; use fw_layout for header fields and overlay rows")
        return firmware.stock_disasm(chip, image, offset, n, space)
    if source == "vbios":
        return firmware.disasm_vbios(image, offset, n, space)
    raise ValueError("source must be stock or vbios")


def fw_vbios_ucodes(image=None, census=False, include_identity_conflicts=False, offset=0, limit=20):
    if census and image:
        raise ValueError("give image (one VBIOS's table) or census=true (the whole corpus index), not both: "
                         "the census does not select by image")
    if census:
        import corpuslib
        from mcp_server import require_index
        prov = dict(corpuslib.load_index(require_index())[2])
        warn = corpuslib.check_stamp(prov)
        if warn:
            prov["warning"] = warn
        result = firmware.census_ucodes(include_identity_conflicts)
        result["index"] = prov
        return result
    if include_identity_conflicts:
        raise ValueError("include_identity_conflicts applies to census=true only")
    if not image:
        raise ValueError("give image or set census=true")
    result = firmware.vbios_ucodes(image)
    start, count = int(offset), int(limit)
    if start < 0 or count < 1 or count > 64:
        raise ValueError("offset must be >= 0 and limit must be 1..64")
    rows = result.get("images", [])
    result["images"] = rows[start:start + count]
    result["page"] = {"offset": start, "limit": count, "total": len(rows),
                      "next_offset": start + count if start + count < len(rows) else None}
    return result


def fw_index(chip, image, isa=None):
    """Full-image cached Falcon xref index; addresses are hex payload byte offsets."""
    return firmware.falcon_index(chip, image, isa)


def fw_xref(chip, image, address=None, start=None, end=None, isa=None, space="payload", register=None):
    return firmware.falcon_xref(chip, image, address, start, end, isa, space, register)


TOOLS = {
    "fw_list": (fw_list, "List stock 580.178.04 packed firmware descriptors for GV100/GP104, the PMU image of GM107 to GP108, checked-in GSP boot/booter payloads for TU102/TU116/GA100/GA102, or BIT 'p' Falcon images in one VBIOS. Replies contain metadata and SHA-256 hashes, never firmware bytes.",
                {"source": {"type": "string", "enum": ["stock", "vbios"]}, "chip": S, "image": S}, []),
    "fw_info": (fw_info, "Descriptor metadata for one stock firmware image (select by descriptor hex/name with chip), or Falcon ucode table metadata for a VBIOS. Evidence distinguishes stock-derived nvdriver fields from public BIT 'p' layout.",
                {"source": {"type": "string", "enum": ["stock", "vbios"]}, "image": S, "chip": S, "ucode": S}, ["image"]),
    "fw_disasm": (fw_disasm, "Disassemble a bounded range (maximum 512 bytes) from one extracted stock image or the VBIOS Devinit Falcon image using envytools envydis. Offset and printed PCs are relative to the image payload, or give offset as IMEM with space=imem (stock PMU/SEC2 LS images only); ISA is returned explicitly. Printed call/lcall/lbra targets are IMEM addresses (see address_space); bra targets are payload offsets, except in the absolute form (see address_note). LS layout records are descriptor metadata; use fw_layout.",
                  {"source": {"type": "string", "enum": ["stock", "vbios"]}, "image": S, "chip": S, "offset": I, "length": I,
                   "space": {"type": "string", "enum": ["payload", "imem"]}}, ["image"]),
    "fw_vbios_ucodes": (fw_vbios_ucodes, "List one bounded page of a VBIOS BIT 'p' Falcon ucode table (limit defaults to 20; offset/limit paginate rows), or set census=true to count by family. Census excludes identity conflicts by default and reports the count; set include_identity_conflicts=true to include them.",
                         {"image": S, "census": {"type": "boolean"}, "include_identity_conflicts": {"type": "boolean"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, []),
    "fw_index": (fw_index, "Build/read a sha256-cached static full-image Falcon code index: direct call/branch graph, function starts, DMEM accesses (literal bases resolved within a basic block; unresolved expressions and known base values retained), immediate loads and data words equal to code starts. This describes linear decoding, not observed execution. PCs, targets and functions are hex payload byte offsets; on stock PMU/SEC2 LS images call targets are converted from IMEM with the LS descriptor (address_space); elsewhere the load address is unknown. GP104 defaults explicitly to fuc5; isa may be fuc5 or fuc6.",
                 {"chip": S, "image": S, "isa": S}, ["chip", "image"]),
    "fw_xref": (fw_xref, "Query a static Falcon index for references/constants/data words at an address, or DMEM accesses in [start,end), including unresolved indexed operands with a known base in range. These are decoded static references, not observed execution. address is a code address (payload offset, or IMEM with space=imem) or a DMEM byte address; start/end are DMEM. register (PMU images): the code that reads or writes a BAR0 register such as 0x020330 through its port; 0x10b330 or port 0x1330 names the same one.",
                {"chip": S, "image": S, "address": I, "start": I, "end": I, "isa": S, "register": I,
                 "space": {"type": "string", "enum": ["payload", "imem"]}}, ["chip", "image"]),
}
