"""Read-only stock firmware and VBIOS Falcon ucode inspection helpers.

Stock descriptors are extracted by nvdriver's extract_gv100_firmware.py. VBIOS
BIT 'p' v2 records follow the public envytools layout; GV100 Devinit selection
and image bounds are additionally checked by nvdriver's Rust vbios_devinit parser.
"""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zlib
import json
import re

import pmu_images

ROOT = Path(__file__).resolve().parent
MAX_DISASM = 512
# Layout records and the form of their header: v2 for the PMU images (pmu_images), v1 for SEC2.
LS_LAYOUT_DESCRIPTORS = {**dict.fromkeys(pmu_images.LAYOUTS, "v2"), "0x1153b08": "v1", "0x1153b50": "v1"}
# Stock LS image record -> the layout descriptor record that describes it (same pairs as program_census and fw_dmem).
LS_IMAGE_LAYOUT = {**{(chip, image): pmu_images.IMAGES[image]["layout"] for chip, image in pmu_images.CHIPS.items()},
                   ("GP104", "0x1153af0"): "0x1153b08", ("GV100", "0x1153b38"): "0x1153b50"}
STOCK_CHIPS = (f"GV100/GP104, the PMU image of {'/'.join(c for c in pmu_images.CHIPS if c not in ('GV100', 'GP104'))}, "
               "and checked-in GSP payloads for TU102/TU116/GA100/GA102")
ADDRESS_SPACES = ("payload", "imem")
APP_IDS = {1: "PRE_OS", 4: "DEVINIT", 5: "FWSEC"}
TARGET_IDS = {1: "PMU"}
DESCRIPTOR_FIELDS = ("stored_size", "uncompressed_size", "virtual_entry", "interface_offset",
                     "imem_phys_base", "imem_load_size", "imem_virt_base", "imem_sec_base",
                     "imem_sec_size", "dmem_offset", "dmem_phys_base", "dmem_load_size")


def _config():
    from registers import CONFIG_FILE, _CFG
    return _CFG, CONFIG_FILE


def _cfg_path(env, key):
    cfg, config_file = _config()
    value = os.environ.get(env) or cfg.get(key)
    if not value:
        raise RuntimeError(f"{key} is not configured (set {env} or {key} in {config_file})")
    return Path(os.path.expanduser(value)).resolve()


def _stock_records(chip):
    """Return metadata and private payload buffers from the existing nvdriver extractor."""
    chip = chip.upper()
    if chip in ("TU102", "TU116", "GA100", "GA102"):
        return _gsp_records(chip)
    choices = {"GV100": ("gv100", "gv100.fw"), "GP104": ("gp104-runtime", "gp104-runtime.fw")}
    if chip not in choices:
        if chip in pmu_images.CHIPS:
            return pmu_images.records(chip, _cfg_path("VBIOSLAB_STOCK_OBJECT", "stock_object"))
        raise ValueError(f"stock extraction supports {STOCK_CHIPS}")
    family, outname = choices[chip]
    obj = _cfg_path("VBIOSLAB_STOCK_OBJECT", "stock_object")
    script = _cfg_path("VBIOSLAB_NVDRIVER_SRC", "nvdriver_src") / "tools/extract_gv100_firmware.py"
    if not obj.is_file() or not script.is_file():
        raise RuntimeError(f"stock object or nvdriver extraction tool missing: {obj}, {script}")
    cache = Path(tempfile.gettempdir()) / "vbios-lab-firmware" / hashlib.sha256(obj.read_bytes()).hexdigest() / chip
    out = cache / outname
    manifest = cache / "gv100-manifest.json"
    if not out.is_file() or (chip == "GV100" and not manifest.is_file()):
        cache.mkdir(parents=True, exist_ok=True)
        cmd = ["python3", str(script), "--rm-object", str(obj), "--family", family,
               "--out", str(cache / "gv100.fw"), "--manifest", str(manifest)]
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=300)
    blob = out.read_bytes()
    if blob[:8] != b"NVRSFW01" or len(blob) < 48:
        raise RuntimeError("nvdriver extractor returned an invalid NVRSFW01 container")
    version, count = struct.unpack_from("<II", blob, 8)
    if version != 1 or 48 + 64 * count > len(blob):
        raise RuntimeError("unsupported or truncated NVRSFW01 container")
    rows = []
    for i in range(count):
        off = 48 + i * 64
        descriptor, bundle, tag, decoded_size, stored_size, flags, payload_off, _ = struct.unpack_from("<8I", blob, off)
        stored_sha = blob[off + 32:off + 64].hex()
        payload = blob[payload_off:payload_off + stored_size]
        if len(payload) != stored_size or hashlib.sha256(payload).hexdigest() != stored_sha:
            raise RuntimeError(f"firmware record {i} failed stored-payload hash/bounds check")
        try:
            decoded = zlib.decompress(payload, -15) if flags & 1 else payload
        except zlib.error as e:
            raise RuntimeError(f"firmware descriptor 0x{descriptor:x} failed raw-DEFLATE decode: {e}") from e
        if len(decoded) < decoded_size:
            raise RuntimeError(f"firmware descriptor 0x{descriptor:x} decoded short")
        decoded = decoded[:decoded_size]
        rows.append({"id": f"{descriptor:x}", "name": _stock_name(chip, descriptor, bundle, tag),
                     "chip": chip, "descriptor": f"0x{descriptor:x}", "bundle": f"0x{bundle:x}" if bundle else None,
                     "tag": f"0x{tag:x}" if bundle else None, "decoded_size": decoded_size,
                     "stored_size": stored_size, "flags": f"0x{flags:x}", "stored_sha256": stored_sha,
                     "sha256": hashlib.sha256(decoded).hexdigest(), "_data": decoded,
                     "evidence": "stock-derived: nvdriver/tools/extract_gv100_firmware.py (580.178.04 object hash gate; descriptor()/pack_container())"})
    return rows


