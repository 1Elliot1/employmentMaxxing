"""Application tracker (SPEC §6.9): AT-TRACK-01..05 at the service and HTTP level."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from itertools import permutations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application, ApplicationEvent, Job, Posting, UserJobState
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.jobs import set_state
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.service import (
    ApplicationInput,
    TrackerConfig,
    change_status,
    create_application,
    delete_application,
    events_for,
    find_job_by_url,
    track_job,
    update_application,
)
from employmentmaxxing.tracker.snapshots import SNAPSHOT_KEYS
from employmentmaxxing.tracker.statuses import STATUSES
from employmentmaxxing.tracker.views import load_views
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
DESCRIPTION = ("Write launch emails and landing pages for our brand voice. " * 8).strip()


@pytest.fixture
def job_id(ctx: AppContext) -> int:
    with ctx.session_factory() as session:
        job = insert_job(
            session,
            source="greenhouse",
            posted=NOW - timedelta(days=2),
            now=NOW,
            title="Brand Copywriter",
            company="Acme",
            description=DESCRIPTION,
            salary_origin="posted",
            url="https://boards.greenhouse.io/acme/jobs/4012345",
        )
        job.score = 81
        job.locations = [
            {"city": None, "state": None, "country": "US", "remote_type": "remote", "remote_scope": "us"}
        ]
        session.commit()
        return int(job.id)


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _config(ctx: AppContext) -> TrackerConfig:
    return TrackerConfig.from_context(ctx)


def _transitions(ctx: AppContext, app_id: int) -> list[tuple[str | None, str]]:
    with ctx.session_factory() as session:
        return [(e.from_status, e.to_status) for e in events_for(session, app_id)]


def test_AT_TRACK_01_save_then_applied_snapshots_and_sets_follow_up(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    """AT-TRACK-01: Save -> Applied creates the application with a snapshot, applied_at = now,
    events saved -> applied, and a "Follow up" due in 7 days."""
    saved = web.post(f"/jobs/{job_id}/state", data={"state": "saved"}, headers=HTMX)
    assert saved.status_code == 200
    assert "Mark applied" in saved.text
    applied = web.post(f"/jobs/{job_id}/track", data={"status": "applied"}, headers=HTMX)
    assert applied.status_code == 200
    assert "In your tracker" in applied.text and "Applied" in applied.text
    with ctx.session_factory() as session:
        app = session.scalars(select(Application)).one()
        assert app.job_id == job_id
        assert app.status == "applied"
        assert app.applied_at == NOW
        snap = app.snapshot
        assert set(SNAPSHOT_KEYS) <= set(snap)
        assert snap["title"] == "Brand Copywriter"
        assert snap["company"] == "Acme"
        assert snap["location"] == "Remote (US)"
        assert snap["url"] == "https://boards.greenhouse.io/acme/jobs/4012345"
        assert snap["salary"] == "$70k\u2013$90k a year"
        assert snap["description_text"] == DESCRIPTION
        assert snap["description_html"] == f"<p>{DESCRIPTION}</p>"
        assert snap["score_at_apply"] == 81
        assert snap["best_posted_at_at_apply"] == (NOW - timedelta(days=2)).isoformat()
        assert snap["discovery_source"] == "greenhouse"
        assert app.next_action == "Follow up"
        today = NOW.astimezone(ctx.timezone()).date()
        assert app.next_action_due == today + timedelta(days=7)
        state = session.get(UserJobState, job_id)
        assert state is not None and state.state == "saved"
    assert _transitions(ctx, app.id) == [(None, "saved"), ("saved", "applied")]


def test_AT_TRACK_01_mark_applied_directly_and_existing_follow_up_kept(ctx: AppContext, job_id: int) -> None:
    """Marking applied without saving first creates the application as applied; a follow-up the
    user already set is never overwritten."""
    config = _config(ctx)
    with ctx.session_factory() as session, session.begin():
        app = track_job(session, job_id, "applied", NOW, config)
        assert app.next_action_due is not None
        app_id = app.id
    assert _transitions(ctx, app_id) == [(None, "applied")]
    with ctx.session_factory() as session, session.begin():
        app = session.get(Application, app_id)
        assert app is not None
        app.next_action, app.next_action_due = "Send portfolio", date(2027, 1, 5)
        change_status(session, app, "screening", NOW, config)
        change_status(session, app, "applied", NOW + timedelta(hours=1), config)
        assert (app.next_action, app.next_action_due) == ("Send portfolio", date(2027, 1, 5))


def test_AT_TRACK_02_snapshot_survives_posting_close_and_edit(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    """AT-TRACK-02: after the posting closes and the job's description changes, the application
    still shows the original description and a "Posting closed" badge; the status is unchanged."""
    config = _config(ctx)
    with ctx.session_factory() as session, session.begin():
        app_id = track_job(session, job_id, "applied", NOW, config).id
    with ctx.session_factory() as session, session.begin():
        job = session.get(Job, job_id)
        assert job is not None
        job.status, job.closed_at = "closed", NOW + timedelta(days=3)
        job.description_text = "Totally different text after an edit."
        job.description_html = "<p>Totally different text after an edit.</p>"
        job.title = "Renamed Role"
    page = web.get(f"/tracker/{app_id}")
    assert page.status_code == 200
    assert "Write launch emails and landing pages" in page.text
    assert "Totally different text" not in page.text
    assert "Posting closed" in page.text
    assert "Brand Copywriter" in page.text
    board = web.get("/tracker")
    assert "Posting closed" in board.text
    table = web.get("/tracker?view=table")
    assert "Posting closed" in table.text
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None and app.status == "applied"
        views = load_views(session, NOW, config)
        assert [v.posting_closed for v in views] == [True]


def test_AT_TRACK_02_snapshot_survives_job_deletion(ctx: AppContext, web: TestClient, job_id: int) -> None:
    """If the job row is deleted outright, the application keeps its copy (job_id becomes NULL)."""
    with ctx.session_factory() as session, session.begin():
        app_id = track_job(session, job_id, "applied", NOW, _config(ctx)).id
    with ctx.session_factory() as session, session.begin():
        session.query(Posting).filter(Posting.job_id == job_id).delete()
        session.query(UserJobState).filter(UserJobState.job_id == job_id).delete()
        session.query(Job).filter(Job.id == job_id).delete()
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None and app.job_id is None
    assert "Write launch emails" in web.get(f"/tracker/{app_id}").text


def test_AT_TRACK_03_every_transition_writes_exactly_one_event(ctx: AppContext) -> None:
    """AT-TRACK-03: any status can move to any other, and each move writes exactly one event."""
    config = _config(ctx)
    clock_at = NOW
    for old, new in permutations(STATUSES, 2):
        with ctx.session_factory() as session, session.begin():
            app = create_application(
                session, ApplicationInput(status=old, title=f"{old}->{new}"), NOW, config
            )
            before = len(events_for(session, app.id))
            clock_at += timedelta(minutes=1)
            assert change_status(session, app, new, clock_at, config, note="moved") is True
            session.flush()
            events = events_for(session, app.id)
            assert len(events) == before + 1
            last = events[-1]
            assert (last.from_status, last.to_status, last.at, last.note) == (old, new, clock_at, "moved")
            assert app.status == new
    with ctx.session_factory() as session, session.begin():
        app = create_application(session, ApplicationInput(status="applied", title="Same"), NOW, config)
        assert change_status(session, app, "applied", NOW, config) is False  # no move, no event
        session.flush()
        assert len(events_for(session, app.id)) == 1
        with pytest.raises(InvalidInput):
            change_status(session, app, "hired", NOW, config)


def test_AT_TRACK_03_http_moves_write_one_event_each(ctx: AppContext, web: TestClient, job_id: int) -> None:
    """The kanban/menu endpoint writes one event per move, including backwards moves."""
    with ctx.session_factory() as session, session.begin():
        app_id = track_job(session, job_id, "saved", NOW, _config(ctx)).id
    for status in ("interviewing", "saved", "offer", "offer", "rejected"):
        response = web.post(f"/tracker/{app_id}/status", data={"status": status}, headers=HTMX)
        assert response.status_code == 200
        assert 'id="tracker-body"' in response.text
    assert _transitions(ctx, app_id) == [
        (None, "saved"),
        ("saved", "interviewing"),
        ("interviewing", "saved"),
        ("saved", "offer"),
        ("offer", "rejected"),
    ]
    assert web.post(f"/tracker/{app_id}/status", data={"status": "nope"}, headers=HTMX).status_code == 400
    assert web.post("/tracker/999/status", data={"status": "offer"}, headers=HTMX).status_code == 404


def test_AT_TRACK_04_ghost_suggestion_after_21_quiet_days(
    ctx: AppContext, web: TestClient, job_id: int, frozen_clock: FrozenClock
) -> None:
    """AT-TRACK-04: 21 days in applied with no events -> a suggestion appears, the status is
    unchanged; accepting it sets ghosted."""
    config = _config(ctx)
    with ctx.session_factory() as session, session.begin():
        app_id = track_job(session, job_id, "applied", NOW, config).id
    frozen_clock.set(NOW + timedelta(days=20, hours=23))
    with ctx.session_factory() as session:
        assert [v.ghost for v in load_views(session, frozen_clock.now(), config)] == [False]
    assert "Mark as ghosted?" not in web.get("/tracker").text
    frozen_clock.set(NOW + timedelta(days=21))
    with ctx.session_factory() as session:
        assert [v.ghost for v in load_views(session, frozen_clock.now(), config)] == [True]
    page = web.get("/tracker")
    assert "Mark as ghosted?" in page.text
    assert f'hx-post="/tracker/{app_id}/ghosted"' in page.text
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None and app.status == "applied"  # never changed automatically
    accepted = web.post(f"/tracker/{app_id}/ghosted", data={}, headers=HTMX)
    assert accepted.status_code == 200
    assert "Mark as ghosted?" not in accepted.text
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None and app.status == "ghosted"
        last = events_for(session, app_id)[-1]
        assert (last.from_status, last.to_status) == ("applied", "ghosted")
        assert last.note == "No reply for 21+ days"


def test_AT_TRACK_04_not_yet_and_new_events_reset_the_clock(
    ctx: AppContext, web: TestClient, job_id: int, frozen_clock: FrozenClock
) -> None:
    """ "Not yet" hides the suggestion until a fresh follow-up comes due; any event restarts the wait."""
    config = _config(ctx)
    with ctx.session_factory() as session, session.begin():
        app_id = track_job(session, job_id, "applied", NOW, config).id
    frozen_clock.set(NOW + timedelta(days=25))
    assert web.post(f"/tracker/{app_id}/later", data={}, headers=HTMX).status_code == 200
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None and app.status == "applied"
        today = frozen_clock.now().astimezone(ctx.timezone()).date()
        assert app.next_action_due == today + timedelta(days=7)
        assert [v.ghost for v in load_views(session, frozen_clock.now(), config)] == [False]
    frozen_clock.set(NOW + timedelta(days=32, hours=12))
    with ctx.session_factory() as session:
        assert [v.ghost for v in load_views(session, frozen_clock.now(), config)] == [True]
    with ctx.session_factory() as session, session.begin():  # a reply, then back to applied
        app = session.get(Application, app_id)
        assert app is not None
        change_status(session, app, "screening", frozen_clock.now(), config)
        change_status(session, app, "applied", frozen_clock.now(), config)
        app.next_action_due = None
    with ctx.session_factory() as session:
        assert [v.ghost for v in load_views(session, frozen_clock.now(), config)] == [False]


def test_AT_TRACK_05_manual_application_links_by_url(ctx: AppContext, web: TestClient, job_id: int) -> None:
    """AT-TRACK-05: a manual application whose link matches a known job is linked to it (also
    through an ATS URL variant); an unknown link stands alone."""
    config = _config(ctx)
    with ctx.session_factory() as session, session.begin():
        posting = session.scalars(select(Posting).where(Posting.job_id == job_id)).one()
        posting.ats_ref = "greenhouse:4012345"
        exact = create_application(
            session,
            ApplicationInput(status="applied", url="https://boards.greenhouse.io/acme/jobs/4012345/"),
            NOW,
            config,
        )
        assert exact.job_id == job_id
        assert exact.snapshot["description_text"] == DESCRIPTION
        assert exact.snapshot["title"] == "Brand Copywriter"
        variant = "https://job-boards.greenhouse.io/acme/jobs/4012345?utm_source=newsletter"
        assert find_job_by_url(session, variant) == job_id
        assert find_job_by_url(session, "https://acme.example/careers?gh_jid=4012345") == job_id
        alone = create_application(
            session,
            ApplicationInput(
                status="applied",
                title="Content Writer",
                company="Globex",
                url="https://globex.example/jobs/77",
            ),
            NOW,
            config,
        )
        assert alone.job_id is None
        assert alone.snapshot["title"] == "Content Writer"
        assert alone.snapshot["company"] == "Globex"
        assert alone.snapshot["description_text"] is None
        assert set(SNAPSHOT_KEYS) == set(alone.snapshot)
    created = web.post(
        "/tracker/new",
        data={
            "status": "applied",
            "url": "https://boards.greenhouse.io/acme/jobs/4012345",
            "notes": "via form",
        },
        headers=HTMX,
    )
    assert created.status_code == 204
    new_id = int(created.headers["HX-Redirect"].rsplit("/", 1)[1])
    with ctx.session_factory() as session:
        app = session.get(Application, new_id)
        assert app is not None and app.job_id == job_id and app.notes == "via form"


def test_manual_application_validation(ctx: AppContext, web: TestClient) -> None:
    """Hand-entered applications need a title, company or link; bad values are explained."""
    config = _config(ctx)
    with ctx.session_factory() as session, session.begin():
        with pytest.raises(InvalidInput, match="at least a job title"):
            create_application(session, ApplicationInput(status="applied"), NOW, config)
        with pytest.raises(InvalidInput, match="email"):
            create_application(
                session, ApplicationInput(title="X", contact_email="not-an-email"), NOW, config
            )
        with pytest.raises(InvalidInput, match="http"):
            create_application(session, ApplicationInput(title="X", url="ftp://x.example/1"), NOW, config)
        with pytest.raises(InvalidInput, match="way of applying"):
            create_application(session, ApplicationInput(title="X", method="carrier pigeon"), NOW, config)
        with pytest.raises(InvalidInput, match="status"):
            create_application(session, ApplicationInput(title="X", status="nope"), NOW, config)
    bad = web.post("/tracker/new", data={"title": "Writer", "applied_on": "31/31/2026"}, headers=HTMX)
    assert bad.status_code == 200
    assert "That wasn't added" in bad.text and 'value="Writer"' in bad.text


def test_saving_and_unsaving_keeps_the_tracker_in_step(ctx: AppContext, job_id: int) -> None:
    """Save adds a saved application; unsave or dismiss removes it while it is only saved; an
    application further along is never removed from the job page."""
    with ctx.session_factory() as session, session.begin():
        set_state(session, job_id, "saved", NOW)
        set_state(session, job_id, "saved", NOW)  # saving twice doesn't duplicate
    with ctx.session_factory() as session:
        apps = list(session.scalars(select(Application)))
        assert [a.status for a in apps] == ["saved"]
    with ctx.session_factory() as session, session.begin():
        set_state(session, job_id, "dismissed", NOW, "too_senior")
    with ctx.session_factory() as session:
        assert list(session.scalars(select(Application))) == []
        assert list(session.scalars(select(ApplicationEvent))) == []
    with ctx.session_factory() as session, session.begin():
        track_job(session, job_id, "applied", NOW, _config(ctx))
        state = session.get(UserJobState, job_id)
        assert state is not None and state.state == "seen"  # applying un-dismisses
        set_state(session, job_id, "seen", NOW)
        set_state(session, job_id, "saved", NOW)
    with ctx.session_factory() as session:
        assert [a.status for a in session.scalars(select(Application))] == ["applied"]


def test_update_and_delete_application(ctx: AppContext, job_id: int) -> None:
    config = _config(ctx)
    with ctx.session_factory() as session, session.begin():
        app = track_job(session, job_id, "saved", NOW, config)
        data = ApplicationInput(
            status="applied",
            title="Brand Copywriter II",
            company="Acme",
            applied_on=date(2026, 12, 1),
            method="referral",
            cover_letter=True,
            tags=["dream job", "remote", "remote"],
            notes="  hello  ",
        )
        update_application(session, app, data, NOW, config)
        assert app.status == "applied"
        assert app.applied_at is not None
        assert app.applied_at.astimezone(ctx.timezone()).date() == date(2026, 12, 1)
        assert app.snapshot["title"] == "Brand Copywriter II"
        assert app.snapshot["description_text"] == DESCRIPTION  # the captured description stays
        assert app.tags == ["dream job", "remote"]
        assert app.notes == "hello"
        app_id = app.id
    with ctx.session_factory() as session, session.begin():
        delete_application(session, app_id)
        state = session.get(UserJobState, job_id)
        assert state is not None and state.state == "seen"
    with ctx.session_factory() as session:
        assert session.get(Application, app_id) is None
        assert list(session.scalars(select(ApplicationEvent))) == []
        with pytest.raises(NotFound):
            delete_application(session, app_id)
        with pytest.raises(NotFound):
            track_job(session, 9999, "saved", NOW, config)
