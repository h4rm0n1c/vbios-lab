"""MCP binding of the research tools in nvx/: the model of the driver, the VBIOS map, offline runs and long comparisons.

The two lookups need only what this repository ships. The others need nvx/setup.sh, which takes NVIDIA's driver file.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import nvx_jobs as jobs

NVX = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "nvx")
WAIT = 45                                     # seconds; the server answers one call at a time
PASCAL = ("GP102", "GP104", "GP106", "GP107")     # from the public Tesla P40 recording (nvx-exec --chip)
CHIPS = ("GM107", "GV100", *PASCAL)
KINDS = ("compare_controls", "replay_requests", "compare_graphics", "vbios_map", "firmware_census")
S = {"type": "string"}


def deps():
    return os.environ.get("NVX_DEPS") or os.path.join(NVX, "deps")


def _env(**more):
    """The tools take their own configuration from deps/config.json, not the one of this server."""
    return {**{k: v for k, v in os.environ.items() if not k.startswith("VBIOSLAB_")}, "NVX_DEPS": deps(), **more}


def _missing(*names, chip="GM107"):
    """A not_available reply when setup.sh did not run, or None."""
    need = ["nv-kernel.o_binary", "venv/bin/python3", "nvdriver", *names]
    lacks = [n for n in need if not os.path.exists(os.path.join(deps(), n))]
    if not lacks:
        return None
    return {"evidence_status": "not_available", "reason": "%s not in %s" % (", ".join(lacks), deps()),
            "how": "nvx/setup.sh NV-KERNEL.O_BINARY GTX750TI.rom (nvx/README.md, Setup); NVIDIA's files are not in this repository"}


def _word(name, value):
    """A value that goes on a command line: never an option."""
    value = str(value)
    if not value or value.startswith("-") or "\0" in value:
        raise ValueError("%s: %r is empty or starts with '-'" % (name, value))
    return value


def _reply(kind, commands, env=None, wait=WAIT, keep=False, limit=200):
    job = jobs.start(kind, commands, env=env or _env(), cwd=NVX)
    jobs.wait(job, wait)
    return _view(job, 0, limit, keep)


def _state(job):
    """(state, exit status, note). The comparisons end with 1 when they find something; a crash of Python ends with 1 too."""
    now, rc = jobs.state(job)
    kind = job.split("-")[0]
    if rc == 1 and kind in ("compare_controls", "replay_requests", "pmu_handler") and jobs.output(job, 0, 1)["lines"]:
        errors = jobs.errors(job, 10 ** 6)
        if not any("Traceback" in e for e in errors) and (kind == "replay_requests" or not errors):    # that one prints its progress there
            return "done", rc, "exit status 1: it ran to its end and found differences, which are in the output"
    return now, rc, None


def _view(job, offset, limit, keep=True):
    now, rc, note = _state(job)
    out = {"state": now, "exit_code": rc, **jobs.output(job, offset, limit)}
    if now == "running":
        out.update(evidence_status="partial", coverage="still running: ask research_job with action=status and this job")
    elif now == "done":
        out["evidence_status"] = "found"
        if note:
            out["note"] = note
        if not out["lines"]:
            out.update(note="the command ended well and printed no result line; its messages follow", messages=jobs.errors(job, 24))
    else:
        out.update(evidence_status="not_available", reason="the command failed" if now == "failed" else "the job was stopped, or the machine restarted", errors=jobs.errors(job, 24))
    if keep or now == "running" or out["next_offset"] is not None:
        out["job"] = job
    else:
        jobs.remove(job)
    return out


# ---------------------------------------------------------------- the model, without setup.sh

ARCHIVES = ("model/model.sqlite.xz", "data/vbios-gm107.tar.xz")


def model_folder():
    """The folder of model.sqlite with the VBIOS map in it: that of setup.sh, else one unpacked into the cache at the first question."""
    own = os.path.join(deps(), "vbios", "results")
    if os.path.isfile(os.path.join(own, "model.sqlite")):
        return own
    h = hashlib.sha256()
    for name in ARCHIVES:
        with open(os.path.join(NVX, name), "rb") as f:
            h.update(f.read())
    home = os.path.expanduser("~/.cache/vbios-lab/nvx")
    folder = os.path.join(home, h.hexdigest()[:16])
    if os.path.isfile(os.path.join(folder, "model.sqlite")):
        return folder
    os.makedirs(home, exist_ok=True)
    new = tempfile.mkdtemp(prefix="new-", dir=home)
    try:
        import lzma
        import tarfile
        with lzma.open(os.path.join(NVX, ARCHIVES[0])) as src, open(os.path.join(new, "model-base.sqlite"), "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        with tarfile.open(os.path.join(NVX, ARCHIVES[1])) as tar:
            tar.extractall(new, filter="data")
        p = subprocess.run([sys.executable, "-B", os.path.join(NVX, "nvx_vbios.py"), "--inputs", new, "load", "--work", new],
                           capture_output=True, text=True, env=_env(), timeout=300)
        if p.returncode:
            raise RuntimeError("the model did not load: " + p.stderr[-600:])
        os.remove(os.path.join(new, "model-base.sqlite"))
        os.rename(new, folder)
    except OSError:
        if not os.path.isfile(os.path.join(folder, "model.sqlite")):   # another server was not faster: a real error
            raise
    finally:
        shutil.rmtree(new, ignore_errors=True)
    return folder


def _lookup(kind, command, folder, scope, limit, asked):
    out = _reply(kind, [command], env=_env(NVX_MODEL=folder), limit=limit)
    text = " ".join(out.get("errors", []))
    if out["state"] == "failed" and re.search(r"more than one item|no item for|no ROM byte|not a byte of the ROM", text):
        several = "more than one item" in text
        out = {"evidence_status": "partial", "asked": asked, "coverage": "several items have this text: ask again with one id",
               "candidates": [e.strip() for e in out["errors"] if e.startswith("  ")]} if several else {"evidence_status": "not_found", "asked": asked, "scope": scope}
    elif out["state"] == "failed" and any("no chain found" in x for x in out["output"]):
        out.update(evidence_status="not_found", scope=scope + "; chains do not go through items that more than 200 others use")
        out.pop("reason", None)
    return out


GRADES = ("Proven: T (followed through a recorded offline start), D (read from code), E (executed offline), O (observed), P (public source). "
          "Not proven: B (a public name, not checked against the driver), X (stock differs from the public source), I (inference), - (no meaning known). "
          "A missing link does not prove that there is none.")


def t_driver_model(item, view="show", to=None, depth=2, relations=None, chip=None, proven=False, limit=200):
    folder = model_folder()
    if (view == "path") != bool(to):
        raise ValueError("view=path needs `to`, the other views do not take it")
    if not 1 <= depth <= 6:
        raise ValueError("depth is 1 to 6")
    command = [sys.executable, "-B", os.path.join(NVX, "nvx_model.py"), view, _word("item", item)]
    if to:
        command.append(_word("to", to))
    if view in ("effects", "causes"):
        command += ["--depth", str(depth)]
    if relations:
        command += ["--rel", _word("relations", ",".join(relations))]
    if chip:
        command += ["--chip", _word("chip", chip)]
    if proven:
        command.append("--proven")
    return {**_lookup("driver_model", command, folder, "the model of stock 580.178.04, its firmware, registers, one GM107 VBIOS and nvdriver", _limit(limit),
                      [item, to] if to else item),
            "grades": GRADES}


def t_vbios_explain(what, limit=200):
    folder = model_folder()
    inputs = os.path.join(deps(), "vbios")
    command = [sys.executable, "-B", os.path.join(NVX, "nvx_vbios.py"), "--inputs", inputs if os.path.isdir(inputs) else folder,
               "explain", "--work", folder, _word("what", what)]
    return {**_lookup("vbios_explain", command, folder, "the map of one GM107 VBIOS (EVGA GTX 750 Ti 3842-3751) and one start of the driver", _limit(limit), what),
            "grades": GRADES, "limits": "One board, one start: code that runs later (a clock change, a fault) was not recorded."}


# ---------------------------------------------------------------- offline runs

def _limit(limit):
    if not 1 <= limit <= 500:
        raise ValueError("limit is 1 to 500")
    return limit


OFFLINE = "Stock code executed offline [E], never an observation of hardware. The first run on a chip builds its world and takes minutes."


def _registers(name, values):
    """{register: value} as REG=VALUE for nvx-exec, with its rule: the register is hexadecimal, so a value in a string needs 0x if it has more than
    one digit ("600" can mean 0x600 or 600). A JSON number is what it says."""
    for register, value in (values or {}).items():
        reg, text = str(register).strip().lower(), hex(value) if type(value) is int and value >= 0 else value.strip().lower() if isinstance(value, str) else ""
        if not re.fullmatch("(0x)?[0-9a-f]+", reg) or not re.fullmatch("0x[0-9a-f]+|0b[01]+|0o[0-7]+|[0-9a-f]+", text):
            raise ValueError('%s: write {"0xREGISTER": "0xVALUE"}, not %r: %r' % (name, register, value))
        if len(text) > 1 and text[:2] not in ("0x", "0b", "0o"):
            raise ValueError('%s %s: is the value hexadecimal? Write "0x%s"%s' % (name, register, text, ' or "%#x"' % int(text) if text.isdecimal() else ""))
        number = int(text, 16) if len(text) == 1 else int(text, 0)
        if number > 0xffffffff:
            raise ValueError("%s %s: %r has more than 32 bits" % (name, register, value))
        yield "%x=%#x" % (int(reg, 16), number)


def t_stock_run(function, args=(), chip="GM107", mode="run", before=(), change=None, stage=None, rom=None, assume=None, limit=200):
    if chip not in CHIPS:
        raise ValueError("chip: one of %s" % ", ".join(CHIPS))
    if rom and (chip == "GV100" or not os.path.isfile(rom)):
        raise ValueError("rom is for chips GM107 and GP10x" if chip == "GV100" else "rom: no such file")
    if chip in PASCAL and chip != "GP102" and not rom:
        raise ValueError("chip %s needs rom: the recording is of a Tesla P40 and holds no VBIOS" % chip)
    changed, assumed = list(_registers("change", change)), list(_registers("assume", assume))  # before a world is built
    if before and mode == "vector":
        raise ValueError("before is for mode run: a vector has no calls before the function")
    if chip in PASCAL and mode == "vector":
        raise ValueError("mode vector is for chips GM107 and GV100")
    lack = _missing(*(["gm107/vbios.rom"] if chip == "GM107" else ["v100"] if chip == "GV100" else ["p40/trace.txt.gz"]))
    if lack:
        if chip in PASCAL and lack["reason"].startswith("p40/"):
            lack["how"] = "put the public Tesla P40 recording at deps/p40/trace.txt.gz (nvx/README.md, Setup)"
        return lack
    busy = [j for j in jobs.listing() if j.startswith("stock_run-") and jobs.state(j)[0] == "running"]
    if busy:                                   # most of the time it builds the world: a second build of it helps nobody
        jobs.wait(busy[0], 30)
        if jobs.state(busy[0])[0] == "running":
            return {"evidence_status": "not_available", "reason": "job %s still runs; ask again when it ends" % busy[0], "job": busy[0]}
    command = [os.path.join(NVX, "nvx-v100" if chip == "GV100" else "nvx-exec"), mode, _word("function", function)]
    command += [_word("args", a) for a in args]
    if chip in PASCAL:
        command += ["--chip", chip]
    for x in before:
        command += ["--before", _word("before", x)]
    for pair in changed:
        command += ["--set" if mode == "vector" else "--perturb", pair]
    if change and mode == "run":
        command.append("--diff")
    if stage:
        command += ["--stage", stage]
    if rom:
        command += ["--rom", os.path.abspath(rom)]
    for pair in assumed:
        command += ["--assume", pair]
    out = _reply("stock_run", [command], limit=_limit(limit))
    if out["state"] == "failed" and any("is not a function of the stock object" in e for e in out["errors"]):
        out = {"evidence_status": "not_found", "scope": "the functions of the stock object 580.178.04", "errors": out["errors"]}
    return {**out, "limits": OFFLINE}


def t_pmu_handler(what, view="request", request=None, set_bytes=(), explore=False, limit=200):
    lack = _missing(*(["census"] if view == "facts" else []))
    if lack:
        if view == "facts" and lack["reason"].startswith("census "):
            lack["how"] = "research_job action=start kind=firmware_census (about 3 minutes, once)"
        return lack
    if view == "facts":
        if request or set_bytes or explore:
            raise ValueError("request, set_bytes and explore belong to view=request")
        command = [os.path.join(NVX, "nvx-pmufacts"), "facts", _word("what", what)]
    else:
        if not re.fullmatch(r"(0x)?[0-9a-fA-F]+/(0x)?[0-9a-fA-F]+", what):
            raise ValueError("what is UNIT/FUNCTION in hexadecimal, for example 0d/00")
        command = [os.path.join(NVX, "nvx-pmureq"), "layout", what]
        if request:
            command += ["--request", _word("request", request)]
        for x in set_bytes:
            command += ["--set", _word("set_bytes", x)]
        if explore:
            command.append("--explore")
    return {**_reply("pmu_handler", [command], limit=_limit(limit)),
            "limits": "The firmware's code in an interpreter [E]. DMA, locks and other tasks are models; 'not read' means not read in these runs."}


def _tree(tree):
    if not tree or not os.path.isabs(tree) or not os.path.isdir(os.path.join(tree, "src", "nvidia")):
        raise ValueError("tree is the absolute path of an nvdriver clone (with src/nvidia)")
    return tree


def _commands(kind, tree, chip, ref, harness, firmware):
    tool = lambda name: os.path.join(NVX, name)
    if kind == "compare_controls":
        chip = (chip or "GM107").lower()
        return [[tool("nvx-ctldiff"), "run", _word("chip", chip), "--tree", _tree(tree), "--out", "{job}/result"],
                [tool("nvx-ctldiff"), "report", "--out", "{job}/result"]]
    if kind == "replay_requests":
        return [[tool("nvx-replay"), "run", "--tree", _tree(tree), "--chip", _word("chip", chip or "GM107"), *(["--base", _word("ref", ref)] if ref else [])]]
    if kind == "compare_graphics":
        if not harness:
            raise ValueError("compare_graphics needs harness: gm107-golden, gm107-645 or gp106")
        return [[tool("nvx-grcmp"), _tree(tree), _word("ref", ref or "HEAD"), _word("harness", harness), *(["--fw", _word("firmware", firmware)] if firmware else [])]]
    if kind == "vbios_map":
        given = [os.path.join(deps(), "vbios", x) for x in ("gm107-vbios.rom", "model-base.sqlite", "names", "stock")]
        step = [tool("nvx-vbios"), "--inputs", "{job}/inputs"]
        return [["mkdir", "{job}/inputs"], ["ln", "-s", *given, "{job}/inputs/"], [*step, "record", "--out", "{job}/inputs/recording"],
                [*step, "follow", "--work", "{job}/result"], [*step, "map", "--work", "{job}/result"]]
    census = [os.path.join(deps(), "venv/bin/python3"), "-B", tool("nvx_fwcensus.py")]
    return [[*census, "build"], [*census, "list"]]


def t_research_job(action, job=None, kind=None, tree=None, chip=None, ref=None, harness=None, firmware=None, offset=0, limit=200):
    if action == "list":
        rows = [{"job": j, "state": _state(j)[0], "commands": [" ".join(os.path.basename(a) if a.startswith("/") else a for a in c) for c in jobs.info(j)["commands"]]}
                for j in jobs.listing()]
        return {"jobs": rows, "folder": jobs.HOME}
    if action == "start":
        if kind not in KINDS:
            raise ValueError("start needs kind: " + ", ".join(KINDS))
        commands = _commands(kind, tree, chip, ref, harness, firmware)
        lack = _missing(*(["nv-instructions.sqlite", "vbios"] if kind == "vbios_map" else []))
        if lack:
            return lack
        busy = [j for j in jobs.listing() if j.split("-")[0] in KINDS and jobs.state(j)[0] == "running"]
        if busy:
            return {"evidence_status": "not_available", "reason": "job %s still runs; one long job at a time" % busy[0], "job": busy[0]}
        new = jobs.start(kind, commands, env=_env(), cwd=NVX)
        jobs.wait(new, 2)                      # a wrong option shows at once
        return {**_view(new, 0, _limit(limit)), "job": new}
    if not job:
        raise ValueError("%s needs job" % action)
    if action == "stop":
        jobs.stop(job)
    if offset < 0:
        raise ValueError("offset is 0 or more")
    return {**_view(job, offset, _limit(limit)), "job": job, "folder": jobs.folder(job)}


TOOLS = {
    "driver_model": (t_driver_model,
        "What is known about a function, register, PMU command, RM control, object field or VBIOS field of stock 580.178.04: its links, each with "
        "grade and evidence. show: direct links. effects / causes: what it acts on, or what acts on it. path: the shortest chain to another "
        "item (minutes: a job id comes back). Ids: reg:0x002140, fn:stock:_nv028265rm. Needs no NVIDIA file.",
        {"item": S, "view": {"type": "string", "enum": ["show", "effects", "causes", "path"]}, "to": S, "depth": {"type": "integer"},
         "relations": {"type": "array", "items": S}, "chip": S, "proven": {"type": "boolean"}, "limit": {"type": "integer"}}, ["item"]),
    "vbios_explain": (t_vbios_explain,
        "What a byte of a GM107 VBIOS means and what stock does with it: the field, the functions that use it, and the object fields and "
        "registers that its value reaches, both ways. The map is of one image (EVGA GTX 750 Ti); for another one use vbios_locate. Needs no "
        "NVIDIA file.",
        {"what": S, "limit": {"type": "integer"}}, ["what"]),
    "stock_run": (t_stock_run,
        "Run one function or RM control (0x2080....) of stock 580.178.04 offline, in a world made from a recorded trace: its return value, "
        "BAR0 reads and writes in order, and the object fields it wrote. mode=vector: a register-value vector for a test. change: run without "
        "and with other register values and show the difference. rom: a VBIOS file of another GM107 card, on the registers of the recorded card; the "
        "reply is labelled MIXED. chip GP102, GP104, GP106: the public Tesla P40 recording with that rom (needed except for a P40); "
        "for another board than a P40 the chip and PCI ids are written in and the reply is labelled MIXED. chip GP107 (GTX 1050, 1050 Ti) DOES NOT WORK YET: no evidence. assume: values for registers that the trace does not have. stage=attach is fast but starts no object: "
        "give the initialisers in before (example in docs/mcp-tools.md), or leave stage out. change and assume "
        "are {\"0x2140\": \"0x1\"}. Needs nvx/setup.sh.",
        {"function": S, "args": {"type": "array", "items": S}, "chip": {"type": "string", "enum": list(CHIPS)},
         "mode": {"type": "string", "enum": ["run", "vector"]}, "before": {"type": "array", "items": S}, "change": {"type": "object"},
         "stage": {"type": "string", "enum": ["attach", "preinit", "init", "load"]}, "rom": S, "assume": {"type": "object"},
         "limit": {"type": "integer"}}, ["function"]),
    "pmu_handler": (t_pmu_handler,
        "What the PMU firmware does with a command. view=request: which request bytes the handler of UNIT/FUNCTION reads, compares and sends to "
        "DMA. view=facts: every path of one function of an image, checked against random runs. Needs nvx/setup.sh.",
        {"what": S, "view": {"type": "string", "enum": ["request", "facts"]}, "request": S, "set_bytes": {"type": "array", "items": S},
         "explore": {"type": "boolean"}, "limit": {"type": "integer"}}, ["what"]),
    "research_job": (t_research_job,
        "Start, read, stop or list long jobs. Kinds: compare_controls (RM control replies of an nvdriver tree against stock), replay_requests "
        "(the same for recorded requests of CUDA, Vulkan, OpenGL and nvidia-smi; with ref: what got worse), compare_graphics (register writes "
        "of the graphics setup), vbios_map (make the VBIOS map again, 30 minutes), firmware_census. A difference is a question, not a fault.",
        {"action": {"type": "string", "enum": ["start", "status", "stop", "list"]}, "job": S, "kind": {"type": "string", "enum": list(KINDS)},
         "tree": S, "chip": S, "ref": S, "harness": S, "firmware": S, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, ["action"]),
}
