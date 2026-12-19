"""Execute selected stock 580.178.04 HAL binders in an isolated Unicorn process.

The ELF loader is adapted from the stock-unicorn-runner-2026-12-17 research
runner. Each query starts from a zeroed object; the only non-stock behavior is
the runner's documented zero-return external stubs and memory helpers.
"""
import argparse
import hashlib
import json
import os
import pathlib
import struct
import sys
import tempfile

HOME = os.path.expanduser("~")
CONFIG_FILE = os.environ.get("VBIOSLAB_CONFIG", os.path.join(HOME, ".config/vbios-lab/config.json"))
TAGS = {"GM107": 0x18, "GM108": 0x19, "GM200": 0x1a, "GM204": 0x1b,
        "GM206": 0x1c, "GP100": 0x1d, "GP102": 0x1e, "GP104": 0x1f,
        "GP106": 0x20, "GP107": 0x21, "GP108": 0x22, "GV100": 0x23}
TAG_NAMES = {v: k for k, v in TAGS.items()}
ALL_TAGS = list(TAGS)


def tag_name(tag):
    """Chip name for a name ("gp104"), a 0x-prefixed tag ("0x1f") or an int; ValueError lists the choices."""
    if isinstance(tag, int):
        if tag in TAG_NAMES:
            return TAG_NAMES[tag]
    else:
        text = str(tag).strip().upper()
        if text in TAGS:
            return text
        try:
            value = int(text, 16) if text.startswith("0X") else None
        except ValueError:
            value = None
        if value in TAG_NAMES:
            return TAG_NAMES[value]
    raise ValueError("unknown chip tag %r; use a name or tag: %s" %
                     (tag, ", ".join("%s=0x%02x" % kv for kv in TAGS.items())))

# Forms verified from the create-function call sites in Ghidra. ClockManager
# binders are a sequence on one object, each receiving (object, GPU owner).
# obj_gpu_rm seeds ([E]): chosen by execution, the only argument order that both completes and
# yields chip-dependent bindings (obj_rm_gpu also completes for MemorySystem but ignores the chip
# tag, binding GM204/GP104/GV100 identically). Check chip_sensitivity in results for new seeds.
SEEDS = {
    "ClockManager": {"binders": ["_nv005865rm", "_nv005866rm", "_nv005867rm"], "form": "obj_gpu"},
    "OBJVOLT": {"binders": ["_nv005847rm"], "form": "obj_rm_gpu"},
    "Pmgr": {"binders": ["_nv005741rm"], "form": "obj_rm_gpu"},
    "OBJGPIO": {"binders": ["_nv005721rm"], "form": "obj_rm_gpu"},
    "Pmu": {"binders": ["_nv006035rm"], "form": "obj_gpu"},
    "_nv006021rm": {"binders": ["_nv006021rm"], "form": "obj_gpu"},
    "_nv006048rm": {"binders": ["_nv006048rm"], "form": "obj_gpu"},
    "MemorySystem": {"binders": ["_nv005937rm", "_nv005938rm", "_nv005939rm", "_nv005940rm", "_nv005997rm"],
                     "form": "obj_gpu_rm"},
    "KernelMemorySystem": {"binders": ["_nv005925rm"], "form": "obj_gpu_rm"},
    "MemoryManager": {"binders": ["_nv005935rm"], "form": "obj_gpu_rm"},
    "OBJFBFLCN": {"binders": ["_nv005969rm"], "form": "obj_gpu_rm"},
    # GPU object's own HAL, selected from its GpuHalspecOwner at +0x80.
    "GPU": {"binders": ["_nv005978rm"], "form": "obj_gpu"},
}
FUNCTIONS = {"ClockManager": "_nv005865rm", "OBJVOLT": "_nv005847rm",
    "Pmgr": "_nv005741rm", "OBJGPIO": "_nv005721rm", "Pmu": "_nv006035rm"}
FORMS = ("obj_gpu", "obj_rm_gpu", "obj_gpu_rm")
BINDER_FORMS = {binder: seed["form"] for seed in SEEDS.values() for binder in seed["binders"]}


def _load_forms():
    """Rows of binder_forms.json by binder name (one row per binder)."""
    rows = json.loads(pathlib.Path(__file__).with_name("binder_forms.json").read_text())["rows"]
    return {r["binder"]: r for r in rows}


FORM_ROWS = _load_forms()
# A binder with a verified row is run on the recorded form without discovery. This adds the
# binders SEEDS does not list (Therm, Perf and the property binders).
for _name, _row in FORM_ROWS.items():
    if _row["status"] == "verified":
        BINDER_FORMS[_name] = _row["form"]


def form_status(binder):
    """'verified' or 'unverified' for a recorded row, or None when the binder has no row."""
    row = FORM_ROWS.get(binder)
    return row["status"] if row else None


