"""Phase 7 integration test: the Flow through the REAL MCP server, with the scripted FakeLLM.

Off by default. Needs the MCP server running (cd mcp-server && uv run gtm-mcp) and
RUN_MCP_TESTS=1.  It spends AT MOST 1 SerpAPI search (budget 1; the 2nd attempt is blocked).
    RUN_MCP_TESTS=1 uv run pytest tests/test_mcp_integration.py -q
"""
import os

import pytest

from gtm_crew.backends import McpBackend, base_tool_name
from gtm_crew.fake_llm import FakeLLM
from gtm_crew.flow import GTMFlow
from gtm_crew.main import SAMPLE_BRIEF

pytestmark = pytest.mark.skipif(os.environ.get("RUN_MCP_TESTS") != "1",
                                reason="set RUN_MCP_TESTS=1 and start the MCP server")
URL = os.environ.get("MCP_URL", "http://127.0.0.1:8001/mcp")


def test_flow_through_mcp_guard_and_real_ids(tmp_path):
    flow = GTMFlow(llm=FakeLLM(extra_searches=1), out_dir=tmp_path,
                   backend_factory=lambda n: McpBackend(n, URL))
    flow.kickoff(inputs={"brief": SAMPLE_BRIEF, "limits": {"max_searches": 1}})
    r = flow.state.report
    assert r["evidence_source"] == "MCP"
    assert r["research"]["search_calls"] == 1            # the 2nd search never reached the server
    assert r["research"]["refused_searches"] == 1
    assert len(r["evidence"]) == 5
    for e in r["evidence"]:                               # ids and tiers were issued by the server
        assert e["evidence_id"].startswith("EV-") and len(e["evidence_id"]) == 13
        assert e["quality_tier"] in {"primary", "top_tier", "secondary", "unknown"}
    assert r["validation"]["stats"]["unresolved_ids"] == 0


def test_base_tool_name_handles_crewai_prefix():
    assert base_tool_name("mcp_127_0_0_1:8001_mcp_save_research_evidence") == "save_research_evidence"
    assert base_tool_name("search_market_information") == "search_market_information"
    assert base_tool_name("some_other_tool") == ""
