"""Runtime configuration for the GTM research MCP server.

All secrets come from environment variables (or a local .env file that is
git-ignored). Nothing sensitive is ever hardcoded.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# src/gtm_mcp/config.py -> parents[3] is the repository root
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    serpapi_api_key: str = ""
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8001
    database_path: Path = REPO_ROOT / "data" / "research.db"

    http_timeout_seconds: float = Field(default=15.0, gt=0)
    http_max_retries: int = Field(default=3, ge=0, le=6)
    max_content_chars: int = Field(default=20000, ge=1000)
    cache_ttl_seconds: int = Field(default=86400, ge=0)
    serpapi_cost_per_search_usd: float = Field(default=0.0, ge=0)
    # Safety cap on LIVE (uncached) SerpAPI searches in a rolling window; 0 = no cap.
    # It protects the monthly quota from a runaway agent (any client: n8n or CrewAI).
    search_cap: int = Field(default=0, ge=0)
    search_cap_window_hours: int = Field(default=24, ge=1)
    # Refuse to save evidence for a URL that no search or page fetch of this server returned
    # (catches URLs the agent mistyped or invented).
    evidence_url_check: bool = True
    log_level: str = "INFO"

    @property
    def resolved_db_path(self) -> Path:
        path = self.database_path
        return path if path.is_absolute() else REPO_ROOT / path


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def configure_logging(level: str | None = None) -> logging.Logger:
    """Structured-ish logging to stderr (stdout is reserved for stdio transport)."""
    logging.basicConfig(
        level=getattr(logging, (level or get_settings().log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    return logging.getLogger("gtm_mcp")
