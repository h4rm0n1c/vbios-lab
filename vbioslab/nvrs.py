"""Thin runtime bridge to nvdriver's Rust VBIOS transforms."""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TEMPLATE = ROOT / "nvrs_bridge"
CACHE = pathlib.Path(os.path.expanduser(os.environ.get("VBIOSLAB_NVRS_CACHE", "~/.cache/vbios-lab/nvrs-bridge")))


def nvdriver_source():
    from registers import CONFIG_FILE, _CFG
    value = os.environ.get("VBIOSLAB_NVDRIVER_SRC") or _CFG.get("nvdriver_src")
    if not value:
        raise RuntimeError(f"nvdriver source is not configured (set VBIOSLAB_NVDRIVER_SRC or nvdriver_src in {CONFIG_FILE})")
    path = pathlib.Path(os.path.expanduser(value)).resolve()
    if not (path / "src/nvidia/Cargo.toml").is_file():
        raise RuntimeError(f"configured nvdriver_src has no src/nvidia/Cargo.toml: {path}")
    return path


_BUILD_FAILED = {}  # (cache, fingerprint) -> message, for this process


def build(cache_dir=None):
    src = nvdriver_source()
    rev = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "-C", str(src), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout.strip())
    cache = pathlib.Path(cache_dir) if cache_dir is not None else CACHE
    cache.mkdir(parents=True, exist_ok=True)
    main = TEMPLATE / "main.rs"
    cargo_template = TEMPLATE / "Cargo.toml.template"
    cargo = cargo_template.read_text().replace("__NVDRIVER_SRC__", str(src))
    fingerprint = hashlib.sha256((cargo + main.read_text() + rev).encode()).hexdigest()
    stamp = cache / "build.json"
    binary = cache / "target/release/nvrs-bridge"
    current = None
    try: current = json.loads(stamp.read_text())
    except (OSError, ValueError): pass
    if not binary.is_file() or current != {"fingerprint": fingerprint, "nvdriver_commit": rev}:
        (cache / "src").mkdir(parents=True, exist_ok=True)
        (cache / "Cargo.toml").write_text(cargo)
        (cache / "src/main.rs").write_text(main.read_text())
        # Run from the nvdriver checkout so rustup honors its pinned rust-toolchain.toml. A failure is remembered for
        # this fingerprint, so one request (nvrs_diff over many images) does not retry the build per image.
        key = (str(cache), fingerprint)
        if key in _BUILD_FAILED:
            raise RuntimeError(_BUILD_FAILED[key])
        cmd = ["cargo", "build", "--release", "--manifest-path", str(cache / "Cargo.toml")]
        try:
            subprocess.run(cmd, check=True, cwd=src, capture_output=True, text=True)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            detail = (getattr(e, "stderr", None) or str(e)).strip().splitlines()[-1:] or [str(e)]
            _BUILD_FAILED[key] = (
                f"the nvrs bridge (nvdriver's Rust VBIOS parsers) is not built for nvdriver {rev[:12]} at {cache} and "
                f"building it failed ({detail[0][:200]}). Build it once with: cd {src} && {' '.join(cmd)} (needs the "
                f"toolchain pinned by {src}/rust-toolchain.toml), or carry the bridge cache "
                f"(~/.cache/vbios-lab/nvrs-bridge) over from a previous installation if its nvdriver commit matches.")
            raise RuntimeError(_BUILD_FAILED[key]) from None
        stamp.write_text(json.dumps({"fingerprint": fingerprint, "nvdriver_commit": rev}, sort_keys=True) + "\n")
    return str(binary), rev, str(src), dirty


def _run(command, image, args=(), cache_dir=None):
    binary, rev, src, dirty = build(cache_dir)
    proc = subprocess.run([binary, command, str(image), *map(str, args)], capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or f"nvrs bridge exited {proc.returncode}")
    try: result = json.loads(proc.stdout)
    except ValueError as e: raise RuntimeError(f"invalid JSON from nvrs bridge: {e}") from e
    return {"nvdriver_commit": rev, "nvdriver_tree": src, "nvdriver_dirty": dirty, "result": result}


def _pmu_context(image):
    import container
    import profile as vprofile
    p = vprofile.build(image)
    c = p.get("containers")
    if not c:
        raise ValueError("image has no vbios-lab container profile")
    with open(image, "rb") as stream:
        data = stream.read()
    base, _kind, _ifr = container.locate_base(data)
    if base is None or not c.get("images"):
        raise ValueError("image has no located ROM image")
    first = c["images"][0]
    if p["bit"].get("offset_rel") is None or first.get("length") is None:
        raise ValueError("PMU groups require a BIT directory and a declared legacy image length")
    # nvdriver's nvml/pmu model uses the UEFI-skip expansion, a separate stock path from OBJVBIOS.
    return base, int(p["bit"]["offset_rel"]), int(first["length"]), int(container.uefi_skip_expansion(data, base)[1])


