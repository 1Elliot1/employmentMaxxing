"""BambooHR contract tests (recorded + derived fixtures). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

import asyncio
import copy
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.bamboohr import BambooHrConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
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

ROOT = "https://acme.bamboohr.com/careers"
LIST = f"{ROOT}/list"
FETCHED = datetime(2026, 12, 11, 18, 0, tzinfo=UTC)
RAW = {"_slug": "acme", "_company_hint": "Acme"}
IDS = ("160", "192", "196", "198", "200")


def _no_profiles(ctx: AppContext) -> None:
    """An empty profiles file: details for every job."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")


def _jobs() -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = fixture_body("bamboohr", "board_basic")["result"]
    return jobs


def _job(job_id: str) -> dict[str, Any]:
    return next(job for job in _jobs() if job["id"] == job_id)


def _board(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    """A list response derived from the recorded one, with other jobs."""
    body: dict[str, Any] = copy.deepcopy(fixture_body("bamboohr", "board_basic"))
    body["result"], body["meta"]["totalCount"] = jobs, len(jobs)
    return body


def _opening() -> dict[str, Any]:
    opening: dict[str, Any] = fixture_body("bamboohr", "job_detail")["result"]["jobOpening"]
    return opening


def _details(router: Router, *ids: str) -> Router:
    for job_id in ids or IDS:
        router.add(f"{ROOT}/{job_id}/detail", fixture_response("bamboohr", "job_detail"))
    return router


def _detail_calls(router: Router) -> list[str]:
    return [str(r.url).split("/")[-2] for r in router.requests if str(r.url).endswith("/detail")]


def test_AT_SRC_01_parse_bamboohr() -> None:
    """AT-SRC-01: list item + detail -> public URL, exact date, pay, location, description."""
    posting = BambooHrConnector().normalize(
        RawPosting({**_job("160"), **RAW, "_detail": _opening()}), FETCHED
    )
    assert posting.source_job_id == "acme:160"
    assert posting.url == posting.direct_url == posting.apply_url == f"{ROOT}/160"
    assert posting.title == "Chief Technology Officer (CTO)"
    assert posting.company_name == "Acme"
    assert posting.locations_raw == ("New York, New York, United States",)
    assert posting.employment_type_raw == "Full-Time"
    assert posting.department == "Information Technology"
    assert (posting.posted_claim_at, posting.posted_confidence) == (
        datetime(2026, 3, 30, tzinfo=UTC),
        PostedConfidence.EXACT,
    )
    assert posting.posted_claim_text == "2026-03-30"
    assert (posting.salary_min, posting.salary_max, posting.salary_currency, posting.salary_period) == (
        220000.0,
        240000.0,
        "USD",
        "year",
    )
    assert posting.salary_origin == SalaryOrigin.PARSED
    assert posting.description_html.startswith("<p>Acme Dance Company is a performing arts company.</p>")
    assert posting.remote_hint is None  # isRemote null; the locationType code isn't trusted
    ref = parse_ats_job_url(posting.url)
    assert ref is not None and ref.key == f"bamboohr:{posting.source_job_id}"  # ties other sources back
    assert BambooHrConnector().board_url("acme", {}) == ROOT


def test_bamboohr_list_only_job_and_shapes() -> None:
    """Without a detail: no date, pay or description. Remote flag and a second location."""
    listed = BambooHrConnector().normalize(RawPosting({**_job("198"), **RAW}), FETCHED)
    assert listed.title == "Winter / Spring Intern - Venue Operations"
    assert listed.locations_raw == ("New York, New York",)
    assert listed.employment_type_raw == "Internship"
    assert (listed.posted_claim_at, listed.posted_confidence, listed.posted_claim_text) == (None, None, None)
    assert (listed.salary_min, listed.description_html) == (None, "")
    remote = BambooHrConnector().normalize(
        RawPosting(
            {
                **_job("198"),
                **RAW,
                "isRemote": True,
                "atsLocation": {"country": "Canada", "state": None, "province": "Ontario", "city": "Toronto"},
            }
        ),
        FETCHED,
    )
    assert remote.remote_hint == RemoteType.REMOTE
    assert remote.locations_raw == ("New York, New York", "Toronto, Canada")  # a region abroad is left out
    odd = BambooHrConnector().normalize(
        RawPosting(
            {**_job("198"), **RAW, "_detail": {**_opening(), "datePosted": "soon", "compensation": ""}}
        ),
        FETCHED,
    )
    assert (odd.posted_claim_at, odd.posted_confidence, odd.salary_min) == (None, None, None)


def test_AT_SRC_05_whole_board_bamboohr(ctx: AppContext) -> None:
    """AT-SRC-05 (no paging): one list request covers the board; a detail per job; form not stored."""
    _no_profiles(ctx)
    watch(ctx, "bamboohr", "acme", "Acme")
    router = _details(Router().add(LIST, fixture_response("bamboohr", "board_basic")))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert (run.status, run.fetched, run.new) == ("ok", 5, 5)
    assert router.count(LIST) == 1
    assert sorted(_detail_calls(router)) == sorted(IDS)
    with ctx.session_factory() as session:
        stored = session.scalars(select(Posting).where(Posting.source_job_id == "acme:160")).one()
        assert stored.ats_ref == "bamboohr:acme:160"
        assert stored.raw["_detail"]["datePosted"] == "2026-03-30"
        text = str(stored.raw)
    assert "formFields" not in text and "First Name" not in text  # the application form isn't kept


def test_bamboohr_details_only_for_profile_matches(ctx: AppContext) -> None:
    """Cost control: with profiles enabled, only matching titles get a detail request."""
    ctx.paths.role_profiles_path.write_text(
        "version: 1\nprofiles:\n  - id: tech\n    name: Tech\n"
        "    title_any: [chief technology officer, grant writing]\n",
        encoding="utf-8",
    )
    watch(ctx, "bamboohr", "acme", "Acme")
    router = Router().add(LIST, fixture_response("bamboohr", "board_basic"))
    _details(router, "160").add(f"{ROOT}/192/detail", status_response(500))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert sorted(set(_detail_calls(router))) == ["160", "192"]  # the 500 is retried
    assert (run.status, run.fetched) == ("ok", 5)  # a failed detail doesn't fail the board
    with ctx.session_factory() as session:
        dated = {
            p.source_job_id: p.posted_claim_at is not None
            for p in session.scalars(select(Posting).where(Posting.source == "bamboohr"))
        }
    assert dated == {
        "acme:160": True,
        "acme:192": False,
        "acme:196": False,
        "acme:198": False,
        "acme:200": False,
    }


def test_AT_SRC_07_sanitize_bamboohr(ctx: AppContext) -> None:
    """AT-SRC-07: the detail's HTML description is sanitized (no script/on*/javascript:/style)."""
    _no_profiles(ctx)
    watch(ctx, "bamboohr", "acme", "Acme")
    risky: dict[str, Any] = copy.deepcopy(fixture_body("bamboohr", "job_detail"))
    opening = risky["result"]["jobOpening"]
    opening["description"] += (
        '<script>alert(1)</script><img src=x onerror="alert(2)">'
        '<a href="javascript:alert(3)" onclick="x()">apply</a><iframe src="https://example.com"></iframe>'
    )
    router = Router().add(LIST, status_response(200, body=_board([_job("160")])))
    router.add(f"{ROOT}/160/detail", status_response(200, body=risky))
    run_refresh(ctx, router, FakeTime())
    with ctx.session_factory() as session:
        job = session.scalars(select(Job).join(Posting).where(Posting.source_job_id == "acme:160")).one()
    html = job.description_html.lower()
    assert "position summary" in html
    for bad in ("<script", "onerror", "onclick", "javascript:", "style=", "<iframe"):
        assert bad not in html
    assert (job.salary_min, job.salary_max, job.salary_origin) == (220000, 240000, "parsed")
    assert job.employment_type == "full_time"


def test_bamboohr_closes_jobs_gone_from_the_board(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """FR-501: the list is the whole board, so a job missing from it twice is closed."""
    _no_profiles(ctx)
    watch(ctx, "bamboohr", "acme", "Acme")
    run_refresh(ctx, _details(Router().add(LIST, fixture_response("bamboohr", "board_basic"))), FakeTime())
    smaller = _board([job for job in _jobs() if job["id"] != "200"])
    for _ in range(2):
        frozen_clock.advance(timedelta(hours=3))
        run_refresh(ctx, _details(Router().add(LIST, status_response(200, body=smaller))), FakeTime())
    with ctx.session_factory() as session:
        closed = {
            p.source_job_id
            for p in session.scalars(select(Posting).where(Posting.source == "bamboohr"))
            if p.closed_at is not None
        }
    assert closed == {"acme:200"}


def test_bamboohr_politeness(ctx: AppContext) -> None:
    """Undocumented endpoint: one request at a time per company, 1 s apart."""
    from employmentmaxxing.ingest.orchestrator import Orchestrator
    from emx_testing import ats_connectors

    _no_profiles(ctx)
    watch(ctx, "bamboohr", "acme", "Acme")
    router = _details(Router().add(LIST, fixture_response("bamboohr", "board_basic")))
    fake = FakeTime()

    async def go() -> object:
        http = make_http(router, ctx.clock, fake)
        try:
            await Orchestrator(ctx, http, connectors=ats_connectors()).refresh()
            return http.limiters["acme.bamboohr.com"]
        finally:
            await http.aclose()

    limiter = asyncio.run(go())
    assert limiter.concurrency == 1 and limiter.max_in_flight == 1  # type: ignore[attr-defined]
    assert len(router.requests) == 6
    assert all(s >= 0.99 for s in fake.sleeps if s > 0)


def test_AT_SRC_02_03_04_bamboohr(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03 retries; AT-SRC-04 long Retry-After."""
    _no_profiles(ctx)
    watch(ctx, "bamboohr", "acme", "Acme")
    router = _details(Router().add(LIST, fixture_response("bamboohr", "board_basic")))
    assert run_refresh(ctx, router, FakeTime()).runs[0].new == 5
    frozen_clock.advance(timedelta(hours=1))
    again = run_refresh(ctx, router, FakeTime()).runs[0]
    assert (again.new, again.updated) == (0, 0)
    frozen_clock.advance(timedelta(hours=1))
    blocked = Router().add(LIST, status_response(429))
    assert run_refresh(ctx, blocked, FakeTime()).runs[0].status == "rate_limited"
    assert blocked.count(LIST) == 4  # first try + three retries
    frozen_clock.advance(timedelta(hours=2))
    long_wait = Router().add(LIST, status_response(429, {"Retry-After": "7200"}))
    assert run_refresh(ctx, long_wait).runs[0].status == "rate_limited"


def test_bamboohr_bad_answers_fail_the_run(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """A page instead of JSON, a body without a job list, a server error and no careers site fail cleanly."""
    _no_profiles(ctx)
    watch(ctx, "bamboohr", "acme", "Acme")
    page = Router().add(LIST, lambda request: httpx.Response(200, text="<html></html>", request=request))
    (run,) = run_refresh(ctx, page).runs
    assert run.status == "failed" and "job list" in (run.error or "")
    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, Router().add(LIST, status_response(200, body={"meta": {}}))).runs
    assert run.status == "failed" and "'result'" in (run.error or "")
    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, Router().add(LIST, status_response(500))).runs
    assert run.status == "failed"
    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, Router().add(LIST, status_response(404))).runs
    assert run.status == "failed" and "no careers site" in (run.error or "")


def test_bamboohr_found_on_a_company_careers_page() -> None:
    """AT-DET-02: a careers page with BambooHR's embed widget is detected as that company's board."""
    from employmentmaxxing.clock import FrozenClock
    from employmentmaxxing.ingest.detect import detect

    page = "https://www.acme.example/careers"
    html = (
        '<html><body><h1>Join us</h1><div id="BambooHR" data-domain="acme.bamboohr.com"></div>'
        '<script src="https://acme.bamboohr.com/js/embed.js" async defer></script></body></html>'
    )
    router = Router().add(page, lambda request: httpx.Response(200, html=html, request=request))

    async def go() -> Any:
        http = make_http(router, FrozenClock(FETCHED))
        try:
            return await detect(page, http, resolver=public_resolver)
        finally:
            await http.aclose()

    found = asyncio.run(go())
    assert (found.ats_type, found.slug, found.board_url, found.confidence) == (
        "bamboohr",
        "acme",
        ROOT,
        "page",
    )


def test_bamboohr_add_by_url_reads_only_the_list(ctx: AppContext) -> None:
    """Adding a company by its careers link confirms with the list alone (no detail requests)."""
    from employmentmaxxing.companies import add_company

    router = Router().add(LIST, fixture_response("bamboohr", "board_basic"))

    async def go() -> Any:
        http = make_http(router, ctx.clock)
        try:
            return await add_company(
                ctx, "https://acme.bamboohr.com/careers/160", http, resolver=public_resolver
            )
        finally:
            await http.aclose()

    result = asyncio.run(go())
    assert result.ok, result.message
    assert result.job_count == 5
    assert _detail_calls(router) == []