def form_basis(binder):
    """One line saying where a recorded form came from."""
    row = FORM_ROWS.get(binder)
    if row is None:
        return "no recorded row"
    if row["status"] != "verified":
        return "unverified row: " + row.get("reason", "no reason recorded")
    p = row["provenance"]
    return ("verified %s by %s: %s at %s (+%s) in %s; checked on object %s" %
            (p["verified_on"], p["verified_by"], p["call_kind"], p["call_site"], p["call_site_offset"],
             p["create_function"], p["checked_on_object_sha256"][:12]))


def check_classes(binders, on_class=None):
    """Refuse binders that belong to different classes, or to a class other than on_class.

    Returns the common class list (None when a binder's class is not known)."""
    known = []
    for b in binders:
        row = FORM_ROWS.get(b)
        classes = row.get("classes") if row else None
        if classes:
            known.append((b, set(classes)))
    common = None
    for b, classes in known:
        common = set(classes) if common is None else common & classes
        if not common:
            raise ValueError("binders belong to different classes and cannot run on one object: " +
                             "; ".join("%s=%s" % (n, "/".join(sorted(c))) for n, c in known))
    if on_class and known:
        for b, classes in known:
            if on_class not in classes:
                raise ValueError("%s is a binder of %s, not of %s; running it on a %s object leaves wrong values "
                                 "without failing" % (b, "/".join(sorted(classes)), on_class, on_class))
    return sorted(common) if common and len(known) == len(binders) else None

def _metadata_seeds():
    rows = json.loads(pathlib.Path(__file__).with_name("nvoc_classes.json").read_text())
    return {r["name"]: r["hal_binders"] for r in rows if r.get("name") and r.get("hal_binders")}

def _probe_forms(binders, require_slots=True):
    """Run binders on GM107 and GV100 under every form; return (candidates, failures).

    A candidate is (differing bytes, form, left slot count, right slot count)."""
    probes = ["GM107", "GV100"]
    failures = []
    candidates = []
    for form in FORMS:
        records = {}
        try:
            runner = Runner() if require_slots else Runner(track_writes=True)
            for tag in probes:
                memory = runner.execute(binders, form, TAGS[tag])
                slots, _ = extract_slots(memory, runner.addr2name)
                if require_slots and not slots:
                    raise RuntimeError(f"completed without writing function pointers on {tag}")
                props = extract_properties(memory, runner.written, runner.addr2name)
                records[tag] = {"slots": slots, "properties": props}
            left, right = records[probes[0]], records[probes[1]]
            slot_offsets = set(left["slots"]) | set(right["slots"])
            slot_changes = sum(left["slots"].get(off) != right["slots"].get(off) for off in slot_offsets)
            def propmap(rec):
                return {rec_run["offset"] + i: b for rec_run in rec["properties"]
                        for i, b in enumerate(bytes.fromhex(rec_run["hex"]))}
            lp, rp = propmap(left), propmap(right)
            prop_changes = sum(lp.get(off) != rp.get(off) for off in set(lp) | set(rp))
            candidates.append((slot_changes + prop_changes, form, len(left["slots"]), len(right["slots"])))
        except Exception as exc:
            failures.append(f"{form}: {exc}")
    return candidates, failures


def discover_seed(name, tags=None):
    """Try all verified ABI forms; prefer a completed pointer-writing form that preserves chip dispatch.

    The result is a guess: its form_status is "inferred", whatever the evidence text says."""
    binders = _metadata_seeds().get(name)
    if not binders:
        raise ValueError(f"{name!r} has no recorded hal_binders")
    candidates, failures = _probe_forms(binders)
    if candidates:
        score, form, left_count, right_count = max(candidates, key=lambda x: (x[0], -FORMS.index(x[1])))
        evidence = (f"form {form} completed and wrote {left_count}/{right_count} function pointers on GM107/GV100; "
                    f"{score} slot/property bytes vary across tags [E]; form chosen as the one with most chip variation [I]")
        tried = [f"{candidate_form}=complete ({candidate_score} differing bytes)"
                 for candidate_score, candidate_form, _l, _r in candidates]
        tried.extend(failures)
        evidence += "; tried: " + "; ".join(tried)
        if score == 0:
            evidence += "; no chip variation found, so ABI form remains ambiguous"
        return {"binders": binders, "form": form, "evidence": evidence, "form_status": "inferred"}
    raise RuntimeError("not executed: all verified forms failed: " + "; ".join(failures))


