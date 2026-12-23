# gtm-report (Phase 9a)

Exports a run report (n8n gate output or CrewAI `output/runs/*.json`) to PDF, Word and Markdown.
No Google account needed. Google Docs upload is Phase 9b.

```bash
uv sync
uv run gtm-report ../crewai-impl/output/runs/<run>.json     # writes ../output/generated-reports/
uv run pytest -q
```

Rules it follows: nothing is invented (every sentence is from the report); each claim shows its
`[EV-...]` ids and uncited claims are marked `[UNCITED]`; MOCK runs get a banner; the appendix lists
the real sources and the quality numbers of that single run. Web text is escaped before rendering.
Generated files go to `output/generated-reports/`, which is git-ignored.
