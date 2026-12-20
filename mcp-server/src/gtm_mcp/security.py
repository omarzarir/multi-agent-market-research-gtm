"""SSRF guard for tools that fetch URLs chosen by an LLM or a search result.

A URL is allowed only if it is plain http(s) on a standard port, carries no
credentials, and EVERY address its host resolves to is a public (global) IP.
This blocks localhost, private LAN ranges, link-local and cloud-metadata
addresses (169.254.169.254), carrier-grade NAT, multicast and reserved ranges,
including IPv4-mapped IPv6 forms and numeric hosts like http://2130706433/.

Known limit: the host is resolved here and again by the HTTP client, so a
DNS-rebinding attacker could in theory answer differently the second time.
Redirects are re-checked hop by hop, which closes the common redirect bypass.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import anyio

ALLOWED_PORTS = {None, 80, 443}
_BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home.arpa")


class UrlBlocked(ValueError):
    """The URL points somewhere this server refuses to fetch."""


async def resolve(host: str) -> list[str]:
    """Resolve a hostname to IP strings. Tests replace this function."""
    try:
        infos = await anyio.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UrlBlocked(f"cannot resolve host {host!r}") from exc
    return sorted({str(info[4][0]) for info in infos})


def _check_ip(ip_text: str, host: str) -> None:
    ip = ipaddress.ip_address(ip_text.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast:
        raise UrlBlocked(f"blocked: {host!r} resolves to non-public address {ip}")


async def assert_public_url(url: str) -> None:
    """Raise UrlBlocked unless the URL is safe to fetch."""
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError as exc:
        raise UrlBlocked("blocked: malformed URL") from exc
    if parsed.scheme not in ("http", "https"):
        raise UrlBlocked(f"blocked: scheme {parsed.scheme!r} is not allowed")
    if parsed.username or parsed.password:
        raise UrlBlocked("blocked: URLs with embedded credentials are not allowed")
    if port not in ALLOWED_PORTS:
        raise UrlBlocked(f"blocked: port {port} is not allowed (only 80 and 443)")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise UrlBlocked("blocked: URL has no host")
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise UrlBlocked(f"blocked: host {host!r} is not public")
    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        addresses = await resolve(host)
    if not addresses:
        raise UrlBlocked(f"cannot resolve host {host!r}")
    for address in addresses:
        _check_ip(address, host)