def audit_discovery(binders=None):
    """For each verified row, which form would discovery pick on its own, and is it the recorded one?

    Uses the same scoring as discover_seed but does not require function pointers, so property binders
    can be compared too. Needs the stock object and Unicorn."""
    out = []
    for name in binders or [n for n, r in FORM_ROWS.items() if r["status"] == "verified"]:
        candidates, failures = _probe_forms([name], require_slots=False)
        ranked = sorted(candidates, key=lambda x: (-x[0], FORMS.index(x[1])))
        pick = ranked[0][1] if ranked else None
        ties = [c[1] for c in ranked if ranked and c[0] == ranked[0][0]]
        out.append({"binder": name, "recorded_form": FORM_ROWS[name]["form"], "discovery_pick": pick,
                    "agrees": pick == FORM_ROWS[name]["form"],
                    "tied_forms": ties if len(ties) > 1 else [],
                    "scores": {c[1]: c[0] for c in candidates}, "failed": failures})
    return out


def _config():
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _path(env, key):
    value = os.environ.get(env) or _config().get(key)
    return os.path.expanduser(value) if value else None


def configured():
    return {"stock_object": _path("VBIOSLAB_STOCK_OBJECT", "stock_object"),
            "unicorn_python": _path("VBIOSLAB_UNICORN_PYTHON", "unicorn_python"),
            "nvdriver": _path("VBIOSLAB_NVDRIVER", "nvdriver"),
            "nvdriver_src": _path("VBIOSLAB_NVDRIVER_SRC", "nvdriver_src")}


def parse_hex(value):
    return int(value, 0) if isinstance(value, str) else int(value)


def slot_rows(raw_by_tag):
    """Pure table builder used by tests and query code."""
    offsets = sorted({int(off) for slots in raw_by_tag.values() for off in slots})
    return [{"slot": f"0x{off:x}", "tags": {tag: raw_by_tag.get(tag, {}).get(off)
                                               for tag in raw_by_tag}}
            for off in offsets]


def diff_slots(a, b):
    """Compare normalized slot records: missing values count as differences."""
    left, right = a.get("slots", {}), b.get("slots", {})
    return [{"slot": f"0x{off:x}", "tag_a": left.get(off), "tag_b": right.get(off)}
            for off in sorted(set(left) | set(right)) if left.get(off) != right.get(off)]


def _load_elf():
    paths = configured()
    obj, nvdriver = paths["stock_object"], paths["nvdriver"]
    if not obj or not os.path.isfile(obj):
        raise RuntimeError("stock object is not configured or missing (set VBIOSLAB_STOCK_OBJECT or 'stock_object' in %s)" % CONFIG_FILE)
    if not nvdriver or not os.path.isfile(os.path.join(nvdriver, "tools", "_pf_hal_channel_elf.py")):
        raise RuntimeError("nvdriver tools are not configured (set VBIOSLAB_NVDRIVER or 'nvdriver' in %s)" % CONFIG_FILE)
    sys.path.insert(0, os.path.join(nvdriver, "tools"))
    from _pf_hal_channel_elf import parse_elf64_rm_object
    from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn.x86_const import (UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RSI,
                                   UC_X86_REG_RDX, UC_X86_REG_RCX, UC_X86_REG_R8,
                                   UC_X86_REG_R9, UC_X86_REG_RSP, UC_X86_REG_RBP,
                                   UC_X86_REG_RIP)

    p = parse_elf64_rm_object(pathlib.Path(obj), verify_digest=False)
    data = pathlib.Path(obj).read_bytes()
    sections, syms = p["sections"], p["symbols"]
    bases, nxt = {}, 0x10000000
    for _name, (idx, hdr) in sections.items():
        if hdr[2] & 2 and hdr[5]:
            bases[idx] = nxt
            nxt += ((hdr[5] + 0xfffff) & ~0xfffff) + 0x100000
    ext, nxt = nxt, nxt + 0x1000000
    extaddr = {}

    def symaddr(sym):
        if sym["st_shndx"] == 0:
            if sym["name"] not in extaddr:
                extaddr[sym["name"]] = ext + len(extaddr) * 16
            return extaddr[sym["name"]]
        return bases.get(sym["st_shndx"], 0) + sym["st_value"] if sym["st_shndx"] in bases else 0

    images = {}
    for _name, (idx, hdr) in sections.items():
        if idx in bases:
            images[idx] = bytearray(bytes(hdr[5]) if hdr[1] == 8 else data[hdr[4]:hdr[4] + hdr[5]])
    for name, (_idx, hdr) in sections.items():
        if hdr[1] != 4 or hdr[7] not in bases:
            continue
        for off, si, typ, add in p["iter_relocations"](name):
            if typ == 1:
                struct.pack_into("<Q", images[hdr[7]], off, symaddr(syms[si]) + add)
            elif typ in (10, 11):
                struct.pack_into("<I", images[hdr[7]], off, (symaddr(syms[si]) + add) & 0xffffffff)
            elif typ in (2, 4, 9, 41, 42):
                struct.pack_into("<i", images[hdr[7]], off,
                                 symaddr(syms[si]) + add - (bases[hdr[7]] + off))
    text_idx = sections[".text"][0]
    funcs = {s["name"]: s for s in syms if s["name"] and s["st_shndx"] == text_idx}
    addr2name = {bases[text_idx] + s["st_value"]: n for n, s in funcs.items()}
    faddr = lambda name: bases[text_idx] + funcs[name]["st_value"]
    return (Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
            (UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX,
             UC_X86_REG_RCX, UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_RSP,
             UC_X86_REG_RBP, UC_X86_REG_RIP), images, bases, ext, extaddr,
            addr2name, faddr, funcs, obj)


