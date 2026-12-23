"""Workable and JSON-LD contract tests. docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.jsonld import JsonLdConnector
from employmentmaxxing.connectors.ats.workable import WorkableConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType
from employmentmaxxing.runtime import AppContext
from emx_testing import (
    FakeTime,
    Router,
    fixture_body,
    fixture_response,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

LEGACY = "https://www.workable.com/api/accounts/acme"
WIDGET = "https://apply.workable.com/api/v1/widget/accounts/acme"
CAREERS = "https://careers.initech.example.com/"
FETCHED = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


def _redirect(location: str):  # type: ignore[no-untyped-def]
    return status_response(302, {"Location": location})


# ---------------------------------------------------------------- Workable


def test_AT_SRC_01_parse_workable() -> None:
    """AT-SRC-01: published_on is exact; the shortcode is the id; locations and URLs come through."""
    body = fixture_body("workable", "board_basic")
    job = body["jobs"][0]
    posting = WorkableConnector().normalize(
        RawPosting({**job, "_slug": "acme", "_company_hint": body["name"]}), FETCHED
    )
    assert posting.source_job_id == "C5803F4090"
    assert posting.company_name == "Acme S.A"
    assert posting.url == "https://apply.workable.com/j/C5803F4090"
    assert posting.apply_url == "https://apply.workable.com/j/C5803F4090/apply"
    assert posting.locations_raw == ("Aspropyrgos, Greece",)
    assert posting.employment_type_raw == "Full-time"
    assert (posting.posted_claim_at, posting.posted_confidence) == (
        datetime(2026, 12, 2, tzinfo=UTC),
        PostedConfidence.EXACT,
    )
    created_only = WorkableConnector().normalize(
        RawPosting({**job, "_slug": "acme", "published_on": None, "telecommuting": True, "locations": []}),
        FETCHED,
    )
    assert created_only.posted_confidence is PostedConfidence.APPROX
    assert created_only.remote_hint is RemoteType.REMOTE
    assert created_only.locations_raw == ("Aspropyrgos, Greece",)  # falls back to city/state/country
    assert WorkableConnector().board_url("acme", {}) == "https://apply.workable.com/acme/"


def test_workable_follows_the_redirect_to_apply_only(ctx: AppContext) -> None:
    """The legacy endpoint 302s to apply.workable.com (observed live); other redirects are refused."""
    watch(ctx, "workable")
    router = (
        Router()
        .add(LEGACY, _redirect(f"{WIDGET}?details=true"))
        .add(WIDGET, fixture_response("workable", "board_basic"))
    )
    (run,) = run_refresh(ctx, router).runs
    assert (run.status, run.new, run.http_calls) == ("ok", 3, 2)
    with ctx.session_factory() as session:
        refs = set(session.scalars(select(Posting.ats_ref)))
    assert "workable:C5803F4090" in refs
    evil = Router().add(LEGACY, _redirect("https://evil.example/steal"))
    (run,) = run_refresh(ctx, evil).runs
    assert run.status == "failed" and "unexpected" in (run.error or "")


def test_AT_SRC_02_03_04_workable(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03 retries; AT-SRC-04 rate limiting; 404 and empty boards."""
    watch(ctx, "workable")
    router = Router().add(LEGACY, fixture_response("workable", "board_basic"))
    assert run_refresh(ctx, router).runs[0].new == 3
    frozen_clock.advance(timedelta(hours=6))
    again = run_refresh(ctx, router).runs[0]
    assert (again.new, again.updated) == (0, 0)
    failing = Router().add(LEGACY, status_response(500))
    assert run_refresh(ctx, failing, FakeTime()).runs[0].status == "failed"
    assert failing.count(LEGACY) == 4
    assert (
        run_refresh(ctx, Router().add(LEGACY, status_response(429, {"Retry-After": "3600"}))).runs[0].status
        == "rate_limited"
    )
    frozen_clock.advance(timedelta(hours=2))
    assert (
        run_refresh(ctx, Router().add(LEGACY, fixture_response("workable", "empty_board"))).runs[0].fetched
        == 0
    )
    (run,) = run_refresh(ctx, Router().add(LEGACY, status_response(404))).runs
    assert run.status == "failed" and "no account" in (run.error or "")
    frozen_clock.advance(timedelta(days=8))
    (run,) = run_refresh(ctx, Router().add(LEGACY, status_response(200, body={"oops": 1}))).runs
    assert run.status == "failed" and "jobs" in (run.error or "")


# ---------------------------------------------------------------- JSON-LD careers pages