def _gsp_records(chip):
    """Read the checked-in 580.178.04 GSP boot payloads and expose their public headers."""
    src = _cfg_path("VBIOSLAB_NVDRIVER_SRC", "nvdriver_src")
    ucode = src / "src/nvidia/src/gpu/ucode"
    family = {"TU102": ("tu10x", "tu102", 4, 0, 0, 0),
              "TU116": ("tu10x", "tu116", 4, 0, 0, 0),
              "GA100": ("ga100", "ga100", 4, 0, 0, 0),
              "GA102": ("ga102", "ga102", 5, 0x1800, 0x800, 0)}[chip]
    bootname, booter, version, codeoff, dataoff, manifestoff = family
    files = [(f"gsp_rm_boot_{bootname}.bin", "GSP-RM RISC-V bootloader", "riscv", "riscv_bootloader"),
             (f"booter_load_{booter}.bin", "SEC2 Booter Load", "fuc6", "hs_booter"),
             (f"booter_unload_{booter}.bin", "SEC2 Booter Unload", "fuc6", "hs_booter")]
    if chip in ("TU102", "TU116"):
        files.append(("falcon_bl_tu102.bin", "GSP Falcon generic bootloader", "fuc6", "falcon_bl"))
    rows = []
    for filename, name, isa, kind in files:
        path = ucode / filename
        if not path.is_file():
            continue
        data = path.read_bytes()
        row = {"id": filename, "name": name, "chip": chip, "file": str(path), "decoded_size": len(data),
               "stored_size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "isa": isa,
               "source_version": "580.178.04", "_data": data,
               "evidence": "nvdriver/src/nvidia/src/gpu/gsp_ucode.rs constants and comments; source payload checked into configured nvdriver_src"}
        if kind == "riscv_bootloader":
            row["descriptor_fields"] = {"descriptor_version": version, "monitor_code_offset": codeoff,
                                         "monitor_data_offset": dataoff, "manifest_offset": manifestoff}
        elif kind == "hs_booter" and len(data) >= 0x3c:
            header = struct.unpack_from("<6I", data, 0)
            hs = struct.unpack_from("<9I", data, header[3])
            row["descriptor_fields"] = {"header_size": header[2], "header_offset": header[3],
                                         "image_offset": header[4], "image_size": header[5],
                                         "signature_offset": hs[0], "signature_size": hs[1],
                                         "patch_location_offset": hs[2], "patch_signature_offset": hs[3],
                                         "patch_metadata_offset": hs[4], "patch_metadata_size": hs[5],
                                         "load_header_offset": hs[7], "load_header_size": hs[8]}
        elif kind == "falcon_bl" and len(data) >= 24:
            vals = struct.unpack_from("<6I", data, 0)
            row["descriptor_fields"] = {"bl_start_tag": vals[0], "dmem_desc_load_offset": vals[1],
                                         "code_size": 0x200, "image_offset": 24}
        rows.append(row)
    if not rows:
        raise RuntimeError(f"no 580.178.04 GSP ucode payloads found in {ucode} for {chip}")
    return rows


def _stock_name(chip, descriptor, bundle, tag):
    known = {
        ("GV100", 0x1143718, 0x23): "PMU LS image",
        ("GV100", 0x1140490, 0x23): "SEC2 LS image",
        ("GV100", 0x1146eb0, 0x23): "NVDEC HS image",
        ("GV100", 0x1146be8, 0x23): "NVDEC HS fallback image",
        ("GV100", 0x1143718, 0x12): "PMU LS layout",
        ("GV100", 0x1140490, 0x12): "SEC2 LS layout",
        ("GV100", 0x1140490, 0x27): "SEC2 LS signature",
        ("GV100", 0x1147220, 0x23): "NVDEC LS image",
        ("GV100", 0x114acd0, 0): "NVENC Falcon image",
        ("GV100", 0x114f3e0, 0x23): "MINION Falcon image",
        ("GP104", 0x1143150, 0x23): "ACR HS image",
        ("GP104", 0x1143150, 0x18): "ACR HS layout",
        ("GP104", 0x11401d8, 0x23): "SEC2 bootloader",
        ("GP104", 0x114f698, 0): "PMU LS image",
        ("GP104", 0x1153af0, 0): "SEC2 WPR image",
        ("GP104", 0x11492f0, 0): "FECS bootloader",
        ("GP104", 0x114a478, 0): "GPCCS image",
        ("GP104", 0x1147148, 0): "NVDEC image",
        ("GV100", 0x114b138, 0): "PMU LS signature",
        ("GV100", 0x1147610, 0): "NVDEC LS signature",
    }
    return known.get((chip, bundle, tag), known.get((chip, descriptor, 0),
                       f"descriptor 0x{descriptor:x} (bundle 0x{bundle:x}, tag 0x{tag:x})" if bundle else f"descriptor 0x{descriptor:x}"))


def public(record):
    """The part of a firmware record that a reply may hold: names that start with "_" hold file bytes and working data."""
    return {k: v for k, v in record.items() if not k.startswith("_")}


def stock_list(chip):
    rows = _stock_records(chip)
    return {"source": "stock", "chip": chip.upper(), "count": len(rows), "images": [public(r) for r in rows]}


def stock_info(chip, image):
    rows = _stock_records(chip)
    hits = [r for r in rows if image.lower() in (r.get("id", "").lower(), r.get("name", "").lower(), r.get("descriptor", "").lower())]
    if len(hits) != 1:
        raise ValueError(f"image selector {image!r} matched {len(hits)} stock descriptors; use an id/descriptor or unique name")
    out = public(hits[0])
    if not out.get("descriptor_fields"):
        out["descriptor_fields"] = {k: hits[0].get(k) for k in ("decoded_size", "stored_size", "flags", "bundle", "tag")}
    related = [r for r in rows if r.get("bundle") and r["bundle"] == hits[0].get("bundle") and r["id"] != hits[0]["id"]]
    if hits[0]["name"] == "PMU LS image":
        related += [r for r in rows if r["name"] == "PMU LS signature"]
    out["related_records"] = [{k: r[k] for k in ("name", "descriptor", "bundle", "tag", "decoded_size", "stored_size", "sha256", "evidence")} for r in related]
    if hits[0].get("descriptor", "").lower() in LS_LAYOUT_DESCRIPTORS or "LS layout" in hits[0].get("name", ""):
        out["falcon_layout"] = "this is an LS layout record; use fw_layout to decode its IMEM rows and DMEM counts"
    elif chip.upper() in ("TU102", "TU116", "GA100", "GA102"):
        out["falcon_layout"] = "see descriptor_fields for the GSP boot/booter layout; VBIOS Falcon descriptors are decoded by fw_vbios_ucodes"
    else:
        out["falcon_layout"] = "IMEM/DMEM segments, app version and boot vectors are not fields of this packed record; use fw_layout for stock LS layout records and fw_vbios_ucodes for VBIOS Falcon descriptors"
    return out


def _base_and_rom(path):
    import container
    raw = Path(path).read_bytes()
    base, kind, ifr = container.locate_base(raw)
    if base is None:
        raise ValueError("file has no located PCI ROM image")
    return raw, base, kind, ifr



def _nvdriver_crosscheck(path, rows, rust_devinit=True):
    """Attach nvdriver's Rust parser results (authoritative for stock GV100 Devinit selection and range checks, and the
    FWSEC descriptor) to the matching rows. Uses the one nvrs bridge cache (nvrs.CACHE); a failure is labelled
    not_available on the row, never only a note."""
    targets = (("devinit", lambda r: r["application_id"] == 4 and r.get("target_id") == 1, "nvdriver_devinit"),
               ("fwsec", lambda r: r["application_id"] in (5, 0x85) and r.get("descriptor_version") in (2, 3),
                "nvdriver_fwsec"))
    for command, match, key in targets:
        try:
            if not rust_devinit:
                raise LookupError("Rust stock parser not requested for corpus census")
            import nvrs
            res = nvrs.run_command(path, command)
            value = res["result"] if command == "devinit" else res
            for row in rows:
                if match(row):
                    row[key] = value
        except Exception as e:
            for row in rows:
                if match(row):
                    row[key + "_note"] = str(e)
                    if rust_devinit:
                        row[key + "_evidence_status"] = "not_available"

