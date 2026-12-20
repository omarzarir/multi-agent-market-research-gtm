"""Input and output schemas for every MCP tool.

These Pydantic models are the single source of truth: the MCP SDK derives each
tool's JSON input schema and output schema from them.
"""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

QualityTier = Literal["primary", "top_tier", "secondary", "unknown"]
DateRange = Literal["any", "day", "week", "month", "year"]


def _check_http_url(value: str) -> str:
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("url must be an absolute http(s) URL")
    if len(value) > 2048:
        raise ValueError("url is too long (max 2048 characters)")
    return value


class _UrlInput(BaseModel):
    url: str = Field(description="Absolute http(s) URL")

    @field_validator("url")
    @classmethod
    def _valid_url(cls, v: str) -> str:
        return _check_http_url(v)


# ---------- shared result items ----------


class SearchResultItem(BaseModel):
    position: int
    title: str
    url: str
    snippet: str = ""
    domain: str
    published_date: str | None = Field(
        default=None, description="As reported by the search engine; may be absent"
    )
    quality_tier: QualityTier = "unknown"


# ---------- 1. search_market_information ----------


class SearchMarketInput(BaseModel):
    query: str = Field(min_length=3, max_length=300)
    num_results: int = Field(default=5, ge=1, le=10)
    date_range: DateRange = "any"
    location: str | None = Field(default=None, max_length=100)


class SearchOutput(BaseModel):
    query: str
    results: list[SearchResultItem]
    retrieved_at: str
    cached: bool
    provider: str = "serpapi"


# ---------- 2. search_competitors ----------


class SearchCompetitorsInput(BaseModel):
    product_description: str = Field(min_length=10, max_length=1000)
    industry: str | None = Field(default=None, max_length=200)
    geography: str | None = Field(default=None, max_length=100)
    known_competitors: list[str] = Field(default_factory=list, max_length=20)
    num_results: int = Field(default=8, ge=1, le=10)


class CompetitorCandidate(BaseModel):
    name: str
    website: str | None = None
    rationale: str = ""
    source_url: str
    quality_tier: QualityTier = "unknown"


class SearchCompetitorsOutput(BaseModel):
    candidates: list[CompetitorCandidate]
    queries_used: list[str]
    retrieved_at: str
    cached: bool


# ---------- 3. get_competitor_information ----------


class GetCompetitorInput(BaseModel):
    competitor_name: str = Field(min_length=2, max_length=120)
    website: str | None = Field(default=None, max_length=2048)
    num_results: int = Field(default=5, ge=1, le=10)

    @field_validator("website")
    @classmethod
    def _valid_site(cls, v: str | None) -> str | None:
        return None if v is None else _check_http_url(v)


class CompetitorFact(BaseModel):
    text: str
    source_url: str
    domain: str
    quality_tier: QualityTier = "unknown"
    published_date: str | None = None


class CompetitorInfoOutput(BaseModel):
    competitor_name: str
    website: str | None
    facts: list[CompetitorFact]
    retrieved_at: str
    cached: bool


# ---------- 4. retrieve_source_content ----------


class RetrieveContentInput(_UrlInput):
    max_chars: int = Field(default=8000, ge=500, le=50000)


class RetrieveContentOutput(BaseModel):
    url: str
    final_url: str
    status_code: int
    title: str | None
    text: str
    content_hash: str = Field(description="SHA-256 of the extracted text (page snapshot id)")
    truncated: bool
    retrieved_at: str
    cached: bool


# ---------- 5. validate_source_url ----------


class ValidateUrlInput(_UrlInput):
    pass


class ValidateUrlOutput(BaseModel):
    url: str
    valid: bool = Field(description="True when the URL answered with a non-error status")
    status_code: int | None
    final_url: str | None
    https: bool
    domain: str
    quality_tier: QualityTier
    error: str | None = None
    checked_at: str


# ---------- 6. collect_pricing_information ----------


class CollectPricingInput(BaseModel):
    product_name: str = Field(min_length=2, max_length=120)
    website: str | None = Field(default=None, max_length=2048)
    num_results: int = Field(default=5, ge=1, le=10)

    @field_validator("website")
    @classmethod
    def _valid_site(cls, v: str | None) -> str | None:
        return None if v is None else _check_http_url(v)


class PricingSnippet(BaseModel):
    price_text: str = Field(description="Verbatim text containing a price")
    context: str
    source_url: str
    domain: str
    quality_tier: QualityTier = "unknown"


class CollectPricingOutput(BaseModel):
    product_name: str
    snippets: list[PricingSnippet]
    note: str
    retrieved_at: str
    cached: bool


# ---------- 7. save_research_evidence ----------


class SaveEvidenceInput(_UrlInput):
    run_id: str = Field(min_length=1, max_length=100)
    claim: str = Field(min_length=5, max_length=1000)
    quote: str = Field(default="", max_length=1000)
    title: str | None = Field(default=None, max_length=300)
    published_date: str | None = Field(default=None, max_length=40)


class SaveEvidenceOutput(BaseModel):
    evidence_id: str
    run_id: str
    saved: bool = Field(description="False when an identical evidence record already existed")
    quality_tier: QualityTier
    created_at: str
