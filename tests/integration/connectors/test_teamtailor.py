"""Teamtailor contract tests (recorded + derived fixtures). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.teamtailor import TeamtailorConnector, feed_url, parse_feed
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType
from employmentmaxxing.errors import SourceError
from employmentmaxxing.match.ats_urls import parse_ats_job_url
from employmentmaxxing.runtime import AppContext
from emx_testing import (
    FakeTime,
    Router,
    fixture_body,
    fixture_response,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

NA = "https://acme.na.teamtailor.com/jobs.rss"
EU = "https://globex.teamtailor.com/jobs.rss"
FETCHED = datetime(2026, 12, 11, 18, 0, tzinfo=UTC)


def _items(case: str) -> list[dict[str, Any]]:
    return parse_feed(str(fixture_body("teamtailor", case)).encode())[1]


def _raw(case: str, index: int, slug: str, company: str) -> RawPosting:
    return RawPosting({**_items(case)[index], "_slug": slug, "_company_hint": company})


def _feed(case: str, keep: int | None = None, edit: Any = None) -> str:
    """A feed derived from a recorded one: its first `keep` items, optionally edited."""
    body = str(fixture_body("teamtailor", case))
    items = re.findall(r"<item>.*?</item>", body, re.S)
    head, tail = body.split(items[0])[0], body.split(items[-1])[-1]
    kept = items if keep is None else items[:keep]
    if edit is not None:
        kept = [edit(item) for item in kept]
    return head + "".join(kept) + tail


def _xml(text: str) -> Any:
    return lambda request: httpx.Response(
        200, headers={"content-type": "application/rss+xml"}, text=text, request=request
    )


def test_AT_SRC_01_parse_teamtailor() -> None:
    """AT-SRC-01: a North American feed item -> its link, exact date, remote, place, pay, description."""
    posting = TeamtailorConnector().normalize(_raw("board_basic", 0, "acme.na", "Acme"), FETCHED)
    assert posting.source_job_id == "acme.na:732787"
    assert posting.url == posting.direct_url == posting.apply_url
    assert posting.url == "https://careers.acme.com/jobs/732787-sr-content-strategist"  # its own domain
    assert (posting.title, posting.company_name) == ("Sr. Content Strategist", "Acme")
    assert posting.locations_raw == ("Remote within United States",)
    assert posting.remote_hint == RemoteType.REMOTE
    assert posting.department == "Client Delivery"
    assert (posting.posted_claim_at, posting.posted_confidence) == (
        datetime(2026, 11, 5, 14, 54, 22, tzinfo=UTC),
        PostedConfidence.EXACT,
    )
    assert posting.posted_claim_text == "Thu, 05 Nov 2026 09:54:22 -0500"
    assert posting.description_html.startswith("<h3>About the role</h3><p>Acme is hiring")
    assert "$95,000 - $120,000" in posting.description_html  # pay is read from the text later
    assert posting.raw["guid"] and "_slug" not in posting.raw
    assert TeamtailorConnector().board_url("acme.na", {}) == "https://acme.na.teamtailor.com/jobs"
    assert parse_feed(str(fixture_body("teamtailor", "board_basic")).encode())[0] == "Acme"  # its title


def test_teamtailor_places_and_work_styles() -> None:
    """Hybrid jobs keep every office (English names), and a remote job without wording gets one."""
    job = TeamtailorConnector().normalize(_raw("board_multi_location", 5, "globex", "Globex"), FETCHED)
    assert job.source_job_id == "globex:8774510"
    assert job.remote_hint == RemoteType.HYBRID
    assert job.locations_raw == (
        "Stockholm, Sweden",
        "Copenhagen, Denmark",
        "Helsinki, Finland",
        "Gothenburg, Sweden",
    )
    assert parse_ats_job_url(job.url) is not None
    assert parse_ats_job_url(job.url).key == f"teamtailor:{job.source_job_id}"  # type: ignore[union-attr]
    item = _items("board_multi_location")[0]
    remote = TeamtailorConnector().normalize(
        RawPosting({**item, "remoteStatus": "fully", "_slug": "globex", "_company_hint": "Globex"}), FETCHED
    )
    assert (remote.remote_hint, remote.locations_raw) == (RemoteType.REMOTE, ("Remote, Finland",))
    office = TeamtailorConnector().normalize(
        RawPosting(
            {
                **item,
                "remoteStatus": "none",
                "locations": [{"name": "Italy", "city": "Pietrasanta", "country": "Italy"}],
                "_slug": "globex",
                "_company_hint": "Globex",
            }
        ),
        FETCHED,
    )
    assert (office.remote_hint, office.locations_raw) == (RemoteType.ONSITE, ("Pietrasanta, Italy",))
    nowhere = TeamtailorConnector().normalize(
        RawPosting({**item, "remoteStatus": "", "locations": [], "_slug": "globex"}), FETCHED
    )
    assert (nowhere.remote_hint, nowhere.locations_raw, nowhere.company_name) == (None, (), "globex")


def test_teamtailor_date_confidence() -> None:
    """pubDate is the publish date (equal to datePosted on the job page): exact; anything else: none."""
    item = {**_items("board_basic")[1], "_slug": "acme.na", "_company_hint": "Acme"}
    dated = TeamtailorConnector().normalize(RawPosting(item), FETCHED)
    assert (dated.posted_claim_at, dated.posted_confidence) == (
        datetime(2026, 10, 9, 18, 53, 22, tzinfo=UTC),
        PostedConfidence.EXACT,
    )
    for bad in ("", "soon", "Mon, 99 Foo 2026"):
        odd = TeamtailorConnector().normalize(RawPosting({**item, "pubDate": bad}), FETCHED)
        assert (odd.posted_claim_at, odd.posted_confidence, odd.posted_claim_text) == (None, None, None)
    unnumbered = TeamtailorConnector().normalize(
        RawPosting({**item, "link": "https://careers.acme.com/open-roles", "guid": "abc-123"}), FETCHED
    )
    assert unnumbered.source_job_id == "acme.na:abc-123"  # no numeric id in the link: the guid


def test_AT_SRC_05_pagination_teamtailor(ctx: AppContext) -> None:
    """AT-SRC-05: a full page of 100 asks for the next one; a short page ends the board."""
    watch(ctx, "teamtailor", "globex", "Globex")
    items = re.findall(r"<item>.*?</item>", str(fixture_body("teamtailor", "board_multi_location")), re.S)
    counter = iter(range(10_000))

    def renumber(item: str) -> str:
        return re.sub(r"/jobs/\d+", lambda _m: f"/jobs/{9_000_000 + next(counter)}", item)

    full = _feed("board_multi_location", edit=lambda _i: "")
    full = full.replace("</channel>", "".join(renumber(items[n % 6]) for n in range(100)) + "</channel>")
    rest = _feed("board_multi_location", keep=3, edit=renumber)
    router = Router().add(EU, _xml(full), _xml(rest))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert (run.status, run.fetched) == ("ok", 103)
    assert [str(r.url) for r in router.requests] == [feed_url("globex", 0), feed_url("globex", 100)]
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_slug == "globex")).one()
        assert company.ats_type == "teamtailor"


def test_teamtailor_page_cap_marks_the_board_incomplete(ctx: AppContext) -> None:
    """FR-501: stopped at the page cap, a missing job proves nothing, so the board is marked incomplete."""
    import logging

    from employmentmaxxing.connectors.base import FetchContext, FetchTarget
    from employmentmaxxing.ingest.budget import Budget

    items = re.findall(r"<item>.*?</item>", str(fixture_body("teamtailor", "board_multi_location")), re.S)
    full = _feed("board_multi_location", edit=lambda _i: "")
    full = full.replace("</channel>", "".join(items[n % 6] for n in range(100)) + "</channel>")
    router = Router().add(EU, _xml(full))
    connector = TeamtailorConnector()

    async def go() -> tuple[int, FetchContext]:
        http = make_http(router, ctx.clock, FakeTime())
        budget = Budget(connector.id)
        try:
            fetch_ctx = FetchContext(
                http=http.for_source(connector.id, connector.policy, budget),
                budget=budget,
                clock=ctx.clock,
                logger=logging.getLogger("test"),
                window_start=FETCHED - timedelta(days=30),
                max_pages=2,
            )
            got = [r async for r in connector.fetch(FetchTarget.board("globex"), fetch_ctx)]
            return len(got), fetch_ctx
        finally:
            await http.aclose()

    count, done = asyncio.run(go())
    assert (count, done.complete, done.board_total) == (200, False, 200)
    assert router.count(EU) == 2


def test_AT_SRC_07_sanitize_teamtailor(ctx: AppContext) -> None:
    """AT-SRC-07: the feed's escaped HTML description is sanitized (no script/on*/javascript:/style)."""
    watch(ctx, "teamtailor", "acme.na", "Acme")
    risky = (
        "&lt;script&gt;alert(1)&lt;/script&gt;&lt;img src=x onerror=&quot;alert(2)&quot;&gt;"
        "&lt;a href=&quot;javascript:alert(3)&quot; onclick=&quot;x()&quot;&gt;apply&lt;/a&gt;"
        "&lt;p style=&quot;color:red&quot;&gt;styled&lt;/p&gt;&lt;iframe src=&quot;https://example.com&quot;&gt;"
        "&lt;/iframe&gt;</description>"
    )
    feed = _feed("board_basic", keep=1, edit=lambda item: item.replace("</description>", risky, 1))
    run_refresh(ctx, Router().add(NA, _xml(feed)), FakeTime())
    with ctx.session_factory() as session:
        job = session.scalars(select(Job).join(Posting).where(Posting.source == "teamtailor")).one()
    html = job.description_html.lower()
    assert "about the role" in html and "styled" in html
    for bad in ("<script", "onerror", "onclick", "javascript:", "style=", "<iframe"):
        assert bad not in html
    assert (job.salary_min, job.salary_max, job.salary_origin) == (95000, 120000, "parsed")
    assert job.remote_type == "remote"