NO_THERMAL_OFFSET = "vbios-lab found no thermal table offset"  # thermal-table not run: it needs vbios-lab's offset


def run_command(image, command, cache_dir=None):
    image = os.path.abspath(image)
    if command == "thermal-table":
        import profile as vprofile
        p = vprofile.build(image)
        section = p.get("thermal") or {}
        rel = section.get("rel")
        if rel is None:
            return {"nvdriver_commit": None, "nvdriver_tree": str(nvdriver_source()), "nvdriver_dirty": None,
                    "result": {"status": "unavailable", "reason": NO_THERMAL_OFFSET}}
        offset = int(p["containers"].get("prefix_bytes") or 0) + int(rel)
        return _run(command, image, (f"0x{offset:x}",), cache_dir=cache_dir)
    if command == "pmu-groups":
        prefix, bit, base, expansion = _pmu_context(image)
        # gv100_pmu_tables consumes image-relative coordinates and bytes, as the driver does.
        with open(image, "rb") as f: data = f.read()
        fd, path = tempfile.mkstemp(prefix="nvrs-", suffix=".rom")
        try:
            with os.fdopen(fd, "wb") as f: f.write(data[prefix:])
            return _run(command, path, (f"0x{bit:x}", f"0x{base:x}", f"0x{expansion:x}"), cache_dir=cache_dir)
        finally:
            try: os.unlink(path)
            except OSError: pass
    if command in ("devinit", "fwsec"):
        # Both ROM parsers read image 0 at offset 0, as the driver reads the PROM; drop any file prefix.
        import container
        with open(image, "rb") as f: data = f.read()
        prefix, _kind, _ifr = container.locate_base(data)
        if prefix:
            fd, path = tempfile.mkstemp(prefix="nvrs-", suffix=".rom")
            try:
                with os.fdopen(fd, "wb") as f: f.write(data[prefix:])
                return _run(command, path, cache_dir=cache_dir)
            finally:
                try: os.unlink(path)
                except OSError: pass
    return _run(command, image, cache_dir=cache_dir)


_DEVINIT_PATH_ABSENT = {
    "NoFalconDataToken": "no BIT token 0x70 version 2 with a data size of at least 4",
    "NoPmuLookupTable": "no PMU lookup table (version 1) at the BIT 0x70 pointer",
    "NoDevinitEntry": "the PMU lookup table has no application 4 / target 1 row",
}

def nvrs_vbios(image, commands=None):
    """Run selected nvdriver transforms; each result remains separately attributed."""
    allowed = {"devinit", "rom", "pmu-groups", "volt-devices", "thermal-table"}
    commands = ["devinit"] if commands is None else commands
    out = []
    for command in commands:
        if command not in allowed:
            raise ValueError(f"unsupported nvrs command {command!r}; choose {', '.join(sorted(allowed))}")
        item = run_command(image, command)
        item["command"] = command
        item["evidence"] = {
            "devinit": "ucode/table/script offsets and sizes are parsed by nvdriver's GV100 PMU Devinit parser (_nv037435rm/_nv000287rm); status/error are parser outcomes",
            "rom": "normalization and image descriptors are parsed by nvdriver (_nv016399rm/_nv060125rm); validation fields are stock-derived (_nv059839rm); these are parser results, not raw table copies",
            "pmu-groups": "serialized PMU object groups produced by nvdriver; [O] one V100-SXM2-16GB stock super-surface; not REA-confirmed; payload fields are not direct VBIOS table fields",
            "volt-devices": "dev_type and index come from BIT P[20]; pwm_period_raw=0xa0 and min_uv/max_uv are nvdriver constants; volt_step_uv is the P[20] step when esz>=26, otherwise nvdriver default 5000 (zero is also defaulted to 5000)",
            "thermal-table": "nvdriver transform; records/version/declared from bytes at BIT P thermal_table_ptr; status/end are parser outcomes",
        }[command]
        err = (item.get("result") or {}).get("error")
        if command == "devinit" and err in _DEVINIT_PATH_ABSENT:
            # The parser looked for one specific path and did not find it. That is a scoped negative for that path,
            # not evidence that the image has no init scripts or devinit data.
            item["evidence_status"] = "not_found"
            item["scope"] = (_DEVINIT_PATH_ABSENT[err] + ". The GV100 PMU Devinit parser follows BIT token 0x70 version 2 "
                             "to the PMU lookup table and takes the row with application 4 / target 1; images that boot "
                             "from BIT 'I' init scripts (for example Maxwell) need not have it: use vbios_initregs for "
                             "their init scripts")
        out.append(item)
    return {"image": os.path.abspath(image), "commands": out}
