"""Attributed Falcon register names, kept separate from the envytools rnndb `name`.

`registers.py` reports the envytools rnndb name unchanged in `name`. For
addresses in a known Falcon block this module adds `falcon_names`: a list of
names from explicit public/community sources, each with its own source,
licence, version/commit, location, applicability, confidence and evidence
status. Conflicting names and bitfields are both retained; nothing here
overwrites `name` or supplies a runtime register value.

Coverage is the GPU PMU/PDAEMON Falcon block at BAR0 offset 0x10a000, the
block the phase-1 firmware evidence used (envytools names 0x10a12c
`PDAEMON.CAPS2`). Names are reported for the offsets phase-1 surfaced; an
unlisted offset returns None. TSEC names are engine-specific community/public
names, not claims of NVIDIA-documented GPU PMU names.
"""
import copy

LAYER_NOTE = ("attributed public/community Falcon register names; separate from envytools rnndb "
              "name; conflicting sources are kept side by side")

# Known Falcon block bases. Only the PMU/PDAEMON block surfaced by the phase-1
# GP104/GV100 evidence is included.
FALCON_BLOCKS = {
    0x10a000: {
        "engine": "PDAEMON/PMU",
        "applicability": "GP104/GV100 PMU (phase-1 evidence); envytools PDAEMON block; "
                         "nvgpu gv100 pwr_falcon_sctl at 0x10a240",
    },
}

_SOURCE = {
    "envytools": {
        "source": "envytools rnndb and docs (community reverse engineering)",
        "author": "envytools / Nouveau contributors (Marcelina Kościelnicka et al.)",
        "licence": "MIT",
        "version": "commit f102b82381f3f11cee113d16374c87091db039d9 (2023-10-26)",
    },
    "nvidia_ogkm": {
        "source": "NVIDIA open-gpu-kernel-modules 580.178.04",
        "author": "NVIDIA Corporation",
        "licence": "MIT (SPDX in headers)",
        "version": "commit c8e699821c23e4335bf23330a54a23d15cfb95e9 (580.178.04)",
    },
    "nvidia_nvgpu": {
        "source": "NVIDIA nvgpu hardware headers",
        "author": "NVIDIA Corporation / nvgpu project",
        "licence": "MIT (header notices)",
        "version": "commit 252ddc4f0535847f67bb3f7b1b8a519f1e773c11",
    },
    "libtegra": {
        "source": "mirage-rs/libtegra TSEC registers",
        "author": "The Mirage Developers",
        "licence": "MIT OR Apache-2.0",
        "version": "commit 0ead72732dc12bbd1187f4a6361a996cc5702e73",
    },
    "switchbrew": {
        "source": "Switchbrew TSEC wiki",
        "author": "Switchbrew contributors",
        "licence": "not stated on retrieved page",
        "version": "page date 2026-11-23, retrieved 2026-12-19",
    },
    "nvdriver": {
        "source": "nvdriver Rust reconstruction and analysis snapshot",
        "author": "QuixiAI / Eric Hartford",
        "licence": "MIT",
        "version": "local snapshot 2026-12-19",
    },
}

def _name(name, source_key, where, applicability, confidence, evidence_status, fields=None, note=None, **extra):
    out = {"name": name, **_SOURCE[source_key], "where": where, "applicability": applicability,
           "confidence": confidence, "evidence_status": evidence_status, "fields": fields or []}
    if note:
        out["note"] = note
    out.update(extra)
    return out

def _field(name, bits, note=None):
    out = {"name": name, "bits": bits}
    if note:
        out["note"] = note
    return out

_ENVT = "generic Falcon (all engines where the offset block is instantiated)"
_NV_PUB = "NVIDIA SOE/NVSwitch lr10 published headers and nvgpu gm20b/gp10b/gp106/gv11b/gv100/tu104 headers"