class Runner:
    def __init__(self, object_size=0x10000, track_writes=False):
        (Uc, arch, mode, hook_code, hook_mem_write, regs, images, bases, ext, extaddr,
         addr2name, faddr, funcs, _obj) = _load_elf()
        self.Uc, self.arch, self.mode, self.hook_code = Uc, arch, mode, hook_code
        self.hook_mem_write = hook_mem_write
        self.RAX, self.RDI, self.RSI, self.RDX, self.RCX, self.R8, self.R9, self.RSP, self.RBP, self.RIP = regs
        self.images, self.bases, self.ext, self.extaddr = images, bases, ext, extaddr
        self.addr2name, self.faddr, self.funcs = addr2name, faddr, funcs
        self.object_size = object_size
        self.obj = 0x70001000
        self.rm = 0x70020000
        self.gpu = 0x70021000
        self.stack, self.ret = 0x78000000, 0xdead0000
        self.mu = Uc(arch, mode)
        for idx, img in images.items():
            self.mu.mem_map(bases[idx], (len(img) + 0xfff) & ~0xfff)
            self.mu.mem_write(bases[idx], bytes(img))
        self.mu.mem_map(ext, 0x1000000)
        self.mu.mem_write(ext, b"\x31\xc0\xc3" + b"\xcc" * (0x1000000 - 3))
        for name, address in extaddr.items():
            if name.startswith("__x86_indirect_thunk_"):
                # Thunk encoding is copied from the proven emu2 runner.
                thunk = {"rax": b"\xff\xe0", "rcx": b"\xff\xe1", "rdx": b"\xff\xe2", "rbx": b"\xff\xe3",
                         "rsp": b"\xff\xe4", "rbp": b"\xff\xe5", "rsi": b"\xff\xe6", "rdi": b"\xff\xe7",
                         "r8": b"\x41\xff\xe0", "r9": b"\x41\xff\xe1", "r10": b"\x41\xff\xe2", "r11": b"\x41\xff\xe3",
                         "r12": b"\x41\xff\xe4", "r13": b"\x41\xff\xe5", "r14": b"\x41\xff\xe6", "r15": b"\x41\xff\xe7"}[name.split("_")[-1]]
                self.mu.mem_write(address, thunk)
            else:
                self.mu.mem_write(address, b"\x31\xc0\xc3")
        for base, size in ((0x60000000, 0x4000000), (0x70000000, 0x1000000),
                           (self.stack, 0x200000), (self.ret, 0x1000)):
            self.mu.mem_map(base, size)
        self.mu.mem_write(self.ret, b"\xf4")
        self.mu.mem_write(self.obj, bytes(object_size))
        self.mu.mem_write(self.rm, bytes(0x100))
        self.mu.mem_write(self.gpu, bytes(0x100))
        self.mu.mem_write(self.rm + 0x10, struct.pack("<H", 2))
        self.mu.mem_write(self.gpu + 0x10, b"\0" * 0x100)
        self.heap = 0x60001000
        self.mu.hook_add(hook_code, self._external, begin=ext, end=ext + 0x1000000 - 1)
        self.written = set()
        if track_writes:
            # Observe only this binder's object. nvoc.py shares Runner but does
            # not need write evidence, so its GPU/system/stack execution is unhooked.
            self.mu.hook_add(hook_mem_write, self._object_write,
                             begin=self.obj, end=self.obj + self.object_size - 1)
        self.function_starts = sorted((self.faddr(name), name) for name in self.funcs)

    def _object_write(self, _uc, _access, address, size, _value, _user):
        lo, hi = max(address, self.obj), min(address + size, self.obj + self.object_size)
        if lo < hi: self.written.update(range(lo - self.obj, hi - self.obj))
        return None

    def _function_at(self, address):
        name = "?"
        for start, candidate in self.function_starts:
            if start > address: break
            name = candidate
        return name

    def _ret(self, value=0):
        rsp = self.mu.reg_read(self.RSP)
        ra = struct.unpack("<Q", self.mu.mem_read(rsp, 8))[0]
        self.mu.reg_write(self.RAX, value & 0xffffffffffffffff)
        self.mu.reg_write(self.RSP, rsp + 8)
        self.mu.reg_write(self.RIP, ra)

    def _external(self, uc, address, size, _user):
        name = next((n for n, a in self.extaddr.items() if a == address), "")
        args = [self.mu.reg_read(r) for r in (self.RDI, self.RSI, self.RDX)]
        if name == "os_mem_set":
            d, value, count = args
            if count: self.mu.mem_write(d, bytes([value & 0xff]) * count)
            self._ret(d)
        elif name == "os_mem_copy":
            d, src, count = args
            if count: self.mu.mem_write(d, self.mu.mem_read(src, count))
            self._ret(d)
        elif name == "os_mem_cmp":
            a, b, count = args
            x, y = bytes(self.mu.mem_read(a, count)), bytes(self.mu.mem_read(b, count))
            self._ret(0 if x == y else (1 if x > y else 0xffffffff))
        elif name == "os_alloc_mem":
            outp, count = args[0], args[1]
            ptr = self.heap
            self.heap += (count + 15) & ~15
            if count: self.mu.mem_write(ptr, bytes(count))
            self.mu.mem_write(outp, struct.pack("<Q", ptr))
            self._ret(0)
        elif name == "os_free_mem":
            self._ret(0)
        # Unknown external functions are initialized as xor eax,eax; ret.

    def execute(self, binders, form, tag):
        self.written.clear()
        self.mu.mem_write(self.obj, bytes(self.object_size))
        self.mu.mem_write(self.gpu, bytes(0x100))
        self.mu.mem_write(self.gpu + 0x10, struct.pack("<H", tag))
        if binders == ["_nv005978rm"]:
            # _nv005978rm is the GPU object's HAL binder. Its caller supplies
            # GpuHalspecOwner and RmHalspecOwner pointers at +0x80/+0x88.
            rm_owner = self.gpu + 0x1000
            self.mu.mem_write(self.obj + 0x80, struct.pack("<Q", self.gpu))
            self.mu.mem_write(self.obj + 0x88, struct.pack("<Q", rm_owner))
            self.mu.mem_write(rm_owner + 0x10, struct.pack("<H", 2))
        for binder in binders:
            # form is one name for every binder, or a {binder: form} map for a sequence on one object.
            chosen = form[binder] if isinstance(form, dict) else form
            if chosen not in FORMS:
                raise ValueError("%s: form must be one of %s, not %r" % (binder, ", ".join(FORMS), chosen))
            args = {"obj_rm_gpu": [self.obj, self.rm, self.gpu],
                    "obj_gpu_rm": [self.obj, self.gpu, self.rm]}.get(chosen, [self.obj, self.gpu])
            if binder not in self.funcs:
                raise RuntimeError("binder %s is not present in the configured stock object" % binder)
            sp = self.stack + 0x100000
            self.mu.mem_write(sp, struct.pack("<Q", self.ret))
            for reg, value in zip((self.RDI, self.RSI, self.RDX, self.RCX, self.R8, self.R9), args):
                self.mu.reg_write(reg, value)
            self.mu.reg_write(self.RSP, sp)
            self.mu.reg_write(self.RBP, sp + 0x800)
            try:
                self.mu.emu_start(self.faddr(binder), self.ret, count=50_000_000)
            except Exception as exc:
                rip = self.mu.reg_read(self.RIP)
                raise RuntimeError("%s failed at %#x (%s): %s" % (binder, rip, self._function_at(rip), exc)) from exc
        return self.mu.mem_read(self.obj, self.object_size)