def _falcon_table(path, rust_devinit=True):
    import bit
    import catalogue
    import container
    raw, base, kind, ifr = _base_and_rom(path)
    imgs, _notes = container.chain(raw, base)
    exp = container.expansion(raw, base)
    family = catalogue.lookup(imgs[0]["device"]).get("chip") if imgs else "unknown"
    directory = bit.directory(raw, base, exp, len(raw))
    if directory is None:
        return {"path": str(path), "status": "no_bit_header", "images": [], "_raw": raw, "_base": base}
    tok = next((x for x in (directory or {}).get("tokens", []) if x["id"] == "p"), None)
    if not tok or not tok.get("rel"):
        return {"path": str(path), "status": "bit_without_p", "images": [], "_raw": raw, "_base": base}
    # envytools nvbios/p.c: BIT 'p' v2 dword 0 points at Falcon table; table v1 fields follow its public layout.
    p_table = base + tok["rel"]
    pver = tok["version"]
    if pver != 2 or p_table + 4 > len(raw):
        return {"path": str(path), "status": "p_v1_without_falcon_table" if pver == 1 else f"unsupported_p_version_{pver}",
                "p_version": pver, "images": [], "_raw": raw, "_base": base}
    ucode_ptr = struct.unpack_from("<I", raw, p_table)[0]
    table_off = container.resolve(ucode_ptr, exp) + base
    if table_off + 6 > len(raw):
        raise ValueError("BIT 'p' Falcon table header outside file")
    version, hlen, rlen, count, dver, dsize = raw[table_off:table_off + 6]
    if version != 1 or hlen < 6 or rlen < 6 or count > 128 or dsize < 0x30:
        raise ValueError(f"unsupported/malformed Falcon table: version={version}, header={hlen}, row={rlen}, count={count}, descriptor={dsize}")
    rows = []
    for i in range(count):
        ent = table_off + hlen + i * rlen
        if ent + 6 > len(raw):
            raise ValueError(f"Falcon table record {i} outside file")
        app, target = raw[ent], raw[ent + 1]
        desc_ptr = struct.unpack_from("<I", raw, ent + 2)[0]
        desc_off = base + container.resolve(desc_ptr, exp) if desc_ptr else 0
        rec = {"index": i, "application_id": app, "application": APP_IDS.get(app, f"UNKNOWN_{app}"),
               "application_name_evidence": ("envytools public enum" if app in (1, 4) else
                                               "nvdriver ga10x_gsp.rs FWSEC consumer" if app in (5, 0x85) else
                                               "numeric ID retained; name unknown"),
               "target_id": target, "target": TARGET_IDS.get(target, f"UNKNOWN_{target}"),
               "descriptor_pointer": f"0x{desc_ptr:x}", "descriptor_offset": f"0x{desc_off:x}" if desc_ptr else None,
               "descriptor_version": dver, "descriptor_size": dsize}
        if desc_ptr:
            if desc_off + 0x30 > len(raw):
                rec["payload_status"] = "descriptor outside file"
                rows.append(rec)
                continue
            first = struct.unpack_from("<I", raw, desc_off)[0]
            fwsec_version = (first >> 8) & 0xff if first & 1 else 1
            if first & 1 and fwsec_version == 2 and first >> 16 >= 60:
                desc_size = first >> 16
                fields = struct.unpack_from("<13I", raw, desc_off)
                interface, imem_phys, imem_load, imem_virt = fields[4:8]
                imem_sec_base, imem_sec_size, dmem_off, dmem_phys, dmem_load = fields[8:13]
                code_off = desc_off + desc_size
                data_off = code_off + dmem_off
                if (desc_size > 64 * 1024 or code_off + imem_load > len(raw) or
                        data_off + dmem_load > len(raw) or interface >= dmem_load or imem_sec_size > imem_load):
                    rec["descriptor_version"] = 2
                    rec["descriptor_size"] = desc_size
                    rec["payload_status"] = "V2 descriptor or IMEM/DMEM bounds rejected"
                    rows.append(rec)
                    continue
                code = raw[code_off:code_off + imem_load]
                data = raw[data_off:data_off + dmem_load]
                rec["descriptor_version"] = 2
                rec["descriptor_size"] = desc_size
                rec["descriptor_evidence"] = "stock-derived: nvdriver/src/nvidia/src/gpu/ga10x_gsp.rs parse_fwsec_v2"
                rec["descriptor_fields"] = {"header": f"0x{first:08x}", "flags": first & 0xff,
                                             "interface_offset": interface, "imem_phys_base": imem_phys,
                                             "imem_load_size": imem_load, "imem_virt_base": imem_virt,
                                             "imem_sec_base": imem_sec_base, "imem_sec_size": imem_sec_size,
                                             "dmem_offset": dmem_off, "dmem_phys_base": dmem_phys,
                                             "dmem_load_size": dmem_load,
                                             "signatures_embedded_in_image": True}
                rec["payload_file_offset"] = f"0x{code_off:x}"
                rec["data_file_offset"] = f"0x{data_off:x}"
                rec["payload_size"] = imem_load + dmem_load
                rec["payload_sha256"] = hashlib.sha256(code + data).hexdigest()
                rec["_data"] = code
                rec["_dmem"] = data
            elif first & 1 and fwsec_version == 3 and first >> 16 >= 44:
                desc_size = first >> 16
                if desc_off + 44 > len(raw):
                    rec["descriptor_version"] = 3
                    rec["descriptor_size"] = desc_size
                    rec["payload_status"] = "V3 descriptor header outside file"
                    rows.append(rec)
                    continue
                fields = struct.unpack_from("<11I", raw, desc_off)
                interface, imem_phys, imem_load, imem_virt = fields[3:7]
                dmem_phys, dmem_load = fields[7:9]
                engine_id = struct.unpack_from("<H", raw, desc_off + 0x24)[0]
                ucode_id, sig_count = raw[desc_off + 0x26], raw[desc_off + 0x27]
                fuse_version = struct.unpack_from("<H", raw, desc_off + 0x28)[0]
                sig_off = desc_off + 0x2c
                sig_size = sig_count * 384
                code_off = desc_off + desc_size
                data_off = code_off + imem_load
                if (desc_size > 64 * 1024 or sig_off + sig_size > len(raw) or
                        code_off + imem_load > len(raw) or data_off + dmem_load > len(raw) or interface >= dmem_load):
                    rec["descriptor_version"] = 3
                    rec["descriptor_size"] = desc_size
                    rec["payload_status"] = "V3 signature/image/interface bounds rejected"
                    rows.append(rec)
                    continue
                code = raw[code_off:code_off + imem_load]
                data = raw[data_off:data_off + dmem_load]
                rec["descriptor_version"] = 3
                rec["descriptor_size"] = desc_size
                rec["descriptor_evidence"] = "stock-derived: nvdriver/src/nvidia/src/gpu/ga10x_gsp.rs parse_fwsec"
                rec["descriptor_fields"] = {"header": f"0x{first:08x}", "flags": first & 0xff,
                                             "interface_offset": interface, "imem_phys_base": imem_phys,
                                             "imem_load_size": imem_load, "imem_virt_base": imem_virt,
                                             "dmem_phys_base": dmem_phys, "dmem_load_size": dmem_load,
                                             "engine_id": engine_id, "ucode_id": ucode_id,
                                             "signature_count": sig_count, "signature_size": 384,
                                             "fuse_version": fuse_version,
                                             "signatures_file_offset": f"0x{sig_off:x}"}
                rec["signature_file_offset"] = f"0x{sig_off:x}"
                rec["signature_size"] = sig_size
                rec["payload_file_offset"] = f"0x{code_off:x}"
                rec["data_file_offset"] = f"0x{data_off:x}"
                rec["payload_size"] = imem_load + dmem_load
                rec["payload_sha256"] = hashlib.sha256(code + data).hexdigest()
                rec["_data"] = code
                rec["_dmem"] = data
            else:
                vals = struct.unpack_from("<12I", raw, desc_off)
                rec["descriptor_version"] = 1
                rec["descriptor_size"] = 48
                rec["descriptor_evidence"] = "public-layout: envytools nvbios/p.c V1; GV100 Devinit also checked by nvdriver vbios_devinit.rs"
                rec["descriptor_fields"] = dict(zip(DESCRIPTOR_FIELDS, vals))
                payload_off = desc_off + 0x30
                stored_size = vals[0]
                if payload_off + stored_size > len(raw):
                    rec["payload_status"] = f"V1 stored_size 0x{stored_size:x} exceeds file bounds"
                    rows.append(rec)
                    continue
                payload = raw[payload_off:payload_off + stored_size]
                rec["payload_sha256"] = hashlib.sha256(payload).hexdigest()
                rec["payload_file_offset"] = f"0x{payload_off:x}"
                rec["payload_size"] = stored_size
                rec["_data"] = payload
        rows.append(rec)
    _nvdriver_crosscheck(path, rows, rust_devinit)
    return {"path": str(path), "status": "decoded", "chip": family,
            "table": {"file_offset": f"0x{table_off:x}", "stored_pointer": f"0x{ucode_ptr:x}",
                      "expansion_adjusted": bool(exp[1] and ucode_ptr > exp[0]),
                      "version": version, "header_size": hlen, "record_size": rlen, "count": count,
                      "descriptor_version": dver, "descriptor_size": dsize},
            "evidence": {"layout": "public-layout: envytools nvbios/p.c Falcon ucode table v1 and BIT 'p' v2",
                         "container": "vbios-lab container.py / bit.py (IFR and expansion pointer resolution)",
                         "stock_fields": "nvdriver/src/nvidia/src/gpu/vbios_devinit.rs for Devinit V1; ga10x_gsp.rs parse_fwsec_v2 for FWSEC V2"},
            "images": rows, "_raw": raw, "_base": base, "_isa": "fuc6" if str(family).startswith(("GP", "GV", "TU")) else "fuc5"}


