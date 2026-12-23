"""Transient LLM errors (Gemini 503 'high demand') are retried; real errors are not."""
import pytest

from gtm_crew.fake_llm import FakeLLM
from gtm_crew.flow import GTMFlow
from gtm_crew.main import SAMPLE_BRIEF
from gtm_crew.retry import is_transient, waits_from_env


class FlakyLLM(FakeLLM):
    """FakeLLM that raises a 503-style error for one agent role."""

    def __init__(self, role: str, fail_first: int = 0, fail_calls: tuple = (),
                 error: Exception | None = None, **kw):
        super().__init__(**kw)
        object.__setattr__(self, "_role", role)
        object.__setattr__(self, "_fail_first", fail_first)
        object.__setattr__(self, "_fail_calls", tuple(fail_calls))
        object.__setattr__(self, "_error", error)
        object.__setattr__(self, "_calls", 0)

    def call(self, messages, *a, **k):
        system = messages[0]["content"] if isinstance(messages, list) else ""
        if f"You are {self._role}" in system:
            object.__setattr__(self, "_calls", self._calls + 1)
            if self._calls <= self._fail_first or self._calls in self._fail_calls:
                raise self._error or RuntimeError(
                    "503 UNAVAILABLE. This model is currently experiencing high demand.")
        return super().call(messages, *a, **k)


def make_flow(tmp_path, llm, waits=(0, 0, 0)):
    return GTMFlow(llm=llm, out_dir=tmp_path, retry_waits=waits, sleep=lambda s: None)


def run(tmp_path, llm, waits=(0, 0, 0), max_searches=6):
    flow = make_flow(tmp_path, llm, waits)
    flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": max_searches}})
    return flow


# NOTE: the agent itself retries once at once (max_retry_limit=1), so one outage = 2 failed LLM
# calls; only then does our waiting retry fire.
def test_planner_503_is_retried_then_succeeds(tmp_path):
    llm = FlakyLLM("Head Planner", fail_first=2)
    r = run(tmp_path, llm).state.report
    assert r["status"] == "completed"
    assert [x["step"] for x in r["llm_retries"]] == ["plan"]
    assert any("transient LLM error" in w for w in r["warnings"])


def test_retries_are_limited(tmp_path):
    llm = FlakyLLM("Head Planner", fail_first=99)
    flow = make_flow(tmp_path, llm, waits=(0, 0))
    with pytest.raises(RuntimeError, match="503"):
        flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    assert len(flow.state.retries) == 2      # first try + exactly 2 waiting retries, then give up


def test_non_transient_error_is_not_retried(tmp_path):
    llm = FlakyLLM("Head Planner", fail_first=99, error=ValueError("API key not valid"))
    flow = make_flow(tmp_path, llm)
    with pytest.raises(ValueError):
        flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 6}})
    assert flow.state.retries == []          # no waiting retry for a non-transient error


def test_research_retry_cannot_exceed_the_search_budget(tmp_path):
    # the research agent dies once after 3 tool calls (calls 4 and 5 fail); the resumed agent keeps the same budget
    llm = FlakyLLM("Research Agent", fail_calls=(4, 5), extra_searches=2)
    r = run(tmp_path, llm).state.report
    assert r["status"] == "completed"
    assert [x["step"] for x in r["llm_retries"]] == ["research"]
    assert r["research"]["search_calls"] <= 6           # run-wide, not per attempt
    assert len(r["evidence"]) == 5


def test_is_transient_classification():
    class E(Exception):
        def __init__(self, code):
            super().__init__(f"error {code}")
            self.code = code
    assert is_transient(E(503)) and is_transient(E(429))
    assert is_transient(RuntimeError("model is currently experiencing high demand"))
    assert not is_transient(E(400)) and not is_transient(E(404))
    assert not is_transient(ValueError("API key not valid"))
    wrapped = RuntimeError("agent failed")
    wrapped.__cause__ = E(503)
    assert is_transient(wrapped)


def test_waits_from_env(monkeypatch):
    monkeypatch.setenv("GTM_RETRY_WAITS", "5,15")
    assert waits_from_env() == (5, 15)
    monkeypatch.setenv("GTM_RETRY_WAITS", "")
    assert waits_from_env() == ()
