"""Phase 11: KPI calculator (all offline, mocked network and judge)."""
import json

import httpx
import pytest

from gtm_crew import kpi
from gtm_crew.fake_llm import FakeLLM
from gtm_crew.flow import GTMFlow
from gtm_crew.main import SAMPLE_BRIEF


def report(run_id="r1", tiers=("primary", "secondary"), latency=120.0, searches=4, limit=6,
           tokens=50_000, prices=("749", "7999"), comp=("Zoho Books", "Vyapar"), market="14.54 Billion"):
    ev = [{"evidence_id": f"EV-{i}", "claim": "c", "source_url": f"https://s{i}.test/p",
           "quality_tier": t} for i, t in enumerate(tiers)]
    return {"run_id": run_id, "evidence_source": "MCP", "warnings": [], "latency_seconds": latency,
            "evidence": ev,
            "plan": {"research_questions": [{"id": "Q1", "question": "size?"},
                                            {"id": "Q2", "question": "pricing?"}]},
            "research": {"search_calls": searches, "search_limit": limit},
            "cost": {"total_tokens": tokens, "estimated_llm_cost_usd": None},
            "analysis": {"market_summary": [{"text": f"Market was US$ {market} in 2025", "evidence_ids": ["EV-0"]}],
                         "competitors": [{"name": n, "positioning": "p", "evidence_ids": ["EV-0"]} for n in comp],
                         "pricing_matrix": [{"competitor": comp[0], "plan": "Paid", "price": f"Rs {prices[0]} to {prices[1]} per month",
                                             "evidence_ids": ["EV-0", "EV-1"]}]},
            "strategy": {"risks": [{"text": "r", "evidence_ids": ["EV-1", "EV-404"]}]}}


def test_source_quality_counts_citations_and_unresolved_ids():
    k = kpi.kpi_source_quality([report()])
    # citations: EV-0 x4 (market, 2 competitors, price row), EV-1 x2, EV-404 x1 -> strong = EV-0 only
    assert k.status == kpi.FAIL and k.measured == "57%" and "4/7" in k.detail
    k2 = kpi.kpi_source_quality([report(tiers=("primary", "top_tier"))])
    assert k2.measured == "86%" and k2.status == kpi.PASS      # 6/7: the unresolved EV-404 counts against
    r = report(tiers=("primary", "secondary", "secondary"))
    r["strategy"] = {"risks": [{"text": "r", "evidence_ids": ["EV-1", "EV-2", "EV-2", "EV-2"]}]}
    assert kpi.kpi_source_quality([r]).status == kpi.FAIL


def test_latency_and_cost():
    assert kpi.kpi_latency([report(latency=899)]).status == kpi.PASS
    assert kpi.kpi_latency([report(latency=899), report("r2", latency=901)]).status == kpi.FAIL
    assert kpi.kpi_latency([{"run_id": "x"}]).status == kpi.NM
    assert kpi.kpi_cost([report()]).status == kpi.PASS
    assert kpi.kpi_cost([report(searches=8, limit=6)]).status == kpi.FAIL
    assert kpi.kpi_cost([report(tokens=500_000)], token_cap=400_000).status == kpi.FAIL
    assert kpi.kpi_cost([{"run_id": "x"}]).status == kpi.NM


def test_reproducibility_same_vs_different_facts():
    a, b = report("a"), report("b")
    assert kpi.kpi_reproducibility([a, b]).status == kpi.PASS
    c = report("c", prices=("500", "900"), comp=("Other", "Vyapar"), market="9 Billion")
    k = kpi.kpi_reproducibility([a, c])
    assert k.status == kpi.FAIL
    assert kpi.kpi_reproducibility([a]).status == kpi.NM
    assert "price:zoho books:749" in kpi.key_facts(a) and "market:14.54billion" in kpi.key_facts(a)
    assert not any(f.endswith(":2025") for f in kpi.key_facts(a))     # years are not facts


def test_rubric_needs_real_ratings(tmp_path):
    assert kpi.kpi_rubric([report()], tmp_path).status == kpi.NM
    (tmp_path / "r1.json").write_text(json.dumps({"clarity": 5, "feasibility": 4, "differentiation": 4}))
    k = kpi.kpi_rubric([report()], tmp_path)
    assert k.status == kpi.PASS and k.measured == "4.33/5"
    (tmp_path / "r1.json").write_text(json.dumps({"clarity": 3, "feasibility": 3, "differentiation": 4}))
    assert kpi.kpi_rubric([report()], tmp_path).status == kpi.FAIL
    (tmp_path / "r1.json").write_text(json.dumps({"clarity": 9, "feasibility": 3, "differentiation": 4}))
    with pytest.raises(ValueError):
        kpi.kpi_rubric([report()], tmp_path)


