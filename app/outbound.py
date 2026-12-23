"""Where this app's own requests are allowed to go.

The app fetches addresses that visitors type in. Left alone, that lets anyone
ask the server to fetch things only the server can reach: its own loopback
ports, the other containers on its network, a cloud metadata address. This
module is the one place that says no.

Two layers, because the first alone is not enough:

  check_url()   Asked before a crawl starts, so a bad address is refused on the
                form instead of failing somewhere inside the crawl.

  the proxy     A small forward proxy on 127.0.0.1 that every outgoing fetch
                made on a visitor's behalf goes through: the crawl's browser,
                the sign-in browser, the screenshots, the httpx probes. It
                resolves the host itself, refuses anything that is not on the
                public internet, and then connects to the very address it
                checked. That covers what a check on the form cannot see: a
                public page that redirects to a private address, a link or a
                script inside a page, and a name that answers "public" when it
                is checked and "private" when it is fetched.

The rules are deliberately few. An address is allowed when its port is 80 or
443 (plus OUTBOUND_EXTRA_PORTS) and every address its name resolves to is a
global one. Nothing is decided from how the name is written, since
"0xa9.0xfe.0xa9.0xfe", "localhost." and a bare container name all end up as an
address, and the address is what gets judged.

Self-hosting on a private network, or developing against localhost: set
OUTBOUND_ALLOW_PRIVATE=1 and both rules are switched off (the proxy still
runs, so the code path is the same).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import socket
import threading
import time
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)


def _ports_from_env() -> frozenset[int]:
    ports = {80, 443}
    for piece in os.environ.get("OUTBOUND_EXTRA_PORTS", "").split(","):
        piece = piece.strip()
        if piece.isdigit() and 0 < int(piece) < 65536:
            ports.add(int(piece))
    return frozenset(ports)


ALLOWED_PORTS = _ports_from_env()
ALLOW_PRIVATE = os.environ.get("OUTBOUND_ALLOW_PRIVATE", "").strip().lower() in ("1", "true", "yes", "on")

CONNECT_TIMEOUT = 8.0
HEAD_TIMEOUT = 15.0
MAX_HEAD_BYTES = 64 * 1024
_RESOLVE_TTL = 30.0

# An IPv4 address carried inside an IPv6 one is judged as the IPv4 address it
# is: NAT64's well-known prefix here, and 6to4, Teredo and IPv4-mapped below.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class Blocked(Exception):
    """An address this app will not fetch. `reason` is for the log, never for
    the visitor: they are only told the address isn't one we can count."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def is_public_ip(address: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for an address on the public internet. Loopback, private ranges,
    link-local (which is where cloud metadata lives), carrier-grade NAT,
    multicast, reserved and unspecified addresses are all not public."""
    try:
        ip = ipaddress.ip_address(address) if isinstance(address, str) else address
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is None and ip.teredo is not None:
            inner = ip.teredo[1]
        if inner is None and ip in _NAT64:
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return is_public_ip(inner)
    return bool(ip.is_global) and not ip.is_multicast


def _system_resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    seen: list[str] = []
    for info in infos:
        address = info[4][0].split("%", 1)[0]
        if address not in seen:
            seen.append(address)
    return seen


# Swapped out by the tests; everything else goes through _resolve().
_resolver = _system_resolve
_cache: dict[tuple[str, int], tuple[float, list[str]]] = {}
_cache_lock = threading.Lock()


def _resolve(host: str, port: int) -> list[str]:
    key = (host, port)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and now - hit[0] < _RESOLVE_TTL:
            return hit[1]
    addresses = _resolver(host, port)
    with _cache_lock:
        if len(_cache) > 2048:
            _cache.clear()
        _cache[key] = (now, addresses)
    return addresses


def allowed_addresses(host: str, port: int) -> list[str]:
    """The addresses a connection to host:port may use, or Blocked. All of a
    name's addresses have to be public: a name with one public and one private
    record is refused whole, since which one gets used isn't ours to choose."""
    host = (host or "").strip().strip("[]")
    if not host:
        raise Blocked("no host")
    if not ALLOW_PRIVATE and port not in ALLOWED_PORTS:
        raise Blocked(f"port {port}")
    try:
        addresses = _resolve(host, port)
    except (OSError, UnicodeError) as exc:
        raise Blocked(f"does not resolve ({type(exc).__name__})") from exc
    if not addresses:
        raise Blocked("does not resolve")
    if not ALLOW_PRIVATE:
        for address in addresses:
            if not is_public_ip(address):
                raise Blocked("not a public address")
    return addresses


def _split(url: str) -> tuple[str, int]:
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname or ""
        port = parts.port
    except ValueError as exc:
        raise Blocked("malformed") from exc
    if parts.scheme not in ("http", "https"):
        raise Blocked("scheme")
    if not host:
        raise Blocked("no host")
    return host, port or (443 if parts.scheme == "https" else 80)


def check_url_sync(url: str) -> None:
    host, port = _split(url)
    allowed_addresses(host, port)


async def check_url(url: str) -> None:
    """Raises Blocked when `url` is not somewhere this app will fetch. The
    name lookup runs off the event loop."""
    await asyncio.get_running_loop().run_in_executor(None, check_url_sync, url)


async def url_allowed(url: str) -> bool:
    try:
        await check_url(url)
    except Blocked as exc:
        logger.warning("Outbound refused before start: %s", exc.reason)
        return False
    return True


# ---------------------------------------------------------------------------
# The proxy
# ---------------------------------------------------------------------------


async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except (ConnectionError, OSError, RuntimeError):
            pass


