"""What the app refuses to fetch (app/outbound.py).

A visitor types the address, so the address is hostile input: each test here
is one way of asking the server to fetch something only the server can reach.

Run with:  .venv/bin/python -m pytest tests/test_outbound.py -q
"""

from __future__ import annotations

import asyncio
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import outbound  # noqa: E402

PUBLIC = "93.184.216.34"


@pytest.fixture
def strict(monkeypatch):
    """The production rules, which conftest.py switches off for every other test."""
    monkeypatch.setattr(outbound, "ALLOW_PRIVATE", False)
    monkeypatch.setattr(outbound, "ALLOWED_PORTS", frozenset({80, 443}))


def _names(monkeypatch, table: dict[str, list[str]]):
    """Answers lookups from `table`; anything else resolves the way the system
    does it, which for an address written as numbers needs no network."""
    calls: list[str] = []

    def resolve(host: str, port: int) -> list[str]:
        calls.append(host)
        if host in table:
            answer = table[host]
            return answer.pop(0) if answer and isinstance(answer[0], list) else answer
        return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM,
                                                          flags=socket.AI_NUMERICHOST)]

    monkeypatch.setattr(outbound, "_resolver", resolve)
    return calls


@pytest.mark.parametrize("address", [
    "127.0.0.1", "127.8.8.8", "10.0.1.5", "172.17.0.1", "192.168.1.1", "169.254.169.254", "169.254.170.2",
    "100.64.0.1", "100.100.100.200", "0.0.0.0", "224.0.0.1", "255.255.255.255",
    "::1", "::", "fe80::1", "fd00::1", "ff02::1",
    "::ffff:127.0.0.1", "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe", "2002:7f00:1::", "not-an-address",
])
def test_addresses_that_are_not_public(address):
    assert outbound.is_public_ip(address) is False


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.216.34", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_addresses_that_are_public(address):
    assert outbound.is_public_ip(address) is True


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/",
    "http://127.0.0.1:8000/",                 # the app's own port
    "http://[::1]/",
    "http://169.254.169.254/latest/meta-data",
    "http://[::ffff:169.254.169.254]/latest",  # the same address, wrapped in IPv6
    "http://0xa9.0xfe.0xa9.0xfe/",            # the same address, written in hex
    "http://2130706433/",                     # 127.0.0.1 as one number
    "http://017700000001/",                   # and in octal
    "http://10.0.1.5:8080/api/v1/servers",
    "ftp://example.com/",
    "file:///etc/passwd",
    "gopher://example.com/",
    "http:///nohost",
])
def test_written_addresses_are_refused(strict, monkeypatch, url):
    _names(monkeypatch, {})
    with pytest.raises(outbound.Blocked):
        outbound.check_url_sync(url)


@pytest.mark.parametrize("host", ["coolify", "coolify.", "redis.", "localhost", "localhost.", "db.internal",
                                  "printer.local"])
def test_a_name_is_judged_by_where_it_points(strict, monkeypatch, host):
    """A container name, with or without the trailing dot that slips past a
    "has it got a dot in it" check, is refused because of what it resolves to."""
    _names(monkeypatch, {host: ["10.0.1.5"]})
    with pytest.raises(outbound.Blocked) as refused:
        outbound.check_url_sync(f"http://{host}/")
    assert refused.value.reason == "not a public address"


def test_a_public_name_is_allowed(strict, monkeypatch):
    _names(monkeypatch, {"example.com": [PUBLIC, "2606:2800:21f:cb07:6820:80da:af6b:8b2c"]})
    outbound.check_url_sync("https://example.com/pricing")
    outbound.check_url_sync("http://example.com")


def test_one_private_record_refuses_the_whole_name(strict, monkeypatch):
    _names(monkeypatch, {"two-faced.example": [PUBLIC, "127.0.0.1"]})
    with pytest.raises(outbound.Blocked):
        outbound.check_url_sync("https://two-faced.example/")


