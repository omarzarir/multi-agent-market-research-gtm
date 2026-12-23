"""GTM research MCP server (MCP Python SDK v2, Streamable HTTP)."""

from __future__ import annotations

import logging
import time
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .config import Settings, configure_logging, get_settings
from .db import Database, make_key, utc_now
from .schemas import DateRange, SearchOutput, SearchResultItem
from .serpapi_client import SerpApiError, check_search_cap, serpapi_search
from .sources import classify_domain, domain_of

log = logging.getLogger("gtm_mcp.server")

mcp = MCPServer(
    "gtm-research",
    title="GTM Market Research MCP Server",
    version="0.1.0",
    instructions=(
        "Research tools for market research and go-to-market planning. "
        "Every finding must be traceable to a source URL. Never invent facts, "
        "prices or statistics; if a tool returns nothing, say so."
    ),
)

_db: Database | None = None


def get_db(settings: Settings | None = None) -> Database:
    global _db
    if _db is None:
        _db = Database((settings or get_settings()).resolved_db_path)
    return _db


@mcp.tool(
    title="Search market information",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True),
)
async def search_market_information(
    query: Annotated[str, Field(min_length=3, max_length=300,
                                description="Search query about a market, trend or statistic")],
    num_results: Annotated[int, Field(ge=1, le=10, description="Results to return")] = 5,
    date_range: Annotated[DateRange, Field(description="Recency filter")] = "any",
    location: Annotated[str, Field(max_length=100,
                                          description="Geography, e.g. 'India'")] = "",
) -> SearchOutput:
    """Search the web (via SerpAPI) for market information and return cited results.

    Each result carries its URL, domain, snippet, publication date when the search
    engine reports one, and a source-quality tier. Results are cached.
    """
    settings = get_settings()
    db = get_db(settings)
    key = make_key("serpapi", query.strip().lower(), str(num_results),
                   date_range, (location or "").lower())

    cached = db.cache_get(key, settings.cache_ttl_seconds)
    if cached is not None:
        log.info("search_market_information cache hit query=%r", query)
        db.log_usage(tool="search_market_information", provider="cache", ok=True, latency_ms=0)
        return SearchOutput(**{**cached, "cached": True})

    try:
        check_search_cap(settings, db)
    except SerpApiError as exc:
        raise ToolError(str(exc)) from exc
    try:
        organic, latency_ms = await serpapi_search(
            settings, query=query, num_results=num_results,
            date_range=date_range, location=location or None,
        )
    except SerpApiError as exc:
        db.log_usage(tool="search_market_information", provider="serpapi", ok=False, latency_ms=0)
        log.error("search_market_information failed: %s", exc)
        raise ToolError(str(exc)) from exc

    results: list[SearchResultItem] = []
    for item in organic[:num_results]:
        url = item.get("link")
        if not url:
            continue
        host = domain_of(url)
        results.append(SearchResultItem(
            position=int(item.get("position", len(results) + 1)),
            title=str(item.get("title", ""))[:300],
            url=url,
            snippet=str(item.get("snippet", ""))[:600],
            domain=host,
            published_date=item.get("date"),
            quality_tier=classify_domain(host),
        ))

    out = SearchOutput(query=query, results=results, retrieved_at=utc_now(), cached=False)
    db.cache_put(key, "search", out.model_dump())
    db.log_usage(tool="search_market_information", provider="serpapi", ok=True,
                 latency_ms=latency_ms, est_cost_usd=settings.serpapi_cost_per_search_usd)
    log.info("search_market_information ok results=%d latency_ms=%d", len(results), latency_ms)
    return out


from . import tools  # noqa: E402,F401  (registers tools 2-7)


def main() -> None:
    settings = get_settings()
    configure_logging()
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs full URLs
    log.info("starting gtm-research MCP server on http://%s:%d/mcp",
             settings.mcp_host, settings.mcp_port)
    mcp.run(
        transport="streamable-http",
        host=settings.mcp_host,
        port=settings.mcp_port,
        json_response=True,
        stateless_http=True,
    )


if __name__ == "__main__":
    main()
