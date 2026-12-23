"""Jobvite contract tests (recorded + derived fixtures). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.jobvite import JobviteConnector, careers_url, parse_list
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.errors import SourceError
from employmentmaxxing.ingest.html_scan import job_postings, scan_page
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

ACME = "https://jobs.jobvite.com/acme/jobs"
GLOBEX = "https://jobs.jobvite.com/globex/jobs"
FETCHED = datetime(2026, 12, 11, 18, 0, tzinfo=UTC)
FPA = "orIXAfwq"  # the recorded job page's job


def _no_profiles(ctx: AppContext) -> None:
    """An empty profiles file: job pages for every job."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")


def _jobs(case: str, slug: str) -> list[dict[str, str]]:
    return parse_list(str(fixture_body("jobvite", case)), slug).jobs


def _job(case: str, slug: str, job_id: str) -> dict[str, Any]:
    return next(job for job in _jobs(case, slug) if job["id"] == job_id)


def _detail(case: str, url: str = f"https://jobs.jobvite.com/acme/job/{FPA}") -> dict[str, Any]:
    posting: dict[str, Any] = job_postings(scan_page(str(fixture_body("jobvite", case)), url))[0]
    return posting


def _raw(job: dict[str, Any], slug: str, company: str, detail: dict[str, Any] | None = None) -> RawPosting:
    data = {**job, "_slug": slug, "_company_hint": company}
    return RawPosting(data | ({"_detail": detail} if detail else {}))


def _html(text: str) -> Any:
    return lambda request: httpx.Response(
        200, headers={"content-type": "text/html;charset=UTF-8"}, text=text, request=request
    )


def _details(router: Router, slug: str = "acme", case: str = "job_detail") -> Router:
    for job in _jobs("board_basic" if slug == "acme" else "board_work_styles", slug):
        router.add(f"https://jobs.jobvite.com/{slug}/job/{job['id']}", fixture_response("jobvite", case))
    return router


def _detail_calls(router: Router) -> list[str]:
    return [str(r.url).rsplit("/", 1)[-1] for r in router.requests if "/job/" in str(r.url)]


def _board(case: str, keep: set[str] | None = None, edit: Any = None) -> str:
    """A list page derived from a recorded one: only the rows of `keep` jobs, optionally edited."""
    body = str(fixture_body("jobvite", case))
    if keep is not None:

        def row(match: re.Match[str]) -> str:
            return match.group(0) if any(f'/job/{job_id}"' in match.group(0) for job_id in keep) else ""

        body = re.sub(r"<tr>\s*<td class=\"jv-job-list-name\">.*?</tr>", row, body, flags=re.S)
    return edit(body) if edit else body


def test_AT_SRC_01_parse_jobvite() -> None:
    """AT-SRC-01: list row + job page -> its link, exact date, places, type, description."""
    posting = JobviteConnector().normalize(
        _raw(_job("board_basic", "acme", FPA), "acme", "Acme", _detail("job_detail")), FETCHED
    )
    assert posting.source_job_id == f"acme:{FPA}"
    assert (
        posting.url == posting.direct_url == posting.apply_url == f"https://jobs.jobvite.com/acme/job/{FPA}"
    )
    assert (posting.title, posting.company_name) == ("FP&A Manager - GTM", "Acme")
    assert posting.locations_raw == ("Mountain View, California, United States",)
    assert posting.employment_type_raw == "FT - Full Time"
    assert posting.department == "Accounting and Finance"
    assert (posting.posted_claim_at, posting.posted_confidence, posting.posted_claim_text) == (
        datetime(2026, 10, 14, tzinfo=UTC),
        PostedConfidence.EXACT,
        "2026-10-14",
    )
    assert (posting.salary_min, posting.salary_origin) == (None, None)  # the pay fields are empty
    assert posting.description_html.startswith("<p>Acme is hiring a FP&amp;A Manager - GTM")
    assert posting.remote_hint is None
    ref = parse_ats_job_url(posting.url)
    assert ref is not None and ref.key == f"jobvite:{posting.source_job_id}"  # ties other sources back
    assert JobviteConnector().board_url("acme", {}) == ACME