def vbios_ucodes(image):
    from mcp_server import image_path
    path = image_path(image)
    out = public(_falcon_table(path))
    if "images" in out:
        out["images"] = [public(row) for row in out["images"]]
    return out


# The two units the firmware tools count. fw_vbios_ucodes census counts payloads; fw_program_census counts programs.
# Equal payload bytes imply equal code, so for the same images a group has at most as many programs as payloads.
UNIT_DEFINITIONS = {
    "payload": ("fw_vbios_ucodes census distinct_payloads: the number of distinct payload_sha256 values among the "
                "group's populated BIT 'p' descriptors (group = family, application_id, target_id, descriptor_version, "
                "descriptor_size). payload_sha256 is SHA-256 of the V1 payload as stored in the ROM (stored_size bytes "
                "after the descriptor, compressed when the descriptor says so; IMEM code and DMEM data together), or of "
                "IMEM code followed by DMEM data for V2/V3. Payloads that differ only in DMEM data or in compression "
                "are different payloads."),
    "program": ("fw_program_census program: one distinct SHA-256 of the Falcon IMEM code bytes alone (program_id is a "
                "prefix of it). For V1 the code is the first imem_load_size bytes of the decompressed payload; for "
                "V2/V3 it is the IMEM code section. DMEM data, compression, the descriptor and the image are not part "
                "of the identity, so payloads that differ only in those are one program. One program is listed under "
                "every chip, engine and application whose images carry it."),
    "relation": ("for the same chip, application and images, programs <= distinct_payloads; neither count is the "
                 "number of images (that is images / corpus_image_count). Do not report one as the other."),
}


def census_ucodes(include_identity_conflicts=False):
    from corpuslib import _records, unique
    from mcp_server import require_index
    import identity
    INDEX = require_index()
    groups = {}
    errors = []
    corpus = unique(_records(INDEX))
    corpus, conflict_records = identity.partition(corpus)
    if include_identity_conflicts:
        corpus = unique(_records(INDEX))
    statuses = {"no_bit_header": 0, "bit_without_p": 0, "p_v1_without_falcon_table": 0}
    shapes = {}
    populated = empty = table_count = expansion_adjusted = 0
    for rec in corpus:
        try:
            table = _falcon_table(rec["path"], rust_devinit=False)
        except Exception as e:
            errors.append({"sha256": rec.get("sha256"), "error": str(e)[:240]})
            continue
        chip = table.get("chip") or "unknown"
        status = table.get("status")
        if status in statuses:
            statuses[status] += 1
            continue
        if table.get("status") != "decoded":
            continue
        table_count += 1
        t = table["table"]
        expansion_adjusted += bool(t["expansion_adjusted"])
        shape = (t["version"], t["header_size"], t["record_size"], t["count"],
                 t["descriptor_version"], t["descriptor_size"])
        shapes[shape] = shapes.get(shape, 0) + 1
        for row in table["images"]:
            if not row.get("descriptor_pointer") or row["descriptor_pointer"] == "0x0":
                empty += 1
                continue
            populated += 1
            key = (chip, row["application_id"], row["target_id"], row["descriptor_version"], row["descriptor_size"])
            entry = groups.setdefault(key, {"family": chip, "application_id": key[1], "application": row["application"],
                                            "target_id": key[2], "target": row["target"],
                                            "descriptor_version": key[3], "descriptor_size": key[4],
                                            "images": 0, "distinct_payloads": set(),
                                            "payloads_unavailable": 0})
            entry["images"] += 1
            if row.get("payload_sha256"):
                entry["distinct_payloads"].add(row["payload_sha256"])
            else:
                entry["payloads_unavailable"] += 1
    out = [{**x, "distinct_payloads": len(x["distinct_payloads"])} for _, x in sorted(groups.items())]
    table_shapes = [{"table_version": k[0], "header_size": k[1], "record_size": k[2], "entries": k[3],
                     "descriptor_version": k[4], "descriptor_size": k[5], "tables": n}
                    for k, n in sorted(shapes.items())]
    result = {"corpus_images": len(corpus),
            "identity_conflicts_excluded": 0 if include_identity_conflicts else len(conflict_records),
            "identity_conflicts_included": len(conflict_records) if include_identity_conflicts else 0,
            "bit_status_counts": statuses, "falcon_tables": table_count,
            "table_shapes": table_shapes, "populated_descriptors": populated, "empty_descriptor_slots": empty,
            "p_table_expansion_adjusted": expansion_adjusted, "families_app_ids": out,
            "errors": errors[:100], "error_count": len(errors),
            "count_definitions": UNIT_DEFINITIONS,
            "evidence": "envytools nvbios/p.c table/V1 layout; nvdriver ga10x_gsp.rs parse_fwsec_v2 for FWSEC V2; corpus files and hashes from configured vbios-lab inventory"}
    if not include_identity_conflicts and conflict_records:
        result["identity_conflict_guidance"] = "set include_identity_conflicts=true to include excluded records"
    return result


