"""Typed data contracts shared by every agent, task and the Flow.

Same shape as the n8n implementation: every factual item carries
``evidence_ids`` so the final gate can compute a citation rate.
"""
from __future__ import annotations

from typing import Any, Iterator

from pydantic import BaseModel, Field


# ---------------------------------------------------------------- input
class Brief(BaseModel):
    company_name: str
    product_description: str
    industry: str
    geography: str
    goal: str
    target_customers: str
    known_competitors: list[str] = Field(default_factory=list)


class Limits(BaseModel):
    max_searches: int = 6
    budget_usd: float = 2.0


# ---------------------------------------------------------------- planner
class ResearchQuestion(BaseModel):
    id: str
    question: str
    priority: str = "medium"  # high | medium | low


class Plan(BaseModel):
    research_questions: list[ResearchQuestion]
    analysis_goals: list[str] = Field(default_factory=list)
    deliverables: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- research
class Evidence(BaseModel):
    evidence_id: str
    claim: str
    source_url: str
    quote: str = ""
    title: str = ""
    published_date: str = ""
    quality_tier: str = "unknown"  # primary | top_tier | secondary | unknown


class ResearchSummary(BaseModel):
    """What the Research Agent says it did. NOT trusted for evidence:
    the real evidence list comes from the tool's own store."""

    saved_evidence_ids: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    notes: str = ""


# ---------------------------------------------------------------- analyst
class Claim(BaseModel):
    text: str
    evidence_ids: list[str] = Field(default_factory=list)


class Competitor(BaseModel):
    name: str
    positioning: str
    evidence_ids: list[str] = Field(default_factory=list)
    strengths: list[Claim] = Field(default_factory=list)
    weaknesses: list[Claim] = Field(default_factory=list)


class PricingRow(BaseModel):
    competitor: str
    plan: str
    price: str
    notes: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class Swot(BaseModel):
    strengths: list[Claim] = Field(default_factory=list)
    weaknesses: list[Claim] = Field(default_factory=list)
    opportunities: list[Claim] = Field(default_factory=list)
    threats: list[Claim] = Field(default_factory=list)


class MarketingMix(BaseModel):
    """4P, plus the extra 3P (people, process, physical evidence) for services."""

    product: list[Claim] = Field(default_factory=list)
    price: list[Claim] = Field(default_factory=list)
    place: list[Claim] = Field(default_factory=list)
    promotion: list[Claim] = Field(default_factory=list)
    people: list[Claim] = Field(default_factory=list)
    process: list[Claim] = Field(default_factory=list)
    physical_evidence: list[Claim] = Field(default_factory=list)


class Analysis(BaseModel):
    market_summary: list[Claim] = Field(default_factory=list)
    competitors: list[Competitor] = Field(default_factory=list)
    pricing_matrix: list[PricingRow] = Field(default_factory=list)
    swot: Swot = Field(default_factory=Swot)
    marketing_mix: MarketingMix = Field(default_factory=MarketingMix)


# ---------------------------------------------------------------- strategy
class Icp(BaseModel):
    description: str
    firmographics: list[Claim] = Field(default_factory=list)
    pain_points: list[Claim] = Field(default_factory=list)


class Message(BaseModel):
    audience: str
    message: str
    evidence_ids: list[str] = Field(default_factory=list)


class Channel(BaseModel):
    name: str
    rationale: str
    evidence_ids: list[str] = Field(default_factory=list)


class LaunchPhase(BaseModel):
    window: str  # e.g. "Days 1-30"
    objective: str
    actions: list[Claim] = Field(default_factory=list)


class Strategy(BaseModel):
    icp: Icp
    value_proposition: Claim
    messaging: list[Message] = Field(default_factory=list)
    channels: list[Channel] = Field(default_factory=list)
    launch_plan: list[LaunchPhase] = Field(default_factory=list)
    risks: list[Claim] = Field(default_factory=list)


# ---------------------------------------------------------------- helpers
def iter_cited_items(obj: Any) -> Iterator[dict]:
    """Yield every dict that has an ``evidence_ids`` key (a citable item)."""
    if isinstance(obj, BaseModel):
        obj = obj.model_dump()
    if isinstance(obj, dict):
        if "evidence_ids" in obj:
            yield obj
        for v in obj.values():
            yield from iter_cited_items(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from iter_cited_items(v)


def check_citations(obj: Any, known_ids: set[str]) -> dict:
    """Citation check used by the Final Validation Gate."""
    items = list(iter_cited_items(obj))
    uncited = [i for i in items if not i.get("evidence_ids")]
    unresolved: set[str] = set()
    for i in items:
        for eid in i.get("evidence_ids", []):
            if eid not in known_ids:
                unresolved.add(eid)
    return {"claims": len(items), "uncited": len(uncited), "unresolved_ids": sorted(unresolved)}
