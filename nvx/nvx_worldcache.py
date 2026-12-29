"""The prepared world of nvx-exec on disk, so that only the first command for a world pays for its build.

A world is a Unicorn instance (memory, registers) and Python objects, among them upstream's hooks, which are closures and
cannot be stored. So a load runs upstream's own builder again with a tape: each call into the emulator that the builder
made (and each parse of a trace) returns what it returned when the world was built, and no stock instruction runs. Then
memory, registers and the Python state are overwritten with those of the built world.

The file holds data only: JSON and raw memory pages. Loading it runs nothing from it (no pickle, marshal or eval). A file
that someone else wrote can still give false answers, so the folder must not be writable for whoever you do not trust.
The checksum finds damage, not forgery.
"""
import collections, hashlib, json, os, struct, tempfile, time, zlib
from pathlib import Path

MAGIC, PAGE = b"nvx-world-1\n", 0x1000


def folder(home):
    """The cache folder, or None when NVX_WORLD_CACHE is set and empty."""
    value = os.environ.get("NVX_WORLD_CACHE")
    return (Path(value).expanduser() if value else None) if value is not None else home / ".cache/nvx/worlds"


def key(values, files):
    """Digest of the values and of the name and content of each file."""
    h = hashlib.sha256(json.dumps(values, sort_keys=True).encode())
    for path in files:
        with open(path, "rb") as f:
            h.update(f"\0{Path(path).name}\0{hashlib.file_digest(f, 'sha256').hexdigest()}".encode())
    return h.hexdigest()


# Plain data as JSON. Lists, strings, numbers, booleans and None are themselves; other types are {tag: content}.
def encode(v):
    if v is None or isinstance(v, (str, int, float)):
        return v
    if isinstance(v, list):
        return [encode(x) for x in v]
    if isinstance(v, tuple):
        return {"t": [encode(x) for x in v]}
    if isinstance(v, collections.Counter):
        return {"c": [[encode(k), encode(x)] for k, x in v.items()]}
    if isinstance(v, dict):
        return {"d": [[encode(k), encode(x)] for k, x in v.items()]}
    if isinstance(v, set):
        return {"s": [encode(x) for x in v]}
    if isinstance(v, (bytes, bytearray)):
        return {"b" if isinstance(v, bytes) else "a": v.hex()}
    raise TypeError(f"not plain data: {type(v).__name__}")


def _decode(o):
    (tag, v), = o.items()
    if tag == "t":
        return tuple(v)
    if tag in "cd":
        return (collections.Counter if tag == "c" else dict)({k: x for k, x in v})
    if tag == "s":
        return set(v)
    return (bytes if tag == "b" else bytearray).fromhex(v)


def dumps(v):
    return json.dumps(encode(v), separators=(",", ":"))


def loads(text):
    return json.loads(text, object_hook=_decode)


def write(path, state, pages):
    """pages: [(address, 4 KiB)]. Atomic: a reader sees a whole file or none."""
    text = dumps(state).encode()
    body = b"".join([struct.pack("<QQ", len(text), len(pages)), text,
                     struct.pack(f"<{len(pages)}Q", *(a for a, _ in pages)), *(p for _, p in pages)])
    body = zlib.compress(body, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(MAGIC + hashlib.sha256(body).digest() + body)
        mask = os.umask(0)                      # the file holds the VBIOS that the world was built with: a run for a private one
        os.umask(mask)                          # sets umask 077
        os.chmod(temporary, 0o666 & ~mask)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read(path):
    """(state, pages), or None when there is no file. Raises ValueError when the file is damaged."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    head = len(MAGIC) + 32
    if data[:len(MAGIC)] != MAGIC or hashlib.sha256(data[head:]).digest() != data[len(MAGIC):head]:
        raise ValueError("wrong header or checksum")
    body = zlib.decompress(data[head:])
    size, count = struct.unpack_from("<QQ", body)
    text, at = body[16:16 + size], 16 + size
    addresses = struct.unpack_from(f"<{count}Q", body, at)
    at += 8 * count
    if len(body) != at + PAGE * count:
        raise ValueError("wrong length")
    return loads(text), [(a, body[at + PAGE * i:at + PAGE * (i + 1)]) for i, a in enumerate(addresses)]


class Tape:
    """Records the results of the builder's calls into the emulator, or plays them back without making the calls."""

    def __init__(self, rows=None):
        self.playing, self.rows, self.at, self.depth, self.on = rows is not None, rows if rows is not None else [], 0, 0, False

    def through(self, name, function):
        """`function`, recorded or played while the tape is on. Calls that it makes itself are not on the tape."""
        def run(*args, **kwargs):
            if not self.on or self.depth:
                return function(*args, **kwargs)
            if self.playing:
                kind, value = self.rows[self.at]
                self.at += 1
                if kind == "!" + name:
                    raise RuntimeError(value)
                if kind != name:
                    raise AssertionError(f"world cache: the builder called {name}, the recording has {kind}")
                return value
            self.depth += 1
            try:
                value = function(*args, **kwargs)
            except Exception as error:
                self.rows.append(("!" + name, str(error)))
                raise
            finally:
                self.depth -= 1
            self.rows.append((name, value))
            return value
        return run

    def finish(self):
        self.on = False
        if self.playing and self.at != len(self.rows):
            raise AssertionError(f"world cache: {len(self.rows) - self.at} recorded results were not used")


# Memory.
def snapshot(cpu):
    return {begin: bytes(cpu.mem_read(begin, end - begin + 1)) for begin, end, _perms in cpu.mem_regions()}


def changed_pages(cpu, baseline):
    """The pages that differ from the baseline (a region that was mapped later: from zero)."""
    out, zero = [], bytes(PAGE)
    for begin, data in snapshot(cpu).items():
        base = baseline.get(begin)
        for off in range(0, len(data), PAGE):
            page = data[off:off + PAGE]
            if page != (base[off:off + PAGE] if base else zero):
                out.append((begin + off, page))
    return out


def restore_pages(cpu, baseline, pages):
    """Make memory equal to the baseline with these pages. Host writes, which no hook sees."""
    stored, zero, used = dict(pages), bytes(PAGE), 0
    for begin, data in snapshot(cpu).items():
        base = baseline.get(begin)
        for off in range(0, len(data), PAGE):
            want = stored.get(begin + off)
            used += want is not None
            if want is None:
                want = base[off:off + PAGE] if base else zero
            if data[off:off + PAGE] != want:
                type(cpu).mem_write(cpu, begin + off, want)
    if used != len(stored):
        raise AssertionError("world cache: the file has pages at addresses that this world does not map")
    cpu.ctl_flush_tb()


# Registers. Unicorn's own context object holds host pointers and is not data; these are what stock code can see.
def _registers():
    from unicorn import x86_const as x
    names = "RAX RBX RCX RDX RSI RDI RBP RSP R8 R9 R10 R11 R12 R13 R14 R15 RIP EFLAGS FS_BASE GS_BASE MXCSR".split()
    return [getattr(x, "UC_X86_REG_" + n) for n in names + [f"XMM{i}" for i in range(16)]]


def get_registers(cpu, context=None):
    """The registers now, or those of a saved context."""
    now = cpu.context_save()
    if context:
        cpu.context_restore(context)
    values = [cpu.reg_read(r) for r in _registers()]
    cpu.context_restore(now)
    return values


def set_registers(cpu, values):
    for register, value in zip(_registers(), values):
        cpu.reg_write(register, value)


def make_context(cpu, values):
    set_registers(cpu, values)
    return cpu.context_save()
