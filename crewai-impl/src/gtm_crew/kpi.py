"""Capstone KPI calculator (Phase 11). Works on run reports from BOTH implementations
(CrewAI ``output/runs/*.json`` and the n8n Final Validation Gate output: same JSON shape).

Each KPI is computed from measured data only. If the data needed is missing, the KPI is
"NOT MEASURED": never guessed, never assumed to pass. Definitions (the capstone wording
first, then exactly what is measured here):

1. Coverage >= 90% of research questions answered with linked sources.
   Measured: an independent LLM judge reads each research question and the saved evidence and
   says which questions the evidence answers, citing evidence ids. Ids that do not exist are
   dropped. A question counts as answered only with >= 1 valid evidence id. This is an LLM
   judgement: spot-check it (the per-question verdicts are printed).
2. Source quality >= 80% citations from top-tier or primary sources.
   Measured per CITATION: every evidence id cited in the analysis and strategy counts once per
   citation; ids that are not in the evidence list count as not strong.
3. 0% broken links. Measured: every evidence URL is requested. 404/410/5xx/DNS/timeouts are
   broken. 401/403/429 (bot walls) are "blocked": not counted broken, but reported, because
   they need a human check.
4. Latency < 15 min, brief to drafted strategy (report ``latency_seconds``; Google Docs
   upload time is not included).
5. Strategy quality: human rubric >= 4/5, mean of clarity, feasibility, differentiation, rated
   by a person (``gtm-kpi --rate``). The rater should say who they are in the file.
6. Reproducibility >= 80% consistent facts across runs of the SAME brief. Measured: key facts
   (competitor names, price figures per competitor, market-size figures) are extracted from
   each run; the score is the mean pairwise Jaccard overlap of the fact sets.
   Repeated identical searches hit the MCP cache, so this tests the model's consistency, not
   fresh search results.
7. Cost within budget cap. Measured in units, not guessed dollars: live searches within the
   run's search limit, LLM tokens within GTM_TOKEN_CAP (default 400000), and, only if prices
   are configured, estimated dollars within the budget.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import socket
import sys
from dataclasses import asdict, dataclass
from itertools import combinations
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from .schemas import iter_cited_items

TARGETS = {"coverage": 0.90, "strong_citations": 0.80, "broken_links": 0.0,
           "latency_s": 900.0, "rubric": 4.0, "reproducibility": 0.80}
STRONG = {"primary", "top_tier"}
PASS, FAIL, NM = "PASS", "FAIL", "NOT MEASURED"


@dataclass
class Kpi:
    name: str
    target: str
    measured: str
    status: str
    detail: str = ""


# --------------------------------------------------------------------------- helpers
def is_mock(report: dict) -> bool:
    src = str(report.get("evidence_source", "")).lower()
    if any(w in src for w in ("stub", "mock", "fake")):
        return True
    if any("mock data" in w.lower() or "stub tools" in w.lower()
           for w in report.get("warnings", [])):
        return True
    for e in report.get("evidence", []):
        host = (urlparse(e.get("source_url", "")).hostname or "").lower()
        if host.endswith(".example") or str(e.get("title", "")).upper().startswith("MOCK"):
            return True
    return False


def load_reports(paths: list[str | Path]) -> list[dict]:
    out = []
    for p in paths:
        r = json.loads(Path(p).read_text(encoding="utf-8"))
        r.setdefault("run_id", Path(p).stem)
        out.append(r)
    return out


def cited_ids(report: dict) -> list[str]:
    ids: list[str] = []
    for part in ("analysis", "strategy"):
        for item in iter_cited_items(report.get(part) or {}):
            ids.extend(item.get("evidence_ids", []))
    return ids


# --------------------------------------------------------------------------- 2 source quality
def kpi_source_quality(reports: list[dict]) -> Kpi:
    total = strong = 0
    ev_total = ev_strong = 0
    for r in reports:
        tier = {e["evidence_id"]: e.get("quality_tier", "unknown") for e in r.get("evidence", [])}
        for cid in cited_ids(r):
            total += 1
            strong += tier.get(cid) in STRONG
        ev_total += len(tier)
        ev_strong += sum(t in STRONG for t in tier.values())
    if not total:
        return Kpi("Source quality", ">= 80% strong citations", "-", NM, "no citations found")
    share = strong / total
    return Kpi("Source quality", ">= 80% top-tier or primary citations", f"{share:.0%}",
               PASS if share >= TARGETS["strong_citations"] else FAIL,
               f"{strong}/{total} citations; {ev_strong}/{ev_total} evidence items strong "
               f"(n={len(reports)} run(s), {ev_total} evidence items in total)")


# --------------------------------------------------------------------------- 4 latency
def kpi_latency(reports: list[dict]) -> Kpi:
    vals = [r["latency_seconds"] for r in reports if isinstance(r.get("latency_seconds"), (int, float))]
    if not vals:
        return Kpi("Latency", "< 15 min", "-", NM, "no latency in the reports")
    worst = max(vals)
    return Kpi("Latency", "< 15 min per run", f"max {worst / 60:.1f} min",
               PASS if worst < TARGETS["latency_s"] else FAIL,
               f"mean {sum(vals) / len(vals) / 60:.1f} min over {len(vals)} run(s)")


# --------------------------------------------------------------------------- 7 cost
def kpi_cost(reports: list[dict], token_cap: int | None = None) -> Kpi:
    cap = token_cap or int(os.environ.get("GTM_TOKEN_CAP", "400000") or 400000)
    problems: list[str] = []
    parts: list[str] = []
    measured_any = False
    searches, tokens, dollars = [], [], []
    for r in reports:
        rs = r.get("research", {})
        if "search_calls" in rs:
            measured_any = True
            searches.append(rs["search_calls"])
            if rs["search_calls"] > rs.get("search_limit", 10 ** 9):
                problems.append(f"{r['run_id']}: {rs['search_calls']} searches over the limit "
                                f"{rs.get('search_limit')}")
        c = r.get("cost") or {}
        if c.get("total_tokens"):
            measured_any = True
            tokens.append(c["total_tokens"])
            if c["total_tokens"] > cap:
                problems.append(f"{r['run_id']}: {c['total_tokens']} tokens over the cap {cap}")
        if c.get("estimated_llm_cost_usd") is not None:
            dollars.append(c["estimated_llm_cost_usd"])
    if not measured_any:
        return Kpi("Cost", "within budget cap", "-", NM, "no search or token data in the reports")
    if searches:
        parts.append(f"searches max {max(searches)}")
    if tokens:
        parts.append(f"tokens max {max(tokens)} (cap {cap})")
    else:
        parts.append("tokens not reported")
    parts.append(f"dollars max {max(dollars):.4f}" if dollars else "dollars not priced (free tier)")
    return Kpi("Cost", "within search and token caps", "; ".join(parts),
               FAIL if problems else PASS, "; ".join(problems) or f"n={len(reports)} run(s)")


# --------------------------------------------------------------------------- 6 reproducibility
_NUM = re.compile(r"(\d[\d,]*\.?\d*)\s*(billion|million|bn|mn|crore|lakh|%|percent)?", re.I)


def _norm_num(s: str) -> str:
    s = s.replace(",", "").rstrip(".")   # "2034." is the year 2034 followed by a full stop
    return s[:-2] if s.endswith(".0") else s


def key_facts(report: dict) -> set[str]:
    facts: set[str] = set()
    a = report.get("analysis") or {}
    for c in a.get("competitors", []):
        name = re.sub(r"[^a-z0-9 ]", "", str(c.get("name", "")).lower()).strip()
        if name:
            facts.add(f"comp:{name}")
    for row in a.get("pricing_matrix", []):
        who = re.sub(r"[^a-z0-9 ]", "", str(row.get("competitor", "")).lower()).strip()
        text = f"{row.get('price', '')}"
        for num, _unit in _NUM.findall(text):
            n = _norm_num(num)
            # a price of 0 and the word "free" are the same fact
            facts.add(f"price:{who}:free" if float(n) == 0 else f"price:{who}:{n}")
        if "free" in text.lower() or "free" in str(row.get("plan", "")).lower():
            facts.add(f"price:{who}:free")
    for claim in a.get("market_summary", []):
        for num, unit in _NUM.findall(str(claim.get("text", ""))):
            n = _norm_num(num)
            if not unit and re.fullmatch(r"(19|20)\d\d", n):
                continue   # a year, not a fact
            if unit or len(n.replace(".", "")) >= 4:
                facts.add(f"market:{n}{unit.lower()}")
    return facts


def kpi_reproducibility(reports: list[dict]) -> Kpi:
    sets = [key_facts(r) for r in reports]
    if len(reports) < 2:
        return Kpi("Reproducibility", ">= 80% consistent facts", "-", NM,
                   "needs >= 2 runs of the same brief")
    scores = []
    for a, b in combinations(sets, 2):
        union = a | b
        if union:
            scores.append(len(a & b) / len(union))
    if not scores:
        return Kpi("Reproducibility", ">= 80% consistent facts", "-", NM, "no facts extracted")
    mean = sum(scores) / len(scores)
    allsets = set.intersection(*sets)
    union_all = set.union(*sets)
    return Kpi("Reproducibility", ">= 80% consistent facts", f"{mean:.0%}",
               PASS if mean >= TARGETS["reproducibility"] else FAIL,
               f"mean pairwise overlap of key facts over {len(reports)} runs; "
               f"{len(allsets)} of {len(union_all)} facts appear in every run")


# --------------------------------------------------------------------------- 5 rubric
CRITERIA = ("clarity", "feasibility", "differentiation")


def load_rubric(run_id: str, rubric_dir: Path) -> dict | None:
    p = Path(rubric_dir) / f"{run_id}.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    for c in CRITERIA:
        v = d.get(c)
        if not isinstance(v, (int, float)) or not 1 <= v <= 5:
            raise ValueError(f"{p.name}: '{c}' must be a number from 1 to 5")
    return d


def kpi_rubric(reports: list[dict], rubric_dir: Path | None) -> Kpi:
    scores, rated = [], 0
    for r in reports:
        d = load_rubric(r["run_id"], rubric_dir) if rubric_dir else None
        if d:
            rated += 1
            scores.append(sum(d[c] for c in CRITERIA) / len(CRITERIA))
    if not scores:
        return Kpi("Strategy quality", "human rubric >= 4/5", "-", NM, "no human ratings yet")
    mean = sum(scores) / len(scores)
    return Kpi("Strategy quality", "human rubric >= 4/5", f"{mean:.2f}/5",
               PASS if mean >= TARGETS["rubric"] else FAIL,
               f"mean of clarity, feasibility, differentiation; {rated}/{len(reports)} run(s) rated")


# --------------------------------------------------------------------------- 3 links
def _public(host: str, resolver: Callable[[str], list[str]] | None = None) -> bool:
    try:
        ips = (resolver or (lambda h: [i[4][0] for i in socket.getaddrinfo(h, None)]))(host)
    except OSError:
        return True   # cannot resolve: let the request fail and count as broken
    return all(not (ipaddress.ip_address(ip).is_private or ipaddress.ip_address(ip).is_loopback
                    or ipaddress.ip_address(ip).is_link_local) for ip in ips)


def check_links(urls: list[str], *, client: Any = None,
                resolver: Callable[[str], list[str]] | None = None) -> dict[str, dict]:
    """Status of each URL: ok | broken | blocked | skipped."""
    import httpx
    own = client is None
    client = client or httpx.Client(timeout=15, follow_redirects=True, headers={
        "User-Agent": "Mozilla/5.0 (compatible; gtm-kpi-linkcheck)"})
    out: dict[str, dict] = {}
    try:
        for url in dict.fromkeys(urls):
            u = urlparse(url)
            if u.scheme not in ("http", "https") or not u.hostname:
                out[url] = {"status": "broken", "code": None, "note": "not an http(s) URL"}
                continue
            if not _public(u.hostname, resolver):
                out[url] = {"status": "skipped", "code": None, "note": "private address refused"}
                continue
            code, note = None, ""
            for attempt in range(2):
                try:
                    resp = client.get(url)
                    code = resp.status_code
                    if code < 500:
                        break
                except Exception as exc:  # noqa: BLE001
                    note = type(exc).__name__
            if code is None:
                out[url] = {"status": "broken", "code": None, "note": note or "no response"}
            elif code in (401, 403, 429, 999):
                out[url] = {"status": "blocked", "code": code, "note": "bot wall: check by hand"}
            elif code < 400:
                out[url] = {"status": "ok", "code": code, "note": ""}
            else:
                out[url] = {"status": "broken", "code": code, "note": ""}
    finally:
        if own:
            client.close()
    return out


def kpi_links(reports: list[dict], results: dict[str, dict] | None) -> Kpi:
    if results is None:
        return Kpi("Broken links", "0%", "-", NM, "link check not run (use --links)")
    urls = {e["source_url"] for r in reports for e in r.get("evidence", []) if e.get("source_url")}
    rows = [results[u] for u in urls if u in results]
    if not rows:
        return Kpi("Broken links", "0%", "-", NM, "no evidence URLs")
    broken = [u for u in urls if results.get(u, {}).get("status") == "broken"]
    blocked = sum(results[u]["status"] == "blocked" for u in urls if u in results)
    skipped = sum(results[u]["status"] == "skipped" for u in urls if u in results)
    rate = len(broken) / len(rows)
    detail = f"{len(broken)} broken of {len(rows)} unique URLs; {blocked} blocked (unverified); " \
             f"{skipped} skipped"
    if broken:
        detail += " | broken: " + ", ".join(sorted(urlparse(u).hostname or u for u in broken))
    return Kpi("Broken links", "0%", f"{rate:.0%}", PASS if not broken else FAIL, detail)


# --------------------------------------------------------------------------- 1 coverage (LLM judge)
JUDGE_SYSTEM = ("You are a strict research auditor. For each research question decide whether the "
                "EVIDENCE answers it. A question is answered only if at least one evidence item "
                "directly supports an answer. Reply with JSON only.")


def _judge_prompt(report: dict) -> str:
    qs = [{"id": q["id"], "question": q["question"]}
          for q in (report.get("plan") or {}).get("research_questions", [])]
    ev = [{"evidence_id": e["evidence_id"], "claim": e.get("claim", ""),
           "url": e.get("source_url", "")} for e in report.get("evidence", [])]
    return ("QUESTIONS:\n" + json.dumps(qs, ensure_ascii=False, indent=1)
            + "\n\nEVIDENCE:\n" + json.dumps(ev, ensure_ascii=False, indent=1)
            + '\n\nReturn {"verdicts":[{"question_id":"Q1","answered":true,'
              '"evidence_ids":["EV-..."],"reason":"one short sentence"}]} with one verdict '
              "per question. Use only evidence ids from the list.")


def parse_judge(text: str, report: dict) -> list[dict]:
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0)) if m else {}
    known = {e["evidence_id"] for e in report.get("evidence", [])}
    by_id = {v.get("question_id"): v for v in data.get("verdicts", []) if isinstance(v, dict)}
    out = []
    for q in (report.get("plan") or {}).get("research_questions", []):
        v = by_id.get(q["id"], {})
        ids = [i for i in v.get("evidence_ids", []) if i in known]
        out.append({"question_id": q["id"], "question": q["question"],
                    "answered": bool(v.get("answered")) and bool(ids),
                    "evidence_ids": ids, "reason": str(v.get("reason", ""))[:200]})
    return out


def judge_coverage(report: dict, llm: Any, sleep: Callable[[float], None] | None = None) -> list[dict]:
    import time

    from .retry import is_transient, waits_from_env
    sleep = sleep or time.sleep
    msgs = [{"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": _judge_prompt(report)}]
    waits = waits_from_env()
    for attempt in range(len(waits) + 1):
        try:
            return parse_judge(str(llm.call(msgs)), report)
        except Exception as exc:  # noqa: BLE001
            if attempt >= len(waits) or not is_transient(exc):
                raise
            sleep(waits[attempt])
    return []


def kpi_coverage(reports: list[dict], verdicts: dict[str, list[dict]] | None) -> Kpi:
    if not verdicts:
        return Kpi("Coverage", ">= 90% questions answered", "-", NM,
                   "judge not run (use --judge)")
    total = sum(len(v) for v in verdicts.values())
    answered = sum(x["answered"] for v in verdicts.values() for x in v)
    if not total:
        return Kpi("Coverage", ">= 90% questions answered", "-", NM, "no research questions")
    share = answered / total
    missed = [f"{rid}:{x['question_id']}" for rid, v in verdicts.items() for x in v if not x["answered"]]
    return Kpi("Coverage", ">= 90% questions answered with linked sources", f"{share:.0%}",
               PASS if share >= TARGETS["coverage"] else FAIL,
               f"{answered}/{total} questions (LLM-judged, spot-check it)"
               + (f"; unanswered: {', '.join(missed)}" if missed else ""))


# --------------------------------------------------------------------------- evaluate + render
def evaluate(reports: list[dict], *, verdicts: dict | None = None, link_results: dict | None = None,
             rubric_dir: Path | None = None, token_cap: int | None = None) -> list[Kpi]:
    return [kpi_coverage(reports, verdicts), kpi_source_quality(reports),
            kpi_links(reports, link_results), kpi_latency(reports),
            kpi_rubric(reports, rubric_dir), kpi_reproducibility(reports),
            kpi_cost(reports, token_cap)]


def render_markdown(kpis: list[Kpi], reports: list[dict]) -> str:
    lines = [f"KPI results for {len(reports)} run(s): " + ", ".join(r["run_id"] for r in reports), "",
             "| KPI | Target | Measured | Status | Notes |", "|---|---|---|---|---|"]
    for k in kpis:
        lines.append(f"| {k.name} | {k.target} | {k.measured} | **{k.status}** | {k.detail} |")
    n = {s: sum(k.status == s for k in kpis) for s in (PASS, FAIL, NM)}
    lines += ["", f"Measured {n[PASS] + n[FAIL]} of {len(kpis)} KPIs: {n[PASS]} passed, "
                  f"{n[FAIL]} failed, {n[NM]} not measured."]
    return "\n".join(lines)


def rate_interactively(report: dict, rubric_dir: Path, rater: str,
                       ask: Callable[[str], str] = input) -> Path:
    rubric_dir.mkdir(parents=True, exist_ok=True)
    d: dict[str, Any] = {"run_id": report["run_id"], "rater": rater}
    for c in CRITERIA:
        while True:
            raw = ask(f"{c} (1-5): ").strip()
            if raw in {"1", "2", "3", "4", "5"}:
                d[c] = int(raw)
                break
            print("Type one whole number from 1 to 5.")
    d["notes"] = ask("notes (optional, press Enter to skip): ").strip()
    p = rubric_dir / f"{report['run_id']}.json"
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gtm-kpi", description="Measure the capstone KPIs from run reports.")
    ap.add_argument("reports", nargs="+", help="run report JSON files (same brief for reproducibility)")
    ap.add_argument("--links", action="store_true", help="request every evidence URL (no API cost)")
    ap.add_argument("--judge", action="store_true", help="LLM-judge coverage (Gemini tokens, no searches)")
    ap.add_argument("--rate", action="store_true", help="enter the human rubric for each report")
    ap.add_argument("--rater", default="", help="who is rating (for --rate)")
    ap.add_argument("--rubric-dir", default="../benchmarks/rubric")
    ap.add_argument("--include-mock", action="store_true", help="do not drop MOCK (stub) runs")
    ap.add_argument("--md-out", help="also write the table to this Markdown file")
    ap.add_argument("--json-out", help="also write the KPIs and verdicts to this JSON file")
    args = ap.parse_args(argv)

    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True))

    reports = load_reports(args.reports)
    mocks = [r["run_id"] for r in reports if is_mock(r)]
    if mocks and not args.include_mock:
        print(f"Skipping MOCK run(s) (stub data, not evidence): {', '.join(mocks)}", file=sys.stderr)
        reports = [r for r in reports if r["run_id"] not in mocks]
    if not reports:
        print("No real runs to measure.", file=sys.stderr)
        return 2
    rubric_dir = Path(args.rubric_dir)

    if args.rate:
        for r in reports:
            print(f"\nRate run {r['run_id']} after reading its strategy (1 = poor, 5 = excellent).")
            print("Saved:", rate_interactively(r, rubric_dir, args.rater or "unnamed rater"))

    verdicts = None
    if args.judge:
        from .llm import get_llm
        llm = get_llm()
        verdicts = {r["run_id"]: judge_coverage(r, llm) for r in reports}
    results = None
    if args.links:
        results = check_links([e["source_url"] for r in reports for e in r.get("evidence", [])
                               if e.get("source_url")])
    kpis = evaluate(reports, verdicts=verdicts, link_results=results, rubric_dir=rubric_dir)
    md = render_markdown(kpis, reports)
    print("\n" + md)
    if verdicts:
        print("\nCoverage verdicts (spot-check these):")
        for rid, vs in verdicts.items():
            for v in vs:
                print(f"  {rid} {v['question_id']}: {'ANSWERED' if v['answered'] else 'NOT answered'}"
                      f" {v['evidence_ids']} - {v['reason']}")
    if args.md_out:
        Path(args.md_out).write_text(md + "\n", encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(
            {"kpis": [asdict(k) for k in kpis], "coverage_verdicts": verdicts,
             "links": results, "runs": [r["run_id"] for r in reports]}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
