"""Qualification audit hook (loaded via PYTHONPATH). Records every file open, directory listing and subprocess
argument that touches a watched root, so a gate can prove which user paths a run read or wrote.

QUALIFY_AUDIT_LOG   file to append JSON lines to
QUALIFY_AUDIT_WATCH os.pathsep-separated absolute roots to watch
"""
import json
import os
import sys

_log = os.environ.get("QUALIFY_AUDIT_LOG")
_roots = tuple(r.rstrip("/") + "/" for r in os.environ.get("QUALIFY_AUDIT_WATCH", "").split(os.pathsep) if r)

if _log and _roots:
    _fd = os.open(_log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    _busy = [False]

    def _hit(value):
        if isinstance(value, bytes):
            value = os.fsdecode(value)
        if not isinstance(value, str):
            return None
        path = value if os.path.isabs(value) else os.path.join(os.getcwd(), value)
        return value if (os.path.normpath(path) + "/").startswith(_roots) else None

    def _hook(event, args):
        if _busy[0]:
            return
        if event not in ("open", "os.listdir", "os.scandir", "subprocess.Popen", "os.mkdir", "os.rename",
                         "os.remove", "shutil.rmtree"):
            return
        _busy[0] = True
        try:
            hits = []
            if event == "subprocess.Popen":
                argv = args[1] if len(args) > 1 else None
                seq = argv if isinstance(argv, (list, tuple)) else [argv]
                hits = [h for h in (_hit(a) for a in seq) if h]
            elif args:
                h = _hit(args[0])
                hits = [h] if h else []
            if hits:
                mode = args[1] if event == "open" and len(args) > 1 else None
                rec = {"pid": os.getpid(), "event": event, "paths": hits, "mode": mode if isinstance(mode, str) else None,
                       "argv0": sys.argv[0] if sys.argv else None}
                os.write(_fd, (json.dumps(rec) + "\n").encode())
        except Exception:
            pass
        finally:
            _busy[0] = False

    sys.addaudithook(_hook)
