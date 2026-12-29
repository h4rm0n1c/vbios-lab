#!/usr/bin/env python3
"""recording.py --tree CLONE [--commit C] [--out FILE] DIR: send every control of one recording of the stock driver to nvdriver's
test node and compare each reply with the reply that the card gave to that very call. Local files only.

Per call: same, differs, not answered (the card answers with OK, nvdriver refuses), node lacks the fact (the difference rests on a
fact that the test node cannot have: nvx_replay.LACKS), could not compare. "accepted" (nvdriver's status
is OK) is counted apart: it says nothing about the data. Words that are masked, hold a handle or an address, or differ between calls
with the same request (time, counter) are not compared. Stock's offline world runs too, for the register values that the node needs."""
import argparse, collections, json, struct, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import collect
import nvx_replay as rp

GPU_IDS = 0x201                      # GPU_GET_ATTACHED_IDS
UNSENT = {"alloc": "alloc", "free": "free", "map": "map", "uvm": "uvm", "ioctl": "other ioctl"}


def calls(folder, strict=True):
    """One dict for each recorded request; controls that can be sent have a `row` in the form of requests.tsv. `strict`: a
    request is not sent when the recorder saw a word that may be a pointer and saved no list (`unfollowed`). Not strict: only
    when that word is in the address ranges of a program."""
    paths = sorted(Path(folder).glob("*.jsonl"))
    secrets, out = collect.secrets_of(paths), []
    for path in paths:
        classes, made = {}, set()
        for r in collect.records(path):
            collect.note_handle(r, made)
            nr, uvm = int(r["nr"], 16), "uvm" in r.get("dev", "")
            top, back = bytes.fromhex(r["in"]), bytes.fromhex(r.get("out") or r["in"])
            kind = "uvm" if uvm else collect.NUMBERS.get(nr, "ioctl")
            call = dict(program=path.stem, seq=r["seq"], kind=kind, number=nr, row=None, why="", status=None)
            out.append(call)
            if kind == "alloc":
                call["number"], call["status"] = collect.u32(top, 12), collect.u32(back, 40 if len(back) >= 48 else 28)
                if call["status"] == 0:
                    classes[collect.u32(back, 8)] = call["number"] or 0x41
            if kind != "control":
                call["why"] = f"{UNSENT[kind]}: the test node gets controls only"
                continue
            number, client, obj = collect.u32(top, 8), collect.u32(top, 0), collect.u32(top, 4)
            call["number"], call["status"] = number, collect.u32(back, 28)
            target = classes.get(obj, 0x41 if obj == client else 0)
            masked = r.get("masked") or {}
            data, hidden = collect.unmarked(bytes.fromhex(r.get("pin") or ""), masked.get("pin"))
            reply, blank = collect.unmarked(bytes.fromhex(r.get("pout") or ""), masked.get("pout"))
            lists, named = collect.embedded(r, classes, made)
            handles = {o: classes[collect.u32(data, o)] for o in range(0, min(len(data), 0x400) - 3, 4)
                       if collect.u32(data, o) in classes}
            data, pointers, secret = collect.clean(data, secrets)
            saved = {part["at"] for part in r.get("nested") or []}
            data = bytearray(data)
            for o in handles:
                data[o:o + 4] = bytes(4)
            wanted = {*pointers, *saved, *(o for o in r.get("unfollowed") or [] if strict and isinstance(o, int))}
            if collect.cut(r):
                call["why"] = "the recorder marked a cut: the request lacks bytes"
            elif number >> 16 not in (0, 0x80, 0x2080) or target not in (0x41, 0x80, 0x2080):
                call["why"] = "goes to an object that the test node does not have"
            elif any(c not in (0x41, 0x80, 0x2080) for c in (*handles.values(), *(c for c, _raw in named.values()))):
                call["why"] = "names a channel, memory or another object"
            elif wanted - {o for o, _s, _b in lists}:
                call["why"] = "a list behind a pointer was not recorded"
            elif hidden or secret:
                call["why"] = "the request names the board (masked)"
            if call["why"]:
                continue
            own = [(o, 4) for o in range(0, len(reply) - 3, 4) if collect.u32(reply, o) and collect.u32(reply, o) in classes]
            _clean, addresses, found = collect.clean(reply, secrets)
            blank = sorted({*blank, *own, *found, *((o, 8) for o in addresses)})
            block = bytearray(reply.ljust(len(data), b"\0"))
            for o, _s, _b in lists:
                data[o:o + 8] = bytes(8)
                block[o:o + 8] = bytes(8)
            whole = bytes(block) + b"".join(b for _o, _s, b in lists)
            blank = sorted({*blank, *collect.echoed(lists, named, len(block)), *collect.list_marks(r, number, len(block))})
            row = dict(kind="control", number=f"{number:#010x}", id=number, size=str(len(data)), input=bytes(data).rstrip(b"\0").hex(),
                       handles=",".join(f"{o:#x}:{c:#x}" for o, c in handles.items()), pointers="", input_unknown="",
                       lists=collect.lists_text(lists, named), senders="", bytes_known="yes")
            row["key"] = rp.key_of(row)
            call.update(row=row, reply=whole, blank=blank)
    return out


