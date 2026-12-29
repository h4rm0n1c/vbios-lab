#!/usr/bin/env python3
"""gen_580.py OGKM [OUT]: write tables_580.h from the public NVIDIA headers of 580.178.04 (the folder of open-gpu-kernel-modules):
the lists behind pointers of the control requests, and the size of the block of every UVM ioctl. A C program that includes the headers
prints the offsets and sizes; no number is typed by hand, except the two fixed lengths that the headers give as constants."""
import re, subprocess, sys, tempfile
from pathlib import Path

# (command, parameter struct, [(pointer, count field or None, size of one item or of the whole list)]). The controls are those whose data
# stock copies in src/kernel/rmapi/embedded_param_copy.c, and the ones that hold a counted list which the OS layer or the deprecated
# layer copies. SQUARE: the list has count * count items. Not here: controls whose pointer is an address (a mapping, an event, a GPU
# address) and I2C_TRANSACTION (the pointer's place depends on a type). The recorder names their offsets in "unfollowed".
SQUARE = {"NV0000_CTRL_CMD_SYSTEM_GET_P2P_CAPS"}
CAPS = "capsTblSize"
RULES = [
    ("NV0000_CTRL_CMD_SYSTEM_GET_BUILD_VERSION", "NV0000_CTRL_SYSTEM_GET_BUILD_VERSION_PARAMS",
     [(p, "sizeOfStrings", "1") for p in ("pDriverVersionBuffer", "pVersionBuffer", "pTitleBuffer")]),
    ("NV0000_CTRL_CMD_SYSTEM_GET_P2P_CAPS", "NV0000_CTRL_SYSTEM_GET_P2P_CAPS_PARAMS",
     [(p, "gpuCount", "sizeof(NvU32)") for p in ("busPeerIds", "busEgmPeerIds")]),
    ("NV0000_CTRL_CMD_SYSTEM_EXECUTE_ACPI_METHOD", "NV0000_CTRL_SYSTEM_EXECUTE_ACPI_METHOD_PARAMS",
     [("inData", "inDataSize", "1"), ("outData", "outDataSize", "1")]),
    ("NV0000_CTRL_CMD_GPU_GET_ID_INFO", "NV0000_CTRL_GPU_GET_ID_INFO_PARAMS", [("szName", None, "NV0000_CTRL_GPU_MAX_SZNAME")]),
    ("NV0000_CTRL_CMD_IDLE_CHANNELS", "NV0000_CTRL_GPU_IDLE_CHANNELS_PARAMS",
     [(p, "numChannels", "sizeof(NvHandle)") for p in ("phClients", "phDevices", "phChannels")]),
    ("NV0000_CTRL_CMD_NVD_GET_DUMP", "NV0000_CTRL_NVD_GET_DUMP_PARAMS", [("pBuffer", "size", "1")]),
    ("NV003E_CTRL_CMD_GET_SURFACE_PHYS_PAGES", "NV003E_CTRL_GET_SURFACE_PHYS_PAGES_PARAMS", [("pPages", "numPages", "sizeof(NvU64)")]),
    ("NV0041_CTRL_CMD_GET_SURFACE_INFO", "NV0041_CTRL_GET_SURFACE_INFO_PARAMS",
     [("surfaceInfoList", "surfaceInfoListSize", "sizeof(NV0041_CTRL_SURFACE_INFO)")]),
    ("NV0073_CTRL_CMD_SYSTEM_EXECUTE_ACPI_METHOD", "NV0073_CTRL_SYSTEM_EXECUTE_ACPI_METHOD_PARAMS",
     [("inData", "inDataSize", "1"), ("outData", "outDataSize", "1")]),
    ("NV0080_CTRL_CMD_GPU_GET_CLASSLIST", "NV0080_CTRL_GPU_GET_CLASSLIST_PARAMS", [("classList", "numClasses", "sizeof(NvU32)")]),
    ("NV0080_CTRL_CMD_GR_GET_CAPS", "NV0080_CTRL_GR_GET_CAPS_PARAMS", [("capsTbl", CAPS, "1")]),
    ("NV0080_CTRL_CMD_GR_GET_INFO", "NV0080_CTRL_GR_GET_INFO_PARAMS", [("grInfoList", "grInfoListSize", "sizeof(NV0080_CTRL_GR_INFO)")]),
    ("NV0080_CTRL_CMD_FB_GET_CAPS", "NV0080_CTRL_FB_GET_CAPS_PARAMS", [("capsTbl", CAPS, "1")]),
    ("NV0080_CTRL_CMD_HOST_GET_CAPS", "NV0080_CTRL_HOST_GET_CAPS_PARAMS", [("capsTbl", CAPS, "1")]),
    ("NV0080_CTRL_CMD_FIFO_GET_CAPS", "NV0080_CTRL_FIFO_GET_CAPS_PARAMS", [("capsTbl", CAPS, "1")]),
    ("NV0080_CTRL_CMD_FIFO_GET_CHANNELLIST", "NV0080_CTRL_FIFO_GET_CHANNELLIST_PARAMS",
     [(p, "numChannels", "sizeof(NvU32)") for p in ("pChannelHandleList", "pChannelList")]),
    ("NV0080_CTRL_CMD_DMA_UPDATE_PDE_2", "NV0080_CTRL_DMA_UPDATE_PDE_2_PARAMS", [("pPdeBuffer", None, "16")]),
    ("NV0080_CTRL_CMD_MSENC_GET_CAPS", "NV0080_CTRL_MSENC_GET_CAPS_PARAMS", [("capsTbl", CAPS, "1")]),
    ("NV0080_CTRL_CMD_BSP_GET_CAPS", "NV0080_CTRL_BSP_GET_CAPS_PARAMS", [("capsTbl", CAPS, "1")]),
    ("NV2080_CTRL_CMD_GPU_GET_INFO", "NV2080_CTRL_GPU_GET_INFO_PARAMS", [("gpuInfoList", "gpuInfoListSize", "sizeof(NV2080_CTRL_GPU_INFO)")]),
    ("NV2080_CTRL_CMD_GPU_EXEC_REG_OPS", "NV2080_CTRL_GPU_EXEC_REG_OPS_PARAMS", [("regOps", "regOpCount", "sizeof(NV2080_CTRL_GPU_REG_OP)")]),
    ("NV2080_CTRL_CMD_GPU_GET_ENGINES", "NV2080_CTRL_GPU_GET_ENGINES_PARAMS", [("engineList", "engineCount", "sizeof(NvU32)")]),
    ("NV2080_CTRL_CMD_GPU_GET_ENGINE_CLASSLIST", "NV2080_CTRL_GPU_GET_ENGINE_CLASSLIST_PARAMS", [("classList", "numClasses", "sizeof(NvU32)")]),
    ("NV2080_CTRL_GPU_GET_NVENC_SW_SESSION_INFO", "NV2080_CTRL_GPU_GET_NVENC_SW_SESSION_INFO_PARAMS",
     [("sessionInfoTbl", "sessionInfoTblEntry", "sizeof(NV2080_CTRL_NVENC_SW_SESSION_INFO)")]),
    ("NV2080_CTRL_CMD_GPU_RPC_GSP_TEST", "NV2080_CTRL_GPU_RPC_GSP_TEST_PARAMS", [("data", "dataSize", "sizeof(NvU32)")]),
    ("NV2080_CTRL_CMD_I2C_ACCESS", "NV2080_CTRL_I2C_ACCESS_PARAMS", [("data", "dataBuffSize", "1")]),
    ("NV2080_CTRL_CMD_BIOS_GET_INFO", "NV2080_CTRL_BIOS_GET_INFO_PARAMS", [("biosInfoList", "biosInfoListSize", "sizeof(NV2080_CTRL_BIOS_INFO)")]),
    ("NV2080_CTRL_CMD_BIOS_GET_NBSI", "NV2080_CTRL_BIOS_GET_NBSI_PARAMS", [("retBuf", "retSize", "1")]),
    ("NV2080_CTRL_CMD_BIOS_GET_NBSI_OBJ", "NV2080_CTRL_BIOS_GET_NBSI_OBJ_PARAMS", [("retBuf", "retSize", "1")]),
    ("NV2080_CTRL_CMD_GR_GET_INFO", "NV2080_CTRL_GR_GET_INFO_PARAMS", [("grInfoList", "grInfoListSize", "sizeof(NV2080_CTRL_GR_INFO)")]),
    ("NV2080_CTRL_CMD_FB_GET_INFO", "NV2080_CTRL_FB_GET_INFO_PARAMS", [("fbInfoList", "fbInfoListSize", "sizeof(NV2080_CTRL_FB_INFO)")]),
    ("NV2080_CTRL_CMD_BUS_GET_INFO", "NV2080_CTRL_BUS_GET_INFO_PARAMS", [("busInfoList", "busInfoListSize", "sizeof(NV2080_CTRL_BUS_INFO)")]),
    ("NV2080_CTRL_CMD_RC_READ_VIRTUAL_MEM", "NV2080_CTRL_RC_READ_VIRTUAL_MEM_PARAMS", [("bufferPtr", "bufferSize", "1")]),
    ("NV2080_CTRL_CMD_NVD_GET_DUMP", "NV2080_CTRL_NVD_GET_DUMP_PARAMS", [("pBuffer", "size", "1")]),
    ("NV2080_CTRL_CMD_CE_GET_CAPS", "NV2080_CTRL_CE_GET_CAPS_PARAMS", [("capsTbl", CAPS, "1")]),
    ("NV402C_CTRL_CMD_I2C_INDEXED", "NV402C_CTRL_I2C_INDEXED_PARAMS", [("pMessage", "messageLength", "1")]),
    ("NV83DE_CTRL_CMD_DEBUG_READ_MEMORY", "NV83DE_CTRL_DEBUG_READ_MEMORY_PARAMS", [("buffer", "length", "1")]),
    ("NV83DE_CTRL_CMD_DEBUG_WRITE_MEMORY", "NV83DE_CTRL_DEBUG_WRITE_MEMORY_PARAMS", [("buffer", "length", "1")]),
    ("NV83DE_CTRL_CMD_DEBUG_READ_BATCH_MEMORY", "NV83DE_CTRL_DEBUG_ACCESS_MEMORY_PARAMS", [("pData", "dataLength", "1")]),
    ("NV83DE_CTRL_CMD_DEBUG_WRITE_BATCH_MEMORY", "NV83DE_CTRL_DEBUG_ACCESS_MEMORY_PARAMS", [("pData", "dataLength", "1")]),
    ("NVA0BC_CTRL_CMD_NVENC_SW_SESSION_UPDATE_INFO", "NVA0BC_CTRL_NVENC_SW_SESSION_UPDATE_INFO_PARAMS",
     [("timestampBuffer", "timestampBufferSize", "sizeof(NVA0BC_CTRL_NVENC_TIMESTAMP)")]),
    ("NVB06F_CTRL_CMD_GET_ENGINE_CTX_DATA", "NVB06F_CTRL_GET_ENGINE_CTX_DATA_PARAMS", [("pEngineCtxBuff", "size", "1")]),
    ("NVB06F_CTRL_CMD_MIGRATE_ENGINE_CTX_DATA", "NVB06F_CTRL_MIGRATE_ENGINE_CTX_DATA_PARAMS", [("pEngineCtxBuff", "size", "1")]),
]