def _careers_router() -> Router:
    return (
        Router()
        .add(CAREERS, fixture_response("jsonld", "careers_page"))
        .add(
            "https://careers.initech.example.com/jobs/senior-copywriter",
            fixture_response("jsonld", "careers_page"),
        )
        .add(
            "https://careers.initech.example.com/jobs/ux-writer", fixture_response("jsonld", "job_page_graph")
        )
    )


def _watch_careers(ctx: AppContext) -> None:
    watch(ctx, "jsonld", CAREERS, "Initech", meta={"careers_url": CAREERS})


def test_AT_SRC_01_parse_jsonld(ctx: AppContext) -> None:
    """AT-SRC-01: datePosted exact, validThrough kept, structured salary, TELECOMMUTE -> remote."""
    _watch_careers(ctx)
    (run,) = run_refresh(ctx, _careers_router(), resolver=public_resolver).runs
    assert (run.status, run.fetched) == ("ok", 2)
    with ctx.session_factory() as session:
        jobs = {j.title: j for j in session.scalars(select(Job))}
        postings = {p.title: p for p in session.scalars(select(Posting))}
    senior = jobs["Senior Copywriter"]
    assert (senior.best_posted_at, senior.posted_confidence) == (datetime(2026, 12, 1, tzinfo=UTC), "exact")
    assert (senior.salary_annual_min, senior.salary_annual_max, senior.salary_origin) == (
        70000,
        90000,
        "structured",
    )
    assert senior.location_text == "Austin, TX"
    assert "<script" not in senior.description_html and "<strong>Initech</strong>" in senior.description_html
    assert postings["Senior Copywriter"].source_job_id == "careers.initech.example.com:INI-100"
    ux = jobs["UX Writer"]
    assert ux.remote_type == "remote" and ux.employment_type == "part_time"
    assert (ux.salary_min, ux.salary_period, ux.salary_annual_min) == (45, "hour", 45 * 2080)
    # A bare date is the end of that day, wherever in the US that is last (P-071).
    assert postings["UX Writer"].valid_through == datetime(2026, 12, 1, 9, 59, 59, tzinfo=UTC)
    assert JsonLdConnector().board_url(CAREERS, {"careers_url": CAREERS}) == CAREERS


def test_AT_SRC_05_jsonld_follows_same_site_job_links_only(ctx: AppContext) -> None:
    """AT-SRC-05 (page following): job pages on the same site are read; other sites never are."""
    _watch_careers(ctx)
    router = _careers_router()
    run_refresh(ctx, router, resolver=public_resolver)
    hosts = {r.url.host for r in router.requests}
    assert hosts == {"careers.initech.example.com"}
    assert not [r for r in router.requests if r.url.path == "/about"]


def test_AT_SRC_02_03_04_jsonld(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03/04: careers page failures fail the target cleanly."""
    _watch_careers(ctx)
    run_refresh(ctx, _careers_router(), resolver=public_resolver)
    frozen_clock.advance(timedelta(hours=6))
    again = run_refresh(ctx, _careers_router(), resolver=public_resolver).runs[0]
    assert (again.new, again.updated) == (0, 0)
    (run,) = run_refresh(ctx, Router().add(CAREERS, status_response(503)), resolver=public_resolver).runs
    assert run.status == "failed" and "503" in (run.error or "")
    (run,) = run_refresh(ctx, Router().add(CAREERS, status_response(404)), resolver=public_resolver).runs
    assert run.status == "failed" and "gone" in (run.error or "")


def test_jsonld_careers_url_is_ssrf_guarded(ctx: AppContext) -> None:
    """A careers URL that resolves to a private address is never fetched (AT-SEC-04 in the connector)."""
    _watch_careers(ctx)
    router = _careers_router()
    (run,) = run_refresh(ctx, router, resolver=lambda host, port: ["10.0.0.7"]).runs
    assert run.status == "failed" and "private" in (run.error or "")
    assert router.requests == []


def test_jsonld_normalize_edge_shapes() -> None:
    connector = JsonLdConnector()
    item = {
        "@type": "JobPosting",
        "title": "Editor",
        "url": "https://acme.example.com/jobs/1",
        "hiringOrganization": {"name": "Acme"},
        "jobLocation": [
            {
                "address": {
                    "addressLocality": "Boston",
                    "addressRegion": "MA",
                    "addressCountry": {"name": "US"},
                }
            }
        ],
        "baseSalary": {"currency": "USD", "value": {"value": "oops"}},
        "_page_url": "https://acme.example.com/jobs/1",
    }
    posting = connector.normalize(RawPosting(item), FETCHED)
    assert posting.locations_raw == ("Boston, MA, US",)
    assert posting.salary_origin is None
    assert posting.posted_claim_at is None
    site, _, key = posting.source_job_id.partition(":")
    assert site == "acme.example.com" and len(key) == 24  # hash of url + title without an identifier
