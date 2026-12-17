"""Contract tests for the no-key keyword sources and feeds. docs/ACCEPTANCE.md §3.2.

Remotive, Himalayas, Jobicy and RemoteOK (recorded, anonymized fixtures), plus the shared
AT-SRC-02/03/04 checks for every source in SOURCES below (WWR, ProBlogger and Superpath included).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.api.himalayas import HimalayasConnector
from employmentmaxxing.connectors.api.jobicy import JobicyConnector
from employmentmaxxing.connectors.api.remoteok import RemoteOkConnector
from employmentmaxxing.connectors.api.remotive import RemotiveConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.ingest.orchestrator import cooldown_until
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, fixture_body, fixture_response, run_refresh, status_response

LATER = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)  # after every recorded publish time
PROFILE = """
profiles:
  - id: writing
    name: Writing
    title_any: [copywriter, content writer]
    locations: ["Remote (US)"]
    remote_scope: us
    sources:
      api_queries: [copywriter]
      remotive_categories: [writing]
      himalayas_queries: [copywriter]
      jobicy_industries: [copywriting]
      wwr_categories: [sales-and-marketing]
      problogger: true
"""

# source -> (endpoint, fixture source, fixture case, postings in the fixture)
SOURCES = {
    "remotive": ("https://remotive.com/api/remote-jobs", "remotive", "search_basic", 4),
    "himalayas": ("https://himalayas.app/jobs/api/search", "himalayas", "search_basic", 4),
    "jobicy": ("https://jobicy.com/api/v2/remote-jobs", "jobicy", "search_basic", 4),
    "remoteok": ("https://remoteok.com/api", "remoteok", "feed_basic", 3),
    "wwr": (
        "https://weworkremotely.com/categories/remote-sales-and-marketing-jobs.rss",
        "wwr",
        "feed_sales_marketing",
        4,
    ),
    "problogger": ("https://problogger.com/jobs/wpjobboard/xml/rss/", "problogger", "feed_basic", 4),
    "superpath": ("https://jobs.superpath.co/api/rss.xml", "superpath", "feed_basic", 6),
}


@pytest.fixture
def setup(ctx: AppContext, frozen_clock: FrozenClock) -> AppContext:
    frozen_clock.set(LATER)
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    # Superpath links employers' boards: discovery would fetch them too (tested in test_superpath.py).
    ctx.settings = replace(ctx.settings, auto_watch_discovered=False)
    return ctx


def ok_router(source: str) -> Router:
    url, fixture_source, case, _count = SOURCES[source]
    return Router().add(url, fixture_response(fixture_source, case))


# ---------------------------------------------------------------- shared contract


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_AT_SRC_02_idempotent(setup: AppContext, frozen_clock: FrozenClock, source: str) -> None:
    """AT-SRC-01/02: the fixture's postings are stored once; a second ingest changes nothing."""
    expected = SOURCES[source][3]
    (run,) = run_refresh(setup, ok_router(source), sources=[source]).runs
    assert (run.status, run.fetched, run.new) == ("ok", expected, expected)
    with setup.session_factory() as session:
        hashes = {p.source_job_id: p.content_hash for p in session.scalars(select(Posting))}
        updated = {j.id: j.updated_at for j in session.scalars(select(Job))}
    frozen_clock.advance(timedelta(hours=7))  # past every source's minimum interval
    (again,) = run_refresh(setup, ok_router(source), sources=[source]).runs
    assert (again.status, again.new, again.updated) == ("ok", 0, 0)
    with setup.session_factory() as session:
        assert {p.source_job_id: p.content_hash for p in session.scalars(select(Posting))} == hashes
        assert {j.id: j.updated_at for j in session.scalars(select(Job))} == updated


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_AT_SRC_03_retries_then_fails(setup: AppContext, source: str) -> None:
    """AT-SRC-03: HTTP 500 is retried 3 times with backoff, then the run fails cleanly."""
    url = SOURCES[source][0]
    router = Router().add(url, status_response(500))
    fake = FakeTime()
    (run,) = run_refresh(setup, router, fake, sources=[source]).runs
    assert run.status == "failed" and router.count(url) == 4
    assert [s for s in fake.sleeps if s >= 1] == [1.0, 2.0, 4.0]


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_AT_SRC_04_rate_limited(setup: AppContext, frozen_clock: FrozenClock, source: str) -> None:
    """AT-SRC-04: Retry-After 30 is waited; Retry-After 3600 -> rate_limited, cooldown, skipped next time."""
    url, fixture_source, case, _ = SOURCES[source]
    fake = FakeTime()
    router = Router().add(
        url, status_response(429, {"Retry-After": "30"}), fixture_response(fixture_source, case)
    )
    (run,) = run_refresh(setup, router, fake, sources=[source]).runs
    assert run.status == "ok" and 30.0 in fake.sleeps
    frozen_clock.advance(timedelta(days=1))
    (run,) = run_refresh(
        setup, Router().add(url, status_response(429, {"Retry-After": "3600"})), sources=[source]
    ).runs
    assert run.status == "rate_limited"
    with setup.session_factory() as session:
        assert cooldown_until(session, source) == frozen_clock.now() + timedelta(hours=1)
    (skipped,) = run_refresh(setup, Router(), sources=[source]).runs
    assert skipped.status == "skipped"


