# Multi-Agent Market Research and GTM Planning

A four-agent system that turns a short project brief into a cited market analysis and a go-to-market (GTM) plan.
It is built twice, on purpose, so the two approaches can be compared on real measurements:

| | Implementation A | Implementation B |
|---|---|---|
| Orchestration | **n8n** workflow | **CrewAI** Flow (Python, uv) |
| Agents | Head Planner, Research, Analyst, Strategy | the same four |
| Tools | shared **MCP server** (7 tools) + SerpAPI | the same MCP server + SerpAPI |
| Model | Gemini (free tier) | Gemini (free tier) |

Both write the same kind of run report (JSON). A dashboard, a PDF/DOCX/Markdown/Google Docs exporter and a KPI calculator read it.

> **Status, in plain words.** The system works end to end and every number below was measured on real runs.
> It does **not** meet all capstone KPIs. Source quality and reproducibility **failed** for both implementations,
> coverage failed for n8n, and strategy quality scored 3.44/5 for CrewAI and 3.33/5 for n8n (both below the 4/5 target; one rater, the author). See [Measured results](#measured-results).
> The test brief is a **SAMPLE** (a fictional product), so the content of the reports is test data, not advice.

![architecture](docs/diagrams/d1-architecture.png)

Diagrams (Mermaid) are in [docs/architecture-diagrams.md](docs/architecture-diagrams.md). Screenshots and captions: [docs/FIGURES.md](docs/FIGURES.md).

## Repository layout

| Folder | What it is |
|---|---|
| `mcp-server/` | MCP server (`gtm-mcp`), SQLite evidence store, cache, search cap |
| `n8n/` | n8n workflows (`workflows/gtm-phase5-workflow-v3.json` is the final one) and test briefs |
| `crewai-impl/` | CrewAI Flow (`gtm-crew`) and the KPI calculator (`gtm-kpi`) |
| `dashboard/` | Streamlit dashboard (`gtm-dashboard`) |
| `report-export/` | `gtm-report` (PDF/DOCX/Markdown) and `gtm-gdocs` (Google Docs) |
| `benchmarks/` | 3-run benchmark results and the run reports behind them |
| `docs/` | comparison, figures, diagrams |
| `scripts/` | `serpapi_quota.py` (safe search-quota checker) |

## Requirements

Ubuntu 24.04 (tested on WSL2), Python 3.12, [uv](https://docs.astral.sh/uv/), Node 22 and n8n 1.123.x (for Implementation A).
Free accounts: a Gemini API key and a SerpAPI key (free plan: 250 searches per month).

## Setup

1. Create `.env` in the repo root (it is git-ignored). Enter keys by editing the file yourself; never paste keys into chat, issues or screenshots.

   ```
   LLM_API_KEY=...            # Gemini key
   LLM_MODEL=gemini-3.5-flash-lite
   SERPAPI_API_KEY=...
   ```
   Then `chmod 600 .env`.
2. Start the MCP server (keep it running; it listens on `http://127.0.0.1:8001/mcp`):
   ```
   cd mcp-server && SEARCH_CAP=140 uv run gtm-mcp
   ```
   `SEARCH_CAP` limits live SerpAPI calls per 24 hours (0 = off). Repeated queries are cached for 24 h and cost nothing.
3. Check the remaining search quota at any time: `cd mcp-server && uv run python ../scripts/serpapi_quota.py`.

## Run Implementation B (CrewAI)

```
cd crewai-impl
uv run gtm-crew --fake-llm                      # offline, free, deterministic (no keys needed)
uv run gtm-crew                                  # real Gemini, STUB tools (MOCK data, no search cost)
uv run gtm-crew --tools mcp --max-searches 20    # real Gemini + real search through the MCP server
```
Reports are written to `crewai-impl/output/runs/<run_id>.json`, logs to `output/logs/run-<id>.jsonl`.
The Flow stops research when the search budget is used and marks a run `needs_review` if validation fails.

## Run Implementation A (n8n)

1. Start n8n (`n8n start`), open http://localhost:5678, import `n8n/workflows/gtm-phase5-workflow-v3.json`.
2. Create a Gemini credential **inside n8n** (do not export it) and select it on the *Gemini Chat Model* node.
3. The workflow ships **Inactive**. The webhook has no authentication, so activate it only while testing, on localhost, then switch it off again.
4. With the MCP server running and the workflow Active:
   ```
   curl -X POST http://localhost:5678/webhook/gtm-brief -H 'Content-Type: application/json' -d @n8n/test-data/sample-brief-20.json
   ```
   A real run uses about 10 searches. Use the Manual Trigger in the editor for the built-in sample brief.

## Dashboard, export, KPIs

```
cd dashboard      && uv run gtm-dashboard            # http://127.0.0.1:8501
cd report-export  && uv run gtm-report <run.json> --format pdf     # also docx, md
cd report-export  && uv run gtm-gdocs login                         # then upload; scope drive.file, nothing is shared
cd crewai-impl    && uv run gtm-kpi --links --judge <run1.json> <run2.json> <run3.json>
```
The dashboard reads `crewai-impl/output/runs` and `dashboard/data/n8n` by default. To view the benchmark runs:
`GTM_RUN_DIRS=benchmarks/runs/crewai:benchmarks/runs/n8n uv run gtm-dashboard`.
Google credentials and tokens live only in `~/.config/gtm-gdocs/`, never in the repo. A "Testing"-mode Google token expires after 7 days (run `gtm-gdocs login` again).

## Tests

```
cd crewai-impl && uv run pytest      # 47 passed, 2 skipped
cd mcp-server  && uv run pytest      # 61 passed
cd dashboard   && uv run pytest      # 21 passed
```
Tests cover validation, retries and failure injection, the source policy, the search cap, the evidence-URL check, KPI calculation and dashboard rendering.

## Measured results

Three real runs per implementation, same sample brief. Method and raw numbers: [docs/n8n-vs-crewai-comparison.md](docs/n8n-vs-crewai-comparison.md) and `benchmarks/results/`.

| Capstone KPI | Target | CrewAI | n8n |
|---|---|---|---|
| Coverage (questions answered with linked sources) | >= 90% | 93% **PASS** (AI judge) | 67% **FAIL** |
| Source quality (top-tier or primary citations) | >= 80% | 49% **FAIL** | 0% **FAIL** |
| Broken links | 0% | 0% PASS | PASS |
| Latency (brief to drafted GTM) | < 15 min | mean 2.1 min, max 3.4 **PASS** | mean 1.4 min, max 1.5 **PASS** |
| Strategy quality (human rubric) | >= 4/5 | 3.44/5 **FAIL** (one rater) | 3.33/5 **FAIL** (one rater) |
| Reproducibility (consistent facts across runs) | >= 80% | 51% **FAIL** | 31% **FAIL** |
| Cost per run | within cap | max 20 searches, 152,875 tokens (cap 400,000) **PASS** | max 11 searches; tokens not reported by n8n |

In short: all 7 KPIs were measured for both implementations. CrewAI passed 4 and failed 3; n8n passed 3 and failed 4. Three runs cannot prove the capstone targets. The failures are shown as measured; the source tier list was not tuned to pass.

## Known limitations

- **Human rubric: one rater.** The author rated all 6 runs on 24 Dec (clarity, feasibility, differentiation; CrewAI run means 3.67, 3.33, 3.33; n8n run means 3.33, 3.33, 3.33). A single self-rater is not an independent evaluation, and the rater knew which implementation made each run; ratings are in `benchmarks/rubric/`. "Citation rate" in the dashboard is not the capstone "coverage" KPI.
- **Coverage is judged by an AI model** and varies by about one question between passes.
- **Source quality and reproducibility failed.** The curated top-tier domain list is a judgement call. Reproducibility on cached searches tests model consistency only, and two small counting bugs in the KPI calculator were fixed after the benchmark (a year written `2034.` counted as a fact; `0` and `free` counted as different facts). Re-measured on the same 3 CrewAI runs with no new searches, reproducibility is 53% instead of 51%, still a FAIL. The tables above show the original measurement.
- **A prompt change to improve source quality did not work.** On 24 Dec the Research agent was told to try government and major-research sources first and the Analyst to cite the strongest source. One real run (`benchmarks/trials/`) gave 4 of 28 strong citations (14%) and used only 8 of 20 searches; the three benchmark runs scored 75%, 30% and 37%. One run is noisy, but there was no sign of improvement, so the change was reverted. The tier list was not edited to raise the number.
- **Agents under-report gaps.** An evidence quote is not verified as an exact substring of its source. The MCP server cannot read PDFs.
- **The two implementations differ.** The n8n planner changes its question set between runs; n8n's search limit is prompt-only (it used 7 of 6 once, now mitigated by the server `SEARCH_CAP`); n8n has no token tracking and no official-domain re-tiering; n8n returns an empty 200 on some failures. The n8n and CrewAI JSON shapes differ and the dashboard translates n8n for display only. `gtm-report` has not been checked with the n8n shape.
- **Dashboard "n8n vs CrewAI" page** averages every real run on disk (9 CrewAI including early development runs, 3 n8n), not the 3-run benchmark. The official comparison is the benchmark files.
- **The sample Google Doc** comes from an earlier real CrewAI run (`bdb2`): it has "None reported" sections, one uncited claim, a 95% citation rate and 0% primary/top-tier sources. It is a sample of the export, not the best run.
- **In n8n execution #24 the MCP Client sub-node is outlined red** although the run succeeded and its calls returned results; the cause was not determined (see figure 7).
- **Model and platform:** Gemini free-tier content may be used by Google; models get retired; 503 errors are intermittent and retried; Gemini sometimes emits control characters in JSON.
- **Security:** the n8n webhook is unauthenticated (keep it Inactive); a DNS-rebinding risk remains for URL fetching; n8n v1 reaches end of support on 31 Jan 2027; CrewAI 1.15 pins `mcp<2`.
- **Conventions:** an empty string means "not given". Competitor and pricing searches can return aggregator pages; the official-domain policy is a SAMPLE for two named competitors.

## Figures

All 22 figures with captions are in [docs/FIGURES.md](docs/FIGURES.md); images are in `docs/screenshots/`.
