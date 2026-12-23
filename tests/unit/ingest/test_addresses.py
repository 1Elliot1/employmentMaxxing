"""Connections only ever go to public addresses, checked at the moment of connecting (AT-SEC-04, D-119)."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

import httpcore
import httpx
import pytest

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.errors import BlockedURL, SourceError
from employmentmaxxing.ingest import http as http_module
from employmentmaxxing.ingest.addresses import PublicOnlyBackend
from employmentmaxxing.ingest.budget import Budget
from employmentmaxxing.ingest.http import HttpClient, is_own_address
from employmentmaxxing.ingest.ssrf import safe_fetch
from emx_testing import Router, make_http

PUBLIC, OTHER, SIX = "93.184.216.34", "93.184.216.35", "2606:2800:220:1:248:1893:25c8:1946"
CLOCK = FrozenClock(datetime(2026, 12, 9, 15, 0, tzinfo=UTC))
PAGE = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi"


class Inner(httpcore.AsyncMockBackend):
    """Records where connections go. `down` addresses don't answer."""

    def __init__(self, *down: str) -> None:
        super().__init__([PAGE])
        self.down, self.went_to = down, list[tuple[str, int, float | None]]()

    async def connect_tcp(self, host: str, port: int, timeout: Any = None, *rest: Any, **more: Any) -> Any:
        self.went_to.append((host, port, timeout))
        if host in self.down:
            raise httpcore.ConnectTimeout("no answer")
        return await super().connect_tcp(host, port, timeout)


def client(inner: Inner, *answers: Any) -> HttpClient:
    """The app's own client, with the network and the name lookups replaced."""
    http = HttpClient(user_agent="test", clock=CLOCK)
    backend = http._client._transport._pool._network_backend  # type: ignore[attr-defined]
    assert isinstance(backend, PublicOnlyBackend)  # every client the app makes has it
    left = list(answers)

    def resolve(host: str, port: int) -> list[str]:
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return list(answer)

    backend.inner, backend.resolver = inner, resolve
    return http


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_module, "getproxies", dict)


def get(http: HttpClient, url: str = "http://acme.example/") -> httpx.Response:
    return asyncio.run(http.send(http.build_request("GET", url)))


@pytest.mark.parametrize(
    "private", ["127.0.0.1", "192.168.1.1", "169.254.169.254", "::1", "::ffff:10.0.0.5", "fe80::1%4"]
)
def test_AT_SEC_04_a_name_that_changes_its_answer_gets_nowhere(private: str) -> None:
    """AT-SEC-04, DNS rebinding: public when the guard asks, private when the connection is made."""
    inner = Inner()
    http = client(inner, [private])
    with pytest.raises(BlockedURL, match=r"acme\.example points at a private or local address"):
        asyncio.run(safe_fetch(http, "http://acme.example/", resolver=lambda host, port: [PUBLIC]))
    assert inner.went_to == []
    with pytest.raises(BlockedURL):  # one private address among public ones is enough
        get(client(inner, [PUBLIC, private]))
    assert inner.went_to == []


def test_the_connection_goes_to_the_address_that_was_checked() -> None:
    inner = Inner()
    assert get(client(inner, [SIX, PUBLIC])).text == "hi"
    assert inner.went_to == [(PUBLIC, 80, 15.0)]  # IPv4 first; the wait is shared among them


def test_the_next_address_is_tried() -> None:
    inner = Inner(PUBLIC)
    assert get(client(inner, [PUBLIC, OTHER])).text == "hi"
    assert [went[0] for went in inner.went_to] == [PUBLIC, OTHER]
    inner = Inner(PUBLIC, OTHER)
    with pytest.raises(httpx.ConnectTimeout):
        get(client(inner, [PUBLIC, OTHER]))


@pytest.mark.parametrize("answer", [OSError("no such host"), UnicodeError("bad name"), []])
def test_a_name_without_an_address(answer: Any) -> None:
    with pytest.raises(httpx.ConnectError):
        get(client(Inner(), answer))


def test_a_slow_lookup_has_a_limit() -> None:
    backend = PublicOnlyBackend(Inner(), lambda host, port: [time.sleep(0.4), PUBLIC][1:])  # type: ignore[list-item]
    with pytest.raises(httpcore.ConnectTimeout, match="took too long"):
        asyncio.run(backend.connect_tcp("acme.example", 443, timeout=0.05))
    with pytest.raises(BlockedURL):
        asyncio.run(backend.connect_unix_socket("/run/docker.sock"))


def test_behind_a_proxy_the_proxy_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_module, "getproxies", lambda: {"https": "http://proxy.example:3128"})
    http = HttpClient(user_agent="test", clock=CLOCK)
    assert not isinstance(http._client._transport._pool._network_backend, PublicOnlyBackend)  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("url", "own"),
    [
        ("https://acme.wd5.myworkdayjobs.com/x", True),
        ("https://ACME.wd5.MyWorkdayJobs.com:443/x", True),
        ("https://api.lever.co/x", True),
        ("http://api.lever.co/x", False),
        ("https://api.lever.co:9999/x", False),
        ("https://x.api.lever.co/x", False),
        ("https://127.0.0.1/x", False),
        ("https://myworkdayjobs.com/x", False),
        ("https://evilmyworkdayjobs.com/x", False),
        ("https://acme.myworkdayjobs.com.evil.example/x", False),
    ],
)
def test_P090_a_sources_own_addresses(url: str, own: bool) -> None:
    assert is_own_address(httpx.URL(url), ("*.myworkdayjobs.com", "api.lever.co")) is own


def test_P090_a_source_asks_nobody_else() -> None:
    router = Router()
    http = make_http(router, CLOCK).for_source("oracle", REGISTRY["oracle"].policy, Budget("test"))
    with pytest.raises(SourceError, match=r"oracle: 127\.0\.0\.1 isn't an address of Oracle"):
        asyncio.run(http.get_json("https://127.0.0.1:9999/hcmRestApi"))
    assert router.requests == [] and http.calls == 0


def test_a_private_address_ends_a_source_without_a_retry() -> None:
    http = client(Inner(), ["10.0.0.5"])
    source = http.for_source("lever", REGISTRY["lever"].policy, Budget("test"))
    with pytest.raises(SourceError, match=r"lever: api\.lever\.co points at a private or local address"):
        asyncio.run(source.get_json("https://api.lever.co/v0/postings/acme"))
