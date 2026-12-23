"""Every opening on an employer's board is a job of its own, also those that older versions merged, and
stored jobs are worked out again after an update (P-142 to P-145, D-112)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event, func, select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application, Job, JobEvent, Posting, UserJobState
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence
from employmentmaxxing.ingest.store import Ingestor
from employmentmaxxing.runtime import AppContext
from emx_testing import GH, Router, board, gh_job, job_by_posting, run_refresh, watch

DAY = timedelta(days=1)
HOURS = timedelta(hours=6)


def text(words: str) -> dict[str, str]:
    return {"content": f"&lt;p&gt;{words}&lt;/p&gt;"}


def refresh(ctx: AppContext, *items: dict[str, Any]) -> Any:
    return run_refresh(ctx, Router().add(GH, board(*items)))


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


def jobs(ctx: AppContext, *posting_ids: str) -> list[int]:
    return [job_by_posting(ctx, i)[0].id for i in posting_ids]


def events(ctx: AppContext, job_id: int, kind: str) -> list[datetime]:
    with ctx.session_factory() as session:
        found = select(JobEvent.at).where(JobEvent.job_id == job_id, JobEvent.kind == kind)
        return list(session.scalars(found.order_by(JobEvent.id)))


def all_jobs(ctx: AppContext) -> int:
    with ctx.session_factory() as session:
        return session.scalar(select(func.count(Job.id))) or 0


def merged_by_an_older_version(ctx: AppContext, gone: str, into: str) -> None:
    """Put two postings together as D-047 did: one job, under the later one's title, "Reposted" now."""
    with ctx.session_factory() as session, session.begin():
        rows = {row.source_job_id: row for row in session.scalars(select(Posting))}
        kept, lost = session.get(Job, rows[into].job_id), session.get(Job, rows[gone].job_id)
        assert kept is not None and lost is not None and kept.id != lost.id
        rows[gone].job_id = kept.id
        kept.posted_claims = [*lost.posted_claims, *kept.posted_claims]
        kept.first_seen_at = min(kept.first_seen_at, lost.first_seen_at)
        for created in session.scalars(
            select(JobEvent).where(JobEvent.job_id == kept.id, JobEvent.kind == "created")
        ):
            created.at = kept.first_seen_at
        kept.repost_count, kept.date_refreshed = 1, True
        session.add(JobEvent(job_id=kept.id, kind="date_refreshed", at=ctx.clock.now(), detail={}))
        source = rows[into].source
        session.add(JobEvent(job_id=kept.id, kind="reposted", at=ctx.clock.now(), detail={"source": source}))
        session.flush()
        session.delete(lost)


def older_version(ctx: AppContext) -> None:
    """Mark every posting as stored before the rules had a number."""
    with ctx.session_factory() as session, session.begin():
        for row in session.scalars(select(Posting)):
            row.content_hash = "a" * 64


# ------------------------------------------------------------------- P-142: what the board lists


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({"title": "Security Engineer"}, {"title": "Senior Security Engineer"}),
        ({"title": "Product Marketing Manager"}, {"title": "Marketing Manager"}),
        ({"title": "Clinical Coordinator, Oncology"}, {"title": "Clinical Coordinator, Neurology"}),
        ({"title": "Security Engineer"} | text("Red team."), {"title": "Security Engineer"} | text("Cloud.")),
        ({"title": "Software Engineer, Global Payments"}, {"title": "Software Engineer, Virtual Reality"}),
    ],
)
def test_AT_DEDUP_02_two_openings_on_one_board_are_two_jobs(
    ctx: AppContext, frozen_clock: FrozenClock, first: dict[str, Any], second: dict[str, Any]
) -> None:
    """AT-DEDUP-02 / P-142: both are found, under their own titles, and neither is "Reposted"."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    one, two = gh_job(100, "", posted) | first, gh_job(200, "", posted) | second
    refresh(ctx, one, two)
    frozen_clock.advance(HOURS)
    refresh(ctx, two, one)
    assert all_jobs(ctx) == 2
    for job_id, item in (("100", one), ("200", two)):
        job, _ = job_by_posting(ctx, job_id)
        assert (job.title, job.repost_count, job.status) == (item["title"], 0, "open")
        assert "R1" not in {line["signal_id"] for line in job.score_breakdown}


def test_AT_DEDUP_02_an_opening_added_beside_another_is_a_job(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """AT-DEDUP-02 / P-142: also when it comes days after the first; a third that repeats one of them
    word for word joins that one."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    red = gh_job(100, "Security Engineer", posted) | text("Red team.")
    refresh(ctx, red)
    frozen_clock.advance(3 * DAY)
    cloud = gh_job(200, "Security Engineer", posted) | text("Cloud.")
    refresh(ctx, red, cloud)
    frozen_clock.advance(3 * DAY)
    again = gh_job(300, "Security Engineer", posted) | text("Red team.")
    refresh(ctx, red, cloud, again)
    first, second, third = jobs(ctx, "100", "200", "300")
    assert first != second and third == first
    assert [job_by_posting(ctx, i)[0].repost_count for i in ("100", "200")] == [1, 0]