def _envydis(isa, code, offset, length):
    env = _cfg_path("VBIOSLAB_ENVYTOOLS", "envytools")
    exe = env / "build/envydis/envydis"
    if not exe.exists():
        subprocess.run(["cmake", "--build", "build", "--target", "envydis"], cwd=env, check=True, timeout=600)
    variant = isa if isa.startswith("fuc") else "fuc6"
    # envydis reads -l and -b with sscanf("%x"). Decimal text gave a wrong base for every offset of 10 or more.
    p = subprocess.run([str(exe), "-n", "-i", "-m", "falcon", "-V", variant, "-l", f"{length:x}", "-b", f"{offset:x}"],
                       input=code, capture_output=True, timeout=30)
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace")[-1500:])
    return p.stdout.decode(errors="replace")


# Part of the index cache name. Raise it with every change of what an index says, not only of its fields.
INDEX_FORMAT = 6


# Mnemonics that do not write their first operand when it is a register. A mnemonic that is not here is taken to write it.
NO_REG_WRITE = frozenset("st cmp cmpu cmps bra push mpush setp setf itlb xcld xdld xdst iowr iowrs".split())
# After these no register keeps a known value: a called routine or a trap handler can write any of them, and the code
# that follows iret, mpopret or mpopaddret in the listing is not reached from it.
ANY_REG_WRITE = frozenset("call lcall trap iret mpopret mpopaddret".split())


def written_registers(asm):
    """Numbers of the registers that one listed instruction can write. The one rule of the constant trackers."""
    words = [w for w in asm.split() if w not in ("b8", "b16", "b32")]
    if not words:
        return ()
    if words[0] in ANY_REG_WRITE or words[0].startswith(("?", "unk")):  # also what envydis cannot name
        return range(16)
    first = re.fullmatch(r"\$r(\d+)", words[1]) if len(words) > 1 else None
    if not first or words[0] in NO_REG_WRITE:
        return ()
    last = int(first[1])
    return range(last + 1) if words[0].startswith("mpop") else (last,)     # mpop $rN loads $r0..$rN


def _parse_falcon_listing(text):
    """Parse envydis -n listing. PCs and operands are hexadecimal byte offsets.

    Before the mnemonic envydis marks targets with `B` (branch), `C` (call) or `CB` (both). Code bytes are printed
    in lowercase, and the byte pattern accepts lowercase only so that `CB` is not counted as a byte.

    `absolute` marks a direct target that is an IMEM address: call, lcall, lbra, and the one bra encoding that is not
    pc-relative (falcon.c `abt`: 0x20f4 under mask 0x3ffe), which prints like any other bra.

    `immediate_bits`, on a compare and branch only, is the width of the compared immediate (falcon.c, opcodes x33): both
    widths print the same way."""
    rows = []
    for line in text.splitlines():
        m = re.match(r"\s*([0-9a-fA-F]+):\s*((?:[0-9a-f]{2}\s+)+)(?:[A-Z]+\s+)?(.*?)\s*$", line)
        if m:
            code, op = bytes.fromhex(m.group(2)), m.group(3).split(" ")[0]
            rows.append({"pc": int(m.group(1), 16), "size": len(code), "asm": m.group(3),
                         "absolute": op in ("call", "lcall", "lbra") or
                         op == "bra" and int.from_bytes(code[:2], "little") & 0x3ffe == 0x20f4})
            if len(code) > 1 and m.group(3).startswith(("bra b8 ", "bra b16 ", "bra b32 ")):
                rows[-1]["immediate_bits"] = 16 if code[1] & 0xf in (0xa, 0xb, 0xe, 0xf) else 8
    return rows


def _ls_address_space(row, rows):
    """Where an LS image record loads in IMEM, from its layout descriptor; status "unknown" for any other record."""
    layout = LS_IMAGE_LAYOUT.get((row["chip"], row.get("descriptor", "").lower()))  # GSP files have none
    if layout is None:
        return {"status": "unknown", "evidence": "no descriptor read by this tool gives this record's IMEM load address"}
    import ls_layout
    record = next(r for r in rows if r["descriptor"].lower() == layout)
    fields = ls_layout.decode(record["_data"], LS_LAYOUT_DESCRIPTORS[layout])["fields"]
    app = fields["app_start_offset"]
    boot = fields["bootloader_start_offset"]
    if app + fields["app_size"] != len(row["_data"]) or boot + fields["bootloader_size"] > app:
        raise RuntimeError(f"LS layout {layout} does not fit image record {row['descriptor']}")
    if fields["app_imem_offset"]:
        raise RuntimeError(f"LS layout {layout} loads the application at IMEM 0x{fields['app_imem_offset']:x}; "
                           "the address rule was checked only for 0")
    return {"status": "ls_descriptor", "app_start_offset": app, "app_imem_entry": fields["app_imem_entry"],
            "bootloader_start_offset": boot, "bootloader_imem_offset": fields["bootloader_imem_offset"],
            "rule": "IMEM = payload - app_start_offset; below app_start_offset (bootloader) "
                    "IMEM = payload - bootloader_start_offset + bootloader_imem_offset",
            "evidence": f"stock LS layout record {layout} (fw_layout): app_start_offset, app_size, bootloader fields"}


def _imem_of(space, payload):
    """IMEM address of a payload offset, or None where the load address is unknown."""
    if space["status"] == "unknown":
        return None
    app = space["app_start_offset"]
    if payload >= app:
        return payload - app
    return payload - space["bootloader_start_offset"] + space["bootloader_imem_offset"]


def _payload_of(space, imem, origin):
    """Payload offset of the IMEM address that code at payload offset `origin` names. Application IMEM addresses
    are virtual and can equal the bootloader's, so the bootloader's range applies only to the bootloader's code."""
    app = space["app_start_offset"]
    boot, at = space["bootloader_start_offset"], space["bootloader_imem_offset"]
    if origin < app and at <= imem < at + app - boot:
        return imem - at + boot
    return imem + app


