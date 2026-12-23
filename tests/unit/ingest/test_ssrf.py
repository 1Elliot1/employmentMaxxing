"""SSRF guard for user-supplied URLs (AT-SEC-04, NFR-SEC-5)."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime

import httpx
import pytest

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.errors import BlockedURL, LookupFailed, SourceError
from employmentmaxxing.ingest.ssrf import TIMEOUT_S, TOTAL_S, FetchedPage, check_url, safe_fetch
from emx_testing import Router, make_http, status_response

PUBLIC = "93.184.216.34"


def resolver_for(mapping: dict[str, list[str]]):  # type: ignore[no-untyped-def]
    def resolve(host: str, port: int) -> Iterable[str]:
        if host not in mapping:
            raise OSError("no such host")
        return mapping[host]

    return resolve


PUBLIC_DNS = resolver_for({"public.example": [PUBLIC], "careers.example": [PUBLIC]})


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1",
        "http://localhost",
        "http://[::1]",
        "http://10.0.0.5",
        "http://172.16.0.1",
        "http://192.168.1.1",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0",
        "file:///etc/passwd",
        "gopher://public.example/",
        "http://[::ffff:127.0.0.1]/",
        "http://user:pass@public.example/",
        "http://public.example:8080/",
        "http://printer.local/",
        "http://224.0.0.1/",
        "https://",
        "http://public.example:99999/",
    ],
)
def test_AT_SEC_04_blocked_addresses(url: str) -> None:
    """AT-SEC-04: loopback, private, link-local, metadata, wildcard, odd schemes and ports are blocked."""
    with pytest.raises(BlockedURL):
        check_url(url, resolver=PUBLIC_DNS)


def test_AT_SEC_04_dns_name_resolving_to_private_ip_is_blocked() -> None:
    """AT-SEC-04: a public-looking name that resolves to a private address is blocked."""
    sneaky = resolver_for({"intranet.example": ["10.1.2.3"], "mixed.example": [PUBLIC, "192.168.0.10"]})
    for url in ("http://intranet.example/", "https://mixed.example/"):
        with pytest.raises(BlockedURL, match="private or local"):
            check_url(url, resolver=sneaky)
    with pytest.raises(BlockedURL, match="look up"):
        check_url("https://nowhere.example/", resolver=sneaky)
    with pytest.raises(BlockedURL, match="no addresses"):
        check_url("https://empty.example/", resolver=resolver_for({"empty.example": []}))


def test_AT_SEC_04_public_addresses_are_allowed() -> None:
    """AT-SEC-04: a public IP (and a name resolving only to public IPs) is allowed."""
    assert check_url(f"http://{PUBLIC}/jobs", resolver=PUBLIC_DNS) == f"http://{PUBLIC}/jobs"
    assert check_url("https://public.example/careers", resolver=PUBLIC_DNS)


def _fetch(router: Router, url: str, **kwargs: object) -> FetchedPage:
    async def go() -> FetchedPage:
        http = make_http(router, FrozenClock(datetime(2026, 12, 9, tzinfo=UTC)))
        try:
            return await safe_fetch(http, url, resolver=PUBLIC_DNS, **kwargs)  # type: ignore[arg-type]
        finally:
            await http.aclose()

    return asyncio.run(go())


def test_AT_SEC_04_redirect_to_private_ip_is_blocked() -> None:
    """AT-SEC-04: a public URL that redirects to a private address is blocked before following."""
    router = Router().add(
        "https://public.example/jobs", status_response(302, {"Location": "http://169.254.169.254/x"})
    )
    with pytest.raises(BlockedURL, match="private or local"):
        _fetch(router, "https://public.example/jobs")
    assert [str(r.url) for r in router.requests] == ["https://public.example/jobs"]


def test_safe_fetch_follows_safe_redirects_and_caps_size() -> None:
    router = (
        Router()
        .add("https://public.example/jobs", status_response(301, {"Location": "/careers"}))
        .add("https://public.example/careers", lambda r: httpx.Response(200, text="<h1>Jobs</h1>", request=r))
    )
    page = _fetch(router, "https://public.example/jobs")
    assert (page.url, page.status, page.text) == ("https://public.example/careers", 200, "<h1>Jobs</h1>")
    big = Router().add(
        "https://public.example/big", lambda r: httpx.Response(200, content=b"x" * 2048, request=r)
    )
    with pytest.raises(BlockedURL, match="larger"):
        _fetch(big, "https://public.example/big", max_bytes=1024)


def test_safe_fetch_redirect_loops_and_errors() -> None:
    loop = Router().add(
        "https://public.example/a", status_response(302, {"Location": "https://public.example/a"})
    )
    with pytest.raises(BlockedURL, match="redirects"):
        _fetch(loop, "https://public.example/a", max_redirects=2)
    no_location = Router().add("https://public.example/a", status_response(302))
    with pytest.raises(BlockedURL, match="without saying"):
        _fetch(no_location, "https://public.example/a")

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(SourceError, match="too long"):
        _fetch(Router().add("https://public.example/slow", timeout), "https://public.example/slow")

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no")

    with pytest.raises(SourceError, match="couldn't connect"):
        _fetch(Router().add("https://public.example/down", refused), "https://public.example/down")


def test_the_limits_as_they_are_really_used() -> None:
    """P-068: the default 5 MB and five redirects, not a test's own smaller ones."""

    def page(size: int) -> Router:
        return Router().add(
            "https://public.example/big", lambda r: httpx.Response(200, content=b"x" * size, request=r)
        )

    limit = 5 * 1024 * 1024
    assert len(_fetch(page(limit), "https://public.example/big").body) == limit
    with pytest.raises(BlockedURL, match="larger than 5 MB"):
        _fetch(page(limit + 1), "https://public.example/big")

    def hops(count: int) -> Router:
        router = Router().add(f"https://public.example/{count}", status_response(200))
        for n in range(count):
            router.add(f"https://public.example/{n}", status_response(302, {"Location": f"/{n + 1}"}))
        return router

    assert _fetch(hops(5), "https://public.example/0").url == "https://public.example/5"
    with pytest.raises(BlockedURL, match="more than 5 redirects"):
        _fetch(hops(6), "https://public.example/0")


