"""The MCP reply contract shared by every tool: evidence status, unknown names, provenance, serialisation, budget.

Evidence status (so an empty answer is never mistaken for a negative one). Any reply or row that can be empty,
zero or null because of scope or missing input carries `evidence_status`, one of:

    found          the answer is there
    not_found      searched completely and nothing matched; `scope` says what was searched
    not_available  the input is missing, unconfigured, uncached or its subprocess failed; `reason` says which
    partial        only part was searched; `coverage` says what was and was not covered

Build them with found() / not_found() / not_available() / partial(); `violations()` checks a reply. An unknown
name (section, field, key, view, chip, object, trace) is an error that lists the valid values: raise
UnknownName (a ValueError), never return null or 0.

Tools import this module as `import reply` (vbioslab/ is on sys.path, as for every other module here).
"""
import hashlib
import json
import math
import os
import subprocess

STATUSES = ("found", "not_found", "not_available", "partial")
COMPANION = {"not_found": "scope", "not_available": "reason", "partial": "coverage"}


def found(**fields):
    """A non-empty answer."""
    return {"evidence_status": "found", **fields}


def not_found(scope, **fields):
    """A complete search that matched nothing; `scope` says what was searched."""
    return {"evidence_status": "not_found", "scope": scope, **fields}


def not_available(reason, **fields):
    """No answer because an input is missing, unconfigured, uncached or failed; `reason` says which."""
    return {"evidence_status": "not_available", "reason": reason, **fields}


def partial(coverage, **fields):
    """An answer over part of the requested scope; `coverage` says what was and was not covered."""
    return {"evidence_status": "partial", "coverage": coverage, **fields}


def searched(items, scope, **fields):
    """found when `items` is non-empty, else not_found with `scope`. Use only when the search was complete."""
    return found(**fields) if items else not_found(scope, **fields)


class UnknownName(ValueError):
    """An unknown name, reported with the valid values (at most `shown` of them) and close matches."""

    def __init__(self, kind, name, valid, shown=60):
        import difflib
        valid = sorted({str(v) for v in valid})
        close = difflib.get_close_matches(str(name), valid, 3)
        listed = ", ".join(valid[:shown]) + (" ... (%d more)" % (len(valid) - shown) if len(valid) > shown else "")
        message = "unknown %s %r; valid: %s" % (kind, name, listed or "(none)")
        if close:
            message += "; did you mean %s?" % " or ".join(close)
        super().__init__(message)
        self.kind, self.name, self.valid, self.close = kind, name, valid, close


def require_known(kind, name, valid):
    """`name` if it is one of `valid`, else UnknownName."""
    if name not in valid:
        raise UnknownName(kind, name, valid)
    return name


def violations(obj, path="$", limit=20):
    """Places where `obj` breaks the evidence_status convention: an unknown status, or a status without its
    companion field (scope, reason, coverage). Returns at most `limit` messages."""
    out = []

    def walk(x, at):
        if len(out) >= limit:
            return
        if isinstance(x, dict):
            if "evidence_status" in x:
                status = x["evidence_status"]
                if status not in STATUSES:
                    out.append("%s.evidence_status: %r is not one of %s" % (at, status, ", ".join(STATUSES)))
                elif status in COMPANION and x.get(COMPANION[status]) in (None, "", [], {}):
                    out.append("%s: evidence_status %s needs a non-empty %r" % (at, status, COMPANION[status]))
            for k, v in x.items():
                walk(v, "%s.%s" % (at, k))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, "%s[%d]" % (at, i))
    walk(obj, path)
    return out


# ---- serialisation -------------------------------------------------------------------------------

def _finite(x):
    """A copy with NaN and infinities as strings (JSON has no representation for them)."""
    if isinstance(x, float) and not math.isfinite(x):
        return str(x)
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_finite(v) for v in x]
    return x


def _wire_value(x):
    """What JSON cannot hold goes as a string. Bytes are refused: a reply names file content by hash, it never carries it."""
    if isinstance(x, (bytes, bytearray, memoryview)):
        raise TypeError("a reply holds raw bytes")
    return str(x)


