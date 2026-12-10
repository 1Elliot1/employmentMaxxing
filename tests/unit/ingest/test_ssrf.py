"""SSRF guard for user-supplied URLs (AT-SEC-04, NFR-SEC-5)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import UTC, datetime

import httpx
import pytest

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.errors import BlockedURL, SourceError
from employmentmaxxing.ingest.ssrf import FetchedPage, check_url, safe_fetch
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