def test_jobvite_list_page() -> None:
    """The list: every job once, its department heading, location line and the company's name."""
    listing = parse_list(str(fixture_body("jobvite", "board_work_styles")), "globex")
    assert (listing.company, len(listing.jobs), listing.paged) == ("Globex", 52, False)
    first = listing.jobs[0]
    assert first == {
        "id": "omxbxfwl",
        "title": "Client Success Associate (Associate Account Manager)",
        "department": "Account Management",  # not the "Who We Are" heading above the lists
        "location": "Newark, New Jersey",
    }
    featured = str(fixture_body("jobvite", "board_basic")).replace(
        "<h2>Open Positions</h2>",
        f'<div class="jv-featured-job"><div class="jv-featured-job-title"><a href="/acme/job/{FPA}">'
        "FP&amp;A Manager - GTM</a></div></div><h2>Open Positions</h2>",
    )
    assert len(parse_list(featured, "acme").jobs) == 27  # featured links aren't extra jobs
    paged = parse_list(featured.replace("</article>", '<div class="jv-pagination"></div></article>'), "acme")
    assert paged.paged


def test_jobvite_work_styles_and_places() -> None:
    """Hybrid and remote come from the list line; several places from the job page."""
    connector = JobviteConnector()
    hybrid = connector.normalize(
        _raw(_job("board_work_styles", "globex", "o7ENAfwS"), "globex", "Globex"), FETCHED
    )
    assert (hybrid.remote_hint, hybrid.locations_raw) == (RemoteType.HYBRID, ("El Segundo, California",))
    assert (hybrid.posted_claim_at, hybrid.description_html) == (None, "")  # no job page read
    listed_remote = _job("board_work_styles", "globex", "o9EWAfw3")
    remote = connector.normalize(_raw(listed_remote, "globex", "Globex"), FETCHED)
    assert (remote.remote_hint, remote.locations_raw) == (RemoteType.REMOTE, ("Remote, United States",))
    page_remote = connector.normalize(
        _raw({**listed_remote, "location": ""}, "globex", "Globex", _detail("job_detail_remote")), FETCHED
    )
    assert (page_remote.remote_hint, page_remote.locations_raw) == (
        RemoteType.REMOTE,
        ("Remote, United States",),
    )
    many = _job("board_work_styles", "globex", "oQ9OAfw7")
    assert many["location"] == "2 Locations"
    assert connector.normalize(_raw(many, "globex", "Globex"), FETCHED).locations_raw == ()
    both = connector.normalize(_raw(many, "globex", "", _detail("job_detail_multi")), FETCHED)
    assert both.locations_raw == ("Newark, New Jersey, United States", "Atlanta, Georgia, United States")
    assert both.company_name == "Globex"  # from the job page when the list didn't say


def test_jobvite_date_confidence_and_pay() -> None:
    """datePosted is the job's own posting date: exact. Pay filled in by the company is structured."""
    job = _job("board_basic", "acme", FPA)
    detail = _detail("job_detail")
    for bad in ("", "soon", None, 20261014):
        odd = JobviteConnector().normalize(_raw(job, "acme", "Acme", {**detail, "datePosted": bad}), FETCHED)
        assert (odd.posted_claim_at, odd.posted_confidence, odd.posted_claim_text) == (None, None, None)
    paid = {
        **detail,
        "baseSalary": {
            "@type": "MonetaryAmount",
            "currency": "USD",
            "value": {
                "@type": "QuantitativeValue",
                "minValue": "95000",
                "maxValue": "120000",
                "unitText": "YEAR",
            },
        },
        "validThrough": "2027-01-31",
    }
    posting = JobviteConnector().normalize(_raw(job, "acme", "Acme", paid), FETCHED)
    assert (posting.salary_min, posting.salary_max, posting.salary_currency, posting.salary_period) == (
        95000.0,
        120000.0,
        "USD",
        "YEAR",
    )
    assert posting.salary_origin == SalaryOrigin.STRUCTURED
    assert posting.valid_through == datetime(2027, 1, 31, tzinfo=UTC)


def test_AT_SRC_05_whole_board_jobvite(ctx: AppContext) -> None:
    """AT-SRC-05 (no paging): one list request covers the board; a job page per job."""
    _no_profiles(ctx)
    watch(ctx, "jobvite", "acme", "Acme")
    router = _details(Router().add(ACME, fixture_response("jobvite", "board_basic")))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert (run.status, run.fetched, run.new) == ("ok", 27, 27)
    assert router.count(ACME) == 1
    assert sorted(_detail_calls(router)) == sorted(job["id"] for job in _jobs("board_basic", "acme"))
    with ctx.session_factory() as session:
        stored = session.scalars(select(Posting).where(Posting.source_job_id == f"acme:{FPA}")).one()
        assert stored.ats_ref == f"jobvite:acme:{FPA}"
        assert stored.raw["_detail"]["datePosted"] == "2026-10-14"