def test_teamtailor_whole_board_and_closing(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """One request reads a short board; a job missing from it twice is closed (FR-501)."""
    watch(ctx, "teamtailor", "acme.na", "Acme")
    router = Router().add(NA, fixture_response("teamtailor", "board_basic"))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert (run.status, run.fetched, run.new) == ("ok", 5, 5)
    assert router.count(NA) == 1
    with ctx.session_factory() as session:
        stored = session.scalars(select(Posting).where(Posting.source_job_id == "acme.na:732787")).one()
        assert stored.ats_ref == "teamtailor:acme.na:732787"
    smaller = _feed("board_basic", keep=4)
    for _ in range(2):
        frozen_clock.advance(timedelta(hours=3))
        run_refresh(ctx, Router().add(NA, _xml(smaller)), FakeTime())
    with ctx.session_factory() as session:
        closed = {
            p.source_job_id
            for p in session.scalars(select(Posting).where(Posting.source == "teamtailor"))
            if p.closed_at is not None
        }
    assert closed == {"acme.na:695833"}


def test_teamtailor_politeness(ctx: AppContext) -> None:
    """Undocumented feed: one request at a time per company, 1 s apart."""
    from employmentmaxxing.ingest.orchestrator import Orchestrator
    from emx_testing import ats_connectors

    watch(ctx, "teamtailor", "acme.na", "Acme")
    watch(ctx, "teamtailor", "globex", "Globex")
    router = Router().add(NA, fixture_response("teamtailor", "board_basic"))
    router.add(EU, fixture_response("teamtailor", "board_multi_location"))
    fake = FakeTime()

    async def go() -> object:
        http = make_http(router, ctx.clock, fake)
        try:
            await Orchestrator(ctx, http, connectors=ats_connectors()).refresh()
            return http.limiters["globex.teamtailor.com"]
        finally:
            await http.aclose()

    limiter = asyncio.run(go())
    assert limiter.concurrency == 1 and limiter.max_in_flight == 1  # type: ignore[attr-defined]
    assert router.hosts() == {"acme.na.teamtailor.com", "globex.teamtailor.com"}
    assert all(s >= 0.99 for s in fake.sleeps if s > 0)


def test_AT_SRC_02_03_04_teamtailor(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03 retries; AT-SRC-04 long Retry-After."""
    watch(ctx, "teamtailor", "globex", "Globex")
    router = Router().add(EU, fixture_response("teamtailor", "board_multi_location"))
    assert run_refresh(ctx, router, FakeTime()).runs[0].new == 6
    frozen_clock.advance(timedelta(hours=1))
    again = run_refresh(ctx, router, FakeTime()).runs[0]
    assert (again.new, again.updated) == (0, 0)
    frozen_clock.advance(timedelta(hours=1))
    flaky = Router().add(EU, status_response(503), fixture_response("teamtailor", "board_multi_location"))
    assert run_refresh(ctx, flaky, FakeTime()).runs[0].status == "ok"
    assert flaky.count(EU) == 2
    frozen_clock.advance(timedelta(hours=1))
    blocked = Router().add(EU, status_response(429))
    assert run_refresh(ctx, blocked, FakeTime()).runs[0].status == "rate_limited"
    assert blocked.count(EU) == 4  # first try + three retries
    frozen_clock.advance(timedelta(hours=2))
    long_wait = Router().add(EU, status_response(429, {"Retry-After": "7200"}))
    assert run_refresh(ctx, long_wait).runs[0].status == "rate_limited"


def test_teamtailor_bad_answers_fail_the_run(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """A web page, a feed with entity declarations, a server error and no career site fail cleanly."""
    watch(ctx, "teamtailor", "globex", "Globex")
    page = Router().add(EU, lambda request: httpx.Response(200, text="<html></html>", request=request))
    (run,) = run_refresh(ctx, page).runs
    assert run.status == "failed" and "job feed" in (run.error or "")
    frozen_clock.advance(timedelta(hours=1))
    bomb = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel>&a;</channel></rss>'
    (run,) = run_refresh(ctx, Router().add(EU, _xml(bomb))).runs
    assert run.status == "failed" and "entities" in (run.error or "")
    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, Router().add(EU, _xml("not xml at all"))).runs
    assert run.status == "failed" and "job feed" in (run.error or "")
    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, Router().add(EU, status_response(500))).runs
    assert run.status == "failed"
    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, Router().add(EU, status_response(404))).runs
    assert run.status == "failed" and "no career site" in (run.error or "")


@pytest.mark.parametrize("slug", ["", "acme/../x", "acme.teamtailor.com", "-acme", "acme.north"])
def test_teamtailor_refuses_odd_company_names(slug: str) -> None:
    """Only a plain subdomain (optionally with a two-letter region) is ever put in a URL."""
    with pytest.raises(SourceError):
        feed_url(slug)


def test_teamtailor_add_by_url(ctx: AppContext) -> None:
    """Adding a company by a job link finds its career site, reads the feed once and names it plainly."""
    from employmentmaxxing.companies import add_company

    router = Router().add(NA, fixture_response("teamtailor", "board_basic"))

    async def go() -> Any:
        http = make_http(router, ctx.clock)
        try:
            return await add_company(
                ctx,
                "https://acme.na.teamtailor.com/jobs/732787-sr-content-strategist",
                http,
                resolver=public_resolver,
            )
        finally:
            await http.aclose()

    result = asyncio.run(go())
    assert result.ok, result.message
    assert result.job_count == 5
    assert router.count(NA) == 1
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_type == "teamtailor")).one()
        assert (company.name, company.ats_slug) == ("Acme", "acme.na")


def test_added_by_link_gets_a_tidy_name_when_the_board_has_none(ctx: AppContext) -> None:
    """A board that only repeats its slug (BambooHR here) gives "Acme", not the raw "acme"."""
    from employmentmaxxing.companies import add_company

    router = Router().add(
        "https://acme.bamboohr.com/careers/list", fixture_response("bamboohr", "board_basic")
    )

    async def go() -> Any:
        http = make_http(router, ctx.clock)
        try:
            return await add_company(ctx, "https://acme.bamboohr.com/careers", http, resolver=public_resolver)
        finally:
            await http.aclose()

    assert asyncio.run(go()).ok
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_type == "bamboohr")).one()
        assert company.name == "Acme"


def test_teamtailor_found_on_a_company_careers_page() -> None:
    """AT-DET-02: a careers page that links to the company's Teamtailor site is detected as its board."""
    from employmentmaxxing.ingest.detect import detect

    page = "https://www.globex.example/careers"
    html = '<html><body><a href="https://globex.teamtailor.com/jobs">See open roles</a></body></html>'
    router = Router().add(page, lambda request: httpx.Response(200, html=html, request=request))

    async def go() -> Any:
        http = make_http(router, FrozenClock(FETCHED))
        try:
            return await detect(page, http, resolver=public_resolver)
        finally:
            await http.aclose()

    found = asyncio.run(go())
    assert (found.ats_type, found.slug, found.board_url) == (
        "teamtailor",
        "globex",
        "https://globex.teamtailor.com/jobs",
    )