# Lists that no public header describes, from stock's own RM copy of embedded pointers (_nv026822rm, nv-kernel.o 580.178.04): written as they are.
# 0xa0830103 (class 0xa083): the pointer at 0 is filled by the driver with the bytes counted at 8.
STOCK_ONLY = ["{0xa0830103, 0, 8, 4, 1, 0},  /* virtual display default EDID: pointer 0, size at 8 */"]


def run(includes, flags, body, folder):
    source = Path(folder) / "t.c"
    source.write_text("#include <stddef.h>\n#include <stdio.h>\n" + "".join(f'#include "{i}"\n' for i in includes) + "int main(void) {\n" + body + "return 0; }\n")
    subprocess.run(["gcc", *flags, "-o", source.with_suffix(""), source], check=True)
    return subprocess.run([source.with_suffix("")], check=True, capture_output=True, text=True).stdout.splitlines()


def nested(ogkm, folder):
    inc = ogkm / "src/common/sdk/nvidia/inc"
    headers = sorted(str(p.relative_to(inc)) for p in (inc / "ctrl").rglob("*.h"))
    body = ""
    for command, struct, lists in RULES:
        for pointer, count, item in lists:
            at = f"offsetof({struct}, {count})" if count else "(size_t)0"
            width = f"sizeof((({struct} *)0)->{count})" if count else "(size_t)0"
            body += (f'printf("{{0x%x, %zu, %zu, %zu, %zu, {int(command in SQUARE)}}},  /* {command} {pointer} */\\n", (unsigned){command},'
                     f" offsetof({struct}, {pointer}), {at}, {width}, (size_t)({item}));\n")
    return run(headers, ["-w", f"-I{inc}"], body, folder)


