"""Jobs are closed only when they're gone, and open again when they're back (P-058 to P-061, P-071,
P-072)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Company, Job, JobEvent, Posting
from employmentmaxxing.domain import NormalizedPosting
from employmentmaxxing.ingest.liveness import closure_reason
from employmentmaxxing.ingest.ssrf import FetchedPage
from employmentmaxxing.ingest.store import Ingestor
from employmentmaxxing.maintenance import MaintenanceReport, after_refresh, run_nightly
from employmentmaxxing.runtime import AppContext
from emx_testing import (
    GH,
    FakeTime,
    Router,
    board,
    gh_job,
    insert_job,
    job_by_posting,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

DAY = timedelta(days=1)


def page(status: int, text: str = "", location: str | None = None) -> Callable[[httpx.Request], Any]:
    def respond(request: httpx.Request) -> httpx.Response:
        headers = {"location": location} if location else {}
        return httpx.Response(status, headers=headers, content=text.encode(), request=request)

    return respond


def nightly(ctx: AppContext, router: Router) -> MaintenanceReport:
    async def go() -> MaintenanceReport:
        http = make_http(router, ctx.clock, FakeTime())
        try:
            return await run_nightly(ctx, http, public_resolver)
        finally:
            await http.aclose()

    return asyncio.run(go())


def events(ctx: AppContext, job_id: int) -> list[str]:
    with ctx.session_factory() as session:
        found = session.scalars(select(JobEvent).where(JobEvent.job_id == job_id).order_by(JobEvent.id))
        return [e.kind for e in found]


def listing(source: str, job_id: str, **more: Any) -> NormalizedPosting:
    values: dict[str, Any] = {
        "title": "Copywriter",
        "company_name": "Globex",
        "url": f"https://example.com/{source}/{job_id}",
        "locations_raw": ("New York, NY",),
        "description_html": "<p>Write for Globex.</p>",
    }
    return NormalizedPosting(source=source, source_job_id=job_id, **{**values, **more})


def read(ctx: AppContext, source: str, *postings: NormalizedPosting, complete: bool = True) -> Any:
    with ctx.session_factory() as session, session.begin():
        return Ingestor(session, ctx.clock.now()).ingest(source, None, list(postings), complete=complete)


# ------------------------------------------------------------------------- P-058: link checks


def test_AT_LIVE_03_only_words_a_visitor_can_read_close_a_job() -> None:
    """AT-LIVE-03 / P-058: career sites ship every message they may show inside their scripts."""
    url = "https://acme.com/jobs/7"
    messages = json.dumps({"closed": "We are no longer accepting applications", "404": "Job not found"})
    alive = f"<h1>Copywriter</h1><script>window.i18n = {messages}</script><p>Apply now</p>"
    assert closure_reason(url, FetchedPage(url, 200, {}, alive.encode())) is None
    gone = "<h1>Copywriter</h1><p>This position has\n been <b>filled</b>.</p>"
    assert closure_reason(url, FetchedPage(url, 200, {}, gone.encode())) == (
        'the page says "position has been filled"'
    )


@pytest.mark.parametrize(
    ("start", "end", "gone"),
    [
        ("https://acme.com/careers?gh_jid=4567", "https://www.acme.com/careers?gh_jid=4567", False),
        ("http://acme.com/careers?gh_jid=4567", "https://acme.com/careers?gh_jid=4567", False),
        ("https://acme.com/careers?gh_jid=4567", "https://acme.com/careers/?gh_jid=4567&lang=en", False),
        ("https://acme.com/jobs?id=7&utm_source=x", "https://www.acme.com/jobs?id=7", False),
        ("https://acme.com/careers?gh_jid=4567", "https://www.acme.com/careers", True),
        ("https://acme.com/careers?gh_jid=4567", "https://www.acme.com/careers?gh_jid=1", True),
        ("https://acme.com/jobs/7?ref=a", "https://acme.com/careers?ref=a", True),
        ("https://acme.com/jobs/7", "https://acme.com/", True),
        ("https://acme.com/jobs/7", "https://acme.com/jobs/7-copywriter", False),
    ],
)
def test_AT_LIVE_03_a_redirect_that_keeps_the_job_is_not_a_closure(start: str, end: str, gone: bool) -> None:
    """AT-LIVE-03 / P-058: only the host or the scheme moved, and the job is still in the address."""
    reason = closure_reason(start, FetchedPage(end, 200, {}, b"<h1>Copywriter</h1>"))
    assert (reason == "the job link now redirects to a general page") is gone
    assert gone or reason is None


# ----------------------------------------------------------------------- P-059: open again


def _saved(ctx: AppContext, url: str) -> int:
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        job: Job = insert_job(session, source="remotive", posted=now, now=now, url=url, state="saved")
        return job.id


def _still_listed(ctx: AppContext, job_id: int) -> None:
    """The source lists the job again, unchanged."""
    with ctx.session_factory() as session, session.begin():
        job = session.get(Job, job_id)
        assert job is not None
        job.last_seen_at = ctx.clock.now()


def _status(ctx: AppContext, job_id: int) -> str:
    with ctx.session_factory() as session:
        job = session.get(Job, job_id)
        assert job is not None
        return job.status


def test_a_job_closed_by_its_link_is_checked_once_more(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """P-059: its source still lists it, so a passing 404 doesn't close it for good."""
    url = "https://jobs.example.com/7"
    job_id = _saved(ctx, url)
    router = Router().add(url, page(404), page(503), page(200, "<h1>Copywriter</h1>"))
    assert nightly(ctx, router).closed == 1
    frozen_clock.advance(DAY)
    assert nightly(ctx, router).links_checked == 0  # nobody lists it any more: nothing to look at
    _still_listed(ctx, job_id)
    unclear = nightly(ctx, router)
    assert (unclear.links_checked, unclear.reopened) == (1, 0)  # a 503 says nothing either way
    assert nightly(ctx, router).links_checked == 0  # once a day at most
    frozen_clock.advance(DAY)
    back = nightly(ctx, router)
    assert (back.links_checked, back.reopened, back.closed) == (1, 1, 0)
    assert _status(ctx, job_id) == "open" and events(ctx, job_id)[-2:] == ["closed", "reopened"]


