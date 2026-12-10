"""Lever connector contract tests (recorded fixtures, no network). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.lever import LeverConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, fixture_body, fixture_response, run_refresh, status_response, watch

GLOBAL = "https://api.lever.co/v0/postings/acme"
EU = "https://api.eu.lever.co/v0/postings/acme"
GLOBEX = "https://api.lever.co/v0/postings/globex"


def test_AT_SRC_01_parse_lever() -> None:
    """AT-SRC-01: the recorded board yields 4 postings; createdAt (epoch ms) is exact."""
    connector = LeverConnector()
    items = fixture_body("lever", "board_basic")
    postings = [
        connector.normalize(RawPosting(data=item), datetime(2026, 12, 9, tzinfo=UTC)) for item in items
    ]
    assert len(postings) == 4
    first = postings[0]
    assert first.source_job_id == "6ed76ce8-4156-4b60-b120-403538bd66cd"
    assert first.title == "Administrative Business Partner"
    assert first.url == "https://jobs.lever.co/acme/6ed76ce8-4156-4b60-b120-403538bd66cd"
    assert first.direct_url == first.url
    assert first.apply_url is not None and first.apply_url.endswith("/apply")
    assert first.locations_raw == ("Singapore, Singapore",)
    assert first.remote_hint is RemoteType.HYBRID
    assert first.employment_type_raw == "Full-time"
    assert first.posted_claim_at == datetime.fromtimestamp(1786469891.368, UTC)
    assert first.posted_confidence is PostedConfidence.EXACT
    assert first.department == "Administrative"
    assert "<h3>What We Value</h3>" in first.description_html
    assert postings[1].remote_hint is RemoteType.ONSITE
    assert postings[2].remote_hint is RemoteType.REMOTE
    assert connector.board_url("acme", {}) == "https://jobs.lever.co/acme"
    assert connector.board_url("acme", {"region": "eu"}) == "https://jobs.eu.lever.co/acme"


def test_lever_structured_salary_and_missing_date(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """salaryRange is structured (hourly here); a missing createdAt falls back to first seen."""
    watch(ctx, "lever")
    run_refresh(ctx, Router().add(GLOBAL, fixture_response("lever", "salary_and_missing_date")))
    with ctx.session_factory() as session:
        jobs = {p.source_job_id: session.get(Job, p.job_id) for p in session.scalars(select(Posting))}
    copywriter = jobs["11111111-1111-4111-8111-111111111111"]
    assert copywriter is not None
    assert (copywriter.salary_min, copywriter.salary_max, copywriter.salary_period) == (55, 70, "hour")
    assert copywriter.salary_annual_min == 55 * 2080
    assert copywriter.salary_origin == SalaryOrigin.STRUCTURED.value
    assert copywriter.employment_type == "contract"
    assert (copywriter.remote_type, copywriter.remote_scope) == ("remote", "us")
    undated = jobs["22222222-2222-4222-8222-222222222222"]
    assert undated is not None
    assert (undated.posted_confidence, undated.best_posted_at) == ("lower_bound", frozen_clock.now())


def test_AT_SRC_02_idempotent_lever(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02: second ingest of the same fixture changes nothing."""
    watch(ctx, "lever")
    router = Router().add(GLOBAL, fixture_response("lever", "board_basic"))
    assert run_refresh(ctx, router).runs[0].new == 4
    frozen_clock.advance(timedelta(hours=6))
    (run,) = run_refresh(ctx, router).runs
    assert (run.new, run.updated) == (0, 0)


def test_AT_SRC_03_retries_lever(ctx: AppContext) -> None:
    """AT-SRC-03: a failing board is retried 3 times and fails alone; another board still completes."""
    watch(ctx, "lever", "acme", "Acme")
    watch(ctx, "lever", "globex", "Globex")
    router = Router().add(GLOBAL, status_response(503)).add(GLOBEX, fixture_response("lever", "board_basic"))
    fake_time = FakeTime()
    runs = {run.target: run for run in run_refresh(ctx, router, fake_time).runs}
    assert runs["acme"].status == "failed"
    assert router.count(GLOBAL) == 4
    assert runs["globex"].status == "ok"


def test_AT_SRC_04_rate_limit_lever(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-04: short Retry-After is waited out; a long one rate-limits the source."""
    watch(ctx, "lever")
    fake_time = FakeTime()
    router = Router().add(
        GLOBAL, status_response(429, {"Retry-After": "30"}), fixture_response("lever", "board_basic")
    )
    assert run_refresh(ctx, router, fake_time).runs[0].status == "ok"
    assert 30.0 in fake_time.sleeps
    router = Router().add(GLOBAL, status_response(429, {"Retry-After": "3600"}))
    assert run_refresh(ctx, router).runs[0].status == "rate_limited"
    frozen_clock.advance(timedelta(minutes=5))
    assert run_refresh(ctx, router).runs[0].status == "skipped"


def test_AT_SRC_06_lever_eu_fallback(ctx: AppContext) -> None:
    """AT-SRC-06: the global host 404s, the EU host has the board -> success and region=eu stored."""
    watch(ctx, "lever")
    router = (
        Router()
        .add(GLOBAL, fixture_response("lever", "not_found_404"))
        .add(EU, fixture_response("lever", "board_basic"))
    )
    (run,) = run_refresh(ctx, router).runs
    assert (run.status, run.new, run.http_calls) == ("ok", 4, 2)
    with ctx.session_factory() as session:
        company = session.scalars(select(Company)).one()
        assert company.ats_meta["region"] == "eu" and "complete_fetch_at" in company.ats_meta
    run_refresh(ctx, router)
    assert router.count(GLOBAL) == 1  # the next refresh goes straight to the EU host
    assert router.count(EU) == 2


def test_lever_missing_everywhere_is_not_found(ctx: AppContext) -> None:
    watch(ctx, "lever")
    router = (
        Router()
        .add(GLOBAL, fixture_response("lever", "not_found_404"))
        .add(EU, fixture_response("lever", "not_found_404"))
    )
    (run,) = run_refresh(ctx, router).runs
    assert run.status == "failed"
    assert "global or EU" in (run.error or "")
    with ctx.session_factory() as session:
        assert session.scalars(select(Company)).one().last_check_status == "not_found"


def test_lever_bad_shapes_fail_cleanly(ctx: AppContext) -> None:
    watch(ctx, "lever")
    (run,) = run_refresh(ctx, Router().add(GLOBAL, status_response(200, body={"not": "a list"}))).runs
    assert run.status == "failed" and "list" in (run.error or "")
    (run,) = run_refresh(ctx, Router().add(GLOBAL, status_response(401))).runs
    assert run.status == "failed" and "HTTP 401" in (run.error or "")
