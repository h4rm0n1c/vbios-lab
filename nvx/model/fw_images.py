"""All firmware images of stock's driver and of the picked VBIOS files: what each is, whether it can be read, and which function of the
driver names it. An image that cannot be read has no items: nothing is guessed about it."""
from model import _fw

SOURCES = _fw.sources()


def facts(emit):
    for image in _fw.read(_fw.CENSUS)["images"]:
        item = f"img:{image['id']}"
        unreadable = None if "census" in image else {"encrypted": "encrypted (entropy above 7.9): cannot be read",
                                                     "riscv": "RISC-V code: the census reads Falcon code only", "empty": "no code"}[image["kind"]]
        attrs = {k: image[k] for k in ("sha256", "size", "unit", "chips", "desc", "also", "source", "sections", "kind") if k in image}
        for k in ("isa", "call_check"):
            if k in image:
                attrs[k] = image[k]
        if "layout" in image:
            attrs["load"] = image["layout"]["basis"]
        if unreadable:
            attrs["not_counted"] = {k: unreadable for k in ("functions", "structures", "fields", "registers", "tables", "interrupts", "commands", "call sites")}
        emit.node(item, **attrs)
        for f in image["loader"]:
            emit.link(f"fn:stock:{f}", "starts", item, "D", f"the function names the packed record {image['desc']} or its bundle",
                      chips=",".join(image["chips"]))
