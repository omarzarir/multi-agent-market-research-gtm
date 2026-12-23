# Implementation B: CrewAI (Phase 6, stub tools)

Four agents (Head Planner, Research, Analyst, Strategy) orchestrated by a CrewAI **Flow**:

```
validate_brief -> plan -> research -> analyze -> strategize -> final_gate
```

Phase 6 uses **stub tools** that return MOCK data. Phase 7 swaps them for the shared MCP
server (the same one the n8n implementation uses) and real SerpAPI search.

## Run (Ubuntu 24.04 on WSL2)

```bash
cd crewai-impl
uv sync
uv run pytest -q                 # offline tests, no key, no cost
uv run gtm-crew --fake-llm       # scripted offline model, no key, no cost
uv run gtm-crew                  # real Gemini agents + STUB tools (needs LLM_API_KEY in .env)
```

Reports are written to `output/runs/<run_id>.json` (git-ignored).

## Design notes

- **Evidence is rebuilt from what the save tool really stored**, never from the agent's own
  summary. IDs the agent reports but that were never saved are flagged.
- **Hard search budget** inside the tool: calls beyond `max_searches` are refused, so a model
  that ignores the prompt cannot overspend.
- **Final gate** is the same check as the n8n version: citation rate (>= 90%), unresolved
  evidence IDs, source-tier mix.
- Keys come from environment variables only (`LLM_API_KEY`, `LLM_MODEL`).
- Telemetry is disabled in `gtm_crew/__init__.py`.
- CrewAI pins `mcp<2`; this project is separate from `mcp-server/` (which uses mcp 2.x), so the
  two never share a virtual environment.