def test_without_descriptions_the_title_and_place_decide(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """P-142: some boards' details are read for a few jobs only. The same title in the same place is
    one job until both descriptions are known, and two when they turn out to differ."""
    bare = {"description_html": "", "company_name": "Globex"}
    short = {"locations_raw": ("New York, NY, United States",)}
    read(ctx, "workday", listing("workday", "a"), listing("workday", "b", **bare, **short), complete=False)
    read(ctx, "workday", listing("workday", "c", **bare, title="Copywriter, Brand"), complete=False)
    a, b, c = jobs(ctx, "a", "b", "c")
    assert a == b != c
    frozen_clock.advance(HOURS)
    known = listing("workday", "b", description_html="<p>Write for the zoo.</p>")
    read(ctx, "workday", listing("workday", "a"), known, complete=False)
    a, b = jobs(ctx, "a", "b")
    assert a != b and job_by_posting(ctx, "b")[0].description_text == "Write for the zoo."


def test_a_board_read_in_part_still_lists_what_it_did_not_show(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """P-142: the first id isn't in this read, which proves nothing, so another text is another job."""
    read(ctx, "workday", listing("workday", "a"), complete=False)
    frozen_clock.advance(DAY)
    other = listing("workday", "b", description_html="<p>Write for the zoo.</p>")
    read(ctx, "workday", other, listing("workday", "c"), complete=False)
    a, b, c = jobs(ctx, "a", "b", "c")
    assert a != b and a == c


def test_job_sites_still_repeat_one_opening(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """FR-407: a job site that isn't the employer's own lists one opening under several ids."""
    read(ctx, "remotive", listing("remotive", "a"))
    frozen_clock.advance(DAY)
    read(ctx, "remotive", listing("remotive", "b", description_html="<p>Shortened by the site.</p>"))
    assert len(set(jobs(ctx, "a", "b"))) == 1


@pytest.mark.parametrize("order", [(100, 200), (200, 100)])
def test_a_link_belongs_to_the_opening_it_points_to(
    ctx: AppContext, frozen_clock: FrozenClock, order: tuple[int, int]
) -> None:
    """FR-407 rule 1 / P-142: a job site found the opening first, and links to id 200. The board has two
    with that title, and the site's posting goes with 200, whichever the board lists first."""
    watch(ctx, "greenhouse", "acme", "Acme")
    link = "https://boards.greenhouse.io/acme/jobs/200"
    named = {"title": "Security Engineer", "company_name": "Acme", "direct_url": link}
    read(ctx, "remotive", listing("remotive", "site", **named))
    frozen_clock.advance(HOURS)
    posted = ctx.clock.now() - DAY
    items = {i: gh_job(i, "Security Engineer", posted) | text(f"Team {i}.") for i in order}
    refresh(ctx, *(items[i] for i in order))
    first, second, site = jobs(ctx, "100", "200", "site")
    assert first != second and site == second
    assert job_by_posting(ctx, "100")[0].first_seen_at == (
        ctx.clock.now() if order[0] == 100 else job_by_posting(ctx, "100")[1].first_seen_at
    )
    assert {job_by_posting(ctx, i)[0].repost_count for i in ("100", "200")} == {0}


def test_two_listings_that_stop_being_the_same_part(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """P-142: whichever of the two the employer edits, and the first job keeps what the user did."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    one, two = gh_job(100, "Copywriter", posted), gh_job(200, "Copywriter", posted)
    refresh(ctx, one, two)
    kept, same = jobs(ctx, "100", "200")
    assert kept == same
    frozen_clock.advance(HOURS)
    shown = job_by_posting(ctx, "100")[0].canonical_posting_id
    edited = "100" if shown == job_by_posting(ctx, "100")[1].id else "200"
    other = "200" if edited == "100" else "100"
    changed = [i | {"title": "Copywriter, Brand"} if str(i["id"]) == edited else i for i in (one, two)]
    refresh(ctx, *changed)  # the unchanged one leaves, since the job shows the edited one
    assert jobs(ctx, edited) == [kept] and jobs(ctx, other) != [kept]
    left, row = job_by_posting(ctx, other)
    assert (left.title, left.canonical_posting_id, left.verified) == ("Copywriter", row.id, True)
    assert left.best_posted_at == posted and left.score is not None


def test_many_openings_with_one_title_need_few_queries(ctx: AppContext) -> None:
    """P-070 / P-142: comparing each listing with the others is done in memory."""
    watch(ctx, "greenhouse", "acme", "Acme")
    counts = []
    for size in (20, 40):
        postings = [
            listing("greenhouse", f"{size}-{i}", company_name=f"Acme {size}", description_html=f"Shop {i}")
            for i in range(size)
        ]
        seen: list[str] = []

        def statement(_conn: Any, _cursor: Any, sql: str, *_rest: Any, seen: list[str] = seen) -> None:
            seen.append(sql)

        event.listen(ctx.engine, "before_cursor_execute", statement)
        assert read(ctx, "greenhouse", *postings).new_jobs == size
        event.remove(ctx.engine, "before_cursor_execute", statement)
        counts.append(len(seen))
    assert counts[1] < 2.5 * counts[0]


# ------------------------------------------------------------- D-112: jobs stored by older versions


@pytest.mark.parametrize("apart", [timedelta(0), 5 * DAY])
def test_D112_openings_merged_by_an_older_version_are_taken_apart(
    ctx: AppContext, frozen_clock: FrozenClock, apart: timedelta
) -> None:
    """D-112 / P-142: the next refresh gives the hidden opening a job of its own. The job that was shown
    keeps the user's work and loses the false repost, whether both came at once or days apart."""
    watch(ctx, "greenhouse", "acme", "Acme")
    start = ctx.clock.now()
    plain = gh_job(100, "Security Engineer", start - 20 * DAY)
    senior = gh_job(200, "Senior Security Engineer", start - DAY)
    if apart:
        refresh(ctx, plain)
        frozen_clock.advance(apart)
    refresh(ctx, plain, senior)
    merged_by_an_older_version(ctx, "100", "200")
    older_version(ctx)
    came = ctx.clock.now()
    shown = jobs(ctx, "200")[0]
    with ctx.session_factory() as session, session.begin():
        session.merge(UserJobState(job_id=shown, state="saved", updated_at=came))
        session.add(Application(job_id=shown, status="saved", created_at=came, updated_at=came))
    frozen_clock.advance(DAY)
    refresh(ctx, plain, senior)
    assert all_jobs(ctx) == 2

    kept, _ = job_by_posting(ctx, "200")
    assert (kept.id, kept.title, kept.repost_count) == (shown, "Senior Security Engineer", 0)
    assert (kept.best_posted_at, kept.first_seen_at) == (start - DAY, came)
    assert events(ctx, shown, "reposted") == [] and events(ctx, shown, "created") == [came]
    assert not kept.date_refreshed and events(ctx, shown, "date_refreshed") == []
    assert "R1" not in {line["signal_id"] for line in kept.score_breakdown}
    found, row = job_by_posting(ctx, "100")
    assert (found.title, found.status, found.repost_count) == ("Security Engineer", "open", 0)
    assert (found.best_posted_at, found.first_seen_at) == (start - 20 * DAY, start)
    assert events(ctx, found.id, "created") == [start] and found.canonical_posting_id == row.id
    assert found.verified and found.score is not None
    with ctx.session_factory() as session:
        assert session.scalars(select(Application.job_id)).all() == [shown]
        state = session.get(UserJobState, shown)
        assert state is not None and state.state == "saved" and session.get(UserJobState, found.id) is None

    frozen_clock.advance(DAY)
    again = refresh(ctx, plain, senior)
    assert [(run.new, run.updated) for run in again.runs] == [(0, 0)] and all_jobs(ctx) == 2


def test_D112_a_true_repost_stays_one(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """D-112: taking an opening out corrects only the reposts that came from it."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    refresh(ctx, gh_job(100, "Copywriter", posted))
    frozen_clock.advance(DAY)
    second, brand = gh_job(200, "Copywriter", posted), gh_job(300, "Brand Copywriter", posted)
    refresh(ctx, second)  # 100 came down as 200 went up
    reposted = events(ctx, jobs(ctx, "200")[0], "reposted")
    frozen_clock.advance(DAY)
    refresh(ctx, second, brand)
    merged_by_an_older_version(ctx, "300", "200")
    older_version(ctx)
    with ctx.session_factory() as session, session.begin():
        job = session.get(Job, jobs(ctx, "200")[0])
        assert job is not None
        job.repost_count = 2
    frozen_clock.advance(DAY)
    refresh(ctx, second, brand)
    kept, _ = job_by_posting(ctx, "200")
    assert kept.repost_count == 1 and events(ctx, kept.id, "reposted") == reposted
    assert jobs(ctx, "100") == [kept.id] != jobs(ctx, "300")


def test_D112_a_job_sites_posting_leaves_a_role_it_never_was(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """D-112: a site's "Security Engineer" was joined to the board's "Senior Security Engineer" by the
    old ratio. It goes to the board's own "Security Engineer", and its older date with it; one that
    links to the job stays."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    plain, senior = gh_job(100, "Security Engineer", posted), gh_job(200, "Senior Security Engineer", posted)
    refresh(ctx, plain, senior)
    named = {"company_name": "Acme"}
    dated = {"posted_claim_at": posted - 30 * DAY, "posted_confidence": PostedConfidence.APPROX}
    linked = {"title": "Security Eng", "direct_url": "https://boards.greenhouse.io/acme/jobs/200"}
    site = [
        listing("remotive", "free", title="Security Engineer", **named, **dated),
        listing("remotive", "linked", **named, **linked),
    ]
    read(ctx, "remotive", *site)
    with ctx.session_factory() as session, session.begin():
        row = session.scalars(select(Posting).where(Posting.source_job_id == "free")).one()
        right, wrong = session.get(Job, row.job_id), session.get(Job, jobs(ctx, "200")[0])
        assert right is not None and wrong is not None and right.date_refreshed
        right.posted_claims, wrong.posted_claims = wrong.posted_claims, right.posted_claims
        row.job_id, wrong.date_refreshed = wrong.id, True
    older_version(ctx)
    frozen_clock.advance(HOURS)
    for posting in site:
        assert read(ctx, "remotive", posting).new_jobs == 0
        assert not job_by_posting(ctx, "200")[0].date_refreshed
    assert jobs(ctx, "free", "linked") == jobs(ctx, "100", "200")


def test_D112_a_posting_whose_partner_is_gone_keeps_the_job(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """D-112: nothing is split when the listing the job was named after has closed; the job takes on
    the title of the one that is left."""
    watch(ctx, "greenhouse", "acme", "Acme")
    posted = ctx.clock.now() - DAY
    plain, senior = gh_job(100, "Security Engineer", posted), gh_job(200, "Senior Security Engineer", posted)
    refresh(ctx, plain, senior)
    merged_by_an_older_version(ctx, "100", "200")
    for _ in range(3):  # 200 goes missing until it counts as closed, all before the update
        frozen_clock.advance(DAY)
        refresh(ctx, plain)
    assert job_by_posting(ctx, "200")[1].closed_at is not None
    older_version(ctx)
    refresh(ctx, plain)
    job, _ = job_by_posting(ctx, "100")
    assert (job.title, job.status, job.id) == ("Security Engineer", "open", jobs(ctx, "200")[0])


def test_D112_stored_jobs_are_worked_out_again_once(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """D-112 / P-143 to P-145: the board hasn't changed, but the app reads it better now."""
    watch(ctx, "greenhouse", "acme", "Acme")
    words = "You must be at least 18 years of age. You will mentor interns in our internship program."
    item = gh_job(100, "Software Engineer, Distributed Systems", ctx.clock.now() - DAY) | text(words)
    refresh(ctx, item)
    with ctx.session_factory() as session, session.begin():
        job = session.scalars(select(Job)).one()
        job.normalized_title, job.min_years_required = "software engineer", 18
        job.employment_type = "internship"
    older_version(ctx)
    frozen_clock.advance(HOURS)
    assert [run.updated for run in refresh(ctx, item).runs] == [1]
    job, _ = job_by_posting(ctx, "100")
    assert (job.normalized_title, job.min_years_required, job.employment_type) == (
        "software engineer distributed systems",
        None,
        "unknown",
    )
    frozen_clock.advance(HOURS)
    assert [run.updated for run in refresh(ctx, item).runs] == [0]


def test_D112_old_titles_do_not_draw_in_a_new_posting(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """D-112: a stored job is matched by today's reading of its title, also before its own source has
    been read again."""
    read(ctx, "greenhouse", listing("greenhouse", "100", title="Engineer, Global Payments"))
    with ctx.session_factory() as session, session.begin():
        session.scalars(select(Job)).one().normalized_title = "engineer"
    older_version(ctx)
    frozen_clock.advance(HOURS)
    read(ctx, "remotive", listing("remotive", "a", title="Engineer"))
    assert len(set(jobs(ctx, "100", "a"))) == 2