def extract_slots(memory, addr2name):
    slots, pointer_ranges, nonpointer = {}, set(), []
    for off in range(0, len(memory) - 7, 8):
        value = struct.unpack_from("<Q", memory, off)[0]
        name = addr2name.get(value)
        if name:
            slots[off] = name
            pointer_ranges.update(range(off, off + 8))
    for off, byte in enumerate(memory):
        if byte and off not in pointer_ranges:
            nonpointer.append((off, byte))
    runs = []
    for off, byte in nonpointer:
        if runs and off == runs[-1]["offset"] + len(runs[-1]["hex"]) // 2:
            runs[-1]["hex"] += f"{byte:02x}"
        else:
            runs.append({"offset": off, "hex": f"{byte:02x}"})
    return slots, runs

def extract_properties(memory, written, addr2name):
    pointer_ranges = set()
    for off in range(0, len(memory) - 7, 8):
        if struct.unpack_from("<Q", memory, off)[0] in addr2name:
            pointer_ranges.update(range(off, off + 8))
    offsets = sorted(set(written) - pointer_ranges)
    runs = []
    for off in offsets:
        if runs and off == runs[-1]["offset"] + len(runs[-1]["hex"]) // 2:
            runs[-1]["hex"] += f"{memory[off]:02x}"
        else:
            runs.append({"offset": off, "hex": f"{memory[off]:02x}"})
    return runs


