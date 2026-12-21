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


SYMBOL_SCHEMA = 1


def _stock_symbol_map_path(object_hash):
    root = Path(os.environ.get("VBIOSLAB_SYMBOL_CACHE", os.path.join(HOME, ".cache/vbios-lab/stock-symbols"))).expanduser()
    return root / f"{object_hash}.schema{SYMBOL_SCHEMA}.json"


def _stock_symbol_legacy_path(path):
    suffix = f".schema{SYMBOL_SCHEMA}.json"
    return path.with_name(path.name[:-len(suffix)] + ".json") if path.name.endswith(suffix) else None


def _read_symbol_cache(path, digest):
    """A usable symbol map at path, or None: same object, available, this schema (legacy files have no schema)."""
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cached, dict) or cached.get("object_sha256") != digest or cached.get("status") != "available":
        return None
    if cached.get("schema", SYMBOL_SCHEMA) != SYMBOL_SCHEMA:
        return None
    if not all(k in cached for k in ("image_base", "address_to_name", "name_to_address")):
        return None
    return cached


def _adopt_symbol_cache(path, cached):
    """Copy a same-schema legacy map under the schema-aware name; the legacy file is kept."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(dict(cached, schema=SYMBOL_SCHEMA), sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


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
        cached = _read_symbol_cache(cache_path, digest)
        if cached is None:
            legacy = _stock_symbol_legacy_path(cache_path)
            if legacy is not None and legacy.is_file() and not cache_path.exists():
                old = _read_symbol_cache(legacy, digest)
                if old is not None:
                    _adopt_symbol_cache(cache_path, old)
                    cached = old
        if cached is not None:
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
            payload = {"schema": SYMBOL_SCHEMA, "object_sha256": digest, "status": "available",
                       "image_base": result["image_base"],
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


GITHUB_SCHEMA = 1


def _github_cache_path(repo):
    """This schema's GitHub cache for one repository: the schema is part of the name, so another version's
    cache is neither read nor overwritten."""
    safe = repo.replace("/", "__")
    return CACHE_DIR / f"{safe}.schema{GITHUB_SCHEMA}.json"


def _github_legacy_path(path):
    """The pre-schema <repo>.json name beside a schema-aware path, or None for another path (tests redirect it)."""
    suffix = f".schema{GITHUB_SCHEMA}.json"
    return path.with_name(path.name[:-len(suffix)] + ".json") if path.name.endswith(suffix) else None


def _github_cache(repo):
    """(path, payload) of this schema's GitHub cache, adopting a same-schema legacy file by copy (it is kept).

    A payload without a schema field predates the field and is schema 1; a file of another schema is not read.
    """
    path = _github_cache_path(repo)
    legacy = _github_legacy_path(path)
    if legacy is not None and not path.is_file() and legacy.is_file():
        try:
            old = json.loads(legacy.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = None
        if isinstance(old, dict) and old.get("schema", GITHUB_SCHEMA) == GITHUB_SCHEMA:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps(old, indent=1) + "\n", encoding="utf-8")
                tmp.replace(path)
            except OSError:
                pass
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return path, None
    if not isinstance(data, dict) or data.get("schema", GITHUB_SCHEMA) != GITHUB_SCHEMA:
        return path, None
    return path, data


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


# Schema 7 (0.9.1) indexes hold no nvdriver lines; older code would read that as "nvdriver: not found", so they carry a
# schema it does not accept. This code still serves schema 6 indexes as stale candidates (their nvdriver lines are
# ignored), so an upgrade does not force a rebuild.
INDEX_SCHEMA = 7
_CANDIDATE_SCHEMAS = (6, 7)


def _cache_metadata():
    repo = _nvdriver()
    revision = _revision()
    gh_repo = os.environ.get("VBIOSLAB_GITHUB_REPO") or CFG.get("github_repo")
    gh_updated = None
    if gh_repo:
        _gh_path, gh_data = _github_cache(gh_repo)
        gh_updated = (gh_data or {}).get("updated_at")
    return {"schema": INDEX_SCHEMA, "nvdriver_path": repo, "nvdriver_rev": revision, "nvdriver_commit": _commit(repo, revision),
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
    """Build a token->source-line map from the research and vbios-lab files and the GitHub cache. nvdriver is not
    indexed (0.9.1): lookup searches it directly at the resolved commit, completely and in about a second."""
    index = {}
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
        gh_path, data = _github_cache(repo)
        if data:
            global _GH_DATA
            _GH_DATA = (str(gh_path), data.get("updated_at"), data)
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


INLINE_BUILD_BYTES = 16_000_000  # inputs up to this size are indexed inside a lookup (well under 10 s)


def _index_input_bytes(metadata):
    """Bytes the index build reads: research/vbios-lab files and the GitHub cache."""
    size = sum(v[1] for v in metadata.get("files", {}).values() if isinstance(v, (list, tuple)) and len(v) > 1)
    repo = metadata.get("github_repo")
    if repo:
        try: size += _github_cache_path(repo).stat().st_size
        except OSError: pass
    return size


_STALE_CACHE = None  # (current metadata, served metadata, compact index, built_at, warning) of the last stale fallback
_SERVED = None  # {"metadata", "built_at"} of the index _load_index served last (lookup reads it for coverage)


def _load_index(rebuild=False):
    """Load an index; stale indexes remain useful until explicitly rebuilt."""
    global _INDEX_CACHE, _STALE_CACHE, _SERVED
    metadata = _cache_metadata()
    if not rebuild and _INDEX_CACHE and _INDEX_CACHE[0] == metadata:
        _SERVED = {"metadata": metadata, "built_at": None}
        return _INDEX_CACHE[1], True, 0.0, metadata
    if not rebuild and _STALE_CACHE and _STALE_CACHE[0] == metadata:
        # 0.9.1 review: every lookup on a stale index decompressed every cached index (17 x ~1 s) again, because the
        # in-process cache held the OLD metadata and never equalled the current one. Keep the choice per current state.
        _INDEX_CACHE = (_STALE_CACHE[1], _STALE_CACHE[2])
        _SERVED = {"metadata": _STALE_CACHE[1], "built_at": _STALE_CACHE[3]}
        return _STALE_CACHE[2], True, 0.0, metadata, [_STALE_CACHE[4]] if _STALE_CACHE[4] else []
    key = hashlib.sha256(json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    path = _index_cache_root() / (key + ".marshal.gz")
    if not rebuild and path.is_file():
        try:
            payload = marshal.loads(gzip.decompress(path.read_bytes()))
            if payload.get("metadata") == metadata:
                compact = {"refs": payload["refs"], "paths": payload["paths"], "tokens": payload["tokens"]}
                _INDEX_CACHE = (metadata, compact)
                _SERVED = {"metadata": metadata, "built_at": payload.get("built_at")}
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
                # Any nvdriver commit will do: lookup no longer reads nvdriver from the index.
                if ((old_meta.get("schema") == metadata.get("schema") or
                     old_meta.get("schema") in _CANDIDATE_SCHEMAS) and
                    old_meta.get("github_repo") == metadata.get("github_repo")):
                    candidates.append(old)
            if candidates:
                old = max(candidates, key=lambda x: x.get("built_at", ""))
                compact = {"refs": old["refs"], "paths": old["paths"], "tokens": old["tokens"]}
                _INDEX_CACHE = (old["metadata"], compact)
                changed = sum(1 for k in set(old["metadata"].get("files", {})) | set(metadata.get("files", {}))
                              if old["metadata"].get("files", {}).get(k) != metadata.get("files", {}).get(k))
                # 0.9.1 upgrade C4: a GitHub cache copied in after the build left "older than 0 changed source files"
                # and GitHub not_found. Name every changed source; lookup reports each one partial.
                parts = [f"{changed} changed source files"] if changed else []
                old_gh, new_gh = old["metadata"].get("github_updated_at"), metadata.get("github_updated_at")
                if old_gh != new_gh:
                    parts.append(f"the GitHub cache (indexed: updated_at {old_gh}; now: updated_at {new_gh})")
                stale_warning = (f"index built at {old.get('built_at', 'an unknown time')} is older than "
                                 f"{' and '.join(parts)}; those sources are reported partial until you run "
                                 "`python3 -m vbioslab evidence-rebuild`") if parts else None
                _STALE_CACHE = (metadata, old["metadata"], compact, old.get("built_at"), stale_warning)
                _SERVED = {"metadata": old["metadata"], "built_at": old.get("built_at")}
                return compact, True, 0.0, metadata, [stale_warning] if stale_warning else []
        except OSError:
            pass
        # 0.9.1 upgrade C7: the first lookup rebuilt the index inside the call (117-146 s for ~350 MB of research
        # notes and GitHub cache). Build inline only when the inputs are small; otherwise say what to run.
        size = _index_input_bytes(metadata)
        if size > INLINE_BUILD_BYTES:
            _SERVED = None
            return None, False, 0.0, metadata, [
                f"no evidence index for the current sources: symbol, hex and issue lookups in research, vbios-lab "
                f"and GitHub need it; run `python3 -m vbioslab evidence-rebuild` once (it reads {size / 1e6:.0f} MB, "
                "too slow to run inside a lookup). Text lookups and nvdriver do not need the index."]
    start = time.monotonic()
    compact = _compact_index(_build_index(metadata))
    build_seconds = time.monotonic() - start
    _INDEX_CACHE = (metadata, compact)
    _SERVED = {"metadata": metadata, "built_at": None}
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
    gh_items = {int(i["number"]): i for i in ((_github_data(metadata) or {}).get("items", []))}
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
LITERAL_MIN = 3
_BIT_QUERY = re.compile(r"(?i)\bBIT\s+[\"'`]?([A-Z])\b")


def _escape(word):
    """Escape for both Python re and PCRE (git grep -P): a backslash before every non-alphanumeric character."""
    return "".join(c if c.isalnum() or c == "_" else "\\" + c for c in word)


def _literal_pattern(terms):
    """(compiled regex, PCRE text, ASCII prefilter needles or None) for a text query. A line matches when it contains
    the query, case-insensitive, with any run of whitespace between its words; a `BIT x` query also matches every
    `BIT x` / `BIT 'x'` spelling, as the index's bit: token did."""
    words = terms["literal"].split()
    alts = [r"\s+".join(_escape(w) for w in words)]
    needles = [max(words, key=len).lower()]
    bit = _BIT_QUERY.search(terms["query"])
    if bit:
        alts.append(r"\bBIT\s+[\"'`]?" + bit.group(1) + r"\b")
        needles.append("bit")
    text = "(?i)(?:" + "|".join(alts) + ")"
    ascii_needles = [n.encode() for n in needles] if all(n.isascii() for n in needles) else None
    return re.compile(text), text, ascii_needles


