# n8n vs CrewAI - measured comparison

All numbers below come from real runs saved in `benchmarks/runs/` and from the KPI reports in
`benchmarks/results/` (`crewai-3runs.md`, `n8n-3runs.md`). Nothing here is estimated.
Both implementations used the same MCP server, the same SerpAPI search tool, the same Gemini model
and the same fictional brief (**SAMPLE: InvoiceBuddy**, a product that does not exist), each run
three times with a 20-search limit.

## 1. Measured KPIs (3 runs each)

| KPI (capstone target) | CrewAI (B) | n8n (A) |
|---|---|---|
| Coverage (>= 90% of questions answered with linked sources) | **93%** (14 of 15) - PASS | **67%** (12 of 18) - FAIL |
| Source quality (>= 80% primary or top-tier citations) | **49%** (66 of 135 citations; 11 of 22 evidence items) - FAIL | **0%** (0 of 98; 0 of 17) - FAIL |
| Broken links (0%) | 0 of 13 unique URLs; 1 blocked, unverified - PASS | 0 of 13 unique URLs; 1 blocked, unverified - PASS |
| Latency (< 15 min) | mean 2.1 min, max 3.4 min - PASS | mean 1.4 min, max 1.5 min - PASS |
| Reproducibility (>= 80% consistent facts) | **51%** (6 of 19 key facts in every run) - FAIL | **31%** (2 of 9) - FAIL |
| Cost (within cap) | max 20 searches, max 152,875 tokens, not priced (free tier) - PASS | max 11 searches; **tokens not reported**; not priced - PASS (searches only) |
| Strategy quality (human rubric >= 4/5) | **not measured** | **not measured** |

No capstone KPI is claimed as met overall. Links, latency and cost pass for both implementations.
Coverage passes only for CrewAI, and only by the AI judge's verdicts.

### Per-run detail

| Run | Evidence items | Claims / uncited | Searches | Latency | LLM retries |
|---|---|---|---|---|---|
| CrewAI `e6fd` | 9 | 35 / 0 | 20 | 201.9 s | 3 |
| CrewAI `3082` | 6 | 37 / 0 | 8 | 89.4 s | 0 |
| CrewAI `b36b` | 7 | 29 / 2 | 8 | 85.5 s | 0 |
| n8n `k08v` | 6 | 20 / 0 | 9 | 76.3 s | not reported |
| n8n `qmsk` | 6 | 27 / 2 | 10 | 85.0 s | not reported |
| n8n `3u7o` | 5 | 23 / 0 | 11 | 89.2 s | not reported |

## 2. Why the numbers differ (design, not framework)

- **Source quality.** CrewAI applies an official-domain rule: evidence from a vendor's own site, given in
  the input (`zoho.com`, `vyaparapp.in`), is re-tiered to primary. The n8n workflow has no such rule and only
  uses the market-search tool, so every n8n source stayed secondary. The 0% for n8n is a consequence of that
  design choice. n8n could add the same rule in a Code node; we did not build it, so the comparison is not
  like-for-like.
- **Coverage.** The CrewAI planner is told to cover five fixed topics, so it asks 5 questions every run. The
  n8n planner wrote 7, 6 and 5 different questions in its three runs. Coverage percentages therefore rest on
  different question sets.
- **Search budget.** CrewAI enforces the limit in code (a hook refuses extra search calls, counts queries, and
  keeps a reserve for official sites). The n8n limit is only an instruction in the prompt; in an earlier test
  the n8n agent used 7 searches against a limit of 6. The MCP server's own `SEARCH_CAP` now protects the
  SerpAPI quota for both.
- **Observability.** CrewAI records per-step timings, LLM retries, token counts and a redacted JSONL log per
  run. The n8n report has total latency and search count only, with no token or retry figures.
- **Reliability.** CrewAI retried 3 transient Gemini errors in one run without losing data. In n8n a failed run
  returns an empty HTTP 200, which a script has to detect by looking at the response size.

## 3. Practical differences seen while building

| Area | n8n | CrewAI |
|---|---|---|
| Building and inspecting | Visual canvas; every node's input and output can be opened | Code (Python Flow); read logs and report JSON |
| Changing behaviour | Edit nodes and prompts in the editor | Edit code and tests |
| Tests | Manual runs and a final validation gate | Unit, integration and failure-injection tests (47 pass in the CrewAI suite) |
| MCP | MCP Client node; its test pop-up could not be used for our server | Tool names get a prefix (`mcp_127_0_0_1_8001_mcp_...`); needs `mcp<2` |
| Maintenance | n8n v1 reaches end of support on 31 January 2027; webhook has no authentication | Python environment to maintain; no HTTP trigger built in |

## 4. What this comparison cannot show

- **One fictional brief**, three runs each. Early tuning runs of the CrewAI flow varied a lot (coverage 20% to
  60%, strong-source share 20% to 100%), so three runs are a small sample.
- **Coverage is judged by an AI** (Gemini), not by a person. Two passes over the same n8n runs gave 61% and 67%,
  so the judge moves by about one question. Some verdicts were generous.
- **Reproducibility** reuses cached search results in the repeat runs, so it mostly tests model consistency.
  Prices are counted as separate facts per number, so `8.33` per month and `99.99` per year look different.
  The metric also treats `0` and `free` as different facts and counted one year written as `2034.`; fixing
  both moves CrewAI from 51% to about 53%, still a fail.
- **The human rubric (strategy quality) was not measured.**
- **Only the CrewAI side has official-domain handling and token tracking**, so it is the richer implementation.
  The comparison shows what we built, not the ceiling of either tool.

## 5. Reading the result

On this setup CrewAI gave better coverage, much better source quality and fuller telemetry, at about 0.7 minutes
more latency. n8n was faster and easier to inspect, but it needs the source rule, token tracking and a fixed
question set before it could compete on the capstone KPIs. Neither implementation meets the source-quality or
reproducibility targets yet.


## Update, 24 December 2026

- **Human rubric collected** (one rater, the author, who knew which implementation made each run): CrewAI 3.44/5 and n8n 3.33/5. Both are below the 4/5 target (**FAIL**). Ratings are in `benchmarks/rubric/`; supplementary tables are in `benchmarks/results/*-rubric-supplement.*`.
- **KPI counting fix:** two small bugs in the reproducibility count were fixed. Re-measured on the same 3 CrewAI runs, reproducibility is 53% instead of 51% (still **FAIL**). The tables above show the original measurement.
- **Source quality:** a prompt change to prefer government and major-research sources was tried on one run and did not help (see the README); it was reverted.