async def _close(writer: asyncio.StreamWriter | None) -> None:
    if writer is None:
        return
    try:
        writer.close()
        await writer.wait_closed()
    except (ConnectionError, OSError, asyncio.CancelledError, RuntimeError):
        pass


async def _open_checked(host: str, port: int):
    """Connects to one of the addresses that passed, by address: the name is
    never handed to anything that would look it up a second time."""
    loop = asyncio.get_running_loop()
    addresses = await loop.run_in_executor(None, allowed_addresses, host, port)
    last: Exception | None = None
    # IPv4 first: a browser races the two families and takes whichever answers,
    # and this doesn't, so a name with a dead IPv6 record must not cost a
    # timeout on every connection.
    for address in sorted(addresses, key=lambda a: ":" in a)[:4]:
        try:
            return await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError) as exc:
            last = exc
    raise ConnectionError(str(last) if last else "no address answered")


def _parse_head(head: bytes) -> tuple[str, str, str, list[bytes]]:
    lines = head.split(b"\r\n")
    method, target, version = lines[0].decode("latin-1").split(" ", 2)
    return method.upper(), target, version, lines[1:]


async def _serve(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
    upstream_writer: asyncio.StreamWriter | None = None
    try:
        try:
            head = await asyncio.wait_for(client_reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
            return
        try:
            method, target, version, header_lines = _parse_head(head[:-4])
        except ValueError:
            return

        if method == "CONNECT":
            host, _, port_text = target.rpartition(":")
            if not port_text.isdigit():
                return
            port = int(port_text)
        else:
            # A browser asks a proxy for plain http with the whole address on
            # the request line.
            try:
                parts = urlsplit(target)
                host, port = parts.hostname or "", parts.port or 80
            except ValueError:
                return
            if parts.scheme != "http" or not host:
                return

        try:
            upstream_reader, upstream_writer = await _open_checked(host, port)
        except Blocked as exc:
            logger.warning("Outbound refused: %s:%s (%s)", host, port, exc.reason)
            if method == "CONNECT":
                client_writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await client_writer.drain()
            # Plain http gets no answer at all, so the browser reports a failed
            # load. A 403 page would be read as the site's own page and counted.
            return
        except (ConnectionError, OSError):
            if method == "CONNECT":
                client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await client_writer.drain()
            return

        if method == "CONNECT":
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()
        else:
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            kept = [
                line for line in header_lines
                if line and not line.lower().startswith((b"proxy-", b"connection:", b"keep-alive:"))
            ]
            # One request per connection: the next one may be for another host,
            # and it has to be checked too.
            request = [f"{method} {path} {version}".encode("latin-1"), *kept, b"Connection: close", b"", b""]
            upstream_writer.write(b"\r\n".join(request))
            await upstream_writer.drain()

        await asyncio.gather(
            _pump(client_reader, upstream_writer),
            _pump(upstream_reader, client_writer),
        )
    except (ConnectionError, OSError, asyncio.CancelledError):
        pass
    finally:
        await _close(upstream_writer)
        await _close(client_writer)


class _Proxy:
    """Runs on its own thread and loop, so a busy crawl's traffic never waits
    on the web app's event loop, and the web app never waits on it."""

    def __init__(self) -> None:
        self.port: int | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.AbstractServer | None = None
        self._thread = threading.Thread(target=self._run, name="outbound-proxy", daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(10)
        if self._error is not None or self.port is None:
            raise RuntimeError("The outbound proxy did not start") from self._error

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            self._server = loop.run_until_complete(
                asyncio.start_server(_serve, "127.0.0.1", 0, limit=MAX_HEAD_BYTES)
            )
            self.port = self._server.sockets[0].getsockname()[1]
        except BaseException as exc:  # noqa: BLE001 - reported to start()
            self._error = exc
            self._ready.set()
            return
        self._ready.set()
        try:
            loop.run_forever()
            # stop(): whatever was still being relayed is cancelled and waited
            # for, so nothing is left half-open when the loop goes.
            open_connections = asyncio.all_tasks(loop)
            for task in open_connections:
                task.cancel()
            if open_connections:
                loop.run_until_complete(asyncio.gather(*open_connections, return_exceptions=True))
        finally:
            loop.close()

    def stop(self) -> None:
        loop, server = self._loop, self._server
        if loop is None or loop.is_closed():
            return

        def _shutdown() -> None:
            if server is not None:
                server.close()
            loop.stop()

        loop.call_soon_threadsafe(_shutdown)
        self._thread.join(5)


_proxy: _Proxy | None = None
_proxy_lock = threading.Lock()


def proxy_url() -> str:
    """The proxy's address, starting it on first use."""
    global _proxy
    with _proxy_lock:
        if _proxy is None or not _proxy._thread.is_alive():
            proxy = _Proxy()
            proxy.start()
            _proxy = proxy
            logger.info("Outbound proxy listening on 127.0.0.1:%s", proxy.port)
        return f"http://127.0.0.1:{_proxy.port}"


def stop_proxy() -> None:
    global _proxy
    with _proxy_lock:
        if _proxy is not None:
            _proxy.stop()
            _proxy = None


def chromium_args() -> list[str]:
    """Command-line switches that send everything a Chromium does through the
    proxy. `<-loopback>` matters: without it Chromium talks to localhost and to
    link-local addresses directly, which are exactly the ones to stop."""
    return [
        f"--proxy-server={proxy_url()}",
        "--proxy-bypass-list=<-loopback>",
        # The two ways a page can send packets that skip an http proxy.
        "--disable-quic",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    ]

