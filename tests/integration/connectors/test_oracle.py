"""Oracle Recruiting Cloud contract tests (recorded + derived fixtures). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

import asyncio
import copy
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.oracle import OracleConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Posting
from employmentmaxxing.domain import PostedConfidence
from employmentmaxxing.match.ats_urls import parse_ats_job_url
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, fixture_body, fixture_response, run_refresh, status_response, watch

HOST = "acme.fa.oraclecloud.com"
META = {"host": HOST, "site": "CX_1001", "lang": "en"}
ROOT = f"https://{HOST}/hcmRestApi/resources/latest"
LIST = f"{ROOT}/recruitingCEJobRequisitions"
DETAIL = f"{ROOT}/recruitingCEJobRequisitionDetails"
FETCHED = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)
RAW = {"_host": HOST, "_site": "CX_1001", "_lang": "en", "_company_hint": "Acme"}
JOB_URL = "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210725190"


def _no_profiles(ctx: AppContext) -> None:
    """An empty profiles file: no search terms, details for every job."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")


def _jobs() -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = fixture_body("oracle", "board_basic")["items"][0]["requisitionList"]
    return jobs


def _job(job_id: str) -> dict[str, Any]:
    return next(job for job in _jobs() if job["Id"] == job_id)


def _page(jobs: list[dict[str, Any]], total: int) -> dict[str, Any]:
    """A list response derived from the recorded one, with other jobs and total."""
    body: dict[str, Any] = copy.deepcopy(fixture_body("oracle", "board_basic"))
    body["items"][0]["requisitionList"] = jobs
    body["items"][0]["TotalJobsCount"] = total
    return body


def _finder(request: httpx.Request) -> str:
    return parse_qs(urlsplit(str(request.url)).query)["finder"][0]


def _watch(ctx: AppContext) -> None:
    watch(ctx, "oracle", "acme/CX_1001", "Acme", meta=META)


def test_AT_SRC_01_parse_oracle() -> None:
    """AT-SRC-01: list item + detail -> public URL, exact start date, locations, description."""
    detail = fixture_body("oracle", "job_detail")["items"][0]
    posting = OracleConnector().normalize(
        RawPosting({**_job("210725190"), **RAW, "_detail": detail}), FETCHED
    )
    assert posting.source_job_id == "acme:210725190"
    assert posting.url == posting.direct_url == posting.apply_url == JOB_URL
    assert posting.title == "Lead Software Engineer - Java/Python/Cloud"
    assert posting.company_name == "Acme"
    assert posting.locations_raw == ("Houston, TX, United States",)
    assert posting.employment_type_raw == "Full time"
    assert (posting.posted_claim_at, posting.posted_confidence) == (
        datetime(2026, 12, 10, 15, 31, 7, tzinfo=UTC),
        PostedConfidence.EXACT,
    )
    assert posting.posted_claim_text == "2026-12-10T15:31:07+00:00"
    assert posting.description_html.startswith("<p><span>We have an opportunity")
    ref = parse_ats_job_url(posting.url)
    assert ref is not None and ref.key == f"oracle:{posting.source_job_id}"  # ties other sources back

    listed = OracleConnector().normalize(RawPosting({**_job("210760385"), **RAW}), FETCHED)
    assert listed.locations_raw == ("New York, NY, United States", "Chicago, IL, United States")
    assert (listed.posted_claim_at, listed.posted_confidence) == (
        datetime(2026, 12, 10, tzinfo=UTC),
        PostedConfidence.EXACT,
    )
    assert listed.description_html == f"<p>{_job('210760385')['ShortDescriptionStr'].strip()}</p>"
    assert OracleConnector().board_url("acme/CX_1001", META) == (
        "https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs"
    )
    assert OracleConnector().board_url("acme/CX_1001", {}) is None


def test_oracle_date_confidence_for_each_shape() -> None:
    """Detail timestamp and list date are both the posting start: exact. No date: no claim."""
    detail = fixture_body("oracle", "job_detail")["items"][0]
    item = {**_job("210725190"), **RAW}
    cases = [
        (
            {**item, "_detail": detail},
            (datetime(2026, 12, 10, 15, 31, 7, tzinfo=UTC), PostedConfidence.EXACT),
        ),
        (item, (datetime(2026, 12, 10, tzinfo=UTC), PostedConfidence.EXACT)),
        ({**item, "PostedDate": None}, (None, None)),
        ({**item, "PostedDate": "not a date"}, (None, None)),
    ]
    for data, expected in cases:
        posting = OracleConnector().normalize(RawPosting(data), FETCHED)
        assert (posting.posted_claim_at, posting.posted_confidence) == expected


def test_oracle_remote_hint_and_html_summary() -> None:
    """Workplace type maps to remote/hybrid/on-site; a plain-text summary is escaped."""
    from employmentmaxxing.domain import RemoteType

    base = {**_job("210725190"), **RAW}
    hints = {
        value: OracleConnector().normalize(RawPosting({**base, "WorkplaceType": value}), FETCHED).remote_hint
        for value in ("Remote", "Hybrid", "On-site", "")
    }
    assert hints == {
        "Remote": RemoteType.REMOTE,
        "Hybrid": RemoteType.HYBRID,
        "On-site": RemoteType.ONSITE,
        "": None,
    }
    risky = OracleConnector().normalize(
        RawPosting({**base, "ShortDescriptionStr": "<script>x</script> & more"}), FETCHED
    )
    assert risky.description_html == "<p>&lt;script&gt;x&lt;/script&gt; &amp; more</p>"


