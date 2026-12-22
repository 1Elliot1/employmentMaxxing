"""Adzuna and USAJOBS contract tests (synthetic fixtures: both need keys). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.api.adzuna import AdzunaConnector
from employmentmaxxing.connectors.api.usajobs import UsaJobsConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.ingest.orchestrator import cooldown_until
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, fixture_body, fixture_response, run_refresh, status_response

ADZUNA = "https://api.adzuna.com/v1/api/jobs/us/search/1"
USAJOBS = "https://data.usajobs.gov/api/search"
FETCHED = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
CANARY_KEY = "canary-secret-key-0000"
EMAIL = "tester@example.com"

PROFILE = """
profiles:
  - id: writing
    name: Writing
    title_any: [copywriter]
    locations: [{locations}]
    remote_scope: us
    sources:
      api_queries: [{queries}]
      usajobs_category_codes: [{codes}]
"""


def use_profile(
    ctx: AppContext, queries: str = "copywriter", locations: str = '"Remote (US)"', codes: str = ""
) -> None:
    ctx.paths.role_profiles_path.write_text(
        PROFILE.format(queries=queries, locations=locations, codes=codes), encoding="utf-8"
    )


def with_keys(ctx: AppContext) -> None:
    ctx.secrets.update(
        {"ADZUNA_APP_ID": "test-app-id", "ADZUNA_APP_KEY": CANARY_KEY, "USAJOBS_API_KEY": CANARY_KEY}
    )
    ctx.contact_email = EMAIL


def by_query(**responders: object) -> object:
    """Pick a responder by the `what` (Adzuna) or `Keyword` (USAJOBS) parameter."""

    def respond(request: httpx.Request) -> httpx.Response:
        term = request.url.params.get("what") or request.url.params.get("Keyword") or ""
        return responders.get(term.replace(" ", "_"), responders["default"])(request)  # type: ignore[operator]

    return respond


# ---------------------------------------------------------------- Adzuna


def test_AT_SRC_01_parse_adzuna() -> None:
    """AT-SRC-01: 3 results; titles lose highlight tags; approx dates; predicted salary stays predicted."""
    results = fixture_body("adzuna", "search_basic")["results"]
    postings = [AdzunaConnector().normalize(RawPosting(item), FETCHED) for item in results]
    assert len(postings) == 3
    first, second, third = postings
    assert (first.source_job_id, first.title, first.company_name) == (
        "4900000001",
        "Senior Copywriter",
        "Globex",
    )
    assert first.url == "https://www.adzuna.com/land/ad/4900000001?se=x&v=y" and first.direct_url is None
    assert first.locations_raw == ("New York City, NY",)
    assert first.posted_claim_at == datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
    assert first.posted_confidence is PostedConfidence.APPROX
    assert (first.salary_min, first.salary_max, first.salary_origin) == (
        85000,
        95000,
        SalaryOrigin.STRUCTURED,
    )
    assert first.employment_type_raw == "full_time"
    assert second.salary_origin is SalaryOrigin.PREDICTED and second.remote_hint is RemoteType.REMOTE
    assert second.locations_raw == ("US",) and second.employment_type_raw == "part_time"
    assert third.locations_raw == ("Austin, TX",) and third.employment_type_raw == "contract"
    assert third.salary_min is None and third.salary_origin is None
    assert AdzunaConnector.policy.provides_full_description is False


def test_AT_SRC_02_adzuna_end_to_end_and_idempotent(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-01/02: a query run stores 3 jobs with the right request; re-ingesting changes nothing."""
    use_profile(ctx, locations='"Remote (US)", "New York, NY"')
    with_keys(ctx)
    router = Router().add(ADZUNA, fixture_response("adzuna", "search_basic"))
    report = run_refresh(ctx, router, sources=["adzuna"])
    assert [(r.target, r.status, r.new) for r in report.runs] == [
        ("copywriter", "ok", 3),
        ("copywriter @ New York, NY", "ok", 0),
    ]
    params = [dict(r.url.params) for r in router.requests]
    assert params[0]["what"] == "copywriter" and "where" not in params[0]
    assert params[1]["where"] == "New York, NY"
    assert params[0]["sort_by"] == "date" and params[0]["max_days_old"] == "14"
    assert params[0]["results_per_page"] == "50" and params[0]["app_key"] == CANARY_KEY
    with ctx.session_factory() as session:
        jobs = session.scalars(select(Job).order_by(Job.title)).all()
        assert [j.title for j in jobs] == ["Content Writer (Remote)", "Copy Editor", "Senior Copywriter"]
        predicted = next(j for j in jobs if j.title.startswith("Content"))
        assert predicted.salary_origin == "predicted" and predicted.verified is False
        hashes = {p.source_job_id: p.content_hash for p in session.scalars(select(Posting))}
    frozen_clock.advance(timedelta(hours=8))
    again = run_refresh(
        ctx, Router().add(ADZUNA, fixture_response("adzuna", "search_basic")), sources=["adzuna"]
    )
    assert [(r.new, r.updated) for r in again.runs] == [(0, 0), (0, 0)]
    with ctx.session_factory() as session:
        assert {p.source_job_id: p.content_hash for p in session.scalars(select(Posting))} == hashes


