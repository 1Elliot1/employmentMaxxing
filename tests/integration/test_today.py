"""The Today page (ROADMAP item 6): daily goal and streak, new jobs to triage, follow-ups, interviews."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from employmentmaxxing import today as today_module
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.config import ConfigError, parse_settings
from employmentmaxxing.db.models import Application
from employmentmaxxing.jobs import set_state
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.today import (
    build_goal,
    build_today,
    is_interview,
    triage_picks,
    unseen_good_matches,
    upcoming_interviews,
)
from employmentmaxxing.tracker.service import ApplicationInput, TrackerConfig, create_application
from employmentmaxxing.tracker.views import load_views
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)  # 10:00 on Wednesday Dec 9 in New York
NEW_YORK = ZoneInfo("America/New_York")
TODAY = date(2026, 12, 9)
QUERY = "q=title:writer&posted_within=7d&min_score=0"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _app(
    session: Session,
    title: str,
    *,
    status: str = "applied",
    applied_at: datetime | None = None,
    next_action: str | None = None,
    due: date | None = None,
    config: TrackerConfig | None = None,
) -> Application:
    data = ApplicationInput(
        status=status, title=title, company="Acme", next_action=next_action, next_action_due=due
    )
    app = create_application(session, data, NOW, config or TrackerConfig(tz=NEW_YORK))
    if status != "saved":
        app.applied_at = applied_at or NOW
    if next_action is not None or due is not None:
        app.next_action, app.next_action_due = next_action, due
    session.flush()
    return app


def _sent_on(session: Session, day: date, count: int, *, hour_utc: int = 16) -> None:
    for n in range(count):
        at = datetime(day.year, day.month, day.day, hour_utc, tzinfo=UTC)
        _app(session, f"Writer {day} {n}", applied_at=at)


def test_goal_counts_local_days_and_the_streak(ctx: AppContext) -> None:
    """Applications count on the local day they were sent; the streak ends yesterday until today's goal
    is met, then includes today."""
    with ctx.session_factory() as session, session.begin():
        _sent_on(session, TODAY, 1)
        _sent_on(session, TODAY - timedelta(days=1), 1)
        # 03:00 UTC on Dec 9 is 22:00 on Dec 8 in New York: it counts for Dec 8, not today.
        _sent_on(session, TODAY, 1, hour_utc=3)
        _sent_on(session, TODAY - timedelta(days=2), 3)
        _sent_on(session, TODAY - timedelta(days=4), 5)  # Dec 6 had none, so the streak stops at Dec 7
        _app(session, "Only saved", status="saved")  # saved, never sent: not counted
        goal = build_goal(session, 2, TODAY, NEW_YORK)
        assert (goal.target, goal.today, goal.remaining, goal.met_today) == (2, 1, 1, False)
        assert goal.streak == 2 and not goal.streak_capped
        assert [(d.day.day, d.count, d.met) for d in goal.week] == [
            (3, 0, False),
            (4, 0, False),
            (5, 5, True),
            (6, 0, False),
            (7, 3, True),
            (8, 2, True),
            (9, 1, False),
        ]
        _sent_on(session, TODAY, 1, hour_utc=14)
        goal = build_goal(session, 2, TODAY, NEW_YORK)
        assert (goal.today, goal.remaining, goal.met_today, goal.streak) == (2, 0, True, 3)
        off = build_goal(session, 0, TODAY, NEW_YORK)
        assert (off.today, off.streak, off.met_today) == (2, 0, False)
        assert not any(d.met for d in off.week)


def test_goal_streak_stops_at_the_lookback(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """A streak as long as the page looks back is shown as "a year or more", not counted further."""
    monkeypatch.setattr(today_module, "STREAK_LOOKBACK_DAYS", 3)
    with ctx.session_factory() as session, session.begin():
        for back in range(6):
            _sent_on(session, TODAY - timedelta(days=back), 1)
        goal = build_goal(session, 1, TODAY, NEW_YORK)
    assert goal.streak == 3 and goal.streak_capped


def _jobs(ctx: AppContext, scores: list[int | None], *, title: str = "Writer") -> list[int]:
    ids = []
    with ctx.session_factory() as session:
        for n, score in enumerate(scores):
            now = ctx.clock.now()
            job = insert_job(
                session, source="remotive", posted=now - timedelta(hours=2), now=now, title=f"{title} {n}"
            )
            job.score = score
            ids.append(int(job.id))
        session.commit()
    return ids


def test_triage_picks_count_strong_and_good_new_jobs(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """Each saved search with new jobs since its last visit, Strong first; searches with none are left out."""
    with ctx.session_factory() as session, session.begin():
        writers = create_saved(session, "Writers", QUERY, NOW).id
        editors = create_saved(session, "Editors", QUERY.replace("writer", "editor"), NOW).id
        create_saved(session, "Nothing new", QUERY.replace("writer", "zookeeper"), NOW)
    frozen_clock.set(NOW + timedelta(hours=5))
    _jobs(ctx, [81, 60, 40, None])
    _jobs(ctx, [90, 91, 30], title="Editor")
    tz, profiles = ctx.timezone(), load_profiles(ctx.paths)
    with ctx.session_factory() as session:
        picks = triage_picks(session, now=frozen_clock.now(), tz=tz, profiles=profiles)
    assert [(p.saved_id, p.name, p.new, p.strong, p.good) for p in picks] == [
        (editors, "Editors", 3, 2, 0),
        (writers, "Writers", 4, 1, 1),
    ]


def test_unseen_good_matches_skip_seen_and_weak_jobs(ctx: AppContext) -> None:
    """Without saved searches, Today counts Strong and Good jobs not opened, saved or dismissed yet."""
    strong, good, weak, seen = _jobs(ctx, [80, 56, 54, 90])
    with ctx.session_factory() as session, session.begin():
        set_state(session, seen, "seen", NOW)
    with ctx.session_factory() as session:
        assert unseen_good_matches(session, now=NOW, tz=UTC) == 2
        assert unseen_good_matches(session, now=NOW, tz=UTC, blocklist=("acme",)) == 0
    assert {strong, good, weak}  # three distinct jobs


def test_upcoming_interviews_and_what_counts_as_one(ctx: AppContext) -> None:
    """Interviews come from the Screening and Interviewing stages, or from a next step that names an
    interview; due today or overdue they belong to the follow-ups list instead."""
    config = TrackerConfig(tz=NEW_YORK)
    with ctx.session_factory() as session, session.begin():
        _app(session, "Stage", status="interviewing", next_action="Panel", due=TODAY + timedelta(days=3))
        _app(session, "Named", next_action="Phone screen with Dana", due=TODAY + timedelta(days=1))
        _app(session, "On-site", next_action="On-site visit", due=TODAY + timedelta(days=14))
        _app(session, "Plain", next_action="Follow up", due=TODAY + timedelta(days=2))
        _app(session, "Due today", status="screening", next_action="Call", due=TODAY)
        _app(session, "Too far", status="interviewing", next_action="Final", due=TODAY + timedelta(days=15))
        _app(session, "Closed", status="rejected", next_action="Interview", due=TODAY + timedelta(days=2))
        _app(session, "No date", status="interviewing", next_action="Interview")
    with ctx.session_factory() as session:
        views = load_views(session, NOW, config)
    assert [v.title for v in upcoming_interviews(views, TODAY)] == ["Named", "Stage", "On-site"]
    by_title = {v.title: v for v in views}
    assert is_interview(by_title["Due today"]) and is_interview(by_title["No date"])
    assert not is_interview(by_title["Plain"]) and not is_interview(by_title["Closed"])


def test_build_today_collects_every_section(ctx: AppContext) -> None:
    """One call gathers the goal, the picks, follow-ups due and interviews."""
    config = TrackerConfig(tz=NEW_YORK)
    _jobs(ctx, [80])
    with ctx.session_factory() as session, session.begin():
        _app(session, "Due", next_action="Follow up", due=TODAY - timedelta(days=1))
        _app(session, "Soon", status="interviewing", next_action="Panel", due=TODAY + timedelta(days=2))
    with ctx.session_factory() as session:
        view = build_today(session, now=NOW, config=config, daily_goal=3, profiles=None)
    assert view.day == TODAY and view.goal.today == 2 and view.goal.target == 3
    assert view.picks == [] and view.saved_searches == 0 and view.unsaved_matches == 1
    assert [v.title for v in view.due] == ["Due"] and view.due[0].due == "overdue"
    assert [v.title for v in view.upcoming] == ["Soon"]


def test_daily_goal_setting_limits() -> None:
    """daily_goal is a whole number from 0 (off) to 50, 5 by default."""
    assert parse_settings({}).daily_goal == 5
    assert parse_settings({"daily_goal": 0}).daily_goal == 0
    for bad in (-1, 51, "3", True):
        with pytest.raises(ConfigError, match="daily_goal"):
            parse_settings({"daily_goal": bad})


def test_today_page_shows_each_section(ctx: AppContext, web: TestClient, frozen_clock: FrozenClock) -> None:
    """The page: goal with the week, a Triage button per saved search with new jobs, follow-ups due and
    interviews; Today is in the navigation and marked as the current page."""
    with ctx.session_factory() as session, session.begin():
        saved_id = create_saved(session, "Writers", QUERY, NOW).id
        _app(
            session, "Due writer", next_action="Follow up", due=TODAY, config=TrackerConfig.from_context(ctx)
        )
        _app(
            session, "Panel writer", status="interviewing", next_action="Panel", due=TODAY + timedelta(days=2)
        )
    frozen_clock.set(NOW + timedelta(hours=3))  # found after the search was saved
    _jobs(ctx, [81, 60])
    page = web.get("/today")
    assert page.status_code == 200
    html = page.text
    assert '<a href="/today" aria-current="page">Today</a>' in html
    assert "<strong>2 of 5</strong> applications sent today." in html and "3 to go." in html
    assert "No streak yet" in html and 'aria-label="Applications sent in the last 7 days"' in html
    triage = html.split('id="triage-heading"', 1)[1].split("</section>", 1)[0]
    assert "<strong>Writers</strong>: 2 new" in triage and "1 Strong" in triage and "1 Good" in triage
    assert f'action="/triage/{saved_id}/start"' in triage
    due = html.split('id="due-heading"', 1)[1].split("</section>", 1)[0]
    assert "Due today" in due and "Due writer" in due
    upcoming = html.split('id="upcoming-heading"', 1)[1].split("</section>", 1)[0]
    assert "Panel writer" in upcoming and "Dec 11, 2026" in upcoming and "(Fri)" in upcoming
    started = web.post(f"/triage/{saved_id}/start", headers=HTMX)
    assert started.status_code == 204 and started.headers["HX-Redirect"] == f"/triage/{saved_id}?pos=0"


def test_today_page_empty_and_goal_off(ctx: AppContext, web: TestClient) -> None:
    """With nothing yet, each section says what will appear there; a goal of 0 points to Settings."""
    html = web.get("/today").text
    assert "<strong>0 of 5</strong>" in html and "No streak yet" in html
    assert "No Strong or Good jobs you haven't seen yet." in html
    assert "Nothing due today." in html and "No interviews in the next 14 days." in html
    saved = web.post("/settings/preferences", data={"daily_goal": "0", "timezone": "local"}, headers=HTMX)
    assert saved.status_code == 200 and 'name="daily_goal"' in saved.text and 'value="0"' in saved.text
    html = web.get("/today").text
    assert "0 applications sent today." in html and 'href="/settings#set-goal"' in html
    assert 'class="goal-week"' not in html
    bad = web.post("/settings/preferences", data={"daily_goal": "51", "timezone": "local"}, headers=HTMX)
    assert (
        "daily_goal" in bad.text
        and ctx.paths.config_path.read_text(encoding="utf-8").count("daily_goal = 0") == 1
    )


def test_today_page_with_saved_searches_and_nothing_new(ctx: AppContext, web: TestClient) -> None:
    """Saved searches with nothing new since the last visit: say so and link to them."""
    with ctx.session_factory() as session, session.begin():
        create_saved(session, "Writers", QUERY, NOW)
    html = web.get("/today").text
    assert "Nothing new in your saved searches since you last looked." in html