def test_AT_SRC_05_pagination_oracle(ctx: AppContext) -> None:
    """AT-SRC-05: offset paging newest first, total from the first page, details matched by Id."""
    _no_profiles(ctx)
    _watch(ctx)
    jobs = _jobs()
    router = Router().add(
        LIST,
        status_response(200, body=_page(jobs[:3], 5)),
        status_response(200, body=_page(jobs[3:], 5)),
    )
    router.add(DETAIL, fixture_response("oracle", "job_detail"))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert (run.status, run.fetched) == ("ok", 5)
    finders = [_finder(r) for r in router.requests if urlsplit(str(r.url)).path.endswith("Requisitions")]
    assert [f.split("offset=")[1].split(",")[0] for f in finders] == ["0", "3"]
    assert all("siteNumber=CX_1001" in f and "sortBy=POSTING_DATES_DESC" in f for f in finders)
    assert not any("keyword" in f for f in finders)
    details = [_finder(r) for r in router.requests if urlsplit(str(r.url)).path.endswith("Details")]
    assert len(details) == 5 and 'ById;Id="210725190",siteNumber=CX_1001' in details
    with ctx.session_factory() as session:
        described = {
            p.source_job_id: p.raw.get("_detail") is not None and bool(p.raw["_detail"])
            for p in session.scalars(select(Posting).where(Posting.source == "oracle"))
        }
    assert described["acme:210725190"] and not described["acme:210703966"]  # wrong-Id details ignored


def test_oracle_stops_when_a_page_is_older_than_the_window(ctx: AppContext) -> None:
    """FR-206: newest first, so a page entirely older than the fetch window ends the series."""
    _no_profiles(ctx)
    _watch(ctx)
    old = [{**job, "PostedDate": "2025-01-02"} for job in _jobs()]
    router = Router().add(LIST, status_response(200, body=_page(old, 6306)))
    router.add(DETAIL, status_response(404))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert run.status == "ok"
    assert router.count(LIST) == 1


def test_oracle_drops_recruiter_contact_details(ctx: AppContext) -> None:
    """Recruiter names and emails in a job's detail are never stored."""
    _no_profiles(ctx)
    _watch(ctx)
    detail: dict[str, Any] = copy.deepcopy(fixture_body("oracle", "job_detail"))
    detail["items"][0].update(
        ExternalContactEmail="recruiter@example.com",
        ExternalContactName="Pat Example",
        HiringManager="Sam Example",
    )
    router = Router().add(LIST, status_response(200, body=_page([_job("210725190")], 1)))
    router.add(DETAIL, status_response(200, body=detail))
    run_refresh(ctx, router, FakeTime())
    with ctx.session_factory() as session:
        stored = session.scalars(select(Posting).where(Posting.source == "oracle")).one()
        text = str(stored.raw)
    assert "Lead Software Engineer" in text
    assert "recruiter@example.com" not in text and "Pat Example" not in text and "Sam Example" not in text


def test_oracle_politeness_and_keyword_series(ctx: AppContext) -> None:
    """Undocumented endpoint: one request at a time per host, 1 s apart; one series per term."""
    from employmentmaxxing.ingest.orchestrator import Orchestrator
    from emx_testing import ats_connectors, make_http

    _watch(ctx)
    router = Router().add(LIST, status_response(200, body=_page(_jobs()[:2], 2)))
    router.add(DETAIL, status_response(404))
    fake = FakeTime()

    async def go() -> object:
        http = make_http(router, ctx.clock, fake)
        try:
            await Orchestrator(ctx, http, connectors=ats_connectors()).refresh()
            return http.limiters[HOST]
        finally:
            await http.aclose()

    limiter = asyncio.run(go())
    assert limiter.concurrency == 1 and limiter.max_in_flight == 1  # type: ignore[attr-defined]
    keywords = {
        _finder(r).split('keyword="')[1].rstrip('"')
        for r in router.requests
        if urlsplit(str(r.url)).path.endswith("Requisitions") and "keyword=" in _finder(r)
    }
    assert len(keywords) >= 2  # one search series per starter-profile term
    assert all(s >= 0.99 for s in fake.sleeps if s > 0)


def test_AT_SRC_02_03_04_oracle(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03 retries; AT-SRC-04 long Retry-After."""
    _no_profiles(ctx)
    _watch(ctx)
    router = Router().add(LIST, status_response(200, body=_page(_jobs()[:2], 2)))
    router.add(DETAIL, fixture_response("oracle", "job_detail"))
    assert run_refresh(ctx, router, FakeTime()).runs[0].new == 2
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


def test_oracle_missing_meta_and_bad_shapes(ctx: AppContext) -> None:
    """No host/site, a body without a requisition list, and a 404 all fail the run cleanly."""
    watch(ctx, "oracle", "acme", "Acme")  # no meta
    (run,) = run_refresh(ctx, Router()).runs
    assert run.status == "failed" and "host" in (run.error or "")
    with ctx.session_factory() as session:
        from employmentmaxxing.db.models import Company

        company = session.scalars(select(Company)).one()
        company.ats_slug, company.ats_meta = "acme/CX_1001", META
        session.commit()
    (run,) = run_refresh(ctx, Router().add(LIST, status_response(200, body={"items": [{"x": 1}]}))).runs
    assert run.status == "failed" and "requisitionList" in (run.error or "")
    (run,) = run_refresh(ctx, Router().add(LIST, status_response(404))).runs
    assert run.status == "failed"
