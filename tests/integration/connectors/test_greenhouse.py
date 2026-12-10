"""Greenhouse connector contract tests (recorded fixtures, no network). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.greenhouse import GreenhouseConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Company, Job, Posting, Setting, SourceRun
from employmentmaxxing.domain import PostedConfidence, RemoteType
from employmentmaxxing.ingest.orchestrator import Orchestrator, RefreshReport
from employmentmaxxing.runtime import AppContext
from emx_testing import (
    FakeTime,
    Router,
    add_company,
    ats_connectors,
    fixture_body,
    fixture_response,
    make_http,
    status_response,
)

ACME = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
GLOBEX = "https://boards-api.greenhouse.io/v1/boards/globex/jobs"


def _refresh(ctx: AppContext, router: Router, fake_time: FakeTime | None = None) -> RefreshReport:
    async def go() -> RefreshReport:
        http = make_http(router, ctx.clock, fake_time)
        try:
            return await Orchestrator(ctx, http, connectors=ats_connectors()).refresh()
        finally:
            await http.aclose()

    return asyncio.run(go())


def _watch(ctx: AppContext, slug: str = "acme", name: str = "Acme") -> None:
    with ctx.session_factory() as session:
        add_company(session, name=name, ats_type="greenhouse", slug=slug, now=ctx.clock.now())


def test_AT_SRC_01_parse_greenhouse() -> None:
    """AT-SRC-01: the recorded board yields 4 postings with the documented fields and an exact date."""
    connector = GreenhouseConnector()
    jobs = fixture_body("greenhouse", "board_basic")["jobs"]
    postings = [connector.normalize(RawPosting(data=job), datetime(2026, 12, 9, tzinfo=UTC)) for job in jobs]
    assert len(postings) == 4
    first = postings[0]
    assert first.source == "greenhouse"
    assert first.source_job_id == "8365363"
    assert first.title == "Account Executive (Hotels)"
    assert first.company_name == "Acme"
    assert first.url == "https://careers.acme.com/positions/8365363?gh_jid=8365363"
    assert first.direct_url == first.url
    assert first.locations_raw == ("Barcelona, Spain",)
    assert first.remote_hint is RemoteType.HYBRID  # "Workplace Type" metadata
    assert first.posted_claim_at == datetime(2026, 11, 10, 9, 49, 33, tzinfo=UTC)
    assert first.posted_confidence is PostedConfidence.EXACT
    assert first.posted_claim_text == "2026-11-10T04:49:33-05:00"
    assert first.salary_min is None and first.salary_origin is None
    assert first.description_html.startswith("<div")  # entity-escaped content was unescaped
    assert postings[1].remote_hint is RemoteType.REMOTE


def test_AT_SRC_01_greenhouse_end_to_end_and_board_url(ctx: AppContext) -> None:
    """AT-SRC-01: a refresh stores one job per posting with the board's company and attribution URL."""
    _watch(ctx)
    report = _refresh(ctx, Router().add(ACME, fixture_response("greenhouse", "board_basic")))
    (run,) = report.runs
    assert (run.status, run.fetched, run.new, run.http_calls) == ("ok", 4, 4, 1)
    with ctx.session_factory() as session:
        jobs = session.scalars(select(Job).order_by(Job.id)).all()
        assert len(jobs) == 4
        assert all(job.verified for job in jobs)
        barcelona = jobs[0]
        assert barcelona.company_name == "Acme"
        assert barcelona.posted_confidence == "exact"
        assert barcelona.locations[0]["country"] == "ES"
        assert barcelona.remote_type == "hybrid"
        company = session.scalars(select(Company)).one()
        assert company.last_check_status == "ok"
    assert GreenhouseConnector().board_url("acme", {}) == "https://boards.greenhouse.io/acme"


