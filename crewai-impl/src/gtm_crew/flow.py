"""The CrewAI Flow: validate -> plan -> research -> analyze -> strategize -> gate."""
from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crewai.flow.flow import Flow, listen, start
from pydantic import BaseModel, Field

from .crews import (build_analyst_crew, build_planner_crew, build_research_crew,
                    build_strategy_crew)
from .schemas import (Analysis, Brief, Evidence, Limits, Plan, ResearchSummary, Strategy,
                      check_citations)
from .tools_stub import EvidenceStore, build_stub_tools

DATA_LABEL = "SAMPLE BRIEF - fictional product used for testing"


class GTMState(BaseModel):
    brief: dict = Field(default_factory=dict)
    limits: dict = Field(default_factory=dict)
    data_label: str = ""
    run_id: str = ""
    started_at: str = ""
    t0: float = 0.0
    plan: dict = Field(default_factory=dict)
    research_summary: dict = Field(default_factory=dict)
    evidence: list[dict] = Field(default_factory=list)
    research_check: dict = Field(default_factory=dict)
    analysis: dict = Field(default_factory=dict)
    strategy: dict = Field(default_factory=dict)
    report: dict = Field(default_factory=dict)


class GTMFlow(Flow[GTMState]):
    """llm and the tool provider are injected, so tests can use a fake model and
    Phase 7 can swap the stub tools for the MCP server."""

    def __init__(self, llm: Any, tool_factory=None, out_dir: str | Path = "output/runs",
                 **kw: Any) -> None:
        super().__init__(**kw)
        self._llm = llm
        self._tool_factory = tool_factory or build_stub_tools
        self._out_dir = Path(out_dir)
        self._store: EvidenceStore | None = None

    # ----------------------------------------------------------- 1 validate
    @start()
    def validate_brief(self) -> str:
        brief = Brief(**self.state.brief)  # raises a clear error if fields are missing
        limits = Limits(**self.state.limits)
        self.state.limits = limits.model_dump()
        self.state.run_id = f"run-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{secrets.token_hex(2)}"
        self.state.started_at = datetime.now(timezone.utc).isoformat()
        self.state.t0 = time.monotonic()
        self._store = EvidenceStore(max_searches=limits.max_searches)
        return brief.company_name

    # ----------------------------------------------------------- 2 plan
    @listen(validate_brief)
    def plan(self) -> None:
        brief, limits = Brief(**self.state.brief), Limits(**self.state.limits)
        result = build_planner_crew(self._llm, brief, limits).kickoff()
        plan = result.pydantic
        if not isinstance(plan, Plan) or not plan.research_questions:
            raise ValueError("Head Planner returned no research questions")
        self.state.plan = plan.model_dump()

    # ----------------------------------------------------------- 3 research
    @listen(plan)
    def research(self) -> None:
        brief, limits = Brief(**self.state.brief), Limits(**self.state.limits)
        plan = Plan(**self.state.plan)
        tools = self._tool_factory(self._store)
        result = build_research_crew(self._llm, brief, plan, limits, self.state.run_id,
                                     tools).kickoff()
        summary = result.pydantic if isinstance(result.pydantic, ResearchSummary) else ResearchSummary()
        # Evidence = what the save tool REALLY stored, not what the agent claims.
        saved = {e.evidence_id for e in self._store.items}
        if not saved:
            raise ValueError("Research produced no saved evidence")
        self.state.evidence = [e.model_dump() for e in self._store.items]
        self.state.research_summary = summary.model_dump()
        self.state.research_check = {
            "tool_calls": dict(self._store.tool_calls),
            "search_calls": self._store.search_calls,
            "refused_searches": self._store.refused_searches,
            "reported_not_saved": sorted(set(summary.saved_evidence_ids) - saved),
        }

    # ----------------------------------------------------------- 4 analyze
    @listen(research)
    def analyze(self) -> None:
        brief = Brief(**self.state.brief)
        evidence = [Evidence(**e) for e in self.state.evidence]
        result = build_analyst_crew(self._llm, brief, evidence).kickoff()
        if not isinstance(result.pydantic, Analysis):
            raise ValueError("Analyst Agent returned no valid Analysis")
        self.state.analysis = result.pydantic.model_dump()

    # ----------------------------------------------------------- 5 strategize
    @listen(analyze)
    def strategize(self) -> None:
        brief = Brief(**self.state.brief)
        evidence = [Evidence(**e) for e in self.state.evidence]
        result = build_strategy_crew(self._llm, brief, Analysis(**self.state.analysis),
                                     evidence).kickoff()
        if not isinstance(result.pydantic, Strategy):
            raise ValueError("Strategy Agent returned no valid Strategy")
        self.state.strategy = result.pydantic.model_dump()

    # ----------------------------------------------------------- 6 gate
    @listen(strategize)
    def final_gate(self) -> dict:
        s = self.state
        known = {e["evidence_id"] for e in s.evidence}
        a = check_citations(s.analysis, known)
        t = check_citations(s.strategy, known)
        claims = a["claims"] + t["claims"]
        uncited = a["uncited"] + t["uncited"]
        unresolved = sorted(set(a["unresolved_ids"]) | set(t["unresolved_ids"]))
        rate = (claims - uncited) / claims if claims else 0.0

        issues: list[str] = []
        if unresolved:
            issues.append("Unresolved evidence IDs (cited but not saved): " + ", ".join(unresolved))
        if rate < 0.9:
            issues.append(f"Citation rate {round(rate * 100)}% is below the 90% requirement")

        tiers = {"primary": 0, "top_tier": 0, "secondary": 0, "unknown": 0}
        for e in s.evidence:
            tiers[e["quality_tier"]] = tiers.get(e["quality_tier"], 0) + 1
        strong = tiers["primary"] + tiers["top_tier"]
        limit = s.limits["max_searches"]
        rc = s.research_check

        warnings: list[str] = []
        if s.data_label:
            warnings.append(s.data_label)
        if rc.get("reported_not_saved"):
            warnings.append("Research Agent reported evidence ids that were never saved: "
                            + ", ".join(rc["reported_not_saved"]))
        if rc.get("refused_searches"):
            warnings.append(f"{rc['refused_searches']} search call(s) refused by the budget guard")

        report = {
            "run_id": s.run_id,
            "implementation": "B (CrewAI)",
            "status": "needs_review" if issues else "completed",
            "data_label": s.data_label,
            "warnings": warnings,
            "validation": {
                "passed": not issues, "issues": issues,
                "stats": {
                    "claims": claims, "uncited": uncited, "citation_rate": round(rate, 3),
                    "unresolved_ids": len(unresolved), "evidence_items": len(s.evidence),
                    "evidence_tiers": tiers,
                    "strong_source_share": round(strong / len(s.evidence), 3) if s.evidence else 0,
                },
            },
            "research": {**rc, "search_limit": limit,
                         "gaps": s.research_summary.get("gaps", []),
                         "notes": s.research_summary.get("notes", "")},
            "latency_seconds": round(time.monotonic() - s.t0, 1),
            "brief": s.brief, "plan": s.plan, "evidence": s.evidence,
            "analysis": s.analysis, "strategy": s.strategy,
        }
        s.report = report
        self._out_dir.mkdir(parents=True, exist_ok=True)
        (self._out_dir / f"{s.run_id}.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
