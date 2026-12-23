"""CLI:  uv run gtm-crew --fake-llm      (offline, free, deterministic)
       uv run gtm-crew                 (real Gemini, STUB tools, no search cost)
"""
from __future__ import annotations

import argparse
import json
import sys

from dotenv import find_dotenv, load_dotenv

from .flow import DATA_LABEL, GTMFlow
from .sourcepolicy import parse_official_domains

SAMPLE_BRIEF = {
    "company_name": "SAMPLE: InvoiceBuddy",
    "product_description": ("A fictional mobile-first invoicing and GST billing app for small "
                            "retail shops in India."),
    "industry": "SaaS / accounting and billing software",
    "geography": "India",
    "goal": "Plan the first 90 days of a go-to-market launch.",
    "target_customers": "Small retailers with 1 to 10 employees",
    "known_competitors": ["Zoho Books", "Vyapar"],
}


# Real companies named in the SAMPLE brief; the domains are INPUT, editable with --official-domains.
SAMPLE_OFFICIAL_DOMAINS = {"Zoho Books": "zoho.com", "Vyapar": "vyaparapp.in"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gtm-crew", description=__doc__)
    p.add_argument("--fake-llm", action="store_true",
                   help="use a scripted offline model (no API key, no cost)")
    p.add_argument("--brief", help="path to a brief JSON file (default: built-in SAMPLE brief)")
    p.add_argument("--max-searches", type=int, default=6)
    p.add_argument("--tools", choices=["stub", "mcp"], default="stub",
                   help="stub = MOCK data (free); mcp = real search through the MCP server")
    p.add_argument("--mcp-url", default="http://127.0.0.1:8001/mcp")
    p.add_argument("--official-domains", default=None,
                   help="competitor official sites, e.g. 'Zoho Books=zoho.com,Vyapar=vyaparapp.in'; "
                        "evidence on these domains is tiered primary (default for the SAMPLE brief)")
    p.add_argument("--out-dir", default="output/runs")
    args = p.parse_args(argv)

    load_dotenv(find_dotenv(usecwd=True))  # finds the repo-root .env; never printed

    if args.brief:
        brief, label = json.load(open(args.brief, encoding="utf-8")), ""
        official = brief.pop("official_domains", {})   # optional key in the brief file
    else:
        brief, label, official = SAMPLE_BRIEF, DATA_LABEL, SAMPLE_OFFICIAL_DOMAINS
    if args.official_domains is not None:
        official = parse_official_domains(args.official_domains)

    if args.fake_llm:
        from .fake_llm import FakeLLM
        llm = FakeLLM()
    else:
        from .llm import get_llm
        llm = get_llm()

    if args.tools == "mcp":
        from .backends import McpBackend
        factory = lambda n: McpBackend(n, args.mcp_url)  # noqa: E731
    else:
        from .backends import StubBackend
        factory = StubBackend
    flow = GTMFlow(llm=llm, backend_factory=factory, out_dir=args.out_dir)
    flow.kickoff(inputs={"brief": brief, "limits": {"max_searches": args.max_searches},
                         "data_label": label,
                         "official_domains": official})
    r = flow.state.report
    v = r["validation"]["stats"]
    print(f"\n=== RUN SUMMARY (tools: {r['evidence_source']}"
          + (", evidence is MOCK)" if r["evidence_source"] == "STUB" else ", REAL evidence)") + " ===")
    print(f"run_id          : {r['run_id']}")
    print(f"status          : {r['status']}")
    print(f"evidence items  : {v['evidence_items']}")
    print(f"claims / uncited: {v['claims']} / {v['uncited']}  (citation rate {v['citation_rate']})")
    print(f"search calls    : {r['research']['search_calls']} of limit {r['research']['search_limit']}")
    print(f"tool calls      : {r['research']['tool_calls']}")
    sp = r["source_policy"]
    print(f"re-tiered       : {len(sp['reclassified'])} item(s) primary via official domains "
          f"{list(sp['official_domains'].values())}")
    print(f"LLM retries     : {len(r['llm_retries'])}")
    print(f"latency         : {r['latency_seconds']} s")
    for st in r["step_timings"]:
        print(f"  step {st['step']:<10}: {st['seconds']:>6} s, {st['total_tokens']} tokens, "
              f"{st['attempts']} attempt(s)")
    c = r["cost"]
    print(f"LLM tokens      : {c['total_tokens']} (prompt {c['prompt_tokens']}, "
          f"completion {c['completion_tokens']}), requests {c['llm_requests']}")
    print(f"estimated cost  : "
          + (f"${c['estimated_llm_cost_usd']}" if c["estimated_llm_cost_usd"] is not None
             else "not priced (free tier: nothing billed)"))
    for w in r["warnings"]:
        print(f"warning         : {w}")
    for i in r["validation"]["issues"]:
        print(f"issue           : {i}")
    print(f"report file     : {args.out_dir}/{r['run_id']}.json")
    print(f"log file        : {r['log_file']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
