import httpx
import pytest
import respx
from mcp import Client

from gtm_mcp import security
from gtm_mcp import server as srv
from gtm_mcp.config import get_settings
from gtm_mcp.db import Database
from gtm_mcp.security import UrlBlocked
from gtm_mcp.serpapi_client import SERPAPI_URL

PAGE = """<html><head><title> Acme  Pricing </title><style>.x{color:red}</style>
<script>var secret = 1;</script></head><body><nav>menu</nav>
<h1>Acme CRM</h1><p>Plans start at <b>$29</b> per user/month.</p>
<script>alert(1)</script><p>Enterprise: contact sales.</p></body></html>"""

SERP = {"organic_results": [
    {"position": 1, "title": "Acme CRM - Official Site", "link": "https://www.acme.com/pricing",
     "snippet": "Acme CRM Pro costs $29/user/month billed yearly.", "date": "Jan 5, 2026"},
    {"position": 2, "title": "Best CRM tools | Blog", "link": "https://someblog.io/best-crm",
     "snippet": "Acme and Beta lead the market."},
    {"position": 3, "title": "Gov report", "link": "https://data.gov.in/crm", "snippet": "Stats."},
]}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test-key-123")
    monkeypatch.setenv("HTTP_MAX_RETRIES", "1")
    monkeypatch.setenv("EVIDENCE_URL_CHECK", "false")
    get_settings.cache_clear()
    monkeypatch.setattr(srv, "_db", Database(":memory:"))
    monkeypatch.setattr("asyncio.sleep", _no_sleep)

    async def fake_resolve(host):
        private = {"intranet.example": ["10.0.0.9"], "metadata.example": ["169.254.169.254"]}
        return private.get(host, ["93.184.216.34"])
    monkeypatch.setattr(security, "resolve", fake_resolve)
    yield
    get_settings.cache_clear()


async def _no_sleep(*_a, **_k):
    return None


@pytest.fixture
def mock():
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
async def client():
    async with Client(srv.mcp, raise_exceptions=True) as c:
        yield c


async def call(client, name, args):
    return await client.call_tool(name, args)


@pytest.mark.anyio
async def test_all_seven_tools_registered(client, mock):
    names = {t.name for t in (await client.list_tools()).tools}
    assert names == {"search_market_information", "search_competitors",
                     "get_competitor_information", "retrieve_source_content",
                     "validate_source_url", "collect_pricing_information",
                     "save_research_evidence"}


# ---------- retrieve_source_content ----------

@pytest.mark.anyio
async def test_retrieve_extracts_text_and_caches(client, mock):
    route = mock.get("https://example.com/p").mock(
        return_value=httpx.Response(200, text=PAGE, headers={"content-type": "text/html; charset=utf-8"}))
    r1 = await call(client, "retrieve_source_content", {"url": "https://example.com/p"})
    sc = r1.structured_content
    assert r1.is_error is False and sc["title"] == "Acme Pricing" and sc["cached"] is False
    assert "Plans start at $29 per user/month." in sc["text"]
    assert "secret" not in sc["text"] and "alert" not in sc["text"] and "color:red" not in sc["text"]
    assert len(sc["content_hash"]) == 64 and sc["truncated"] is False
    r2 = await call(client, "retrieve_source_content", {"url": "https://example.com/p", "max_chars": 500})
    assert r2.structured_content["cached"] is True and route.call_count == 1
    assert r2.structured_content["content_hash"] == sc["content_hash"]


@pytest.mark.anyio
async def test_retrieve_truncates(client, mock):
    body = "<html><body>" + "<p>" + "word " * 2000 + "</p></body></html>"
    mock.get("https://example.com/long").mock(return_value=httpx.Response(200, text=body, headers={"content-type": "text/html"}))
    r = await call(client, "retrieve_source_content", {"url": "https://example.com/long", "max_chars": 500})
    assert len(r.structured_content["text"]) <= 500 and r.structured_content["truncated"] is True


@pytest.mark.anyio
async def test_retrieve_blocks_private_targets_without_any_request(client, mock):
    meta = mock.get(url__regex=r"http://169\.254\.169\.254/.*").mock(return_value=httpx.Response(200, text="SECRET"))
    local = mock.get(url__regex=r"http://127\.0\.0\.1.*").mock(return_value=httpx.Response(200, text="SECRET"))
    for url in ["http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:8001/mcp",
                "http://intranet.example/admin", "http://metadata.example/x", "file:///etc/passwd"]:
        r = await call(client, "retrieve_source_content", {"url": url})
        assert r.is_error is True, url
        assert "SECRET" not in r.content[0].text
    assert meta.call_count == 0 and local.call_count == 0


@pytest.mark.anyio
async def test_retrieve_blocks_redirect_into_private_network(client, mock):
    mock.get("https://example.com/r").mock(return_value=httpx.Response(302, headers={"location": "http://10.0.0.1/secret"}))
    inner = mock.get("http://10.0.0.1/secret").mock(return_value=httpx.Response(200, text="SECRET"))
    r = await call(client, "retrieve_source_content", {"url": "https://example.com/r"})
    assert r.is_error is True and "blocked" in r.content[0].text and inner.call_count == 0


