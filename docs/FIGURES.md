# Figures

All screenshots are real captures from the author's machine (Ubuntu 24.04 on WSL2) taken on 21-24 December 2026.
Browser bars, profile photos and account emails were cropped or covered. No key, token or password is shown.
The brief used in every run is a **SAMPLE** (a fictional product, InvoiceBuddy), so the research outputs are test data, not advice.
Diagrams are in [architecture-diagrams.md](architecture-diagrams.md).

| Fig | File | Caption |
|---|---|---|
| 1 | `screenshots/fig01-tool-versions.png` | Tool versions on the build machine: Ubuntu 24.04.5 LTS (WSL2), Node v22.24.0, npm 10.9.9, Python 3.12.3, uv 0.14.0, n8n 1.123.111, git 2.43.0. |
| 2 | `screenshots/fig02-repo-structure.png` | Top-level layout of the repository: `n8n`, `crewai-impl`, `mcp-server`, `dashboard`, `report-export`, `benchmarks`, `docs`, `scripts`. |
| 3 | `screenshots/fig03-mcp-server-running.png` | The MCP server started on `http://127.0.0.1:8001/mcp` with a search cap of 140 (`SEARCH_CAP=140`). |
| 4 | `screenshots/fig04-mcp-tools-list.png` | A `tools/list` request to the server returns the 7 registered tools. |
| 5 | `screenshots/fig05-mcp-tool-call-cache.png` | The same `retrieve_source_content` call made twice. The first call is live (`cached=False`), the second is served from the cache (`cached=True`) with the same content hash. |
| 6 | `screenshots/fig06-n8n-canvas.png` | Implementation A in n8n: trigger, brief validation, Head Planner, Research, Analyst and Strategy agents, final validation gate, webhook response. The shared Gemini model and the MCP client are attached as sub-nodes. |
| 7 | `screenshots/fig07-n8n-run-succeeded.png` | A saved n8n execution (#24, 24 Dec 14:40:43) that finished with status Succeeded in 1 min 29 s. The *MCP Client* sub-node is drawn with a red outline even though the run succeeded. Opening it shows 16 tool calls, the last one returned real search results (green tick), and calls 9-16 show no error. The reason for the red outline was **not determined**. |
| 8 | `screenshots/fig08-n8n-final-gate.png` | Output of the n8n *Final Validation Gate* node for run `3u7o`: status `completed`, validation passed, 23 claims, 0 uncited, 5 evidence items (all `secondary`, so strong-source share is 0). |
| 9-10 | `screenshots/fig09-10-crewai-run-summary-steps.png` | Run summary of CrewAI run `e6fd` (`inspect_run`): 35 claims, 0 uncited, strong-source share 0.778, 20 of 20 searches used, 9 evidence items, one reported gap (Q3). Step timings and tokens: plan 18.2 s, research 173.1 s (139,215 tokens), analyze 5.1 s, strategize 5.5 s; total 152,875 tokens over 26 model requests. |
| 11 | `screenshots/fig11-crewai-retries-in-log.png` | Retry events in the structured run log of run `e6fd`: three `503 UNAVAILABLE` responses from the model (plan attempt 1 after 10 s; research attempt 1 after 10 s and attempt 2 after 30 s). The run recovered and completed. |
| 12 | `screenshots/fig12-crewai-tests.png` | CrewAI project test suite: 47 passed, 2 skipped. |
| 13 | `screenshots/fig13-mcp-tests.png` | MCP server test suite: 61 passed. |
| 14 | `screenshots/fig14-dashboard-overview.png` | Dashboard overview for n8n run `3u7o` with the KPIs a single run can show. KPIs that need repeated runs, human ratings or link checks are labelled "not measured". |
| 14b | `screenshots/fig14b-dashboard-all-runs.png` | The dashboard table of all loaded runs (3 n8n, 7 CrewAI), with citation rate, strong-source share, searches, latency and LLM retries. |
| 15 | `screenshots/fig15-dashboard-evidence.png` | Evidence page for an earlier real CrewAI run (`bdb2`): 4 evidence items, all `secondary`, each with an `EV-` id. |
| 16a | `screenshots/fig16a-dashboard-strategy-top.png` | Strategy page for n8n run `3u7o`: ideal customer profile, value proposition, messaging and channels, each with evidence ids. |
| 16b | `screenshots/fig16b-dashboard-strategy-plan.png` | Strategy page, lower part: launch plan, risks, plan KPIs and the assumptions the agent labelled. Plan items need no citation and are marked as such. |
| 16c | `screenshots/fig16c-dashboard-analysis-top.png` | Analysis page for the same run: market summary, competitors and pricing matrix with evidence ids. |
| 16d | `screenshots/fig16d-dashboard-analysis-marketing-mix.png` | Analysis page, marketing mix (4P plus people, process, physical evidence). |
| 17 | `screenshots/fig17-dashboard-n8n-vs-crewai.png` | Dashboard comparison of every real run found on disk (9 CrewAI, 3 n8n). This is **not** the benchmark; the measured 3-run comparison is in `docs/n8n-vs-crewai-comparison.md`. |
| 18 | `screenshots/fig18-google-doc-first-page.png` | The exported Google Doc (from CrewAI run `bdb2`): title, run id, the "SAMPLE BRIEF" label, section outline, brief table and cited claims. |
| 19a | `screenshots/fig19a-google-doc-evidence-appendix.png` | The same Google Doc, Appendix A: every evidence id with its tier, source and claim. |
| 19b | `screenshots/fig19b-google-doc-run-quality-gaps.png` | Appendix B and the gaps reported by the Research Agent. For this run: 20 claims, 1 uncited (95%); 4 evidence items, all secondary; 6 of 6 searches; 3.8 min. The document states that one run cannot prove the KPIs. |
| 20 | `screenshots/fig20-kpi-crewai.png` | Measured KPIs over 3 CrewAI runs: coverage 93% PASS, source quality 49% **FAIL**, broken links 0% PASS, latency mean 2.1 min PASS, strategy quality NOT MEASURED, reproducibility 51% **FAIL**, cost within caps PASS. Taken before the later human rating (3.44/5, FAIL) and the KPI counting fix (reproducibility 53%); see the README. |
| 21 | `screenshots/fig21-kpi-n8n.png` | Measured KPIs over 3 n8n runs: coverage 67% **FAIL**, source quality 0% **FAIL**, broken links 0% PASS, latency mean 1.4 min PASS, strategy quality NOT MEASURED, reproducibility 31% **FAIL**, cost PASS (searches only; n8n reports no tokens). Taken before the later human rating (3.33/5, FAIL); see the README. |
| 22 | `screenshots/fig22-github-repo.png` | The published public GitHub repository `omarzarir/multi-agent-market-research-gtm`: folder tree and the start of the README, whose status box states that KPIs failed or were not measured. |

## Reading the KPI figures honestly

- Coverage is judged by an AI model and varies by about one question between passes. It is not a human judgement.
- The human rubric was collected after the figures were taken (the author as the only rater); see the README.
- Source quality and reproducibility **failed** for both implementations. They are shown as failed, not tuned to pass.
- Figures 14-17 are views of individual runs and do not prove any KPI.