def uvm(ogkm, folder):
    src = ogkm / "kernel-open/nvidia-uvm"
    flags = ["-w", f"-I{src}", f"-I{ogkm / 'kernel-open/common/inc'}", "-DNV_LINUX"]
    probe = Path(folder) / "p.c"
    probe.write_text('#include "uvm_linux_ioctl.h"\n#include "uvm_ioctl.h"\n')       # the preprocessed text has only the active parts
    text = subprocess.run(["gcc", "-E", "-dD", *flags, probe], check=True, capture_output=True, text=True).stdout
    text = re.sub(r"^# \d+.*$", "", text, flags=re.M)
    names = re.findall(r"#define\s+(UVM_\w+)\s+(?:UVM_IOCTL_BASE\(\d+\)|0x3000000\d)\s*$", text, re.M)
    structs = dict((m[1], m[0]) for m in re.findall(r"typedef struct\s*\w*\s*\{(.*?)\}\s*(UVM_\w+_PARAMS(?:_V2)?)\s*;", text, re.S))
    body = ""
    for name in names:
        struct = next((s for s in (f"{name}_PARAMS_V2" if name.endswith("_V2") else "", f"{name}_PARAMS", f"{name.removesuffix('_V2')}_PARAMS") if s in structs), None)
        if not struct:
            print(f"no parameter struct: {name}", file=sys.stderr)
            continue
        status = f"offsetof({struct}, rmStatus)" if re.search(r"\brmStatus\b", structs[struct]) else "(size_t)0"
        body += f'printf("%u %zu %zu {name}\\n", (unsigned){name}, sizeof({struct}), {status});\n'
    rows = sorted((int(n), int(size), int(status), name) for n, size, status, name in
                  (line.split() for line in run(["uvm_linux_ioctl.h", "uvm_ioctl.h"], flags, body, folder)))
    return [f"{{{n:#x}, {size}, {status}}},  /* {name} */" for n, size, status, name in rows]


