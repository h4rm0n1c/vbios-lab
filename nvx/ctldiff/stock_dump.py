"""Run by `nvx-exec py` (nvx-ctldiff): send every RM control of this world with a zeroed and a patterned buffer and store
status and reply. argv[1] is the output file."""
import json, multiprocessing, sys

N = 8
items = sorted(w.controls().items())
w.checkpoint()


def share(n):
    res = {}
    for c, (size, handler) in items[n::N]:
        row = {"size": size, "handler": handler}
        for form, args in (("zero", ["buf"]), ("ones", ["buf=1,1,1,1"])):
            if form == "ones" and size < 4:
                continue
            rec = w.control(c, args if size else [], timeout=5.0)
            w.rewind()
            row[form] = {"ok": rec["ok"],
                         "status": rec.get("return") if isinstance(rec.get("return"), int) else str(rec.get("return")),
                         "reply": rec["buffers"][0][1].hex() if rec["ok"] and rec["buffers"] else None,
                         "invented": sorted({f"{o:06x}" for _k, o, _v, s, _x, _ch in rec["access"] if s == "INVENTED"})}
        res[f"{c:08x}"] = row
    return res


X._share = share
results = {}
with multiprocessing.get_context("fork").Pool(N) as pool:
    for part in pool.imap_unordered(X._run_share, range(N)):
        results.update(part)
with open(sys.argv[1], "w") as f:
    json.dump({"chip": w.chip, "controls": results}, f, indent=0, sort_keys=True)
print(w.chip, len(results), "controls")
