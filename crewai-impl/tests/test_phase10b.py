"""Phase 10b: source policy, cost-aware search budget and failure injection (all offline)."""
import json
from types import SimpleNamespace

import pytest

from gtm_crew.backends import McpBackend
from gtm_crew.fake_llm import FakeLLM
from gtm_crew.flow import GTMFlow
from gtm_crew.main import SAMPLE_BRIEF, SAMPLE_OFFICIAL_DOMAINS
from gtm_crew.sourcepolicy import (apply_official_domains, host_of, parse_official_domains,
                                   search_cost)
from test_retry import FlakyLLM


def run(tmp_path, llm=None, backend_factory=None, official=None, waits=(0, 0), **limits):
    flow = GTMFlow(llm=llm or FakeLLM(), backend_factory=backend_factory,
                   out_dir=tmp_path / "runs", retry_waits=waits, sleep=lambda s: None)
    flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6, **limits},
                         "official_domains": official or {}})
    return flow


def log_events(flow):
    return [json.loads(x) for x in open(flow._log.path, encoding="utf-8")]


# ------------------------------------------------------------- source policy
def ev(i, url, tier="secondary"):
    return {"evidence_id": f"EV-{i:010d}", "source_url": url, "quality_tier": tier}


def test_official_domain_becomes_primary_and_lookalikes_do_not():
    items = [ev(1, "https://vyaparapp.in/pricing"), ev(2, "https://www.zoho.com/in/books/"),
             ev(3, "https://books.zoho.com/x"), ev(4, "https://notzoho.com/p"),
             ev(5, "https://zoho.com.evil.io/p"), ev(6, "https://reddit.com/r/zoho"),
             ev(7, "https://vyaparapp.in/x", tier="primary")]
    out, changes = apply_official_domains(items, {"Vyapar": "vyaparapp.in", "Zoho": "zoho.com"})
    tiers = {e["evidence_id"]: e["quality_tier"] for e in out}
    assert [tiers[f"EV-{i:010d}"] for i in (1, 2, 3)] == ["primary"] * 3
    assert [tiers[f"EV-{i:010d}"] for i in (4, 5, 6)] == ["secondary"] * 3
    assert sorted(c["evidence_id"] for c in changes) == [f"EV-{i:010d}" for i in (1, 2, 3)]
    assert items[0]["quality_tier"] == "secondary"          # input list is not mutated


def test_no_official_domains_changes_nothing():
    out, changes = apply_official_domains([ev(1, "https://zoho.com/x")], {})
    assert changes == [] and out[0]["quality_tier"] == "secondary"


def test_parse_official_domains():
    assert parse_official_domains("Zoho Books=https://www.zoho.com/in, Vyapar = vyaparapp.in,bad") \
        == {"Zoho Books": "zoho.com", "Vyapar": "vyaparapp.in"}
    assert host_of("HTTPS://WWW.Example.COM/a") == "example.com"
    assert SAMPLE_OFFICIAL_DOMAINS["Vyapar"] == "vyaparapp.in"


def test_stub_run_applies_official_domain_and_reports_it(tmp_path):
    flow = run(tmp_path, official={"Mock vendor": "mock.example"})
    r = flow.state.report
    assert r["source_policy"]["reclassified"], "stub evidence lives on mock.example"
    assert r["validation"]["stats"]["strong_source_share"] > 0
    assert any("re-tiered" in w for w in r["warnings"])
    assert any(e["event"] == "source_policy" for e in log_events(flow))


# ------------------------------------------------------------- search budget
def test_search_cost_counts_real_queries():
    assert search_cost("search_market_information", {"query": "x"}) == 1
    assert search_cost("search_competitors", {"product_description": "p" * 12}) == 1
    assert search_cost("search_competitors", {"industry": "SaaS", "known_competitors": ["A"]}) == 3
    assert search_cost("collect_pricing_information", {"product_name": "A"}) == 1
    assert search_cost("collect_pricing_information", {"product_name": "A", "website": "a.com"}) == 2
    assert search_cost("get_competitor_information", {"website": ""}) == 1
    assert search_cost("get_competitor_information", {"website": "a.com"}) == 2


def test_guard_blocks_a_call_that_would_overspend():
    be = McpBackend(3, "http://127.0.0.1:9/mcp")
    call = lambda tool, **inp: be._before(  # noqa: E731
        SimpleNamespace(tool_name=f"mcp_127_0_0_1_8001_mcp_{tool}", tool_input=inp))
    assert call("collect_pricing_information", website="a.com") is None      # 2 of 3 used
    assert call("collect_pricing_information", website="b.com") is False     # 2 more -> refused
    assert call("search_market_information", query="q") is None              # 1 more -> 3 of 3
    assert call("search_market_information", query="q2") is False
    assert be.store.search_calls == 3 and be.store.refused_searches == 2
    assert call("save_research_evidence", url="u") is None                   # free, never blocked


# ------------------------------------------------------------- failure injection
def test_timeout_and_rate_limit_are_retried(tmp_path):
    llm = FlakyLLM("Analyst Agent", fail_first=2, error=TimeoutError("Request timed out"))
    r = run(tmp_path, llm).state.report
    assert r["status"] == "completed"
    assert r["llm_retries"] and {x["step"] for x in r["llm_retries"]} == {"analyze"}
    llm = FlakyLLM("Strategy Agent", fail_first=2,
                   error=RuntimeError("429 RESOURCE_EXHAUSTED quota"))
    r = run(tmp_path, llm).state.report
    assert r["llm_retries"] and {x["step"] for x in r["llm_retries"]} == {"strategize"}