def vendors(ogkm):
    """The PNP vendor table from which stock makes the display's name (nvPNPVendorIds.h); monitor.py masks by it."""
    text = (ogkm / "src/common/inc/nvPNPVendorIds.h").read_text(errors="replace")
    table = dict(re.findall(r'\{\s*"([^"]{3})",\s*_VENDOR_NAME_ENTRY\("([^"\\]*)"\)', text))
    return ("# Made by gen_580.py from nvPNPVendorIds.h of 580.178.04. Do not edit.\nVENDORS = {\n"
            + "".join(f"    {code!r}: {name!r},\n" for code, name in sorted(table.items())) + "}\n")


# NVKMS (nvkms-api.h): every pointer in the parameters of the calls that set a mode or flip, and of the two other calls that hold one (the text of a
# mode's validation, the clip list of a swap group). (ioctl, path of the pointer, the NvBool that says it is used, count field, bytes of one item)
LUT = [(f"lut.{part}.pRamps", f"lut.{part}.specified") for part in ("input", "output")]
NVKMS_RULES = (
    [("NVKMS_IOCTL_SET_MODE", "struct NvKmsSetModeParams", f"request.disp[{sd}].head[{head}].flip.{ptr}", f"request.disp[{sd}].head[{head}].flip.{used}", None,
      "sizeof(struct NvKmsLutRamps)") for sd in range(8) for head in range(4) for ptr, used in LUT]
    + [("NVKMS_IOCTL_SET_LUT", "struct NvKmsSetLutParams", f"request.common.{p}.pRamps", f"request.common.{p}.specified", None, "sizeof(struct NvKmsLutRamps)")
       for p in ("input", "output")]
    + [("NVKMS_IOCTL_FLIP", "struct NvKmsFlipParams", "request.pFlipHead", None, "request.numFlipHeads", "sizeof(struct NvKmsFlipRequestOneHead)")]
    + [(f"NVKMS_IOCTL_{ioctl}", f"struct NvKms{struct}Params", "request.pInfoString", None, "request.infoStringSize", "1")
       for ioctl, struct in (("VALIDATE_MODE_INDEX", "ValidateModeIndex"), ("VALIDATE_MODE", "ValidateMode"))]
    + [("NVKMS_IOCTL_SET_SWAP_GROUP_CLIP_LIST", "struct NvKmsSetSwapGroupClipListParams", "request.pClipList", None, "request.nClips", "sizeof(struct NvKmsRect)")])