def _token_regexes(terms):
    """[(token, rank, pattern)] for a symbol/hex/issue/BIT query, best rank first. Each pattern matches a line exactly
    when _tokens(line) holds that token (the index's rule); "+0x" tokens are covered by their hex value."""
    out = [(s.lower(), 0, _escape(s)) for s in sorted(terms["symbols"])]
    out += [(f"0x{v:x}", 1, r"(?<![\w])0x[0_]*" + "_*".join(format(v, "x")) + r"_*(?![\w])")
            for v in sorted(terms["hexes"])]
    if terms["issue"] is not None:
        out.append(("#" + str(terms["issue"]), 2, r"(?<![\w])(?:#\s*|(?:issues?|prs?|pull requests?)\s*#?\s*)" +
                    str(terms["issue"]) + r"(?!\d)"))
    bit = _BIT_QUERY.search(terms["query"])
    if bit:
        out.append(("bit:" + bit.group(1).casefold(), 2, r"\bBIT\s+[\"'`]?" + bit.group(1) + r"\b"))
    return out


def _match_description(terms):
    if terms["literal"]:
        text = f"lines containing the text {terms['literal']!r} (case-insensitive; any whitespace between words)"
        if _BIT_QUERY.search(terms["query"]):
            text += " or a `BIT x` spelling of the same BIT letter"
        return text
    parts = []
    if terms["symbols"]:
        parts.append("RM symbol " + ", ".join(sorted(terms["symbols"])))
    if terms["hexes"]:
        parts.append("hex value " + ", ".join(f"0x{v:x}" for v in sorted(terms["hexes"])) +
                     " written as a 0x literal (any case, leading zeros or underscores)")
    if terms["issue"] is not None:
        parts.append(f"issue/PR {terms['issue']} written #{terms['issue']} or 'issue/PR {terms['issue']}'")
    bit = _BIT_QUERY.search(terms["query"])
    if bit:
        parts.append(f"a `BIT {bit.group(1)}` spelling")
    joiner = " and " if terms.get("composite") else " or "
    return "lines with " + joiner.join(parts)


