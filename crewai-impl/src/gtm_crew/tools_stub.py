"""STUB tools for Phase 6. Everything they return is MOCK data.

They have the same names and input fields as the real MCP tools, so
Phase 7 can swap them for the MCP server without changing agent prompts.
They also enforce a hard search budget, so a model that ignores the
instruction cannot spend more than ``max_searches``.
"""
from __future__ import annotations

import hashlib
import json
import threading
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field

from .schemas import Evidence

MOCK_LABEL = "MOCK DATA - not real search results"


class EvidenceStore:
    """Holds the evidence that was REALLY saved through the save tool."""

    def __init__(self, max_searches: int = 6) -> None:
        self.max_searches = max_searches
        self.search_calls = 0
        self.refused_searches = 0
        self.tool_calls: dict[str, int] = {}
        self.items: list[Evidence] = []
        self._lock = threading.Lock()
        self.official: set[str] = set()       # official competitor hosts (see configure_official)
        self.covered: set[str] = set()        # official hosts already looked up
        self.reserve_per_site = 2             # one lookup with website=... costs 2 queries
        self.refused_by_reserve = 0

    def configure_official(self, hosts: "set[str] | list[str]") -> None:
        """Reserve search budget for the official sites, so generic searches cannot use it up."""
        with self._lock:
            self.official = {h for h in hosts if h}

    def official_match(self, host: str) -> str:
        """The official host that ``host`` is (or is a subdomain of), else ''."""
        for h in self.official:
            if host == h or host.endswith("." + h):
                return h
        return ""

    def _reserved_now(self) -> int:
        # keep at least 2 queries for generic searches (market size, customer pain points)
        uncovered = len(self.official - self.covered)
        return min(self.reserve_per_site * uncovered, max(self.max_searches - 2, 0))

    def count(self, tool: str) -> None:
        with self._lock:
            self.tool_calls[tool] = self.tool_calls.get(tool, 0) + 1

    def try_search(self, cost: int = 1, covers: str = "") -> bool:
        """Spend ``cost`` real search queries, or refuse if that would exceed the budget.

        A generic search must also leave the reserve for official sites not looked up yet;
        a lookup that ``covers`` an official site may use that reserve."""
        with self._lock:
            reserve = 0 if covers else self._reserved_now()
            if self.search_calls + cost + reserve > self.max_searches:
                self.refused_searches += 1
                if self.search_calls + cost <= self.max_searches:
                    self.refused_by_reserve += 1      # refused only because of the reserve
                return False
            self.search_calls += cost
            if covers:
                self.covered.add(covers)
            return True

    def record(self, ev: Evidence) -> None:
        """Store an item whose id and tier were issued by a real backend (MCP)."""
        with self._lock:
            if all(e.evidence_id != ev.evidence_id for e in self.items):
                self.items.append(ev)

    def save(self, **kw: Any) -> Evidence:
        with self._lock:
            digest = hashlib.sha1(
                f"{kw['run_id']}|{kw['url']}|{kw['claim']}".encode()
            ).hexdigest()[:10].upper()
            ev = Evidence(
                evidence_id=f"EV-{digest}",
                claim=kw["claim"],
                source_url=kw["url"],
                quote=kw.get("quote", ""),
                title=kw.get("title", ""),
                published_date=kw.get("published_date", ""),
                quality_tier="unknown",  # a stub cannot judge source quality
            )
            if all(e.evidence_id != ev.evidence_id for e in self.items):
                self.items.append(ev)
            return ev


class SearchInput(BaseModel):
    query: str = Field(description="Focused web search query")
    location: str = Field(default="", description="Geography, e.g. 'India'. Empty if not needed")


class SaveInput(BaseModel):
    run_id: str = Field(description="The RUN_ID you were given")
    url: str = Field(description="Exact source URL copied from a tool result")
    claim: str = Field(description="One sentence finding supported by the source")
    quote: str = Field(default="", description="Exact quote from the source, max 300 chars")
    title: str = Field(default="", description="Page title, only if given")
    published_date: str = Field(default="", description="Date, only if given")


class StubSearchTool(BaseTool):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    name: str = "search_market_information"
    description: str = (
        "Web search for market facts. Returns up to 3 results with url, title and snippet. "
        "STUB: returns MOCK data. Counts against the search budget."
    )
    args_schema: type[BaseModel] = SearchInput
    store: Any = None

    def _run(self, query: str, location: str = "") -> str:
        self.store.count(self.name)
        if not self.store.try_search():
            return json.dumps({"error": "SEARCH_BUDGET_EXHAUSTED",
                               "message": "No searches left. Save evidence and finish."})
        results = [
            {
                "url": f"https://mock.example/{abs(hash((query, i))) % 10_000}/report-{i}",
                "title": f"MOCK result {i} for: {query[:60]}",
                "snippet": f"MOCK snippet {i}. Invented text about '{query[:60]}'.",
            }
            for i in (1, 2, 3)
        ]
        return json.dumps({"data_label": MOCK_LABEL, "query": query, "results": results})


class StubSaveEvidenceTool(BaseTool):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    name: str = "save_research_evidence"
    description: str = (
        "Save ONE finding as an evidence item. Returns its evidence_id. "
        "Only cite evidence_ids returned by this tool."
    )
    args_schema: type[BaseModel] = SaveInput
    store: Any = None

    def _run(self, run_id: str, url: str, claim: str, quote: str = "",
             title: str = "", published_date: str = "") -> str:
        self.store.count(self.name)
        ev = self.store.save(run_id=run_id, url=url, claim=claim, quote=quote[:300],
                             title=title, published_date=published_date)
        return json.dumps({"saved": True, "evidence_id": ev.evidence_id,
                           "quality_tier": ev.quality_tier, "data_label": MOCK_LABEL})


def build_stub_tools(store: EvidenceStore) -> list[BaseTool]:
    return [StubSearchTool(store=store), StubSaveEvidenceTool(store=store)]
