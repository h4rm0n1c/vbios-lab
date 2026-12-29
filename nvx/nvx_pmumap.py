"""The firmware handler of a PMU command, from the dispatchers' own compare trees (used by nvx_fwcensus.py).

[D] For each unit's dispatcher, the walk follows the one byte that selects the function (byte 2 of
the request) for all 256 values. Branches on anything else are not taken (they lead to the reject path of a short request). The handler
is where the last branch on the function byte arrives; values that arrive where most others arrive are "not accepted".
min_size: request bytes (hex, without the 0x14-byte queue header) that the dispatcher asks for before it accepts the function.
"""
import re

TESTS = {"a": lambda v, n: v > n, "ae": lambda v, n: v >= n, "b": lambda v, n: v < n, "be": lambda v, n: v <= n,
         "e": lambda v, n: v == n, "ne": lambda v, n: v != n}


def walk(code, index, start, value):
    """(handler, minimum size) for one function byte."""
    at, byte, held, handler, first, size, number = index[start], None, None, None, None, None, {}
    for _step in range(400):
        pc, text, base = code[at]
        at += 1
        if m := re.match(r"ld b8 (\$r\d+) D\[\$r\d+\+0x2\]$", text):
            byte = m[1]
        elif byte and (m := re.match(r"bra b8 (\$r\d+) (0x[0-9a-f]+) (e|ne) (0x[0-9a-f]+)$", text)) and m[1] == byte:
            if TESTS[m[3]](value, int(m[2], 16)):
                at = index[int(m[4], 16) - base]
            handler = code[at][0]
        elif m := re.match(r"cmp (b\d+) (\$r\d+) (\S+)$", text):
            held = int(m[3], 16) if m[2] == byte and m[1] == "b8" and m[3].startswith("0x") else None
            if m[1] == "b16" and first is None:             # the length test: a first tree only chose the length
                size = int(m[3], 16) - 0x13 if m[3].startswith("0x") else size
                first, handler = handler, None
        elif m := re.match(r"add b16 \$r\d+ (\$r\d+) 0x14$", text):
            size = number.get(m[1], size)
        elif m := re.match(r"bra (a|ae|b|be|e|ne) (0x[0-9a-f]+)$", text):
            if held is not None:
                if TESTS[m[1]](value, held):
                    at = index[int(m[2], 16) - base]
                handler = code[at][0]
        elif m := re.match(r"lbra (0x[0-9a-f]+)$", text):
            at = index[int(m[1], 16)]
            if handler == pc:
                handler = code[at][0]
        elif text.startswith(("lcall", "call", "ret", "exit")):
            if first is not None or text.startswith(("ret", "exit")):      # after the length test, the first call is the work
                break
        elif m := re.match(r"(?:mov(?: b32)?|sethi|clear b\d+|ld b\d+) (\$r\d+)(?: (0x[0-9a-f]+))?$", text.split(" D[")[0]):
            if m[2] and text.startswith("mov"):
                number[m[1]] = int(m[2], 16)
            if m[1] == byte:
                byte = None
    return handler or first, size


def fixed_answer(code, at):
    """The status a block answers without doing anything: `mov $r0 STATUS` and a jump, before any call."""
    m = re.match(r"mov (\$r\d+) (0x[0-9a-f]+)$", code[at][1])
    return int(m[2], 16) if m and code[at + 1][1].startswith("lbra") else None
