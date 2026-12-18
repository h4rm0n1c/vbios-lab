#!/usr/bin/env python3
"""Fetch only nvgpu hw headers from a pinned OE4T/linux-nvgpu commit (GitHub GET API)."""
import concurrent.futures
import hashlib
import json
import pathlib
import sys
import urllib.request

REPO = "OE4T/linux-nvgpu"
PREFIX = "drivers/gpu/nvgpu/include/nvgpu/hw/"

def get(url):
    req = urllib.request.Request(url, headers={"Accept":"application/vnd.github+json", "User-Agent":"vbios-lab-nvgpu-hw-fetch"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return r.read()

def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: fetch_nvgpu_hw.py COMMIT REFERENCE_ROOT (e.g. .../nvdriver-re/reference)")
    commit, reference = sys.argv[1:]
    if len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit.lower()):
        raise SystemExit("COMMIT must be a full 40-digit SHA")
    tree = json.loads(get(f"https://api.github.com/repos/{REPO}/git/trees/{commit}?recursive=1"))
    if tree.get("truncated"):
        raise SystemExit("GitHub returned a truncated tree; refusing incomplete fetch")
    paths = sorted(x["path"] for x in tree["tree"] if x["path"].startswith(PREFIX) and "/hw_" in x["path"] and x["path"].endswith(".h"))
    if not paths:
        raise SystemExit("no nvgpu hw headers at pinned commit")
    dest = pathlib.Path(reference).expanduser() / "nvgpu-hw" / commit
    dest.mkdir(parents=True, exist_ok=True)
    def fetch(path):
        return path, get(f"https://raw.githubusercontent.com/{REPO}/{commit}/{path}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch, paths))
    sums=[]
    for path, data in results:
        rel=path[len(PREFIX):]
        target=dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        sums.append((hashlib.sha256(data).hexdigest(), rel))
    # Confirm the actual upstream license header from the fetched corpus.
    sample=(dest / "gk20a" / "hw_gr_gk20a.h").read_text(errors="replace")
    if "Permission is hereby granted" not in sample or "NVIDIA CORPORATION" not in sample[:1000]:
        raise SystemExit("license header check failed")
    (dest / "SHA256SUMS").write_text("".join(f"{digest}  {path}\n" for digest,path in sums), encoding="ascii")
    (dest / "SOURCE.json").write_text(json.dumps({"repository":f"https://github.com/{REPO}","commit":commit,
        "directory":PREFIX,"headers":len(paths),"license_header":"NVIDIA MIT-style permission notice verified in gk20a/hw_gr_gk20a.h"},indent=2)+"\n")
    print(json.dumps({"destination":str(dest),"headers":len(paths),"license_header":"verified","commit":commit}))

if __name__ == "__main__": main()