def _token_rank(line, regexes, required):
    """The index's rule for one line: the rank (0 symbol, 1 hex, 2 other) of its best query token, or None; a
    composite query (symbol and hex) needs every required token on the line."""
    if required:
        return 0 if all(rx.search(line) for token, _rank, rx in regexes if token in required) else None
    for _token, rank, rx in regexes:
        if rx.search(line):
            return rank
    return None


_LINE_KEEP = 4000  # longer matching lines (one-line JSON reports run to 600 KB) keep a window around the first match


def _scan_nvdriver(terms):
    """Search nvdriver directly at the configured revision's commit, every tracked text file (git grep -I).
    0.9.1 review: the index held only lines with an RM symbol, hex literal, #N, heading or table row from seven
    top-level paths, and words only on heading/table/list lines, so a module or register name in code was absent
    and `not_found` was a false negative. Returns {"refs", "lines", "commit", "revision", "repo"} or {"error"}."""
    repo, revision = _nvdriver(), _revision()
    out = {"repo": repo, "revision": revision, "refs": [], "lines": {}}
    if not repo:
        return out
    if not os.path.isdir(repo):
        return {**out, "error": f"nvdriver checkout {repo} does not exist"}
    try:
        commit = _commit(repo, revision)
    except (OSError, subprocess.SubprocessError) as exc:
        return {**out, "error": f"git rev-parse {revision} in {repo} failed: {exc}"}
    if not commit:
        return {**out, "error": f"revision {revision} does not resolve to a commit in {repo}"}
    out["commit"] = commit
    if terms["literal"]:
        first, pattern, _needles = _literal_pattern(terms)
        confirm = lambda line: 2 if first.search(line) else None
    else:
        regexes = _token_regexes(terms)
        if not regexes:
            return out
        pattern = "(?i)(?:" + "|".join(p for _t, _r, p in regexes) + ")"
        first = re.compile(pattern)
        compiled = [(token, rank, re.compile(p, re.I)) for token, rank, p in regexes]
        required = _query_token_sets(terms)[1]
        confirm = lambda line: _token_rank(line, compiled, required)
    try:
        proc = subprocess.Popen(["git", "-C", repo, "grep", "-z", "-n", "-I", "-P", "-e", pattern, commit],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        return {**out, "error": f"git grep in {repo} failed: {exc}"}
    prefix = commit + ":"
    with proc:
        for raw in proc.stdout:  # streamed: a hex query such as 0x0 matches ~160k lines (200 MB) at once
            raw = raw.decode("utf-8", errors="replace").rstrip("\n")
            if not raw.startswith(prefix):
                continue
            path, sep, rest = raw[len(prefix):].partition("\0")
            no, sep2, line = rest.partition("\0")
            if not (sep and sep2 and no.isdigit()):
                continue
            rank = confirm(line)
            if rank is None:
                continue
            if len(line) > _LINE_KEEP:
                m = first.search(line)
                a = max(0, (m.start() if m else 0) - _LINE_KEEP // 2)
                line = ("…" if a else "") + line[a:a + _LINE_KEEP] + ("…" if a + _LINE_KEEP < len(line) else "")
            out["refs"].append(({"kind": "nvdriver", "path": path, "line": int(no)}, rank))
            out["lines"][("nvdriver", path, int(no))] = line
        err = proc.stderr.read().decode(errors="replace")
    if proc.returncode not in (0, 1):
        return {**out, "refs": [], "lines": {},
                "error": f"git grep in {repo} exited {proc.returncode}: {err.strip()[:300]}"}
    try:
        out["commit_is_configured_revision"] = _commit(repo, revision) == commit
    except (OSError, subprocess.SubprocessError):
        out["commit_is_configured_revision"] = None
    return out


def _scan_local(terms, files, kind):
    """Text query over the current content of every file of `kind` in the manifest (research or vbios-lab)."""
    rx, _pattern, needles = _literal_pattern(terms)
    refs, lines, unreadable = [], {}, []
    for path_s in sorted(p for p, v in files.items() if v[2] == kind):
        try:
            with open(path_s, "rb") as f:
                data = f.read()
        except OSError:
            unreadable.append(path_s)
            continue
        if needles is not None:
            low = data.lower()
            if not any(n in low for n in needles):
                continue
        # Universal newlines, as the index read files (enumerate(stream)), so line numbers agree with it.
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        if not rx.search(text):
            continue
        for no, line in enumerate(text.split("\n"), 1):
            if rx.search(line):
                refs.append(({"kind": kind, "path": path_s, "line": no}, 2))
                lines[(kind, path_s, no)] = line
    return refs, lines, unreadable


def _github_data(metadata):
    """The GitHub cache contents (memoised by path and updated_at), or None."""
    global _GH_DATA
    repo = metadata.get("github_repo")
    if not repo:
        return None
    path, data = _github_cache(repo)
    stamp = metadata.get("github_updated_at")
    if not _GH_DATA or _GH_DATA[0] != str(path) or _GH_DATA[1] != stamp:
        _GH_DATA = (str(path), stamp, data)
    return _GH_DATA[2] if _GH_DATA else None


def _scan_github(terms, data):
    """Text query over every line of every cached title, body and comment."""
    rx, _pattern, _needles = _literal_pattern(terms)
    refs, lines = [], {}
    for item in data.get("items", []):
        number = int(item["number"])
        for field in ("title", "body"):
            for no, line in enumerate((item.get(field) or "").splitlines(), 1):
                if rx.search(line):
                    refs.append(({"kind": "github", "number": number, "field": field, "line": no,
                                  "url": item.get("html_url"), "author": item.get("author"),
                                  "date": item.get("updated_at")}, 2))
                    lines[("github", number, None, field, no)] = line
        for comment in item.get("comments", []):
            for no, line in enumerate((comment.get("body") or "").splitlines(), 1):
                if rx.search(line):
                    refs.append(({"kind": "github", "number": number, "comment_id": comment.get("id"),
                                  "field": "comment", "line": no, "url": comment.get("html_url"),
                                  "author": comment.get("author"), "date": comment.get("created_at")}, 2))
                    lines[("github", number, comment.get("id"), "comment", no)] = line
    return refs, lines


def _stale_coverage(served, metadata, kind, root):
    """`coverage` for a source whose indexed content differs from the current content, or None."""
    if not served:
        return None
    built = served.get("built_at") or "an unknown time"
    old_meta = served.get("metadata") or {}
    if kind == "github":
        old, new = old_meta.get("github_updated_at"), metadata.get("github_updated_at")
        if old == new:
            return None
        return {"searched": f"the evidence index built at {built} from the GitHub cache of updated_at {old}",
                "not_searched": f"issues, pull requests and comments the cache gained or changed by updated_at {new}",
                "remedy": "python3 -m vbioslab evidence-rebuild"}
    old_files, new_files = old_meta.get("files", {}), metadata.get("files", {})
    changed = sorted(k for k in set(old_files) | set(new_files)
                     if old_files.get(k) != new_files.get(k) and (new_files.get(k) or old_files.get(k))[2] == kind)
    if not changed:
        return None
    def rel(p):
        try: return Path(p).relative_to(root).as_posix() if root else p
        except ValueError: return p
    return {"searched": f"the evidence index built at {built}",
            "not_searched": f"the current content of {len(changed)} {kind} file(s) added, changed or removed since "
                            "then (their hits may be missing or point at moved lines)",
            "changed_files_total": len(changed), "changed_files": [rel(p) for p in changed[:20]],
            "remedy": "python3 -m vbioslab evidence-rebuild"}


def lookup(query, limit=20, rebuild=False, offset=0):
    """Indexed mentions of query, grouped by source and ranked by exact symbol: `limit` hits per source starting at
    `offset` (limit is held to 1..MAX_LIMIT; the applied value, the request and each source's next_offset are in
    the reply, so every hit can be paged)."""
    global _SERVED
    started = time.monotonic()
    terms = _terms(query)
    if not terms["literal"] and not _query_token_sets(terms)[0] or \
            terms["literal"] and len(terms["literal"]) < LITERAL_MIN:
        raise ValueError(f"query must name a symbol, hex value or issue number, or be text of at least {LITERAL_MIN} "
                         f"characters; {str(query)!r} is not searchable")
    cap = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    literal = bool(terms["literal"])
    # nvdriver is always searched directly at the resolved commit (complete, never stale). Text queries search every
    # source directly: the index keeps words only on heading/table/list lines, so it cannot answer them completely.
    nv = _scan_nvdriver(terms)
    direct_refs, direct_lines = list(nv["refs"]), dict(nv["lines"])
    _SERVED = None
    if literal:
        metadata, cache_hit, build_seconds, warnings, index_refs = _cache_metadata(), None, 0.0, [], []
        served = None
    else:
        loaded = _load_index(rebuild=rebuild)
        index, cache_hit, build_seconds, metadata = loaded[:4]
        warnings = list(loaded[4]) if len(loaded) > 4 else []
        index_refs = [] if index is None else [row for row in _select_refs(index, terms) if row[0]["kind"] != "nvdriver"]
        served = _SERVED
    files = metadata.get("files", {}) if isinstance(metadata, dict) else {}
    # The files the answer comes from: the current ones for a direct scan, the indexed ones otherwise.
    searched_files = files if literal or not served else (served.get("metadata") or {}).get("files", {})
    gh_data, unreadable = None, {}
    if literal:
        for kind in ("research", "vbios-lab"):
            refs, lines, unreadable[kind] = _scan_local(terms, files, kind)
            direct_refs += refs
            direct_lines.update(lines)
        gh_data = _github_data(metadata)
        if gh_data:
            refs, lines = _scan_github(terms, gh_data)
            direct_refs += refs
            direct_lines.update(lines)
    all_refs = index_refs + direct_refs
    counts = {kind: sum(1 for ref, _rank in all_refs if ref["kind"] == kind)
              for kind in ("nvdriver", "research", "vbios-lab", "github")}
    selected = []
    for kind in counts:
        rows = [(ref, rank) for ref, rank in all_refs if ref["kind"] == kind]
        rows.sort(key=lambda row: (row[1], row[0].get("path", ""), row[0].get("number", 0), row[0].get("line", 0)))
        selected.extend(rows[offset:offset + cap])
    direct_ids = {id(ref) for ref, _rank in direct_refs}
    context = _read_index_context([ref for ref, _rank in selected if id(ref) not in direct_ids], metadata)
    context.update(direct_lines)
    if gh_data is None and not literal:
        gh_data = _GH_DATA[2] if _GH_DATA else None
    groups = {kind: {"count": counts[kind], "hits": [], "truncated": counts[kind] > offset + cap, "offset": offset,
                     "next_offset": offset + cap if counts[kind] > offset + cap else None}
              for kind in counts}
    match = _match_description(terms)
    repo = _nvdriver()
    if not repo:
        groups["nvdriver"].update({"configured": False, "error": "nvdriver not configured"})
    else:
        groups["nvdriver"].update({"configured": True, "revision": _revision(), "commit": nv.get("commit"),
                                   "commit_is_configured_revision": nv.get("commit_is_configured_revision")})
        if nv.get("error"):
            groups["nvdriver"]["error"] = nv["error"]
        else:
            groups["nvdriver"]["scope"] = (f"every line of every tracked text file (binary files skipped) of {repo} at "
                                           f"commit {nv['commit']} ({_revision()}), searched with git grep at lookup "
                                           f"time (line content only; file names are not matched); {match}")
    dirs = _research_dirs()
    groups["research"]["configured"] = bool(dirs)
    if not dirs:
        groups["research"]["error"] = "research_dirs not configured"
    else:
        missing = [d for d in dirs if not os.path.isdir(d)]
        n_files = sum(1 for v in searched_files.values() if v[2] == "research")
        when = ("now" if literal else
                f"as indexed at {served['built_at']}" if served and served.get("built_at") else "as indexed")
        if len(missing) == len(dirs):
            groups["research"]["error"] = "research_dirs do not exist: " + ", ".join(missing)
        else:
            groups["research"]["scope"] = (f"every line of the {n_files} .md/.tsv/.json files {when} under "
                                           f"{', '.join(d for d in dirs if d not in missing)}; {match}")
            if missing:
                groups["research"]["coverage"] = {"searched": groups["research"]["scope"],
                                                  "not_searched": "research_dirs that do not exist: " + ", ".join(missing)}
    n_own = sum(1 for v in searched_files.values() if v[2] == "vbios-lab")
    own_roots = sorted({str(Path(k).parent.parent) for k, v in searched_files.items()
                        if v[2] == "vbios-lab" and k.endswith("evidence.py")}) or [str(LOCAL_ROOT)]
    groups["vbios-lab"]["scope"] = (f"every line of the {n_own} vbios-lab files {'now' if literal else 'as indexed'} "
                                    f"(vbioslab/evidence.py, vbioslab/objvbios_map.json and docs/**/*.md|tsv|json) "
                                    f"of the tree {', '.join(own_roots)}; {match}")
    for kind, root in (("research", Path(dirs[0]) if dirs else None), ("vbios-lab", LOCAL_ROOT), ("github", None)):
        if not literal and index is None and not groups[kind].get("error"):
            groups[kind]["error"] = ("no evidence index for the current sources (symbol, hex and issue lookups of "
                                     "this source use it); run `python3 -m vbioslab evidence-rebuild` once")
        stale = None if literal else _stale_coverage(served, metadata, kind, root)
        if stale and not groups[kind].get("error"):
            groups[kind]["coverage"] = stale
        if unreadable.get(kind):
            groups[kind].setdefault("coverage", {"searched": groups[kind].get("scope")})
            groups[kind]["coverage"]["unreadable_files"] = unreadable[kind][:20]
            groups[kind]["coverage"]["unreadable_files_total"] = len(unreadable[kind])
    gh_repo = os.environ.get("VBIOSLAB_GITHUB_REPO") or CFG.get("github_repo")
    gh_cache = _github_cache_path(gh_repo) if gh_repo else None
    groups["github"]["configured"] = bool(gh_repo)
    if not gh_repo:
        groups["github"]["error"] = "github_repo not configured"
    elif not gh_cache.is_file():
        groups["github"]["error"] = (f"GitHub cache missing: {gh_cache}; create it with `python3 -m vbioslab "
                                     "evidence-refresh` (MCP tool evidence_refresh; needs network and an authenticated "
                                     "gh), then `python3 -m vbioslab evidence-rebuild` for symbol, hex and issue lookups")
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
        if literal and gh_data is None:
            groups["github"]["error"] = f"GitHub cache unreadable: {gh_cache}"
        else:
            n_items = f"{len(gh_data.get('items', []))} " if gh_data else ""
            groups["github"]["scope"] = (f"every line of the titles, bodies and comments of the {n_items}cached issues "
                                         f"and pull requests of {gh_repo} (cache updated_at {stamp}"
                                         f"{'' if literal else ', as indexed'}); {match}")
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
        # not_found only for a complete search of the stated scope; a stale index or an unsearched part is partial.
        group["evidence_status"] = ("not_available" if group.get("configured") is False or group.get("error") else
                                    "partial" if group.get("coverage") else
                                    "found" if group["count"] else "not_found")
        if group["evidence_status"] == "not_available":
            group["reason"] = group.get("error")
            group.pop("scope", None)
        elif group["evidence_status"] == "not_found" and not group.get("scope"):
            group["scope"] = f"every line of this source; {match}"
    cache_path = _index_cache_root()
    try: cache_size = sum(p.stat().st_size for p in cache_path.glob("*.marshal.gz"))
    except OSError: cache_size = None
    return {"query": str(query), "normalized": {"hex": sorted(f"0x{x:x}" for x in terms["hexes"]),
                                                   "symbols": sorted(terms["symbols"]), "issue": terms["issue"],
                                                   "symbol_map": terms["symbol_map"]},
            "match": match, "sources": groups, "counts": counts,
            "count_unit": "matching lines per source (GitHub: lines of titles, bodies and comments); each source's "
                          "scope names what was searched",
            "paging": {"limit": cap, "limit_requested": limit, "max_limit": MAX_LIMIT, "offset": offset,
                       "next_offset": min((g["next_offset"] for g in groups.values() if g["next_offset"] is not None), default=None),
                       "note": "limit and offset apply to each source; ask again with offset=next_offset for the following hits "
                               "(a source whose next_offset is null has no more)"},
            # A zero count from an unconfigured source is not "no evidence"; say so at the top level.
            "warnings": warnings + [f"{k}: {g['error']}" for k, g in groups.items() if g.get("error")],
            "index": {"used_for": [] if literal else ["research", "vbios-lab", "github"],
                      "cache_hit": cache_hit, "build_seconds": round(build_seconds, 3),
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
    path, old = _github_cache(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    old = old or {"repo": repo, "items": [], "updated_at": None}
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
    payload = {"schema": GITHUB_SCHEMA, "repo": repo, "updated_at": now,
               "items": sorted(by_number.values(), key=lambda i: i["number"])}
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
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
