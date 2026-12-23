"""Phase 6 tests: the Flow on STUB tools with the scripted FakeLLM (offline, free)."""
import json

import pytest

from gtm_crew.fake_llm import FakeLLM
from gtm_crew.flow import DATA_LABEL, GTMFlow
from gtm_crew.main import SAMPLE_BRIEF
from gtm_crew.schemas import Claim, check_citations
from gtm_crew.tools_stub import EvidenceStore


def run_flow(tmp_path, llm=None, brief=None, max_searches=6):
    flow = GTMFlow(llm=llm or FakeLLM(), out_dir=tmp_path)
    flow.kickoff(inputs={"brief": brief or SAMPLE_BRIEF,
                         "limits": {"max_searches": max_searches},
                         "data_label": DATA_LABEL})
    return flow


def test_happy_path_completes(tmp_path):
    flow = run_flow(tmp_path)
    r = flow.state.report
    assert r["status"] == "completed"
    assert r["validation"]["stats"]["evidence_items"] == 5
    assert r["validation"]["stats"]["citation_rate"] == 1.0
    assert r["validation"]["stats"]["unresolved_ids"] == 0
    assert r["implementation"] == "B (CrewAI)"
    assert DATA_LABEL in r["warnings"]          # mock data is always labelled
    saved = json.loads((tmp_path / f"{r['run_id']}.json").read_text())
    assert saved["run_id"] == r["run_id"]


def test_budget_guard_caps_searches(tmp_path):
    r = run_flow(tmp_path, FakeLLM(extra_searches=2)).state.report
    assert r["research"]["search_calls"] == 6       # never above the limit
    assert r["research"]["refused_searches"] == 2   # the extra 2 were refused
    assert r["research"]["tool_calls"]["search_market_information"] == 8
    assert any("budget guard" in w for w in r["warnings"])


def test_smaller_budget_is_respected(tmp_path):
    r = run_flow(tmp_path, FakeLLM(extra_searches=0), max_searches=3).state.report
    assert r["research"]["search_calls"] == 3
    assert r["research"]["search_limit"] == 3


def test_uncited_claims_fail_the_gate(tmp_path):
    r = run_flow(tmp_path, FakeLLM(uncited_claims=6)).state.report
    assert r["status"] == "needs_review"
    assert r["validation"]["stats"]["uncited"] >= 6
    assert r["validation"]["stats"]["citation_rate"] < 0.9
    assert any("Citation rate" in i for i in r["validation"]["issues"])


def test_invented_evidence_id_is_caught(tmp_path):
    r = run_flow(tmp_path, FakeLLM(bad_evidence_id=True)).state.report
    assert r["status"] == "needs_review"
    assert r["validation"]["stats"]["unresolved_ids"] >= 1
    assert any("Unresolved evidence IDs" in i for i in r["validation"]["issues"])
    # the agent also REPORTED an id that the save tool never issued
    assert any("never saved" in w for w in r["warnings"])


def test_evidence_comes_from_the_tool_not_the_agent(tmp_path):
    r = run_flow(tmp_path, FakeLLM(bad_evidence_id=True)).state.report
    ids = {e["evidence_id"] for e in r["evidence"]}
    assert "EV-0000000000" not in ids               # reported by the agent, never saved
    assert all(e["source_url"].startswith("https://mock.example/") for e in r["evidence"])


def test_invalid_brief_is_rejected(tmp_path):
    bad = {k: v for k, v in SAMPLE_BRIEF.items() if k != "goal"}
    with pytest.raises(Exception):
        run_flow(tmp_path, brief=bad)


# ------------------------------------------------------------ unit tests
def test_store_budget_and_dedup():
    s = EvidenceStore(max_searches=2)
    assert [s.try_search() for _ in range(3)] == [True, True, False]
    assert s.refused_searches == 1
    a = s.save(run_id="r", url="https://x.test/a", claim="c")
    b = s.save(run_id="r", url="https://x.test/a", claim="c")  # same item saved twice
    assert a.evidence_id == b.evidence_id and len(s.items) == 1
    assert a.evidence_id.startswith("EV-") and len(a.evidence_id) == 13


def test_check_citations_counts():
    obj = {"a": Claim(text="x", evidence_ids=["EV-1"]).model_dump(),
           "b": [Claim(text="y").model_dump(), {"evidence_ids": ["EV-9"]}]}
    r = check_citations(obj, {"EV-1"})
    assert r == {"claims": 3, "uncited": 1, "unresolved_ids": ["EV-9"]}
