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
CACHE = pathlib.Path(os.path.expanduser("~/.cache/vbios-lab/nvrs-bridge"))


def nvdriver_source():
    from registers import CONFIG_FILE, _CFG
    value = os.environ.get("VBIOSLAB_NVDRIVER_SRC") or _CFG.get("nvdriver_src")
    if not value:
        raise RuntimeError(f"nvdriver source is not configured (set VBIOSLAB_NVDRIVER_SRC or nvdriver_src in {CONFIG_FILE})")
    path = pathlib.Path(os.path.expanduser(value)).resolve()
    if not (path / "src/nvidia/Cargo.toml").is_file():
        raise RuntimeError(f"configured nvdriver_src has no src/nvidia/Cargo.toml: {path}")
    return path


def build():
    src = nvdriver_source()
    rev = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    CACHE.mkdir(parents=True, exist_ok=True)
    main = TEMPLATE / "main.rs"
    cargo_template = TEMPLATE / "Cargo.toml.template"
    cargo = cargo_template.read_text().replace("__NVDRIVER_SRC__", str(src))
    fingerprint = hashlib.sha256((cargo + main.read_text() + rev).encode()).hexdigest()
    stamp = CACHE / "build.json"
    binary = CACHE / "target/release/nvrs-bridge"
    current = None
    try: current = json.loads(stamp.read_text())
    except (OSError, ValueError): pass
    if not binary.is_file() or current != {"fingerprint": fingerprint, "nvdriver_commit": rev}:
        (CACHE / "src").mkdir(parents=True, exist_ok=True)
        (CACHE / "Cargo.toml").write_text(cargo)
        (CACHE / "src/main.rs").write_text(main.read_text())
        # Run from the nvdriver checkout so rustup honors its pinned rust-toolchain.toml.
        subprocess.run(["cargo", "build", "--release", "--manifest-path", str(CACHE / "Cargo.toml")], check=True, cwd=src)
        stamp.write_text(json.dumps({"fingerprint": fingerprint, "nvdriver_commit": rev}, sort_keys=True) + "\n")
    return str(binary), rev


def _run(command, image, args=()):
    binary, rev = build()
    proc = subprocess.run([binary, command, str(image), *map(str, args)], capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or f"nvrs bridge exited {proc.returncode}")
    try: result = json.loads(proc.stdout)
    except ValueError as e: raise RuntimeError(f"invalid JSON from nvrs bridge: {e}") from e
    return {"nvdriver_commit": rev, "result": result}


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


def run_command(image, command):
    image = os.path.abspath(image)
    if command == "pmu-groups":
        prefix, bit, base, expansion = _pmu_context(image)
        # gv100_pmu_tables consumes image-relative coordinates and bytes, as the driver does.
        with open(image, "rb") as f: data = f.read()
        fd, path = tempfile.mkstemp(prefix="nvrs-", suffix=".rom")
        try:
            with os.fdopen(fd, "wb") as f: f.write(data[prefix:])
            return _run(command, path, (f"0x{bit:x}", f"0x{base:x}", f"0x{expansion:x}"))
        finally:
            try: os.unlink(path)
            except OSError: pass
    if command == "devinit":
        # parse_devinit_from_rom reads the PCI image at offset 0, as the driver reads the PROM; drop any file prefix.
        import container
        with open(image, "rb") as f: data = f.read()
        prefix, _kind, _ifr = container.locate_base(data)
        if prefix:
            fd, path = tempfile.mkstemp(prefix="nvrs-", suffix=".rom")
            try:
                with os.fdopen(fd, "wb") as f: f.write(data[prefix:])
                return _run(command, path)
            finally:
                try: os.unlink(path)
                except OSError: pass
    return _run(command, image)


def nvrs_vbios(image, commands=None):
    """Run selected nvdriver transforms; each result remains separately attributed."""
    allowed = {"devinit", "rom", "pmu-groups", "volt-devices"}
    commands = commands or ["devinit", "rom", "volt-devices"]
    out = []
    for command in commands:
        if command not in allowed:
            raise ValueError(f"unsupported nvrs command {command!r}; choose {', '.join(sorted(allowed))}")
        item = run_command(image, command)
        item["command"] = command
        item["evidence"] = {
            "devinit": "nvdriver transform; GV100 PMU Devinit parser (_nv037435rm/_nv000287rm)",
            "rom": "nvdriver transform; stock-derived (_nv059839rm acceptance; _nv060125rm descriptors; _nv016399rm prefix normalization)",
            "pmu-groups": "nvdriver transform; [O] one V100-SXM2-16GB stock super-surface; not REA-confirmed",
            "volt-devices": "nvdriver transform; pmu_volt::parse_vbios_volt_devices on the BIT voltage-device table",
        }[command]
        out.append(item)
    return {"image": os.path.abspath(image), "commands": out}
