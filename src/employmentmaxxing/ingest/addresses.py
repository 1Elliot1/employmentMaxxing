"""Which internet addresses the app may connect to (NFR-SEC-5): public ones only.

`PublicOnlyBackend` looks a name up once, checks every answer and connects to one of the addresses it
has just checked. A site therefore can't answer the check with a public address and the connection
with one on the user's own network ("DNS rebinding", D-119). Every request the app makes goes through it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Callable, Iterable

import httpcore

from employmentmaxxing.errors import BlockedURL

Resolver = Callable[[str, int], Iterable[str]]
MAX_ADDRESSES = 4  # tried one after the other


def default_resolver(host: str, port: int) -> list[str]:
    """Every address `host` resolves to."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Whether an address is on the public internet, not this computer or its network."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def require_public(host: str, addresses: Iterable[str]) -> list[str]:
    """The addresses of `host`, IPv4 first. Raises BlockedURL if any of them isn't public."""
    ips = [ipaddress.ip_address(address.split("%", 1)[0]) for address in addresses]
    if not all(is_public(ip) for ip in ips):
        raise BlockedURL(f"{host} points at a private or local address")
    return [str(ip) for ip in sorted(ips, key=lambda ip: ip.version)]


class PublicOnlyBackend(httpcore.AsyncNetworkBackend):
    """Opens connections for the HTTP client, to addresses that were checked a moment before."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend, resolver: Resolver = default_resolver) -> None:
        self.inner = inner
        self.resolver = resolver

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        """Look `host` up, check it, and connect to the first of its addresses that answers."""
        try:
            async with asyncio.timeout(timeout):
                found = await asyncio.to_thread(self.resolver, host, port)
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout(f"looking up {host} took too long") from exc
        except (OSError, UnicodeError) as exc:
            raise httpcore.ConnectError(f"couldn't look up {host}") from exc
        addresses = require_public(host, found)[:MAX_ADDRESSES]
        failure: Exception = httpcore.ConnectError(f"{host} has no addresses")
        for address in addresses:
            share = None if timeout is None else timeout / len(addresses)
            try:
                return await self.inner.connect_tcp(address, port, share, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        """Never: nothing the app fetches is on this computer."""
        raise BlockedURL("local addresses aren't allowed")

    async def sleep(self, seconds: float) -> None:
        """Wait between two tries of the HTTP library's own."""
        await self.inner.sleep(seconds)
