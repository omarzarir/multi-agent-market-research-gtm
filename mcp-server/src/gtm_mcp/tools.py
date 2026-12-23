"""MCP tools 2-7. Imported by server.py, which owns the shared `mcp` instance."""

from __future__ import annotations

import logging
import re
import time
from typing import Annotated
from urllib.parse import urlparse

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .config import get_settings
from .db import make_key, utc_now
from .fetcher import (FetchError, html_to_text, is_text_type, safe_fetch, sha256_text)
from .schemas import (CollectPricingOutput, CompetitorCandidate, CompetitorFact,
                      CompetitorInfoOutput, PricingSnippet, RetrieveContentOutput,
                      SaveEvidenceOutput, SearchCompetitorsOutput, SearchOutput,
                      SearchResultItem, ValidateUrlOutput)
from .security import UrlBlocked
from .server import get_db, mcp
from .serpapi_client import SerpApiError, check_search_cap, serpapi_search
from .sources import classify_domain, classify_url, domain_of

log = logging.getLogger("gtm_mcp.tools")

_MAX_STORED_CHARS = 50_000
_PRICE_RE = re.compile(
    r"(?:₹|Rs\.?\s?|INR\s?|US\$|\$|USD\s?|€|EUR\s?|£|GBP\s?)\s?\d[\d,]*(?:\.\d+)?"
    r"(?:\s?(?:/|per)\s?(?:user|seat|month|mo|year|yr|agent|member)\b)?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|INR|EUR|GBP)\b",
    re.IGNORECASE,
)


# ---------- shared helpers ----------


async def run_search(query: str, num_results: int, *, tool: str,
                     date_range: str = "any", location: str | None = None) -> SearchOutput:
    """Cached SerpAPI search shared by the research tools (same cache as tool 1)."""
    settings = get_settings()
    db = get_db(settings)
    key = make_key("serpapi", query.strip().lower(), str(num_results),
                   date_range, (location or "").lower())
    cached = db.cache_get(key, settings.cache_ttl_seconds)
    if cached is not None:
        db.log_usage(tool=tool, provider="cache", ok=True, latency_ms=0)
        return SearchOutput(**{**cached, "cached": True})
    try:
        check_search_cap(settings, db)
    except SerpApiError as exc:
        raise ToolError(str(exc)) from exc
    try:
        organic, latency_ms = await serpapi_search(
            settings, query=query, num_results=num_results,
            date_range=date_range, location=location)
    except SerpApiError as exc:
        db.log_usage(tool=tool, provider="serpapi", ok=False, latency_ms=0)
        raise ToolError(str(exc)) from exc
    results: list[SearchResultItem] = []
    for item in organic[:num_results]:
        url = item.get("link")
        if not url:
            continue
        host = domain_of(url)
        results.append(SearchResultItem(
            position=int(item.get("position", len(results) + 1)),
            title=str(item.get("title", ""))[:300], url=url,
            snippet=str(item.get("snippet", ""))[:600], domain=host,
            published_date=item.get("date"), quality_tier=classify_domain(host)))
    out = SearchOutput(query=query, results=results, retrieved_at=utc_now(), cached=False)
    db.cache_put(key, "search", out.model_dump())
    db.log_usage(tool=tool, provider="serpapi", ok=True, latency_ms=latency_ms,
                 est_cost_usd=settings.serpapi_cost_per_search_usd)
    return out


def _site_domain(website: str | None) -> str:
    return domain_of(website) if website else ""


def _clean_title(title: str) -> str:
    first = re.split(r"\s[-|–—:]\s", title, maxsplit=1)[0].strip()
    return (first or title)[:80]


# ---------- tool 2: search_competitors ----------


