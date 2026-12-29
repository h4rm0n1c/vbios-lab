"""Run a command of the research tools (nvx/) as a job: it answers at once when it is quick, else under a job id.

A job is a folder in ~/.cache/vbios-lab/jobs (VBIOSLAB_JOBS names another place): job.json (the commands), pid, out, err
and, at the end, rc. It runs in its own session, so it goes on when the server stops. This module started as a program
(`nvx_jobs.py FOLDER`) runs the commands of a folder one after the other and stops at the first that fails.
"""
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time

HOME = os.environ.get("VBIOSLAB_JOBS") or os.path.expanduser("~/.cache/vbios-lab/jobs")
ID = re.compile(r"[a-z_]+-\d{8}-\d{6}-[0-9a-f]{4}")
KEEP_DAYS, LIMIT_SECONDS = 14, 6 * 3600


def folder(job):
    if not ID.fullmatch(str(job)):
        raise ValueError("not a job id: %r (research_job action=list shows them)" % (job,))
    path = os.path.join(HOME, job)
    if not os.path.isfile(os.path.join(path, "job.json")):
        raise ValueError("no job %s in %s" % (job, HOME))
    return path


def _text(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return default


def _started(pid):
    """The start time of a process, so that a process id that the system gave to another program is not taken for ours."""
    stat = _text("/proc/%s/stat" % pid)
    fields = stat.rpartition(")")[2].split()
    return fields[19] if len(fields) > 19 and fields[0] != "Z" else None


def state(job):
    """running, done, failed, or lost (it ended without an exit status: stopped, or the machine restarted)."""
    path = folder(job)
    rc = _text(os.path.join(path, "rc")).strip()
    if rc:
        return ("done" if rc == "0" else "failed"), int(rc)
    pid, _, began = _text(os.path.join(path, "pid")).strip().partition(" ")
    return ("running", None) if pid and _started(pid) == began else ("lost", None)


def start(kind, commands, env=None, cwd=None):
    """The id of a new job. `{job}` in a command is the folder of the job."""
    os.makedirs(HOME, exist_ok=True)
    clean()
    job = "%s-%s-%s" % (kind, time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2))
    path = os.path.join(HOME, job)
    os.mkdir(path, 0o700)
    commands = [[str(a).replace("{job}", path) for a in c] for c in commands]
    with open(os.path.join(path, "job.json"), "w", encoding="utf-8") as f:
        json.dump({"kind": kind, "commands": commands, "cwd": cwd, "began": time.time()}, f)
    with open(os.path.join(path, "out"), "wb") as out, open(os.path.join(path, "err"), "wb") as err:
        p = subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), path], stdin=subprocess.DEVNULL, stdout=out,
                             stderr=err, env=env, start_new_session=True)
    with open(os.path.join(path, "pid"), "w", encoding="ascii") as f:
        f.write("%d %s" % (p.pid, _started(p.pid) or ""))
    _children[job] = p
    return job


_children = {}


def wait(job, seconds):
    end = time.monotonic() + seconds
    while True:
        if job in _children:
            _children[job].poll()          # takes the exit status, so that no dead process stays behind
        now, rc = state(job)
        if now != "running" or time.monotonic() >= end:
            return now, rc
        time.sleep(0.05)


def stop(job):
    now, _rc = state(job)
    if now == "running":
        pid = int(_text(os.path.join(folder(job), "pid")).split()[0])
        os.killpg(pid, signal.SIGTERM)
        if wait(job, 5)[0] == "running":
            os.killpg(pid, signal.SIGKILL)
            wait(job, 5)
    return state(job)


def output(job, offset=0, limit=200):
    """A page of the lines that the job printed. While it runs, `lines` grows."""
    path = folder(job)
    lines = _text(os.path.join(path, "out")).splitlines()
    page = [ln if len(ln) <= 2000 else ln[:2000] + " ... (%d more characters)" % (len(ln) - 2000) for ln in lines[offset:offset + limit]]
    after = offset + len(page)
    return {"lines": len(lines), "offset": offset, "output": page, "next_offset": after if after < len(lines) else None}


def errors(job, most=12):
    return _text(os.path.join(folder(job), "err")).splitlines()[-most:]


def info(job):
    with open(os.path.join(folder(job), "job.json"), encoding="utf-8") as f:
        return json.load(f)


def listing():
    found = sorted((j for j in os.listdir(HOME) if ID.fullmatch(j)), key=lambda j: j.split("-", 1)[1], reverse=True) if os.path.isdir(HOME) else []
    return [j for j in found if os.path.isfile(os.path.join(HOME, j, "job.json"))]


def remove(job):
    path = folder(job)
    child = _children.pop(job, None)
    if child:
        child.wait(5)                      # its exit status is written just before it ends
    shutil.rmtree(path)


def clean():
    """Remove jobs that ended more than KEEP_DAYS ago."""
    for job in listing():
        if state(job)[0] != "running" and time.time() - info(job)["began"] > KEEP_DAYS * 86400:
            remove(job)


def main(path):
    with open(os.path.join(path, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    rc, end = 0, time.monotonic() + LIMIT_SECONDS
    for command in job["commands"]:
        try:
            rc = subprocess.run(command, cwd=job["cwd"], timeout=max(1, end - time.monotonic())).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(exc, file=sys.stderr)
            rc = 124
        if rc:
            break
    with open(os.path.join(path, "rc.new"), "w", encoding="ascii") as f:
        f.write(str(rc))
    os.replace(os.path.join(path, "rc.new"), os.path.join(path, "rc"))


if __name__ == "__main__":
    main(sys.argv[1])