def test_a_second_look_that_finds_it_gone_is_the_last(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """P-059: job boards go on listing dead jobs for weeks; two looks are enough."""
    url = "https://jobs.example.com/7"
    job_id = _saved(ctx, url)
    router = Router().add(url, page(404))
    nightly(ctx, router)
    for looks in (1, 0, 0):
        frozen_clock.advance(DAY)
        _still_listed(ctx, job_id)
        assert nightly(ctx, router).links_checked == looks
    assert _status(ctx, job_id) == "closed" and router.count(url) == 2


@pytest.mark.parametrize("later", ["2027-01-20", None])
def test_AT_LIVE_02_a_new_closing_date_opens_the_job_again(
    ctx: AppContext, frozen_clock: FrozenClock, later: str | None
) -> None:
    """AT-LIVE-02 / P-059: the employer extends the date, or takes it away."""
    from employmentmaxxing.normalize.dates import parse_closing

    def dated(closes: str | None) -> NormalizedPosting:
        return listing("usajobs", "8", valid_through=parse_closing(closes))

    read(ctx, "usajobs", dated("2026-12-10"))
    frozen_clock.advance(3 * DAY)
    after_refresh(ctx, [])
    job, _ = job_by_posting(ctx, "8")
    assert job.status == "closed"
    frozen_clock.advance(DAY)
    read(ctx, "usajobs", dated("2026-12-10"))  # still listed, still over
    assert after_refresh(ctx, []).reopened == 0
    frozen_clock.advance(DAY)
    read(ctx, "usajobs", dated(later))
    report = after_refresh(ctx, [])
    job, _ = job_by_posting(ctx, "8")
    assert (job.status, job.closed_at, report.reopened) == ("open", None, 1)
    assert events(ctx, job.id)[-2:] == ["closed", "reopened"]


def test_a_date_that_passes_is_not_undone_by_a_working_link(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """P-059: only a job that a link check closed is opened by one."""
    from employmentmaxxing.normalize.dates import parse_closing

    url = "https://example.com/usajobs/8"
    read(ctx, "usajobs", listing("usajobs", "8", valid_through=parse_closing("2026-12-10")))
    job, _ = job_by_posting(ctx, "8")
    from employmentmaxxing.db.models import UserJobState

    with ctx.session_factory() as session, session.begin():
        session.add(UserJobState(job_id=job.id, state="saved", updated_at=ctx.clock.now()))
    router = Router().add(url, page(200, "<h1>Writer</h1>"))
    frozen_clock.advance(3 * DAY)
    assert nightly(ctx, router).links_checked == 1  # picked while open, closed by its date meanwhile
    assert _status(ctx, job.id) == "closed"
    frozen_clock.advance(DAY)
    _still_listed(ctx, job.id)
    assert nightly(ctx, router).links_checked == 0


# ------------------------------------------------------------------- P-071: to the end of the day


def test_AT_LIVE_02_a_job_stays_open_through_its_closing_day(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """AT-LIVE-02 / P-071: "closes 2026-12-10" is open all of the 10th, on the west coast too."""
    from employmentmaxxing.connectors.ats.jsonld import JsonLdConnector
    from employmentmaxxing.connectors.base import RawPosting

    item = {"title": "Writer", "hiringOrganization": {"name": "Globex"}, "validThrough": "2026-12-10"}
    raw = RawPosting({**item, "_page_url": "https://globex.example/jobs/1"})
    posting = JsonLdConnector().normalize(raw, ctx.clock.now())
    read(ctx, "jsonld", posting)
    frozen_clock.advance(datetime.fromisoformat("2026-12-10T23:30:00-08:00") - ctx.clock.now())
    after_refresh(ctx, [])
    assert job_by_posting(ctx, posting.source_job_id)[0].status == "open"
    frozen_clock.advance(timedelta(hours=3))
    after_refresh(ctx, [])
    assert job_by_posting(ctx, posting.source_job_id)[0].status == "closed"


# ---------------------------------------------------------------- P-060: boards nobody reads


def test_a_board_that_is_gone_vouches_for_nothing(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """P-060: ten days after the board was last read its jobs go stale and lose "On company site";
    one that another source still lists stays open. Reading the board again brings both back."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    items = board(gh_job(1, "Copywriter", posted), gh_job(2, "Editor", posted))
    run_refresh(ctx, Router().add(GH, items))
    elsewhere = listing("remotive", "r2", title="Editor", company_name="Acme")
    read(ctx, "remotive", elsewhere)
    missing = Router().add(GH, status_response(404))
    frozen_clock.advance(9 * DAY)
    run_refresh(ctx, missing)
    assert [job_by_posting(ctx, i)[0].status for i in ("1", "2")] == ["open", "open"]
    assert job_by_posting(ctx, "1")[0].verified
    frozen_clock.advance(2 * DAY)
    read(ctx, "remotive", elsewhere)
    run_refresh(ctx, missing)
    alone, shared = job_by_posting(ctx, "1")[0], job_by_posting(ctx, "2")[0]
    assert (alone.status, alone.verified) == ("stale", False)
    assert (shared.status, shared.verified) == ("open", False)
    for job in (alone, shared):
        assert "V1" not in {line["signal_id"] for line in job.score_breakdown}
    frozen_clock.advance(8 * DAY)  # a missing board is tried again after a week
    run_refresh(ctx, Router().add(GH, items))
    for posting_id in ("1", "2"):
        job, _ = job_by_posting(ctx, posting_id)
        assert (job.status, job.verified) == ("open", True)
        assert "V1" in {line["signal_id"] for line in job.score_breakdown}


def test_any_refresh_takes_the_mark_from_a_board_that_is_gone(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """P-060: without waiting for the nightly pass, and with the score to match."""
    watch(ctx, "greenhouse", "acme", "Acme")
    run_refresh(ctx, Router().add(GH, board(gh_job(1, "Editor", ctx.clock.now() - DAY))))
    frozen_clock.advance(11 * DAY)
    read(ctx, "remotive", listing("remotive", "r1", title="Editor", company_name="Acme"))
    before = job_by_posting(ctx, "1")[0]
    assert before.verified and before.id == job_by_posting(ctx, "r1")[0].id
    after_refresh(ctx, [])
    job, _ = job_by_posting(ctx, "1")
    assert (job.status, job.verified) == ("open", False)
    assert "V1" not in {line["signal_id"] for line in job.score_breakdown}


def test_a_saved_job_of_a_board_that_is_gone_gets_its_link_checked(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """P-060 / FR-504: while the board is read it vouches for the job; after that the link does."""
    now = ctx.clock.now()
    url = "https://boards.greenhouse.io/acme/jobs/1"
    with ctx.session_factory() as session:
        job_id = insert_job(session, source="greenhouse", posted=now, now=now, url=url, state="saved").id
    router = Router().add(url, page(404))
    assert nightly(ctx, router).links_checked == 0
    frozen_clock.advance(11 * DAY)
    assert nightly(ctx, router).links_checked == 1
    assert _status(ctx, job_id) == "closed"


# ------------------------------------------------------------------------------ P-061: reposts


def test_AT_REPOST_01_one_role_listed_twice_at_once_is_not_a_repost(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """AT-REPOST-01 / P-061: a board's first read finds the role under three ids, and so does the next."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    items = board(*(gh_job(i, "Copywriter", posted) for i in (100, 101, 102)))
    for _ in range(2):
        run_refresh(ctx, Router().add(GH, items))
        frozen_clock.advance(timedelta(hours=6))
    job, _ = job_by_posting(ctx, "100")
    assert (job.repost_count, job.status) == (0, "open") and "reposted" not in events(ctx, job.id)
    assert job_by_posting(ctx, "102")[0].id == job.id


@pytest.mark.parametrize(
    ("change", "same"),
    [
        ({}, True),
        ({"content": "&lt;p&gt;Another team.&lt;/p&gt;"}, False),
        ({"title": "Copywriter (Brand)"}, False),
        ({"location": {"name": "New York, NY; Remote"}}, False),
    ],
)
def test_AT_REPOST_01_a_second_id_beside_the_first_counts_only_when_it_is_the_same(
    ctx: AppContext, frozen_clock: FrozenClock, change: dict[str, Any], same: bool
) -> None:
    """AT-REPOST-01 / P-061, the owner's rule (D-111): word for word the same listing again is a
    repost; anything else is another opening, with a job of its own (P-142)."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    first = gh_job(100, "Copywriter", posted)
    run_refresh(ctx, Router().add(GH, board(first)))
    frozen_clock.advance(timedelta(hours=6))
    second = gh_job(300, "Copywriter", posted) | change
    run_refresh(ctx, Router().add(GH, board(first, second)))
    job, _ = job_by_posting(ctx, "300")
    assert (job.id == job_by_posting(ctx, "100")[0].id) is same
    assert job.repost_count == int(same) and events(ctx, job.id).count("reposted") == int(same)


def test_AT_REPOST_01_an_id_that_replaces_the_first_is_a_repost(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """AT-REPOST-01 / P-061: the old listing came down as the new one went up, whatever it says."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    run_refresh(ctx, Router().add(GH, board(gh_job(100, "Copywriter", posted))))
    frozen_clock.advance(timedelta(hours=6))
    new = gh_job(300, "Copywriter", posted) | {"content": "&lt;p&gt;Rewritten.&lt;/p&gt;"}
    run_refresh(ctx, Router().add(GH, board(new)))
    assert job_by_posting(ctx, "300")[0].repost_count == 1


def test_a_partly_read_source_does_not_prove_the_first_id_is_gone(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """P-061: a job site's search shows a part of it, so the first id may well be up still. Only the
    same listing again counts there, or one that comes after the first has gone unseen for days."""
    read(ctx, "remotive", listing("remotive", "a"))
    frozen_clock.advance(DAY)
    other = listing("remotive", "b", description_html="<p>Another team at Globex.</p>")
    assert read(ctx, "remotive", other).reposts == 0
    frozen_clock.advance(DAY)
    assert read(ctx, "remotive", listing("remotive", "c", description_html="")).reposts == 0
    frozen_clock.advance(11 * DAY)
    after_refresh(ctx, [])
    assert job_by_posting(ctx, "a")[0].status == "stale"
    assert read(ctx, "remotive", listing("remotive", "d", description_html="<p>New.</p>")).reposts == 1
    assert job_by_posting(ctx, "d")[0].status == "open"


def test_the_same_listing_again_on_a_partly_read_source(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """P-061: compared with what's stored, since the first isn't in this read."""
    read(ctx, "remotive", listing("remotive", "a"))
    frozen_clock.advance(DAY)
    assert read(ctx, "remotive", listing("remotive", "b")).reposts == 1


# --------------------------------------------------------------------- P-072: hidden employers


def test_jobs_of_hidden_employers_are_never_merged_by_name(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """P-072: "Unknown (Superpath)" is many employers. Only a link to the same board job joins them."""
    hidden = {"company_name": "Unknown (Superpath)"}
    board_job = "https://boards.greenhouse.io/acme/jobs/7"
    read(
        ctx,
        "superpath",
        listing("superpath", "a", **hidden),
        listing("superpath", "b", **hidden),
        listing("superpath", "c", **hidden, direct_url=board_job),
    )
    frozen_clock.advance(DAY)
    read(ctx, "remotive", listing("remotive", "d", company_name="Confidential", direct_url=board_job))
    ids = {name: job_by_posting(ctx, name)[0].id for name in "abcd"}
    assert len({ids["a"], ids["b"], ids["c"]}) == 3 and ids["c"] == ids["d"]
    assert {job_by_posting(ctx, name)[0].repost_count for name in "abcd"} == {0}


def test_a_watched_board_is_one_employer_whatever_it_is_called(ctx: AppContext) -> None:
    """P-072: a company's own board says who is hiring, even if its name reads like a stand-in."""
    watch(ctx, "greenhouse", "acme", "Stealth Startup")
    named = {"company_name": "Stealth Startup"}
    with ctx.session_factory() as session, session.begin():
        company = session.scalars(select(Company)).one()
        both = [listing("greenhouse", "1", **named), listing("greenhouse", "2", **named)]
        stats = Ingestor(session, ctx.clock.now()).ingest("greenhouse", company, both)
    assert (stats.new_postings, stats.new_jobs) == (2, 1)
    with ctx.session_factory() as session:
        assert len(set(session.scalars(select(Posting.job_id)))) == 1
