"""P-035: on Today, "new" means a job you haven't opened or seen in Triage yet.

Starting a saved search's Triage counts as a visit, and Today used to count only jobs found since the
last visit, so looking at one job emptied Today while Triage still had the rest. Today now counts what
Triage goes through; the Saved searches page and the email keep "new since you last looked" (FR-606).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.jobs import set_state
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.today import triage_picks
from employmentmaxxing.triage import QUEUE_LIMIT
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
QUERY = "q=title:writer&posted_within=7d&min_score=0"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _jobs(ctx: AppContext, count: int, title: str = "Writer") -> list[int]:
    ids = []
    with ctx.session_factory() as session:
        for n in range(count):
            now = ctx.clock.now()
            job = insert_job(
                session, source="remotive", posted=now - timedelta(hours=2), now=now, title=f"{title} {n}"
            )
            ids.append(int(job.id))
        session.commit()
    return ids


def _triage_box(web: TestClient) -> str:
    page = web.get("/today").text
    return page.split('id="triage-heading"', 1)[1].split("</section>", 1)[0]


def test_P035_starting_triage_keeps_the_unseen_jobs_on_today(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    frozen_clock.set(NOW)
    with ctx.session_factory() as session, session.begin():
        saved_id = create_saved(session, "Writers", QUERY, NOW - timedelta(days=1)).id
    _jobs(ctx, 4)
    assert "<strong>Writers</strong>: 4 new" in _triage_box(web)

    assert web.post(f"/triage/{saved_id}/start", headers=HTMX).status_code == 204  # counts as a visit
    assert web.get(f"/triage/{saved_id}?pos=0").status_code == 200  # shows (and so sees) one job
    box = _triage_box(web)
    assert "<strong>Writers</strong>: 3 new" in box
    assert "New means you haven't opened it or seen it in Triage yet." in box

    saved_page = web.get("/saved").text  # the Saved searches page still counts since the last visit
    assert "New since you last looked" in saved_page and "4 new" not in saved_page


def test_P035_jobs_from_before_the_last_visit_count_until_seen(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    frozen_clock.set(NOW - timedelta(hours=2))
    older = _jobs(ctx, 2)
    with ctx.session_factory() as session, session.begin():
        create_saved(session, "Writers", QUERY, NOW - timedelta(hours=1))  # visited after they were found
    frozen_clock.set(NOW)
    assert "<strong>Writers</strong>: 2 new" in _triage_box(web)
    with ctx.session_factory() as session, session.begin():
        for job_id in older:
            set_state(session, job_id, "seen", NOW)
    box = _triage_box(web)
    assert "Nothing new: you've seen every job in your saved searches." in box
    assert "New means" not in box


def test_P035_a_full_triage_queue_says_there_may_be_more(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    frozen_clock.set(NOW)
    with ctx.session_factory() as session, session.begin():
        create_saved(session, "Writers", QUERY, NOW - timedelta(days=1))
    _jobs(ctx, QUEUE_LIMIT + 1)
    with ctx.session_factory() as session:
        (pick,) = triage_picks(session, now=NOW, tz=UTC, profiles=None)
    assert (pick.new, pick.capped) == (QUEUE_LIMIT, True)
