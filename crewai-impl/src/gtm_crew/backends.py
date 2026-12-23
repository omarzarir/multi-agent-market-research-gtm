"""Tool backends: STUB (Phase 6, MOCK data) or MCP (Phase 7, real search via the shared server).

The Flow only talks to a backend, so swapping stub for MCP changes no agent prompt.

MCP backend: CrewAI connects to the MCP server itself (``mcps=[MCPServerHTTP(...)]``).
Two global CrewAI tool hooks sit around every MCP call:
  * before: count the call and BLOCK search-type calls that would push the run past
    ``max_searches`` real search queries (a call can cost 1 to 3 queries, see
    ``sourcepolicy.search_cost``); a blocked call never reaches SerpAPI;
  * after: record every ``save_research_evidence`` result, so the evidence list is rebuilt
    from what the server really stored, never from the agent's own summary.
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from typing import Any, Iterator

from crewai.mcp import MCPServerHTTP

from .schemas import Evidence
from .sourcepolicy import host_of, search_cost
from .tools_stub import EvidenceStore, build_stub_tools

# Tools that cost a SerpAPI search. retrieve_source_content / validate_source_url fetch pages
# directly and save_research_evidence only writes to SQLite, so they are not counted.
SEARCH_TOOLS = ("search_market_information", "search_competitors",
                "get_competitor_information", "collect_pricing_information")
ALL_TOOLS = SEARCH_TOOLS + ("retrieve_source_content", "validate_source_url",
                            "save_research_evidence")
EV_RE = re.compile(r"EV-[0-9A-F]{10}")


def base_tool_name(name: str) -> str:
    """CrewAI prefixes MCP tools (mcp_127_0_0_1:8001_mcp_<tool>); recover <tool>."""
    for base in ALL_TOOLS:
        if name == base or name.endswith("_" + base):
            return base
    return ""


class StubBackend:
    label = "STUB"

    def __init__(self, max_searches: int) -> None:
        self.store = EvidenceStore(max_searches)

    def preflight(self) -> None:
        return None

    def tools(self) -> list:
        return build_stub_tools(self.store)

    def mcps(self) -> list:
        return []

    def configure_official(self, official: dict) -> None:
        return None   # stub tools have no per-site lookup, so there is nothing to reserve

    @contextmanager
    def active(self) -> Iterator[None]:
        yield


class McpBackend:
    label = "MCP"

    def __init__(self, max_searches: int, url: str = "http://127.0.0.1:8001/mcp") -> None:
        self.store = EvidenceStore(max_searches)
        self.url = url

    def preflight(self) -> None:
        import httpx
        try:
            httpx.get(self.url, timeout=5)  # any HTTP answer (even 405/406) means it is up
        except httpx.HTTPError as exc:
            raise RuntimeError(
                f"MCP server not reachable at {self.url} ({type(exc).__name__}). "
                "Start it in another window: cd mcp-server && uv run gtm-mcp") from exc

    def tools(self) -> list:
        return []

    def mcps(self) -> list:
        return [MCPServerHTTP(url=self.url, streamable=True, cache_tools_list=True)]

    # ------------------------------------------------------------------ hooks
    def _before(self, ctx: Any) -> bool | None:
        base = base_tool_name(ctx.tool_name)
        if not base:
            return None
        self.store.count(base)
        if base in SEARCH_TOOLS:
            inp = ctx.tool_input or {}
            covers = ""
            if base in ("collect_pricing_information", "get_competitor_information"):
                covers = self.store.official_match(host_of(str(inp.get("website", ""))))
            if not self.store.try_search(search_cost(base, inp), covers):
                return False  # blocked: never reaches the MCP server or SerpAPI
        return None

    def configure_official(self, official: dict) -> None:
        self.store.configure_official({host_of(d) for d in official.values()})

    def _after(self, ctx: Any) -> None:
        if base_tool_name(ctx.tool_name) != "save_research_evidence":
            return None
        raw = str(ctx.tool_result or "")
        try:
            out = json.loads(raw)
            eid, tier = out["evidence_id"], out.get("quality_tier", "unknown")
        except (ValueError, KeyError, TypeError):
            m = EV_RE.search(raw)  # tolerate a wrapped or non-JSON result
            if not m:
                return None
            eid, tier = m.group(0), "unknown"
        i = ctx.tool_input or {}
        self.store.record(Evidence(
            evidence_id=eid, claim=str(i.get("claim", "")), source_url=str(i.get("url", "")),
            quote=str(i.get("quote", ""))[:300], title=str(i.get("title", "")),
            published_date=str(i.get("published_date", "")), quality_tier=tier))
        return None

    @contextmanager
    def active(self) -> Iterator[None]:
        from crewai.hooks import (register_after_tool_call_hook, register_before_tool_call_hook,
                                  unregister_after_tool_call_hook,
                                  unregister_before_tool_call_hook)
        register_before_tool_call_hook(self._before)
        register_after_tool_call_hook(self._after)
        try:
            yield
        finally:
            unregister_before_tool_call_hook(self._before)
            unregister_after_tool_call_hook(self._after)
