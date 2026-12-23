"""The shared HTTP client (NFR-POL-1/2, FR-206) and call budgets (FR-204)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.base import ConnectorPolicy
from employmentmaxxing.errors import BotCheck, BudgetExhausted, RateLimited, SourceError
from employmentmaxxing.ingest.budget import Budget, load_budget, period_start, save_budget
from employmentmaxxing.ingest.http import HostLimiter, HttpClient, parse_retry_after, redact_url
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, make_http, status_response

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
POLICY = ConnectorPolicy(display_name="Test", attribution_url="https://example.com")
URL = "https://api.example.com/jobs"


def _source(
    router: Router, budget: Budget | None = None, fake: FakeTime | None = None
) -> tuple[HttpClient, object]:
    client = make_http(router, FrozenClock(NOW), fake)
    return client, client.for_source("test", POLICY, budget or Budget("test"))


def test_redact_url_hides_secret_params() -> None:
    url = "https://api.adzuna.com/v1/api/jobs/us/search/1?app_id=abc&app_key=s3cret&what=writer&api_token=t"
    redacted = redact_url(url)
    assert "s3cret" not in redacted and "abc" not in redacted and "=t" not in redacted
    assert "what=writer" in redacted
    assert redact_url("https://example.com/path") == "https://example.com/path"


def test_parse_retry_after() -> None:
    assert parse_retry_after("30", NOW) == 30.0
    assert parse_retry_after("Wed, 09 Dec 2026 15:02:00 GMT", NOW) == 120.0
    assert parse_retry_after("Wed, 09 Dec 2026 14:00:00 GMT", NOW) == 0.0
    assert parse_retry_after("Wed, 09 Dec 2026 15:02:00", NOW) == 120.0
    assert parse_retry_after("soon", NOW) is None
    assert parse_retry_after(None, NOW) is None


def test_etag_is_sent_and_304_replays_body() -> None:
    calls: list[dict[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(dict(request.headers))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304, request=request)
        return httpx.Response(
            200, json={"jobs": [1]}, headers={"ETag": '"v1"', "Last-Modified": "x"}, request=request
        )

    async def go() -> None:
        client, source = _source(Router().add(URL, respond))
        assert await source.get_json(URL) == {"jobs": [1]}  # type: ignore[attr-defined]
        assert await source.get_json(URL) == {"jobs": [1]}  # type: ignore[attr-defined]
        await client.aclose()

    asyncio.run(go())
    assert "if-none-match" not in calls[0]
    assert calls[1]["if-none-match"] == '"v1"'
    assert calls[1]["if-modified-since"] == "x"


def test_cache_is_bounded_and_skips_uncacheable() -> None:
    router = Router().add(URL, status_response(200, {"ETag": '"a"'}, body={"ok": 1}), method="POST")
    router.add(URL, status_response(200, {"ETag": '"a"'}, body={"ok": 1}))

    async def go2() -> None:
        client, source = _source(router)
        await source.request("POST", URL)  # type: ignore[attr-defined]
        assert URL not in client._cache
        await source.request("GET", URL)  # type: ignore[attr-defined]
        assert URL in client._cache
        for i in range(300):
            client._remember(f"{URL}?page={i}", httpx.Response(200, headers={"ETag": "x"}, content=b"1"))
        assert len(client._cache) == 256
        client._remember(f"{URL}?nocache", httpx.Response(200, content=b"1"))
        assert f"{URL}?nocache" not in client._cache
        await client.aclose()

    asyncio.run(go2())


def test_budget_is_spent_per_request_including_retries() -> None:
    budget = Budget("test", per_day=3)
    router = Router().add(URL, status_response(500), status_response(500), status_response(200, body={}))

    async def go() -> None:
        client, source = _source(router, budget, FakeTime())
        await source.get_json(URL)  # type: ignore[attr-defined]
        with pytest.raises(BudgetExhausted):
            await source.get_json(URL)  # type: ignore[attr-defined]
        await client.aclose()

    asyncio.run(go())
    assert budget.used_day == 3
    assert router.count(URL) == 3  # the 4th call was never made
    assert budget.remaining_day == 0


def test_json_errors_and_non_200() -> None:
    router = (
        Router()
        .add(URL, status_response(404))
        .add(URL + "/bad", lambda r: httpx.Response(200, content=b"{", request=r))
    )

    async def go() -> None:
        client, source = _source(router)
        with pytest.raises(SourceError, match="HTTP 404"):
            await source.get_json(URL)  # type: ignore[attr-defined]
        with pytest.raises(SourceError, match="not valid JSON"):
            await source.get_json(URL + "/bad")  # type: ignore[attr-defined]
        await client.aclose()

    asyncio.run(go())


def test_429_without_retry_after_backs_off_then_rate_limits() -> None:
    fake = FakeTime()
    router = Router().add(URL, status_response(429))

    async def go() -> None:
        client, source = _source(router, fake=fake)
        with pytest.raises(RateLimited) as info:
            await source.get_json(URL)  # type: ignore[attr-defined]
        assert info.value.retry_after_seconds is None
        await client.aclose()

    asyncio.run(go())
    assert [s for s in fake.sleeps if s >= 1] == [1.0, 2.0, 4.0]


@pytest.mark.parametrize("status", [200, 403, 429, 503])
def test_P177_a_bot_check_ends_it_at_the_first_answer(status: int) -> None:
    """Cloudflare's "only browsers get in" page: no retry, no wait, and nothing more is asked."""
    router = Router().add(URL, status_response(status, {"CF-Mitigated": "Challenge", "Retry-After": "5"}))
    fake, budget = FakeTime(), Budget("test", per_day=10)

    async def go() -> None:
        client, source = _source(router, budget, fake)
        async with client:
            for _ in range(3):
                with pytest.raises(BotCheck, match="Test turned the app away") as refusal:
                    await source.request("GET", URL)  # type: ignore[attr-defined]
                assert refusal.value.retry_after_seconds == 24 * 3600
            other = client.for_source("other", POLICY, Budget("other"))
            with pytest.raises(BotCheck):  # another source is asked for itself
                await other.request("GET", URL)
        again, source = _source(router, budget, fake)  # and so is this one, by a later refresh
        async with again:
            with pytest.raises(BotCheck):
                await source.request("GET", URL)  # type: ignore[attr-defined]

    asyncio.run(go())
    assert router.count(URL) == 3 and set(fake.sleeps) <= {POLICY.min_spacing_s}  # no back-off
    assert budget.remaining_day == 8


