"""Scripted offline model for tests and a free demo run (--fake-llm).

It is NOT an AI: it replays a fixed script per agent role so the Flow, the
tools, the budget guard and the citation gate can be tested without any API key.
Anything it produces is MOCK content.
"""
from __future__ import annotations

import json
import re
from typing import Any

from crewai.llms.base_llm import BaseLLM

EV_RE = re.compile(r"EV-[0-9A-F]{10}")


def _text(messages: Any) -> list[tuple[str, str]]:
    if isinstance(messages, str):
        return [("user", messages)]
    return [(m.get("role", ""), str(m.get("content", ""))) for m in messages]


class FakeLLM(BaseLLM):
    llm_type: str = "fake"
    extra_searches: int = 2      # searches beyond the budget, to exercise the guard
    uncited_claims: int = 0      # claims left without evidence ids
    bad_evidence_id: bool = False  # cite an id that was never saved

    def __init__(self, extra_searches: int = 2, uncited_claims: int = 0,
                 bad_evidence_id: bool = False) -> None:
        super().__init__(model="fake-llm")
        self.extra_searches = extra_searches
        self.uncited_claims = uncited_claims
        self.bad_evidence_id = bad_evidence_id

    def supports_function_calling(self) -> bool:  # force the text (ReAct) format
        return False

    # ------------------------------------------------------------------
    def call(self, messages, tools=None, callbacks=None, available_functions=None,
             from_task=None, from_agent=None, response_model=None):
        msgs = _text(messages)
        system = msgs[0][1] if msgs else ""
        full = "\n".join(t for _, t in msgs)
        if "You are Head Planner" in system:
            return self._final(self._plan())
        if "You are Research Agent" in system:
            return self._research(msgs, full, system)
        if "You are Analyst Agent" in system:
            return self._final(self._analysis(full))
        if "You are Strategy Agent" in system:
            return self._final(self._strategy(full))
        raise RuntimeError(f"FakeLLM does not know this agent: {system[:80]!r}")

    @staticmethod
    def _final(obj: Any) -> str:
        return "Thought: I now know the final answer\nFinal Answer: " + json.dumps(obj)

    # ------------------------------------------------------------------ planner
    @staticmethod
    def _plan() -> dict:
        qs = [("Q1", "What is the market size and growth for mobile billing apps for small retailers in India?", "high"),
              ("Q2", "What pain points do small Indian retailers report about GST invoicing?", "high"),
              ("Q3", "How do Zoho Books and Vyapar price their plans?", "high"),
              ("Q4", "What are the strengths and weaknesses of the main competitors?", "medium"),
              ("Q5", "Which channels reach small retailers most cost-effectively?", "medium")]
        return {"research_questions": [{"id": i, "question": q, "priority": p} for i, q, p in qs],
                "analysis_goals": ["Competitor table", "Pricing matrix", "SWOT", "4P/7P"],
                "deliverables": ["Evidence set", "Analysis", "90-day GTM plan"]}

    # ------------------------------------------------------------------ research
    @staticmethod
    def _tool_name(system: str, base: str) -> str:
        """The tool's real name as listed in the agent's system prompt (MCP tools are prefixed)."""
        # other tools' descriptions may mention the plain name, so take the longest match
        found = re.findall(r"([\w.:\-]*%s)\b" % base, system)
        return max(found, key=len) if found else base

    def _research(self, msgs: list[tuple[str, str]], full: str, system: str) -> str:
        run_id = re.search(r"RUN_ID: (\S+)", full).group(1)
        budget = int(re.search(r"MAX_SEARCHES: (\d+)", full).group(1))
        done = sum(1 for r, t in msgs if r == "assistant" and "Action:" in t)
        n_search = budget + self.extra_searches
        n_save = 5
        if done < n_search:
            q = f"mock query {done + 1}"
            name = self._tool_name(system, "search_market_information")
            return (f'Thought: I need data.\nAction: {name}\n'
                    f'Action Input: {json.dumps({"query": q, "location": "India"})}')
        k = done - n_search
        if k < n_save:
            args = {"run_id": run_id, "url": f"https://mock.example/finding-{k + 1}",
                    "claim": f"MOCK finding {k + 1}: invented fact for testing.",
                    "quote": f"MOCK quote {k + 1}", "title": f"MOCK page {k + 1}"}
            name = self._tool_name(system, "save_research_evidence")
            return (f'Thought: Save this finding.\nAction: {name}\n'
                    f'Action Input: {json.dumps(args)}')
        ids = sorted(set(EV_RE.findall(full)))
        reported = ids + (["EV-0000000000"] if self.bad_evidence_id else [])
        return self._final({"saved_evidence_ids": reported, "gaps": [],
                            "notes": "MOCK research finished."})

    # ------------------------------------------------------------------ analyst
    def _ids(self, full: str) -> list[str]:
        ids = list(dict.fromkeys(EV_RE.findall(full)))
        if not ids:
            raise RuntimeError("FakeLLM found no evidence ids in the prompt")
        return ids

    def _claims(self, ids: list[str], texts: list[str]) -> list[dict]:
        out = []
        for n, t in enumerate(texts):
            cited = [ids[n % len(ids)]]
            if len(out) < self.uncited_claims:
                cited = []
            elif self.bad_evidence_id and n == len(texts) - 1:
                cited = ["EV-FFFFFFFFFF"]
            out.append({"text": f"MOCK: {t}", "evidence_ids": cited})
        return out

    def _analysis(self, full: str) -> dict:
        ids = self._ids(full)
        c = lambda *t: self._claims(ids, list(t))  # noqa: E731
        return {
            "market_summary": c("The market is growing.", "GST compliance drives adoption."),
            "competitors": [
                {"name": "Zoho Books", "positioning": "Full accounting suite", "evidence_ids": [ids[0]],
                 "strengths": c("Broad feature set"), "weaknesses": c("Complex for tiny shops")},
                {"name": "Vyapar", "positioning": "Mobile-first billing", "evidence_ids": [ids[-1]],
                 "strengths": c("Simple mobile UX"), "weaknesses": c("Limited integrations")}],
            "pricing_matrix": [
                {"competitor": "Zoho Books", "plan": "Standard", "price": "MOCK price",
                 "evidence_ids": [ids[0]]},
                {"competitor": "Vyapar", "plan": "Gold", "price": "MOCK price", "evidence_ids": [ids[-1]]}],
            "swot": {"strengths": c("Mobile-first"), "weaknesses": c("New brand"),
                     "opportunities": c("Unserved micro-retailers"), "threats": c("Free tiers")},
            "marketing_mix": {"product": c("Simple GST invoices"), "price": c("Low monthly fee"),
                              "place": c("App stores"), "promotion": c("Retail associations"),
                              "people": c("Local-language support"), "process": c("5-minute onboarding"),
                              "physical_evidence": c("Reviews and demos")},
        }

    # ------------------------------------------------------------------ strategy
    def _strategy(self, full: str) -> dict:
        ids = self._ids(full)
        c = lambda *t: self._claims(ids, list(t))  # noqa: E731
        return {
            "icp": {"description": "MOCK: owner-run retail shop, 1 to 10 staff",
                    "firmographics": c("1 to 10 employees"), "pain_points": c("Manual GST invoicing")},
            "value_proposition": {"text": "MOCK: GST invoices in 30 seconds from your phone.",
                                  "evidence_ids": [ids[0]]},
            "messaging": [{"audience": "Shop owner", "message": "MOCK message", "evidence_ids": [ids[1 % len(ids)]]}],
            "channels": [{"name": "WhatsApp groups", "rationale": "MOCK rationale", "evidence_ids": [ids[0]]}],
            "launch_plan": [
                {"window": "Days 1-30", "objective": "Pilot", "actions": c("Recruit 20 pilot shops")},
                {"window": "Days 31-60", "objective": "Learn", "actions": c("Fix top 5 issues")},
                {"window": "Days 61-90", "objective": "Scale", "actions": c("Referral programme")}],
            "risks": c("Free competitor tiers"),
        }
