"""Ashby connector contract tests (recorded fixtures, no network). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.ashby import AshbyConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, fixture_body, fixture_response, run_refresh, status_response, watch

ACME = "https://api.ashbyhq.com/posting-api/job-board/acme"
GLOBEX = "https://api.ashbyhq.com/posting-api/job-board/globex"


def test_AT_SRC_01_parse_ashby() -> None:
    """AT-SRC-01: 4 listed jobs; publishedAt is exact; compensation is structured."""
    connector = AshbyConnector()
    jobs = fixture_body("ashby", "board_basic")["jobs"]
    postings = [connector.normalize(RawPosting(data=job), datetime(2026, 12, 9, tzinfo=UTC)) for job in jobs]
    assert len(postings) == 4
    first = postings[0]
    assert first.source_job_id == "34413f8d-26bf-4bbc-8ade-eb309a0e2245"
    assert first.title == "Software Engineer, Security, Cloud"
    assert first.url == "https://jobs.ashbyhq.com/acme/34413f8d-26bf-4bbc-8ade-eb309a0e2245"
    assert first.locations_raw == ("New York, NY (HQ)", "Remote (Canada)", "Remote (US)", "Miami, FL")
    assert first.remote_hint is RemoteType.HYBRID
    assert first.employment_type_raw == "FullTime"
    assert first.posted_claim_at == datetime(2026, 4, 7, 17, 12, 35, 753000, tzinfo=UTC)
    assert first.posted_confidence is PostedConfidence.EXACT
    assert (first.salary_min, first.salary_max, first.salary_currency, first.salary_period) == (
        211400,
        290600,
        "USD",
        "1 YEAR",
    )
    assert first.salary_origin is SalaryOrigin.STRUCTURED
    assert connector.board_url("acme", {}) == "https://jobs.ashbyhq.com/acme"


def test_ashby_end_to_end_locations_and_salary(ctx: AppContext) -> None:
    watch(ctx, "ashby")
    (run,) = run_refresh(ctx, Router().add(ACME, fixture_response("ashby", "board_basic"))).runs
    assert (run.status, run.new) == ("ok", 4)
    with ctx.session_factory() as session:
        job = session.scalars(
            select(Job).join(Posting).where(Posting.source_job_id.startswith("34413f8d"))
        ).one()
    assert job.remote_type == "remote"  # one of its locations is "Remote (US)"
    assert job.location_text == "Hybrid: New York, NY; Remote (CA); Remote (US); Hybrid: Miami, FL"
    assert (job.salary_annual_min, job.salary_annual_max, job.salary_origin) == (211400, 290600, "structured")
    assert job.employment_type == "full_time"


def test_ashby_unlisted_jobs_are_skipped_and_edge_shapes(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    watch(ctx, "ashby")
    (run,) = run_refresh(ctx, Router().add(ACME, fixture_response("ashby", "unlisted_and_edge"))).runs
    assert (run.fetched, run.new) == (2, 2)
    with ctx.session_factory() as session:
        jobs = {p.source_job_id: session.get(Job, p.job_id) for p in session.scalars(select(Posting))}
    assert "aaaaaaaa-0000-4000-8000-000000000001" not in jobs
    remote = jobs["aaaaaaaa-0000-4000-8000-000000000002"]
    assert remote is not None
    assert (remote.remote_type, remote.remote_scope, remote.employment_type) == ("remote", "us", "part_time")
    assert remote.salary_origin == "parsed"  # no compensation block, but the description states the range
    undated = jobs["aaaaaaaa-0000-4000-8000-000000000003"]
    assert undated is not None
    assert (undated.posted_confidence, undated.best_posted_at) == ("lower_bound", frozen_clock.now())


def test_AT_SRC_02_idempotent_ashby(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02: second ingest of the same fixture changes nothing."""
    watch(ctx, "ashby")
    router = Router().add(ACME, fixture_response("ashby", "board_basic"))
    run_refresh(ctx, router)
    frozen_clock.advance(timedelta(hours=6))
    (run,) = run_refresh(ctx, router).runs
    assert (run.new, run.updated) == (0, 0)


def test_AT_SRC_03_retries_ashby(ctx: AppContext) -> None:
    """AT-SRC-03: retried 3 times then failed; the other board completes."""
    watch(ctx, "ashby", "acme", "Acme")
    watch(ctx, "ashby", "globex", "Globex")
    router = Router().add(ACME, status_response(502)).add(GLOBEX, fixture_response("ashby", "board_basic"))
    runs = {run.target: run for run in run_refresh(ctx, router, FakeTime()).runs}
    assert runs["acme"].status == "failed"
    assert router.count(ACME) == 4
    assert runs["globex"].status == "ok"


def test_AT_SRC_04_rate_limit_ashby(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-04: Retry-After 30 waited; 3600 -> rate_limited, then skipped during the cooldown."""
    watch(ctx, "ashby")
    fake_time = FakeTime()
    router = Router().add(
        ACME, status_response(429, {"Retry-After": "30"}), fixture_response("ashby", "board_basic")
    )
    assert run_refresh(ctx, router, fake_time).runs[0].status == "ok"
    assert 30.0 in fake_time.sleeps
    router = Router().add(ACME, status_response(429, {"Retry-After": "3600"}))
    assert run_refresh(ctx, router).runs[0].status == "rate_limited"
    frozen_clock.advance(timedelta(minutes=30))
    assert run_refresh(ctx, router).runs[0].status == "skipped"


def test_ashby_not_found_and_bad_shapes(ctx: AppContext) -> None:
    watch(ctx, "ashby")
    (run,) = run_refresh(ctx, Router().add(ACME, fixture_response("ashby", "not_found_404"))).runs
    assert run.status == "failed"
    with ctx.session_factory() as session:
        company = session.scalars(select(Company)).one()
        company.last_check_status = "ok"
        session.commit()
    (run,) = run_refresh(ctx, Router().add(ACME, status_response(200, body={"jobs": "nope"}))).runs
    assert run.status == "failed" and "jobs" in (run.error or "")