def test_P177_an_ordinary_answer_is_no_bot_check() -> None:
    """Cloudflare passes most answers on, and marks other things it did with the same header."""
    router = Router().add(URL, status_response(200, {"cf-mitigated": "none", "cf-ray": "abc"}, {"jobs": []}))

    async def go() -> int:
        client, source = _source(router)
        async with client:
            return (await source.request("GET", URL)).status_code  # type: ignore[attr-defined,no-any-return]

    assert asyncio.run(go()) == 200


def test_host_limiter_caps_concurrency_at_two_and_spaces_requests() -> None:
    fake = FakeTime()
    limiter = HostLimiter(concurrency=5, spacing=1.0)
    assert limiter.concurrency == 2

    async def worker() -> None:
        await limiter.acquire(fake.sleep, fake.monotonic)
        await asyncio.sleep(0)
        limiter.release()

    async def go() -> None:
        await asyncio.gather(*(worker() for _ in range(6)))

    asyncio.run(go())
    assert limiter.max_in_flight <= 2
    assert fake.now >= 5.0  # 6 starts, 1 s apart


def test_requests_log_without_secrets(caplog: pytest.LogCaptureFixture) -> None:
    router = Router().add(URL, status_response(500), status_response(200, body={}))
    caplog.set_level(logging.DEBUG, logger="employmentmaxxing.ingest.http")

    async def go() -> None:
        client, source = _source(router, fake=FakeTime())
        await source.get_json(URL, params={"app_key": "CANARY-SECRET-123", "q": "writer"})  # type: ignore[attr-defined]
        await client.aclose()

    asyncio.run(go())
    text = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "CANARY-SECRET-123" not in text
    assert "<redacted>" in text


def test_budget_counts_and_persists(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    budget = Budget("adzuna", per_day=2, per_month=3)
    budget.spend(2)
    with pytest.raises(BudgetExhausted, match="daily"):
        budget.spend(1)
    with ctx.session_factory() as session, session.begin():
        save_budget(session, budget, frozen_clock.now())
    with ctx.session_factory() as session:
        loaded = load_budget(session, "adzuna", per_day=2, per_month=3, now=frozen_clock.now())
    assert (loaded.used_day, loaded.used_month) == (2, 2)
    tomorrow = frozen_clock.now() + timedelta(days=1)
    with ctx.session_factory() as session:
        next_day = load_budget(session, "adzuna", per_day=2, per_month=3, now=tomorrow)
    assert (next_day.used_day, next_day.used_month) == (0, 2)
    next_day.spend(1)
    with pytest.raises(BudgetExhausted, match="monthly"):
        next_day.spend(1)
    with ctx.session_factory() as session, session.begin():
        save_budget(session, next_day, tomorrow)
    unlimited = Budget("greenhouse")
    unlimited.spend(1000)
    assert unlimited.remaining_day is None and unlimited.remaining_month is None
    assert period_start("month", NOW) == datetime(2026, 12, 1, tzinfo=UTC)
