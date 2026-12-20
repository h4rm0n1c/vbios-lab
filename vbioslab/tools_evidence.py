"""MCP tools for searching the local evidence index and refreshing its GitHub cache."""
import evidence_index


def t_evidence_lookup(query, limit=20, offset=0):
    """Find evidence mentions in configured local sources and the cached GitHub repository. `limit` (1..200) and
    `offset` page the hits of each source; a limit outside that range is refused, not clamped."""
    try:
        limit, offset = int(limit), int(offset)
    except (TypeError, ValueError):
        raise ValueError(f"limit and offset must be whole numbers (limit 1..{evidence_index.MAX_LIMIT}, offset >= 0)")
    if not 1 <= limit <= evidence_index.MAX_LIMIT:
        raise ValueError(f"limit must be 1..{evidence_index.MAX_LIMIT} hits per source, not {limit}; "
                         "page with offset (each source's next_offset) to read every hit")
    if offset < 0:
        raise ValueError(f"offset must be >= 0, not {offset}")
    return evidence_index.lookup(query, limit, offset=offset)


def t_evidence_refresh(repo=None):
    """Refresh GitHub issues, PRs, and comments into the local cache using authenticated gh."""
    return evidence_index.refresh(repo)


TOOLS = {
    "evidence_lookup": (t_evidence_lookup,
                        "Search accumulated nvdriver, research, vbios-lab, and cached GitHub knowledge for a symbol, address, OBJVBIOS offset, RM control, class, table/BIT name, issue/PR number, or any text of 3+ characters (matched case-insensitively in every line). nvdriver is searched at the configured revision's commit, named in the reply. GitHub lookup reads cache only. Results are grouped by source with counts, evidence tags, evidence_status and the exact scope searched (partial with coverage when the index is older than the sources). `limit` (1..200, default 20) hits per source from `offset`; each source reports next_offset while hits remain.",
                        {"query": {"type": "string"}, "limit": {"type": "integer"}, "offset": {"type": "integer"}}, ["query"]),
    "evidence_refresh": (t_evidence_refresh,
                         "Explicitly refresh the configured GitHub repository evidence cache (requires authenticated gh).",
                         {"repo": {"type": "string"}}, []),
}