def test_a_name_that_does_not_resolve_is_refused(strict, monkeypatch):
    def nothing(host, port):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(outbound, "_resolver", nothing)
    with pytest.raises(outbound.Blocked):
        outbound.check_url_sync("https://nowhere.example/")


@pytest.mark.parametrize("port", [22, 2375, 3000, 5432, 6001, 6379, 8000, 8080, 9200])
def test_only_the_web_ports(strict, monkeypatch, port):
    """A public address on any other port is refused too: the server's own
    public address is public, and what listens on its other ports isn't a website."""
    _names(monkeypatch, {"example.com": [PUBLIC]})
    with pytest.raises(outbound.Blocked) as refused:
        outbound.check_url_sync(f"http://example.com:{port}/")
    assert refused.value.reason == f"port {port}"


def test_the_switch_for_private_networks(monkeypatch):
    monkeypatch.setattr(outbound, "ALLOW_PRIVATE", True)
    _names(monkeypatch, {})
    outbound.check_url_sync("http://127.0.0.1:8000/")


# ---------------------------------------------------------------------------
# The proxy, with a real site behind it
# ---------------------------------------------------------------------------


class _Site(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):  # noqa: N802
        type(self).hits.append(self.path)
        if self.path.startswith("/go?to="):
            self.send_response(302)
            self.send_header("Location", self.path.split("=", 1)[1])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"<html><body>" + b"secret " * 20 + b"</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    _Site.hits = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def proxy():
    outbound.stop_proxy()
    yield outbound.proxy_url()
    outbound.stop_proxy()


def _get(proxy_url: str, url: str, **kwargs) -> httpx.Response:
    async def go():
        async with httpx.AsyncClient(proxy=proxy_url, timeout=10, **kwargs) as client:
            return await client.get(url)

    return asyncio.run(go())


def _pretend_public(monkeypatch, port: int, names: dict[str, list]):
    """The test site lives on 127.0.0.1, so for these tests that one address
    counts as public; every other rule stays as it is in production."""
    real = outbound.is_public_ip
    monkeypatch.setattr(outbound, "is_public_ip", lambda a: str(a) == "127.0.0.1" or real(a))
    monkeypatch.setattr(outbound, "ALLOWED_PORTS", frozenset({80, 443, port}))
    return _names(monkeypatch, names)


def test_the_proxy_fetches_a_public_site(strict, monkeypatch, site, proxy):
    _pretend_public(monkeypatch, site, {"public.example": ["127.0.0.1"]})
    response = _get(proxy, f"http://public.example:{site}/page?x=1")
    assert response.status_code == 200 and "secret" in response.text
    assert _Site.hits == ["/page?x=1"]


def test_the_proxy_refuses_a_private_address(strict, monkeypatch, site, proxy):
    _names(monkeypatch, {})
    with pytest.raises(httpx.HTTPError):
        _get(proxy, f"http://127.0.0.1:{site}/")
    with pytest.raises(httpx.HTTPError):
        _get(proxy, "https://127.0.0.1/")       # a CONNECT, the way https asks
    with pytest.raises(httpx.HTTPError):
        _get(proxy, "http://169.254.169.254/latest/meta-data")
    assert _Site.hits == []


def test_a_redirect_to_a_private_address_is_refused(strict, monkeypatch, site, proxy):
    """The page that was asked for is public and allowed; where it sends the
    browser next is not, and that second request never leaves."""
    _pretend_public(monkeypatch, site, {"public.example": ["127.0.0.1"], "inside.example": ["10.0.1.5"]})
    with pytest.raises(httpx.HTTPError):
        _get(proxy, f"http://public.example:{site}/go?to=http://inside.example:{site}/admin", follow_redirects=True)
    assert _Site.hits == [f"/go?to=http://inside.example:{site}/admin"]


