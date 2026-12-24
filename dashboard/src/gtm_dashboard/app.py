"""Streamlit dashboard. Read-only: it only displays run reports that already exist on disk."""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import streamlit as st

from gtm_dashboard.loader import (escape_md, evidence_index, evidence_rows, kpi_rows, load_runs,
                                  runs_table, safe_url)

HERE = Path(__file__).resolve().parents[2]          # .../dashboard
DEFAULT_DIRS = [HERE.parent / "crewai-impl" / "output" / "runs", HERE / "data" / "n8n"]


def run_dirs() -> list[Path]:
    env = os.environ.get("GTM_RUN_DIRS")
    return [Path(p) for p in env.split(os.pathsep) if p] if env else DEFAULT_DIRS


def claim_list(claims, idx, empty="No items."):
    if not claims:
        st.caption(empty)
        return
    for c in claims:
        ids = c.get("evidence_ids") or []
        if ids:
            tag = " ".join(f"`{i}`" for i in ids)
        elif c.get("plan_item"):
            tag = ":gray[plan item, no citation required]"
        else:
            tag = ":red[**uncited**]"
        st.markdown(f"- {escape_md(c.get('text'))} {tag}")


# ---------------------------------------------------------------- pages
def page_overview(runs, run):
    st.title("Run overview")
    if run.is_mock:
        st.warning("This run used MOCK tools (stub data). It shows plumbing only, not research.")
    if run.data.get("data_label"):
        st.info(escape_md(run.data["data_label"]))
    s = run.stats
    c = st.columns(4)
    c[0].metric("Status", str(run.data.get("status")))
    c[1].metric("Citation rate", f"{s.get('citation_rate', 0):.0%}")
    c[2].metric("Strong sources", f"{s.get('strong_source_share', 0):.0%}")
    c[3].metric("Evidence items", s.get("evidence_items", 0))
    c = st.columns(4)
    rc = run.data.get("research") or {}
    c[0].metric("Searches used", f"{rc.get('search_calls', 0)} / {rc.get('search_limit', '?')}")
    c[1].metric("Latency", f"{(run.data.get('latency_seconds') or 0) / 60:.1f} min")
    c[2].metric("Unresolved IDs", s.get("unresolved_ids", 0))
    c[3].metric("LLM retries", len(run.data.get("llm_retries") or []))
    st.subheader("Capstone KPIs for this run")
    st.dataframe(pd.DataFrame(kpi_rows(run)), hide_index=True, use_container_width=True)
    st.caption("A single run cannot prove a KPI. Rubric, reproducibility, cost and link checks "
               "come from the Phase 11 benchmark; until then they stay 'not measured'.")
    for w in run.data.get("warnings") or []:
        st.warning(escape_md(w))
    for issue in (run.data.get("validation") or {}).get("issues") or []:
        st.error(escape_md(issue))
    st.subheader("All loaded runs")
    st.dataframe(pd.DataFrame(runs_table(runs)), hide_index=True, use_container_width=True)


def page_evidence(runs, run):
    st.title("Evidence")
    rows = evidence_rows(run)
    if not rows:
        st.warning("This run has no evidence items.")
        return
    tiers = (run.stats.get("evidence_tiers") or {})
    st.bar_chart(pd.Series(tiers, name="items"))
    st.caption("Tiers: primary (vendor/official), top_tier (major research or press), "
               "secondary (blogs, aggregators, forums), unknown.")
    for e in rows:
        with st.expander(f"{e['evidence_id']} · {e['tier']} · {e['title'][:80] or 'untitled'}"):
            st.markdown(f"**Claim:** {escape_md(e['claim'])}")
            if e["quote"]:
                st.markdown(f"**Quote:** {escape_md(e['quote'])}")
            if e["url"]:
                st.markdown(f"[Open source]({e['url']})  \n`{e['url']}`")
            else:
                st.caption("No valid http(s) URL stored.")
            if e["published"]:
                st.caption(f"Published: {e['published']}")


def page_analysis(runs, run):
    st.title("Market analysis")
    a, idx = run.analysis, evidence_index(run)
    st.subheader("Market summary")
    claim_list(a.get("market_summary"), idx)
    st.subheader("Competitors")
    for comp in a.get("competitors") or []:
        with st.expander(escape_md(comp.get("name"))):
            st.markdown(escape_md(comp.get("positioning")) + " " +
                        " ".join(f"`{i}`" for i in comp.get("evidence_ids") or []))
            l, r = st.columns(2)
            with l:
                st.markdown("**Strengths**")
                claim_list(comp.get("strengths"), idx)
            with r:
                st.markdown("**Weaknesses**")
                claim_list(comp.get("weaknesses"), idx)
    st.subheader("Pricing matrix")
    pm = a.get("pricing_matrix") or []
    if pm:
        st.dataframe(pd.DataFrame([{**p, "evidence_ids": ", ".join(p.get("evidence_ids") or [])}
                                   for p in pm]), hide_index=True, use_container_width=True)
    else:
        st.caption("No pricing rows.")
    st.subheader("SWOT")
    sw = a.get("swot") or {}
    c1, c2 = st.columns(2)
    for col, key in ((c1, "strengths"), (c2, "weaknesses"), (c1, "opportunities"), (c2, "threats")):
        with col:
            st.markdown(f"**{key.title()}**")
            claim_list(sw.get(key), idx)
    st.subheader("Marketing mix (4P + people, process, physical evidence)")
    mm = a.get("marketing_mix") or {}
    for key in ("product", "price", "place", "promotion", "people", "process", "physical_evidence"):
        st.markdown(f"**{key.replace('_', ' ').title()}**")
        claim_list(mm.get(key), idx)


