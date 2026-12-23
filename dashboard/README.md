# GTM dashboard (Phase 8)

Read-only Streamlit dashboard for the run reports written by both implementations.

- CrewAI reports are read from `../crewai-impl/output/runs/*.json` (written by `uv run gtm-crew`).
- n8n runs: open the **Final Validation Gate** node, switch the output to JSON, copy it, and save it
  as a `.json` file in `data/n8n/`. The gate output has the same shape as the CrewAI report.
- Override the folders with `GTM_RUN_DIRS` (paths separated by `:`).

```bash
uv sync
uv run gtm-dashboard        # http://127.0.0.1:8501 (localhost only)
uv run pytest -q
```

Pages: Overview (KPIs for the selected run, all runs), Evidence, Analysis (competitors, pricing,
SWOT, 4P+3P), Strategy (ICP, messaging, channels, launch plan), Run details, n8n vs CrewAI.

## Honest limits
- A single run cannot prove a KPI. Rubric, reproducibility, cost and link checks show
  "not measured" until the Phase 11 benchmark exists.
- "Citation rate" is the share of claims that cite an evidence id; it is not the capstone's
  "coverage" KPI, which needs the human rubric.
- MOCK runs (stub tools) are labelled and excluded from the n8n vs CrewAI table.
- Text from the web is escaped before display and only http(s) links are clickable.
- The dashboard listens on 127.0.0.1 only and never reads `.env`.
