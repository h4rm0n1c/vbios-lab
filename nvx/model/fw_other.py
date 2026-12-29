"""The census of the other Falcon images: ACR and boot loaders, NVDEC, NVENC, display, the rest and the VBIOS's own ucodes."""
from model import _fw

SOURCES = _fw.sources()


def facts(emit):
    _fw.code(emit, lambda unit: unit not in ("pmu", "sec2", "fecs", "gpccs"))
