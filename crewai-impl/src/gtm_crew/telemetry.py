"""Run log, per-step latency and token / cost tracking (Phase 10).

* ``RunLog`` appends one JSON object per line to ``output/logs/<run_id>.jsonl``.
  Every value is passed through ``redact`` first, so an API key can never reach a log.
* ``Telemetry`` collects per-step seconds, attempts and token usage.
* Cost: the Gemini free tier bills nothing, so cost is only an ESTIMATE, and only when
  the prices are given in the environment (GTM_PRICE_IN_PER_M, GTM_PRICE_OUT_PER_M, in USD
  per million tokens). No price is built in, so no price can be out of date.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_KEY_RE = re.compile(r"(AIza|AQ\.)[0-9A-Za-z_.\-]*|sk-[A-Za-z0-9]{10,}|"
                     r"(api[_-]?key|token|secret|password)(\"?\s*[:=]\s*\"?)[^\s\",}]+", re.I)


def redact(value: Any) -> Any:
    """Return ``value`` with anything that looks like a key or secret replaced."""
    if isinstance(value, str):
        return _KEY_RE.sub(lambda m: "[REDACTED]" if m.group(2) is None
                           else f"{m.group(2)}{m.group(3)}[REDACTED]", value)
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


class RunLog:
    """Append-only JSON-lines log for one run."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def event(self, kind: str, **fields: Any) -> None:
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
               "event": kind, **redact(fields)}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _tok(usage: Any, name: str) -> int:
    v = getattr(usage, name, None)
    if v is None and isinstance(usage, dict):
        v = usage.get(name)
    return int(v or 0)


USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "successful_requests")


def llm_usage(llm: Any) -> dict[str, int]:
    """Lifetime token counters of an LLM object. CrewAI keeps them CUMULATIVE per instance
    (every crew that shares the instance adds to the same totals), so a step's usage is the
    difference between two snapshots, never the raw number."""
    try:
        usage = llm.get_token_usage_summary()
    except Exception:  # noqa: BLE001  (an LLM without counters just reports zeros)
        usage = None
    return {k: _tok(usage, k) for k in USAGE_FIELDS}


def usage_delta(after: dict[str, int], before: dict[str, int]) -> dict[str, int]:
    return {k: max(after.get(k, 0) - before.get(k, 0), 0) for k in USAGE_FIELDS}


class Telemetry:
    """Per-step timing and token totals for one run."""

    def __init__(self) -> None:
        self.steps: list[dict] = []
        self.totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                       "llm_requests": 0}

    def add_step(self, step: str, seconds: float, attempts: int, usage: Any) -> dict:
        rec = {"step": step, "seconds": round(seconds, 2), "attempts": attempts,
               "prompt_tokens": _tok(usage, "prompt_tokens"),
               "completion_tokens": _tok(usage, "completion_tokens"),
               "total_tokens": _tok(usage, "total_tokens"),
               "llm_requests": _tok(usage, "successful_requests")}
        self.steps.append(rec)
        for k in self.totals:
            self.totals[k] += rec[k]
        return rec

    def cost(self, searches: int) -> dict:
        p_in = _price("GTM_PRICE_IN_PER_M")
        p_out = _price("GTM_PRICE_OUT_PER_M")
        est = None
        if p_in is not None and p_out is not None:
            est = round(self.totals["prompt_tokens"] / 1e6 * p_in
                        + self.totals["completion_tokens"] / 1e6 * p_out, 6)
        return {**self.totals, "search_calls": searches,
                "estimated_llm_cost_usd": est,
                "pricing": ("from GTM_PRICE_IN_PER_M / GTM_PRICE_OUT_PER_M" if est is not None
                            else "not configured (free tier: nothing is billed; "
                                 "tokens are measured, dollars are not)")}


def _price(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


class Stopwatch:
    def __init__(self) -> None:
        self.t0 = time.monotonic()

    def elapsed(self) -> float:
        return time.monotonic() - self.t0
