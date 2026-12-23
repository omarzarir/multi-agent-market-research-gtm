import httpx
import pytest
import respx
from mcp import Client

from gtm_mcp import server as srv
from gtm_mcp.config import get_settings
from gtm_mcp.db import Database
from gtm_mcp.serpapi_client import SERPAPI_URL

SAMPLE = {
    "organic_results": [
        {"position": 1, "title": "Market report", "link": "https://www.gartner.com/en/x",
         "snippet": "Market grew 12%.", "date": "Mar 3, 2026"},
        {"position": 2, "title": "Blog", "link": "https://someblog.io/post", "snippet": "Opinion."},
        {"position": 3, "title": "No link"},
        {"position": 4, "title": "Gov data", "link": "https://data.gov.in/a", "snippet": "Stats."},
    ]
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test-key-123")
    monkeypatch.setenv("HTTP_MAX_RETRIES", "2")
    get_settings.cache_clear()
    monkeypatch.setattr(srv, "_db", Database(":memory:"))
    monkeypatch.setattr("asyncio.sleep", _no_sleep)
    yield
    get_settings.cache_clear()


async def _no_sleep(*_a, **_k):
    return None


@pytest.fixture
async def client():
    async with Client(srv.mcp, raise_exceptions=True) as c:
        yield c


@pytest.mark.anyio
async def test_lists_tool_with_schemas(client):
    tools = (await client.list_tools()).tools
    t = {x.name: x for x in tools}["search_market_information"]
    props = t.input_schema["properties"]
    assert props["query"]["minLength"] == 3 and props["num_results"]["maximum"] == 10
    assert t.output_schema is not None and "results" in t.output_schema["properties"]
    print("OUTPUT SCHEMA KEYS:", list(t.output_schema["properties"]))


@pytest.mark.anyio
@respx.mock
async def test_success_and_cache(client):
    route = respx.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json=SAMPLE))
    r1 = await client.call_tool("search_market_information", {"query": "saas market size", "num_results": 5})
    assert r1.is_error is False
    sc = r1.structured_content
    assert [x["domain"] for x in sc["results"]] == ["gartner.com", "someblog.io", "data.gov.in"]
    assert [x["quality_tier"] for x in sc["results"]] == ["top_tier", "secondary", "top_tier"]
    assert sc["results"][0]["published_date"] == "Mar 3, 2026" and sc["cached"] is False
    r2 = await client.call_tool("search_market_information", {"query": "SaaS market size", "num_results": 5})
    assert r2.structured_content["cached"] is True and route.call_count == 1
    assert srv.get_db().usage_summary()["calls"] == 2


@pytest.mark.anyio
@respx.mock
async def test_retry_then_success(client):
    route = respx.get(SERPAPI_URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json=SAMPLE)])
    r = await client.call_tool("search_market_information", {"query": "retry test query"})
    assert r.is_error is False and route.call_count == 2


@pytest.mark.anyio
@respx.mock
async def test_retries_exhausted_error_has_no_key(client):
    respx.get(SERPAPI_URL).mock(return_value=httpx.Response(429))
    r = await client.call_tool("search_market_information", {"query": "always limited"})
    assert r.is_error is True
    text = r.content[0].text
    assert "429" in text and "test-key-123" not in text


@pytest.mark.anyio
@respx.mock
async def test_client_error_not_retried_and_key_redacted(client):
    route = respx.get(SERPAPI_URL).mock(return_value=httpx.Response(401, json={"error": "Invalid API key. api_key=test-key-123"}))
    r = await client.call_tool("search_market_information", {"query": "bad key query"})
    assert r.is_error is True and route.call_count == 1
    assert "test-key-123" not in r.content[0].text


@pytest.mark.anyio
async def test_missing_key(client, monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "")
    get_settings.cache_clear()
    r = await client.call_tool("search_market_information", {"query": "no key configured"})
    assert r.is_error is True and "SERPAPI_API_KEY" in r.content[0].text


@pytest.mark.anyio
async def test_input_validation(client):
    r = await client.call_tool("search_market_information", {"query": "ab"})
    assert r.is_error is True
    r = await client.call_tool("search_market_information", {"query": "valid query", "num_results": 50})
    assert r.is_error is True


@pytest.mark.anyio
@respx.mock
async def test_search_cap_blocks_live_searches_but_not_cache(client, monkeypatch):
    monkeypatch.setenv("SEARCH_CAP", "2")
    get_settings.cache_clear()
    route = respx.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json=SAMPLE))
    for q in ("cap query one", "cap query two"):
        r = await client.call_tool("search_market_information", {"query": q})
        assert r.is_error is False
    assert route.call_count == 2
    # third distinct query: refused BEFORE any SerpAPI call
    try:
        res = await client.call_tool("search_market_information", {"query": "cap query three"})
        assert res.is_error is True
        assert "Search cap reached" in str(res.content)
    except Exception as exc:  # noqa: BLE001  (the client may raise on a tool error)
        assert "Search cap reached" in str(exc)
    assert route.call_count == 2
    # an already cached query still works
    r = await client.call_tool("search_market_information", {"query": "cap query one"})
    assert r.structured_content["cached"] is True and route.call_count == 2


def test_live_searches_since_counts_only_successful_live_calls():
    db = Database(":memory:")
    db.log_usage(tool="t", provider="serpapi", ok=True, latency_ms=1)
    db.log_usage(tool="t", provider="serpapi", ok=False, latency_ms=0)   # failed: not billed
    db.log_usage(tool="t", provider="cache", ok=True, latency_ms=0)      # cache: not billed
    assert db.live_searches_since(24) == 1


@pytest.mark.anyio
@respx.mock
async def test_search_cap_also_covers_the_research_tools(client, monkeypatch):
    monkeypatch.setenv("SEARCH_CAP", "1")
    get_settings.cache_clear()
    route = respx.get(SERPAPI_URL).mock(return_value=httpx.Response(200, json=SAMPLE))
    r = await client.call_tool("collect_pricing_information", {"product_name": "Acme Billing"})
    assert r.is_error is False and route.call_count == 1
    try:
        res = await client.call_tool("get_competitor_information", {"competitor_name": "Acme Billing"})
        assert res.is_error is True
    except Exception as exc:  # noqa: BLE001
        assert "Search cap reached" in str(exc)
    assert route.call_count == 1
