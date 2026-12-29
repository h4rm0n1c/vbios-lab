"""Run by `nvx-exec py` for nvx-replay: send requests to the offline stock driver. argv: file with the requests (JSON list of
[key, number, size, input hex, handles]), output file. The output also holds the first register values of the world."""
import json, multiprocessing, sys, time

N = 3  # processes at the same time
LIMIT = 230  # seconds for one job; what is finished by then is written, and the next job goes on
items = json.load(open(sys.argv[1]))
known, held, start = w.controls(), {0x41: w.world["hc"], **w.world["rm_handles"]}, time.time()
w.checkpoint()


def one(number, size, data, handles):
    if number >> 16 not in (0, 0x80, 0x2080):
        return ["no object of this class", "", []]
    if number not in known:
        return ["no such control", "", []]
    size = known[number][0] if not size else size
    data = bytearray(bytes.fromhex(data).ljust(size, b"\0")[:size])
    for part in filter(None, handles.split(",")):
        at, cls = (int(x, 16) for x in part.split(":"))
        if cls not in held or cls not in (0x41, 0x80, 0x2080):
            return [f"needs an object of class {cls:#x}", "", []]
        data[at:at + 4] = held[cls].to_bytes(4, "little")
    args = []
    if size:
        address = w.argument(f"buf:{max(size, 16):#x}")
        w.E.write(address, bytes(data))
        args = [hex(address)]
    rec = w.control(number, args, timeout=4.0)
    status = rec.get("return")
    if not rec["ok"] or not isinstance(status, int):
        return ["did not finish: " + str(rec["stop"])[:120], "", []]
    return [status & 0xffffffff, rec["buffers"][0][1].hex() if rec["buffers"] else "",
            sorted({f"{o:06x}" for _k, o, _v, s, _x, _c in rec["access"] if s == "INVENTED"})]


def share(n):
    res = {}
    for key, number, size, data, handles in items[n::N]:
        if time.time() - start > LIMIT:
            break
        try:
            res[key] = one(number, size, data, handles)
        except Exception as error:  # one request must not end the run
            res[key] = [f"did not finish: {type(error).__name__}: {str(error)[:100]}", "", []]
        w.rewind()
    return res


X._share = share
results = {}
with multiprocessing.get_context("fork").Pool(N) as pool:
    for part in pool.imap_unordered(X._run_share, range(N)):
        results.update(part)
registers = {f"{o:x}": v for o, v in w.first.items() if isinstance(v, int) and o < 0x1000000 and not 0x300000 <= o < 0x400000}
with open(sys.argv[2], "w") as f:
    json.dump({"chip": w.chip, "answers": results, "registers": registers}, f)
print(w.chip, len(results), "of", len(items), "requests")
