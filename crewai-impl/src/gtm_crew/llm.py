"""LLM factory. Keys come from environment variables only."""
from __future__ import annotations

import os

from crewai import LLM


def get_llm():
    """Gemini through CrewAI's native provider.

    Env: LLM_API_KEY (required), LLM_MODEL (default gemini-3.5-flash-lite).
    The key is never logged or printed.
    """
    key = os.environ.get("LLM_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "LLM_API_KEY is not set. Put it in .env (chmod 600) with a hidden prompt; "
            "never paste it into chat or commit it."
        )
    model = os.environ.get("LLM_MODEL", "gemini-3.5-flash-lite").strip()
    if "/" not in model:
        model = f"gemini/{model}"
    return LLM(model=model, api_key=key, temperature=0.2, max_retries=5)