def varying(found):
    """{request key: offsets of the words that the card itself answered in more than one way}."""
    replies = collections.defaultdict(set)
    for c in found:
        if c["row"] and c["status"] == 0:
            replies[c["row"]["key"]].add(c["reply"])
    out = {}
    for key, seen in replies.items():
        size = max(map(len, seen))
        padded = [r.ljust(size, b"\0") for r in seen]
        out[key] = {o for o in range(0, size, 4) if len({r[o:o + 4] for r in padded}) > 1}
    return out


def compare(call, answer, varies, ids):
    """(verdict, why, offsets of the differing words). `answer`: [status, reply hex] of nvdriver. `ids`: {nvdriver's: card's}."""
    status, want = call["status"], call["reply"]
    if answer[0] == "PANIC":
        return "differs", "nvdriver's code panics in the test", []
    if isinstance(answer[0], str):
        return "not answered" if status == 0 else "could not compare", "nvdriver has no such control", []
    if answer[0] != status:
        name = lambda s: rp.cd.STATUS.get(s, f"{s:#x}")
        return ("not answered" if status == 0 else "differs"), f"card {name(status)}, nvdriver {name(answer[0])}", []
    if status:
        return "same", "same refusal", []
    if call["number"] == 0x101:
        return "could not compare", "version strings are written outside the reply that the test keeps", []
    got = bytes.fromhex(answer[1])
    size = max(len(got), len(want))
    got, want = got.ljust(size, b"\0"), want.ljust(size, b"\0")
    skip = {o for at, n in call["blank"] for o in range(at & ~3, at + n, 4)} | varies
    items = rp.HOST_ITEMS.get(call["number"])
    if items:  # index, data pairs: the data of these items is what the running driver has left
        skip |= {8 + 8 * i for i in range(struct.unpack_from("<I", want)[0]) if 8 + 8 * i <= size and struct.unpack_from("<I", want, 4 + 8 * i)[0] in items}
    wrong = []
    for o in range(0, size, 4):
        a, b = got[o:o + 4], want[o:o + 4]
        if a != b and o not in skip and not (len(a) == 4 and ids.get(struct.unpack("<I", a)[0]) == struct.unpack("<I", b)[0]):
            wrong.append(o)
    if wrong:
        return "differs", "data", wrong
    sent = any(want[o:o + 4] != bytes(len(want[o:o + 4])) for o in skip if o < size)
    meaningful = any(want[o:o + 4].strip(b"\0") for o in range(0, size, 4) if o not in skip)
    if sent and not meaningful:
        return "could not compare", "every word with a value is masked, a handle, an address or varies", []
    return "same", "same in all words that can be compared" if skip else "same reply", []


