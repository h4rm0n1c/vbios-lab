# Reverse evidence lookup

`python3 -m vbioslab evidence QUERY...` searches the configured nvdriver checkout,
research notes, vbios-lab's evidence citations and OBJVBIOS map/docs, and the
local cache of GitHub issues, pull requests, comments, and reviews. GitHub
lookups never make network requests. The output groups hits by source, reports
the hit count (including hits beyond the display cap), includes a trimmed
source line and any `[D]`, `[O]`, `[I]`, `[A]`, `[E]`, or `[T]` tag on it, and
ranks exact `_nvNNNNNNrm` matches first.

Examples:

```sh
python3 -m vbioslab evidence _nv000255rm
python3 -m vbioslab evidence 0x0010_0c80
python3 -m vbioslab evidence '+0x3f4'
python3 -m vbioslab evidence 0x20802605
python3 -m vbioslab evidence '#1771'
```

Hex spelling is normalized (prefix zeros and underscores do not matter).
Bare six-digit RM suffixes are treated as stock function names. OBJVBIOS
offsets are searched as hex values; when the matching source line names its
object, that context is retained. Ghidra addresses are searched literally. If
an exported symbol map is added to nvdriver, address-to-function aliases can
be added without changing the lookup interface; no suitable map was present
in the configured master checkout when this feature was added.

## Configuration

Sources are optional. Configuration follows `registers.py`: environment
variables override `~/.config/vbios-lab/config.json`, whose path can be
overridden with `VBIOSLAB_CONFIG`. Example:

```json
{
  "nvdriver": "/path/to/nvdriver",
  "nvdriver_rev": "origin/master",
  "research_dirs": ["/path/to/research-notes"],
  "github_repo": "nvdriver/nvdriver"
}
```

`VBIOSLAB_NVDRIVER`, `VBIOSLAB_NVDRIVER_REV`, and `VBIOSLAB_GITHUB_REPO`
override their matching keys. Nvdriver lookup runs `git grep` at lookup time
over every tracked text file at the commit the configured revision resolves to;
the reply names that commit (`commit`) and whether it is still the configured
revision's commit (`commit_is_configured_revision`). Research sources include
`.md`, `.tsv`, and `.json` files. Unavailable or unconfigured sources are
described in the result and do not make other sources fail.

Symbol, hex and issue queries read research, vbios-lab and GitHub from the
index below. Any other query is text: a line matches when it contains the text
(case-insensitive, any whitespace between words; at least 3 characters), and
every source is searched line by line at lookup time, because the index keeps
words only from heading, table and list lines. Each source reports
`evidence_status` and the exact `scope` searched; `not_found` means that scope
was searched completely. A source whose indexed content is older than its
files (or GitHub cache) is `partial`, with `coverage` naming the index build
time and the changed files.

GitHub refresh is explicit and requires an authenticated `gh` CLI:

```sh
python3 -m vbioslab evidence-refresh
# or select a repository explicitly
python3 -m vbioslab evidence-refresh --repo nvdriver/nvdriver
```

The cache lives under `~/.cache/vbios-lab/github/` (override with
`VBIOSLAB_GITHUB_CACHE`) as `<owner>__<repo>.schema<N>.json`: the schema is part
of the file name, so a version never reads or overwrites another version's
cache. A same-schema cache at the old `<owner>__<repo>.json` name is adopted by
copy (the old file is kept). Refresh paginates repository-wide issues, issue
comments, and pull request review comments endpoints. It uses the cache
timestamp as GitHub's `since` cursor, replaces the cache atomically, and records
IDs, URLs, authors, and dates. Lookup only reads
this cache; a missing cache is reported. `evidence_lookup` and
`evidence_refresh` MCP tools expose the same operations.

The compressed token index covers research notes, vbios-lab's own files and
the GitHub cache (not nvdriver, which is searched directly). It is cached under
`~/.cache/vbios-lab/evidence-index/` (override the directory with
`VBIOSLAB_EVIDENCE_INDEX_CACHE`). Its content key includes nvdriver's resolved
commit, the paths/sizes/mtime values for research and vbios-lab docs, and the
GitHub cache's `updated_at`. When the key changes, lookup serves the most
recent cached index; every source whose indexed content differs from its
current files (or GitHub cache) is reported `partial`, and a top-level warning
names the changed sources and the rebuild command. Build and save the index
with `python3 -m vbioslab evidence-rebuild`, which reports elapsed time and
cache size; run it once before the first symbol, hex or issue lookup, and
again after an `evidence-refresh` or note changes. For a one-off CLI lookup,
append `--rebuild` to force an inline rebuild.

If no cached index exists, a symbol, hex or issue lookup builds it inside the
call only when its inputs are small (at most 16 MB); the build is then saved
to the cache, or kept in memory with a warning when the cache directory is
unwritable. With larger inputs (the reference configuration reads about
350 MB and takes minutes) the lookup does not build: research, vbios-lab and
GitHub report `not_available` with the rebuild command, while nvdriver is
still searched. Text lookups never use the index. Lookups query the in-memory
inverted index and reopen only their matched lines for context.

Per-source display limits default to 20 and can be raised to 200 with
`--limit N`; counts still show how many matching source lines were found.

When `stock_object` and the nvdriver ELF parser are configured, lookup builds
an optional `_nvNNNNNNrm` ↔ Ghidra-address map from the ELF `.text` symbols.
The image base is accepted only when both calibrated pairs
`_nv037435rm = 0x063d08f0` and `_nv060038rm = 0x063cc480` agree. The map cache
is keyed by the stock object's SHA-256 and the map schema under
`~/.cache/vbios-lab/stock-symbols/` (a same-schema map at the old unversioned name
is adopted by copy); without the stock object, lookups continue with literal
addresses and names.
