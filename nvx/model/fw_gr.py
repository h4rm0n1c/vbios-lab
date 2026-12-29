"""The census of stock's GR firmware images (model/_fw.py)."""
from model import _fw

SOURCES = _fw.sources()


def facts(emit):
    _fw.code(emit, lambda unit: unit in ("fecs", "gpccs"))