def placed_rows(found, rows, ask, chip):
    """(nvdriver's GPU id, the card's, rows) with the card's id in the requests replaced by nvdriver's: the id is the PCI place."""
    # The GPU id is the PCI place: a request that names the card's gets nvdriver's, and the reply is read back the same way.
    attached = dict(kind="control", number=f"{GPU_IDS:#010x}", id=GPU_IDS, size="128", input="", handles="", lists="")
    attached["key"] = rp.key_of(attached)
    first = ask([attached])[0][chip][attached["key"]]
    mine = struct.unpack_from("<I", bytes.fromhex(first[1]))[0]
    card = next(struct.unpack_from("<I", c["reply"])[0] for c in found if c["row"] and c["number"] == GPU_IDS)
    sent = []
    for row in rows.values():
        data = bytearray.fromhex(row["input"])
        data.extend(bytes(-len(data) % 4))
        for o in range(0, len(data), 4):
            if struct.unpack_from("<I", data, o)[0] == card:
                struct.pack_into("<I", data, o, mine)
        sent.append(dict(row, input=bytes(data).rstrip(b"\0").hex()))
    return mine, card, sent


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("folder", type=Path)
    p.add_argument("--tree", required=True)
    p.add_argument("--commit")
    p.add_argument("--chip", default="GM107", choices=sorted(rp.BOARDS))
    p.add_argument("--out", type=Path)
    ns = p.parse_args(argv)
    found = calls(ns.folder)
    rows = {c["row"]["key"]: c["row"] for c in found if c["row"]}
    standard = rp.load_requests()[0]
    chip = ns.chip
    stock, registers = rp.stock_answers(chip, standard)
    registers = {chip: {**registers, "board": rp.board(standard, stock)}}
    ask = lambda rows: rp.nv_answers(ns.tree, ns.commit, [chip], rows, registers)
    mine, card, sent = placed_rows(found, rows, ask, chip)
    ids = {mine: card, mine >> 8: card >> 8}
    answers, name, vbios = ask(sent)
    answers = answers[chip]  # by the key of the card's request: nv_answers keeps the keys of the rows
    varies, out = varying(found), []
    for c in found:
        item = {k: c[k] for k in ("program", "seq", "kind", "number", "status")}
        if c["row"]:
            key = c["row"]["key"]
            answer = answers[key]
            verdict, why, wrong = compare(c, answer, varies.get(key, set()), ids)
            if verdict in ("differs", "not answered") and isinstance(answer[0], int):
                # Only the words that `compare` found: the others are masked, vary, or are the card's own handles.
                got = bytearray(c["reply"])
                for o in wrong:
                    got[o:o + 4] = bytes.fromhex(answer[1])[o:o + 4].ljust(len(got[o:o + 4]), b"\0")
                asked = bytes.fromhex(c["row"]["input"]).ljust(int(c["row"]["size"]) or 4, b"\0")
                if fact := rp.lacked(c["number"], registers[chip], (c["status"], c["reply"]), (answer[0], bytes(got)), asked):
                    verdict, why = "node lacks the fact", fact
            item.update(verdict=verdict, why=why, wrong=wrong, ours=answer[0], input=c["row"]["input"], lists=bool(c["row"]["lists"]))
            if wrong and c["number"] not in collect.PRIVATE:
                got, want = bytes.fromhex(answer[1]), c["reply"]
                word = lambda b, o: int.from_bytes(b[o:o + 4], "little")
                item["words"] = [[o, word(want, o), word(got, o)] for o in wrong[:40]]
        else:
            item.update(verdict="could not compare", why=c["why"], ours=None)
        out.append(item)
    print(f"nvdriver {name}, VBIOS facts {'on' if vbios else 'OFF'}; {len(found)} recorded requests of {ns.folder}")
    for label, group in (("all requests", out), ("controls", [c for c in out if c["kind"] == "control"]),
                         ("CUDA controls", [c for c in out if c["kind"] == "control" and c["program"].startswith("cuda")]),
                         ("nvidia-smi controls", [c for c in out if c["kind"] == "control" and c["program"].startswith("smi")])):
        count = collections.Counter(c["verdict"] for c in group)
        print(f"  {label}: {len(group)}; "
              + ", ".join(f"{v} {count[v]}" for v in ("same", "differs", "not answered", "node lacks the fact", "could not compare"))
              + f"; accepted with status OK {sum(c['ours'] == 0 for c in group)} of {sum(c['ours'] is not None for c in group)} sent")
    for why, n in collections.Counter(c["why"] for c in out if c["verdict"] == "could not compare").most_common():
        print(f"    could not compare, {why}: {n}")
    for why, n in collections.Counter(c["why"] for c in out if c["verdict"] == "node lacks the fact").most_common():
        print(f"    node lacks the fact, {why}: {n}")
    if ns.out:
        ns.out.write_text(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
