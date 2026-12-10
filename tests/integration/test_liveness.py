"""Liveness, reposts and refreshed dates (AT-LIVE-01..03, AT-REPOST-01, AT-DATE-02, FR-503)."""

from __future__ import annotations

import asyncio
import copy
import html
import re
from datetime import datetime, timedelta
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application, Company, Job, JobEvent, Posting
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence
from employmentmaxxing.ingest.liveness import LivenessStats, record_board_fetch
from employmentmaxxing.ingest.store import Ingestor
from employmentmaxxing.maintenance import after_refresh, run_nightly
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import (
    FakeTime,
    Router,
    fixture_body,
    fixture_response,
    insert_job,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
ORIGIN = "http://127.0.0.1:8765"


def gh_job(job_id: int, title: str, published: datetime, place: str = "New York, NY") -> dict[str, Any]:
    """A Greenhouse board item built from the recorded fixture's shape."""
    item = copy.deepcopy(fixture_body("greenhouse", "board_basic")["jobs"][0])
    item.update(
        id=job_id,
        title=title,
        first_published=published.isoformat(),
        updated_at=published.isoformat(),
        absolute_url=f"https://boards.greenhouse.io/acme/jobs/{job_id}",
        location={"name": place},
        metadata=[],
        offices=[],
    )
    return item


def board(*items: dict[str, Any]) -> Any:
    return status_response(200, body={"jobs": list(items), "meta": {"total": len(items)}})


def job_by_posting(ctx: AppContext, source_job_id: str) -> tuple[Job, Posting]:
    with ctx.session_factory() as session:
        posting = session.scalars(select(Posting).where(Posting.source_job_id == source_job_id)).one()
        job = session.get(Job, posting.job_id)
        assert job is not None
        session.expunge_all()
        return job, posting


def test_AT_LIVE_01_two_misses_close_a_board_job(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-LIVE-01: one miss keeps it open; a failed fetch counts nothing; the second miss closes it."""
    watch(ctx, "greenhouse", "acme", "Acme")
    now = frozen_clock.now()
    keep, drop = (
        gh_job(1, "Copywriter", now - timedelta(days=3)),
        gh_job(2, "Editor", now - timedelta(days=3)),
    )
    run_refresh(ctx, Router().add(GH, board(keep, drop)))
    frozen_clock.advance(timedelta(hours=6))
    (run,) = run_refresh(ctx, Router().add(GH, board(keep))).runs
    job, posting = job_by_posting(ctx, "2")
    assert (job.status, posting.missing_count, posting.closed_at, run.closed) == ("open", 1, None, 0)
    frozen_clock.advance(timedelta(hours=6))
    (failed,) = run_refresh(ctx, Router().add(GH, status_response(500)), FakeTime()).runs
    assert failed.status == "failed"
    assert job_by_posting(ctx, "2")[1].missing_count == 1
    frozen_clock.advance(timedelta(hours=6))
    second_miss = frozen_clock.now()
    (run,) = run_refresh(ctx, Router().add(GH, board(keep))).runs
    job, posting = job_by_posting(ctx, "2")
    assert (job.status, posting.missing_count, run.closed) == ("closed", 2, 1)
    assert job.closed_at == second_miss and posting.closed_at == second_miss and job.verified is False
    assert job.score is not None  # closed jobs keep their last score
    assert job_by_posting(ctx, "1")[0].status == "open"
    with ctx.session_factory() as session:
        kinds = [e.kind for e in session.scalars(select(JobEvent).where(JobEvent.job_id == job.id))]
        assert kinds.count("closed") == 1
        company = session.scalars(select(Company)).one()
        assert company.ats_meta["complete_fetch_at"] == second_miss.isoformat()


def test_AT_REPOST_01_new_id_reopens_the_old_job(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-REPOST-01: id 100 closes; 10 days later id 200 (same company, title, place) joins job A."""
    watch(ctx, "greenhouse", "acme", "Acme")
    start = frozen_clock.now()
    original = start - timedelta(days=2)
    run_refresh(ctx, Router().add(GH, board(gh_job(100, "Senior Copywriter", original))))
    for _ in range(2):
        frozen_clock.advance(timedelta(hours=12))
        run_refresh(ctx, Router().add(GH, board()))
    job_a, _ = job_by_posting(ctx, "100")
    assert job_a.status == "closed"
    frozen_clock.advance(timedelta(days=10))
    (run,) = run_refresh(
        ctx, Router().add(GH, board(gh_job(200, "Senior Copywriter", frozen_clock.now())))
    ).runs
    assert (run.new, run.status) == (1, "ok")
    job, _ = job_by_posting(ctx, "200")
    assert job.id == job_a.id and job.repost_count == 1 and job.status == "open" and job.closed_at is None
    assert job.best_posted_at == original and job.posted_confidence == "exact" and job.date_refreshed
    with ctx.session_factory() as session:
        assert len(session.scalars(select(Job)).all()) == 1
        kinds = [e.kind for e in session.scalars(select(JobEvent).where(JobEvent.job_id == job.id))]
        assert kinds.count("reposted") == 1 and "reopened" in kinds
    assert "R1" in {line["signal_id"] for line in job.score_breakdown}


def test_repost_while_the_old_id_is_still_listed(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """FR-409: the same board listing the role under a second id is a repost; another source isn't."""
    watch(ctx, "greenhouse", "acme", "Acme")
    now = frozen_clock.now()
    run_refresh(ctx, Router().add(GH, board(gh_job(100, "Copywriter", now - timedelta(days=1)))))
    frozen_clock.advance(timedelta(hours=2))
    both = board(gh_job(100, "Copywriter", now - timedelta(days=1)), gh_job(300, "Copywriter", now))
    run_refresh(ctx, Router().add(GH, both))
    job, _ = job_by_posting(ctx, "300")
    assert job.repost_count == 1 and job.status == "open"
    with ctx.session_factory() as session:
        other = NormalizedPosting(
            source="remotive",
            source_job_id="r-1",
            title="Copywriter",
            company_name="Acme",
            url="https://remotive.com/remote-jobs/writing/copywriter-1",
            locations_raw=("New York, NY",),
        )
        Ingestor(session, frozen_clock.now()).ingest("remotive", None, [other])
        session.commit()
    job, _ = job_by_posting(ctx, "r-1")
    assert job.repost_count == 1  # a duplicate on another site, not a repost


def test_incomplete_board_reads_close_only_after_stale_days(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """FR-501: a partial board read (keyword search, page cap) never counts misses."""
    now = frozen_clock.now()
    with ctx.session_factory() as session:
        job = insert_job(session, source="workday", posted=now - timedelta(days=2), now=now)
        company = session.scalars(select(Company)).one()
        stats = record_board_fetch(
            session,
            source="workday",
            company=company,
            seen_ids=set(),
            now=now,
            complete=False,
            stale_after=timedelta(days=10),
        )
        posting = session.scalars(select(Posting)).one()
        assert (posting.missing_count, posting.closed_at, stats.closed_postings) == (0, None, 0)
        later = now + timedelta(days=11)
        stats = record_board_fetch(
            session,
            source="workday",
            company=company,
            seen_ids=set(),
            now=later,
            complete=False,
            stale_after=timedelta(days=10),
        )
        assert posting.closed_at == later and stats.closed_jobs == 1
        assert session.get(Job, job.id).status == "closed"  # type: ignore[union-attr]
        assert (
            record_board_fetch(
                session,
                source="jsonld",
                company=company,
                seen_ids=set(),
                now=later,
                complete=True,
                stale_after=timedelta(days=10),
            )
            == LivenessStats()
        )


def test_AT_LIVE_02_stale_and_closing_dates(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-LIVE-02: unseen 10+ days -> stale (back to open when seen); past ApplicationCloseDate -> closed."""
    ctx.paths.role_profiles_path.write_text(
        "profiles:\n  - id: w\n    name: W\n    sources: {usajobs_category_codes: ['1082']}\n",
        encoding="utf-8",
    )
    ctx.secrets["USAJOBS_API_KEY"] = "key-12345678"
    ctx.contact_email = "tester@example.com"
    run_refresh(
        ctx,
        Router().add("https://data.usajobs.gov/api/search", fixture_response("usajobs", "search_basic")),
        sources=["usajobs"],
    )
    assert job_by_posting(ctx, "800000001")[0].status == "open"  # closes 2026-12-16
    assert job_by_posting(ctx, "800000002")[0].status == "closed"  # closed 2026-12-01
    now = frozen_clock.now()
    with ctx.session_factory() as session:
        remote = insert_job(
            session, source="remotive", posted=now - timedelta(days=1), now=now, title="Blog Writer"
        )
    frozen_clock.advance(timedelta(days=9))
    assert after_refresh(ctx, []).closed == 1
    assert job_by_posting(ctx, "800000001")[0].status == "closed"  # its closing date (12-16) has passed
    assert job_by_posting(ctx, f"remotive-{remote.id}")[0].status == "open"
    frozen_clock.advance(timedelta(days=2))
    report = after_refresh(ctx, [])
    assert job_by_posting(ctx, f"remotive-{remote.id}")[0].status == "stale" and report.stale == 1
    with ctx.session_factory() as session:
        job = session.get(Job, remote.id)
        assert job is not None
        job.last_seen_at = frozen_clock.now()
        session.commit()
    assert after_refresh(ctx, []).reopened == 1
    assert job_by_posting(ctx, f"remotive-{remote.id}")[0].status == "open"


def _page(status: int, text: str = "", location: str | None = None) -> Any:
    def respond(request: httpx.Request) -> httpx.Response:
        headers = {"location": location} if location else {}
        return httpx.Response(status, headers=headers, content=text.encode(), request=request)

    return respond


def test_AT_LIVE_03_saved_job_link_checks(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-LIVE-03: 404, 410, redirect home and closure phrases close saved jobs; daily; never LinkedIn."""
    now = frozen_clock.now()
    urls = {
        "gone": "https://jobs.example.com/listing/404",
        "deleted": "https://jobs.example.com/listing/410",
        "moved": "https://jobs.example.com/listing/redirected",
        "filled": "https://jobs.example.com/listing/filled",
        "alive": "https://jobs.example.com/listing/alive",
        "linkedin": "https://www.linkedin.com/jobs/view/123",
        "applied": "https://jobs.example.com/listing/applied",
    }
    ids: dict[str, int] = {}
    with ctx.session_factory() as session:
        for name, url in urls.items():
            state = None if name == "applied" else "saved"
            ids[name] = insert_job(
                session, source="remotive", posted=now, now=now, title=name, url=url, state=state
            ).id
        session.add(Application(job_id=ids["applied"], status="applied", created_at=now, updated_at=now))
        board_backed = insert_job(
            session, source="greenhouse", posted=now, now=now, title="board", state="saved"
        ).id
        unsaved = insert_job(session, source="remotive", posted=now, now=now, title="unsaved").id
        session.commit()
    router = (
        Router()
        .add(urls["gone"], _page(404))
        .add(urls["deleted"], _page(410))
        .add(urls["moved"], _page(302, location="https://jobs.example.com/"))
        .add("https://jobs.example.com/", _page(200, "<h1>Welcome to our careers site</h1>"))
        .add(
            urls["filled"],
            _page(
                200,
                "<p>Sorry, this position\n has been filled.</p>"
                "<p>We are no longer accepting\napplications.</p>",
            ),
        )
        .add(urls["alive"], _page(200, "<h1>Writer</h1><p>Apply now</p>"))
        .add(urls["applied"], _page(200, "<p>This job has expired.</p>"))
    )

    async def nightly() -> int:
        http = make_http(router, ctx.clock, FakeTime())
        try:
            return (await run_nightly(ctx, http, public_resolver)).links_checked
        finally:
            await http.aclose()

    assert asyncio.run(nightly()) == 6
    status = {name: job_by_posting(ctx, f"remotive-{job_id}")[0].status for name, job_id in ids.items()}
    assert status == {
        "gone": "closed",
        "deleted": "closed",
        "moved": "closed",
        "filled": "closed",
        "alive": "open",
        "linkedin": "open",
        "applied": "closed",
    }
    assert "linkedin.com" not in router.hosts()
    with ctx.session_factory() as session:
        reasons = {
            e.job_id: e.detail["reason"]
            for e in session.scalars(select(JobEvent).where(JobEvent.kind == "closed"))
        }
        assert reasons[ids["gone"]] == "the job page answered HTTP 404"
        assert reasons[ids["moved"]] == "the job link now redirects to a general page"
        assert reasons[ids["filled"]] == 'the page says "no longer accepting applications"'
        assert session.get(Job, board_backed).url_checked_at is None  # type: ignore[union-attr]
        assert session.get(Job, unsaved).url_checked_at is None  # type: ignore[union-attr]
    before = len(router.requests)
    frozen_clock.advance(timedelta(hours=12))
    assert asyncio.run(nightly()) == 0 and len(router.requests) == before  # once a day at most
    frozen_clock.advance(timedelta(hours=13))
    assert asyncio.run(nightly()) == 1  # only the job that is still open


def test_AT_DATE_02_board_refreshed_date(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-DATE-02: first seen 23 days ago, LinkedIn claims 1 day ago -> 23 days ago, flagged, both shown."""
    now = frozen_clock.now()
    first = NormalizedPosting(
        source="adzuna",
        source_job_id="a-1",
        title="Content Writer",
        company_name="Globex",
        url="https://www.adzuna.com/land/ad/1",
        locations_raw=("Remote - US",),
    )
    claim = NormalizedPosting(
        source="linkedin",
        source_job_id="li-1",
        title="Content Writer",
        company_name="Globex",
        url="https://www.linkedin.com/jobs/view/1",
        locations_raw=("Remote - US",),
        posted_claim_at=now - timedelta(days=1),
        posted_confidence=PostedConfidence.APPROX,
        posted_claim_text="1 day ago",
    )
    with ctx.session_factory() as session:
        Ingestor(session, now - timedelta(days=23)).ingest("adzuna", None, [first])
        session.commit()
        Ingestor(session, now).ingest("linkedin", None, [claim])
        session.commit()
    job, _ = job_by_posting(ctx, "li-1")
    assert job.best_posted_at == now - timedelta(days=23) and job.date_refreshed is True
    assert job.posted_confidence == "lower_bound"
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        results = html.unescape(client.get("/search", params={"posted_within": "any"}).text)
    card = re.search(rf'<article[^>]*id="job-{job.id}".*?</article>', results, re.S)
    # Relative times round 23 days to weeks; the exact date is in the badge's tooltip.
    assert card and "LinkedIn shows: 1 day ago · First seen: 3 weeks ago" in card.group(0)
    assert "Posted 3 weeks ago" in card.group(0) and 'datetime="2026-11-16T15:00:00+00:00"' in card.group(0)
    assert "Date refreshed" in card.group(0)


def test_contradicted_by_the_company_board(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """FR-503: a fresh full read of the company's board without the job contradicts it, for 48 hours."""
    now = frozen_clock.now()
    with ctx.session_factory() as session:
        job_id = insert_job(
            session, source="linkedin", posted=now - timedelta(days=1), now=now, confidence="approx"
        ).id
    watch(ctx, "greenhouse", "acme", "Acme")
    run_refresh(ctx, Router().add(GH, board(gh_job(5, "Editor", now))))
    with ctx.session_factory() as session:
        job = session.get(Job, job_id)
        assert job is not None and job.contradicted and job.score == 30
        assert session.scalars(select(JobEvent).where(JobEvent.kind == "contradicted")).one().job_id == job_id
    frozen_clock.advance(timedelta(days=3))
    run_refresh(ctx, Router().add(GH, status_response(503)), FakeTime())
    with ctx.session_factory() as session:
        job = session.get(Job, job_id)
        assert job is not None and not job.contradicted  # the last good read is too old to count
        assert "V2" not in {line["signal_id"] for line in job.score_breakdown}


def test_seen_again_reopens_closed_postings(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    watch(ctx, "greenhouse", "acme", "Acme")
    now = frozen_clock.now()
    item = gh_job(7, "Copywriter", now - timedelta(days=1))
    run_refresh(ctx, Router().add(GH, board(item)))
    for _ in range(2):
        frozen_clock.advance(timedelta(hours=3))
        run_refresh(ctx, Router().add(GH, board()))
    assert job_by_posting(ctx, "7")[0].status == "closed"
    frozen_clock.advance(timedelta(hours=3))
    run_refresh(ctx, Router().add(GH, board(item)))
    job, posting = job_by_posting(ctx, "7")
    assert (job.status, posting.closed_at, job.repost_count) == ("open", None, 0)
