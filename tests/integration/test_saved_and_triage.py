"""Saved searches (FR-604, FR-606, FR-801) and triage (FR-605): AT-SAVED-01 plus the triage server side.
The keyboard part of AT-TRIAGE-01 is in tests/e2e/test_m7_journeys.py."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application, SavedSearch, Setting, UserJobState
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import (
    create_saved,
    filters_of,
    get_saved,
    list_saved,
    mark_viewed,
    new_job_ids,
    summary,
    update_saved,
)
from employmentmaxxing.search.filters import parse_filters
from employmentmaxxing.triage import load_queue, show, start_queue
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
QUERY = "q=title:writer&posted_within=7d&remote=remote&min_score=0&page=3"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _jobs(ctx: AppContext, titles: list[str], *, days_ago: float = 1.0) -> list[int]:
    ids = []
    with ctx.session_factory() as session:
        for title in titles:
            job = insert_job(
                session,
                source="remotive",
                posted=ctx.clock.now() - timedelta(days=days_ago),
                now=ctx.clock.now(),
                title=title,
            )
            job.locations = [
                {"city": None, "state": None, "country": "US", "remote_type": "remote", "remote_scope": "us"}
            ]
            job.remote_type = "remote"
            ids.append(int(job.id))
        session.commit()
    return ids


def test_AT_SAVED_01_new_count_resets_when_viewed(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    """AT-SAVED-01: a saved search counts jobs first seen since it was last viewed; opening it resets
    the count, and the jobs found since the previous visit carry a New badge on that visit."""
    _jobs(ctx, ["Copy Writer", "Brand Writer"])
    with ctx.session_factory() as session, session.begin():
        saved = create_saved(session, "Remote writers", QUERY, NOW)
        saved_id = saved.id
    tz, profiles = ctx.timezone(), load_profiles(ctx.paths)
    with ctx.session_factory() as session:
        assert (
            list_saved(session, now=NOW, tz=tz, profiles=profiles)[0].new_count == 0
        )  # baseline: when saved
    frozen_clock.set(NOW + timedelta(hours=5))
    fresh = _jobs(ctx, ["Senior Writer", "Content Writer", "Data Engineer"], days_ago=0.1)
    with ctx.session_factory() as session:
        rows = list_saved(session, now=frozen_clock.now(), tz=tz, profiles=profiles)
        assert rows[0].new_count == 2  # the engineer doesn't match "writer"
        saved = get_saved(session, saved_id)
        assert sorted(
            new_job_ids(session, saved, now=frozen_clock.now(), tz=tz, profiles=profiles)
        ) == sorted(fresh[:2])
    page = web.get("/saved").text
    assert "2 new" in page and "Remote writers" in page and "writer" in page
    frozen_clock.set(NOW + timedelta(hours=6))
    opened = web.get(f"/saved/{saved_id}/open", follow_redirects=False)
    assert opened.status_code == 303
    target = opened.headers["location"]
    params = parse_qs(urlsplit(target).query)
    assert params["q"] == ["title:writer"] and params["saved"] == [str(saved_id)] and "page" not in params
    assert datetime.fromisoformat(params["new_since"][0]) == NOW
    search = web.get(target).text
    assert "Saved search <strong>Remote writers</strong>: 2 new since your last visit" in search
    for job_id in fresh[:2]:
        card = search.split(f'id="job-{job_id}"', 1)[1].split("</header>", 1)[0]
        assert "badge--new" in card
    with ctx.session_factory() as session:
        assert list_saved(session, now=frozen_clock.now(), tz=tz, profiles=profiles)[0].new_count == 0
        saved = get_saved(session, saved_id)
        assert saved.last_viewed_at == NOW + timedelta(hours=6)
    assert "None" in web.get("/saved").text.split("Remote writers", 1)[1].split("</tr>", 1)[0]


def test_save_search_from_the_search_page(ctx: AppContext, web: TestClient) -> None:
    """FR-604: "Save this search" stores the current filters (defaults and the page left out)."""
    _jobs(ctx, ["Copy Writer"])
    search = web.get("/search?" + QUERY).text
    form = search.split('id="save-search"', 1)[1].split("</div>", 1)[0]
    query = re.search(r'name="query" value="([^"]*)"', form)
    assert query is not None
    saved = web.post(
        "/saved",
        data={"name": "Remote writers", "query": query.group(1).replace("&amp;", "&"), "notify": "on"},
        headers=HTMX,
    )
    assert "Saved as \u201cRemote writers\u201d" in saved.text
    with ctx.session_factory() as session:
        row = session.scalars(select(SavedSearch)).one()
        assert row.notify is True and row.last_viewed_at == NOW
        expected = {"q": ["title:writer"], "posted_within": ["7d"], "remote": ["remote"]}
        assert row.filters == expected
        assert filters_of(row) == parse_filters(expected)
    nameless = web.post("/saved", data={"name": "  ", "query": "q=x"}, headers=HTMX)
    assert "Give the search a name." in nameless.text


def test_edit_notify_and_delete(ctx: AppContext, web: TestClient) -> None:
    with ctx.session_factory() as session, session.begin():
        saved_id = create_saved(session, "Mine", "q=writer", NOW).id
    on = web.post(f"/saved/{saved_id}", data={"notify": "on"}, headers=HTMX)
    assert 'aria-pressed="true"' in on.text
    renamed = web.post(f"/saved/{saved_id}", data={"name": "Writers, remote"}, headers=HTMX)
    assert "Writers, remote" in renamed.text
    bad = web.post(f"/saved/{saved_id}", data={"name": " "}, headers=HTMX)
    assert "The name must be" in bad.text
    with ctx.session_factory() as session, session.begin():
        saved = get_saved(session, saved_id)
        update_saved(session, saved, query="q=editor&profile=copywriting-content")
        assert saved.profile_id == "copywriting-content" and saved.notify is True
    assert web.post("/saved/999", data={"notify": "on"}, headers=HTMX).status_code == 404
    gone = web.post(f"/saved/{saved_id}/delete", headers=HTMX)
    assert "No saved searches yet" in gone.text
    assert web.post(f"/saved/{saved_id}/delete", headers=HTMX).status_code == 404
    assert web.get("/saved/999/open", follow_redirects=False).headers["location"] == "/saved"
    with ctx.session_factory() as session, pytest.raises(NotFound):
        get_saved(session, saved_id)
    with ctx.session_factory() as session, session.begin(), pytest.raises(InvalidInput):
        create_saved(session, "x" * 201, "", NOW)


def test_summary_reads_like_a_sentence() -> None:
    filters = parse_filters(
        {
            "q": ["writer"],
            "posted_within": ["7d"],
            "remote": ["remote,hybrid"],
            "min_score": ["55"],
            "salary_min": ["60000"],
            "verified_only": ["true"],
            "sources": ["remotive"],
            "title_exclude": ["senior"],
            "location": ["Austin, TX"],
        }
    )
    text = summary(filters)
    parts = [
        "\u201cwriter\u201d",
        "past week",
        "Remote, Hybrid",
        "Austin, TX",
        "score 55+",
        "pay $60,000+",
        "on company sites only",
        "from Remotive",
        "not senior",
    ]
    assert text == " \u00b7 ".join(parts)
    assert summary(parse_filters({"posted_within": ["any"]})) == "All jobs (default filters)"


def test_triage_queue_marks_seen_and_acts(ctx: AppContext, web: TestClient) -> None:
    """FR-605/606: the queue is the saved search's unseen jobs; showing one marks it seen; s/d/a act
    and move on; the last action says the queue is done."""
    ids = _jobs(ctx, ["Copy Writer", "Brand Writer", "Ad Writer", "UX Writer"])
    with ctx.session_factory() as session, session.begin():
        session.add(UserJobState(job_id=ids[3], state="seen", updated_at=NOW))
        saved_id = create_saved(session, "Writers", "q=writer&sort=newest", NOW).id
    started = web.post(f"/triage/{saved_id}/start", headers=HTMX)
    assert started.status_code == 204 and started.headers["HX-Redirect"] == f"/triage/{saved_id}?pos=0"
    with ctx.session_factory() as session:
        queue = load_queue(session, saved_id)
        assert queue is not None and set(queue.job_ids) == set(ids[:3])  # the seen one is left out
    first = web.get(f"/triage/{saved_id}?pos=0").text
    assert "Job 1 of 3" in first and "data-triage" in first and 'data-triage-key="j"' in first
    assert 'data-triage-key="k"' not in first  # nothing before the first job
    with ctx.session_factory() as session:
        state = session.get(UserJobState, queue.job_ids[0])
        assert state is not None and state.state == "seen"
    saved = web.post(
        f"/triage/{saved_id}/act", data={"job_id": queue.job_ids[0], "action": "save", "pos": 0}, headers=HTMX
    )
    assert "Saved. Next job:" in saved.text and "Job 2 of 3" in saved.text
    assert saved.headers["HX-Push-Url"] == f"/triage/{saved_id}?pos=1"
    dismissed = web.post(
        f"/triage/{saved_id}/act",
        data={"job_id": queue.job_ids[1], "action": "dismiss", "pos": 1, "reason": "too_senior"},
        headers=HTMX,
    )
    assert "Dismissed. Next job:" in dismissed.text and "Job 3 of 3" in dismissed.text
    applied = web.post(
        f"/triage/{saved_id}/act",
        data={"job_id": queue.job_ids[2], "action": "applied", "pos": 2},
        headers=HTMX,
    )
    assert "That was the last job in this queue." in applied.text and "All done" in applied.text
    with ctx.session_factory() as session:
        states = {
            row.job_id: (row.state, row.dismissed_reason) for row in session.scalars(select(UserJobState))
        }
        assert states[queue.job_ids[0]] == ("saved", None)
        assert states[queue.job_ids[1]] == ("dismissed", "too_senior")
        apps = {a.job_id: a.status for a in session.scalars(select(Application))}
        assert apps == {queue.job_ids[0]: "saved", queue.job_ids[2]: "applied"}
    assert (
        web.post(
            f"/triage/{saved_id}/act", data={"job_id": ids[0], "action": "explode"}, headers=HTMX
        ).status_code
        == 400
    )
    assert (
        web.post(f"/triage/{saved_id}/act", data={"job_id": 9999, "action": "save"}, headers=HTMX).status_code
        == 404
    )
    partial = web.get(f"/triage/{saved_id}?pos=1", headers={"HX-Request": "true"})
    assert 'id="triage-card"' in partial.text and "<html" not in partial.text
    restart = web.post(f"/triage/{saved_id}/start", headers=HTMX)
    assert restart.status_code == 204
    empty = web.get(f"/triage/{saved_id}?pos=0").text
    assert "Nothing new to triage" in empty
    assert web.get("/triage/999", follow_redirects=False).headers["location"] == "/triage"
    missing = web.post("/triage/999/start", headers=HTMX, follow_redirects=False)
    assert missing.status_code == 303 and missing.headers["location"] == "/triage"


def test_triage_index_and_show_helpers(ctx: AppContext, web: TestClient) -> None:
    assert "Save a search first" in web.get("/triage").text
    ids = _jobs(ctx, ["Copy Writer"])
    with ctx.session_factory() as session, session.begin():
        saved = create_saved(session, "Writers", "q=writer", NOW)
        queue = start_queue(session, saved, now=NOW, tz=UTC, profiles=None)
        assert queue.job_ids == (ids[0],) and queue.clamp(9) == 0
        position, job = show(session, queue, -4, NOW)
        assert position == 0 and job is not None
        mark_viewed(saved, NOW)
        row = session.get(Setting, f"triage_queue:{saved.id}")
        assert row is not None and row.value["job_ids"] == [ids[0]]
    assert "Triage \u201cWriters\u201d" in web.get("/triage").text
