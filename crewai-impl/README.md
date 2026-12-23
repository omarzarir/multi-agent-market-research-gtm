# Implementation B: CrewAI (stub tools, then the shared MCP server)

Four agents (Head Planner, Research, Analyst, Strategy) orchestrated by a CrewAI **Flow**:

```
validate_brief -> plan -> research -> analyze -> strategize -> final_gate
```

`--tools stub` (default) uses **stub tools** that return MOCK data. `--tools mcp` connects the
Research Agent to the shared MCP server (the same one the n8n implementation uses) and real
SerpAPI search, through CrewAI's native MCP support (`mcps=[MCPServerHTTP(...)]`).

## Run (Ubuntu 24.04 on WSL2)

```bash
cd crewai-impl
uv sync
uv run pytest -q                 # offline tests, no key, no cost
uv run gtm-crew --fake-llm       # scripted offline model, no key, no cost
uv run gtm-crew                  # real Gemini agents + STUB tools (needs LLM_API_KEY in .env)

# Phase 7: real search. Start the MCP server first, in another window:
#   cd mcp-server && uv run gtm-mcp
uv run gtm-crew --tools mcp                      # real Gemini + real MCP/SerpAPI (<= 6 searches)
uv run gtm-crew --tools mcp --fake-llm --max-searches 1   # plumbing test, <= 1 search, no Gemini
RUN_MCP_TESTS=1 uv run pytest tests/test_mcp_integration.py -q   # needs the MCP server; <= 1 search
```

Reports are written to `output/runs/<run_id>.json` (git-ignored).

## Design notes

- **Evidence is rebuilt from what the save tool really stored**, never from the agent's own
  summary. IDs the agent reports but that were never saved are flagged.
- **Hard search budget**: calls beyond `max_searches` are refused, so a model that ignores the
  prompt cannot overspend. With MCP this is a CrewAI `before_tool_call` hook that blocks the
  call before it reaches the server or SerpAPI. Search-type tools are `search_market_information`,
  `search_competitors`, `get_competitor_information` and `collect_pricing_information`.
- **Evidence capture with MCP**: an `after_tool_call` hook records each `save_research_evidence`
  result (id and quality tier issued by the server).
- **Retries for transient LLM errors** (Gemini 503 "high demand", 429): each step waits and
  retries (10, 30, 60, 90, 120 s by default; override with `GTM_RETRY_WAITS="10,30,60"`, empty =
  none). Bad keys, 400/404 and validation errors are not retried. A retried research step resumes
  with a progress note, and the search budget is run-wide, so retries cannot overspend it.
  Retries are recorded in the report (`llm_retries`) and shown in the run summary.
- CrewAI prefixes MCP tool names (`mcp_127_0_0_1_8001_mcp_<tool>`); the code matches on the suffix.
- **Final gate** is the same check as the n8n version: citation rate (>= 90%), unresolved
  evidence IDs, source-tier mix.
- Keys come from environment variables only (`LLM_API_KEY`, `LLM_MODEL`).
- Telemetry is disabled in `gtm_crew/__init__.py`.
- CrewAI pins `mcp<2`; this project is separate from `mcp-server/` (which uses mcp 2.x), so the
  two never share a virtual environment.

## Phase 10: logging, cost, source policy and failure handling

* **Run log**: every run writes `output/logs/<run_id>.jsonl` (start, each step, retries,
  failures, end). Values that look like keys are redacted before writing.
* **Report**: `step_timings` (seconds, attempts, tokens per step), `cost` (tokens measured;
  dollars only if `GTM_PRICE_IN_PER_M` and `GTM_PRICE_OUT_PER_M` are set, otherwise "not priced"),
  `source_policy`.
* **Search budget counts real SerpAPI queries, not calls.** One `search_competitors` call can use
  1 to 3 queries; `get_competitor_information` and `collect_pricing_information` use 1, or 2 when
  `website` is given. A call that would push the run past `--max-searches` is blocked before it
  reaches SerpAPI. The count is the worst case: the MCP server's cache can make a call cheaper.
* **Official domains** (`--official-domains "Zoho Books=zoho.com,Vyapar=vyaparapp.in"`, or an
  `official_domains` object in a brief file): evidence on those domains (or their subdomains) is
  tiered `primary` in the report, because the MCP save tool cannot know a competitor's domain.
  Look-alike hosts do not match. Each change is listed in `source_policy.reclassified`. The MCP
  server's own database still holds the original tier. The n8n implementation does not apply this
  policy yet, so compare tiers across the two with that in mind.
* **Failures** that are logged and stop the run: MCP server down (before any LLM call), unusable
  model output (bad JSON), research that saves nothing. Transient errors (503, 429, timeouts) are
  retried with waits; everything else is raised at once.

## Phase 11: KPI calculator (`gtm-kpi`)

Measures the seven capstone KPIs from run reports of either implementation. A KPI whose data is
missing is "NOT MEASURED", never assumed to pass. Definitions are in the `gtm_crew/kpi.py` docstring.

    uv run gtm-kpi output/runs/<run>.json [more runs of the SAME brief ...] --links --judge
    uv run gtm-kpi output/runs/<run>.json --rate --rater "your name"    # human rubric, saved in ../benchmarks/rubric

* `--links` requests every evidence URL from your machine (no API cost). 401/403/429 are reported
  as "blocked (unverified)", not as broken.
* `--judge` asks Gemini which research questions the evidence answers (tokens, no searches); the
  per-question verdicts are printed so a human can spot-check them.
* Reproducibility needs 2 or more runs of the same brief. Repeated identical searches hit the MCP
  cache, so it measures the model's consistency, not fresh search results.
* MOCK (stub) runs are skipped unless `--include-mock` is given.
