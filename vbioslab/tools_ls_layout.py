"""MCP bindings for LS layout descriptors and overlay comparisons."""
import hashlib
import ls_layout


def fw_layout(chip=None, image=None, descriptor=None, source="stock", layout="auto", descriptor_file=None):
    if source == "stock":
        if not chip or not (descriptor or image):
            raise ValueError("stock fw_layout requires chip and descriptor (or image selector)")
        result = ls_layout.stock(chip, descriptor or image)
    elif source == "split":
        if not descriptor_file:
            raise ValueError("split fw_layout requires descriptor_file")
        from pathlib import Path
        path = Path(descriptor_file)
        data = path.read_bytes()
        result = ls_layout.decode(data, layout, source="linux-firmware split descriptor", name=path.name)
        result["chip"] = chip
    else:
        raise ValueError("source must be stock or split")
    result["evidence_status"] = "decoded"
    result["provenance"] = {"kind": result["source"], "descriptor_sha256": result["sha256"],
                            "descriptor": result.get("descriptor", result.get("name")),
                            "method": "vbioslab.ls_layout; stock uses firmware._stock_records"}
    return result


S = {"type": "string"}
TOOLS = {"fw_layout": (fw_layout,
    "Decode NVIDIA nvfw_ls_desc, nvfw_ls_desc_v1 or nvfw_ls_desc_v2 header fields, IMEM overlay rows and DMEM counts from a stock packed record or linux-firmware split descriptor. layout defaults to auto, which selects a layout only when exactly one matches the record's structure and otherwise raises ValueError naming the candidates (pass layout= to choose); an explicit layout is refused when the record contradicts it. Replies include layout_basis (stock record table, auto, caller and what was checked, or independently verified with the nouveau loader citation for a known Linux-firmware split descriptor) plus descriptor provenance and evidence_status. Read-only. Layout records should be inspected here, not passed to fw_disasm.",
    {"source": {"type": "string", "enum": ["stock", "split"]}, "chip": S, "image": S, "descriptor": S,
     "layout": {"type": "string", "enum": ["auto", "legacy", "v1", "v2"]}, "descriptor_file": S}, [])}