def test_rate_interactively_validates_input(tmp_path):
    answers = iter(["7", "x", "4", "5", "3", "ok"])
    p = kpi.rate_interactively(report(), tmp_path, "me", ask=lambda _q: next(answers))
    d = json.loads(p.read_text())
    assert (d["clarity"], d["feasibility"], d["differentiation"], d["rater"]) == (4, 5, 3, "me")


def test_link_check_classifies_statuses():
    def handler(req):
        path = req.url.path
        return {"/ok": httpx.Response(200), "/gone": httpx.Response(404), "/wall": httpx.Response(403),
                "/boom": httpx.Response(503)}.get(path) or httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    urls = ["https://a.test/ok", "https://a.test/gone", "https://a.test/wall", "https://a.test/boom",
            "ftp://a.test/x", "http://10.0.0.5/admin"]
    res = kpi.check_links(urls, client=client,
                          resolver=lambda h: ["10.0.0.5"] if h == "10.0.0.5" else ["93.184.216.34"])
    assert [res[u]["status"] for u in urls] == ["ok", "broken", "blocked", "broken", "broken", "skipped"]
    r = report(); r["evidence"] = [{"evidence_id": "E", "source_url": u} for u in urls[:3]]
    k = kpi.kpi_links([r], res)
    assert k.status == kpi.FAIL and "1 broken of 3" in k.detail and "1 blocked" in k.detail
    r["evidence"] = [{"evidence_id": "E", "source_url": urls[0]}, {"evidence_id": "F", "source_url": urls[2]}]
    assert kpi.kpi_links([r], res).status == kpi.PASS        # blocked is unverified, not broken
    assert kpi.kpi_links([r], None).status == kpi.NM


def test_judge_drops_invented_ids_and_retries(monkeypatch):
    r = report()
    good = {"verdicts": [{"question_id": "Q1", "answered": True, "evidence_ids": ["EV-0"], "reason": "x"},
                         {"question_id": "Q2", "answered": True, "evidence_ids": ["EV-FAKE"], "reason": "y"}]}

    class Judge:
        calls = 0

        def call(self, messages):
            Judge.calls += 1
            if Judge.calls == 1:
                raise RuntimeError("503 UNAVAILABLE high demand")
            return "```json\n" + json.dumps(good) + "\n```"

    monkeypatch.setenv("GTM_RETRY_WAITS", "1")
    v = kpi.judge_coverage(r, Judge(), sleep=lambda s: None)
    assert [x["answered"] for x in v] == [True, False]            # invented id -> not answered
    k = kpi.kpi_coverage([r], {"r1": v})
    assert k.status == kpi.FAIL and k.measured == "50%" and "r1:Q2" in k.detail
    assert kpi.kpi_coverage([r], None).status == kpi.NM


def test_mock_runs_are_detected():
    assert kpi.is_mock({"evidence_source": "STUB"})
    assert kpi.is_mock({"evidence": [{"source_url": "https://mock.example/x"}]})
    assert not kpi.is_mock(report())


def test_cli_on_a_real_flow_report_skips_mock_and_never_claims_unmeasured(tmp_path, capsys):
    flow = GTMFlow(llm=FakeLLM(), out_dir=tmp_path / "runs", retry_waits=(0,), sleep=lambda s: None)
    flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    path = tmp_path / "runs" / f"{flow.state.run_id}.json"
    assert kpi.main([str(path)]) == 2                              # stub run is MOCK: dropped
    assert kpi.main([str(path), "--include-mock", "--rubric-dir", str(tmp_path / "none")]) == 0
    out = capsys.readouterr().out
    assert "NOT MEASURED" in out and "Coverage" in out
    # coverage, links, rubric and reproducibility were not measured, so they cannot pass
    assert "Measured 3 of 7" in out or "Measured 4 of 7" in out


def test_year_with_full_stop_is_not_a_fact_and_zero_price_equals_free():
    def rep(price, text):
        return {"analysis": {"competitors": [], "pricing_matrix": [{"competitor": "Acme", "price": price, "plan": "Basic"}],
                             "market_summary": [{"text": text}]}}
    a = kpi.key_facts(rep("Rs 0 per month", "The market grows until 2034."))
    b = kpi.key_facts(rep("Free", "The market grows until 2034"))
    assert not any(f.endswith(":2034") for f in a), a
    assert a == b, (a, b)
