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
  "nvdriver": "/home/me/src/nvdriver-master-ro",
  "nvdriver_rev": "origin/master",
  "research_dirs": ["/home/me/nvdriver-re/state/research"],
  "github_repo": "nvdriver/nvdriver"
}
```

`VBIOSLAB_NVDRIVER`, `VBIOSLAB_NVDRIVER_REV`, and `VBIOSLAB_GITHUB_REPO`
override their matching keys. Nvdriver lookup uses `git grep` at the pinned
revision across `src`, `kernel-open`, `tools`, `tests`, `docs`, `reports`, and
`HANDOFF.md`. Research sources include `.md`, `.tsv`, and `.json` files.
Unavailable or unconfigured sources are described in the result and do not
make other sources fail.

GitHub refresh is explicit and requires an authenticated `gh` CLI:

```sh
python3 -m vbioslab evidence-refresh
# or select a repository explicitly
python3 -m vbioslab evidence-refresh --repo nvdriver/nvdriver
```

The cache lives under `~/.cache/vbios-lab/github/` (override with
`VBIOSLAB_GITHUB_CACHE`). Refresh paginates repository-wide issues, issue
comments, and pull request review comments endpoints. It uses the cache
timestamp as GitHub's `since` cursor, replaces the cache atomically, and records
IDs, URLs, authors, and dates. Lookup only reads
this cache; a missing cache is reported. `evidence_lookup` and
`evidence_refresh` MCP tools expose the same operations.

The compressed token index is cached under
`~/.cache/vbios-lab/evidence-index/` (override the directory with
`VBIOSLAB_EVIDENCE_INDEX_CACHE`). Its content key includes nvdriver's resolved
commit, the paths/sizes/mtime values for research and vbios-lab docs, and the
GitHub cache's `updated_at`. When source metadata changes, lookup serves the
most recent cached index and adds a top-level warning with the rebuild command;
this keeps research-note updates from triggering a slow inline rebuild.
Rebuild and save explicitly with `python3 -m vbioslab evidence-rebuild`, which
reports elapsed time and cache size. For a one-off lookup, append `--rebuild`
to force an inline rebuild. If no cached index exists, lookup builds in memory;
when the cache directory is unwritable it warns that the index could not be
saved. Lookups query the in-memory inverted index and reopen only their matched
lines for context.

Per-source display limits default to 20 and can be raised to 200 with
`--limit N`; counts still show how many matching source lines were found.

When `stock_object` and the nvdriver ELF parser are configured, lookup builds
an optional `_nvNNNNNNrm` ↔ Ghidra-address map from the ELF `.text` symbols.
The image base is accepted only when both calibrated pairs
`_nv037435rm = 0x063d08f0` and `_nv060038rm = 0x063cc480` agree. The map cache
is keyed by the stock object's SHA-256 under `~/.cache/vbios-lab/stock-symbols/`;
without the stock object, lookups continue with literal addresses and names.
