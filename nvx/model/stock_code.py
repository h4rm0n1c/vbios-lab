"""Stock's driver, from the disassembly index: every function with its size, and every direct call and tail call."""
from model import _stock as s

INSN = s.INSN


def SOURCES():
    return [INSN, s.HELPER]


def facts(emit):
    db = s.sqlite(INSN)
    base = int(dict(db.execute("SELECT key, value FROM meta")).get("image_base", '"0x0"').strip('"'), 16)
    emit.node("img:stock", "stock driver 580.178.04, nv-kernel.o_binary", "D", base=hex(base), complete=["functions", "call sites"],
              why={"structures": "only classes that a proven access or a class record shows", "fields": "only offsets that a proven or observed access uses",
                   "registers": "only registers that the code is seen to use", "commands": "RM controls of the method tables and the messages whose sender is known"},
              not_counted={"interrupts": "no file lists the driver's interrupt sources and handlers", "tables": "no file lists the VBIOS tables that the driver reads and their state; the reads are linked by offset"})
    names, starts, sizes = {}, {}, {}
    for ident, name, start, size in db.execute("SELECT id, name, start, size FROM func"):
        if not name:                        # alignment fill between functions, at most 15 bytes
            continue
        names[ident], starts[start] = name, name
        old = sizes.get(name, (0, 0))
        sizes[name] = old[0] + size, old[1] + 1
    for name, (size, copies) in sizes.items():
        emit.node(s.fn(name), listed=True, size=size, **({"copies": copies} if copies > 1 else {}))
    calls = {}
    for at, ident, mnem, ops, start in db.execute("SELECT i.at, i.func, t.mnem, t.ops, f.start FROM insn i JOIN text t ON t.id = i.text JOIN func f ON f.id = i.func "
                                                  "WHERE t.mnem = 'call' OR substr(t.mnem, 1, 1) = 'j'"):
        caller = names.get(ident)
        if not caller:
            continue
        target = ops.partition("  ;")[0]
        if target.startswith("0x"):         # a jump to the start of another function is a tail call
            target = starts.get(int(target, 16))
            if not target or target == caller or mnem != "jmp":
                continue
        elif target.startswith("__x86_indirect") or not (target in sizes or mnem in ("call", "jmp") and target.isidentifier()):
            continue
        if target not in sizes:
            if len(target) <= 3 or target[0] == "r" and target[1:].rstrip("dwb").isdigit():          # a register
                continue
            emit.node(s.fn(target), count=False, external=True)
        key = caller, target
        old = calls.get(key)
        calls[key] = (min(at - start, old[0]), old[1] + 1) if old else (at - start, 1)
    for (caller, target), (off, n) in calls.items():
        emit.link(s.fn(caller), "calls", s.fn(target), "D", f"{caller}+{off:#x}" + (f" and {n - 1} more" if n > 1 else ""))
