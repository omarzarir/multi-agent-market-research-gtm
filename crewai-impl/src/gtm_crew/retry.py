"""Retry policy for transient LLM errors (Gemini 503 'high demand', 429 rate limits)."""
from __future__ import annotations

import os
import re

# Seconds to wait before each retry; the number of entries is the number of retries.
DEFAULT_WAITS = (10, 30, 60, 90, 120)

_TRANSIENT_CODES = {429, 500, 502, 503, 504}
_STATUS_RE = re.compile(r"\b(429|500|502|503|504)\b")
_MARKERS = ("unavailable", "high demand", "resource_exhausted", "overloaded",
            "too many requests", "temporarily", "timed out")


def waits_from_env() -> tuple[int, ...]:
    """GTM_RETRY_WAITS='10,30,60' overrides the defaults ('' or '0' disables retries)."""
    raw = os.environ.get("GTM_RETRY_WAITS")
    if raw is None:
        return DEFAULT_WAITS
    vals = tuple(int(x) for x in raw.split(",") if x.strip().isdigit() and int(x) > 0)
    return vals


def is_transient(exc: BaseException) -> bool:
    """True for temporary provider errors worth retrying. Bad requests, bad keys (400/401/403/404)
    and our own validation errors are NOT transient and are raised at once."""
    seen: set[int] = set()
    e: BaseException | None = exc
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        for attr in ("code", "status_code"):
            if getattr(e, attr, None) in _TRANSIENT_CODES:
                return True
        text = f"{type(e).__name__} {str(e)[:300]}".lower()
        if _STATUS_RE.search(text) or any(m in text for m in _MARKERS):
            return True
        e = e.__cause__ or e.__context__
    return False


def short_error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:160]}".replace("\n", " ")