@pytest.mark.anyio
async def test_retrieve_follows_public_redirect(client, mock):
    mock.get("https://example.com/old").mock(return_value=httpx.Response(301, headers={"location": "/new"}))
    mock.get("https://example.com/new").mock(return_value=httpx.Response(200, text="<p>hello</p>", headers={"content-type": "text/html"}))
    r = await call(client, "retrieve_source_content", {"url": "https://example.com/old"})
    assert r.structured_content["final_url"] == "https://example.com/new" and "hello" in r.structured_content["text"]


@pytest.mark.anyio
async def test_retrieve_errors(client, mock):
    mock.get("https://example.com/missing").mock(return_value=httpx.Response(404))
    mock.get("https://example.com/doc.pdf").mock(return_value=httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}))
    mock.get("https://example.com/loop").mock(return_value=httpx.Response(302, headers={"location": "/loop"}))
    r = await call(client, "retrieve_source_content", {"url": "https://example.com/missing"})
    assert r.is_error and "404" in r.content[0].text
    r = await call(client, "retrieve_source_content", {"url": "https://example.com/doc.pdf"})
    assert r.is_error and "unsupported content type" in r.content[0].text
    r = await call(client, "retrieve_source_content", {"url": "https://example.com/loop"})
    assert r.is_error and "redirect" in r.content[0].text
    r = await call(client, "retrieve_source_content", {"url": "not a url"})
    assert r.is_error


# ---------- validate_source_url ----------

@pytest.mark.anyio
async def test_validate_ok_head_fallback_and_broken(client, mock):
    mock.head("https://example.com/ok").mock(return_value=httpx.Response(200))
    mock.head("https://example.com/nohead").mock(return_value=httpx.Response(405))
    mock.get("https://example.com/nohead").mock(return_value=httpx.Response(200))
    mock.head("https://example.com/gone").mock(return_value=httpx.Response(404))
    mock.get("https://example.com/gone").mock(return_value=httpx.Response(404))
    mock.head("https://example.com/bot").mock(return_value=httpx.Response(403))
    mock.get("https://example.com/bot").mock(return_value=httpx.Response(403))
    ok = (await call(client, "validate_source_url", {"url": "https://example.com/ok"})).structured_content
    assert ok["valid"] is True and ok["status_code"] == 200 and ok["https"] is True and ok["error"] is None
    fb = (await call(client, "validate_source_url", {"url": "https://example.com/nohead"})).structured_content
    assert fb["valid"] is True
    gone = (await call(client, "validate_source_url", {"url": "https://example.com/gone"})).structured_content
    assert gone["valid"] is False and gone["status_code"] == 404 and gone["error"] == "HTTP 404"
    bot = (await call(client, "validate_source_url", {"url": "https://example.com/bot"})).structured_content
    assert bot["valid"] is False and "automated" in bot["error"]


@pytest.mark.anyio
async def test_validate_network_error_and_blocked_do_not_raise(client, mock):
    route = mock.head("https://example.com/down").mock(side_effect=httpx.ConnectError("boom"))
    r = await call(client, "validate_source_url", {"url": "https://example.com/down"})
    d = r.structured_content
    assert r.is_error is False and d["valid"] is False and d["status_code"] is None
    assert "network error" in d["error"] and route.call_count == 2  # 1 try + 1 retry
    b = (await call(client, "validate_source_url", {"url": "http://127.0.0.1:8001/mcp"})).structured_content
    assert b["valid"] is False and "blocked" in b["error"]


@pytest.mark.anyio
async def test_validate_reports_tier_and_http(client, mock):
    mock.head("http://data.gov.in/a").mock(return_value=httpx.Response(200))
    d = (await call(client, "validate_source_url", {"url": "http://data.gov.in/a"})).structured_content
    assert d["quality_tier"] == "top_tier" and d["https"] is False and d["domain"] == "data.gov.in"


# ---------- save_research_evidence ----------

@pytest.mark.anyio
async def test_save_evidence_idempotent(client, mock):
    args = {"run_id": "run-1", "url": "https://data.gov.in/crm", "claim": "CRM market grew 12% in 2025",
            "quote": "grew 12%", "title": "Gov report"}
    a = (await call(client, "save_research_evidence", args)).structured_content
    b = (await call(client, "save_research_evidence", args)).structured_content
    assert a["saved"] is True and b["saved"] is False and a["evidence_id"] == b["evidence_id"]
    assert a["evidence_id"].startswith("EV-") and a["quality_tier"] == "top_tier"
    rows = srv.get_db().list_evidence("run-1")
    assert len(rows) == 1 and rows[0]["claim"] == "CRM market grew 12% in 2025"
    other = (await call(client, "save_research_evidence", {**args, "claim": "A different claim here"})).structured_content
    assert other["evidence_id"] != a["evidence_id"]


