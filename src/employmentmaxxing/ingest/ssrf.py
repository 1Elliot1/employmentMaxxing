"""SSRF-guarded fetching for user-supplied URLs (NFR-SEC-5): add-company, careers pages, liveness.

Rules: http/https only, ports 80/443, no credentials in URLs, every resolved address must be
public (IPv4-mapped IPv6 unwrapped), re-checked on every redirect hop (max 5), 10 s timeout for each
wait and 20 s in all, 5 MB response cap. Residual risk (documented in DECISIONS D-025): DNS can
change between the check and the connection; acceptable for a single-user local app.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from employmentmaxxing.errors import BlockedURL, LookupFailed, SourceError
from employmentmaxxing.ingest.http import HttpClient, SourceHttp

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_ALLOWED_PORTS = frozenset({80, 443})
MAX_REDIRECTS = 5
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT_S = 10.0  # for each wait: the connection, then each piece of the answer
TOTAL_S = 20.0  # for one page in all, redirects included (P-076)

Resolver = Callable[[str, int], Iterable[str]]


def default_resolver(host: str, port: int) -> list[str]:
    """Every address `host` resolves to."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_url(
    url: str, *, resolver: Resolver = default_resolver, allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS
) -> str:
    """Validate a URL for an outbound fetch. Returns it, or raises BlockedURL with a plain reason."""
    try:
        parts = urlsplit(url.strip())
    except ValueError as exc:
        raise BlockedURL("that doesn't look like a web address") from exc
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise BlockedURL(f"only http and https addresses are allowed (got {scheme or 'none'})")
    if parts.username or parts.password:
        raise BlockedURL("addresses with a user name or password aren't allowed")
    host = parts.hostname
    if not host:
        raise BlockedURL("the address has no host name")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise BlockedURL("the address has an invalid port") from exc
    if port not in allowed_ports:
        raise BlockedURL(f"port {port} isn't allowed")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not _is_public(literal):
            raise BlockedURL(f"{literal} is a private or local address")
        return url
    lowered = host.lower().rstrip(".")
    if lowered in {"localhost", "localhost.localdomain"} or lowered.endswith(
        (".localhost", ".local", ".internal")
    ):
        raise BlockedURL("local addresses aren't allowed")
    try:
        addresses = list(resolver(host, port))
    except (OSError, UnicodeError) as exc:  # UnicodeError: a name no address can have ("acme..com")
        raise LookupFailed(f"couldn't look up {host}") from exc
    if not addresses:
        raise LookupFailed(f"{host} has no addresses")
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if not _is_public(ip):
            raise BlockedURL(f"{host} points at a private or local address")
    return url


@dataclass(frozen=True)
class FetchedPage:
    """The final URL after redirects, status, headers and body."""

    url: str
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        """Body decoded as UTF-8 (lenient)."""
        return self.body.decode("utf-8", errors="replace")


async def safe_fetch(
    http: HttpClient,
    url: str,
    *,
    resolver: Resolver = default_resolver,
    max_bytes: int = MAX_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    total_s: float = TOTAL_S,
) -> FetchedPage:
    """GET a user-influenced URL, validating every hop. Raises BlockedURL or SourceError."""
    try:
        async with asyncio.timeout(total_s):
            return await _fetch(http, url, resolver, max_bytes, max_redirects)
    except TimeoutError as exc:
        raise SourceError("the site took too long to answer") from exc


async def _fetch(
    http: HttpClient, url: str, resolver: Resolver, max_bytes: int, max_redirects: int
) -> FetchedPage:
    current = url
    for _hop in range(max_redirects + 1):
        # Looking a name up blocks, so it runs on a thread: a slow lookup mustn't freeze the app (P-075).
        await asyncio.to_thread(check_url, current, resolver=resolver)
        try:
            async with http.stream("GET", current, timeout=TIMEOUT_S) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise BlockedURL("the site redirected without saying where")
                    current = _redirect_target(current, location)
                    continue
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise BlockedURL(f"the page is larger than {max_bytes // (1024 * 1024)} MB")
                    chunks.append(chunk)
                return FetchedPage(current, response.status_code, dict(response.headers), b"".join(chunks))
        except httpx.TimeoutException as exc:
            raise SourceError("the site took too long to answer") from exc
        except httpx.TransportError as exc:
            raise SourceError(f"couldn't connect ({type(exc).__name__})") from exc
        except httpx.DecodingError as exc:
            raise SourceError("the page's data is damaged") from exc
        except httpx.InvalidURL as exc:
            raise BlockedURL("that doesn't look like a web address") from exc
    raise BlockedURL(f"more than {max_redirects} redirects")


def _redirect_target(current: str, location: str) -> str:
    try:
        return urljoin(current, location)
    except ValueError as exc:
        raise BlockedURL("the site redirected to an address that isn't valid") from exc


async def polite_safe_fetch(http: SourceHttp, url: str, *, resolver: Resolver | None = None) -> FetchedPage:
    """`safe_fetch` for connectors: spends budget and respects the source's per-host limits."""
    http.budget.spend(1)
    host = urlsplit(url).hostname or ""
    limiter = http.client.limiter(host, http.policy.per_host_concurrency, http.policy.min_spacing_s)
    await limiter.acquire(http.client.sleep, http.client.monotonic)
    try:
        return await safe_fetch(http.client, url, resolver=resolver or default_resolver)
    finally:
        limiter.release()
        http.calls += 1