def _falcon_index_data(data, sha256, isa="fuc5", space=None, chip=None):
    """Build static xrefs for one whole Falcon image. PCs, targets and function starts are payload byte offsets.
    `space` (_ls_address_space) converts the absolute operands of call, lcall and lbra, which are IMEM addresses;
    with an unknown load address they are taken as payload offsets. `chip` is given for a PMU image: only there are the
    registers behind the ports known."""
    space = space or {"status": "unknown", "evidence": "no address space given"}
    known = space["status"] != "unknown"
    listing = _envydis(isa, data, 0, len(data))
    ins = _parse_falcon_listing(listing)
    bypc = {x["pc"]: x for x in ins}
    edges, refs, consts, accesses = [], [], [], []
    function_targets = {0}
    block_start = 0
    bases = {}
    branch_ops = ("lcall", "call", "lbra", "bra")
    for i, x in enumerate(ins):
        pc, asm = x["pc"], x["asm"]
        # Calls and branches encode direct destinations as their final hex operand. envydis can add a remark after it
        # for bits that it does not know: `bra 0x20 [unknown: 00 c0 00]`.
        if asm.startswith(branch_ops):
            m = re.search(r"0x([0-9a-fA-F]+)\s*(?:\[unknown: [^\]]*\])?$", asm)
            if m:
                dst = int(m.group(1), 16)
                # envydis already prints a pc-relative target as a payload offset; an absolute one is IMEM.
                if known and x["absolute"]:
                    dst = _payload_of(space, dst, pc)
                edges.append({"pc": pc, "target": dst, "kind": "call" if "call" in asm else "branch"})
                refs.append({"pc": pc, "target": dst, "kind": "call" if "call" in asm else "branch"})
                if "call" in asm:
                    function_targets.add(dst)
                if asm.startswith(("lbra", "bra")):
                    block_start = ins[i+1]["pc"] if i+1 < len(ins) else pc+x["size"]
                    bases.clear()
        # Break register constants at control-flow joins; resolve nearby literal bases.
        if re.match(r"(?:lbra|bra|ret|exit)", asm):
            bases.clear()
        # The value that this instruction gives a register; it is stored after the memory operand is resolved.
        reg = value = None
        mov = re.match(r"(mov|sethi)\s+\$(r\d+)\s+(-?0x[0-9a-fA-F]+)$", asm)
        clear = re.match(r"clear b32 \$(r\d+)$", asm)
        if mov:
            reg, value = mov.group(2), int(mov.group(3), 16) & 0xffffffff
            if mov.group(1) == "sethi":     # replaces the high half only; envydis prints the operand already shifted
                value = value | bases[reg] & 0xffff if reg in bases else None
        elif clear:
            reg, value = clear.group(1), 0
        # Falcon DMEM reads/writes. Track only direct D[base(+disp)] forms.
        mem = re.search(r"\b(ld|st)\s+(b8|b16|b32)\s+(?:\$(r\d+)\s+)?D\[\$(r\d+)(?:\+(0x[0-9a-fA-F]+))?\]", asm)
        if mem:
            op,width,reg,base,disp=mem.groups(); disp=int(disp,16) if disp else 0
            resolved=base in bases
            accesses.append({"pc":pc,"op":"read" if op=="ld" else "write","width":int(width[1:]),
                "register":"$"+reg if reg else None,"base":"$"+base,"displacement":disp,
                "address":(bases[base]+disp)&0xffffffff if resolved else None,"resolved":resolved,
                "base_value":bases.get(base),"memory_operand":re.search(r"D\[[^]]+\]",asm).group(0),"function":None})
        elif re.search(r"\b(?:ld|st)\s+.*D\[", asm):
            operand=re.search(r"D\[([^]]+)\]",asm).group(1)
            regs=re.findall(r"\$(r\d+)",operand)
            base_value=bases.get(regs[0]) if regs else None
            accesses.append({"pc":pc,"op":"write" if re.search(r"\bst\s",asm) else "read",
                "width":8 if "b8" in asm else 16 if "b16" in asm else 32,"address":None,"resolved":False,
                "base":"$"+regs[0] if regs else None,"base_value":base_value,
                "memory_operand":re.search(r"D\[[^]]+\]",asm).group(0),"function":None})
        # Register values do not survive an arbitrary write or a call. Invalidate
        # after memory resolution so ld rN, D[rN+disp] uses the old base correctly.
        for n in written_registers(asm):
            bases.pop(f"r{n}", None)
        if value is not None:
            bases[reg] = value
            if mov:
                consts.append({"pc": pc, "value": value, "register": "$"+reg})
    if known:
        # A call is evidence for a start even where the linear listing has no row there. The descriptor adds the
        # application's first byte and entry, so that application code is not counted to the bootloader.
        function_targets |= {space["app_start_offset"], space["app_start_offset"] + space["app_imem_entry"]}
        starts = sorted(t for t in function_targets if 0 <= t < len(data))
    else:
        starts = sorted(t for t in function_targets if t in bypc)
    for a in accesses:
        idx=__import__('bisect').bisect_right(starts,a["pc"])-1
        a["function"]=starts[idx] if idx>=0 else None
    # Candidate little-endian dwords equal to known entry/call targets.
    # A stored function pointer is an IMEM address.
    ptrs={_imem_of(space,t):t for t in starts if t>=space["app_start_offset"]} if known else {t:t for t in starts}
    tables=[]
    for off in range(0,len(data)-3,4):
        val=struct.unpack_from("<I",data,off)[0]
        if val and val in ptrs:
            tables.append({"offset":off,"value":val,**({"target":ptrs[val]} if known else {})})
    from bisect import bisect_right
    calls=sorted(e["pc"] for e in edges if e["kind"]=="call")
    terms=[x["pc"] for x in ins if re.match(r"(?:lbra|bra|ret|exit)",x["asm"])]
    for c in consts:
        ci=bisect_right(calls,c["pc"]); ti=bisect_right(terms,c["pc"])
        c["next_call"]=(f"0x{calls[ci]:x}" if ci<len(calls) and
                        (ti==len(terms) or terms[ti]>calls[ci]) else None)
    ports = pmu_images.port_accesses(ins, chip) if chip else []
    for p in ports:
        idx = __import__('bisect').bisect_right(starts, p["pc"]) - 1
        p["function"] = starts[idx] if idx >= 0 else None
    return {"schema":INDEX_FORMAT,"port_accesses":ports,"sha256":sha256,"isa":isa,"address_unit":"hex byte offset into decoded image",
        "address_space":space,"starts_not_decoded":[f"0x{x:x}" for x in starts if x not in bypc],
        "size":len(data),"instruction_count":len(ins),"functions":[f"0x{x:x}" for x in starts],
        "edges":edges,"references":refs,"constants":consts,"dmem_accesses":accesses,"pointer_words":tables}


# Sent with every fw_index and fw_xref reply; fw_disasm has its own, because its listing is not converted.
LS_ADDRESS_NOTE = ("PCs, targets, functions and each access's function are payload offsets; address_space.rule gives "
                   "the IMEM address. Absolute operands (call, lcall, lbra, the absolute bra form) are IMEM and were "
                   "converted. A call or bra through a register has no target here, so no reference is not proof of "
                   "no caller. "
                   "data_words values are stored IMEM words, their target a payload offset. DMEM addresses are not "
                   "code addresses. Linear disassembly: no instruction row at a start in starts_not_decoded.")
UNKNOWN_ADDRESS_NOTE = ("IMEM load address unknown for this image: call/lcall/lbra operands are IMEM addresses taken "
                        "unconverted as payload offsets, so function starts and cross-references are right only if "
                        "the code loads at IMEM 0. The same is true for the absolute bra form. A call or bra through a "
                        "register has no target here, so no reference is not proof of no caller.")


