"""nvdriver's own driver (image `nvrs`), read from the source in deps/nvdriver-model (model/_nvrs.py reads it).

same_as only says what our source says: a doc comment or a divergence entry that names one stock function is "D"; one that names several
gives "I" links. A link to a register needs an address that the code fixes; the other accesses are counted on the function (pri_sites)."""
import subprocess
from pathlib import Path

from model import _nvrs, _stock as s

TREE = s.nvx_where.DEPS / "nvdriver-model"


def SOURCES():
    """HEAD and the index of the clone change with its commit."""
    return [TREE / ".git/HEAD", TREE / ".git/index", Path(_nvrs.__file__), s.HELPER, s.INSN]


def fn(f):
    return f"fn:nvrs:{f.id}"


def facts(emit):
    commit = subprocess.run(["git", "-C", str(TREE), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    tree = _nvrs.Tree(TREE)
    at = lambda f, line: f"{f.file}:{line}"
    stock = {n for n, in s.sqlite(s.INSN).execute("SELECT name FROM func")}
    link = lambda src, rel, dst, grade, proof, chips=set(): emit.link(src, rel, dst, grade, proof, chips=",".join(sorted(chips)))

    sds = _nvrs.divergences(TREE / "docs/STOCK_DIVERGENCES.md")
    in_sd, sd_same = {}, {}
    for sd, names, files, symbols, _block in sds:
        for f in tree.functions:
            if f.name in symbols and (not files or any(f.file.endswith(p) for p in files)):
                in_sd.setdefault(f.id, set()).add(sd)
                for name in names:
                    sd_same.setdefault(f.id, {}).setdefault(name, (sd, len(names)))

    sites = dict.fromkeys(("fixed", "table", "helper", "not fixed"), 0)
    reads = dict.fromkeys(sites, 0)
    seen = {}
    for f in tree.functions:
        seen[f.id] = seen.get(f.id, 0) + 1
    done = set()
    for f in tree.functions:
        item = fn(f)
        attrs = dict(listed=True, file=f.file, line=f.line)
        if seen[f.id] > 1:
            attrs["copies"] = seen[f.id]                     # cfg variants: one item, their links add up
        if f.id in in_sd:
            attrs["sd"] = sorted(in_sd[f.id])
        if f.logs:
            attrs["logs"] = sorted({f"{f.file}:{line}: {text}" for text, line in f.logs})[:12]
        if f.xids:
            attrs["xid"] = sorted(f.xids)
        if f.chips:
            attrs["chips"] = sorted(f.chips)
        unfixed = [(rw, line) for rw, got, line, _c, _v in f.access if got[0] == "free"]
        if unfixed:
            attrs["pri_sites"] = sorted(f"{'write' if rw == 'w' else 'read'} {f.file}:{line}" for rw, line in unfixed)
        fixed = {got[1] for rw, got, *_ in f.access if rw == "w" and got[0] == "free" and len(got) > 1} | f.near
        if offsets := sorted(v for v in fixed if v < 0x1000):
            attrs["pri_write_offsets"] = offsets                  # written as <computed base> + offset
        if bases := sorted(v for v in fixed if 0x1000 <= v < 0x1000000):
            attrs["pri_write_bases"] = bases                      # written as fixed base + <computed offset>
        if f.stock:
            attrs["names_stock"] = sorted(f.stock)
        for rw, got, *_ in f.access:
            if got[0] != "via":
                (sites if rw == "w" else reads)[{"fixed": "fixed", "table": "table", "param": "helper", "free": "not fixed"}[got[0]]] += 1
        if item not in done:
            emit.node(item, f.id, "D", **attrs)
            done.add(item)
        else:
            emit.node(item, **{k: v for k, v in attrs.items() if k in ("logs", "xid", "pri_sites")})

    calls, access = {}, {}
    for f in tree.functions:
        for kind, target, line, chips, _args in f.calls:
            hits, grade = tree.cache.get((f.id, kind, target), ([], "I"))
            rel = "calls" if len(hits) == 1 else "may_call"
            for g in hits:
                if g.id != f.id:
                    calls.setdefault((fn(f), rel, fn(g), grade), [at(f, line), set(), 0])
                    row = calls[fn(f), rel, fn(g), grade]
                    row[1] |= chips | f.chips
                    row[2] += 1
        for rw, got, line, chips, value in f.access:
            if got[0] in ("fixed", "table", "via"):
                addresses = got[1] if got[0] == "fixed" else got[2]
                how = f"table {got[1]}" if got[0] == "table" else f"through {got[1]}" if got[0] == "via" else ""
                grade = got[3] if got[0] == "via" else "D"
                for a in addresses:
                    if not (0 <= a < 0x1000000 and a % 4 == 0):
                        continue
                    key = fn(f), "writes" if rw == "w" else "reads", s.reg(a), grade
                    row = access.setdefault(key, [f"{at(f, line)}{' ' + how if how else ''}", set(), 0, chips | f.chips])
                    row[1] |= {f"{value:#x}"} if value is not None else set()
                    row[2] += 1
                    row[3] &= chips | f.chips                # a chip only where every site has it
    for (src, rel, dst, grade), (proof, chips, n) in calls.items():
        link(src, rel, dst, grade, proof + (f" and {n - 1} more" if n > 1 else ""), chips)
    for (src, rel, dst, grade), (proof, values, n, chips) in access.items():
        link(src, rel, dst, grade, proof + (f" and {n - 1} more" if n > 1 else "") + (f"; value {','.join(sorted(values))}" if values else ""), chips)

    irqs = set()
    for f in tree.functions:
        item = fn(f)
        for number, line, chips, refused, called in f.ctrl:
            ctrl = s.ctrl(number)
            if refused:
                continue
            link(ctrl, "handles", item, "D", at(f, line), chips | f.chips)
            for name in called:
                if len(hits := tree.by_name.get(name, [])) == 1 and hits[0].id != f.id:
                    link(ctrl, "handles", fn(hits[0]), "D", f"{at(f, line)} arm calls it", chips | f.chips)
        for kind, rows, width in (("cls", f.cls, 4), ("ioctl", f.ioctl, 0)):
            for number, line, chips, called in rows:
                key = f"cls:0x{number:04x}" if kind == "cls" else f"ioctl:{number}"
                link(key, "handles", item, "D", at(f, line), chips | f.chips)
        for unit_of, unit, func, line, chips in f.cmds:
            link(item, "sends", f"cmd:{unit_of}:0x{unit:02x}:0x{func:02x}", "D", at(f, line), chips | f.chips)
        for rw, got, line, chips, value in f.access:         # a FECS method: the value written to METHOD_PUSH
            if rw == "w" and got[0] == "fixed" and got[1] == [0x409504] and value is not None and value < 0x100:
                link(item, "sends", f"cmd:fecs:0x00:0x{value:02x}", "D", at(f, line), chips | f.chips)
        for register, bits, line in f.irqs:
            for bit in bits or []:
                irq = f"irq:0x{register:06x}:{bit}"
                irqs.add(irq)
                link(irq, "handles", item, "I", f"{at(f, line)}: reads the status register and names this mask", f.chips)
            if not bits:
                emit.node(item, irq_status=[s.reg(register)])
        if m := _nvrs.re.search(r"(?:parse|read_prom|vbios)_(\w+?)_(?:table|limits|caps)", f.name):
            link(item, "reads", f"vb:nvrs.{m[1].upper()}", "I", f"{at(f, f.line)}: by the function's name", f.chips)
        for name in f.stock & stock:
            link(item, "same_as", s.fn(name), "D" if len(f.stock) == 1 else "I",
                 f"{at(f, f.line)} doc comment" + ("" if len(f.stock) == 1 else f" names {len(f.stock)} stock functions"), f.chips)
        for name, (sd, n) in sd_same.get(f.id, {}).items():
            if name in stock and name not in f.stock:
                link(item, "same_as", s.fn(name), "D" if n == 1 else "I",
                     f"docs/STOCK_DIVERGENCES.md {sd}" + ("" if n == 1 else f" names {n} stock functions"), f.chips)

    emit.node("img:nvrs", f"nvdriver master {commit[:12]}", "D", commit=commit, complete=["functions"],
              write_sites=sites, read_sites=reads, files=len(tree.files), sd_entries=len(sds),
              why={"registers": "only addresses that the code fixes"},
              not_counted={"structures": "not imported", "fields": "not imported", "call sites": "not imported"})