@pytest.mark.anyio
async def test_save_evidence_validation(client, mock):
    assert (await call(client, "save_research_evidence", {"run_id": "r", "url": "javascript:alert(1)", "claim": "valid claim"})).is_error
    assert (await call(client, "save_research_evidence", {"run_id": "r", "url": "https://a.com", "claim": "x"})).is_error
    assert (await call(client, "save_research_evidence", {"run_id": "", "url": "https://a.com", "claim": "valid claim"})).is_error


# ---------- search-based tools ----------

@pytest.mark.anyio
async def test_search_competitors(client, mock):
    route = mock.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json=SERP))
    r = await call(client, "search_competitors", {
        "product_description": "CRM software for small retail businesses", "industry": "CRM",
        "geography": "India", "known_competitors": ["Zoho", "HubSpot"]})
    sc = r.structured_content
    assert r.is_error is False and len(sc["queries_used"]) == 3 and route.call_count == 3
    urls = [c["source_url"] for c in sc["candidates"]]
    assert len(urls) == len(set(urls)) == 3          # same results across queries are de-duplicated
    first = sc["candidates"][0]
    assert first["name"] == "Acme CRM" and first["website"] == "https://www.acme.com"
    assert first["rationale"].startswith("Search result page, not yet verified")
    assert {c["quality_tier"] for c in sc["candidates"]} == {"secondary", "top_tier"}
    again = await call(client, "search_competitors", {
        "product_description": "CRM software for small retail businesses", "industry": "CRM",
        "geography": "India", "known_competitors": ["Zoho", "HubSpot"]})
    assert again.structured_content["cached"] is True and route.call_count == 3


@pytest.mark.anyio
async def test_competitor_information_marks_own_site_primary(client, mock):
    mock.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json=SERP))
    r = await call(client, "get_competitor_information",
                   {"competitor_name": "Acme CRM", "website": "https://www.acme.com"})
    facts = r.structured_content["facts"]
    tiers = {f["domain"]: f["quality_tier"] for f in facts}
    assert tiers["acme.com"] == "primary" and tiers["data.gov.in"] == "top_tier" and tiers["someblog.io"] == "secondary"
    assert all(f["text"] and f["source_url"].startswith("http") for f in facts)
    bad = await call(client, "get_competitor_information", {"competitor_name": "Acme", "website": "ftp://x"})
    assert bad.is_error


@pytest.mark.anyio
async def test_pricing_from_snippet_and_vendor_page(client, mock):
    mock.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json=SERP))
    mock.get("https://www.acme.com/pricing").mock(return_value=httpx.Response(
        200, text="<p>Starter ₹499 per month</p><p>Team $49 per user/month</p>", headers={"content-type": "text/html"}))
    r = await call(client, "collect_pricing_information", {"product_name": "Acme CRM", "website": "https://www.acme.com"})
    sc = r.structured_content
    texts = {s["price_text"] for s in sc["snippets"]}
    assert any("$29" in t for t in texts) and any("₹499" in t for t in texts) and any("$49" in t for t in texts)
    assert all(s["source_url"].startswith("http") for s in sc["snippets"])
    assert any(s["quality_tier"] == "primary" for s in sc["snippets"])
    assert "outdated" in sc["note"]


@pytest.mark.anyio
async def test_pricing_none_found_never_invents(client, mock):
    mock.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json={"organic_results": [
        {"position": 1, "title": "About", "link": "https://example.com/about", "snippet": "We make software."}]}))
    sc = (await call(client, "collect_pricing_information", {"product_name": "Ghost Product"})).structured_content
    assert sc["snippets"] == [] and "No price was found" in sc["note"]


@pytest.mark.anyio
async def test_search_failure_is_clean_tool_error_without_key(client, mock):
    mock.get(SERPAPI_URL).mock(return_value=httpx.Response(401, json={"error": "bad api_key=test-key-123"}))
    r = await call(client, "search_competitors", {"product_description": "A product description here"})
    assert r.is_error and "test-key-123" not in r.content[0].text


# ---------- evidence URL check ----------

@pytest.mark.anyio
async def test_evidence_url_must_come_from_a_real_result(client, mock, monkeypatch):
    monkeypatch.setenv("EVIDENCE_URL_CHECK", "true")
    get_settings.cache_clear()
    mock.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json=SERP))
    await call(client, "search_market_information", {"query": "crm market india", "num_results": 3})
    ok = await call(client, "save_research_evidence", {
        "run_id": "r1", "url": "https://someblog.io/best-crm", "claim": "Acme and Beta lead the market"})
    assert ok.is_error is False
    slash = await call(client, "save_research_evidence", {
        "run_id": "r1", "url": "https://someblog.io/best-crm/", "claim": "Acme and Beta lead the market"})
    assert slash.is_error is False
    bad = await call(client, "save_research_evidence", {
        "run_id": "r1", "url": "https://someblog.io/someblog.io/best-crm", "claim": "Acme and Beta lead"})
    assert bad.is_error is True
    msg = str(bad.content[0].text)
    assert "not saved" in msg and "https://someblog.io/best-crm" in msg
    urls = {r["url"] for r in srv.get_db().list_evidence("r1")}
    assert urls == {"https://someblog.io/best-crm", "https://someblog.io/best-crm/"}
