"""Load and summarise run reports. Pure functions, no Streamlit, so they are unit-testable.

Both implementations write the same report shape (the n8n Final Validation Gate output and the
CrewAI ``output/runs/<run_id>.json``), so one loader reads both.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REQUIRED_KEYS = ("run_id", "status", "validation", "evidence", "analysis", "strategy")

# KPI targets from the capstone brief.
TARGETS = {
    "citation_rate": 0.90,        # >= 90 % of claims cited (stand-in for coverage; see README)
    "strong_source_share": 0.80,  # >= 80 % primary or top-tier sources
    "unresolved_ids": 0,          # 0 broken evidence references
    "latency_seconds": 900,       # < 15 minutes
}


@dataclass
class Run:
    path: Path
    data: dict[str, Any]
    implementation: str = "unknown"

    @property
    def run_id(self) -> str:
        return str(self.data.get("run_id", self.path.stem))

    @property
    def stats(self) -> dict[str, Any]:
        return (self.data.get("validation") or {}).get("stats") or {}

    @property
    def analysis(self) -> dict[str, Any]:
        return normalize_analysis(self.data.get("analysis") or {})

    @property
    def strategy(self) -> dict[str, Any]:
        return normalize_strategy(self.data.get("strategy") or {})

    @property
    def is_mock(self) -> bool:
        src = str(self.data.get("evidence_source", "")).lower()
        if "stub" in src or "mock" in src or "fake" in src:
            return True
        # Older (Phase 6) reports have no evidence_source: fall back to the report's own warning.
        warns = " ".join(str(w) for w in self.data.get("warnings") or []).lower()
        if "mock data" in warns or "stub tools" in warns:
            return True
        # ...or from the evidence itself: stub tools emit mock.example / *.example URLs.
        for e in self.data.get("evidence") or []:
            url = str(e.get("source_url") or "").lower()
            host = url.split("//", 1)[-1].split("/", 1)[0]
            if host.endswith(".example") or str(e.get("title") or "").startswith("MOCK"):
                return True
        return False


@dataclass
class LoadResult:
    runs: list[Run] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (file, reason)


def _guess_impl(data: dict, path: Path) -> str:
    impl = str(data.get("implementation") or "").lower()
    if "crew" in impl:
        return "CrewAI"
    if "n8n" in impl:
        return "n8n"
    parts = {p.lower() for p in path.parts}
    if "n8n" in parts:
        return "n8n"
    if "runs" in parts or "crewai-impl" in parts:
        return "CrewAI"
    return "unknown"


def load_runs(dirs: list[Path | str]) -> LoadResult:
    res = LoadResult()
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(data, list) and len(data) == 1:   # n8n export is a one-item list
                    data = data[0].get("json", data[0]) if isinstance(data[0], dict) else data
                if not isinstance(data, dict):
                    raise ValueError("not a JSON object")
                missing = [k for k in REQUIRED_KEYS if k not in data]
                if missing:
                    raise ValueError("missing keys: " + ", ".join(missing))
                res.runs.append(Run(f, data, _guess_impl(data, f)))
            except Exception as exc:  # noqa: BLE001
                res.skipped.append((f.name, f"{type(exc).__name__}: {str(exc)[:100]}"))
    res.runs.sort(key=lambda r: r.run_id, reverse=True)
    return res


# ------------------------------------------------------------------ KPIs
def kpi_rows(run: Run) -> list[dict[str, str]]:
    """One row per capstone KPI. Only what this single run can show is judged; the rest is
    'not measured' (needs the Phase 11 benchmark: rubric, reproducibility, cost, link checks)."""
    s = run.stats
    rows: list[dict[str, str]] = []

    def judge(name, value, target_txt, ok, fmt):
        rows.append({"KPI": name, "This run": fmt(value) if value is not None else "n/a",
                     "Target": target_txt,
                     "Result": "not measured" if value is None else ("meets" if ok else "below target")})

    cr = s.get("citation_rate")
    judge("Citation rate (claims with evidence)", cr, ">= 90%", cr is not None and cr >= 0.90,
          lambda v: f"{v:.0%}")
    ss = s.get("strong_source_share")
    judge("Primary or top-tier sources", ss, ">= 80%", ss is not None and ss >= 0.80,
          lambda v: f"{v:.0%}")
    un = s.get("unresolved_ids")
    judge("Unresolved evidence IDs", un, "0", un == 0, lambda v: str(v))
    lat = run.data.get("latency_seconds")
    judge("Latency", lat, "< 15 min", lat is not None and lat < 900,
          lambda v: f"{v/60:.1f} min")
    for name, tgt in (("Link validity (0% broken)", "0% broken"), ("Human rubric", ">= 4/5"),
                      ("Reproducibility", ">= 80%"), ("Cost within cap", "within cap")):
        rows.append({"KPI": name, "This run": "n/a", "Target": tgt, "Result": "not measured"})
    return rows


def runs_table(runs: list[Run]) -> list[dict[str, Any]]:
    out = []
    for r in runs:
        s, rc = r.stats, r.data.get("research") or {}
        out.append({
            "run_id": r.run_id, "implementation": r.implementation, "status": r.data.get("status"),
            "evidence": s.get("evidence_items"), "claims": s.get("claims"), "uncited": s.get("uncited"),
            "citation_rate": s.get("citation_rate"), "strong_source_share": s.get("strong_source_share"),
            "searches": rc.get("search_calls"), "latency_s": r.data.get("latency_seconds"),
            "llm_retries": len(r.data.get("llm_retries") or []),
            "data": "MOCK" if r.is_mock else "real tools",
        })
    return out


# ------------------------------------------------------------------ n8n -> display shape
# The n8n agents and the CrewAI agents use different JSON shapes for analysis and strategy.
# These functions only translate for DISPLAY. The report file on disk is never changed.
_WINDOWS = {"days_0_30": "Days 0-30", "days_31_60": "Days 31-60", "days_61_90": "Days 61-90"}


def _claim(x: Any, inherit: list | None = None, plan_item: bool = False) -> dict[str, Any]:
    if isinstance(x, dict):
        text = x.get("text") or x.get("point") or x.get("statement") or ""
        ids = list(x.get("evidence_ids") or [])
    else:
        text, ids = str(x or ""), list(inherit or [])
    return {"text": text, "evidence_ids": ids, "plan_item": plan_item and not ids}


def normalize_analysis(a: dict[str, Any]) -> dict[str, Any]:
    if "competitor_table" not in a:          # already CrewAI shape
        return a
    out = dict(a)
    out["market_summary"] = [_claim(x) for x in a.get("key_findings") or []]
    comps = []
    for row in a.get("competitor_table") or []:
        ids = list(row.get("evidence_ids") or [])
        comps.append({"name": row.get("competitor"), "positioning": row.get("positioning"),
                      "evidence_ids": ids,
                      # n8n lists strengths/weaknesses as plain strings: they inherit the row's ids
                      "strengths": [_claim(x, ids) for x in row.get("strengths") or []],
                      "weaknesses": [_claim(x, ids) for x in row.get("weaknesses") or []]})
    out["competitors"] = comps
    out["swot"] = {k: [_claim(x) for x in (a.get("swot") or {}).get(k) or []]
                   for k in ("strengths", "weaknesses", "opportunities", "threats")}
    mm = a.get("marketing_mix") or {}
    out["marketing_mix"] = {k: [_claim(x) for x in mm.get(k) or []] for k in mm}
    return out


def normalize_strategy(s: dict[str, Any]) -> dict[str, Any]:
    if "icps" not in s and not isinstance(s.get("launch_plan"), dict):   # CrewAI shape
        return s
    out = dict(s)
    out["icps"] = [{"name": i.get("name"), "description": i.get("description"),
                    "firmographics": [],
                    "pain_points": [_claim(x, i.get("evidence_ids")) for x in i.get("pain_points") or []]}
                   for i in s.get("icps") or []]
    vp = s.get("value_proposition")
    out["value_proposition"] = _claim(vp) if vp else None
    out["channels"] = [{"name": c.get("channel") or c.get("name"), "rationale": c.get("rationale"),
                        "evidence_ids": c.get("evidence_ids") or []} for c in s.get("channels") or []]
    lp = s.get("launch_plan")
    if isinstance(lp, dict):
        out["launch_plan"] = [{"window": _WINDOWS.get(k, k), "objective": "",
                               "actions": [_claim(x, plan_item=True) for x in lp.get(k) or []]}
                              for k in lp]
    out["risks"] = [_claim(x, plan_item=True) for x in s.get("risks") or []]
    out["assumptions"] = [str(x) for x in s.get("assumptions") or []]
    return out


# ------------------------------------------------------------------ text helpers
_MD = re.compile(r"([\\`*_{}\[\]<>#|~])")


def escape_md(text: Any) -> str:
    """Evidence and model text come from the web: neutralise markdown/HTML before display."""
    return _MD.sub(r"\\\1", str(text or "")).replace("\n", " ")


def safe_url(url: Any) -> str:
    u = str(url or "").strip()
    return u if re.match(r"^https?://", u, re.I) else ""


def evidence_rows(run: Run) -> list[dict[str, Any]]:
    return [{
        "evidence_id": e.get("evidence_id", ""), "tier": e.get("quality_tier", "unknown"),
        "title": e.get("title", ""), "url": safe_url(e.get("source_url")),
        "published": e.get("published_date", ""), "claim": e.get("claim", ""),
        "quote": e.get("quote", ""),
    } for e in run.data.get("evidence") or []]


def evidence_index(run: Run) -> dict[str, dict]:
    return {e["evidence_id"]: e for e in evidence_rows(run)}