# ---------------------------------------------------------------- Remotive


def test_AT_SRC_01_parse_remotive() -> None:
    """AT-SRC-01: remote place from candidate_required_location; free-text salary parsed; approx date."""
    jobs = fixture_body("remotive", "search_basic")["jobs"]
    postings = [RemotiveConnector().normalize(RawPosting(job), LATER) for job in jobs]
    assert len(postings) == 4
    writer = next(p for p in postings if p.title == "Freelance Writer")
    assert writer.company_name == "Initech" and writer.source_job_id == "1185979"
    assert writer.url == "https://remotive.com/remote-jobs/writing/freelance-writer-1185979"
    assert writer.remote_hint is RemoteType.REMOTE and writer.locations_raw[0].startswith("Remote")
    assert writer.posted_confidence is PostedConfidence.APPROX
    assert writer.posted_claim_at == datetime(2026, 12, 4, 16, 53, 8, tzinfo=UTC)
    assert writer.employment_type_raw == "freelance" and writer.salary_origin is SalaryOrigin.PARSED
    assert all(p.salary_origin in (None, SalaryOrigin.PARSED) for p in postings)


def test_AT_SRC_13_remotive_fifth_call_refused(setup: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-13: at most 4 calls a day; settings can't raise the cap; the next day works again."""
    setup.paths.role_profiles_path.write_text(
        PROFILE.replace(
            "remotive_categories: [writing]", "remotive_categories: [writing, marketing, design]"
        ),
        encoding="utf-8",
    )
    setup.settings = replace(setup.settings, budgets={"remotive_per_day": 50})
    url = SOURCES["remotive"][0]
    router = ok_router("remotive")
    first = run_refresh(setup, router, sources=["remotive"])
    assert [r.status for r in first.runs] == ["ok", "ok", "ok"]
    assert [r.url.params["category"] for r in router.requests] == ["writing", "marketing", "design"]
    frozen_clock.advance(timedelta(hours=7))  # same UTC day, past the 6-hour interval
    second = run_refresh(setup, router, sources=["remotive"])
    assert router.count(url) == 4  # one call left today, then the 5th is refused
    assert [r.status for r in second.runs].count("ok") == 1
    refused = [r for r in second.runs if r.status == "skipped"]
    assert len(refused) == 2 and all((r.error or "").startswith("budget") for r in refused)
    frozen_clock.advance(timedelta(days=1))
    third = run_refresh(setup, ok_router("remotive"), sources=["remotive"])
    assert [r.status for r in third.runs].count("ok") == 3


def test_remotive_targets_cap_and_keyword_fallback(setup: AppContext) -> None:
    """At most 4 category targets; profiles without categories search by keyword."""
    from employmentmaxxing.profiles import parse_profile

    many = parse_profile(
        {"id": "a", "name": "A", "sources": {"remotive_categories": ["a", "b", "c", "d", "e"]}}
    )
    assert [t.meta["category"] for t in RemotiveConnector().query_targets([many])] == ["a", "b", "c", "d"]
    plain = parse_profile({"id": "b", "name": "B", "title_any": ["copywriter"]})
    (target,) = RemotiveConnector().query_targets([plain])
    assert target.query == "copywriter" and not target.meta
    router = ok_router("remotive")
    setup.paths.role_profiles_path.write_text(
        "profiles:\n  - id: b\n    name: B\n    title_any: [copywriter]\n", encoding="utf-8"
    )
    run_refresh(setup, router, sources=["remotive"])
    assert router.requests[0].url.params["search"] == "copywriter"


# ---------------------------------------------------------------- Himalayas


def test_AT_SRC_01_parse_himalayas() -> None:
    """AT-SRC-01: guid is the id and URL; locationRestrictions -> remote places; epoch pubDate -> approx."""
    jobs = fixture_body("himalayas", "search_basic")["jobs"]
    postings = [HimalayasConnector().normalize(RawPosting(job), LATER) for job in jobs]
    first, last = postings[0], postings[3]
    assert first.title == "Freelance Copywriting Consultant" and first.company_name == "Acme Inc"
    assert first.source_job_id == first.url and first.url.startswith(
        "https://himalayas.app/companies/acme-inc/"
    )
    assert first.locations_raw == ("Remote - United States",) and first.employment_type_raw == "Contractor"
    assert first.posted_confidence is PostedConfidence.APPROX and first.valid_through is not None
    assert first.salary_min is None and first.salary_origin is None
    assert (last.salary_min, last.salary_max, last.salary_currency) == (82000, 115000, "USD")
    assert last.salary_origin is SalaryOrigin.STRUCTURED and last.salary_period == "annual"


def test_AT_SRC_05_himalayas_pages_and_stops(setup: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-05: page=1,2 until totalCount; a page entirely older than the window stops paging (FR-206)."""
    url = SOURCES["himalayas"][0]
    router = Router().add(
        url,
        fixture_response("himalayas", "search_paged_p1"),
        fixture_response("himalayas", "search_paged_p2"),
    )
    (run,) = run_refresh(setup, router, sources=["himalayas"]).runs
    assert (run.status, run.fetched) == ("ok", 6)
    assert [r.url.params["page"] for r in router.requests] == ["1", "2"]
    assert (
        router.requests[0].url.params["country"] == "US" and router.requests[0].url.params["sort"] == "recent"
    )
    frozen_clock.advance(timedelta(hours=7))
    old = Router().add(url, fixture_response("himalayas", "search_old_page"))
    (run,) = run_refresh(setup, old, sources=["himalayas"]).runs
    assert (run.status, run.fetched) == ("ok", 0) and old.count(url) == 1


# ---------------------------------------------------------------- Jobicy


def test_AT_SRC_01_parse_jobicy() -> None:
    """AT-SRC-01: v2.4 salary names, list job types, multi-region geo, approx pubDate."""
    jobs = fixture_body("jobicy", "search_basic")["jobs"]
    postings = [JobicyConnector().normalize(RawPosting(job), LATER) for job in jobs]
    first = postings[0]
    assert first.source_job_id == "168007" and first.company_name == "Acme Inc"
    assert first.title.startswith("Director, Medical Writing")
    assert first.employment_type_raw == "Full-Time" and first.locations_raw == ("Remote - USA",)
    assert (first.salary_min, first.salary_max, first.salary_period) == (120000, 160000, "yearly")
    assert first.posted_confidence is PostedConfidence.APPROX
    assert len(postings[2].locations_raw) == 2  # "Germany, USA"
    legacy = JobicyConnector().normalize(
        RawPosting({"id": 1, "jobTitle": "Writer &amp; Editor", "annualSalaryMin": "50000", "jobGeo": ""}),
        LATER,
    )
    assert legacy.title == "Writer & Editor" and legacy.salary_min == 50000 and legacy.salary_period == "year"
    assert legacy.locations_raw == ("Remote",)


def test_jobicy_interval_and_params(setup: AppContext, frozen_clock: FrozenClock) -> None:
    """Jobicy runs a target at most every 6 hours; industry and geo come from the profiles."""
    router = ok_router("jobicy")
    run_refresh(setup, router, sources=["jobicy"])
    params = router.requests[0].url.params
    assert (params["industry"], params["geo"], params["count"]) == ("copywriting", "usa", "50")
    frozen_clock.advance(timedelta(hours=1))
    (skipped,) = run_refresh(setup, router, sources=["jobicy"]).runs
    assert skipped.status == "skipped" and "at least 6 hours" in (skipped.error or "")
    assert router.count(SOURCES["jobicy"][0]) == 1
    frozen_clock.advance(timedelta(hours=6))
    empty = Router().add(SOURCES["jobicy"][0], status_response(200, body={"success": False}))
    (run,) = run_refresh(setup, empty, sources=["jobicy"]).runs
    assert (run.status, run.fetched) == ("ok", 0)


def test_jobicy_tag_fallback() -> None:
    from employmentmaxxing.profiles import parse_profile

    profile = parse_profile(
        {"id": "s", "name": "S", "remote_scope": "any", "title_any": ["security engineer"]}
    )
    (target,) = JobicyConnector().query_targets([profile])
    assert target.query == "security engineer" and "geo" not in target.meta


# ---------------------------------------------------------------- RemoteOK


def test_AT_SRC_11_remoteok_skips_legal_notice(setup: AppContext) -> None:
    """AT-SRC-11: element 0 (the legal notice) is skipped; apply_url becomes the employer link."""
    body = fixture_body("remoteok", "feed_basic")
    assert "legal" in body[0] and len(body) == 4
    router = ok_router("remoteok")
    (run,) = run_refresh(setup, router, sources=["remoteok"]).runs
    assert (run.fetched, run.new) == (3, 3)
    posting = RemoteOkConnector().normalize(RawPosting(body[1]), LATER)
    assert posting.company_name == "Acme Inc" and posting.title == "Paid Media Specialist"
    assert posting.direct_url == "https://acme-inc.example/careers/1138780"
    assert posting.url.startswith("https://remoteOK.com/remote-jobs/")
    assert posting.posted_confidence is PostedConfidence.APPROX and posting.remote_hint is RemoteType.REMOTE
    inside = RemoteOkConnector().normalize(
        RawPosting({**body[1], "apply_url": "https://remoteok.com/l/1"}), LATER
    )
    assert inside.direct_url is None


def test_remoteok_needs_a_profile_and_a_list(setup: AppContext) -> None:
    assert RemoteOkConnector().query_targets([]) == []
    (run,) = run_refresh(
        setup, Router().add(SOURCES["remoteok"][0], status_response(200, body={"x": 1})), sources=["remoteok"]
    ).runs
    assert run.status == "failed"
