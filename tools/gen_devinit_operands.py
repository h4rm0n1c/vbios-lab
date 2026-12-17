#!/usr/bin/env python3
"""Generate opcode layout metadata from NVIDIA's devinit.xml.

Usage: python3 tools/gen_devinit_operands.py PATH/TO/devinit.xml
The output is metadata only; runtime parsing never reads the XML.
"""
import pathlib
import sys
import xml.etree.ElementTree as ET


def generate(source):
    root = ET.parse(source).getroot()
    rows = {}
    for opcode in root.iter("opcode"):
        value = int(opcode.get("value"), 0)
        layout = opcode.find("layout")
        if layout is None:
            continue
        fields, offset, fixed = [], 1, 1  # include opcode byte
        in_array = False
        for child in layout:
            if child.tag == "parameter":
                width = int(child.get("size")) // 8
                fields.append((child.get("name"), offset, width, False))
                offset += width
                fixed = offset
            elif child.tag == "array":
                in_array = True
                for param in child.iter("parameter"):
                    width = int(param.get("size")) // 8
                    fields.append((param.get("name"), offset, width, True))
                    offset += width
        rows[value] = (opcode.get("id"), fixed, fields)
    return rows


def render(rows):
    lines = ["\"\"\"Generated from NVIDIA devinit.xml by tools/gen_devinit_operands.py.\"\"\"", "LAYOUTS = {"]
    for op, (name, fixed, fields) in sorted(rows.items()):
        lines.append("    0x%02x: (%r, %d, %r)," % (op, name, fixed, fields))
    lines.append("}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: gen_devinit_operands.py PATH/TO/devinit.xml")
    target = pathlib.Path(__file__).resolve().parents[1] / "vbioslab" / "devinit_layouts.py"
    target.write_text(render(generate(sys.argv[1])), encoding="utf-8")
    print(target)
