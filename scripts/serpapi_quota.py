"""Show how many SerpAPI searches are left, WITHOUT printing the key or the account email.

The SerpAPI Account API is free and is not counted against your monthly quota.
It reads SERPAPI_API_KEY from the environment or from the repo-root .env file.
Only these numeric / plan fields are printed; everything else in the answer is dropped.

Run:  cd mcp-server && uv run python ../scripts/serpapi_quota.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

SHOW = ("plan_name", "searches_per_month", "this_month_usage", "plan_searches_left",
        "extra_credits", "total_searches_left", "this_hour_searches",
        "account_rate_limit_per_hour", "plan_renewal_date")


def read_key() -> str:
    key = os.environ.get("SERPAPI_API_KEY", "").strip()
    env = Path(__file__).resolve().parents[1] / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("SERPAPI_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    return key


def main(client: httpx.Client | None = None) -> int:
    key = read_key()
    if not key:
        print("SERPAPI_API_KEY is not set (not in the environment, not in .env).")
        return 2
    try:
        with (client or httpx.Client(timeout=15)) as c:
            resp = c.get("https://serpapi.com/account.json", params={"api_key": key})
        data = resp.json()
    except Exception as exc:  # noqa: BLE001  never print exc text: it can contain the URL and key
        print(f"Could not read the SerpAPI account ({type(exc).__name__}).")
        return 1
    if resp.status_code != 200 or not isinstance(data, dict):
        print(f"SerpAPI answered HTTP {resp.status_code}; no usage numbers available.")
        return 1
    for k in SHOW:
        if k in data:
            print(f"{k:<28}: {data[k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