def test_jobvite_pages_only_for_profile_matches(ctx: AppContext) -> None:
    """Cost control: with profiles enabled, only matching titles get their job page read."""
    ctx.paths.role_profiles_path.write_text(
        "version: 1\nprofiles:\n  - id: fin\n    name: Finance\n"
        "    title_any: [fp&a manager, product finance]\n",
        encoding="utf-8",
    )
    watch(ctx, "jobvite", "acme", "Acme")
    router = Router().add(ACME, fixture_response("jobvite", "board_basic"))
    router.add(f"https://jobs.jobvite.com/acme/job/{FPA}", fixture_response("jobvite", "job_detail"))
    router.add("https://jobs.jobvite.com/acme/job/oMt8AfwH", status_response(500))
    (run,) = run_refresh(ctx, router, FakeTime()).runs
    assert sorted(set(_detail_calls(router))) == sorted([FPA, "oMt8AfwH"])  # the 500 is retried
    assert (run.status, run.fetched) == ("ok", 27)  # a failed job page doesn't fail the board
    with ctx.session_factory() as session:
        dated = {
            p.source_job_id
            for p in session.scalars(select(Posting).where(Posting.source == "jobvite"))
            if p.posted_claim_at is not None
        }
    assert dated == {f"acme:{FPA}"}


def test_AT_SRC_07_sanitize_jobvite(ctx: AppContext) -> None:
    """AT-SRC-07: the job page's HTML description is sanitized (no script/on*/javascript:/style)."""
    _no_profiles(ctx)
    watch(ctx, "jobvite", "acme", "Acme")
    page = str(fixture_body("jobvite", "job_detail"))
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S).group(1))  # type: ignore[union-attr]
    data["description"] += (
        '<script>alert(1)</script><img src=x onerror="alert(2)">'
        '<a href="javascript:alert(3)" onclick="x()">apply</a><p style="color:red">styled</p>'
        '<iframe src="https://example.com"></iframe>'
    )
    risky = re.sub(
        r'(<script type="application/ld\+json">).*?(</script>)',
        lambda m: m.group(1) + json.dumps(data).replace("</", "<\\/") + m.group(2),
        page,
        flags=re.S,
    )
    router = Router().add(ACME, _html(_board("board_basic", keep={FPA})))
    router.add(f"https://jobs.jobvite.com/acme/job/{FPA}", _html(risky))
    run_refresh(ctx, router, FakeTime())
    with ctx.session_factory() as session:
        job = session.scalars(select(Job).join(Posting).where(Posting.source == "jobvite")).one()
    html = job.description_html.lower()
    assert "acme is hiring" in html and "styled" in html
    for bad in ("<script", "onerror", "onclick", "javascript:", "style=", "<iframe"):
        assert bad not in html
    assert job.employment_type == "full_time"


