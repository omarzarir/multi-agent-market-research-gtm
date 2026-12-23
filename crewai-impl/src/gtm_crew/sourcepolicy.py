"""Source policy: official domains and search-cost accounting (Phase 10b).

* ``apply_official_domains``: the user names each competitor's OFFICIAL domain in the input.
  A saved evidence item whose host is that domain (or a subdomain) is re-tiered ``primary``,
  because the MCP server's save tool cannot know the competitor's domain. Every change is
  recorded in the report (``source_policy``), so nothing is hidden. Look-alike hosts such as
  ``notzoho.com`` or ``zoho.com.evil.io`` do NOT match.
* ``search_cost``: the number of real SerpAPI queries one MCP call can use (worst case; the
  server cache may make it cheaper). The budget counts queries, not calls.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


def host_of(url: str) -> str:
    try:
        host = (urlparse(url if "//" in url else "//" + url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def parse_official_domains(raw: str) -> dict[str, str]:
    """'Zoho Books=zoho.com,Vyapar=vyaparapp.in' -> {'Zoho Books': 'zoho.com', ...}"""
    out: dict[str, str] = {}
    for part in raw.split(","):
        if "=" in part:
            name, dom = part.split("=", 1)
            dom = host_of(dom.strip())
            if name.strip() and dom:
                out[name.strip()] = dom
    return out


def _on_domain(host: str, domain: str) -> bool:
    return bool(host) and (host == domain or host.endswith("." + domain))


def apply_official_domains(evidence: list[dict], official: dict[str, str]
                           ) -> tuple[list[dict], list[dict]]:
    """Return (evidence with tiers applied, list of changes)."""
    domains = {host_of(d): name for name, d in official.items() if host_of(d)}
    changes: list[dict] = []
    out: list[dict] = []
    for e in evidence:
        e = dict(e)
        host = host_of(e.get("source_url", ""))
        for dom, name in domains.items():
            if _on_domain(host, dom) and e.get("quality_tier") != "primary":
                changes.append({"evidence_id": e["evidence_id"], "from": e.get("quality_tier"),
                                "to": "primary", "domain": dom, "competitor": name})
                e["quality_tier"] = "primary"
                break
        out.append(e)
    return out, changes


def search_cost(tool: str, tool_input: dict[str, Any] | None) -> int:
    """Worst-case SerpAPI queries for one call of an MCP search tool."""
    i = tool_input or {}
    if tool == "search_competitors":
        return 1 + bool(str(i.get("industry", "")).strip()) \
                 + bool(i.get("known_competitors"))
    if tool in ("get_competitor_information", "collect_pricing_information"):
        return 1 + bool(str(i.get("website", "")).strip())
    return 1
