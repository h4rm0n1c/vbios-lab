"""Where the tools find their inputs: the folder `deps` beside this file, which setup.sh fills, and vbios-lab, which is the folder above. NVX_DEPS names another folder;
NVX_NVDRIVER, NVX_VBIOSLAB, NV_KERNEL_O_BINARY and NVX_V100 name one input each."""
import os
from pathlib import Path

DEPS = Path(os.environ.get("NVX_DEPS") or Path(__file__).resolve().parent / "deps")
NVDRIVER = Path(os.environ.get("NVX_NVDRIVER") or DEPS / "nvdriver")
VBIOSLAB = Path(os.environ.get("NVX_VBIOSLAB") or Path(__file__).resolve().parent.parent)
OGKM = DEPS / "open-gpu-kernel-modules"
ENVYDIS = DEPS / "envytools/build/envydis/envydis"
OBJECT = Path(os.environ.get("NV_KERNEL_O_BINARY") or DEPS / "nv-kernel.o_binary")
GM107_TRACE = "gm107-start"                       # the name of the trace in deps/config.json
GM107, GM107_ROM = DEPS / "gm107/qemu.log.gz", DEPS / "gm107/vbios.rom"
V100 = Path(os.environ.get("NVX_V100") or DEPS / "v100")
P40_TRACE, P40_ROM = DEPS / "p40/trace.txt.gz", DEPS / "p40/vbios.rom"
ROMS, CENSUS = DEPS / "roms", DEPS / "census"
os.environ.setdefault("VBIOSLAB_CONFIG", str(DEPS / "config.json"))
