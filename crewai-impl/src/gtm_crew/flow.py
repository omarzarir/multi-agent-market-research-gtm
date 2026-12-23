"""The CrewAI Flow: validate -> plan -> research -> analyze -> strategize -> gate."""
from __future__ import annotations

import json
import secrets
import sys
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
from .backends import StubBackend
from .retry import is_transient, short_error, waits_from_env
from .sourcepolicy import apply_official_domains, host_of
from .telemetry import RunLog, Telemetry, llm_usage, usage_delta


class _NullLog:
    def event(self, *_a: Any, **_k: Any) -> None:
        pass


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
    retries: list[dict] = Field(default_factory=list)
    official_domains: dict = Field(default_factory=dict)
    reclassified: list[dict] = Field(default_factory=list)


class GTMFlow(Flow[GTMState]):
    """llm and the tool provider are injected, so tests can use a fake model and
    Phase 7 can swap the stub tools for the MCP server."""

    def __init__(self, llm: Any, backend_factory=None, out_dir: str | Path = "output/runs",
                 retry_waits: tuple[int, ...] | None = None, sleep=time.sleep,
                 **kw: Any) -> None:
        super().__init__(**kw)
        self._retry_waits = waits_from_env() if retry_waits is None else tuple(retry_waits)
        self._sleep = sleep
        self._llm = llm
        self._backend_factory = backend_factory or StubBackend  # called with (max_searches)
        self._out_dir = Path(out_dir)
        self._backend: Any = None
        self._tel = Telemetry()
        self._log = _NullLog()  # replaced by a real RunLog once the run id exists

    # ----------------------------------------------------------- retry helper
    def _kickoff(self, label: str, make_crew):
        """Run a crew; retry TRANSIENT provider errors (503, 429) after a wait.

        ``make_crew`` builds a fresh crew on every attempt. The search budget and the saved
        evidence live in the backend store, so a retry can never exceed the run-wide budget.
        Every step is timed and logged (start, retries, end or failure) in the run log.
        """
        attempt = 0
        t_step = time.monotonic()
        usage0 = llm_usage(self._llm)
        self._log.event("step_start", step=label)
        while True:
            try:
                result = make_crew().kickoff()
                rec = self._tel.add_step(label, time.monotonic() - t_step, attempt + 1,
                                         usage_delta(llm_usage(self._llm), usage0))
                self._log.event("step_end", **rec)
                return result
            except Exception as exc:  # noqa: BLE001
                if not is_transient(exc) or attempt >= len(self._retry_waits):
                    self._log.event("step_failed", step=label, attempts=attempt + 1,
                                    seconds=round(time.monotonic() - t_step, 2),
                                    error=short_error(exc),
                                    transient=is_transient(exc),
                                    tokens=usage_delta(llm_usage(self._llm), usage0))
                    raise
                wait = self._retry_waits[attempt]
                attempt += 1
                self.state.retries.append({"step": label, "attempt": attempt,
                                           "wait_s": wait, "error": short_error(exc)})
                self._log.event("retry", step=label, attempt=attempt, wait_s=wait,
                                error=short_error(exc))
                print(f"[retry] {label}: transient error, retry {attempt}/"
                      f"{len(self._retry_waits)} in {wait}s ({short_error(exc)[:90]})",
                      file=sys.stderr, flush=True)
                self._sleep(wait)

    def _reject(self, label: str, message: str, **extra: Any):
        """A step finished but its output is unusable: log it, then stop the run."""
        self._log.event("step_failed", step=label, reason="invalid_output", error=message,
                        transient=False, **extra)
        raise ValueError(message)

    # ----------------------------------------------------------- 1 validate
    @start()
    def validate_brief(self) -> str:
        brief = Brief(**self.state.brief)  # raises a clear error if fields are missing
        limits = Limits(**self.state.limits)
        self.state.limits = limits.model_dump()
        self.state.run_id = f"run-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{secrets.token_hex(2)}"
        self.state.started_at = datetime.now(timezone.utc).isoformat()
        self.state.t0 = time.monotonic()
        self._log = RunLog(self._out_dir.parent / "logs" / f"{self.state.run_id}.jsonl")
        self._log.event("run_start", run_id=self.state.run_id, company=brief.company_name,
                        max_searches=limits.max_searches,
                        model=str(getattr(self._llm, "model", "unknown")))
        self._backend = self._backend_factory(limits.max_searches)
        self._backend.configure_official(self.state.official_domains)
        try:
            self._backend.preflight()  # fail early, with a clear message, if MCP is down
        except Exception as exc:  # noqa: BLE001
            self._log.event("preflight_failed", error=short_error(exc))
            raise
        return brief.company_name

    # ----------------------------------------------------------- 2 plan
    @listen(validate_brief)
    def plan(self) -> None:
        brief, limits = Brief(**self.state.brief), Limits(**self.state.limits)
        result = self._kickoff("plan", lambda: build_planner_crew(self._llm, brief, limits))
        plan = result.pydantic
        if not isinstance(plan, Plan) or not plan.research_questions:
            self._reject("plan", "Head Planner returned no research questions")
        self.state.plan = plan.model_dump()

    # ----------------------------------------------------------- 3 research
    @listen(plan)
    def research(self) -> None:
        brief, limits = Brief(**self.state.brief), Limits(**self.state.limits)
        plan = Plan(**self.state.plan)
        store = self._backend.store

        def make_crew():
            progress = ""
            if store.items or store.search_calls:
                ids = ", ".join(e.evidence_id for e in store.items) or "none"
                progress = (f"PROGRESS FROM AN EARLIER ATTEMPT: {len(store.items)} evidence items "
                            f"are already saved ({ids}) and {store.search_calls} of "
                            f"{limits.max_searches} searches are already used. Do not repeat "
                            "those searches. Continue with the unanswered questions, then give "
                            "the final answer listing ALL saved evidence ids.\n")
            return build_research_crew(self._llm, brief, plan, limits, self.state.run_id,
                                       self._backend.tools(), self._backend.mcps(), progress,
                                       self.state.official_domains)

        with self._backend.active():
            result = self._kickoff("research", make_crew)
        summary = result.pydantic if isinstance(result.pydantic, ResearchSummary) else ResearchSummary()
        # Evidence = what the save tool REALLY stored, not what the agent claims.
        saved = {e.evidence_id for e in store.items}
        if not saved:
            self._reject("research", "Research produced no saved evidence",
                         search_calls=store.search_calls, refused=store.refused_searches)
        evidence, changes = apply_official_domains([e.model_dump() for e in store.items],
                                                   self.state.official_domains)
        self.state.evidence = evidence
        self.state.reclassified = changes
        if changes:
            self._log.event("source_policy", reclassified=changes)
        self.state.research_summary = summary.model_dump()
        self.state.research_check = {
            "tool_calls": dict(store.tool_calls),
            "search_calls": store.search_calls,
            "refused_searches": store.refused_searches,
            "refused_by_reserve": store.refused_by_reserve,
            "official_covered": sorted(store.covered),
            "reported_not_saved": sorted(set(summary.saved_evidence_ids) - saved),
        }

    # ----------------------------------------------------------- 4 analyze
    @listen(research)
    def analyze(self) -> None:
        brief = Brief(**self.state.brief)
        evidence = [Evidence(**e) for e in self.state.evidence]
        result = self._kickoff("analyze", lambda: build_analyst_crew(self._llm, brief, evidence))
        if not isinstance(result.pydantic, Analysis):
            self._reject("analyze", "Analyst Agent returned no valid Analysis")
        self.state.analysis = result.pydantic.model_dump()

    # ----------------------------------------------------------- 5 strategize
    @listen(analyze)
    def strategize(self) -> None:
        brief = Brief(**self.state.brief)
        evidence = [Evidence(**e) for e in self.state.evidence]
        analysis = Analysis(**self.state.analysis)
        result = self._kickoff("strategize",
                               lambda: build_strategy_crew(self._llm, brief, analysis, evidence))
        if not isinstance(result.pydantic, Strategy):
            self._reject("strategize", "Strategy Agent returned no valid Strategy")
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
        if self._backend.label == "STUB":
            warnings.append("Evidence is MOCK data from stub tools.")
        if rc.get("reported_not_saved"):
            warnings.append("Research Agent reported evidence ids that were never saved: "
                            + ", ".join(rc["reported_not_saved"]))
        if s.retries:
            warnings.append(f"{len(s.retries)} transient LLM error(s) were retried "
                            f"(steps: {', '.join(sorted({r['step'] for r in s.retries}))})")
        if s.reclassified:
            warnings.append(f"{len(s.reclassified)} evidence item(s) were re-tiered 'primary' "
                            "because they are on official domains given in the input")
        missing = sorted(set(host_of(d) for d in s.official_domains.values())
                         - set(rc.get("official_covered", [])))
        if s.official_domains and missing and self._backend.label == "MCP":
            warnings.append("No lookup of the official site(s) of: " + ", ".join(missing)
                            + " (their own pages are missing from the evidence)")
        if rc.get("refused_searches"):
            warnings.append(f"{rc['refused_searches']} search call(s) refused by the budget guard")

        report = {
            "run_id": s.run_id,
            "implementation": "B (CrewAI)",
            "evidence_source": self._backend.label,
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
            "source_policy": {"official_domains": s.official_domains,
                              "reclassified": s.reclassified},
            "research": {**rc, "search_limit": limit,
                         "gaps": s.research_summary.get("gaps", []),
                         "notes": s.research_summary.get("notes", "")},
            "llm_retries": s.retries,
            "latency_seconds": round(time.monotonic() - s.t0, 1),
            "step_timings": self._tel.steps,
            "cost": self._tel.cost(rc.get("search_calls", 0)),
            "log_file": str(self._log.path) if hasattr(self._log, "path") else "",
            "brief": s.brief, "plan": s.plan, "evidence": s.evidence,
            "analysis": s.analysis, "strategy": s.strategy,
        }
        s.report = report
        self._log.event("run_end", status=report["status"], seconds=report["latency_seconds"],
                        claims=claims, uncited=uncited, evidence=len(s.evidence),
                        searches=rc.get("search_calls", 0), retries=len(s.retries),
                        total_tokens=self._tel.totals["total_tokens"])
        self._out_dir.mkdir(parents=True, exist_ok=True)
        (self._out_dir / f"{s.run_id}.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
