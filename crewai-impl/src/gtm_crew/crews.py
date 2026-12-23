"""The four agents and their tasks. One small Crew per step, orchestrated by the Flow."""
from __future__ import annotations

import json
from typing import Any

from crewai import Agent, Crew, Process, Task
from pydantic_core import to_jsonable_python

from .schemas import Analysis, Brief, Evidence, Limits, Plan, ResearchSummary, Strategy

RULES = (
    "Rules: use ONLY the evidence you are given or that tools return. Never invent sources, "
    "URLs, statistics, prices, quotes or evidence IDs. Cite with evidence_ids copied exactly."
)


def _j(obj: Any) -> str:
    return json.dumps(to_jsonable_python(obj), ensure_ascii=False, indent=2)


def _agent(role: str, goal: str, backstory: str, llm: Any, tools: list | None = None,
           max_iter: int = 10, mcps: list | None = None) -> Agent:
    return Agent(
        role=role, goal=goal, backstory=backstory, llm=llm, tools=tools or [],
        mcps=mcps or [],
        allow_delegation=False, verbose=False, max_iter=max_iter, max_retry_limit=1,
        respect_context_window=True,
    )


def _crew(agent: Agent, task: Task) -> Crew:
    return Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)


# ------------------------------------------------------------------ planner
def build_planner_crew(llm: Any, brief: Brief, limits: Limits) -> Crew:
    agent = _agent(
        "Head Planner",
        "Turn a product brief into a focused, answerable market-research plan",
        "A senior market-research lead who writes sharp research questions and never "
        "plans more work than the budget allows.",
        llm,
    )
    task = Task(
        description=(
            "Create a research plan for this brief.\n"
            f"BRIEF:\n{_j(brief)}\n\n"
            f"The researcher may run at most {limits.max_searches} web searches in total, so "
            "write 4 to 6 research questions, each answerable with one or two searches. "
            "Give ids Q1, Q2, ... and a priority (high, medium, low). Cover: market size and "
            "growth, customer pain points, competitor pricing, competitor strengths and "
            "weaknesses, and go-to-market channels. Also list analysis goals and deliverables."
        ),
        expected_output="A Plan with research_questions, analysis_goals and deliverables.",
        agent=agent,
        output_pydantic=Plan,
    )
    return _crew(agent, task)