def test_invalid_json_from_the_model_fails_cleanly_and_is_logged(tmp_path):
    class BadJson(FakeLLM):
        def call(self, messages, *a, **k):
            system = messages[0]["content"] if isinstance(messages, list) else ""
            if "You are Head Planner" in system:
                return "Thought: I now know the final answer\nFinal Answer: {not valid json"
            return super().call(messages, *a, **k)

    flow = GTMFlow(llm=BadJson(), out_dir=tmp_path / "r", retry_waits=(0,), sleep=lambda s: None)
    with pytest.raises(Exception):
        flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    assert flow.state.retries == []                       # bad output is not a transient error
    assert not list((tmp_path / "r").glob("*.json"))      # no report is written for a failed run
    failed = [e for e in log_events(flow) if e["event"] == "step_failed"]
    assert [e["step"] for e in failed] == ["plan"] and failed[0]["reason"] == "invalid_output"


def test_research_that_saves_nothing_stops_the_run(tmp_path):
    class Lazy(FakeLLM):
        def _research(self, msgs, full, system):
            return self._final({"saved_evidence_ids": [], "gaps": ["nothing"], "notes": ""})

    flow = GTMFlow(llm=Lazy(), out_dir=tmp_path / "r", retry_waits=(0,), sleep=lambda s: None)
    with pytest.raises(ValueError, match="no saved evidence"):
        flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    failed = [e for e in log_events(flow) if e["event"] == "step_failed"]
    assert [e["step"] for e in failed] == ["research"]


def test_mcp_server_down_fails_early_with_a_clear_message(tmp_path):
    factory = lambda n: McpBackend(n, "http://127.0.0.1:9/mcp")  # noqa: E731  (closed port)
    flow = GTMFlow(llm=FakeLLM(), backend_factory=factory, out_dir=tmp_path / "r",
                   retry_waits=(0,), sleep=lambda s: None)
    with pytest.raises(RuntimeError, match="MCP server not reachable"):
        flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    ev_ = log_events(flow)
    assert [e["event"] for e in ev_] == ["run_start", "preflight_failed"]   # no step ever ran


def test_uncited_and_unknown_ids_send_the_run_to_review(tmp_path):
    r = run(tmp_path, FakeLLM(uncited_claims=20, bad_evidence_id=True)).state.report
    assert r["status"] == "needs_review" and r["validation"]["issues"]


# ------------------------------------------------------------- budget reserve (Phase 10d)
def test_reserve_keeps_budget_for_official_sites():
    from gtm_crew.tools_stub import EvidenceStore
    st = EvidenceStore(6)
    st.configure_official({"a.com", "b.com"})
    assert [st.try_search(1), st.try_search(1)] == [True, True]    # 2 generic: leaves 4 reserved
    assert st.try_search(1) is False and st.refused_by_reserve == 1
    assert st.try_search(2, covers="a.com") is True               # may use the reserve
    assert st.try_search(1) is False                              # 4 used + 1 + 2 reserved > 6
    assert st.try_search(2, covers="b.com") is True
    assert st.search_calls == 6 and st.covered == {"a.com", "b.com"}
    assert st.try_search(2, covers="a.com") is False              # budget is hard


def test_reserve_never_starves_generic_search_completely():
    from gtm_crew.tools_stub import EvidenceStore
    st = EvidenceStore(3)                       # tiny budget, two official sites
    st.configure_official({"a.com", "b.com"})
    assert st.try_search(1) is True             # reserve is capped at max - 2 = 1, so generic
    assert st.try_search(1) is True             # searches keep 2 of the 3 queries
    assert st.try_search(1) is False
    st2 = EvidenceStore(2)
    st2.configure_official({"a.com"})
    assert st2.try_search(1) and st2.try_search(1)        # budget of 2: no reserve at all


def test_only_a_lookup_of_the_official_site_covers_it():
    be = McpBackend(8, "http://127.0.0.1:9/mcp")
    be.configure_official({"Zoho": "zoho.com"})
    call = lambda tool, **inp: be._before(  # noqa: E731
        SimpleNamespace(tool_name=f"mcp_127_0_0_1_8001_mcp_{tool}", tool_input=inp))
    assert call("collect_pricing_information", website="https://notzoho.com") is None
    assert be.store.covered == set()                               # look-alike does not cover
    assert call("collect_pricing_information", website="https://www.zoho.com/in/books") is None
    assert be.store.covered == {"zoho.com"}
    assert call("get_competitor_information", competitor_name="Zoho") is None   # no website
    assert be.store.refused_searches == 0


def test_flow_warns_when_an_official_site_was_never_looked_up(tmp_path):
    from gtm_crew.backends import StubBackend

    class Reserving(StubBackend):
        label = "MCP"      # behaves like MCP for the reserve and the warning

        def configure_official(self, official):
            self.store.configure_official({host_of(d) for d in official.values()})

    from gtm_crew.sourcepolicy import host_of
    flow = run(tmp_path, backend_factory=Reserving, official={"Vendor": "vendor.example.com"})
    r = flow.state.report
    assert r["research"]["official_covered"] == []
    assert r["research"]["refused_by_reserve"] >= 1
    assert any("No lookup of the official site" in w for w in r["warnings"])


def test_research_prompt_requires_coverage_check_and_full_urls():
    from gtm_crew.crews import build_research_crew
    from gtm_crew.schemas import Brief, Limits, Plan
    import inspect
    src = inspect.getsource(build_research_crew)
    assert "COVERAGE CHECK" in src
    assert "https://" in src
    assert "EVERY question" in src