def test_AT_SRC_02_idempotent_greenhouse(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02: re-ingesting the same fixture -> 0 new, 0 updated, unchanged content_hash and updated_at."""
    _watch(ctx)
    router = Router().add(ACME, fixture_response("greenhouse", "board_basic"))
    _refresh(ctx, router)
    with ctx.session_factory() as session:
        before = {p.source_job_id: (p.content_hash, p.job_id) for p in session.scalars(select(Posting))}
        updated_before = {j.id: j.updated_at for j in session.scalars(select(Job))}
    frozen_clock.advance(timedelta(hours=6))
    (run,) = _refresh(ctx, router).runs
    assert (run.status, run.new, run.updated) == ("ok", 0, 0)
    with ctx.session_factory() as session:
        after = {p.source_job_id: (p.content_hash, p.job_id) for p in session.scalars(select(Posting))}
        assert after == before
        assert {j.id: j.updated_at for j in session.scalars(select(Job))} == updated_before
        assert {j.last_seen_at for j in session.scalars(select(Job))} == {frozen_clock.now()}
        assert session.scalar(select(SourceRun.new).order_by(SourceRun.id.desc()).limit(1)) == 0


def test_AT_SRC_03_retries_greenhouse(ctx: AppContext) -> None:
    """AT-SRC-03: HTTP 500 is retried 3 times (1 s, 2 s, 4 s), then the target fails; others complete."""
    _watch(ctx, "acme", "Acme")
    _watch(ctx, "globex", "Globex")
    router = (
        Router().add(ACME, status_response(500)).add(GLOBEX, fixture_response("greenhouse", "board_basic"))
    )
    fake_time = FakeTime()
    report = _refresh(ctx, router, fake_time)
    by_target = {run.target: run for run in report.runs}
    assert by_target["acme"].status == "failed"
    assert "HTTP 500 after 4 tries" in (by_target["acme"].error or "")
    assert by_target["acme"].http_calls == 4
    assert router.count(ACME) == 4
    assert [s for s in fake_time.sleeps if s >= 1] == [1.0, 2.0, 4.0]
    assert by_target["globex"].status == "ok"
    assert by_target["globex"].new == 4


def test_AT_SRC_03_transport_errors_are_retried_then_fail(ctx: AppContext) -> None:
    import httpx

    from emx_testing import raising

    _watch(ctx)
    router = Router().add(ACME, raising(httpx.ConnectTimeout("slow")), raising(httpx.ConnectError("refused")))
    (run,) = _refresh(ctx, router).runs
    assert run.status == "failed"
    assert "connection error" in (run.error or "")
    assert router.count(ACME) == 4


def test_AT_SRC_04_rate_limit_greenhouse(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-04: Retry-After 30 -> wait 30 s and retry; Retry-After 3600 -> cooldown, later refresh skips."""
    _watch(ctx)
    router = Router().add(
        ACME, status_response(429, {"Retry-After": "30"}), fixture_response("greenhouse", "board_basic")
    )
    fake_time = FakeTime()
    (run,) = _refresh(ctx, router, fake_time).runs
    assert run.status == "ok"
    assert 30.0 in fake_time.sleeps
    assert router.count(ACME) == 2

    router = Router().add(ACME, status_response(429, {"Retry-After": "3600"}))
    fake_time = FakeTime()
    (run,) = _refresh(ctx, router, fake_time).runs
    assert run.status == "rate_limited"
    assert not [s for s in fake_time.sleeps if s >= 1]  # no waiting for an hour
    with ctx.session_factory() as session:
        cooldown = session.get(Setting, "cooldown:greenhouse")
        assert cooldown is not None
        assert datetime.fromisoformat(cooldown.value) == frozen_clock.now() + timedelta(hours=1)

    frozen_clock.advance(timedelta(minutes=10))
    (skipped,) = _refresh(ctx, router).runs
    assert skipped.status == "skipped"
    assert "rate limited until" in (skipped.error or "")
    assert router.count(ACME) == 1  # the cooling-down source wasn't called again
    frozen_clock.advance(timedelta(hours=1))
    recovered = Router().add(ACME, fixture_response("greenhouse", "board_basic"))
    assert _refresh(ctx, recovered).runs[0].status == "ok"


def test_AT_SRC_07_sanitize_greenhouse(ctx: AppContext) -> None:
    """AT-SRC-07: entity-escaped content is unescaped and sanitized (no script/on*/javascript:)."""
    _watch(ctx)
    _refresh(ctx, Router().add(ACME, fixture_response("greenhouse", "description_xss")))
    with ctx.session_factory() as session:
        job = session.scalars(select(Job).join(Posting).where(Posting.source_job_id == "1001")).one()
    html = job.description_html.lower()
    assert "<strong>great</strong>" in html
    for bad in ("<script", "onerror", "onclick", "javascript:", "style=", "<iframe", "&lt;"):
        assert bad not in html
    assert job.normalized_title == "senior copywriter"
    assert (job.salary_min, job.salary_max, job.salary_origin) == (60000, 75000, "parsed")
    assert job.employment_type == "full_time"
    assert job.remote_type == "remote"
    assert job.remote_scope == "us"


def test_posted_confidence_greenhouse(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """first_published: exact; only updated_at: approx; no date: first seen, lower bound (AT-DATE-04)."""
    frozen_clock.set(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))  # after the fixture's recording time
    _watch(ctx)
    _refresh(ctx, Router().add(ACME, fixture_response("greenhouse", "description_xss")))
    with ctx.session_factory() as session:
        jobs = {p.source_job_id: session.get(Job, p.job_id) for p in session.scalars(select(Posting))}
    assert jobs["1001"] is not None and jobs["1001"].posted_confidence == "exact"
    assert jobs["1002"] is not None and jobs["1002"].posted_confidence == "approx"
    no_date = jobs["1003"]
    assert no_date is not None
    assert (no_date.posted_confidence, no_date.best_posted_at) == ("lower_bound", frozen_clock.now())


def test_greenhouse_unknown_board_is_not_found_and_retried_after_7_days(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    _watch(ctx)
    router = Router().add(ACME, fixture_response("greenhouse", "not_found_404"))
    (run,) = _refresh(ctx, router).runs
    assert run.status == "failed"
    with ctx.session_factory() as session:
        assert session.scalars(select(Company)).one().last_check_status == "not_found"
    frozen_clock.advance(timedelta(days=1))
    (skipped,) = _refresh(ctx, router).runs
    assert skipped.status == "skipped"
    assert router.count(ACME) == 1
    frozen_clock.advance(timedelta(days=7))
    assert _refresh(ctx, router).runs[0].status == "failed"
    assert router.count(ACME) == 2


@pytest.mark.parametrize(
    "body",
    [{"no_jobs_key": True}, ["not", "a", "dict"]],
)
def test_greenhouse_bad_shapes_fail_cleanly(ctx: AppContext, body: object) -> None:
    _watch(ctx)
    (run,) = _refresh(ctx, Router().add(ACME, status_response(200, body=body))).runs
    assert run.status == "failed"
    assert "jobs" in (run.error or "")


def test_greenhouse_empty_board_and_odd_statuses(ctx: AppContext) -> None:
    _watch(ctx)
    (run,) = _refresh(ctx, Router().add(ACME, fixture_response("greenhouse", "empty_board"))).runs
    assert (run.status, run.fetched) == ("ok", 0)
    (run,) = _refresh(ctx, Router().add(ACME, status_response(403))).runs
    assert run.status == "failed" and "HTTP 403" in (run.error or "")
