"""Search accumulated nvdriver, research, vbios-lab, and cached GitHub evidence.

GitHub lookup is deliberately offline. Run ``python3 -m vbioslab evidence-refresh``
to refresh a local cache first.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import gzip
import marshal
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = os.path.expanduser("~")
CONFIG_FILE = os.environ.get("VBIOSLAB_CONFIG", os.path.join(HOME, ".config/vbios-lab/config.json"))
CACHE_DIR = Path(os.environ.get("VBIOSLAB_GITHUB_CACHE", os.path.join(HOME, ".cache/vbios-lab/github"))).expanduser()
LOCAL_ROOT = Path(__file__).resolve().parent.parent
_TEXT_EXTS = {".md", ".tsv", ".json"}
_EVIDENCE = re.compile(r"\[([DOIAET])\]")
_SYMBOL = re.compile(r"_nv\d{6}rm", re.I)
_HEX = re.compile(r"(?<![\w])0x[0-9a-f_]+(?![\w])", re.I)
_SYMBOL_MAP = None
_INDEX_CACHE = None
_GH_DATA = None
_CONTEXT_CACHE = None


def _config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, TypeError):
        return {}


CFG = _config()


def _path(env, key, default=None):
    value = os.environ.get(env) or CFG.get(key) or default
    return os.path.expanduser(value) if value else None


def _nvdriver():
    return _path("VBIOSLAB_NVDRIVER", "nvdriver")


def _revision():
    return os.environ.get("VBIOSLAB_NVDRIVER_REV") or CFG.get("nvdriver_rev") or "origin/master"


def _research_dirs():
    dirs = CFG.get("research_dirs", [])
    if isinstance(dirs, str):
        dirs = [dirs]
    return [os.path.expanduser(x) for x in dirs if isinstance(x, str)]


def _terms(query):
    q = str(query).strip()
    hexes = set()
    for match in _HEX.finditer(q):
        try:
            hexes.add(int(match.group()[2:].replace("_", ""), 16))
        except ValueError:
            pass
    # Hex-like tokens without 0x are still useful for explicit PR numbers and RM suffixes.
    symbols = {m.group(0).lower() for m in _SYMBOL.finditer(q)}
    digits = re.fullmatch(r"\s*(?:#\s*)?(\d{6})\s*", q)
    if digits:
        symbols.add("_nv" + digits.group(1) + "rm")
    issue = re.fullmatch(r"\s*#\s*(\d+)\s*", q)
    issue_no = int(issue.group(1)) if issue else None
    query_symbols, query_hexes = set(symbols), set(hexes)
    composite = bool(query_symbols and query_hexes)
    symbol_map = _symbol_map()
    for value in tuple(hexes):
        name = symbol_map.get("address_to_name", {}).get(value)
        if name:
            symbols.add(name.lower())
    for name in tuple(symbols):
        value = symbol_map.get("name_to_address", {}).get(name)
        if value is not None:
            hexes.add(value)
    bare_addr = re.fullmatch(r"\s*(?:0x)?([0-9a-fA-F]{8})\s*", q)
    if bare_addr:
        value = int(bare_addr.group(1), 16)
        hexes.add(value)
        name = symbol_map.get("address_to_name", {}).get(value)
        if name:
            symbols.add(name.lower())
    # Ghidra addresses are usually written as hex; retain a canonical text form too.
    literal = q.strip() if not symbols and not hexes and issue_no is None else ""
    return {"query": q, "hexes": hexes, "symbols": symbols, "issue": issue_no, "literal": literal,
            "symbol_map": symbol_map.get("status", "unavailable"), "composite": composite,
            "query_symbols": query_symbols, "query_hexes": query_hexes}


def _stock_symbol_map_path(object_hash):
    root = Path(os.environ.get("VBIOSLAB_SYMBOL_CACHE", os.path.join(HOME, ".cache/vbios-lab/stock-symbols"))).expanduser()
    return root / (object_hash + ".json")


def _build_symbol_map(symbols):
    """Build Ghidra address aliases from ELF `.text` offsets, calibrated against two known pairs."""
    values = {s["name"]: s["st_value"] for s in symbols
              if s.get("name") and s.get("section") == ".text" and _SYMBOL.fullmatch(s["name"])}
    anchors = (("_nv037435rm", 0x063d08f0), ("_nv060038rm", 0x063cc480))
    bases = [address - values[name] for name, address in anchors if name in values]
    if len(bases) != 2 or bases[0] != bases[1]:
        return {"status": "calibration failed"}
    base = bases[0]
    name_to_address = {name.lower(): base + value for name, value in values.items()}
    return {"status": "available", "image_base": base,
            "address_to_name": {address: name for name, address in name_to_address.items()},
            "name_to_address": name_to_address}


def _symbol_map():
    """Load/cache optional stock ELF aliases. Lack of an object or cache permissions is non-fatal."""
    global _SYMBOL_MAP
    if _SYMBOL_MAP is not None:
        return _SYMBOL_MAP
    obj = _path("VBIOSLAB_STOCK_OBJECT", "stock_object")
    nvdriver = _nvdriver()
    if not obj or not os.path.isfile(obj):
        _SYMBOL_MAP = {"status": "stock_object not configured"}
        return _SYMBOL_MAP
    try:
        import hashlib
        digest = hashlib.sha256(Path(obj).read_bytes()).hexdigest()
        cache_path = _stock_symbol_map_path(digest)
        if cache_path.is_file():
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("object_sha256") == digest and cached.get("status") == "available":
                _SYMBOL_MAP = {"status": "available", "image_base": cached["image_base"],
                               "address_to_name": {int(k): v for k, v in cached["address_to_name"].items()},
                               "name_to_address": cached["name_to_address"]}
                return _SYMBOL_MAP
        parser_path = os.path.join(nvdriver or "", "tools", "_pf_hal_channel_elf.py")
        if not os.path.isfile(parser_path):
            _SYMBOL_MAP = {"status": "ELF parser not configured"}
            return _SYMBOL_MAP
        sys.path.insert(0, os.path.dirname(parser_path))
        from _pf_hal_channel_elf import parse_elf64_rm_object
        parsed = parse_elf64_rm_object(Path(obj), verify_digest=False)
        text_idx = parsed["sections"][".text"][0]
        rows = [{"name": s["name"], "st_value": s["st_value"],
                 "section": ".text" if s["st_shndx"] == text_idx else None} for s in parsed["symbols"]]
        result = _build_symbol_map(rows)
        if result.get("status") == "available":
            payload = {"object_sha256": digest, "status": "available", "image_base": result["image_base"],
                       "address_to_name": {str(k): v for k, v in result["address_to_name"].items()},
                       "name_to_address": result["name_to_address"]}
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
                tmp.replace(cache_path)
            except OSError:
                pass
        _SYMBOL_MAP = result
    except Exception as exc:
        _SYMBOL_MAP = {"status": f"symbol map unavailable: {exc}"}
    return _SYMBOL_MAP


def _hex_pattern(value):
    digits = "_?".join(format(value, "x"))
    return re.compile(r"(?i)(?<![\w])0x[0_]*" + digits + r"(?![\w])")


def _line_matches(line, terms, aliases=()):
    folded = line.casefold()
    if terms.get("composite"):
        symbol_found = any(re.search(r"(?i)(?<![\w])" + re.escape(s) + r"(?![\w])", line)
                           for s in terms["query_symbols"])
        hex_found = any(_hex_pattern(value).search(line) for value in terms["query_hexes"])
        return 0 if symbol_found and hex_found else None
    candidates = [(s, 0) for s in terms["symbols"]]
    candidates.extend((a.casefold(), 0) for a in aliases if a)
    for term, rank in candidates:
        if re.search(r"(?i)(?<![\w])" + re.escape(term) + r"(?![\w])", line):
            return rank
    for value in terms["hexes"]:
        if _hex_pattern(value).search(line):
            return 1
    # Explicit issue query must match the number as a distinct identifier, not arbitrary prose.
    if terms["issue"] is not None and re.search(r"(?i)(?<![\w])(?:#\s*|(?:issues?|prs?|pull requests?)\s*#?\s*)" +
                                                str(terms["issue"]) + r"(?!\d)", line):
        return 2
    if terms["issue"] is None and terms["literal"] and len(terms["literal"]) >= 3 and terms["literal"].casefold() in folded:
        return 2
    return None


def _evidence_sentence(line, terms=None):
    text = " ".join(line.strip().split())
    tag = _EVIDENCE.search(text)
    # Keep the source's complete line/statement; docs and research notes often use markdown tables.
    if len(text) > 500:
        positions = []
        if terms:
            for symbol in terms.get("symbols", ()):
                m = re.search(re.escape(symbol), text, re.I)
                if m: positions.append(m.start())
            for value in terms.get("hexes", ()):
                m = _hex_pattern(value).search(text)
                if m: positions.append(m.start())
            if terms.get("issue") is not None:
                m = re.search(r"#?" + str(terms["issue"]), text)
                if m: positions.append(m.start())
            if terms.get("literal"):
                m = re.search(re.escape(terms["literal"]), text, re.I)
                if m: positions.append(m.start())
        start = max(0, (min(positions) if positions else 0) - 180)
        text = ("…" if start else "") + text[start:start + 500]
        if start + 500 < len(line): text += "…"
    tag = _EVIDENCE.search(text) or tag
    return text[:500], tag.group(1) if tag else None


def _walk_files(root, patterns=None):
    root = Path(root)
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in _TEXT_EXTS:
            rel = path.relative_to(root).as_posix()
            if not patterns or any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in patterns):
                yield path, rel


def _github_cache_path(repo):
    safe = repo.replace("/", "__")
    return CACHE_DIR / (safe + ".json")


def _index_cache_root():
    return Path(os.environ.get("VBIOSLAB_EVIDENCE_INDEX_CACHE", os.path.join(HOME, ".cache/vbios-lab/evidence-index"))).expanduser()


def _source_manifest():
    files = {}
    research = _research_dirs()
    for root in research:
        for path, _rel in (_walk_files(root) or []):
            try:
                st = path.stat()
                files[str(path)] = [st.st_mtime_ns, st.st_size, "research"]
            except OSError:
                pass
    own = [(LOCAL_ROOT / "vbioslab" / "evidence.py", "vbios-lab"),
           (LOCAL_ROOT / "vbioslab" / "objvbios_map.json", "vbios-lab")]
    own.extend((p, "vbios-lab") for p, _ in (_walk_files(LOCAL_ROOT / "docs") or []))
    for path, _kind in own:
        try:
            st = path.stat()
            files[str(path)] = [st.st_mtime_ns, st.st_size, "vbios-lab"]
        except OSError:
            pass
    return files


def _commit(repo, revision):
    if not repo:
        return None
    p = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", revision + "^{commit}"],
                       text=True, capture_output=True, timeout=30)
    return p.stdout.strip() if p.returncode == 0 else None


def _cache_metadata():
    repo = _nvdriver()
    revision = _revision()
    gh_repo = os.environ.get("VBIOSLAB_GITHUB_REPO") or CFG.get("github_repo")
    gh_path = _github_cache_path(gh_repo) if gh_repo else None
    gh_updated = None
    if gh_path and gh_path.is_file():
        try:
            with gh_path.open("r", encoding="utf-8") as f:
                header = f.read(4096)
            m = re.search(r'"updated_at"\s*:\s*"([^"]+)"', header)
            gh_updated = m.group(1) if m else json.loads(gh_path.read_text(encoding="utf-8")).get("updated_at")
        except (OSError, ValueError):
            pass
    return {"schema": 6, "nvdriver_path": repo, "nvdriver_rev": revision, "nvdriver_commit": _commit(repo, revision),
            "files": _source_manifest(), "github_repo": gh_repo, "github_updated_at": gh_updated}


def _tokens(line, include_words=True):
    """Canonical search tokens from one line: words, RM names, hex/offset values, and issue refs."""
    out = set()
    for m in _SYMBOL.finditer(line):
        sym = m.group().lower()
        out.add(sym)
        out.add(sym[3:9])
    for m in _HEX.finditer(line):
        raw = m.group().replace("_", "")
        try:
            value = int(raw[2:], 16)
        except ValueError:
            continue
        canonical = f"0x{value:x}"
        out.add(canonical)
        if m.start() > 0 and line[m.start() - 1] == "+":
            out.add("+" + canonical)
    for m in re.finditer(r"(?i)(?<![\w])#\s*(\d+)|(?<![\w])(?:issues?|prs?|pull requests?)\s*#?\s*(\d+)", line):
        out.add("#" + (m.group(1) or m.group(2)))
    for m in re.finditer(r"(?i)\bBIT\s+[\"'`]?([A-Z])\b", line):
        out.add("bit:" + m.group(1).casefold())
    # Index prose names compactly: headings/tables/lists get their words; elsewhere keep
    # capitalized multi-word phrases (common table names) while technical identifiers stay exact.
    structural = bool(re.match(r"^\s*(?:#{1,6}\s+|\||[-*]\s+)", line))
    if include_words == "all":
        out.update(w.casefold() for w in re.findall(r"(?u)\b[\w-]{3,}\b", line))
    elif include_words and structural:
        out.update(w.casefold() for w in re.findall(r"(?u)\b[\w-]{3,}\b", line))
    elif include_words:
        out.update(" ".join(m.group(0).casefold().split()) for m in
                   re.finditer(r"\b[A-Z][A-Za-z0-9_-]{2,}\s+[A-Z][A-Za-z0-9_-]{2,}\b", line))
    return out


def _insert_line(index, ref, line, include_words=True):
    for token in _tokens(line, include_words):
        index.setdefault(token, []).append(ref)


def _build_index(metadata):
    """Build a token->source-line map from the current nvdriver commit and local sources."""
    index = {}
    repo, commit = metadata.get("nvdriver_path"), metadata.get("nvdriver_commit")
    if repo and commit:
        pattern = r"(?i:_nv\d{6}rm|0x[0-9a-f_]+)|#\d+|^\s*#{1,6}\s|^\s*\|"
        paths = ["src", "kernel-open", "tools", "tests", "docs", "reports", "HANDOFF.md"]
        p = subprocess.run(["git", "-C", repo, "grep", "-n", "-I", "-P", "-e", pattern, commit, "--", *paths],
                           text=True, capture_output=True, timeout=900)
        if p.returncode not in (0, 1):
            raise RuntimeError(p.stderr.strip() or f"git grep exited {p.returncode}")
        prefix = commit + ":"
        for raw in p.stdout.splitlines():
            if not raw.startswith(prefix):
                continue
            path, sep, tail = raw[len(prefix):].partition(":")
            no, sep2, line = tail.partition(":")
            if sep and sep2:
                _insert_line(index, {"kind": "nvdriver", "path": path, "line": int(no)}, line,
                             include_words=not path.endswith(".json"))
    for path_s, (_mtime, _size, kind) in metadata["files"].items():
        path = Path(path_s)
        try:
            with path.open(encoding="utf-8", errors="replace") as stream:
                for no, line in enumerate(stream, 1):
                    _insert_line(index, {"kind": kind, "path": path_s, "line": no}, line.rstrip("\n"),
                                 include_words="all" if path.name == "evidence.py" else path.suffix.lower() != ".json")
        except OSError:
            continue
    repo = metadata.get("github_repo")
    if repo:
        path = _github_cache_path(repo)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if data:
            global _GH_DATA
            _GH_DATA = (str(path), data.get("updated_at"), data)
            for item in data.get("items", []):
                number = int(item["number"])
                synthetic = {"kind": "github", "number": number, "field": "issue_number", "line": 0,
                             "url": item.get("html_url"), "author": item.get("author"), "date": item.get("updated_at")}
                index.setdefault("#" + str(number), []).append(synthetic)
                for field in ("title", "body"):
                    for no, line in enumerate((item.get(field) or "").splitlines(), 1):
                        _insert_line(index, {"kind": "github", "number": number, "field": field, "line": no,
                                             "url": item.get("html_url"), "author": item.get("author"),
                                             "date": item.get("updated_at")}, line)
                for comment in item.get("comments", []):
                    for no, line in enumerate((comment.get("body") or "").splitlines(), 1):
                        _insert_line(index, {"kind": "github", "number": number, "comment_id": comment.get("id"),
                                             "field": "comment", "line": no, "url": comment.get("html_url"),
                                             "author": comment.get("author"), "date": comment.get("created_at")}, line)
    for token, refs in index.items():
        seen, unique = set(), []
        for ref in refs:
            key = (ref["kind"], ref.get("path"), ref.get("number"), ref.get("comment_id"), ref.get("field"), ref["line"])
            if key not in seen:
                seen.add(key)
                unique.append(ref)
        index[token] = unique
    return index


def _ref_key(ref):
    return (ref["kind"], ref.get("path"), ref.get("number"), ref.get("comment_id"), ref.get("field"), ref["line"])


def _compact_index(index):
    refs, ids, tokens, paths = [], {}, {}, []
    path_ids = {}
    kinds = {"nvdriver": 0, "research": 1, "vbios-lab": 2, "github": 3}
    fields = {"title": 1, "body": 2, "comment": 3, "issue_number": 4}
    def pack(ref):
        path = ref.get("path")
        if path is not None and path not in path_ids:
            path_ids[path] = len(paths)
            paths.append(path)
        return (kinds[ref["kind"]], path_ids.get(path, -1), ref.get("number", -1) or -1,
                ref.get("comment_id", -1) or -1, fields.get(ref.get("field"), 0), ref["line"])
    for token, rows in index.items():
        bucket, seen = [], set()
        for ref in rows:
            key = _ref_key(ref)
            if key not in ids:
                ids[key] = len(refs)
                refs.append(pack(ref))
            rid = ids[key]
            if rid not in seen:
                seen.add(rid)
                bucket.append(rid)
        tokens[token] = bucket
    return {"refs": refs, "paths": paths, "tokens": tokens}


def _expand_ref(row, paths):
    kinds = ("nvdriver", "research", "vbios-lab", "github")
    fields = (None, "title", "body", "comment", "issue_number")
    kind, path_id, number, comment_id, field, line = row
    ref = {"kind": kinds[kind], "line": line}
    if path_id >= 0: ref["path"] = paths[path_id]
    if number >= 0: ref["number"] = number
    if comment_id >= 0: ref["comment_id"] = comment_id
    if field: ref["field"] = fields[field]
    return ref


def _load_index(rebuild=False):
    """Load an index; stale indexes remain useful until explicitly rebuilt."""
    global _INDEX_CACHE
    metadata = _cache_metadata()
    if not rebuild and _INDEX_CACHE and _INDEX_CACHE[0] == metadata:
        return _INDEX_CACHE[1], True, 0.0, metadata
    key = hashlib.sha256(json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    path = _index_cache_root() / (key + ".marshal.gz")
    if not rebuild and path.is_file():
        try:
            payload = marshal.loads(gzip.decompress(path.read_bytes()))
            if payload.get("metadata") == metadata:
                compact = {"refs": payload["refs"], "paths": payload["paths"], "tokens": payload["tokens"]}
                _INDEX_CACHE = (metadata, compact)
                return compact, True, 0.0, metadata
        except (OSError, ValueError, EOFError):
            pass
    stale_warning = None
    if not rebuild:
        try:
            candidates = []
            for old_path in _index_cache_root().glob("*.marshal.gz"):
                try:
                    old = marshal.loads(gzip.decompress(old_path.read_bytes()))
                except (OSError, ValueError, EOFError):
                    continue
                old_meta = old.get("metadata", {})
                if (old_meta.get("schema") == metadata.get("schema") and
                    old_meta.get("nvdriver_commit") == metadata.get("nvdriver_commit") and
                    old_meta.get("github_repo") == metadata.get("github_repo")):
                    candidates.append(old)
            if candidates:
                old = max(candidates, key=lambda x: x.get("built_at", ""))
                compact = {"refs": old["refs"], "paths": old["paths"], "tokens": old["tokens"]}
                _INDEX_CACHE = (old["metadata"], compact)
                changed = sum(1 for k in set(old["metadata"].get("files", {})) | set(metadata.get("files", {}))
                              if old["metadata"].get("files", {}).get(k) != metadata.get("files", {}).get(k))
                stale_warning = f"index built at {old.get('built_at', 'an unknown time')} is older than {changed} changed source files; run `python3 -m vbioslab evidence-rebuild` (or wait for the daily rebuild)"
                return compact, True, 0.0, metadata, [stale_warning]
        except OSError:
            pass
    start = time.monotonic()
    compact = _compact_index(_build_index(metadata))
    build_seconds = time.monotonic() - start
    _INDEX_CACHE = (metadata, compact)
    saved = True
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wb", compresslevel=1) as stream:
            marshal.dump({"metadata": metadata, "built_at": _dt.datetime.now(_dt.timezone.utc).isoformat(), **compact}, stream)
        tmp.replace(path)
    except OSError:
        saved = False
    warnings = [] if saved else ["evidence index cache directory is not writable; rebuilt in memory only"]
    return compact, False, build_seconds, metadata, warnings


def _query_token_sets(terms):
    tokens = {s.lower() for s in terms["symbols"]} | {f"0x{x:x}" for x in terms["hexes"]}
    if terms["issue"] is not None: tokens.add("#" + str(terms["issue"]))
    for m in re.finditer(r"(?i)\+\s*0x([0-9a-f_]+)", terms["query"]):
        tokens.add("+0x" + format(int(m.group(1).replace("_", ""), 16), "x"))
    bit_token = re.search(r"(?i)\bBIT\s+[\"'`]?([A-Z])\b", terms["query"])
    if bit_token: tokens.add("bit:" + bit_token.group(1).casefold())
    if terms.get("literal"):
        words = re.findall(r"(?u)\b[\w-]{3,}\b", terms["literal"])
        tokens.update(w.casefold() for w in words)
        tokens.update(" ".join(words[i:i + 2]).casefold() for i in range(len(words) - 1))
    required = ({s.lower() for s in terms["query_symbols"]} |
                {f"0x{x:x}" for x in terms["query_hexes"]}) if terms.get("composite") else set()
    return tokens, required


def _select_refs(index, terms):
    tokens, required = _query_token_sets(terms)
    token_index, ref_pool, paths = index["tokens"], index["refs"], index["paths"]
    if required:
        sets = [set(token_index.get(t, [])) for t in required]
        if any(not s for s in sets): return []
        ids = sets[0]
        for others in sets[1:]: ids.intersection_update(others)
        return [(_expand_ref(ref_pool[i], paths), 0) for i in ids]
    refs, symbols, hexes = {}, set(terms["symbols"]), {f"0x{x:x}" for x in terms["hexes"]}
    for token in tokens:
        for rid in token_index.get(token, []):
            ref = _expand_ref(ref_pool[rid], paths)
            key = _ref_key(ref)
            rank = 0 if token in symbols else 1 if token in hexes else 2
            if key not in refs or rank < refs[key][1]: refs[key] = (ref, rank)
    return list(refs.values())


def _read_index_context(refs, metadata):
    """Re-read only candidate source lines, fetching each matching nvdriver blob once."""
    global _CONTEXT_CACHE
    if not _CONTEXT_CACHE or _CONTEXT_CACHE[0] != metadata:
        _CONTEXT_CACHE = (metadata, {})
    cached_lines = _CONTEXT_CACHE[1]
    lines, by_nvpath = {}, set()
    local_paths = {}
    for ref in refs:
        if ref["kind"] == "nvdriver":
            by_nvpath.add(ref["path"])
        elif ref["kind"] in ("research", "vbios-lab"):
            local_paths.setdefault((ref["kind"], ref["path"]), set()).add(ref["line"])
    for (kind, path), numbers in local_paths.items():
        missing = {n for n in numbers if (kind, path, n) not in cached_lines}
        if not missing:
            for n in numbers:
                lines[(kind, path, n)] = cached_lines[(kind, path, n)]
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for no, line in enumerate(f, 1):
                    if no in missing:
                        cached_lines[(kind, path, no)] = line.rstrip("\n")
                        if len(missing) == 1:
                            break
        except OSError:
            continue
        for n in numbers:
            if (kind, path, n) in cached_lines:
                lines[(kind, path, n)] = cached_lines[(kind, path, n)]
    if by_nvpath and metadata.get("nvdriver_commit"):
        missing_paths = {p for p in by_nvpath if any(("nvdriver", p, r["line"]) not in cached_lines
                                                     for r in refs if r["kind"] == "nvdriver" and r["path"] == p)}
        for path in missing_paths:
            p = subprocess.run(["git", "-C", metadata["nvdriver_path"], "show", f"{metadata['nvdriver_commit']}:{path}"],
                               text=True, capture_output=True, timeout=60)
            if p.returncode:
                continue
            file_lines = p.stdout.splitlines()
            for ref in refs:
                if ref["kind"] == "nvdriver" and ref["path"] == path and ref["line"] <= len(file_lines):
                    cached_lines[("nvdriver", path, ref["line"])] = file_lines[ref["line"] - 1]
        for ref in refs:
            if ref["kind"] != "nvdriver":
                continue  # GitHub refs have no path; they are resolved below
            key = ("nvdriver", ref["path"], ref["line"])
            if key in cached_lines:
                lines[key] = cached_lines[key]
    global _GH_DATA
    gh_repo = metadata.get("github_repo")
    if gh_repo:
        path = _github_cache_path(gh_repo)
        stamp = metadata.get("github_updated_at")
        if not _GH_DATA or _GH_DATA[0] != str(path) or _GH_DATA[1] != stamp:
            try:
                _GH_DATA = (str(path), stamp, json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                _GH_DATA = None
    gh_items = {int(i["number"]): i for i in (_GH_DATA[2].get("items", []) if _GH_DATA else [])}
    for ref in refs:
        if ref["kind"] != "github":
            continue
        item = gh_items.get(ref["number"], {})
        if ref.get("field") == "issue_number":
            key = ("github", ref["number"], None, "issue_number", 0)
            cached_lines[key] = f"#{ref['number']} {item.get('title','')}"
            lines[key] = cached_lines[key]
            ref["url"] = item.get("html_url")
            ref["author"] = item.get("author")
            ref["date"] = item.get("updated_at")
            continue
        if ref.get("field") == "comment":
            comment = next((c for c in item.get("comments", []) if c.get("id") == ref.get("comment_id")), {})
            body = comment.get("body", "")
            ref.update({"url": comment.get("html_url"), "author": comment.get("author"), "date": comment.get("created_at")})
        else:
            body = item.get(ref.get("field"), "") or ""
            ref.update({"url": item.get("html_url"), "author": item.get("author"), "date": item.get("updated_at")})
        body_lines = body.splitlines()
        if 1 <= ref["line"] <= len(body_lines):
            key = ("github", ref["number"], ref.get("comment_id"), ref["field"], ref["line"])
            cached_lines[key] = body_lines[ref["line"] - 1]
            lines[key] = cached_lines[key]
    return lines


MAX_LIMIT = 200


def lookup(query, limit=20, rebuild=False, offset=0):
    """Indexed mentions of query, grouped by source and ranked by exact symbol: `limit` hits per source starting at
    `offset` (limit is held to 1..MAX_LIMIT; the applied value, the request and each source's next_offset are in
    the reply, so every hit can be paged)."""
    started = time.monotonic()
    terms = _terms(query)
    cap = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    loaded = _load_index(rebuild=rebuild)
    index, cache_hit, build_seconds, metadata = loaded[:4]
    warnings = loaded[4] if len(loaded) > 4 else []
    all_refs = _select_refs(index, terms)
    counts = {kind: sum(1 for ref, _rank in all_refs if ref["kind"] == kind)
              for kind in ("nvdriver", "research", "vbios-lab", "github")}
    selected = []
    for kind in counts:
        rows = [(ref, rank) for ref, rank in all_refs if ref["kind"] == kind]
        rows.sort(key=lambda row: (row[1], row[0].get("path", ""), row[0].get("number", 0), row[0].get("line", 0)))
        selected.extend(rows[offset:offset + cap])
    context = _read_index_context([ref for ref, _rank in selected], metadata)
    groups = {kind: {"count": counts[kind], "hits": [], "truncated": counts[kind] > offset + cap, "offset": offset,
                     "next_offset": offset + cap if counts[kind] > offset + cap else None}
              for kind in counts}
    repo = _nvdriver()
    if not repo:
        groups["nvdriver"].update({"configured": False, "error": "nvdriver not configured"})
    else:
        groups["nvdriver"].update({"configured": True, "revision": _revision()})
    dirs = _research_dirs()
    groups["research"]["configured"] = bool(dirs)
    if not dirs:
        groups["research"]["error"] = "research_dirs not configured"
    gh_repo = os.environ.get("VBIOSLAB_GITHUB_REPO") or CFG.get("github_repo")
    gh_cache = _github_cache_path(gh_repo) if gh_repo else None
    groups["github"]["configured"] = bool(gh_repo)
    if not gh_repo:
        groups["github"]["error"] = "github_repo not configured"
    elif not gh_cache.is_file():
        groups["github"]["error"] = f"GitHub cache missing: {gh_cache}"
    else:
        stamp = metadata.get("github_updated_at")
        age_hours = None
        stale = None
        if stamp:
            try:
                updated = _dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=_dt.timezone.utc)
                age_hours = round(( _dt.datetime.now(_dt.timezone.utc) - updated).total_seconds() / 3600, 1)
                stale = age_hours > 24 * 7
            except ValueError:
                pass
        groups["github"].update({"repo": gh_repo, "updated_at": stamp, "age_hours": age_hours, "stale": stale})
        if stale:
            warnings.append(f"GitHub evidence cache is {age_hours} hours old; refresh with evidence_refresh")
    for ref, rank in selected:
        kind = ref["kind"]
        if kind == "github":
            key = ("github", ref["number"], ref.get("comment_id"), ref.get("field"), ref["line"])
            if ref.get("field") == "issue_number": key = ("github", ref["number"], None, "issue_number", 0)
            location = (f"#{ref['number']}/comment/{ref.get('comment_id')} {ref.get('url','')}"
                        if ref.get("field") == "comment" else f"#{ref['number']} {ref.get('url','')}")
            extra = {k: ref.get(k) for k in ("number", "comment_id", "url", "author", "date") if ref.get(k) is not None}
        elif kind == "nvdriver":
            key = ("nvdriver", ref["path"], ref["line"])
            location = f"{ref['path']}:{ref['line']}"
            extra = {}
        else:
            key = (kind, ref["path"], ref["line"])
            try:
                root = Path(dirs[0]) if kind == "research" and dirs else LOCAL_ROOT
                location = f"{Path(ref['path']).relative_to(root)}:{ref['line']}"
            except ValueError:
                location = f"{ref['path']}:{ref['line']}"
            extra = {}
        line = context.get(key)
        if line is None:
            groups[kind]["unreadable_hits"] = groups[kind].get("unreadable_hits", 0) + 1
            continue
        sentence, tag = _evidence_sentence(line, terms)
        groups[kind]["hits"].append({"source_kind": kind, "location": location, "text": sentence,
                                      "evidence_tag": tag, "rank": rank, **extra})
    for group in groups.values():
        # Hits keep the selection order (rank, path, number, numeric line), the one order every page size shares; a
        # per-page re-sort by the location text ("x:544" before "x:7") made concatenated pages depend on the limit.
        for hit in group["hits"]: hit.pop("rank", None)
        group["returned"] = len(group["hits"])
        group["evidence_status"] = ("not_available" if group.get("configured") is False or group.get("error") else
                                    "found" if group["count"] else "not_found")
        if group["evidence_status"] == "not_available":
            group["reason"] = group.get("error")
        elif group["evidence_status"] == "not_found":
            group["scope"] = "every indexed line of this source"
    cache_path = _index_cache_root()
    try: cache_size = sum(p.stat().st_size for p in cache_path.glob("*.marshal.gz"))
    except OSError: cache_size = None
    return {"query": str(query), "normalized": {"hex": sorted(f"0x{x:x}" for x in terms["hexes"]),
                                                   "symbols": sorted(terms["symbols"]), "issue": terms["issue"],
                                                   "symbol_map": terms["symbol_map"]},
            "sources": groups, "counts": counts,
            "paging": {"limit": cap, "limit_requested": limit, "max_limit": MAX_LIMIT, "offset": offset,
                       "next_offset": min((g["next_offset"] for g in groups.values() if g["next_offset"] is not None), default=None),
                       "note": "limit and offset apply to each source; ask again with offset=next_offset for the following hits "
                               "(a source whose next_offset is null has no more)"},
            # A zero count from an unconfigured source is not "no evidence"; say so at the top level.
            "warnings": warnings + [f"{k}: {g['error']}" for k, g in groups.items() if g.get("configured") is False],
            "index": {"cache_hit": cache_hit, "build_seconds": round(build_seconds, 3),
                      "cache_size_bytes": cache_size, "lookup_seconds": round(time.monotonic() - started, 3)}}

def _gh_json(repo, endpoint, params=None):
    args = ["gh", "api", "--paginate", "--slurp", "--method", "GET", endpoint]
    for k, v in (params or {}).items():
        args.extend(["-f", f"{k}={v}"])
    _guard_gh(args)
    try:
        p = subprocess.run(args, text=True, capture_output=True, timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"gh api {endpoint} failed: {exc}") from exc
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or f"gh api failed ({p.returncode})")
    pages = json.loads(p.stdout or "[]")
    return [obj for page in pages for obj in (page if isinstance(page, list) else [page])]


def _guard_gh(args):
    """Enforce the sole permitted GitHub action: an explicit read-only GET API call."""
    if len(args) < 5 or args[0] != "gh" or args[1] != "api":
        raise ValueError("GitHub refresh permits only gh api --method GET requests")
    switches = [(i, arg) for i, arg in enumerate(args) if arg in ("--method", "-X") or
                arg.startswith("--method=") or (arg.startswith("-X") and len(arg) > 2)]
    if len(switches) != 1:
        raise ValueError("GitHub refresh requires explicit --method GET")
    index, switch = switches[0]
    method = switch.partition("=")[2] if "=" in switch else (switch[2:] if switch.startswith("-X") and switch != "-X" else
                                                               args[index + 1] if index + 1 < len(args) else "")
    if method != "GET":
        raise ValueError("GitHub refresh refuses non-GET gh requests")


def refresh(repo=None):
    """Refresh issues, PRs and comments using gh; incremental by updated_at."""
    repo = repo or os.environ.get("VBIOSLAB_GITHUB_REPO") or CFG.get("github_repo")
    if not repo:
        return {"ok": False, "error": "github_repo not configured (use --repo or config github_repo)"}
    started = time.monotonic()
    path = _github_cache_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {"repo": repo, "items": [], "updated_at": None}
    since = old.get("updated_at")
    params = {"state": "all", "per_page": "100"}
    if since:
        params["since"] = since
    issues = _gh_json(repo, f"repos/{repo}/issues", params)
    # Repository-wide comment endpoints keep a full initial refresh to a handful of paginated requests.
    comment_params = {"per_page": "100"}
    if since:
        comment_params["since"] = since
    issue_comments = _gh_json(repo, f"repos/{repo}/issues/comments", comment_params)
    review_comments = _gh_json(repo, f"repos/{repo}/pulls/comments", comment_params)
    # GitHub's issues endpoint includes PRs. Keep the old cache and merge updated records by stable IDs.
    by_number = {int(i["number"]): i for i in old.get("items", [])}
    refreshed = []
    for issue in issues:
        number = int(issue["number"])
        prior = by_number.get(number, {})
        item = {"number": number, "title": issue.get("title", ""), "body": issue.get("body") or "",
                "html_url": issue.get("html_url"), "author": (issue.get("user") or {}).get("login"),
                "updated_at": issue.get("updated_at"), "is_pull_request": "pull_request" in issue,
                "comments": list(prior.get("comments", []))}
        by_number[number] = item
        refreshed.append(number)
    def number_from_url(url):
        match = re.search(r"/(?:issues|pulls)/(\d+)$", str(url or ""))
        return int(match.group(1)) if match else None
    for comment, is_review in [(c, False) for c in issue_comments] + [(c, True) for c in review_comments]:
        number = number_from_url(comment.get("pull_request_url") if is_review else comment.get("issue_url"))
        if number is None:
            continue
        item = by_number.get(number)
        if item is None:
            # Include a thread even if the issues list cursor did not return its parent.
            item = {"number": number, "title": "", "body": "", "html_url": "", "author": None,
                    "updated_at": None, "is_pull_request": is_review, "comments": []}
            by_number[number] = item
        cid = comment.get("id")
        normalized = {"id": cid, "body": comment.get("body") or "", "html_url": comment.get("html_url"),
                      "author": (comment.get("user") or {}).get("login"), "created_at": comment.get("created_at"),
                      "updated_at": comment.get("updated_at"), "review_comment": is_review}
        item["comments"] = [c for c in item.get("comments", []) if c.get("id") != cid] + [normalized]
    now = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    payload = {"schema": 1, "repo": repo, "updated_at": now,
               "items": sorted(by_number.values(), key=lambda i: i["number"])}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)
    return {"ok": True, "repo": repo, "cache": str(path), "issues_updated": len(refreshed),
            "total_issues": len(payload["items"]), "since": since, "elapsed_seconds": round(time.monotonic() - started, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="cmd", required=True)
    look = subs.add_parser("lookup")
    look.add_argument("query", nargs="+")
    look.add_argument("--limit", type=int, default=20)
    look.add_argument("--rebuild", action="store_true")
    ref = subs.add_parser("refresh")
    ref.add_argument("--repo")
    subs.add_parser("rebuild")
    args = parser.parse_args(argv)
    if args.cmd == "refresh":
        result = refresh(args.repo)
    elif args.cmd == "lookup":
        result = lookup(" ".join(args.query), args.limit, rebuild=args.rebuild)
    else:
        started = time.monotonic()
        index, _hit, _build, _metadata, warnings = _load_index(rebuild=True)
        root = _index_cache_root()
        try: size = sum(p.stat().st_size for p in root.glob("*.marshal.gz"))
        except OSError: size = None
        result = {"ok": not warnings, "elapsed_seconds": round(time.monotonic() - started, 3),
                  "cache_size_bytes": size, "token_count": len(index["tokens"]), "warnings": warnings}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
