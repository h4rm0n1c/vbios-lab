"""What the firmware importers (fw_*) share: the cache of nvx_fwcensus and the translation of one image's census into items and links.
Not an importer. The cache is made by `python3 nvx_fwcensus.py build`; nothing is disassembled here."""
import gzip
import json
from pathlib import Path

from model import _stock as s

HELPER = Path(__file__).resolve()
CENSUS = "fw-census.json.gz"
RUNS = s.RUNS / "fw-runs.json"
# Host address of a Falcon's registers and how an I/O port maps to it: the PMU's ports are the offsets (nouveau, gf119 and later); of the
# others the port is the offset times 0x40 (nvx_fecs runs stock's FECS by that rule). "I" where nothing of ours has run it.
UNITS = {"pmu": (0x10a000, 0, "D"), "fecs": (0x409000, 6, "D"), "gpccs": (0x41a000, 6, "D"), "sec2": (0x87000, 6, "I"),
         "nvdec": (0x84000, 6, "I"), "nvenc": (0x1c8000, 6, "I")}
# envytools, Falcon: registers of the core and the sources of the interrupt controller.
CORE = {0x0: "IRQSSET", 0x4: "IRQSCLR", 0x8: "IRQSTAT", 0xc: "IRQMODE", 0x10: "IRQMSET", 0x14: "IRQMCLR", 0x18: "IRQMASK", 0x1c: "IRQDEST",
        0x40: "MAILBOX0", 0x44: "MAILBOX1", 0x100: "CPUCTL", 0x104: "BOOTVEC"}
SOURCE_BITS = {0: "periodic timer", 1: "watchdog", 2: "method FIFO", 3: "channel switch", 4: "halt", 5: "external access error",
               6: "software 0 (SWGEN0)", 7: "software 1 (SWGEN1)"}


def path(name):
    return s.nvx_where.CENSUS / name


def read(name):
    with gzip.open(path(name), "rt") as f:
        return json.load(f)


def sources(name=CENSUS):
    return lambda: [HELPER, s.HELPER, path(name)]


def fn(image, address):
    return f"fn:{image}:{address if isinstance(address, str) else f'0x{address:x}'}"


def code(emit, wanted):
    """Items and links of each image with a census whose unit `wanted` accepts."""
    for image in read(CENSUS)["images"]:
        if "census" in image and wanted(image["unit"]):
            one(emit, image)


def one(emit, image):
    name, unit, c = image["id"], image["unit"], image["census"]
    chips = ",".join(image["chips"])
    base, shift, sure = UNITS.get(unit, (None, 0, "I"))
    functions = {int(a, 16): row for a, row in c["functions"].items()}

    def link(src, rel, dst, grade, proof, chips=chips):
        emit.link(src, rel, dst, grade, proof, chips=chips)

    def node(id, *a, **k):
        emit.node(id, *a, **k)

    def at(pc):
        return f"{name} {pc:#x}"

    unfixed = {}
    for f, pc in c["pri_sites"]:
        unfixed[f] = unfixed.get(f, 0) + 1
    for a, row in functions.items():
        node(fn(name, a), listed=True, size=row["size"], found=row["why"], **({"pri_sites": unfixed[a]} if a in unfixed else {}))
    for address, label in image.get("names", {}).items():
        if int(address, 16) in functions:
            node(fn(name, int(address, 16)), label, "D", listed=True)
    for f, a, rw in c["accessors"]:
        node(fn(name, f), f"passes argument {a} to the register port ({rw})", "I")
    share, n = image.get("call_check", (1.0, 0))
    checked = share >= 0.5 or n <= 20                   # else the load address is wrong, so the targets are no more than a guess
    for f, t, pc in c["calls"]:
        if f in functions and t in functions:
            link(fn(name, f), "calls", fn(name, t), "D" if checked else "I", at(pc))
    for f, pc in c["icalls"]:
        item = f"icall:{name}:0x{pc:x}"
        node(item, listed=True, function=fn(name, f))
        link(fn(name, f), "calls", item, "D", at(pc))

    seen = set()

    def once(src, rel, dst, grade, proof):
        if (src, rel, dst) not in seen:
            seen.add((src, rel, dst))
            link(src, rel, dst, grade, proof)

    def place(obj, off):
        item = f"field:{name}:{obj}+0x{off:x}"
        once(item, "part_of", f"obj:{name}:{obj}", "D", "accesses by this base")
        return item

    def where(obj, off):
        return f"dmem:{name}:0x{off:x}" if obj == "g" else place(obj, off)

    for f, obj, off, rw, pc in c["dmem"]:
        once(fn(name, f), "writes" if rw == "W" else "reads", where(obj, off), "D", at(pc))
    for obj, off, target in c["ptr"]:
        once(where(obj, off), "points_to", f"obj:{name}:{target}", "D", "the value loaded from here is used as a base")
    for f, a, rw, pc in c["tables"]:
        node(f"dmem:{name}:0x{a:x}", table=True)
        once(fn(name, f), "writes" if rw == "W" else "reads", f"dmem:{name}:0x{a:x}", "D", f"{at(pc)}: indexed")

    for f, port, rw, pc in c["ports"]:
        item = f"io:{unit}:0x{port:x}"
        once(fn(name, f), "writes" if rw == "W" else "reads", item, "D", at(pc))
        if base is None:
            continue
        host = base + (port >> shift)
        if host - base >= 0x4000:
            continue
        once(item, "same_as", s.reg(host), sure, f"Falcon of {unit} at {base:#x}, port {'as is' if not shift else '/ 0x40'}")
        once(fn(name, f), "writes" if rw == "W" else "reads", s.reg(host), sure, f"{at(pc)}: port {port:#x}")
        if host - base in CORE:
            node(s.reg(host), f"{unit.upper()} Falcon {CORE[host - base]}", "P")
    for f, a, rw, pc, via in c["pri"]:
        grade = "I" if via == "aperture" or sure == "I" else "D"
        once(fn(name, f), "writes" if rw == "W" else "reads", s.reg(a), grade, f"{at(pc)}: {via}" + (", direction not known" if rw == "?" else ""))

    for vector, t, f, pc in c["vectors"]:
        item = f"irq:{unit}-{vector}"
        node(item, f"Falcon {vector} of {unit}", "P")
        link(fn(name, f), "writes", item, "D", f"{at(pc)}: sets the vector")
        if t in functions:
            link(item, "handles", fn(name, t), "D", at(pc))
    for f, value, pc in c["enables"]:
        if base is None:
            continue
        for bit in range(32):
            if value >> bit & 1:
                item = f"irq:0x{base + 8:06x}:{bit}"
                if bit in SOURCE_BITS:
                    node(item, f"{unit}: {SOURCE_BITS[bit]}", "P")
                link(fn(name, f), "writes", item, sure, f"{at(pc)}: enables it (IRQMSET {value:#x})")

    for u, function, handler, dispatcher, how in image.get("commands", ()):
        item = f"cmd:pmu:0x{u:02x}:0x{function:02x}"
        node(item, listed=True)
        target = handler if handler is not None else dispatcher
        if fn(name, target) not in emit.nodes:
            node(fn(name, target), listed=True)
        link(item, "handles", fn(name, target), "D", f"{name}: compare tree of the dispatcher at {dispatcher:#x}: {how}")
    complete = ["commands"] if image.get("commands") else []
    node(f"img:{name}", complete=complete, not_counted={"tables": "a Falcon image has no VBIOS tables; its indexed data are dmem items",
                                                       "structures": "" } if not c["dmem"] else {"tables": "a Falcon image has no VBIOS tables"})
