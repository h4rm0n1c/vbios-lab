"""What the importers of stock's driver share: where the sources are, and the ids.
Not an importer (the name starts with _). Each importer lists this file in SOURCES, so that a change here runs it again."""
from pathlib import Path

import nvx_where

HERE = Path(__file__).resolve().parents[1]
LAYERS = nvx_where.DEPS / "layers"                      # names and checked meanings (data/layers.tar.xz)
RUNS = nvx_where.DEPS / "runs"                          # saved results of offline runs (data/runs.tar.xz)
INSN = nvx_where.DEPS / "nv-instructions.sqlite"        # the two indexes: README.md, "The index"
INDEX = nvx_where.DEPS / "nv-receivers.sqlite"
HELPER = Path(__file__).resolve()


def layer_tools(layers):
    """nvx_layers set to that folder: its rules for what counts as known."""
    import nvx_layers
    nvx_layers.LAYERS = layers
    return nvx_layers


def table_files(layers, *names):
    return [p for n in names if (p := layers / n).is_file()]


def fn(name, image="stock"):
    return f"fn:{image}:{name}"


def cls(name):
    """The class of the receiver index without its role: ctrl:X is the object X, X@158 a place in X."""
    return name.removeprefix("ctrl:").partition("@")[0] if name and not name.startswith("static:") else None


def obj(name):
    return f"obj:stock:{name}"


def field(name, off):
    return f"field:stock:{name}+{off:#x}"


def reg(addr):
    return f"reg:0x{addr:06x}"


def ctrl(number):
    return f"ctrl:0x{number:08x}"


def sqlite(path):
    import sqlite3
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)
