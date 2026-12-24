# Architecture diagrams
Mermaid diagrams (rendered by GitHub). Source files are in `docs/diagrams/`.

## Figure D1 - System architecture

Both implementations read the same brief, call the same MCP server, and write the same report shape. The dashboard, exporter and KPI tool all read that report.

```mermaid
flowchart TB
    subgraph IN[Input]
        B[Project brief JSON]
    end
    subgraph A[Implementation A - n8n]
        N1[Webhook / Manual Trigger] --> N2[Validate Brief]
        N2 --> N3[Head Planner]
        N3 --> N4[Research Agent]
        N4 --> N5[Analyst Agent]
        N5 --> N6[Strategy Agent]
        N6 --> N7[Final Validation Gate]
    end
    subgraph C[Implementation B - CrewAI Flow]
        C1[validate_brief] --> C2[plan]
        C2 --> C3[research]
        C3 --> C4[analyze]
        C4 --> C5[strategize]
        C5 --> C6[final_gate]
    end
    subgraph M[MCP server - 7 tools]
        T1[search_market_information]
        T2[search_competitors]
        T3[get_competitor_information]
        T4[collect_pricing_information]
        T5[retrieve_source_content]
        T6[validate_source_url]
        T7[save_research_evidence]
    end
    DB[(SQLite: evidence, cache, api_usage)]
    S[SerpAPI]
    G[Gemini LLM]
    B --> N1
    B --> C1
    N4 -- MCP --> M
    C3 -- MCP --> M
    M --> DB
    M --> S
    A -. prompts .-> G
    C -. prompts .-> G
    N7 --> R[Report JSON]
    C6 --> R
    R --> D[Streamlit dashboard]
    R --> X[gtm-report: PDF, DOCX, Markdown]
    X --> GD[gtm-gdocs: Google Docs / Drive]
    R --> K[gtm-kpi: measured KPIs]
```

## Figure D2 - Implementation A: n8n workflow

Node order of `gtm-phase5-workflow-v3.json`. Dotted lines are sub-nodes (the shared Gemini model and the MCP client tool).

```mermaid
flowchart LR
    MT[Manual Trigger] --> SB[Sample Brief]
    SB --> VB[Validate Brief]
    WH[Webhook Brief POST] --> VB
    VB --> HP[Head Planner agent]
    HP --> PP[Parse Plan]
    PP --> RA[Research Agent]
    RA --> PE[Parse Evidence]
    PE --> AA[Analyst Agent]
    AA --> PA[Parse Analysis]
    PA --> SA[Strategy Agent]
    SA --> PS[Parse Strategy]
    PS --> FG[Final Validation Gate]
    FG --> RW[Respond to Webhook]
    GM{{Gemini Chat Model}} -.-> HP
    GM -.-> RA
    GM -.-> AA
    GM -.-> SA
    MC{{MCP Client}} -.-> RA
```

## Figure D3 - Implementation B: CrewAI Flow

`GTMFlow` steps, the research budget guard, retries on transient model errors, and the two possible end states.

```mermaid
flowchart TD
    V[validate_brief] -->|ok| P[plan: Head Planner]
    V -->|invalid| X1[stop with clear error]
    P --> R[research: Research Agent + MCP tools]
    R --> BG{search budget guard}
    BG -->|within cap| R
    BG -->|cap reached| A
    R --> A[analyze: Analyst Agent]
    A --> S[strategize: Strategy Agent]
    S --> F[final_gate: validation and source policy]
    F -->|passed| OK[status: completed]
    F -->|uncited claims or unresolved ids| NR[status: needs_review]
    OK --> J[output/runs/run-id.json]
    NR --> J
    P -. retries on 503 or timeout .-> P
```

## Figure D4 - How a claim becomes evidence

A claim is saved only if its URL was really returned by a search or page fetch of this server. This check was added after an agent mangled a URL.

```mermaid
sequenceDiagram
    participant RA as Research Agent
    participant MCP as MCP server
    participant DB as SQLite cache and evidence
    participant SP as SerpAPI
    participant WEB as Source website
    RA->>MCP: search_market_information(query)
    MCP->>DB: look up cached search
    alt cache hit
        DB-->>MCP: cached results (no search billed)
    else cache miss
        MCP->>SP: live search (counted against SEARCH_CAP)
        SP-->>MCP: results
        MCP->>DB: store results
    end
    MCP-->>RA: titles, urls, snippets
    RA->>MCP: retrieve_source_content(url)
    MCP->>WEB: fetch page (private networks blocked)
    WEB-->>MCP: text
    MCP-->>RA: text, content hash, cached flag
    RA->>MCP: save_research_evidence(claim, quote, url)
    MCP->>DB: was this url returned by a search or fetch?
    alt url never seen
        MCP-->>RA: error, did you mean the closest real url
    else url known
        MCP->>MCP: classify source tier
        MCP->>DB: save evidence
        MCP-->>RA: evidence id EV-xxxxxxxxxx
    end
```

## Figure D5 - How the KPIs are measured

`gtm-kpi` reads run reports and measures each KPI. The human rubric was not measured and stays marked as such.

```mermaid
flowchart LR
    R1[3 CrewAI run reports] --> K[gtm-kpi]
    R2[3 n8n run reports] --> K
    K --> C[Coverage: AI judge per research question]
    K --> Q[Source quality: strong source share]
    K --> L[Broken links: HTTP check of each unique url]
    K --> T[Latency: per run]
    K --> P[Reproducibility: overlap of key facts across runs]
    K --> E[Cost: searches and tokens vs caps]
    K --> H[Human rubric: NOT MEASURED]
    C --> O[benchmarks/results/*.md and *.json]
    Q --> O
    L --> O
    T --> O
    P --> O
    E --> O
    H --> O
```