@mcp.tool(title="Search competitors",
          annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
async def search_competitors(
    product_description: Annotated[str, Field(min_length=10, max_length=1000,
                                              description="What the product does and who it is for")],
    industry: Annotated[str, Field(max_length=200)] = "",
    geography: Annotated[str, Field(max_length=100)] = "",
    known_competitors: Annotated[list[str], Field(max_length=20,
                                                  description="Competitors already known")] = [],
    num_results: Annotated[int, Field(ge=1, le=10)] = 8,
) -> SearchCompetitorsOutput:
    """Find pages that identify competitors of a product.

    Returns SEARCH RESULT PAGES, not verified competitors: each candidate's name is the
    page title and its rationale is the search snippet. The caller must read the sources
    and confirm real competitors before relying on them.
    """
    geo = geography or ""
    base = " ".join(product_description.split())[:100]
    queries = [f"{base} competitors alternatives {geo}".strip()]
    if industry:
        queries.append(f"top {industry} companies {geo}".strip())
    if known_competitors:
        queries.append(f"alternatives to {' '.join(known_competitors[:3])} {geo}".strip())

    candidates: list[CompetitorCandidate] = []
    seen: set[str] = set()
    all_cached = True
    for q in queries:
        out = await run_search(q, num_results, tool="search_competitors", location=geography)
        all_cached = all_cached and out.cached
        for r in out.results:
            if r.url in seen:
                continue
            seen.add(r.url)
            parsed = urlparse(r.url)
            candidates.append(CompetitorCandidate(
                name=_clean_title(r.title) or r.domain,
                website=f"{parsed.scheme}://{parsed.netloc}",
                rationale=("Search result page, not yet verified as a competitor: "
                           + r.snippet)[:400],
                source_url=r.url, quality_tier=r.quality_tier))
    return SearchCompetitorsOutput(candidates=candidates[: num_results * 2],
                                   queries_used=queries, retrieved_at=utc_now(),
                                   cached=all_cached)


# ---------- tool 3: get_competitor_information ----------


@mcp.tool(title="Get competitor information",
          annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
async def get_competitor_information(
    competitor_name: Annotated[str, Field(min_length=2, max_length=120)],
    website: Annotated[str, Field(max_length=2048,
                                         description="Competitor's own site, if known")] = "",
    num_results: Annotated[int, Field(ge=1, le=10)] = 5,
) -> CompetitorInfoOutput:
    """Collect cited facts about one competitor.

    Each fact is a verbatim search snippet with its source URL and quality tier. Pages on
    the competitor's own domain are tiered 'primary'. Nothing is summarised or invented.
    """
    website = website or None
    if website is not None:
        from .schemas import GetCompetitorInput
        try:
            website = GetCompetitorInput(competitor_name=competitor_name, website=website).website
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
    site = _site_domain(website)
    queries = [f'"{competitor_name}" company overview products customers']
    if site:
        queries.append(f"site:{site} about products")
    facts: list[CompetitorFact] = []
    seen: set[str] = set()
    all_cached = True
    for q in queries:
        out = await run_search(q, num_results, tool="get_competitor_information")
        all_cached = all_cached and out.cached
        for r in out.results:
            if not r.snippet or r.url in seen:
                continue
            seen.add(r.url)
            tier = classify_domain(r.domain, [site] if site else [])
            facts.append(CompetitorFact(text=r.snippet, source_url=r.url, domain=r.domain,
                                        quality_tier=tier, published_date=r.published_date))
    return CompetitorInfoOutput(competitor_name=competitor_name, website=website,
                                facts=facts, retrieved_at=utc_now(), cached=all_cached)


# ---------- tool 4: retrieve_source_content ----------


@mcp.tool(title="Retrieve source content",
          annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
async def retrieve_source_content(
    url: Annotated[str, Field(max_length=2048, description="Absolute http(s) URL")],
    max_chars: Annotated[int, Field(ge=500, le=50000)] = 8000,
) -> RetrieveContentOutput:
    """Download a public web page and return readable text plus a content hash.

    Refuses private, local and metadata addresses (SSRF guard). HTML and plain text are
    supported; PDFs and binary files are not. The hash identifies the exact snapshot.
    """
    from .schemas import RetrieveContentInput
    try:
        url = RetrieveContentInput(url=url, max_chars=max_chars).url
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    settings = get_settings()
    db = get_db(settings)
    key = make_key("page", url)
    cached = db.cache_get(key, settings.cache_ttl_seconds)
    if cached is not None:
        db.log_usage(tool="retrieve_source_content", provider="cache", ok=True, latency_ms=0)
        return _page_output(cached, max_chars, cached=True)
    try:
        res = await safe_fetch(settings, url)
    except UrlBlocked as exc:
        db.log_usage(tool="retrieve_source_content", provider="web", ok=False, latency_ms=0)
        raise ToolError(str(exc)) from exc
    except FetchError as exc:
        db.log_usage(tool="retrieve_source_content", provider="web", ok=False, latency_ms=0)
        raise ToolError(str(exc)) from exc
    if res.status_code >= 400:
        db.log_usage(tool="retrieve_source_content", provider="web", ok=False,
                     latency_ms=res.latency_ms)
        raise ToolError(f"HTTP {res.status_code} when fetching {res.final_url}")
    if not is_text_type(res.content_type):
        raise ToolError(f"unsupported content type {res.content_type!r} "
                        "(only HTML and text pages are supported)")
    raw = res.body.decode("utf-8", errors="replace")
    if res.content_type in ("", "text/html", "application/xhtml+xml"):
        title, text = html_to_text(raw)
    else:
        title, text = None, raw.strip()
    full = text[:_MAX_STORED_CHARS]
    payload = {"url": url, "final_url": res.final_url, "status_code": res.status_code,
               "title": title, "full_text": full, "content_hash": sha256_text(full),
               "source_truncated": res.body_truncated or len(text) > _MAX_STORED_CHARS,
               "retrieved_at": utc_now()}
    db.cache_put(key, "page", payload)
    db.log_usage(tool="retrieve_source_content", provider="web", ok=True,
                 latency_ms=res.latency_ms)
    return _page_output(payload, max_chars, cached=False)


def _page_output(p: dict, max_chars: int, *, cached: bool) -> RetrieveContentOutput:
    text = p["full_text"][:max_chars]
    return RetrieveContentOutput(
        url=p["url"], final_url=p["final_url"], status_code=p["status_code"], title=p["title"],
        text=text, content_hash=p["content_hash"],
        truncated=p["source_truncated"] or len(p["full_text"]) > max_chars,
        retrieved_at=p["retrieved_at"], cached=cached)


# ---------- tool 5: validate_source_url ----------


@mcp.tool(title="Validate source URL",
          annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
async def validate_source_url(
    url: Annotated[str, Field(max_length=2048, description="Absolute http(s) URL to check")],
) -> ValidateUrlOutput:
    """Check that a cited URL is reachable, and report its status, HTTPS use and tier.

    Always returns a result (valid true/false) rather than raising, so a batch of
    citations can be checked and the broken ones counted.
    """
    from .schemas import ValidateUrlInput
    try:
        url = ValidateUrlInput(url=url).url
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    settings = get_settings()
    db = get_db(settings)
    host = domain_of(url)
    base = dict(url=url, https=url.lower().startswith("https://"), domain=host,
                quality_tier=classify_url(url), checked_at=utc_now())
    try:
        res = await safe_fetch(settings, url, method="HEAD", read_body=False)
        if res.status_code >= 400:  # some servers reject HEAD; confirm with GET
            res = await safe_fetch(settings, url, method="GET", read_body=False)
    except (UrlBlocked, FetchError) as exc:
        db.log_usage(tool="validate_source_url", provider="web", ok=False, latency_ms=0)
        return ValidateUrlOutput(**base, valid=False, status_code=None, final_url=None,
                                 error=str(exc))
    valid = res.status_code < 400
    error = None if valid else f"HTTP {res.status_code}"
    if res.status_code in (401, 403, 429):
        error += " (the site may block automated checks; verify manually)"
    db.log_usage(tool="validate_source_url", provider="web", ok=valid,
                 latency_ms=res.latency_ms)
    return ValidateUrlOutput(**base, valid=valid, status_code=res.status_code,
                             final_url=res.final_url, error=error)


# ---------- tool 6: collect_pricing_information ----------


@mcp.tool(title="Collect pricing information",
          annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
async def collect_pricing_information(
    product_name: Annotated[str, Field(min_length=2, max_length=120)],
    website: Annotated[str, Field(max_length=2048,
                                         description="Vendor site, if known")] = "",
    num_results: Annotated[int, Field(ge=1, le=10)] = 5,
) -> CollectPricingOutput:
    """Find price mentions for a product, each with its source URL.

    Prices are extracted verbatim from search snippets and, when a vendor website is
    given, from the vendor's own pricing page. Prices change: always cite the source and
    date. If no price is found the list is empty; no price is ever estimated.
    """
    website = website or None
    if website is not None:
        from .schemas import CollectPricingInput
        try:
            website = CollectPricingInput(product_name=product_name, website=website).website
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
    site = _site_domain(website)
    queries = [f'"{product_name}" pricing plans price']
    if site:
        queries.append(f"site:{site} pricing")
    snippets: list[PricingSnippet] = []
    pricing_urls: list[str] = []
    all_cached = True
    for q in queries:
        out = await run_search(q, num_results, tool="collect_pricing_information")
        all_cached = all_cached and out.cached
        for r in out.results:
            tier = classify_domain(r.domain, [site] if site else [])
            snippets += _price_snippets(r.snippet, r.url, r.domain, tier)
            if site and tier == "primary" and "pric" in r.url.lower():
                pricing_urls.append(r.url)
    notes = ["Prices come from search snippets" + (" and the vendor pricing page" if site else "")
             + "; they may be outdated or regional. Verify on the source before use."]
    if pricing_urls:
        try:
            res = await safe_fetch(get_settings(), pricing_urls[0])
            if res.status_code < 400 and is_text_type(res.content_type):
                _t, text = html_to_text(res.body.decode("utf-8", errors="replace"))
                found = _price_snippets(text, res.final_url, domain_of(res.final_url), "primary")
                snippets += found[:10]
                if not found:
                    notes.append("The vendor pricing page showed no prices in its text "
                                 "(it may load prices with JavaScript).")
        except (UrlBlocked, FetchError) as exc:
            notes.append(f"Could not read the vendor pricing page: {exc}")
    unique: dict[tuple[str, str], PricingSnippet] = {}
    for s in snippets:
        unique.setdefault((s.price_text, s.source_url), s)
    final = list(unique.values())[:25]
    if not final:
        notes.append("No price was found. Do not estimate one; report it as not publicly listed.")
    return CollectPricingOutput(product_name=product_name, snippets=final,
                                note=" ".join(notes), retrieved_at=utc_now(),
                                cached=all_cached)


def _price_snippets(text: str, url: str, domain: str, tier: str) -> list[PricingSnippet]:
    out: list[PricingSnippet] = []
    for m in _PRICE_RE.finditer(text or ""):
        start, end = max(0, m.start() - 80), min(len(text), m.end() + 80)
        out.append(PricingSnippet(price_text=m.group(0).strip(),
                                  context=" ".join(text[start:end].split()),
                                  source_url=url, domain=domain, quality_tier=tier))
    return out[:10]


# ---------- tool 7: save_research_evidence ----------


@mcp.tool(title="Save research evidence",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                      idempotent_hint=True, open_world_hint=False))
async def save_research_evidence(
    run_id: Annotated[str, Field(min_length=1, max_length=100, description="Research run id")],
    url: Annotated[str, Field(max_length=2048, description="Source URL supporting the claim")],
    claim: Annotated[str, Field(min_length=5, max_length=1000)],
    quote: Annotated[str, Field(max_length=1000, description="Supporting text from the source")] = "",
    title: Annotated[str, Field(max_length=300)] = "",
    published_date: Annotated[str, Field(max_length=40)] = "",
) -> SaveEvidenceOutput:
    """Store a claim with its source in the evidence database and return an evidence id.

    Saving the same run, URL and claim again returns the same id with saved=false.
    """
    from .schemas import SaveEvidenceInput
    try:
        data = SaveEvidenceInput(run_id=run_id, url=url, claim=claim, quote=quote,
                                 title=title or None, published_date=published_date or None)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    if get_settings().evidence_url_check and not get_db().url_seen(data.url):
        hint = get_db().similar_known_url(data.url)
        raise ToolError(
            "This url was not returned by any search or page fetch of this server, so it was "
            "not saved. Copy the url exactly as it appears in a tool result."
            + (f" Did you mean: {hint}" if hint else ""))
    tier = classify_url(data.url)
    started = time.perf_counter()
    evidence_id, saved, created_at = get_db().save_evidence(
        run_id=data.run_id, claim=data.claim, quote=data.quote, url=data.url,
        title=data.title, published_date=data.published_date, quality_tier=tier)
    get_db().log_usage(tool="save_research_evidence", provider="sqlite", ok=True,
                       latency_ms=int((time.perf_counter() - started) * 1000))
    return SaveEvidenceOutput(evidence_id=evidence_id, run_id=data.run_id, saved=saved,
                              quality_tier=tier, created_at=created_at)
