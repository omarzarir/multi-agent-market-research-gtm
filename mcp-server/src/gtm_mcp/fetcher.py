"""Safe HTTP fetching and HTML-to-text extraction (standard library only)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

from .config import Settings
from .security import assert_public_url

log = logging.getLogger("gtm_mcp.fetcher")

USER_AGENT = "gtm-research-bot/0.1 (educational capstone; read-only research)"
MAX_BODY_BYTES = 2_000_000
MAX_REDIRECTS = 5
_RETRY_STATUS = {429, 500, 502, 503, 504}
_TEXT_TYPES = ("text/", "application/xhtml+xml", "application/xml", "application/json")


class FetchError(Exception):
    """Network-level or protocol-level failure (never contains secrets)."""


@dataclass
class FetchResult:
    status_code: int
    final_url: str
    content_type: str
    body: bytes
    body_truncated: bool
    latency_ms: int


async def safe_fetch(
    settings: Settings,
    url: str,
    *,
    method: str = "GET",
    read_body: bool = True,
    client: httpx.AsyncClient | None = None,
) -> FetchResult:
    """Fetch a URL with SSRF checks on every redirect hop, a body-size cap, and
    retries (exponential backoff) on 429/5xx and network errors."""
    own = client is None
    http = client or httpx.AsyncClient(
        timeout=settings.http_timeout_seconds,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.5"},
    )
    started = time.perf_counter()
    current = url
    try:
        for _hop in range(MAX_REDIRECTS + 1):
            await assert_public_url(current)
            resp_status, headers, body, truncated = await _one_request(
                http, settings, method, current, read_body
            )
            location = headers.get("location")
            if 300 <= resp_status < 400 and location:
                current = urljoin(current, location)
                continue
            return FetchResult(
                status_code=resp_status,
                final_url=current,
                content_type=headers.get("content-type", "").split(";")[0].strip().lower(),
                body=body,
                body_truncated=truncated,
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        raise FetchError(f"too many redirects (more than {MAX_REDIRECTS})")
    finally:
        if own:
            await http.aclose()


async def _one_request(
    http: httpx.AsyncClient, settings: Settings, method: str, url: str, read_body: bool
) -> tuple[int, httpx.Headers, bytes, bool]:
    attempts = settings.http_max_retries + 1
    last_error = "unknown error"
    for attempt in range(attempts):
        try:
            async with http.stream(method, url, follow_redirects=False) as resp:
                if resp.status_code in _RETRY_STATUS and attempt < attempts - 1:
                    last_error = f"HTTP {resp.status_code}"
                else:
                    body, truncated = b"", False
                    if read_body and not (300 <= resp.status_code < 400):
                        async for chunk in resp.aiter_bytes():
                            body += chunk
                            if len(body) >= MAX_BODY_BYTES:
                                body, truncated = body[:MAX_BODY_BYTES], True
                                break
                    return resp.status_code, resp.headers, body, truncated
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = f"network error: {type(exc).__name__}"
        if attempt < attempts - 1:
            delay = min(8.0, 0.5 * (2**attempt)) + random.uniform(0, 0.25)
            log.warning("fetch retry %d/%d after %s", attempt + 1, attempts - 1, last_error)
            await asyncio.sleep(delay)
    raise FetchError(f"fetch failed after {attempts} attempts: {last_error}")


def is_text_type(content_type: str) -> bool:
    return not content_type or content_type.startswith(_TEXT_TYPES)


def decode_body(body: bytes, content_type_header_charset: str | None = None) -> str:
    return body.decode(content_type_header_charset or "utf-8", errors="replace")


# ---------- HTML -> text ----------

_SKIP = {"script", "style", "noscript", "template", "svg", "head", "iframe"}
_BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article",
          "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        elif tag in _SKIP:
            self._skip_depth += 1
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in _SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        elif not self._skip_depth:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str | None, str]:
    """Return (title, readable_text). Scripts, styles and page chrome are dropped."""
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # malformed markup: keep whatever was parsed
        log.warning("html parser stopped early on malformed markup")
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip() or None
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v\u00a0]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return title, text


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
