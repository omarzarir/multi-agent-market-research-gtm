"""Phase 10a: run log, per-step timing, token and cost tracking, secret redaction."""
import json

import pytest

from gtm_crew.fake_llm import FakeLLM
from gtm_crew.flow import GTMFlow
from gtm_crew.main import SAMPLE_BRIEF
from gtm_crew.telemetry import Telemetry, redact
from test_retry import FlakyLLM


def run(tmp_path, llm=None, waits=(0, 0)):
    flow = GTMFlow(llm=llm or FakeLLM(), out_dir=tmp_path / "runs", retry_waits=waits,
                   sleep=lambda s: None)
    flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    return flow


def events(report):
    with open(report["log_file"], encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def test_redact_removes_keys():
    fake_gemini_new = "AQ.A" + "b" * 40
    fake_gemini_old = "AIza" + "c" * 35
    text = f"key {fake_gemini_new} and {fake_gemini_old} and api_key=hunter2 and sk-abcdefghij1234"
    out = redact(text)
    for bad in (fake_gemini_new, fake_gemini_old, "hunter2", "sk-abcdefghij1234"):
        assert bad not in out
    assert redact({"a": [f"x {fake_gemini_old}"]}) == {"a": ["x [REDACTED]"]}
    assert redact(5) == 5


def test_log_has_every_step_in_order(tmp_path):
    r = run(tmp_path).state.report
    ev = events(r)
    kinds = [(e["event"], e.get("step")) for e in ev]
    assert kinds[0][0] == "run_start" and kinds[-1][0] == "run_end"
    ended = [s for k, s in kinds if k == "step_end"]
    assert ended == ["plan", "research", "analyze", "strategize"]
    assert all("ts" in e for e in ev)


def test_report_has_step_timings_and_cost(tmp_path):
    r = run(tmp_path).state.report
    assert [s["step"] for s in r["step_timings"]] == ["plan", "research", "analyze", "strategize"]
    assert all(s["seconds"] >= 0 and s["attempts"] == 1 for s in r["step_timings"])
    assert r["cost"]["estimated_llm_cost_usd"] is None      # no prices configured
    assert "not configured" in r["cost"]["pricing"]


def test_retries_and_failures_are_logged(tmp_path):
    r = run(tmp_path, FlakyLLM("Head Planner", fail_first=2)).state.report
    ev = events(r)
    assert [e["step"] for e in ev if e["event"] == "retry"] == ["plan"]
    plan_end = next(e for e in ev if e["event"] == "step_end" and e["step"] == "plan")
    assert plan_end["attempts"] == 2

    flow = GTMFlow(llm=FlakyLLM("Head Planner", fail_first=99), out_dir=tmp_path / "r2",
                   retry_waits=(0,), sleep=lambda s: None)
    with pytest.raises(RuntimeError):
        flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    log = [json.loads(x) for x in open(flow._log.path, encoding="utf-8")]
    failed = [e for e in log if e["event"] == "step_failed"]
    assert len(failed) == 1 and failed[0]["step"] == "plan" and failed[0]["transient"] is True


def test_no_secret_reaches_the_log(tmp_path):
    secret = "AQ.A" + "z" * 45
    err = RuntimeError(f"401 bad key {secret}")
    flow = GTMFlow(llm=FlakyLLM("Head Planner", fail_first=99, error=err),
                   out_dir=tmp_path / "r3", retry_waits=(), sleep=lambda s: None)
    with pytest.raises(RuntimeError):
        flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    assert secret not in open(flow._log.path, encoding="utf-8").read()


def test_cost_estimate_only_with_prices(monkeypatch):
    t = Telemetry()
    t.add_step("plan", 1.0, 1, {"prompt_tokens": 1_000_000, "completion_tokens": 500_000,
                                "total_tokens": 1_500_000, "successful_requests": 3})
    assert t.cost(2)["estimated_llm_cost_usd"] is None
    monkeypatch.setenv("GTM_PRICE_IN_PER_M", "0.10")
    monkeypatch.setenv("GTM_PRICE_OUT_PER_M", "0.40")
    c = t.cost(2)
    assert c["estimated_llm_cost_usd"] == pytest.approx(0.30)
    assert c["total_tokens"] == 1_500_000 and c["search_calls"] == 2
    monkeypatch.setenv("GTM_PRICE_IN_PER_M", "abc")          # bad value -> no estimate, no crash
    assert t.cost(0)["estimated_llm_cost_usd"] is None


def test_step_tokens_are_per_step_not_cumulative(tmp_path):
    """Real CrewAI counters are cumulative per LLM object; the report must not add them up."""
    from crewai.types.usage_metrics import UsageMetrics

    class Counting(FakeLLM):
        def __init__(self):
            super().__init__()
            object.__setattr__(self, "_n", 0)

        def call(self, messages, *a, **k):
            object.__setattr__(self, "_n", self._n + 1)
            return super().call(messages, *a, **k)

        def get_token_usage_summary(self):
            n = self._n
            return UsageMetrics(prompt_tokens=100 * n, completion_tokens=10 * n,
                                   total_tokens=110 * n, successful_requests=n)

    llm = Counting()
    r = run(tmp_path, llm).state.report
    steps = r["step_timings"]
    assert all(s["total_tokens"] > 0 for s in steps)
    assert sum(s["total_tokens"] for s in steps) == 110 * llm._n   # the lifetime total, once
    assert r["cost"]["total_tokens"] == 110 * llm._n
    assert r["cost"]["llm_requests"] == llm._n
