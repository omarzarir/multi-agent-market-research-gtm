"""Print a short, safe summary of a run report (no keys, hosts only). Default: the newest report.
Usage: uv run python scripts/inspect_run.py [path-to-report.json]"""
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

path = Path(sys.argv[1]) if len(sys.argv) > 1 else max(
    Path("output/runs").glob("run-*.json"), key=lambda p: p.stat().st_mtime)
r = json.loads(path.read_text(encoding="utf-8"))
v = r["validation"]["stats"]
print("report          :", path.name, "| status:", r["status"], "| source:", r.get("evidence_source"))
print("claims/uncited  :", v["claims"], "/", v["uncited"], "| strong-source share:",
      v["strong_source_share"], "| tiers:", v["evidence_tiers"])
print("searches        :", r["research"]["search_calls"], "of", r["research"]["search_limit"],
      "| refused:", r["research"]["refused_searches"], "| tools:", r["research"]["tool_calls"])
print("evidence:")
for e in r["evidence"]:
    print(f"  {e['evidence_id']}  {e['quality_tier']:<9} {urlparse(e['source_url']).hostname}")
print("re-tiered       :", [(c["evidence_id"], c["domain"]) for c in r.get("source_policy", {}).get("reclassified", [])])
print("gaps:")
for g in r["research"].get("gaps", []):
    print("  -", g[:160])
print("steps           :", [(s["step"], s["seconds"], s["total_tokens"]) for s in r.get("step_timings", [])])
print("cost            :", {k: r["cost"][k] for k in ("total_tokens", "llm_requests", "search_calls")})