LS_DISASM_NOTE = ("offset and the listed PCs are payload offsets; address_space.rule gives the IMEM address. Listed "
                  "call/lcall/lbra operands are IMEM addresses as encoded, not converted; bra targets are payload offsets, "
                  "except in the absolute form (bytes f4/f5, then x & 0x3f == 0x20), which is IMEM.")
UNKNOWN_DISASM_NOTE = ("IMEM load address unknown for this image: listed call/lcall/lbra operands are IMEM addresses "
                       "and need not be payload offsets; bra targets are payload offsets, except in the absolute form "
                       "(bytes f4/f5, then x & 0x3f == 0x20), which is IMEM.")


def address_note(space):
    return UNKNOWN_ADDRESS_NOTE if space["status"] == "unknown" else LS_ADDRESS_NOTE


def disasm_note(space):
    return UNKNOWN_DISASM_NOTE if space["status"] == "unknown" else LS_DISASM_NOTE


def _check_space(space_name, space):
    if space_name not in ADDRESS_SPACES:
        raise ValueError("space must be payload or imem")
    if space_name == "imem" and space["status"] == "unknown":
        raise ValueError("space=imem: the IMEM load address of this image is unknown; give a payload offset")


def _input_payload(space, imem):
    """Payload offset of a caller's IMEM address, and a second reading or None. Application IMEM addresses are
    virtual and can equal the bootloader's: the application's is used, the bootloader's is the second reading."""
    app, boot, at = space["app_start_offset"], space["bootloader_start_offset"], space["bootloader_imem_offset"]
    in_app = 0 <= imem < space["size"] - app
    in_boot = at <= imem < at + app - boot
    if not in_app and not in_boot:
        raise ValueError(f"IMEM address 0x{imem:x} is outside this image (application 0x0-0x{space['size'] - app:x}, "
                         f"bootloader 0x{at:x}-0x{at + app - boot:x})")
    if not in_app:
        return imem - at + boot, None
    return imem + app, ({"payload": f"0x{imem - at + boot:x}", "area": "bootloader",
                         "note": "this IMEM address is also in the bootloader's range; the reply is for the "
                                 "application. For bootloader code give this payload offset."} if in_boot else None)


def _require_code_image(row):
    if row.get("tag") and row["tag"] != "0x23":
        raise ValueError("selected stock record is bundle metadata/signature, not a Falcon code image")
    if row.get("tag") is None and not any(word in row["name"].lower() for word in ("image", "bootloader", "booter", "falcon")):
        raise ValueError("selected stock record is not identified as a code image")


def falcon_index(chip, image, isa=None):
    rows=_stock_records(chip)
    hits=[r for r in rows if image.lower() in (r.get("id","").lower(),r.get("name","").lower(),r.get("descriptor","").lower())]
    if len(hits)!=1: raise ValueError(f"image selector {image!r} matched {len(hits)} stock descriptors")
    row=hits[0]
    if row.get("isa")=="riscv":
        raise ValueError("this record is RISC-V code; fw_index and fw_xref decode Falcon code only (use fw_disasm)")
    _require_code_image(row)
    variant=isa or ("fuc6" if row["chip"]=="GV100" else "fuc5")
    if variant not in ("fuc5","fuc6"): raise ValueError("isa must be fuc5 or fuc6")
    space=_ls_address_space(row,rows)
    pmu=row["chip"] if row.get("descriptor","").lower() in pmu_images.IMAGES else None
    # The index depends on every layout field, not only on the image bytes. The chip gives the basis of a register.
    base=hashlib.sha256(json.dumps([space,pmu],sort_keys=True).encode()).hexdigest()[:16]
    cache=Path(tempfile.gettempdir())/"vbios-lab-firmware"/"index"/f"{row['sha256']}-{variant}-{base}-v{INDEX_FORMAT}.json"
    if cache.is_file():
        result=json.loads(cache.read_text())
    else:
        result=_falcon_index_data(row["_data"],row["sha256"],variant,space,pmu)
        cache.parent.mkdir(parents=True,exist_ok=True); cache.write_text(json.dumps(result,separators=(",",":")))
    return {**result, "address_note": address_note(space)}