def dumps(obj):
    """Compact JSON, as sent on the wire: no indentation, no spaces, non-JSON values as strings."""
    try:
        return json.dumps(obj, separators=(",", ":"), default=_wire_value, allow_nan=False)
    except ValueError:  # NaN or infinity somewhere
        return json.dumps(_finite(obj), separators=(",", ":"), default=_wire_value, allow_nan=False)


def text_result(obj, is_error=False):
    """An MCP tools/call result holding `obj` as one compact JSON text item."""
    out = {"content": [{"type": "text", "text": dumps(obj)}]}
    if is_error:
        out["isError"] = True
    return out


def wire_size(result, request_id=0):
    """Bytes of the JSON-RPC line (with newline) that carries an MCP tools/call `result`, exactly as the server
    writes it. Tools that size their own pages should measure with this."""
    return len(dumps({"jsonrpc": "2.0", "id": request_id, "result": result}).encode()) + 1


# ---- reply budget --------------------------------------------------------------------------------
# DEFAULT_BUDGET bounds every tools/call reply line; a caller may raise it per call up to MAX_BUDGET with the
# `max_reply_bytes` argument. Reasons are in docs/mcp-tools.md ("Reply size").
DEFAULT_BUDGET = 64 * 1024
MIN_BUDGET = 4 * 1024
MAX_BUDGET = 1024 * 1024


# ---- provenance ----------------------------------------------------------------------------------
PACKAGE = os.path.dirname(os.path.abspath(__file__))


def _config_file():
    return os.environ.get("VBIOSLAB_CONFIG", os.path.join(os.path.expanduser("~"), ".config/vbios-lab/config.json"))


def _package_files():
    """Every file of the package that can change an answer (code and bundled data), skipping byte-code."""
    out = []
    for root, dirs, files in os.walk(PACKAGE):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        out += [os.path.join(root, f) for f in sorted(files) if not f.endswith((".pyc", ".pyo"))]
    return out


def _stat_key(paths):
    key = []
    for p in paths:
        try:
            st = os.stat(p)
            key.append((p, st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((p, None, None))
    return tuple(key)


def _git(*args):
    try:
        p = subprocess.run(["git", "-C", PACKAGE, *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


class Provenance:
    """What code and configuration answered: computed once when the server starts, plus a cheap per-reply check
    that neither changed on disk since (modules imported later would then come from different code)."""

    def __init__(self):
        from _version import __version__
        self.files = _package_files()
        digest = hashlib.sha256()
        for path in self.files:
            digest.update(os.path.relpath(path, PACKAGE).encode() + b"\0")
            try:
                with open(path, "rb") as stream:
                    digest.update(hashlib.sha256(stream.read()).digest())
            except OSError:
                digest.update(b"unreadable")
        self.config_path = _config_file()
        commit = _git("rev-parse", "HEAD")
        status = _git("status", "--porcelain", "--", ".") if commit else None
        self.stamp = {"version": __version__,
                      "commit": commit.strip()[:12] if commit else None,
                      "dirty": bool(status.strip()) if status is not None else None,
                      "code": digest.hexdigest()[:12],
                      "config": self.config_digest()}
        self._files_key = _stat_key(self.files)
        self._config_key = _stat_key([self.config_path])

    def config_digest(self):
        """sha256 (12 hex) of the config file's bytes, its path and every VBIOSLAB_* environment variable."""
        try:
            with open(self.config_path, "rb") as stream:
                body = hashlib.sha256(stream.read()).hexdigest()
        except OSError:
            body = None
        env = {k: v for k, v in sorted(os.environ.items()) if k.startswith("VBIOSLAB_")}
        blob = json.dumps({"config_file": self.config_path, "sha256": body, "env": env}, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:12]

    def changed(self):
        """Which of code/config changed on disk since the server started (new, removed or modified files)."""
        out = []
        if _stat_key(_package_files()) != self._files_key:
            out.append("code")
        if _stat_key([self.config_path]) != self._config_key:
            out.append("config")
        return out

    def envelope(self):
        """The small provenance object added to every tool reply."""
        out = dict(self.stamp)
        changed = self.changed()
        if changed:
            out["changed_since_start"] = changed
        return out


_PROVENANCE = None


def provenance():
    """The server's provenance object (computed on first use)."""
    global _PROVENANCE
    if _PROVENANCE is None:
        _PROVENANCE = Provenance()
    return _PROVENANCE
