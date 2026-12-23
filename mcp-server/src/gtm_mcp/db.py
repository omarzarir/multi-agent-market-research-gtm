"""SQLite persistence: evidence store, page/search cache, API usage log."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

_SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id    TEXT PRIMARY KEY,
    run_id         TEXT NOT NULL,
    claim          TEXT NOT NULL,
    quote          TEXT NOT NULL DEFAULT '',
    url            TEXT NOT NULL,
    title          TEXT,
    published_date TEXT,
    quality_tier   TEXT NOT NULL,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_run ON evidence(run_id);

CREATE TABLE IF NOT EXISTS cache (
    cache_key  TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    fetched_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_usage (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    tool        TEXT NOT NULL,
    provider    TEXT NOT NULL,
    ok          INTEGER NOT NULL,
    latency_ms  INTEGER NOT NULL,
    est_cost_usd REAL NOT NULL DEFAULT 0
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


class Database:
    """Small thread-safe wrapper around one SQLite file."""

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # ----- evidence -----

    @staticmethod
    def evidence_id_for(run_id: str, url: str, claim: str) -> str:
        return "EV-" + make_key(run_id, url, claim)[:10].upper()

    def save_evidence(
        self,
        *,
        run_id: str,
        claim: str,
        quote: str,
        url: str,
        title: str | None,
        published_date: str | None,
        quality_tier: str,
    ) -> tuple[str, bool, str]:
        """Insert evidence. Returns (evidence_id, newly_saved, created_at)."""
        evidence_id = self.evidence_id_for(run_id, url, claim)
        now = utc_now()
        with self._tx() as conn:
            existing = conn.execute(
                "SELECT created_at FROM evidence WHERE evidence_id = ?", (evidence_id,)
            ).fetchone()
            if existing:
                return evidence_id, False, existing["created_at"]
            conn.execute(
                "INSERT INTO evidence (evidence_id, run_id, claim, quote, url, title,"
                " published_date, quality_tier, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (evidence_id, run_id, claim, quote, url, title, published_date,
                 quality_tier, now),
            )
        return evidence_id, True, now

    def list_evidence(self, run_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM evidence WHERE run_id = ? ORDER BY created_at", (run_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ----- cache -----

    def cache_get(self, key: str, ttl_seconds: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload, fetched_at FROM cache WHERE cache_key = ?", (key,)
            ).fetchone()
        if not row or time.time() - row["fetched_at"] > ttl_seconds:
            return None
        return json.loads(row["payload"])

    def cache_put(self, key: str, kind: str, payload: dict) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO cache (cache_key, kind, payload, fetched_at)"
                " VALUES (?,?,?,?)",
                (key, kind, json.dumps(payload), time.time()),
            )

    def url_seen(self, url: str) -> bool:
        """True if this exact URL (or its trailing-slash twin) appears in a cached result."""
        variants = {url, url.rstrip("/"), url.rstrip("/") + "/"}
        needles = set()
        for v in variants:
            needles.add(json.dumps(v))
            needles.add(json.dumps(v, ensure_ascii=False))
        with self._lock:
            for n in needles:
                row = self._conn.execute(
                    "SELECT 1 FROM cache WHERE instr(payload, ?) > 0 LIMIT 1", (n,)).fetchone()
                if row:
                    return True
        return False

    def similar_known_url(self, url: str) -> str | None:
        """A cached URL that shares the last path segment of `url` (for a helpful error)."""
        import re
        seg = [x for x in url.split("?")[0].rstrip("/").split("/") if x][-1:] or [""]
        seg = seg[0]
        if len(seg) < 4:
            return None
        with self._lock:
            rows = self._conn.execute("SELECT payload FROM cache").fetchall()
        found: set[str] = set()
        for r in rows:
            for m in re.finditer(r'"(https?://[^"\\]+)"', r["payload"]):
                if seg in m.group(1):
                    found.add(m.group(1))
        return min(found, key=len) if found else None

    # ----- usage -----

    def log_usage(
        self, *, tool: str, provider: str, ok: bool, latency_ms: int, est_cost_usd: float = 0.0
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO api_usage (ts, tool, provider, ok, latency_ms, est_cost_usd)"
                " VALUES (?,?,?,?,?,?)",
                (utc_now(), tool, provider, int(ok), latency_ms, est_cost_usd),
            )

    def live_searches_since(self, hours: int) -> int:
        """Successful LIVE SerpAPI searches in the last ``hours`` (cache hits are not counted)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM api_usage"
                " WHERE provider='serpapi' AND ok=1 AND ts >= ?", (cutoff,)).fetchone()
        return int(row["n"])

    def usage_summary(self) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(est_cost_usd),0) AS cost,"
                " COALESCE(AVG(latency_ms),0) AS avg_ms FROM api_usage"
            ).fetchone()
        return dict(row)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
