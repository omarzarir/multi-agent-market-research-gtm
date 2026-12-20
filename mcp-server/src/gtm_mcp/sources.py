"""Source-quality classification.

Tiers (used for the 'at least 80% top-tier or primary sources' KPI):
  primary   - the competitor's / product owner's own domain
  top_tier  - government, education, intergovernmental bodies, and a curated
              list of major research firms, news organisations and journals
  secondary - everything else that has a valid domain
  unknown   - the domain could not be determined

The curated list is a judgement call. Review and edit TOP_TIER_DOMAINS for your
industry; the KPI report always states which list was used.
"""

from __future__ import annotations

from typing import Iterable
from urllib.parse import urlparse

TOP_TIER_SUFFIXES: tuple[str, ...] = (
    ".gov", ".gov.in", ".gov.uk", ".gov.au", ".edu", ".ac.uk", ".ac.in",
    ".edu.au", ".mil", ".int", ".europa.eu",
)

TOP_TIER_DOMAINS: frozenset[str] = frozenset({
    # news and business media
    "reuters.com", "bloomberg.com", "ft.com", "wsj.com", "nytimes.com",
    "economist.com", "apnews.com", "bbc.com", "theguardian.com",
    # research and consulting
    "gartner.com", "forrester.com", "idc.com", "mckinsey.com", "bcg.com",
    "bain.com", "deloitte.com", "pwc.com", "kpmg.com", "statista.com",
    "hbr.org",
    # international bodies and journals
    "worldbank.org", "imf.org", "oecd.org", "un.org", "who.int", "nature.com",
    "science.org", "ieee.org", "acm.org", "sciencedirect.com",
    # filings and standards
    "sec.gov", "nist.gov", "iso.org", "cert-in.org.in",
})


def domain_of(url: str) -> str:
    """Lower-case host without a leading 'www.'; empty string if unparseable."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def classify_domain(host: str, primary_domains: Iterable[str] = ()) -> str:
    if not host:
        return "unknown"
    for pd in primary_domains:
        if pd and _matches(host, pd):
            return "primary"
    if host.endswith(TOP_TIER_SUFFIXES):
        return "top_tier"
    if any(_matches(host, d) for d in TOP_TIER_DOMAINS):
        return "top_tier"
    return "secondary"


def classify_url(url: str, primary_domains: Iterable[str] = ()) -> str:
    return classify_domain(domain_of(url), primary_domains)