# ------------------------------------------------------------------ research
def build_research_crew(llm: Any, brief: Brief, plan: Plan, limits: Limits,
                        run_id: str, tools: list, mcps: list | None = None,
                        progress: str = "", official: dict | None = None) -> Crew:
    agent = _agent(
        "Research Agent",
        "Collect verifiable evidence for the research questions using only your tools",
        "A careful web researcher. You report a fact only if it came from a tool result in "
        "this conversation, and you save every finding with save_research_evidence.",
        llm, tools=tools, mcps=mcps, max_iter=30,
    )
    sites = ""
    if official:
        listed = "; ".join(f"{n} = {d}" for n, d in official.items())
        sites = (f"OFFICIAL SITES (given by the user): {listed}\n"
                 "For competitor pricing, plans and strengths, call collect_pricing_information "
                 "or get_competitor_information with website set to the official site: it also "
                 "reads the vendor's own page, which is the best source. Do these FIRST: the "
                 "budget keeps 2 queries per official site in reserve, so a generic search can be "
                 "refused until each official site has been looked up. Prefer an official or "
                 "primary page over a blog or forum when both exist.\n")
    task = Task(
        description=(
            f"RUN_ID: {run_id}\nMAX_SEARCHES: {limits.max_searches}\n"
            f"BRIEF:\n{_j(brief)}\n\nRESEARCH QUESTIONS:\n{_j(plan.research_questions)}\n\n"
            "Procedure:\n"
            "1. Work through the questions, high priority first. Use focused searches. "
            f"Never make more than {limits.max_searches} search-type calls in total.\n"
            "2. For every useful finding call save_research_evidence with: run_id (the RUN_ID), "
            "url (copied exactly from a tool result), claim (one sentence), quote (an exact "
            "quote, max 300 characters), and title/published_date only if the result gave them.\n"
            "3. Aim for 8 to 12 evidence items.\n"
            "4. COVERAGE CHECK before you finish: for EACH question Q1, Q2, ... name at least one "
            "saved evidence id that answers it. If a question has none and searches remain, spend "
            "them on that question (a targeted query) before stopping; do not stop early with "
            "budget unused while a question is uncovered.\n"
            "5. gaps must list EVERY question that still has no saved evidence, by id and in "
            "plain words (for example 'Q4: no source found on competitor weaknesses'). Do not "
            "leave a question out of both the evidence and the gaps.\n"
            "6. When you set website, always give a full URL starting with https:// "
            "(for example https://www.zoho.com), never a bare domain.\n"
            "Do not save social-media pages (Facebook, Instagram, X, LinkedIn posts) or forum "
            "threads as evidence unless nothing better exists; list the question in gaps instead.\n"
            "MAX_SEARCHES counts real search queries, not calls: search_market_information = 1; "
            "search_competitors = 1 to 3; get_competitor_information and "
            "collect_pricing_information = 1, or 2 when website is given.\n"
            f"{sites}"
            "Tool names may carry a prefix (for example mcp_..._save_research_evidence): use the "
            "names exactly as listed. A search that is refused or fails still counts as used.\n"
            f"{progress}"
            f"{RULES}\n"
            "Final answer: JSON with saved_evidence_ids, gaps and notes."
        ),
        expected_output="JSON: saved_evidence_ids (list), gaps (list), notes (string).",
        agent=agent,
        output_pydantic=ResearchSummary,
    )
    return _crew(agent, task)


# ------------------------------------------------------------------ analyst
def build_analyst_crew(llm: Any, brief: Brief, evidence: list[Evidence]) -> Crew:
    agent = _agent(
        "Analyst Agent",
        "Turn collected evidence into competitor, pricing, SWOT and 4P/7P analysis",
        "A rigorous strategy analyst. You never state something you cannot cite.",
        llm,
    )
    task = Task(
        description=(
            f"BRIEF:\n{_j(brief)}\n\nEVIDENCE (the only facts you may use):\n{_j(evidence)}\n\n"
            "Produce: market_summary, a competitor table, a pricing matrix, a SWOT, and the "
            "marketing mix (product, price, place, promotion, plus people, process and "
            "physical_evidence). Every item must carry evidence_ids copied exactly from the "
            "EVIDENCE list. Leave out anything the evidence does not support; do not pad.\n"
            f"{RULES}"
        ),
        expected_output="An Analysis object where every item cites evidence_ids.",
        agent=agent,
        output_pydantic=Analysis,
    )
    return _crew(agent, task)


# ------------------------------------------------------------------ strategy
def build_strategy_crew(llm: Any, brief: Brief, analysis: Analysis,
                        evidence: list[Evidence]) -> Crew:
    agent = _agent(
        "Strategy Agent",
        "Write a practical 90-day go-to-market plan grounded in the analysis",
        "A go-to-market strategist who ties every recommendation to evidence.",
        llm,
    )
    task = Task(
        description=(
            f"BRIEF:\n{_j(brief)}\n\nANALYSIS:\n{_j(analysis)}\n\n"
            f"EVIDENCE (ids you may cite):\n{_j([e.model_dump(include={'evidence_id', 'claim'}) for e in evidence])}\n\n"
            "Produce: ICP, value proposition, messaging per audience, channels with rationale, "
            "a launch plan in three phases (Days 1-30, 31-60, 61-90), and risks. Every item "
            "must carry evidence_ids copied exactly from the EVIDENCE list.\n"
            f"{RULES}"
        ),
        expected_output="A Strategy object where every item cites evidence_ids.",
        agent=agent,
        output_pydantic=Strategy,
    )
    return _crew(agent, task)