def register_accesses(ports,register):
    """The port accesses that can be one of `register`: the same register, or a later unit of an array of registers. An
    array ends where the next one of the image starts, and after eight units."""
    bases=sorted({int(x["register"],16) for x in ports if x["register"] and x["step"]})
    out=[]
    for x in ports:
        if x["register"] is None:
            continue
        first,at=int(x["register"],16),int(register,16)
        if at==first:
            out.append({**x,**({"unit":0} if x["step"] else {})})
        elif x["step"] and 0<at-first<8*x["step"] and (at-first)%x["step"]==0 and not any(first<b<=at for b in bases):
            out.append({**x,"unit":(at-first)//x["step"]})
    return out


def falcon_xref(chip,image,address=None,start=None,end=None,isa=None,space="payload",register=None):
    if register is not None and (address is not None or start is not None or end is not None):
        raise ValueError("register is a query of its own: give no address, start or end with it")
    idx=falcon_index(chip,image,isa)
    where={**idx["address_space"],"size":idx["size"]}
    _check_space(space,where)
    known=where["status"]!="unknown"
    a=int(address,0) if isinstance(address,str) else address
    lo=int(start,0) if isinstance(start,str) else start
    hi=int(end,0) if isinstance(end,str) else end
    common={"sha256":idx["sha256"],"address_space":idx["address_space"],"address_note":address_note(where)}
    def imem(x):
        return None if x is None else _imem_of(where,x)
    def access(x):
        return {**x,"pc_imem":imem(x["pc"]),"function_imem":imem(x["function"])} if known else x
    def constant(x):
        return {**x,"pc_imem":imem(x["pc"])} if known else x
    if register is not None:
        if image.lower() not in pmu_images.IMAGES and not idx["port_accesses"]:
            raise ValueError("register works for PMU images only: the ports of another Falcon are not mapped here")
        place=pmu_images.register(register,chip)
        if place["register"] is None:
            raise ValueError(f"{place['address']}: {place['evidence']}")
        ports=idx["port_accesses"]
        return {**common,"register":place,"accesses":[access(x) for x in register_accesses(ports,place["register"])],
                "ports_not_resolved":sum(x["register"] is None for x in ports),
                "note":"an access with a step belongs to an array: its register is that of unit 0, and unit i is at register + i * step"}
    if a is not None:
        code,other=_input_payload(where,a) if space=="imem" else (a,None)
        inside=0<=code<idx["size"]
        code_address={"payload":f"0x{code:x}","imem":f"0x{imem(code):x}" if known else None} if inside else {
            "payload":None,"imem":None,"note":f"outside this image (0x{idx['size']:x} bytes): not a code address here, "
                                              "matched only as a DMEM address or constant"}
        if other: code_address["other_reading"]=other
        out={**common,"address":f"0x{a:x}","space":space,"code_address":code_address,
            "references_to":[{**x,"pc_imem":imem(x["pc"]),"target_imem":imem(x["target"])} if known else x
                             for x in idx["references"] if x["target"]==code],
            "accesses":[access(x) for x in idx["dmem_accesses"] if x["address"]==a],
            "constants_loaded":[constant(x) for x in idx["constants"] if x["value"]==a],
            "data_words":[x for x in idx["pointer_words"] if x.get("target",x["value"])==code]}
        if known and imem(code)!=a and imem(code) and f"0x{code:x}" in idx["functions"]:
            # A register loaded with a function's IMEM address: a candidate function pointer.
            out["constants_loaded_as_imem"]=[constant(x) for x in idx["constants"] if x["value"]==imem(code)]
        return out
    if lo is not None and hi is not None:
        if space!="payload":
            raise ValueError("space applies to address only; start and end are DMEM addresses")
        return {**common,"range":[f"0x{lo:x}",f"0x{hi:x}"],
            "accesses":[access(x) for x in idx["dmem_accesses"] if
                (x["address"] is not None and lo<=x["address"]<hi) or
                (x["address"] is None and x.get("base_value") is not None and lo<=x["base_value"]<hi)]}
    raise ValueError("give address or both start and end")


def _llvm_tool(key, env, versioned, unversioned):
    cfg, _config_file = _config()
    configured = os.environ.get(env) or cfg.get(key)
    if configured:
        exe = os.path.expanduser(configured)
        if not os.path.isfile(exe) or not os.access(exe, os.X_OK):
            raise RuntimeError(f"configured {key} executable is missing or not executable: {exe}")
        return exe
    return shutil.which(versioned) or shutil.which(unversioned)


def _riscv_disasm(code, offset):
    """Wrap a bounded RISC-V byte range in ELF and disassemble with LLVM."""
    objcopy = _llvm_tool("llvm_objcopy", "VBIOSLAB_LLVM_OBJCOPY", "llvm-objcopy-19", "llvm-objcopy")
    objdump = _llvm_tool("llvm_objdump", "VBIOSLAB_LLVM_OBJDUMP", "llvm-objdump-19", "llvm-objdump")
    if not objcopy or not objdump:
        raise RuntimeError("RISC-V disassembly requires llvm-objcopy-19 and llvm-objdump-19 on PATH, or llvm_objcopy/llvm_objdump config paths")
    with tempfile.TemporaryDirectory(prefix="vbios-lab-riscv-") as td:
        binary = Path(td) / "range.bin"
        elf = Path(td) / "range.elf"
        binary.write_bytes(code)
        cmd = [objcopy, "-I", "binary", "-O", "elf64-littleriscv",
               "--rename-section=.data=.text,code", str(binary), str(elf)]
        converted = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if converted.returncode:
            raise RuntimeError(f"llvm-objcopy failed: {converted.stderr[-1500:]}")
        p = subprocess.run([objdump, "-d", "--triple=riscv64", str(elf)],
                           capture_output=True, text=True, timeout=30)
        if p.returncode:
            raise RuntimeError(f"llvm-objdump failed: {p.stderr[-1500:]}")
        return p.stdout


def disasm_vbios(image, offset, length, space="payload"):
    from mcp_server import image_path
    path = image_path(image)
    table = _falcon_table(path)
    hit = next((r for r in table.get("images", []) if r["application_id"] == 4 and r["target_id"] == 1), None)
    if not hit or not hit.get("_data"):
        raise ValueError("no uncompressed Devinit Falcon image is available in BIT 'p'")
    code = hit["_data"]
    if hit["descriptor_fields"]["stored_size"] != hit["descriptor_fields"]["uncompressed_size"]:
        expected = hit["descriptor_fields"]["uncompressed_size"]
        if expected < 1 or expected > 64 * 1024 * 1024:
            raise ValueError(f"uncompressed Devinit size {expected} exceeds the 64 MiB safety bound")
        decoder = zlib.decompressobj()
        code = decoder.decompress(code, expected + 1)
        if len(code) != expected or not decoder.eof:
            raise ValueError("compressed Devinit payload did not produce its declared size")
    # `offset` is relative to the Falcon payload; range is bounded before any bytes are returned.
    start = int(offset, 0) if isinstance(offset, str) else int(offset)
    n = min(int(length), MAX_DISASM)
    where = {"status": "unknown", "evidence": "the relation of this BIT 'p' payload to IMEM is not established here; "
                                              "fw_vbios_ucodes reports the descriptor's IMEM fields"}
    _check_space(space, where)
    if start < 0 or n < 1 or start + n > len(code):
        raise ValueError(f"offset/length exceeds Devinit payload ({len(code)} bytes)")
    return {"image": image, "name": hit["application"] + "/" + hit["target"], "offset": f"0x{start:x}",
            "length": n, "isa": table.get("_isa", "fuc6"), "disassembly": _envydis(table.get("_isa", "fuc6"), code[start:start+n], start, n),
            "evidence": hit.get("nvdriver_devinit", "public-layout BIT 'p' descriptor"),
            "address_space": where, "address_note": disasm_note(where)}


def stock_disasm(chip, image, offset, length, space="payload"):
    rows = _stock_records(chip)
    hits = [r for r in rows if image.lower() in (r.get("id", "").lower(), r.get("name", "").lower(), r.get("descriptor", "").lower())]
    if len(hits) != 1:
        raise ValueError(f"image selector {image!r} matched {len(hits)} stock descriptors")
    _require_code_image(hits[0])
    code = hits[0]["_data"]
    is_riscv = hits[0].get("isa") == "riscv"
    fields = hits[0].get("descriptor_fields", {})
    if "image_offset" in fields and "image_size" in fields:
        code = code[fields["image_offset"]:fields["image_offset"] + fields["image_size"]]
    elif "image_offset" in fields:
        code = code[fields["image_offset"]:fields["image_offset"] + fields.get("code_size", len(code))]
    start = int(offset, 0) if isinstance(offset, str) else int(offset)
    n = min(int(length), MAX_DISASM)
    where = _ls_address_space(hits[0], rows)
    _check_space(space, where)
    other = None
    if space == "imem":
        start, other = _input_payload({**where, "size": len(code)}, start)
    if start < 0 or n < 1 or start + n > len(code):
        raise ValueError(f"offset/length exceeds decoded image ({len(code)} bytes)")
    isa = "riscv64" if is_riscv else "fuc6" if chip.upper() in ("GP104", "GV100") else "fuc5"
    disassembly = (_riscv_disasm(code[start:start+n], start) if is_riscv else
                   _envydis(isa, code[start:start+n], start, n))
    addresses = {} if is_riscv else {"address_space": where, "address_note": disasm_note(where)}
    if where["status"] != "unknown":
        addresses["imem_offset"] = f"0x{_imem_of(where, start):x}"
    if other:
        addresses["other_reading"] = other
    return {**addresses, "source": "stock", "chip": chip.upper(), "image": hits[0]["name"], "offset": f"0x{start:x}",
            "length": n, "isa": isa, "disassembly": disassembly, "sha256": hits[0]["sha256"],
            "evidence": hits[0]["evidence"]}
