"""Sandbox HOMEs for qualification runs.

Every run gets its own HOME with XDG directories inside it, no inherited VBIOSLAB_* variables, the audit hook on
PYTHONPATH, and (for live runs) a copy of the user's configuration with paths made absolute plus copies of the
caches/index. The user's own ~/.cache/vbios-lab and ~/.config/vbios-lab are only ever read (copied), never used.
"""
import json
import os
import shutil
import site
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUDIT_SITE = HERE / "audit_site"
REAL_HOME = Path(os.path.expanduser("~")).resolve()
USER_CONFIG = REAL_HOME / ".config/vbios-lab/config.json"
USER_CACHE = REAL_HOME / ".cache/vbios-lab"
# Inputs named by the configuration file (paths). github_repo is a name, not a path.
PATH_KEYS = ("envytools", "nvdriver", "swref", "stock_object", "unicorn_python", "nvdriver_src", "nvgpu_hw")
# Cache sub-directories copied into live sandboxes (old inventory snapshots are not).
CACHE_DIRS = ("callsites", "evidence-index", "github", "nvrs-bridge", "program-census", "semantic", "stockhal",
              "stock-symbols")
# Environment kept from the caller; everything else, in particular VBIOSLAB_*, XDG_* and HOME, is replaced.
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "TERM", "TMPDIR")
# Rust toolchain isolation. A cold nvrs bridge build runs cargo in the nvdriver checkout; with a sandbox HOME rustup then
# downloads the checkout's pinned toolchain (rust-toolchain.toml, 1.100.0: 711 MB) into the sandbox, from the network.
# Qualification must not build or download anything: cargo/rustc/rustup are replaced by shims that record the call
# (argv, cwd, parent command) in <home>/toolchain-calls.log and fail, and rustup auto-install is off besides.
TOOLCHAIN_SHIMS = ("cargo", "rustc", "rustup")
TOOLCHAIN_LOG = "toolchain-calls.log"


def absolute_config(src=USER_CONFIG):
    """The user's configuration with every '~' expanded against the real home (the sandbox HOME differs)."""
    cfg = json.loads(Path(src).read_text())
    exp = lambda v: os.path.expanduser(v) if isinstance(v, str) else v
    for k in PATH_KEYS:
        if k in cfg:
            cfg[k] = exp(cfg[k])
    if isinstance(cfg.get("research_dirs"), list):
        cfg["research_dirs"] = [exp(x) for x in cfg["research_dirs"]]
    for t in cfg.get("traces") or []:
        if isinstance(t, dict) and "path" in t:
            t["path"] = exp(t["path"])
    return cfg


def make_home(home, config=None, caches=(), cache_src=USER_CACHE, index_src=None):
    """Create a fresh sandbox HOME. `config` (dict) is written as its vbios-lab config; `caches` names the cache
    sub-directories copied from `cache_src`; `index_src` is copied as the corpus index. Returns the index path."""
    home = Path(home).resolve()
    if home.exists():
        shutil.rmtree(home)
    for d in (".config", ".cache", ".local/share", ".local/state", "tmp"):
        (home / d).mkdir(parents=True, exist_ok=True)
    if config is not None:
        (home / ".config/vbios-lab").mkdir(parents=True)
        (home / ".config/vbios-lab/config.json").write_text(json.dumps(config, indent=1))
    cache = home / ".cache/vbios-lab"
    cache.mkdir(parents=True)
    for name in caches:
        src = Path(cache_src) / name
        if src.is_dir():
            shutil.copytree(src, cache / name, symlinks=True)
    index = None
    if index_src:
        index = cache / "corpus-inventory.json"
        shutil.copyfile(index_src, index)
    return index


def env_for(tree, home, extra=None, audit_log=None, watch=(), inherit=KEEP_ENV):
    """Process environment for a sandboxed run of `tree`."""
    home = Path(home).resolve()
    env = {k: os.environ[k] for k in inherit if k in os.environ}
    env.update({
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_STATE_HOME": str(home / ".local/state"),
        "TMPDIR": str(home / "tmp"),
        "PYTHONDONTWRITEBYTECODE": "1",
        # Installed software stays importable (user site-packages, e.g. unicorn); it is code, not vbios-lab state.
        "PYTHONUSERBASE": site.getuserbase(),
        "PYTHONPATH": os.pathsep.join([str(AUDIT_SITE), os.path.abspath(tree)]),
    })
    if audit_log:
        env["QUALIFY_AUDIT_LOG"] = str(audit_log)
        env["QUALIFY_AUDIT_WATCH"] = os.pathsep.join(str(w) for w in watch)
    shims = home / ".qualify-shims"
    if home.is_dir():  # (an environment can be computed for a HOME not made yet; nothing is created then)
        _write_shims(shims, home)
        env["PATH"] = os.pathsep.join([str(shims), env.get("PATH", "")])
    env.update({"CARGO_HOME": str(home / ".cargo"), "RUSTUP_HOME": str(home / ".rustup"), "RUSTUP_AUTO_INSTALL": "0"})
    env.update(extra or {})
    return env


def _write_shims(shims, home):
    shims.mkdir(exist_ok=True)
    for name in TOOLCHAIN_SHIMS:
        s = shims / name
        s.write_text("#!/bin/sh\n"
                     f"{{ printf '%s\\t' \"{name} $*\" \"$(pwd)\"; ps -o args= -p $PPID; }} >> '{home / TOOLCHAIN_LOG}'\n"
                     f"echo 'qualification sandbox: {name} is disabled (no toolchain builds or downloads)' >&2\n"
                     "exit 97\n")
        s.chmod(0o755)


def toolchain_calls(root):
    """Every recorded cargo/rustc/rustup call under the sandboxes in `root`: (home, line)."""
    return [(str(log.parent), line) for log in sorted(Path(root).rglob(TOOLCHAIN_LOG))
            for line in log.read_text(errors="replace").splitlines() if line.strip()]


def read_audit(path):
    if not Path(path).exists():
        return []
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def watched_roots(*homes):
    """The user-state roots no hermetic run may touch: vbios-lab's cache and configuration under each home."""
    roots = []
    for h in homes:
        roots += [Path(h) / ".cache/vbios-lab", Path(h) / ".config/vbios-lab"]
    return roots


if __name__ == "__main__":
    print(json.dumps(absolute_config(), indent=1), file=sys.stderr)


def dispose_homes(root):
    """Remove every sandbox HOME under `root` (directories holding the .qualify-shims marker, which env_for writes into
    each HOME it serves), after the run's results are written. Logs, audit logs, results.json and the toolchain-call
    log (copied next to the HOME) are kept. Returns bytes freed."""
    freed = 0
    for marker in sorted(Path(root).rglob(".qualify-shims")):
        home = marker.parent
        log = home / TOOLCHAIN_LOG
        if log.exists():
            shutil.copyfile(log, home.parent / f"{home.name}.{TOOLCHAIN_LOG}")
        for dirpath, _dirs, files in os.walk(home):
            for f in files:
                try:
                    freed += os.lstat(os.path.join(dirpath, f)).st_size
                except OSError:
                    pass
        shutil.rmtree(home, ignore_errors=True)
    return freed
