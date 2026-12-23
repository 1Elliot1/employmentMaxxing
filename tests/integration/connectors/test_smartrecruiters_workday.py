"""SmartRecruiters and Workday contract tests (recorded + derived fixtures). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.smartrecruiters import SmartRecruitersConnector
from employmentmaxxing.connectors.ats.workday import WorkdayConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, fixture_body, fixture_response, run_refresh, status_response, watch

SR = "https://api.smartrecruiters.com/v1/companies/Acme/postings"
WD_META = {"tenant": "acme", "wd_host": "wd5", "site": "AcmeCareers"}
WD_ROOT = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers"
FETCHED = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


def _no_profiles(ctx: AppContext) -> None:
    """An empty profiles file: no search terms, details for every job."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")


# ---------------------------------------------------------------- SmartRecruiters


def test_AT_SRC_01_parse_smartrecruiters() -> None:
    """AT-SRC-01: list item + detail -> title, company, location, exact releasedDate, URLs, description."""
    item = fixture_body("smartrecruiters", "board_page1")["content"][0]
    detail = fixture_body("smartrecruiters", "posting_detail")
    posting = SmartRecruitersConnector().normalize(
        RawPosting({**item, "_detail": detail, "_company_slug": "Acme"}), FETCHED
    )
    assert posting.source_job_id == "744000166315559"
    assert posting.title == "Style Advisors, San Mateo"
    assert posting.company_name == "Acme"
    assert posting.locations_raw == ("San Mateo, CA, United States",)
    assert posting.employment_type_raw == "Part-time"
    assert posting.posted_claim_at == datetime(2026, 12, 9, 21, 38, 15, 486000, tzinfo=UTC)
    assert posting.posted_confidence is PostedConfidence.EXACT
    assert posting.url == "https://jobs.smartrecruiters.com/Acme/744000166315559-style-advisors-san-mateo"
    assert posting.apply_url is not None and posting.apply_url.endswith("?oga=true")
    assert "<h3>" in posting.description_html
    bare = SmartRecruitersConnector().normalize(RawPosting({**item, "_company_slug": "Acme"}), FETCHED)
    assert bare.url == "https://jobs.smartrecruiters.com/Acme/744000166315559" and bare.description_html == ""


def test_AT_SRC_05_pagination_smartrecruiters(ctx: AppContext) -> None:
    """AT-SRC-05: offset paging follows totalFound across pages and stops at the end."""
    _no_profiles(ctx)
    watch(ctx, "smartrecruiters", "Acme", "Acme")
    router = Router().add(
        SR, fixture_response("smartrecruiters", "paged_p1"), fixture_response("smartrecruiters", "paged_p2")
    )
    for job_id in ("744000166315559", "900000000000001", "900000000000004", "900000000000005"):
        router.add(f"{SR}/{job_id}", fixture_response("smartrecruiters", "posting_detail"))
    for item in fixture_body("smartrecruiters", "paged_p1")["content"]:
        router.add(f"{SR}/{item['id']}", fixture_response("smartrecruiters", "posting_detail"))
    (run,) = run_refresh(ctx, router).runs
    assert (run.status, run.fetched) == ("ok", 5)
    offsets = [r.url.params["offset"] for r in router.requests if str(r.url.copy_with(query=None)) == SR]
    assert offsets == ["0", "3"]
    with ctx.session_factory() as session:
        remote = session.scalars(
            select(Job).join(Posting).where(Posting.source_job_id == "900000000000005")
        ).one()
    assert remote.remote_type == "remote"


def test_smartrecruiters_details_only_for_profile_matches(ctx: AppContext) -> None:
    """Cost control: with profiles enabled, only matching titles get a detail request."""
    watch(ctx, "smartrecruiters", "Acme", "Acme")
    router = Router().add(
        SR, fixture_response("smartrecruiters", "paged_p1"), fixture_response("smartrecruiters", "paged_p2")
    )
    router.add(f"{SR}/900000000000001", fixture_response("smartrecruiters", "posting_detail"))
    router.add(f"{SR}/900000000000004", fixture_response("smartrecruiters", "posting_detail"))
    router.add(f"{SR}/900000000000005", status_response(500))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    detail_calls = {str(r.url).rsplit("/", 1)[1] for r in router.requests if "/postings/" in str(r.url)}
    assert detail_calls == {
        "900000000000001",
        "900000000000004",
        "900000000000005",
    }  # copywriter, content, marketing
    assert run.status == "ok"  # a failed detail doesn't fail the board


def test_smartrecruiters_unknown_company_is_empty(ctx: AppContext) -> None:
    watch(ctx, "smartrecruiters", "Nope", "Nope")
    url = "https://api.smartrecruiters.com/v1/companies/Nope/postings"
    (run,) = run_refresh(ctx, Router().add(url, fixture_response("smartrecruiters", "unknown_company"))).runs
    assert (run.status, run.fetched) == ("ok", 0)