def page_strategy(runs, run):
    st.title("Go-to-market strategy")
    s, idx = run.strategy, evidence_index(run)
    st.subheader("Ideal customer profile")
    icps = s.get("icps") or ([s["icp"]] if s.get("icp") else [])
    if not icps:
        st.caption("No items.")
    for icp in icps:
        if icp.get("name"):
            st.markdown(f"**{escape_md(icp.get('name'))}**")
        st.markdown(escape_md(icp.get("description")))
        l, r = st.columns(2)
        with l:
            if icp.get("firmographics"):
                st.markdown("**Firmographics**")
                claim_list(icp.get("firmographics"), idx)
        with r:
            st.markdown("**Pain points**")
            claim_list(icp.get("pain_points"), idx)
    st.subheader("Value proposition")
    claim_list([s["value_proposition"]] if s.get("value_proposition") else [], idx)
    st.subheader("Messaging")
    for m in s.get("messaging") or []:
        ids = " ".join(f"`{i}`" for i in m.get("evidence_ids") or []) or ":red[**uncited**]"
        st.markdown(f"- **{escape_md(m.get('audience'))}:** {escape_md(m.get('message'))} {ids}")
    st.subheader("Channels")
    st.dataframe(pd.DataFrame([{"channel": c.get("name"), "rationale": c.get("rationale"),
                                "evidence_ids": ", ".join(c.get("evidence_ids") or [])}
                               for c in s.get("channels") or []]),
                 hide_index=True, use_container_width=True)
    st.subheader("Launch plan")
    for ph in s.get("launch_plan") or []:
        head = escape_md(ph.get("window"))
        if ph.get("objective"):
            head += ": " + escape_md(ph.get("objective"))
        st.markdown(f"**{head}**")
        claim_list(ph.get("actions"), idx)
    st.subheader("Risks")
    claim_list(s.get("risks"), idx)
    if s.get("kpis"):
        st.subheader("Plan KPIs")
        st.dataframe(pd.DataFrame(s["kpis"]), hide_index=True, use_container_width=True)
    if s.get("assumptions"):
        st.subheader("Assumptions (labelled by the agent)")
        for x in s["assumptions"]:
            st.markdown(f"- {escape_md(x)}")


def page_details(runs, run):
    st.title("Run details")
    st.subheader("Research tool use")
    rc = run.data.get("research") or {}
    st.json({k: rc.get(k) for k in ("tool_calls", "search_calls", "search_limit", "refused_searches",
                                    "reported_not_saved") if k in rc})
    st.subheader("Gaps the Research Agent reported")
    for g in rc.get("gaps") or []:
        st.markdown(f"- {escape_md(g)}")
    st.subheader("Plan (Head Planner)")
    for q in (run.data.get("plan") or {}).get("research_questions", []):
        st.markdown(f"- **{escape_md(q.get('id'))}** ({escape_md(q.get('priority'))}): "
                    f"{escape_md(q.get('question'))}")
    st.subheader("LLM retries")
    st.dataframe(pd.DataFrame(run.data.get("llm_retries") or []), hide_index=True)
    st.subheader("Source file")
    st.code(str(run.path))
    with st.expander("Raw report JSON"):
        st.json(run.data)


def page_compare(runs, run):
    st.title("n8n vs CrewAI")
    st.caption("Built only from runs found on disk. Do not read a winner from one run each: "
               "the real comparison uses the Phase 11 benchmark (repeated runs).")
    df = pd.DataFrame(runs_table(runs))
    if df.empty:
        st.warning("No runs loaded.")
        return
    real = df[df["data"] == "real tools"]
    if real.empty:
        st.warning("Only MOCK runs are loaded.")
        return
    g = real.groupby("implementation").agg(
        runs=("run_id", "count"), citation_rate=("citation_rate", "mean"),
        strong_source_share=("strong_source_share", "mean"), evidence=("evidence", "mean"),
        searches=("searches", "mean"), latency_s=("latency_s", "mean"),
        llm_retries=("llm_retries", "sum"))
    st.dataframe(g.round(3), use_container_width=True)
    missing = {"n8n", "CrewAI"} - set(g.index)
    if missing:
        st.info("No real run loaded for: " + ", ".join(sorted(missing)) +
                ". Save the n8n 'Final Validation Gate' output as a .json file in dashboard/data/n8n/.")


PAGES = {"Overview": page_overview, "Evidence": page_evidence, "Analysis": page_analysis,
         "Strategy": page_strategy, "Run details": page_details, "n8n vs CrewAI": page_compare}


def main() -> None:
    st.set_page_config(page_title="GTM multi-agent dashboard", layout="wide")
    res = load_runs(run_dirs())
    st.sidebar.header("GTM dashboard")
    if not res.runs:
        st.title("No run reports found")
        st.write("Looked in:")
        for d in run_dirs():
            st.code(str(d))
        st.write("Run `uv run gtm-crew` in `crewai-impl` first, or save an n8n gate output "
                 "as JSON in `dashboard/data/n8n/`.")
        return
    labels = [f"{r.run_id} · {r.implementation}" + (" · MOCK" if r.is_mock else "") for r in res.runs]
    choice = st.sidebar.selectbox("Run", labels)
    run = res.runs[labels.index(choice)]
    page = st.sidebar.radio("Page", list(PAGES))
    if res.skipped:
        with st.sidebar.expander(f"{len(res.skipped)} file(s) skipped"):
            for f, why in res.skipped:
                st.caption(f"{f}: {why}")
    PAGES[page](res.runs, run)


main()
