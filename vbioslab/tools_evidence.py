"""MCP tools for searching the local evidence index and refreshing its GitHub cache."""
import evidence_index


def t_evidence_lookup(query, limit=20):
    """Find evidence mentions in configured local sources and the cached GitHub repository."""
    return evidence_index.lookup(query, limit)


def t_evidence_refresh(repo=None):
    """Refresh GitHub issues, PRs, and comments into the local cache using authenticated gh."""
    return evidence_index.refresh(repo)


TOOLS = {
    "evidence_lookup": (t_evidence_lookup,
                        "Search accumulated nvdriver, research, vbios-lab, and cached GitHub knowledge for a symbol, address, OBJVBIOS offset, RM control, class, table/BIT name, or issue/PR number. GitHub lookup reads cache only. Results are grouped by source with counts and evidence tags.",
                        {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
    "evidence_refresh": (t_evidence_refresh,
                         "Explicitly refresh the configured GitHub repository evidence cache (requires authenticated gh).",
                         {"repo": {"type": "string"}}, []),
}
