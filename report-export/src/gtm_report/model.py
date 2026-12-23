"""Turn a run report (JSON) into a neutral list of blocks that every renderer understands.

Block kinds: ("title", text) ("subtitle", text) ("banner", text) ("h1", text) ("h2", text)
("p", text) ("bullets", [text, ...]) ("table", header, rows).
Nothing is invented here: every sentence comes from the report, and the evidence appendix lists
the real sources behind every [EV-...] marker.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

Block = tuple


def load_report(path: str | Path) -> dict[str, Any]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(d, list) and d and isinstance(d[0], dict):   # n8n export: [{"json": {...}}]
        d = d[0].get("json", d[0])
    for k in ("run_id", "evidence", "analysis", "strategy", "validation"):
        if k not in d:
            raise ValueError(f"not a run report (missing '{k}')")
    return d


def is_mock(d: dict) -> bool:
    src = str(d.get("evidence_source", "")).lower()
    warns = " ".join(str(w) for w in d.get("warnings") or []).lower()
    if any(x in src for x in ("stub", "mock", "fake")) or "mock data" in warns:
        return True
    return any(str(e.get("source_url", "")).lower().split("//", 1)[-1].split("/", 1)[0]
               .endswith(".example") or str(e.get("title", "")).startswith("MOCK")
               for e in d.get("evidence") or [])


def _cite(ids) -> str:
    return " [" + ", ".join(ids) + "]" if ids else " [UNCITED]"


def _claims(items) -> list[str]:
    return [f"{c.get('text', '')}{_cite(c.get('evidence_ids'))}" for c in items or []] or ["None reported."]


def build_blocks(d: dict) -> list[Block]:
    b: list[Block] = []
    brief, a, s = d.get("brief") or {}, d.get("analysis") or {}, d.get("strategy") or {}
    stats = (d.get("validation") or {}).get("stats") or {}
    b.append(("title", f"Go-to-market plan: {brief.get('company_name', 'Untitled')}"))
    b.append(("subtitle", f"Run {d.get('run_id')} | {d.get('implementation', '')} | "
                          f"status: {d.get('status')}"))
    if is_mock(d):
        b.append(("banner", "MOCK DATA: this report was produced with stub tools. "
                            "It shows the pipeline works, not real research."))
    if d.get("data_label"):
        b.append(("banner", str(d["data_label"])))
    b.append(("h1", "1. Brief"))
    b.append(("table", ["Field", "Value"], [[k.replace("_", " ").title(),
              ", ".join(v) if isinstance(v, list) else str(v)] for k, v in brief.items()]))

    b.append(("h1", "2. Market summary"))
    b.append(("bullets", _claims(a.get("market_summary"))))

    b.append(("h1", "3. Competitors"))
    for c in a.get("competitors") or []:
        b.append(("h2", str(c.get("name"))))
        b.append(("p", f"{c.get('positioning', '')}{_cite(c.get('evidence_ids'))}"))
        b.append(("p", "Strengths"))
        b.append(("bullets", _claims(c.get("strengths"))))
        b.append(("p", "Weaknesses"))
        b.append(("bullets", _claims(c.get("weaknesses"))))

    b.append(("h1", "4. Pricing matrix"))
    pm = a.get("pricing_matrix") or []
    b.append(("table", ["Competitor", "Plan", "Price", "Notes", "Evidence"],
              [[p.get("competitor", ""), p.get("plan", ""), p.get("price", ""), p.get("notes", ""),
                ", ".join(p.get("evidence_ids") or []) or "UNCITED"] for p in pm],
              [0.17, 0.15, 0.20, 0.26, 0.22])
              if pm else ("p", "No pricing rows were found."))

    b.append(("h1", "5. SWOT"))
    sw = a.get("swot") or {}
    for k in ("strengths", "weaknesses", "opportunities", "threats"):
        b.append(("h2", k.title()))
        b.append(("bullets", _claims(sw.get(k))))

    b.append(("h1", "6. Marketing mix (4P + people, process, physical evidence)"))
    mm = a.get("marketing_mix") or {}
    for k in ("product", "price", "place", "promotion", "people", "process", "physical_evidence"):
        b.append(("h2", k.replace("_", " ").title()))
        b.append(("bullets", _claims(mm.get(k))))

    b.append(("h1", "7. Go-to-market strategy"))
    icp = s.get("icp") or {}
    b.append(("h2", "Ideal customer profile"))
    b.append(("p", str(icp.get("description", ""))))
    b.append(("p", "Firmographics"))
    b.append(("bullets", _claims(icp.get("firmographics"))))
    b.append(("p", "Pain points"))
    b.append(("bullets", _claims(icp.get("pain_points"))))
    b.append(("h2", "Value proposition"))
    vp = s.get("value_proposition") or {}
    b.append(("p", f"{vp.get('text', '')}{_cite(vp.get('evidence_ids'))}"))
    b.append(("h2", "Messaging"))
    b.append(("bullets", [f"{m.get('audience')}: {m.get('message')}{_cite(m.get('evidence_ids'))}"
                          for m in s.get("messaging") or []] or ["None reported."]))
    b.append(("h2", "Channels"))
    b.append(("table", ["Channel", "Rationale", "Evidence"],
              [[c.get("name", ""), c.get("rationale", ""), ", ".join(c.get("evidence_ids") or [])
                or "UNCITED"] for c in s.get("channels") or []], [0.25, 0.50, 0.25]))
    b.append(("h2", "Launch plan"))
    for ph in s.get("launch_plan") or []:
        b.append(("p", f"{ph.get('window')}: {ph.get('objective')}"))
        b.append(("bullets", _claims(ph.get("actions"))))
    b.append(("h2", "Risks"))
    b.append(("bullets", _claims(s.get("risks"))))

    b.append(("h1", "Appendix A. Evidence"))
    b.append(("table", ["ID", "Tier", "Source", "Claim"],
              [[e.get("evidence_id", ""), e.get("quality_tier", "unknown"),
                f"{e.get('title', '')} {e.get('source_url', '')}".strip(), e.get("claim", "")]
               for e in d.get("evidence") or []], [0.15, 0.10, 0.37, 0.38]))
    b.append(("h1", "Appendix B. Run quality (this run only)"))
    tiers = stats.get("evidence_tiers") or {}
    rc = d.get("research") or {}
    rows = [["Claims / uncited", f"{stats.get('claims')} / {stats.get('uncited')}"],
            ["Citation rate", f"{(stats.get('citation_rate') or 0):.0%}"],
            ["Unresolved evidence IDs", str(stats.get("unresolved_ids"))],
            ["Evidence tiers", ", ".join(f"{k}: {v}" for k, v in tiers.items())],
            ["Primary or top-tier share", f"{(stats.get('strong_source_share') or 0):.0%}"],
            ["Searches used", f"{rc.get('search_calls')} of {rc.get('search_limit')}"],
            ["Latency", f"{(d.get('latency_seconds') or 0) / 60:.1f} min"]]
    b.append(("table", ["Measure", "Value"], rows))
    gaps = rc.get("gaps") or []
    if gaps:
        b.append(("h2", "Gaps reported by the Research Agent"))
        b.append(("bullets", [str(g) for g in gaps]))
    b.append(("p", "One run cannot prove the capstone KPIs. Rubric score, reproducibility, cost "
                   "and link checks are measured separately in the benchmark."))
    return b