def test_AT_SRC_03_adzuna_500_retries_then_other_targets_continue(ctx: AppContext) -> None:
    """AT-SRC-03: a 500 is retried 3 times (backoff 1, 2, 4 s), that target fails, the next one completes."""
    use_profile(ctx, queries='copywriter, "content writer"')
    with_keys(ctx)
    router = Router().add(
        ADZUNA, by_query(copywriter=status_response(500), default=fixture_response("adzuna", "search_basic"))
    )
    fake = FakeTime()
    runs = {r.target: r for r in run_refresh(ctx, router, fake, sources=["adzuna"]).runs}
    assert runs["copywriter"].status == "failed" and runs["copywriter"].http_calls == 4
    assert runs["content writer"].status == "ok" and runs["content writer"].new == 3
    assert [s for s in fake.sleeps if s >= 1] == [1.0, 2.0, 4.0]  # plus 0.25 s host spacing


def test_AT_SRC_04_adzuna_rate_limits(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-04: Retry-After 30 is waited out; Retry-After 3600 sets a cooldown the next refresh respects."""
    use_profile(ctx)
    with_keys(ctx)
    fake = FakeTime()
    router = Router().add(
        ADZUNA, status_response(429, {"Retry-After": "30"}), fixture_response("adzuna", "search_basic")
    )
    (run,) = run_refresh(ctx, router, fake, sources=["adzuna"]).runs
    assert run.status == "ok" and fake.sleeps == [30.0]
    frozen_clock.advance(timedelta(days=1))
    limited = Router().add(ADZUNA, status_response(429, {"Retry-After": "3600"}))
    (run,) = run_refresh(ctx, limited, sources=["adzuna"]).runs
    assert run.status == "rate_limited" and limited.count(ADZUNA) == 1
    with ctx.session_factory() as session:
        assert cooldown_until(session, "adzuna") == frozen_clock.now() + timedelta(hours=1)
    frozen_clock.advance(timedelta(minutes=30))
    (skipped,) = run_refresh(ctx, Router(), sources=["adzuna"]).runs
    assert skipped.status == "skipped" and "rate limited until" in (skipped.error or "")


def test_AT_SRC_08_adzuna_budget_of_3_stops_the_4th_call(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-08: budget 3/day -> 3 calls, the 4th target is skipped (budget); the next refresh rotates."""
    use_profile(ctx, queries="alpha, beta, gamma, delta, epsilon")
    with_keys(ctx)
    ctx.settings = replace(ctx.settings, budgets={"adzuna_per_day": 3})
    router = Router().add(ADZUNA, fixture_response("adzuna", "search_basic"))
    report = run_refresh(ctx, router, sources=["adzuna"])
    assert [(r.target, r.status) for r in report.runs] == [
        ("alpha", "ok"),
        ("beta", "ok"),
        ("gamma", "ok"),
        ("delta", "skipped"),
        ("epsilon", "skipped"),
    ]
    assert router.count(ADZUNA) == 3 and (report.runs[3].error or "").startswith("budget")
    frozen_clock.advance(timedelta(days=1))
    router = Router().add(ADZUNA, fixture_response("adzuna", "search_basic"))
    report = run_refresh(ctx, router, sources=["adzuna"])
    assert [r.target for r in report.runs if r.status == "ok"] == ["delta", "epsilon", "alpha"]


def test_adzuna_needs_keys(ctx: AppContext) -> None:
    """Without keys Adzuna is silently left out of a normal refresh, and explained when asked for."""
    use_profile(ctx)
    assert run_refresh(ctx, Router(), connectors={"adzuna": AdzunaConnector}).runs == []
    (run,) = run_refresh(ctx, Router(), sources=["adzuna"]).runs
    assert run.status == "skipped" and "Adzuna app id and Adzuna app key" in (run.error or "")


def test_adzuna_category_and_bad_body(ctx: AppContext) -> None:
    ctx.paths.role_profiles_path.write_text(
        "profiles:\n  - id: w\n    name: W\n    title_any: [writer]\n"
        "    sources: {adzuna_category: pr-advertising-marketing-jobs}\n",
        encoding="utf-8",
    )
    with_keys(ctx)
    router = Router().add(ADZUNA, status_response(200, body={"oops": True}))
    (run,) = run_refresh(ctx, router, sources=["adzuna"]).runs
    assert run.status == "failed" and "results" in (run.error or "")
    assert router.requests[0].url.params["category"] == "pr-advertising-marketing-jobs"
    assert router.requests[0].url.params["what"] == "writer"


# ---------------------------------------------------------------- USAJOBS


def test_AT_SRC_01_parse_usajobs() -> None:
    """AT-SRC-01: exact PublicationStartDate, close date, hourly pay, remote flag, agency as company."""
    items = fixture_body("usajobs", "search_basic")["SearchResult"]["SearchResultItems"]
    first, second = (UsaJobsConnector().normalize(RawPosting(item), FETCHED) for item in items)
    assert (first.source_job_id, first.title, first.company_name) == (
        "800000001",
        "Writer-Editor",
        "Department of Examples",
    )
    assert first.posted_claim_at == datetime(2026, 12, 2, tzinfo=UTC)
    assert first.posted_confidence is PostedConfidence.EXACT
    # "2026-12-16T23:59:59.9970" is Washington time, five hours behind UTC in December (P-071).
    assert first.valid_through == datetime(2026, 12, 17, 4, 59, 59, 997000, tzinfo=UTC)
    assert first.locations_raw == ("Washington, District of Columbia",)
    assert (first.salary_min, first.salary_max, first.salary_period) == (86962.0, 113047.0, "Per Year")
    assert first.direct_url == first.url == "https://www.usajobs.gov/job/800000001"
    assert first.employment_type_raw == "Full-time" and "<p>" in first.description_html
    assert second.remote_hint is RemoteType.REMOTE and second.locations_raw == ("Remote - US",)
    assert second.salary_period == "Per Hour"
    assert UsaJobsConnector.tier == 1


def test_AT_SRC_09_usajobs_headers_and_key_never_logged(
    ctx: AppContext, caplog: pytest.LogCaptureFixture, frozen_clock: FrozenClock
) -> None:
    """AT-SRC-09: Host, User-Agent (email) and Authorization-Key are sent; the key is in no log."""
    caplog.set_level(logging.DEBUG, logger="employmentmaxxing")
    use_profile(ctx, codes='"1082", "1035"')
    with_keys(ctx)
    router = Router().add(USAJOBS, fixture_response("usajobs", "search_basic"))
    (run,) = run_refresh(ctx, router, sources=["usajobs"]).runs
    assert (run.status, run.new) == ("ok", 2)
    request = router.requests[0]
    assert request.headers["Host"] == "data.usajobs.gov"
    assert request.headers["User-Agent"] == EMAIL
    assert request.headers["Authorization-Key"] == CANARY_KEY
    assert request.url.params["JobCategoryCode"] == "1082;1035" and request.url.params["DatePosted"] == "14"
    assert "Keyword" not in request.url.params
    logged = [json.dumps(record.__dict__, default=str) for record in caplog.records]
    assert logged and not any(CANARY_KEY in line for line in logged)
    for log_file in Path(ctx.paths.logs_dir).glob("*.log*"):
        assert CANARY_KEY not in log_file.read_text(encoding="utf-8")
    with ctx.session_factory() as session:
        job = session.scalars(select(Job).where(Job.title == "Writer-Editor")).one()
        assert job.verified is True and job.posted_confidence == "exact"
        assert CANARY_KEY not in json.dumps([p.raw for p in session.scalars(select(Posting))])
    # Re-ingesting is a no-op (AT-SRC-02).
    frozen_clock.advance(timedelta(hours=2))
    (again,) = run_refresh(
        ctx, Router().add(USAJOBS, fixture_response("usajobs", "search_basic")), sources=["usajobs"]
    ).runs
    assert (again.new, again.updated) == (0, 0)


def test_AT_SRC_03_04_usajobs_errors(ctx: AppContext) -> None:
    """AT-SRC-03/04: 503s are retried then fail; a refused key is a clear failure; 429 long -> cooldown."""
    use_profile(ctx, codes='"1082"')
    with_keys(ctx)
    failing = Router().add(USAJOBS, status_response(503))
    (run,) = run_refresh(ctx, failing, FakeTime(), sources=["usajobs"]).runs
    assert run.status == "failed" and failing.count(USAJOBS) == 4
    (run,) = run_refresh(ctx, Router().add(USAJOBS, status_response(401)), sources=["usajobs"]).runs
    assert run.status == "failed" and "refused" in (run.error or "")
    (run,) = run_refresh(
        ctx, Router().add(USAJOBS, status_response(429, {"Retry-After": "7200"})), sources=["usajobs"]
    ).runs
    assert run.status == "rate_limited"


def test_usajobs_keywords_paging_and_requirements(ctx: AppContext) -> None:
    """No series codes -> keyword searches; pages until SearchResultCountAll; email is required."""
    use_profile(ctx, queries="writer")
    ctx.secrets["USAJOBS_API_KEY"] = CANARY_KEY
    (skipped,) = run_refresh(ctx, Router(), sources=["usajobs"]).runs
    assert skipped.status == "skipped" and "contact email" in (skipped.error or "")
    ctx.contact_email = EMAIL
    page = fixture_body("usajobs", "search_basic")
    page["SearchResult"]["SearchResultCountAll"] = 150
    router = Router().add(USAJOBS, status_response(200, body=page))
    (run,) = run_refresh(ctx, router, sources=["usajobs"]).runs
    assert run.status == "ok" and run.fetched == 4
    assert [r.url.params["Page"] for r in router.requests] == ["1", "2"]
    assert router.requests[0].url.params["Keyword"] == "writer"


def test_usajobs_bad_shapes(ctx: AppContext) -> None:
    use_profile(ctx, codes='"1082"')
    with_keys(ctx)
    for body in ({"SearchResult": {"SearchResultItems": "nope"}}, ["not", "a", "dict"]):
        (run,) = run_refresh(
            ctx, Router().add(USAJOBS, status_response(200, body=body)), sources=["usajobs"]
        ).runs
        assert run.status == "failed"