def test_AT_SRC_02_03_04_smartrecruiters(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03 retries; AT-SRC-04 rate limits."""
    _no_profiles(ctx)
    watch(ctx, "smartrecruiters", "Acme", "Acme")
    router = Router().add(SR, fixture_response("smartrecruiters", "board_page1"))
    for item in fixture_body("smartrecruiters", "board_page1")["content"]:
        router.add(f"{SR}/{item['id']}", fixture_response("smartrecruiters", "posting_detail"))
    first = run_refresh(ctx, router).runs[0]
    assert (first.status, first.new) == ("ok", 3)
    frozen_clock.advance(timedelta(hours=6))
    again = run_refresh(ctx, router).runs[0]
    assert (again.new, again.updated) == (0, 0)
    failing = Router().add(SR, status_response(503))
    assert run_refresh(ctx, failing, FakeTime()).runs[0].status == "failed"
    assert failing.count(SR) == 4
    limited = Router().add(SR, status_response(429, {"Retry-After": "900"}))
    assert run_refresh(ctx, limited).runs[0].status == "rate_limited"


# ---------------------------------------------------------------- Workday


def test_AT_SRC_01_parse_workday() -> None:
    """AT-SRC-01: list item + detail -> public URL, reordered locations, relative date, description."""
    item = fixture_body("workday", "search_page1")["jobPostings"][2]
    detail = fixture_body("workday", "job_detail")["jobPostingInfo"]
    raw = {**item, "_tenant": "acme", "_wd_host": "wd5", "_site": "AcmeCareers", "_company_hint": "Acme"}
    posting = WorkdayConnector().normalize(RawPosting({**raw, "_detail": detail}), FETCHED)
    assert (
        posting.source_job_id
        == "acme:/job/US-CA-Remote/Senior-Security-Engineer--Detection-Engineering_JR2022836"
    )
    assert (
        posting.url
        == "https://acme.wd5.myworkdayjobs.com/AcmeCareers/job/US-CA-Remote/Senior-Security-Engineer--Detection-Engineering_JR2022836"
    )
    assert posting.title == "Senior Security Engineer, Detection Engineering"
    assert posting.locations_raw == ("Remote, CA, US", "Remote, WA, US")
    assert posting.remote_hint is RemoteType.REMOTE
    assert posting.employment_type_raw == "Full time"
    assert (posting.posted_claim_at, posting.posted_confidence) == (
        FETCHED - timedelta(days=14),
        PostedConfidence.APPROX,
    )
    assert "Python" in posting.description_html
    listed = WorkdayConnector().normalize(
        RawPosting(raw | fixture_body("workday", "search_page1")["jobPostings"][0]), FETCHED
    )
    assert listed.locations_raw == ("Santa Clara, CA, US",)
    multi = WorkdayConnector().normalize(
        RawPosting(raw | fixture_body("workday", "search_page1")["jobPostings"][1]), FETCHED
    )
    assert multi.locations_raw == ()  # "2 Locations" says nothing useful
    assert (
        WorkdayConnector().board_url("acme/AcmeCareers", WD_META)
        == "https://acme.wd5.myworkdayjobs.com/AcmeCareers"
    )
    assert WorkdayConnector().board_url("acme/AcmeCareers", {}) is None


def test_AT_DATE_03_workday_dates_through_ingest(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-DATE-03: "Posted Yesterday" -> -1 d approx; "Posted 30+ Days Ago" -> -31 d lower bound."""
    _no_profiles(ctx)
    watch(ctx, "workday", "acme/AcmeCareers", "Acme", meta=WD_META)
    router = Router().add(f"{WD_ROOT}/jobs", fixture_response("workday", "paged_p2"), method="POST")
    router.add(f"{WD_ROOT}/job/US-NY-New-York/Security-Automation-Engineer_JR0000101", status_response(404))
    router.add(f"{WD_ROOT}/job/US-Remote/Content-Strategist_JR0000102", status_response(404))
    run_refresh(ctx, router, FakeTime())
    with ctx.session_factory() as session:
        jobs = {j.title: j for j in session.scalars(select(Job))}
    now = frozen_clock.now()
    assert (
        jobs["Security Automation Engineer"].best_posted_at,
        jobs["Security Automation Engineer"].posted_confidence,
    ) == (
        now - timedelta(days=1),
        "approx",
    )
    assert (jobs["Content Strategist"].best_posted_at, jobs["Content Strategist"].posted_confidence) == (
        now - timedelta(days=31),
        "lower_bound",
    )


def test_AT_SRC_05_pagination_workday(ctx: AppContext) -> None:
    """AT-SRC-05: offset paging with `total` from the first page; one search series per term."""
    _no_profiles(ctx)
    watch(ctx, "workday", "acme/AcmeCareers", "Acme", meta=WD_META)
    router = Router().add(
        f"{WD_ROOT}/jobs",
        fixture_response("workday", "paged_p1"),
        fixture_response("workday", "paged_p2"),
        method="POST",
    )
    for posting in (
        fixture_body("workday", "paged_p1")["jobPostings"]
        + fixture_body("workday", "paged_p2")["jobPostings"]
    ):
        router.add(f"{WD_ROOT}{posting['externalPath']}", fixture_response("workday", "job_detail"))
    fake_time = FakeTime()
    (run,) = run_refresh(ctx, router, fake_time).runs
    assert (run.status, run.fetched) == ("ok", 5)
    searches = [r for r in router.requests if r.method == "POST"]
    assert [__import__("json").loads(r.content)["offset"] for r in searches] == [0, 3]
    assert {__import__("json").loads(r.content)["searchText"] for r in searches} == {""}


def test_workday_politeness_one_request_per_second(ctx: AppContext) -> None:
    """Undocumented endpoint: one at a time per host, at least 1 s apart (NFR-POL-1)."""
    from employmentmaxxing.ingest.orchestrator import Orchestrator
    from emx_testing import ats_connectors, make_http

    watch(ctx, "workday", "acme/AcmeCareers", "Acme", meta=WD_META)
    router = Router().add(f"{WD_ROOT}/jobs", fixture_response("workday", "paged_p2"), method="POST")
    router.add(f"{WD_ROOT}/job/US-NY-New-York/Security-Automation-Engineer_JR0000101", status_response(404))
    router.add(f"{WD_ROOT}/job/US-Remote/Content-Strategist_JR0000102", status_response(404))
    fake = FakeTime()

    async def go() -> object:
        http = make_http(router, ctx.clock, fake)
        try:
            await Orchestrator(ctx, http, connectors=ats_connectors()).refresh()
            return http.limiters["acme.wd5.myworkdayjobs.com"]
        finally:
            await http.aclose()

    import asyncio

    limiter = asyncio.run(go())
    assert limiter.concurrency == 1 and limiter.max_in_flight == 1  # type: ignore[attr-defined]
    searches = [
        __import__("json").loads(r.content)["searchText"] for r in router.requests if r.method == "POST"
    ]
    assert len(set(searches)) >= 2  # one search series per starter-profile term
    assert all(s >= 0.99 for s in fake.sleeps if s > 0)


def test_AT_SRC_02_03_04_workday(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03 retries (incl. the real 429 page); AT-SRC-04 long Retry-After."""
    _no_profiles(ctx)
    watch(ctx, "workday", "acme/AcmeCareers", "Acme", meta=WD_META)
    router = Router().add(f"{WD_ROOT}/jobs", fixture_response("workday", "paged_p2"), method="POST")
    router.add(
        f"{WD_ROOT}/job/US-NY-New-York/Security-Automation-Engineer_JR0000101",
        fixture_response("workday", "job_detail"),
    )
    router.add(
        f"{WD_ROOT}/job/US-Remote/Content-Strategist_JR0000102", fixture_response("workday", "job_detail")
    )
    assert run_refresh(ctx, router, FakeTime()).runs[0].new == 2
    frozen_clock.advance(timedelta(hours=1))
    again = run_refresh(ctx, router, FakeTime()).runs[0]
    assert (again.new, again.updated) == (0, 0)
    blocked = Router().add(f"{WD_ROOT}/jobs", fixture_response("workday", "rate_limited_429"), method="POST")
    fake = FakeTime()
    run = run_refresh(ctx, blocked, fake).runs[0]
    assert (run.status, run.http_calls) == ("refused", 1)  # P-177: a bot check isn't tried again
    assert blocked.count(f"{WD_ROOT}/jobs", method="POST") == 1 and fake.sleeps == []
    frozen_clock.advance(timedelta(hours=25))
    busy, fake = Router().add(f"{WD_ROOT}/jobs", status_response(429), method="POST"), FakeTime()
    assert run_refresh(ctx, busy, fake).runs[0].status == "rate_limited"
    assert busy.count(f"{WD_ROOT}/jobs", method="POST") == 4
    assert [s for s in fake.sleeps if s >= 2] == [2.0, 4.0]
    frozen_clock.advance(timedelta(hours=2))
    long_wait = Router().add(f"{WD_ROOT}/jobs", status_response(429, {"Retry-After": "7200"}), method="POST")
    assert run_refresh(ctx, long_wait).runs[0].status == "rate_limited"


def test_workday_missing_meta_and_bad_shapes(ctx: AppContext) -> None:
    watch(ctx, "workday", "acme", "Acme")  # no meta
    (run,) = run_refresh(ctx, Router()).runs
    assert run.status == "failed" and "tenant" in (run.error or "")
    with ctx.session_factory() as session:
        from employmentmaxxing.db.models import Company

        company = session.scalars(select(Company)).one()
        company.ats_slug, company.ats_meta = "acme/AcmeCareers", WD_META
        session.commit()
    (run,) = run_refresh(
        ctx, Router().add(f"{WD_ROOT}/jobs", status_response(200, body={"x": 1}), method="POST")
    ).runs
    assert run.status == "failed" and "jobPostings" in (run.error or "")
    (run,) = run_refresh(ctx, Router().add(f"{WD_ROOT}/jobs", status_response(404), method="POST")).runs
    assert run.status == "failed"