def _cache_file(binder, form, object_hash):
    key = hashlib.sha256((binder + "\0" + form + "\0" + object_hash + "\0write-tracking-v2").encode()).hexdigest()
    cache_dir = os.environ.get("VBIOSLAB_STOCKHAL_CACHE", os.path.expanduser("~/.cache/vbios-lab/stockhal"))
    return os.path.join(os.path.expanduser(cache_dir), key + ".json")

def _form_manifest_file(object_hash):
    cache_dir = os.path.expanduser(os.environ.get("VBIOSLAB_STOCKHAL_CACHE", "~/.cache/vbios-lab/stockhal"))
    return os.path.join(cache_dir, "forms-" + object_hash + ".json")

_FUNCTION_INDEX_CACHE = {}
def cached_bindings(function, objects, tags, object_hash):
    """Reverse-index only completed bind-cache rows; never starts Unicorn execution."""
    key = (object_hash, tuple(tags))
    if key not in _FUNCTION_INDEX_CACHE:
        index, cached_objects = {}, set()
        metadata_names = set(_metadata_seeds())
        manifest_path = _form_manifest_file(object_hash)
        try: accepted_forms = json.loads(pathlib.Path(manifest_path).read_text())
        except (OSError, ValueError): accepted_forms = {}
        for name in objects:
            if name in metadata_names:
                record = accepted_forms.get(name)
                forms = [record["form"]] if record else []
            else:
                forms = [SEEDS[name]["form"]] if name in SEEDS else list(FORMS)
            for form in forms:
                path = _cache_file(name, form, object_hash)
                try: rows = json.loads(pathlib.Path(path).read_text())
                except (OSError, ValueError): continue
                cached_objects.add(name)
                for tag in tags:
                    for off, fn in rows.get(tag, {}).get("slots", {}).items():
                        index.setdefault(fn, []).append({"object": name, "slot": f"0x{int(off):x}", "tag": tag, "form": form})
        _FUNCTION_INDEX_CACHE[key] = (index, sorted(cached_objects))
    index, cached_objects = _FUNCTION_INDEX_CACHE[key]
    return {"bindings": index.get(function, []), "cached_objects": cached_objects}