def test_addresses_and_pages_that_cannot_be_read_give_a_message() -> None:
    """P-065: these raised errors nothing expected, so Add a company answered "Something went wrong"."""

    def encoding(host: str, port: int) -> list[str]:  # the first thing a real lookup does with a name
        return [host.encode("idna").decode()]

    with pytest.raises(LookupFailed, match="couldn't look up acme"):
        check_url("https://acme..com/", resolver=encoding)
    with pytest.raises(BlockedURL, match="doesn't look like"):
        _fetch(Router(), "https://public.example/\x01jobs")
    start = "https://public.example/jobs"
    with pytest.raises(BlockedURL, match="isn't valid"):
        _fetch(Router().add(start, status_response(302, {"Location": "http://[oops"})), start)
    with pytest.raises(SourceError):
        _fetch(Router().add(start, status_response(302, {"Location": "https://public.example/\x01"})), start)
    damaged = Router().add(
        start,
        lambda r: httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"not gzip"), request=r
        ),
    )
    with pytest.raises(SourceError, match="damaged"):
        _fetch(damaged, start)


class _Drip(httpx.AsyncByteStream):
    """A page that sends a little at a time and never ends."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0.01)
            yield b"."


def test_a_page_has_a_time_limit_in_all() -> None:
    """P-076: ten seconds was the limit for each piece, so a slow page could take for ever."""
    router = Router().add(
        "https://public.example/slow", lambda r: httpx.Response(200, stream=_Drip(), request=r)
    )
    began = time.monotonic()
    with pytest.raises(SourceError, match="too long"):
        _fetch(router, "https://public.example/slow", total_s=0.1)
    assert time.monotonic() - began < 2
    assert (TIMEOUT_S, TOTAL_S) == (10, 20)


def test_looking_a_name_up_does_not_block_everything_else() -> None:
    """P-075: a slow lookup ran on the web server's own loop and froze every page."""
    threads: list[int] = []

    def resolver(host: str, port: int) -> list[str]:
        threads.append(threading.get_ident())
        return [PUBLIC]

    async def go() -> int:
        router = Router().add("https://public.example/", status_response(200))
        async with make_http(router, FrozenClock(datetime(2026, 12, 9, tzinfo=UTC))) as http:
            await safe_fetch(http, "https://public.example/", resolver=resolver)
        return threading.get_ident()

    loop_thread = asyncio.run(go())
    assert len(threads) == 1 and threads[0] != loop_thread