def test_a_name_that_changes_its_answer(strict, monkeypatch, site, proxy):
    """Public when it is checked, private the next time it is asked: the proxy
    connects to the address it checked, and checks again for the next request."""
    monkeypatch.setattr(outbound, "_RESOLVE_TTL", 0.0)
    calls = _pretend_public(monkeypatch, site, {"turncoat.example": [["127.0.0.1"], ["10.0.1.5"], ["10.0.1.5"]]})
    assert _get(proxy, f"http://turncoat.example:{site}/first").status_code == 200
    with pytest.raises(httpx.HTTPError):
        _get(proxy, f"http://turncoat.example:{site}/second")
    assert _Site.hits == ["/first"]
    assert calls.count("turncoat.example") == 2


def test_the_proxy_takes_one_request_per_connection(strict, monkeypatch, site, proxy):
    """A second request sent down an open connection could be for another
    host. It is not forwarded; the client has to open a new connection, which
    gets its own check."""
    _pretend_public(monkeypatch, site, {"public.example": ["127.0.0.1"]})
    host, port = proxy.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as conn:
        conn.sendall(f"GET http://public.example:{site}/one HTTP/1.1\r\nHost: public.example:{site}\r\n\r\n".encode())
        answer = b""
        while chunk := conn.recv(65536):
            answer += chunk
    assert answer.startswith(b"HTTP/1.0 200") or answer.startswith(b"HTTP/1.1 200")
    assert _Site.hits == ["/one"]


def test_a_browser_goes_through_the_proxy(strict, monkeypatch, site, proxy):
    """Chromium with the app's switches cannot reach 127.0.0.1, which without
    `<-loopback>` it would reach directly, around the proxy."""
    playwright = pytest.importorskip("playwright.async_api")
    _names(monkeypatch, {})

    async def go() -> str | None:
        async with playwright.async_playwright() as p:
            try:
                browser = await p.chromium.launch(args=["--no-sandbox", *outbound.chromium_args()])
            except Exception:  # noqa: BLE001 - no browser on this machine
                return None
            try:
                page = await browser.new_page()
                try:
                    await page.goto(f"http://127.0.0.1:{site}/", timeout=10_000)
                except Exception as exc:  # noqa: BLE001
                    return f"failed: {exc}"
                return "loaded: " + (await page.content())[:80]
            finally:
                await browser.close()

    outcome = asyncio.run(go())
    if outcome is None:
        pytest.skip("Chromium isn't installed")
    assert outcome.startswith("failed"), outcome
    assert _Site.hits == []


# ---------------------------------------------------------------------------
# On the form
# ---------------------------------------------------------------------------

from test_app_flows import HTTPS, app_env, no_network  # noqa: E402,F401

_INSIDE = [
    "http://127.0.0.1:8000",
    "http://169.254.169.254/latest/meta-data",
    "http://0xa9.0xfe.0xa9.0xfe",
    "http://[::ffff:169.254.169.254]/",
    "http://coolify.:8080/api/v1/servers",
    "https://example.com:6001",
]


@pytest.mark.parametrize("url", _INSIDE)
def test_the_front_page_refuses_it_and_starts_nothing(strict, monkeypatch, app_env, no_network, url):
    _names(monkeypatch, {"coolify.": ["10.0.1.5"], "example.com": [PUBLIC]})
    app_env.current["user"] = None
    res = app_env.client.post(HTTPS + "/start", data={"url": url}, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"].startswith("/?error=url")
    assert not no_network, "no crawl was started"


@pytest.mark.parametrize("url", _INSIDE)
def test_the_signed_in_form_refuses_it_too(strict, monkeypatch, app_env, no_network, url):
    _names(monkeypatch, {"coolify.": ["10.0.1.5"], "example.com": [PUBLIC]})
    res = app_env.client.post(HTTPS + "/crawl", json={"url": url})
    assert res.status_code == 400 and res.json()["code"] == "enter_valid_url"
    assert not no_network


def test_a_public_site_still_starts(strict, monkeypatch, app_env, no_network):
    _names(monkeypatch, {"example.com": [PUBLIC]})
    res = app_env.client.post(HTTPS + "/crawl", json={"url": "https://example.com"})
    assert res.status_code == 200 and len(no_network) == 1
