"""Async SerpAPI client with timeouts, exponential backoff and key redaction."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time

import httpx

from .config import Settings

log = logging.getLogger("gtm_mcp.serpapi")

SERPAPI_URL = "https://serpapi.com/search.json"
_TBS = {"day": "qdr:d", "week": "qdr:w", "month": "qdr:m", "year": "qdr:y"}
_RETRY_STATUS = {429, 500, 502, 503, 504}
_KEY_RE = re.compile(r"(api_key=)[^&\s'\"]+", re.IGNORECASE)


class SerpApiError(Exception):
    """Raised for any SerpAPI failure. The message never contains the API key."""


def redact(text: str) -> str:
    return _KEY_RE.sub(r"\1***", text)


def check_search_cap(settings, db) -> None:
    """Refuse a LIVE search once ``search_cap`` searches were made in the rolling window.

    Cache hits never reach this check, so they keep working. 0 means no cap."""
    cap = settings.search_cap
    if not cap:
        return
    used = db.live_searches_since(settings.search_cap_window_hours)
    if used >= cap:
        raise SerpApiError(
            f"Search cap reached: {used} live searches in the last "
            f"{settings.search_cap_window_hours} h (cap {cap}). Cached results still work. "
            "Raise SEARCH_CAP or wait before searching again.")


async def serpapi_search(
    settings: Settings,
    *,
    query: str,
    num_results: int,
    date_range: str = "any",
    location: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[dict], int]:
    """Run a Google search through SerpAPI.

    Returns (organic_results, latency_ms). Retries 429/5xx and network errors with
    exponential backoff (0.5s, 1s, 2s ... capped at 8s, plus jitter).
    """
    if not settings.serpapi_api_key:
        raise SerpApiError(
            "SERPAPI_API_KEY is not configured on the MCP server. "
            "Set it in the environment or in the repository .env file."
        )

    params = {
        "engine": "google",
        "q": query,
        "num": str(num_results),
        "hl": "en",
        "api_key": settings.serpapi_api_key,
    }
    if date_range in _TBS:
        params["tbs"] = _TBS[date_range]
    if location:
        params["location"] = location

    own_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    attempts = settings.http_max_retries + 1
    started = time.perf_counter()
    last_error = "unknown error"
    try:
        for attempt in range(attempts):
            try:
                resp = await http.get(SERPAPI_URL, params=params)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"network error: {type(exc).__name__}"
            else:
                if resp.status_code == 200:
                    try:
                        data = resp.json()
                    except ValueError as exc:
                        raise SerpApiError("SerpAPI returned invalid JSON") from exc
                    if "error" in data and not data.get("organic_results"):
                        # SerpAPI returns 200 + {"error": "..."} for e.g. 'no results'
                        raise SerpApiError(f"SerpAPI: {redact(str(data['error']))}")
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    return data.get("organic_results", []) or [], latency_ms
                if resp.status_code not in _RETRY_STATUS:
                    detail = ""
                    try:
                        detail = redact(str(resp.json().get("error", "")))
                    except ValueError:
                        pass
                    raise SerpApiError(f"SerpAPI HTTP {resp.status_code} {detail}".strip())
                last_error = f"HTTP {resp.status_code}"

            if attempt < attempts - 1:
                delay = min(8.0, 0.5 * (2**attempt)) + random.uniform(0, 0.25)
                log.warning("serpapi retry %d/%d after %s (sleep %.2fs)",
                            attempt + 1, attempts - 1, last_error, delay)
                await asyncio.sleep(delay)
        raise SerpApiError(f"SerpAPI failed after {attempts} attempts: {last_error}")
    finally:
        if own_client:
            await http.aclose()