def nvkms(ogkm, folder):
    """The rows of NVKMS[] and, for the list of a flip, the pointers inside each of its items."""
    flags = ["-w", *(f"-I{ogkm / 'src' / d}" for d in ("nvidia-modeset/interface", "common/inc", "common/sdk/nvidia/inc", "common/unix/common/inc", "common/shared/inc"))]
    body = "_Static_assert(NVKMS_MAX_SUBDEVICES == 8 && NVKMS_MAX_HEADS_PER_DISP == 4, \"the loops of NVKMS_RULES\");\n"
    for ioctl, struct, pointer, used, count, item in NVKMS_RULES:
        at = f"offsetof({struct}, {used})" if used else "(size_t)0xffffffff"
        where = f"offsetof({struct}, {count})" if count else "(size_t)0"
        width = f"sizeof((({struct} *)0)->{count})" if count else "(size_t)0"
        body += (f'printf("{{%u, %zu, %zu, %zu, %zu, %zu}},  /* {ioctl} {pointer} */\\n", (unsigned){ioctl}, offsetof({struct}, {pointer}),'
                 f" (size_t)({at}), (size_t)({where}), (size_t)({width}), (size_t)({item}));\n")
    lists = run(["nvkms-api.h"], flags, body, folder)
    body = ""
    for pointer, used in LUT:
        head = "struct NvKmsFlipRequestOneHead"
        body += (f'printf("{{%zu, %zu, %zu}},  /* flip head: {pointer} */\\n", offsetof({head}, flip.{pointer}), offsetof({head}, flip.{used}),'
                 " sizeof(struct NvKmsLutRamps));\n")
    return lists, run(["nvkms-api.h"], flags, body, folder)


def main():
    ogkm = Path(sys.argv[1]).resolve()
    Path(__file__).with_name("pnp_580.py").write_text(vendors(ogkm))
    with tempfile.TemporaryDirectory() as folder:
        lists, blocks, (modeset, heads) = nested(ogkm, folder), uvm(ogkm, folder), nvkms(ogkm, folder)
    NVKMS_FLIP = next(line for line in modeset if "NVKMS_IOCTL_FLIP " in line).split(",")[0].strip("{")
    Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).with_name("tables_580.h")).write_text(
        "/* Made by gen_580.py from the public headers of 580.178.04. Do not edit. */\n"
        "/* Lists behind pointers: command, offset of the pointer, offset and width of the count, bytes of one item. Width 0: the list has `item`\n"
        " * bytes. square: count * count items. */\n"
        "static const struct nested_rule { uint32_t cmd; uint16_t ptr, count_at; uint8_t count_size; uint16_t item; uint8_t square; } NESTED[] = {\n"
        + "".join(f"    {line}\n" for line in lists + STOCK_ONLY) + "};\n"
        "/* UVM ioctls: request number, size of the block, offset of rmStatus (0: the block has none). */\n"
        "static const struct uvm_layout { uint32_t request, size, status; } UVM_BLOCKS[] = {\n"
        + "".join(f"    {line}\n" for line in blocks) + "};\n"
        "/* NVKMS: ioctl (NvKmsIoctlParams.cmd), offset of the pointer in the parameters, offset of the NvBool that says it is used (0xffffffff: none),\n"
        " * offset and width of the count (width 0: the list has `item` bytes), bytes of one item. */\n"
        "static const struct nvkms_rule { uint32_t cmd, ptr, used, count_at; uint8_t count_size; uint32_t item; } NVKMS[] = {\n"
        + "".join(f"    {line}\n" for line in modeset) + "};\n"
        "/* The pointers in each item of a flip's list (ioctl NVKMS_FLIP): offset in the item, offset of its NvBool, bytes. */\n"
        "static const struct nvkms_head_rule { uint32_t ptr, used, size; } NVKMS_FLIP_HEAD[] = {\n"
        + "".join(f"    {line}\n" for line in heads) + "};\n"
        f"enum {{ NVKMS_FLIP = {NVKMS_FLIP} }};\n")


if __name__ == "__main__":
    main()
