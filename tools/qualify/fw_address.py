#!/usr/bin/env python3
"""Criterion Q8: fw_index function starts and each access's function on the four stock LS images.

The expected starts are recomputed here from fw_layout and fw_disasm alone, through the real stdio MCP server:
every call / lcall target converted with the layout descriptor's app_start_offset (a call made by the bootloader
to the bootloader's own IMEM range with its IMEM offset), plus payload 0 and the application's first byte and
entry. All are compared with fw_index `functions`; `function` is checked for --samples evenly spaced accesses
(and counted for all). Needs the configured stock object and envytools. Takes some minutes per image.
"""
import argparse
import bisect
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mcpclient import Client  # noqa: E402
from reply_parts import Crawl  # noqa: E402

# chip, image record, layout descriptor record
IMAGES = (("GP104", "0x114f698", "0x114f680"), ("GV100", "0x114f6f8", "0x114f6e0"),
          ("GP104", "0x1153af0", "0x1153b08"), ("GV100", "0x1153b38", "0x1153b50"))
ROW = re.compile(r"\s*([0-9a-f]+):\s*(?:[0-9a-f]{2}\s+)+(?:[A-Z]+\s+)?(.*?)\s*$")
TIMEOUT = 900


def ask(client, name, arguments):
    """The tool's whole reply, read through reply_part when it is over the budget."""
    reply = client.call(name, arguments, TIMEOUT)
    body = reply.payload
    if not reply.is_error:
        return body
    error = body.get("error") or {}
    if error.get("type") != "reply_too_large":
        raise RuntimeError(f"{name}: {reply.text[:400]}")
    return Crawl(client, TIMEOUT, 10 ** 9).outline(error["next_request"])


def listing(client, chip, image, size):
    """{pc: text} of the whole payload, decoded in fw_disasm windows that each start at an instruction."""
    rows, offset = {}, 0
    while offset < size:
        length = min(512, size - offset)
        text = ask(client, "fw_disasm", {"source": "stock", "chip": chip, "image": image,
                                         "offset": offset, "length": length})["disassembly"]
        window = [(int(m.group(1), 16), m.group(2)) for m in map(ROW.match, text.splitlines()) if m]
        if not window:
            raise RuntimeError(f"no instruction rows at 0x{offset:x}")
        if offset + length < size:  # the last row can be cut by the window; decode it again
            if len(window) < 2:
                raise RuntimeError(f"cannot advance past 0x{offset:x}")
            offset = window.pop()[0]
        else:
            offset = size
        rows.update(window)
    return rows


def check(client, chip, image, layout, samples):
    fields = ask(client, "fw_layout", {"chip": chip, "descriptor": layout})["fields"]
    app, boot = fields["app_start_offset"], fields["bootloader_start_offset"]
    boot_imem, size = fields["bootloader_imem_offset"], app + fields["app_size"]
    expected = {0, app, app + fields["app_imem_entry"]}
    for pc, text in listing(client, chip, image, size).items():
        m = re.match(r"l?call\s+0x([0-9a-f]+)$", text)
        if m:
            target = int(m.group(1), 16)
            bootloader = pc < app and boot_imem <= target < boot_imem + app - boot
            payload = target - boot_imem + boot if bootloader else target + app
            if payload < size:
                expected.add(payload)
    index = ask(client, "fw_index", {"chip": chip, "image": image})
    got = {int(x, 16) for x in index["functions"]}
    order = sorted(expected)
    accesses = index["dmem_accesses"]

    def wrong(a):
        return a["function"] != order[bisect.bisect_right(order, a["pc"]) - 1]

    picked = [accesses[i * len(accesses) // samples] for i in range(min(samples, len(accesses)))]
    return {"chip": chip, "image": image, "app_start_offset": app, "schema": index["schema"],
            "expected_starts": len(expected), "reported_starts": len(got), "matching": len(expected & got),
            "missing": len(expected - got), "extra": len(got - expected),
            "sampled_accesses": len(picked), "sampled_wrong": sum(map(wrong, picked)),
            "accesses": len(accesses), "accesses_wrong": sum(map(wrong, accesses))}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tree", default=str(HERE.parent.parent), help="checkout whose server is tested")
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--image", action="append", help="image record to check (default: all four)")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="vbios-lab-q8-") as work:
        client = Client(args.tree, dict(os.environ), work, os.path.join(work, "stderr.log"))
        try:
            client.start()
            results = [check(client, *entry, args.samples) for entry in IMAGES
                       if not args.image or entry[1] in args.image]
        finally:
            client.close()
    passed = bool(results) and all(r["missing"] == r["extra"] == r["sampled_wrong"] == 0 and
                                   r["sampled_accesses"] == args.samples for r in results)
    for r in results:
        print(json.dumps(r))
    print("Q8", "PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