_CONTROL_CACHE = {}
def stock_controls(query):
    """Use nvdriver's decoder; cache its stock-object-hash keyed JSON output."""
    paths = configured()
    obj, source = paths.get("stock_object"), paths.get("nvdriver_src") or paths.get("nvdriver")
    if not obj or not os.path.isfile(obj): raise RuntimeError("stock object is not configured or missing")
    script = os.path.join(source or "", "tools", "decode_rmapi_tables.py")
    if not os.path.isfile(script): raise RuntimeError("configured nvdriver_src lacks tools/decode_rmapi_tables.py")
    digest = hashlib.sha256(pathlib.Path(obj).read_bytes()).hexdigest()
    cache_path = os.path.join(os.path.expanduser(os.environ.get("VBIOSLAB_STOCKHAL_CACHE", "~/.cache/vbios-lab/stockhal")), "controls-" + digest + ".json")
    if digest in _CONTROL_CACHE:
        table = _CONTROL_CACHE[digest]
    else:
        try:
            table = json.loads(pathlib.Path(cache_path).read_text())
        except (OSError, ValueError):
            py = paths.get("unicorn_python")
            if not py or not os.path.isfile(py):
                raise RuntimeError("configured Unicorn/REA Python is required for stock_control; set unicorn_python in %s" % CONFIG_FILE)
            with tempfile.TemporaryDirectory(prefix="vbioslab-controls-") as tmp:
                out = os.path.join(tmp, "controls.json")
                run = __import__('subprocess').run([py, script, obj, "--names", source, "--out", out], capture_output=True, text=True, timeout=300)
                if run.returncode: raise RuntimeError((run.stderr or run.stdout)[-3000:])
                table = json.loads(pathlib.Path(out).read_text())
        _CONTROL_CACHE[digest] = table
        try:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            pathlib.Path(cache_path).write_text(json.dumps(table))
        except OSError: pass
    methods = table.get("methods", [])
    text = str(query).strip()
    if text.lower().startswith("handler:"):
        symbol = text.split(":", 1)[1]
        rows = [m for m in methods if m.get("handler") == symbol]
    elif text.lower().startswith("class:"):
        symbol = text.split(":", 1)[1].lower()
        rows = [m for m in methods if symbol in {str(m.get("owner_class", "")).lower(), str(m.get("classdef", "")).lower()}]
    elif isinstance(query, str) and query.startswith("_"):
        rows = [m for m in methods if m.get("handler") == query]
    elif isinstance(query, str) and not query.lower().startswith("0x") and not query.isdigit():
        rows = [m for m in methods if query.lower() in {
            str(m.get("owner_class", "")).lower(), str(m.get("classdef", "")).lower()}]
    else:
        value = int(query, 0) if isinstance(query, str) else int(query)
        rows = [m for m in methods if int(m["id"]) == value]
    classes = {int(c.get("classId", -1)): c.get("name") or c.get("sym") for c in table.get("class_defs", [])}
    rows = [{**m, "owner_class": classes.get(int(m.get("class", -1)))} for m in rows]
    return {"query": query, "count": len(rows), "controls": rows,
            "decoder_revision": __import__('subprocess').run(["git", "-C", source, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "object_sha256": digest, "evidence": "nvdriver tools/decode_rmapi_tables.py [D]"}


def _split_binders(binder):
    """A list, or a comma-separated string, is a sequence run in order on one object."""
    if isinstance(binder, (list, tuple)):
        return [str(b).strip() for b in binder]
    if "," in binder:
        return [b.strip() for b in binder.split(",") if b.strip()]
    return None


def _resolve_forms(binders, form):
    """Per-binder forms and how each was chosen: {binder: (form, status, basis)}.

    A verified row decides the form; a caller form that disagrees is refused. A binder with no verified row
    is run only on a form the caller names or that a seed records, and the result says so."""
    out = {}
    for b in binders:
        row = FORM_ROWS.get(b)
        if row and row["status"] == "verified":
            if form and form != row["form"]:
                raise ValueError(f"{b} requires verified form {row['form']}, not {form}: {form_basis(b)}")
            out[b] = (row["form"], "verified", form_basis(b))
        elif form:
            out[b] = (form, "explicit-unverified",
                      f"form {form} named by the caller; {form_basis(b)}. Nothing checks it against the stock call site [I]")
        elif row:
            out[b] = (row["form"], "unverified-recorded", form_basis(b) + " [I]")
        else:
            raise ValueError(f"{b} has no recorded call form; pass form= ({', '.join(FORMS)}) "
                             f"and treat the result as unverified, or add a verified row to binder_forms.json")
    return out


def bind(binder, form=None, tags=None, on_class=None):
    """Run binder(s) for tags; binder may be a seed object, one function, or a list/comma string run in order.

    on_class names the class of the object the caller means to bind; a binder recorded for another class
    is refused."""
    form_evidence = None
    form_status_out = None
    form_basis_out = None
    forms_map = None
    sequence = _split_binders(binder)
    class_binders = None if sequence else _metadata_seeds().get(binder)
    metadata_class = bool(class_binders)
    if sequence:
        resolved = _resolve_forms(sequence, form)
        check_classes(sequence, on_class)
        binders, object_name = sequence, "seq:" + ",".join(sequence)
        forms_map = {b: r[0] for b, r in resolved.items()}
        statuses = {r[1] for r in resolved.values()}
        form_status_out = "verified" if statuses == {"verified"} else "unverified"
        form_basis_out = "; ".join(f"{b}: {r[0]} {r[1]} ({r[2]})" for b, r in resolved.items())
        form_evidence = "sequence run in order on one object; each binder on its own recorded form [D]" \
            if form_status_out == "verified" else "sequence includes binders without a verified form [I]"
        form = ";".join(f"{b}={f}" for b, f in forms_map.items()) if len(set(forms_map.values())) > 1 else next(iter(forms_map.values()))
    elif metadata_class:
        binders, object_name = class_binders, binder
        check_classes(binders, on_class or binder)
        rows = [FORM_ROWS.get(b) for b in binders]
        recorded = {r["form"] for r in rows if r and r["status"] == "verified"}
        if all(r and r["status"] == "verified" for r in rows) and len(recorded) == 1:
            seed = {"form": recorded.pop(), "evidence": "every binder of the class has a verified form row [D]"}
            if form and form != seed["form"]:
                raise ValueError(f"{binder} requires verified form {seed['form']}, not {form}")
            form_status_out = "verified"
            form_basis_out = "; ".join(f"{b}: {form_basis(b)}" for b in binders)
        elif form is None:
            seed = discover_seed(binder, tags)
            form_status_out = "inferred"
            form_basis_out = ("form picked by discover_seed from chip variation (an execution heuristic); "
                              "no verified row covers every binder of the class [I]")
        else:
            seed = {"form": form, "evidence": f"explicit candidate form {form}; execution must complete and write function pointers"}
            form_status_out = "unverified"
            form_basis_out = f"form {form} named by the caller; no verified row covers every binder of the class [I]"
        form_evidence = seed["evidence"]
        form = seed["form"]
    else:
        if binder in SEEDS:
            binders, object_name = SEEDS[binder]["binders"], binder
        else:
            binders, object_name = [binder], binder
        check_classes(binders, on_class)
        if binder in SEEDS and form is not None and form != SEEDS[binder]["form"]:
            raise ValueError(f"{binder} requires recorded form {SEEDS[binder]['form']}")
        resolved = _resolve_forms(binders, form)
        chosen = {r[0] for r in resolved.values()}
        if len(chosen) != 1:
            raise ValueError(f"{binder}: binders need different forms; run them as a sequence")
        form = chosen.pop()
        statuses = {r[1] for r in resolved.values()}
        form_status_out = "verified" if statuses == {"verified"} else "unverified"
        form_basis_out = "; ".join(f"{b}: {r[2]}" for b, r in resolved.items())
        form_evidence = "recorded verified form %s [D]" % form if form_status_out == "verified" else \
            "form %s is not verified against the stock call site [I]" % form
    if form not in FORMS and not forms_map:
        raise ValueError("form must be one of " + ", ".join(FORMS))
    selected = [tag_name(t) for t in (tags or ALL_TAGS)]
    unknown = set(selected) - set(TAGS)
    if unknown: raise ValueError("unknown chip tag(s): " + ", ".join(sorted(unknown)))
    paths = configured()
    if not paths["unicorn_python"]:
        raise RuntimeError("Unicorn Python is not configured (set VBIOSLAB_UNICORN_PYTHON or 'unicorn_python' in %s)" % CONFIG_FILE)
    if not paths["stock_object"] or not os.path.isfile(paths["stock_object"]):
        raise RuntimeError("stock object is not configured or missing (set VBIOSLAB_STOCK_OBJECT or 'stock_object' in %s)" % CONFIG_FILE)
    object_hash = hashlib.sha256(pathlib.Path(paths["stock_object"]).read_bytes()).hexdigest()
    rows = {}
    missing = []
    for tag in selected:
        cache_path = _cache_file(object_name, form, object_hash)
        try:
            with open(cache_path) as f: cache = json.load(f)
        except (OSError, ValueError):
            cache = {}
        if tag in cache:
            rows[tag] = cache[tag]
            continue
        missing.append(tag)
    if missing:
        runner = Runner(track_writes=True)
        for tag in missing:
            try:
                memory = runner.execute(binders, forms_map or form, TAGS[tag])
                slots, _ = extract_slots(memory, runner.addr2name)
                properties = extract_properties(memory, runner.written, runner.addr2name)
                rows[tag] = {"slots": slots, "properties": properties}
            except Exception as exc:
                rows[tag] = {"not_executed": f"not executed: {exc}"}
                continue
            cache_path = _cache_file(object_name, form, object_hash)
            try:
                with open(cache_path) as f: cache = json.load(f)
            except (OSError, ValueError): cache = {}
            cache[tag] = rows[tag]
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".stockhal-", dir=os.path.dirname(cache_path))
            with os.fdopen(fd, "w") as f: json.dump(cache, f, sort_keys=True)
            os.replace(tmp, cache_path)
    if metadata_class and not any(rec.get("slots") for rec in rows.values()):
        reasons = "; ".join(rec.get("not_executed", "completed without function-pointer writes") for rec in rows.values())
        raise RuntimeError(f"not executed: {binder} form {form} did not produce function pointers ({reasons})")
    if metadata_class and form_evidence and (form_status_out == "verified" or
                                             ("form " in form_evidence and "completed and wrote" in form_evidence)):
        manifest_path = _form_manifest_file(object_hash)
        try: manifest = json.loads(pathlib.Path(manifest_path).read_text())
        except (OSError, ValueError): manifest = {}
        manifest[binder] = {"form": form, "evidence": form_evidence}
        try:
            os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
            tmp = manifest_path + ".tmp"
            pathlib.Path(tmp).write_text(json.dumps(manifest, sort_keys=True))
            os.replace(tmp, manifest_path)
        except OSError: pass
    result = {"object": object_name, "binders": binders, "form": form, "form_evidence": form_evidence,
            "form_status": form_status_out, "form_basis": form_basis_out,
            "classes": check_classes(binders),
            "object_sha256": object_hash, "tags": {t: rows[t] for t in selected},
            "evidence": "executed stock binder in Unicorn [D]"}
    if forms_map:
        result["forms"] = forms_map
    if form_status_out != "verified":
        result["form_warning"] = ("call form is not verified against the stock create-function call site; a wrong "
                                  "order can complete and leave different values (often zeros) without failing")
    return result


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("binder")
    ap.add_argument("--form", choices=list(FORMS))
    ap.add_argument("--tags", nargs="*")
    ap.add_argument("--on-class", help="class of the object the binders are meant for; a binder of another class is refused")
    ap.add_argument("--audit-discovery", action="store_true",
                    help="compare discovery's pick with each verified row (ignores the binder argument)")
    args = ap.parse_args(argv)
    if args.audit_discovery:
        print(json.dumps(audit_discovery()))
        return
    print(json.dumps(bind(args.binder, args.form, args.tags, args.on_class)))


if __name__ == "__main__":
    main()
