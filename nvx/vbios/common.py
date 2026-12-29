"""Paths, tables and the parts of stock that every step needs."""
import csv, json, os, sqlite3
from functools import cached_property
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data" / "vbios"
DEPS = Path(os.environ.get("NVX_DEPS") or HERE.parent / "deps")


class Bad(Exception):
    """The question or an input is wrong: exit code 2 and one line, no traceback."""


def read(path, delimiter="\t"):
    try:
        with open(path, newline="", encoding="utf8") as f: return list(csv.DictReader(f, delimiter=delimiter))
    except FileNotFoundError: raise Bad(f"{path} is missing") from None


def write(path, rows, columns=None):
    rows = list(rows)
    with open(path, "w", newline="", encoding="utf8") as f:
        w = csv.DictWriter(f, columns or list(rows[0]), delimiter="\t", lineterminator="\n", extrasaction="ignore")
        w.writeheader(); w.writerows(rows)


def data(name): return read(DATA / f"{name}.tsv")


def database(path, change=False):
    if not Path(path).exists(): raise Bad(f"{path} is missing")
    return sqlite3.connect(path if change else f"file:{path}?mode=ro", uri=not change)


class Inputs:
    """The input folder: the ROM, the recording, the stock code, the reviewed names and the model without VBIOS links."""

    def __init__(self, folder):
        self.folder = Path(folder or DEPS / "vbios").resolve()
        if not self.folder.is_dir(): raise Bad(f"{self.folder} is missing: run setup.sh with the VBIOS, or name the folder with --inputs or NVX_VBIOS_INPUTS")
        self.rom_path, self.recording = self.folder / "gm107-vbios.rom", self.folder / "recording"
        self.stock, self.names, self.model = self.folder / "stock", self.folder / "names", self.folder / "model-base.sqlite"

    @cached_property
    def rom(self): return self.rom_path.read_bytes()

    @cached_property
    def index(self): return json.loads((self.recording / "index.json").read_text())

    @cached_property
    def functions(self):
        """Address in the recording -> function."""
        return {int(a): n for a, n in self.index["functions"].items()}

    @cached_property
    def code(self): return database(self.stock / "nv-instructions.sqlite")

    @cached_property
    def shift(self):
        """What to take off an address of the recording to get the address in the stock file: one number for all functions."""
        starts = dict(self.code.execute("select name,min(start) from func group by name having count(*)=1"))
        found = {a - starts[n] for a, n in self.functions.items() if n in starts}
        if len(found) != 1: raise Bad(f"the recording and the stock code do not fit: {len(found)} distances")
        return found.pop()


def environment(name, given): return given or os.environ.get(name)