def test_jobvite_closes_jobs_gone_from_the_board(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """FR-501: the list is the whole board, so a job missing from it twice is closed; not if it's paged."""
    _no_profiles(ctx)
    watch(ctx, "jobvite", "acme", "Acme")
    keep = {FPA, "oMt8AfwH"}
    run_refresh(ctx, _details(Router().add(ACME, _html(_board("board_basic", keep)))), FakeTime())
    paged = _board(
        "board_basic", {FPA}, lambda b: b.replace("</article>", '<p class="jv-pagination"></p></article>')
    )
    for _ in range(2):
        frozen_clock.advance(timedelta(hours=3))
        run_refresh(ctx, _details(Router().add(ACME, _html(paged))), FakeTime())
    with ctx.session_factory() as session:
        assert not any(
            p.closed_at for p in session.scalars(select(Posting).where(Posting.source == "jobvite"))
        )
    for _ in range(2):
        frozen_clock.advance(timedelta(hours=3))
        run_refresh(ctx, _details(Router().add(ACME, _html(_board("board_basic", {FPA})))), FakeTime())
    with ctx.session_factory() as session:
        closed = {
            p.source_job_id
            for p in session.scalars(select(Posting).where(Posting.source == "jobvite"))
            if p.closed_at is not None
        }
    assert closed == {"acme:oMt8AfwH"}


WELCOME = '<html><body><div class="jv-page"><h1>Join Our Family</h1></div></body></html>'
SEARCH = "https://jobs.jobvite.com/acme/search"


def _search_page(*jobs: tuple[str, str, str], shown: str) -> Any:
    """A site's search page in the live shape: one link around each row, and a count below them."""
    rows = "".join(
        f"""<li class="jv-job-item"><a class="flex-col" href="/acme/job/{job_id}"><div>
        <div class="jv-job-list-name">
            {title}
        </div>
        <div class="jv-job-list-location">{place}</div></div>
        <div class="mt1"><div class="btn">Apply Now</div></div></a></li>"""
        for job_id, title, place in jobs
    )
    return _html(
        f"""<html><body><div class="jv-page"><div class="jv-logo"><svg><title>Acme logo</title></svg>
        <span>Acme Careers</span></div><div class="jv-job-list jv-search-list"><ul>{rows}</ul>
        <div class="jv-pagination"><div class="jv-pagination-text">
        {shown}        </div></div>
        <div class="jv-job-list-name">Unsure? Please complete our General Application.</div>
        <a class="btn" href="/acme/apply">General Application</a></div></div></body></html>"""
    )


def test_P175_search_page_company_name() -> None:
    """The name comes from the header's words, not from the caption of a drawn logo."""
    page = _search_page(("oAAAAfw1", "Editor", "Chicago"), shown="1-1 of 1")
    listing = parse_list(page(httpx.Request("GET", SEARCH)).text, "acme")
    assert (listing.company, len(listing.jobs), listing.paged) == ("Acme", 1, False)


def test_P175_jobs_behind_a_welcome_page(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """P-175: a company whose /jobs page only welcomes people has its jobs on the search page."""
    _no_profiles(ctx)
    watch(ctx, "jobvite", "acme", "Acme")
    writer = ("oAAAAfw1", "Content Marketing Associate", "Chicago,\n            Illinois")
    editor = (
        "oBBBBfw2",
        "Senior Editor",
        "Hybrid Remote<span>,</span>\n            Boston,\n            Massachusetts",
    )

    def router(search: Any) -> Router:
        made = Router().add(ACME, _html(WELCOME)).add(SEARCH, search)
        for job_id, _, _ in (writer, editor):
            made.add(f"https://jobs.jobvite.com/acme/job/{job_id}", status_response(404))
        return made

    (run,) = run_refresh(ctx, router(_search_page(writer, editor, shown="1-2 of 2")), FakeTime()).runs
    assert (run.status, run.new) == ("ok", 2)
    with ctx.session_factory() as session:
        jobs = {job.title: job for job in session.scalars(select(Job))}
    assert set(jobs) == {"Content Marketing Associate", "Senior Editor"}
    assert jobs["Content Marketing Associate"].location_text == "Chicago, IL"
    assert (jobs["Senior Editor"].location_text, jobs["Senior Editor"].remote_type) == (
        "Hybrid: Boston, MA",
        "hybrid",
    )
    assert {job.company_name for job in jobs.values()} == {"Acme"}

    def closed() -> set[str]:
        with ctx.session_factory() as session:
            return {p.source_job_id for p in session.scalars(select(Posting)) if p.closed_at is not None}

    nothing_proven = (_search_page(writer, shown="1-1 of 40"), status_response(404), _html("<p>Hello</p>"))
    for search in nothing_proven:  # more pages than one, no search page, or not a list: closes nothing
        for _ in range(2):
            frozen_clock.advance(timedelta(hours=3))
            assert run_refresh(ctx, router(search), FakeTime()).runs[0].status == "ok"
    assert closed() == set()
    for _ in range(2):
        frozen_clock.advance(timedelta(hours=3))
        run_refresh(ctx, router(_search_page(writer, shown="1-1 of 1")), FakeTime())
    assert closed() == {"acme:oBBBBfw2"}


def test_jobvite_politeness(ctx: AppContext) -> None:
    """Undocumented pages: one request at a time on Jobvite's host, 1 s apart."""
    from employmentmaxxing.ingest.orchestrator import Orchestrator
    from emx_testing import ats_connectors

    _no_profiles(ctx)
    watch(ctx, "jobvite", "acme", "Acme")
    router = _details(Router().add(ACME, _html(_board("board_basic", {FPA, "oMt8AfwH"}))))
    fake = FakeTime()

    async def go() -> object:
        http = make_http(router, ctx.clock, fake)
        try:
            await Orchestrator(ctx, http, connectors=ats_connectors()).refresh()
            return http.limiters["jobs.jobvite.com"]
        finally:
            await http.aclose()

    limiter = asyncio.run(go())
    assert limiter.concurrency == 1 and limiter.max_in_flight == 1  # type: ignore[attr-defined]
    assert len(router.requests) == 3
    assert all(s >= 0.99 for s in fake.sleeps if s > 0)


def test_AT_SRC_02_03_04_jobvite(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02 idempotent; AT-SRC-03 retries; AT-SRC-04 long Retry-After."""
    _no_profiles(ctx)
    watch(ctx, "jobvite", "acme", "Acme")
    router = _details(Router().add(ACME, fixture_response("jobvite", "board_basic")))
    assert run_refresh(ctx, router, FakeTime()).runs[0].new == 27
    frozen_clock.advance(timedelta(hours=1))
    again = run_refresh(ctx, router, FakeTime()).runs[0]
    assert (again.new, again.updated) == (0, 0)
    frozen_clock.advance(timedelta(hours=1))
    blocked = Router().add(ACME, status_response(429))
    assert run_refresh(ctx, blocked, FakeTime()).runs[0].status == "rate_limited"
    assert blocked.count(ACME) == 4  # first try + three retries
    frozen_clock.advance(timedelta(hours=2))
    long_wait = Router().add(ACME, status_response(429, {"Retry-After": "7200"}))
    assert run_refresh(ctx, long_wait).runs[0].status == "rate_limited"


def test_jobvite_bad_answers_fail_the_run(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """A server error and a page that isn't a job list fail the run; no careers site (Jobvite redirects
    to its search page, or a 404) fails it with a plain reason."""
    watch(ctx, "jobvite", "globex", "Globex")
    (run,) = run_refresh(ctx, Router().add(GLOBEX, status_response(500))).runs
    assert run.status == "failed"
    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, Router().add(GLOBEX, _html("<html><body>Hello</body></html>"))).runs
    assert run.status == "failed" and "job list" in (run.error or "")
    frozen_clock.advance(timedelta(hours=1))
    gone = status_response(302, {"Location": "http://search.jobvite.com/?invalid=1"})
    (run,) = run_refresh(ctx, Router().add(GLOBEX, gone)).runs
    assert run.status == "failed" and "no careers site" in (run.error or "")


def test_jobvite_missing_board_is_not_found(ctx: AppContext) -> None:
    """A 404 for the list marks the company as not found, like a redirect."""
    watch(ctx, "jobvite", "acme", "Acme")
    (run,) = run_refresh(ctx, Router().add(ACME, status_response(404))).runs
    assert run.status == "failed" and "no careers site" in (run.error or "")
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_slug == "acme")).one()
        assert company.last_check_status == "not_found"


@pytest.mark.parametrize("slug", ["", "Acme", "acme/../x", "-acme", "acme.example"])
def test_jobvite_refuses_odd_company_names(slug: str) -> None:
    """Only a plain lowercase company name is ever put in a URL."""
    with pytest.raises(SourceError):
        careers_url(slug)


def test_jobvite_add_by_url(ctx: AppContext) -> None:
    """Adding a company by a job link reads the list once (no job pages) and names it from the page."""
    from employmentmaxxing.companies import add_company

    router = Router().add(ACME, fixture_response("jobvite", "board_basic"))

    async def go() -> Any:
        http = make_http(router, ctx.clock)
        try:
            return await add_company(
                ctx, f"https://jobs.jobvite.com/acme/job/{FPA}", http, resolver=public_resolver
            )
        finally:
            await http.aclose()

    result = asyncio.run(go())
    assert result.ok, result.message
    assert result.job_count == 27
    assert _detail_calls(router) == []
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_type == "jobvite")).one()
        assert (company.name, company.ats_slug) == ("Acme", "acme")


def test_jobvite_found_on_a_company_careers_page() -> None:
    """AT-DET-02: a careers page that links to the company's Jobvite site is detected as its board."""
    from employmentmaxxing.ingest.detect import detect

    page = "https://www.globex.example/careers"
    html = '<html><body><a href="https://jobs.jobvite.com/globex/jobs">Open roles</a></body></html>'
    router = Router().add(page, lambda request: httpx.Response(200, html=html, request=request))

    async def go() -> Any:
        http = make_http(router, FrozenClock(FETCHED))
        try:
            return await detect(page, http, resolver=public_resolver)
        finally:
            await http.aclose()

    found = asyncio.run(go())
    assert (found.ats_type, found.slug, found.board_url) == ("jobvite", "globex", GLOBEX)
