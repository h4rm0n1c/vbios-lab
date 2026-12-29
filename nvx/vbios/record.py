"""record: one GM107 start in the emulator: each block with its registers, and each memory access with its real value.

`nvx-exec py --stage attach` runs this file with its emulated world as `w`; `main` starts it. ($NVX_OUT: folder; $NVX_BLOCKS: stop after so many blocks)

Parts part-NNN.z are zlib streams of rows, in the order of the run, from the first read of the VBIOS on:
  B  pc, 16 registers (REGS), flags       at the entry of a block
  R  address, size, value                 a read, in the order of the instructions of the block; the value is the one that was read
  W  address, size, value                 a write
  P  address, size, bytes                 a write by a stand-in of the emulator (no driver code ran)
code.bin is the code of the driver as it was loaded, from its first function on.
index.json has the hashes, images, function starts, objects and allocations. Accesses of more than 8 bytes come with their first 8 bytes and the flag 0x80 in the size.
"""
import hashlib, json, os, struct, subprocess, time, zlib
from pathlib import Path

REGS = "RAX RBX RCX RDX RSI RDI RBP RSP R8 R9 R10 R11 R12 R13 R14 R15".split()
PART = 1 << 26


def run(w):
    from unicorn.unicorn_py3 import unicorn as binding
    from unicorn import UC_HOOK_BLOCK, UC_HOOK_MEM_READ, UC_HOOK_MEM_READ_AFTER, UC_HOOK_MEM_WRITE, x86_const
    out, limit = Path(os.environ["NVX_OUT"]), int(os.environ.get("NVX_BLOCKS") or 1 << 62)
    out.mkdir(parents=True, exist_ok=True)
    cpu, ids = w.E.cpu, tuple(getattr(x86_const, "UC_X86_REG_" + r) for r in REGS + ["EFLAGS"])
    images = []
    for start, size in w.allocs:
        if size >= 0x8000:
            at = bytes(cpu.mem_read(start, 0x40)).find(b"\x55\xaa")
            if at >= 0 and b"\xff\xb8BIT\0" in cpu.mem_read(start, size):
                images.append((start + at, start + size))
    B, M, regs = struct.Struct("<cQ16QI").pack, struct.Struct("<cQBQ").pack, cpu.reg_read_batch
    buf, state, t0 = bytearray(), dict(on=False, part=0, blocks=0, reads=0, writes=0, size=0, first=None), time.monotonic()

    def flush():
        data = zlib.compress(bytes(buf), 1)
        (out / f"part-{state['part']:03}.z").write_bytes(data)
        state["part"] += 1; state["size"] += len(data); buf.clear()
        print(f"{time.monotonic() - t0:.0f} s: {state}", flush=True)

    def block(uc, pc, _size, _u):
        if state["on"]:
            buf.extend(B(b"B", pc, *regs(ids)))
            state["blocks"] += 1
            if len(buf) >= PART:
                flush()
            if state["blocks"] >= limit:
                uc.emu_stop()

    def first(_uc, _a, address, _s, _v, _u):
        if not state["on"]:
            state["on"], state["first"] = True, address
            buf.extend(B(b"B", 0, *regs(ids)))   # pc 0: the rest of the block that made the first read

    def read(_uc, _a, address, size, value, _u):
        if state["on"]:
            buf.extend(M(b"R", address, size if size <= 8 else size | 0x80, value & 0xffffffffffffffff)); state["reads"] += 1

    def write(_uc, _a, address, size, value, _u):
        if state["on"]:
            buf.extend(M(b"W", address, size if size <= 8 else size | 0x80, value & 0xffffffffffffffff)); state["writes"] += 1
    for a, b in images:
        cpu.hook_add(UC_HOOK_MEM_READ, first, begin=a, end=b - 1)
    cpu.hook_add(UC_HOOK_BLOCK, block)
    # The Python part of Unicorn 2.1 refuses this hook type; its library has it, with the arguments of the other memory hooks.
    after = binding.uccallback(cpu, binding.HOOK_MEM_ACCESS_CFUNC)(lambda uc, access, address, size, value, _key: read(uc, access, address, size, value, None))
    cpu._Uc__do_hook_add(UC_HOOK_MEM_READ_AFTER, after, 1, 0)
    cpu.hook_add(UC_HOOK_MEM_WRITE, write)
    cpu.ctl_flush_tb()  # code that ran before has a translation without the block hook
    plain = cpu.mem_write

    def stand_in(address, data):
        plain(address, data)
        if state["on"]:
            buf.extend(struct.pack("<cQI", b"P", address, len(data)) + bytes(data))
    cpu.mem_write = stand_in
    ended = "end of the start"
    try:
        w.prepare("load")
    except Exception as error:  # a stopped run still leaves its parts and the index
        ended = f"{type(error).__name__}: {error}"
    flush()
    first, last = min(w.E.entry_names), max(w.E.entry_names)
    end = next(e for s, e, _ in cpu.mem_regions() if s <= last <= e) + 1
    (out / "code.bin").write_bytes(cpu.mem_read(first, min(end, (last + 0xffff) & ~0xffff) - first))
    (out / "index.json").write_text(json.dumps(dict(
        object=hashlib.sha256(Path(os.environ["NV_KERNEL_O_BINARY"]).read_bytes()).hexdigest() if os.environ.get("NV_KERNEL_O_BINARY") else None,
        images=images, image=hashlib.sha256(bytes(cpu.mem_read(images[0][0], images[0][1] - images[0][0]))).hexdigest(), regs=REGS, ended=ended, **state,
        seconds=round(time.monotonic() - t0), not_ran=[str(x) for x in w.not_ran], allocs=w.allocs, objects=w.objects,
        functions={str(a): n for a, n in w.E.entry_names.items()})))
    print(f"{ended}; {state}")


def main(tools, out, blocks):
    env = dict(os.environ, NVX_OUT=str(out), NVX_BLOCKS=str(blocks or ""))
    return subprocess.run([Path(tools) / "nvx-exec", "py", "--stage", "attach", Path(__file__).resolve()], env=env).returncode


if __name__ == "__main__":
    run(w)  # noqa: F821  (w: the world that `nvx-exec py` makes)
