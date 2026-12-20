import pytest

from gtm_mcp import security
from gtm_mcp.security import UrlBlocked, assert_public_url

FAKE_DNS = {
    "example.com": ["93.184.216.34"],
    "internal.corp.example": ["10.1.2.3"],
    "rebind.example": ["93.184.216.34", "127.0.0.1"],  # one bad address is enough to block
    "2130706433": ["127.0.0.1"],                        # numeric spelling of 127.0.0.1
    "cgnat.example": ["100.64.0.1"],
    "v6public.example": ["2606:2800:220:1:248:1893:25c8:1946"],
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    async def fake_resolve(host):
        if host not in FAKE_DNS:
            raise UrlBlocked(f"cannot resolve host {host!r}")
        return FAKE_DNS[host]
    monkeypatch.setattr(security, "resolve", fake_resolve)


@pytest.mark.anyio
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://127.0.0.1:8001/mcp", "http://localhost/", "http://LOCALHOST./",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
    "http://10.0.0.5/", "http://192.168.1.1/", "http://172.16.0.1/", "http://0.0.0.0/",
    "http://100.64.0.1/", "http://224.0.0.1/", "http://2130706433/",
    "http://internal.corp.example/", "http://rebind.example/", "http://cgnat.example/",
    "http://printer.local/", "http://metadata.internal/",
    "ftp://example.com/file", "file:///etc/passwd", "gopher://example.com/",
    "http://user:secret@example.com/", "http://example.com:8080/", "http://example.com:22/",
    "http:///nohost", "http://unknown-host.example/",
])
async def test_blocked(url):
    with pytest.raises(UrlBlocked):
        await assert_public_url(url)


@pytest.mark.anyio
@pytest.mark.parametrize("url", [
    "https://example.com/", "http://example.com/path?q=1", "https://example.com:443/x",
    "http://example.com:80/", "https://v6public.example/", "http://93.184.216.34/",
])
async def test_allowed(url):
    await assert_public_url(url)