REGISTERS = {
    "0x12c": {
        "conflicts": [
            "envytools calls 0x12c CAPS2 (docs io.rst: UC_CAPS2) with bits 28-29 IO_ADDR_TYPE and bit 30 UAS; "
            "NVIDIA calls it HWCFG1 with bit 28 CSB_SIZE_16M, bit 29 PRIV_DIRECT and bit 30 DMEM_APERTURES",
            "envytools places VM_PAGES_LOG2 at 19:16 and leaves 20-26 unnamed; NVIDIA places TAG_WIDTH at 20:16 "
            "and DMEM_TAG_WIDTH at 25:21",
        ],
        "names": [
            _name("CAPS2", "envytools",
                  "rnndb/falcon.xml:272-304; docs/hw/falcon/io.rst:110 (UC_CAPS2)",
                  "register GT215-; bits 27-31 GF119-; " + _ENVT,
                  "community_documented", "reported",
                  fields=[
                      _field("VERSION", "3:0", "values V3=3, V4=4, V5=5, V6=6"),
                      _field("CRYPT", "5:4", "values NONE=0, HEAVY=3"),
                      _field("SUBVERSION", "7:6", "values V0=0, V1=1"),
                      _field("CODE_PORTS", "11:8", "documented as # of CODE access ports?"),
                      _field("DATA_PORTS", "15:12", "# of DATA access ports"),
                      _field("VM_PAGES_LOG2", "19:16", "# of valid bits in code page number"),
                      _field("UNK27", "27", "priv debug (GF119-)"),
                      _field("IO_ADDR_TYPE", "29:28", "INDEXED=0, SIMPLE=2, FULL=3 (GF119-)"),
                      _field("UAS", "30", "unified address space (GF119-)"),
                      _field("UNK31", "31", "auto fill (GF119-)"),
                  ]),
            _name("HWCFG1", "nvidia_ogkm",
                  "nvswitch/lr10/dev_soe_ip.h:38-86 and dev_falcon_v4.h:32-80",
                  _NV_PUB + "; core rev init 6 in SOE lr10 header",
                  "vendor_documented", "reported",
                  aliases=["NV_PFALCON_FALCON_HWCFG1", "NV_SOE_FALCON_HWCFG1",
                           "falcon_falcon_hwcfg1_r", "psec_falcon_hwcfg1_r"],
                  fields=[
                      _field("CORE_REV", "3:0", "SOE init 6; VERSION in envytools"),
                      _field("SECURITY_MODEL", "5:4", "NONE=0, LIGHT=2, HEAVY=3; SOE init HEAVY"),
                      _field("CORE_REV_SUBVERSION", "7:6", "SOE init 0"),
                      _field("IMEM_PORTS", "11:8", "SOE init 1; envytools CODE_PORTS"),
                      _field("DMEM_PORTS", "15:12", "SOE init 1; envytools DATA_PORTS"),
                      _field("TAG_WIDTH", "20:16", "SOE init 0x10 (16)"),
                      _field("DMEM_TAG_WIDTH", "25:21", "SOE init 0x10 (16); nvgpu tu104 hw_psec exposes this field"),
                      _field("DBG_PRIV_BUS", "27", "SOE init 1"),
                      _field("CSB_SIZE_16M", "28", "SOE init 0"),
                      _field("PRIV_DIRECT", "29", "SOE init 0"),
                      _field("DMEM_APERTURES", "30", "SOE init 1; conflicts with envytools UAS name"),
                      _field("IMEM_AUTOFILL", "31", "SOE init 1"),
                  ],
                  note="nvgpu gm20b hw_falcon only names imem_ports/dmem_ports; tu104 hw_psec names "
                       "dmem_tag_width 25:21; full field list is from the SOE lr10 headers"),
        ],
    },
    "0x160": {
        "conflicts": [
            "same offset has envytools UAS_IO_WINDOW and TSEC FALCON_CMEMBASE; no NVIDIA GPU Falcon header names it",
        ],
        "names": [
            _name("UAS_IO_WINDOW", "envytools",
                  "rnndb/falcon.xml:344; docs/hw/falcon/io.rst:120",
                  "GF119-; " + _ENVT, "community_documented", "reported",
                  fields=[], note="documented as UAS I[] space window; rnndb align=0x40000"),
            _name("TSEC_FALCON_CMEMBASE", "libtegra",
                  "src/tsec/registers.rs (TSEC_FALCON_CMEMBASE); Switchbrew TSEC page lists the same name/offset",
                  "Tegra TSEC Falcon engine; not evidenced as an NVIDIA GPU PMU name",
                  "community_documented_engine_specific", "reported",
                  aliases=["FALCON_CMEMBASE", "CMEMBASE"],
                  fields=[_field("VAL", "31:18", "Switchbrew/libtegra field range")]),
        ],
    },
    "0x164": {
        "conflicts": [
            "name differs: envytools UAS_CONFIG versus TSEC FALCON_DMEMAPERT; bit 16 ENABLE agrees, "
            "and TSEC names low bits 0:7 and 8:11 that envytools leaves as UNK0",
        ],
        "names": [
            _name("UAS_CONFIG", "envytools",
                  "rnndb/falcon.xml:345-348; docs/hw/falcon/io.rst:121",
                  "GF119-; " + _ENVT, "community_documented", "reported",
                  fields=[_field("UNK0", "11:0"), _field("ENABLE", "16")]),
            _name("TSEC_FALCON_DMEMAPERT", "libtegra",
                  "src/tsec/registers.rs (TSEC_FALCON_DMEMAPERT); same fields on Switchbrew TSEC page",
                  "Tegra TSEC Falcon engine; bit 16 ENABLE is corroborated on GP104/GV100 PMU by phase-1 "
                  "firmware writing I/O 0x164 = 0x107a6 before high-address accesses",
                  "community_documented_engine_specific", "reported",
                  aliases=["FALCON_DMEMAPERT", "DMEMAPERT"],
                  fields=[
                      _field("TIME_OUT", "7:0"), _field("TIME_UNIT", "11:8"),
                      _field("ENABLE", "16"), _field("LDSTQ_NUM", "19:17"),
                  ],
                  note="phase-1 F3 evidence names the high-address external register aperture and ties "
                       "its enable to this bit 16; the aperture data path is not modelled here"),
        ],
    },
    "0x168": {
        "conflicts": [
            "name differs: envytools UAS_FAULT_ADDR versus NVIDIA/TSEC EXTERRADDR",
        ],
        "names": [
            _name("UAS_FAULT_ADDR", "envytools",
                  "rnndb/falcon.xml:349; docs/hw/falcon/io.rst:122 (UAS list)",
                  "GF119-; " + _ENVT, "community_documented", "reported"),
            _name("EXTERRADDR", "nvidia_ogkm",
                  "nvswitch/lr10/dev_soe_ip.h:27-28",
                  _NV_PUB, "vendor_documented", "reported",
                  aliases=["NV_SOE_FALCON_EXTERRADDR", "NV_PFALCON_FALCON_EXTERRADDR",
                           "falcon_falcon_exterraddr_r", "psec_falcon_exterraddr_r"],
                  fields=[_field("ADDR", "31:0")]),
            _name("TSEC_FALCON_EXTERRADDR", "libtegra",
                  "src/tsec/registers.rs; Switchbrew TSEC page EXTERRADDR",
                  "Tegra TSEC Falcon engine", "community_documented_engine_specific", "reported",
                  aliases=["FALCON_EXTERRADDR"],
                  fields=[_field("ADDR", "31:0")]),
        ],
    },
    "0x16c": {
        "conflicts": [
            "envytools TYPE is bits 24:26; NVIDIA and TSEC STAT are bits 24:27 (4 bits); NVIDIA SOE "
            "defines ACK_POS=0 and ACK_TOUT=1",
        ],
        "names": [
            _name("UAS_FAULT_STATUS", "envytools",
                  "rnndb/falcon.xml:350-354",
                  "no variant attribute in rnndb; " + _ENVT, "community_documented", "reported",
                  fields=[_field("PC", "23:0"), _field("TYPE", "26:24", "comment in rnndb: ???"),
                          _field("VALID", "31", "write 0 to clear")]),
            _name("EXTERRSTAT", "nvidia_ogkm",
                  "nvswitch/lr10/dev_soe_ip.h:29-37",
                  _NV_PUB, "vendor_documented", "reported",
                  aliases=["NV_SOE_FALCON_EXTERRSTAT", "NV_PFALCON_FALCON_EXTERRSTAT",
                           "falcon_falcon_exterrstat_r", "psec_falcon_exterrstat_r"],
                  fields=[_field("PC", "23:0"), _field("STAT", "27:24", "ACK_POS=0, ACK_TOUT=1"),
                          _field("VALID", "31")]),
            _name("TSEC_FALCON_EXTERRSTAT", "libtegra",
                  "src/tsec/registers.rs; Switchbrew TSEC page EXTERRSTAT",
                  "Tegra TSEC Falcon engine", "community_documented_engine_specific", "reported",
                  aliases=["FALCON_EXTERRSTAT"],
                  fields=[_field("PC", "23:0"), _field("STAT", "27:24"), _field("VALID", "31")]),
        ],
    },
    "0x240": {
        "conflicts": [
            "envytools UNK240 exposes SEC_MODE bits 1:0; NVIDIA calls the register SCTL and names "
            "bits 0/1 LSMODE/HSMODE plus additional fields",
        ],
        "names": [
            _name("UNK240", "envytools",
                  "rnndb/falcon.xml:413-419; docs/hw/falcon/io.rst:150 (???)",
                  "GM204-; " + _ENVT, "community_documented", "reported",
                  fields=[_field("SEC_MODE", "1:0", "values NS=0, LS=1, HS=2")]),
            _name("SCTL", "nvidia_ogkm",
                  "nvswitch/lr10/dev_soe_ip.h:339-360",
                  "SOE/NVSwitch lr10; nvgpu falcon_falcon_sctl_r at 0x240 on gm20b/gv100/tu104 and "
                  "pwr_falcon_sctl_r at 0x10a240 on gv100",
                  "vendor_documented", "reported",
                  aliases=["NV_SOE_FALCON_SCTL", "falcon_falcon_sctl_r", "pwr_falcon_sctl_r",
                           "psec_falcon_sctl_r"],
                  fields=[
                      _field("LSMODE", "0"), _field("HSMODE", "1"),
                      _field("LSMODE_LEVEL", "5:4", "alias UCODE_LEVEL"),
                      _field("DEBUG_PRIV_LEVEL", "9:8"),
                      _field("RESET_LVLM_EN", "12"), _field("STALLREQ_CLR_EN", "13"),
                      _field("AUTH_EN", "14"),
                  ],
                  note="nvgpu headers only document the SCTL register address; the field names are from "
                       "the SOE lr10 header"),
        ],
    },
    "0x244": {
        "conflicts": [
            "envytools has only the comment 'something at 244+' (no name); TSEC sources call it SSTAT or "
            "SERRSTAT; no NVIDIA published GPU Falcon header names it",
        ],
        "names": [
            _name("TSEC_FALCON_SSTAT", "libtegra",
                  "src/tsec/registers.rs (TSEC_FALCON_SSTAT at TSEC offset 0x1244 / Falcon offset 0x244)",
                  "Tegra TSEC Falcon engine; phase-1 GP104/GV100 PMU firmware also reads I/O 0x244 bit 31",
                  "community_documented_engine_specific", "reported",
                  aliases=["SSTAT", "FALCON_SSTAT"],
                  fields=[_field("MEMPROT_VIO", "31", "memory protection violation")],
                  note="GPU PMU association is from phase-1 F3 firmware evidence (I/O read wrapper checks "
                       "bit 31); not a published NVIDIA GPU PMU name"),
            _name("SERRSTAT", "switchbrew",
                  "Switchbrew TSEC page (SSTAT/SERRSTAT; marked unofficial name in the source table)",
                  "Tegra TSEC Falcon engine; same offset as TSEC_FALCON_SSTAT",
                  "unofficial_community", "reported",
                  fields=[_field("MEMPROT_VIO", "31", "described as set on memory protection violation")],
                  note="name variant SSTAT/SERRSTAT kept separately from libtegra TSEC_FALCON_SSTAT"),
        ],
    },
    "0x268": {
        "conflicts": [
            "no envytools rnndb name and no NVIDIA published GPU Falcon header name in the cited sources",
        ],
        "names": [
            _name("DMEM_BOUNDARY", "nvdriver",
                  "src/nvidia/src/gpu/pmu_dmem.rs, pmu_ls_start.rs, falcon_ls_start.rs, acr_load.rs",
                  "GP104/GV100 PMU identity and behavior from phase-1 F3 evidence: firmware I/O 0x268; "
                  "nvdriver reports/original-mmiotrace-b3-first/b3-bar0.txt (not distributed with vbios-lab) records "
                  "register 0x10a268=0x100 on the traced board; nvdriver calls the register DMEM_BOUNDARY",
                  "supported", "supported",
                  aliases=["FALCON_DMEM_BOUNDARY"],
                  fields=[], note="nvdriver uses (value << 8) as a DMEM port byte boundary and sets "
                                  "PROTECTED bit 28 in DMEM_CONTROL 0x10a1c0 when an offset >= boundary; "
                                  "the name is a community/nvdriver reconstruction, not an NVIDIA header"),
        ],
    },
    "0x26c": {
        "unidentified": True,
        "conflicts": [],
        "names": [],
        "note": "unidentified: no public header, envytools rnndb, TSEC source, nvdriver source or cited "
                "trace defines this offset; phase-1 firmware reads it, clears bit 0 and writes it back "
                "before f9/3. No name is assigned.",
    },
}

def falcon_names(address):
    """Attributed Falcon names for a full register address, or None if outside the known block/offsets."""
    a = int(address, 0) if isinstance(address, str) else int(address)
    for base, block in FALCON_BLOCKS.items():
        if base <= a < base + 0x1000:
            offset = a - base
            key = "0x%x" % offset
            if key not in REGISTERS:
                return None
            entry = copy.deepcopy(REGISTERS[key])
            return {"address": "0x%x" % a, "base": "0x%x" % base, "offset": key,
                    "block": block["engine"], "name_layer": LAYER_NOTE,
                    "block_applicability": block["applicability"], **entry}
    return None
