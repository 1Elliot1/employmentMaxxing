"""Reference implementation: SSRF-guarded fetching for user-influenced URLs.

Adapt into src/employmentmaxxing/ingest/http.py (or a sibling module). Covers AT-SEC-04.
The validation part is stdlib-only and synchronous, so it's easy to unit-test with a mocked resolver.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from urllib.parse import urljoin, urlsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_ALLOWED_PORTS = frozenset({80, 443})
MAX_REDIRECTS = 5
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT_S = 10.0

Resolver = Callable[[str, int], Iterable[str]]


class BlockedURL(ValueError):
    """Raised when a URL (or a redirect target) is not safe to fetch."""


def default_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_url(
    url: str,
    *,
    resolver: Resolver = default_resolver,
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
) -> str:
    """Validate a URL for outbound fetching. Returns the URL, or raises BlockedURL."""
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise BlockedURL(f"scheme not allowed: {parts.scheme or '(none)'}")
    if parts.username or parts.password:
        raise BlockedURL("credentials in URL are not allowed")
    host = parts.hostname
    if not host:
        raise BlockedURL("missing host")
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError as exc:  # e.g. port out of range
        raise BlockedURL(f"invalid port: {exc}") from exc
    if port not in allowed_ports:
        raise BlockedURL(f"port not allowed: {port}")

    try:  # IP literal?
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not _is_public(literal):
            raise BlockedURL(f"non-public address: {literal}")
        return url

    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".localhost"):
        raise BlockedURL("localhost is not allowed")
    try:
        addresses = list(resolver(host, port))
    except OSError as exc:
        raise BlockedURL(f"DNS resolution failed for {host}") from exc
    if not addresses:
        raise BlockedURL(f"no addresses for {host}")
    for addr in addresses:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])  # strip IPv6 zone id
        if not _is_public(ip):
            raise BlockedURL(f"{host} resolves to non-public address {ip}")
    return url


async def safe_fetch(
    client,
    url: str,
    *,
    resolver: Resolver = default_resolver,
    max_bytes: int = MAX_BYTES,
    max_redirects: int = MAX_REDIRECTS,
):
    """Fetch with validation on every hop. `client` is an httpx.AsyncClient created with
    follow_redirects=False and timeout=TIMEOUT_S. Returns (final_url, status, headers, body_bytes)."""
    current = url
    for _hop in range(max_redirects + 1):
        check_url(current, resolver=resolver)
        async with client.stream("GET", current) as resp:
            if resp.is_redirect:
                location = resp.headers.get("location")
                if not location:
                    raise BlockedURL("redirect without Location")
                current = urljoin(current, location)
                continue
            chunks, total = [], 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise BlockedURL(f"response larger than {max_bytes} bytes")
                chunks.append(chunk)
            return current, resp.status_code, dict(resp.headers), b"".join(chunks)
    raise BlockedURL(f"more than {max_redirects} redirects")
