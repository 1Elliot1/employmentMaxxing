"""Patch round 7 (docs/PROBLEMS.md P-050 to P-054): what a click-through as the copywriter turned up.
Search stayed empty after the first refresh until reloaded, Today called the automatic follow-up an
interview, hidden progress texts were still read out, Sources said refreshes only run by hand, and
the Watched list hid the companies with matching jobs among the auto-watched ones."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.companies import list_companies
from employmentmaxxing.db.models import Company
from employmentmaxxing.ingest.refresh_manager import RefreshManager, SourceProgress
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import record_full_refresh
from employmentmaxxing.today import build_today, is_interview, upcoming_interviews
from employmentmaxxing.tracker.service import (
    FOLLOW_UP,
    ApplicationInput,
    TrackerConfig,
    change_status,
    create_application,
)
from employmentmaxxing.tracker.views import load_views
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
STOP_POLLING = 286
NEW_YORK = ZoneInfo("America/New_York")
CSS = Path(__file__).resolve().parents[3] / "src" / "employmentmaxxing" / "web" / "static" / "css" / "app.css"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _manager(web: TestClient) -> RefreshManager:
    found: RefreshManager = web.app.state.refresh_manager  # type: ignore[attr-defined]
    return found


def _card(page: str, source: str) -> str:
    match = re.search(rf'<article id="source-{source}".*?</article>', page, re.S)
    assert match, source
    return html.unescape(match.group(0))


# ---------------------------------------------------------------- P-050


def test_P050_the_poll_that_sees_a_refresh_end_says_what_it_brought_in(web: TestClient) -> None:
    """The header's last poll (286) carries "refresh-finished" with the new jobs across sources;
    the idle once-a-minute look never does, so pages aren't told twice."""
    manager = _manager(web)
    with manager._lock:  # a refresh that just ended: Greenhouse found 7 new jobs, Remotive 2
        manager._state.sources = {
            "greenhouse": SourceProgress("greenhouse", planned=2, done=2, ok=2, new=7),
            "remotive": SourceProgress("remotive", planned=1, done=1, ok=1, new=2),
        }
    done = web.get("/refresh/status", headers=HTMX)
    assert done.status_code == STOP_POLLING
    assert json.loads(done.headers["HX-Trigger"]) == {"refresh-finished": {"new": 9}}
    assert "HX-Trigger" not in web.get("/refresh/status?idle=1", headers=HTMX).headers


def test_P050_an_empty_search_reloads_itself_when_the_refresh_ends(ctx: AppContext, web: TestClient) -> None:
    """Right after Setup, "No jobs yet" listens for the end of the refresh and fetches the same
    search's results; it no longer asks to reload the page."""
    app = web.app
    app.state.scheduler_enabled = True  # type: ignore[attr-defined]  # the first refresh is "soon"
    page = web.get("/search?welcome=1&profile=copywriting-content").text
    empty = re.search(r'<div class="empty-state"[^>]*>', page)
    assert empty is not None
    tag = html.unescape(empty.group(0))
    assert "data-reload-on-refresh" in tag and 'hx-trigger="refresh-finished from:body"' in tag
    assert (
        'hx-target="#results"' in tag and 'hx-get="/search?' in tag and "profile=copywriting-content" in tag
    )
    assert "its jobs show up here by themselves" in page and "reload this page" not in page
    assert re.search(r'<p class="notice" role="status" data-refresh-note hidden>', page)


def test_P050_results_on_screen_are_left_alone(ctx: AppContext, web: TestClient) -> None:
    """With jobs listed, the results don't swap by themselves; the (hidden) note is there for
    app.js to show."""
    with ctx.session_factory() as session:
        now = ctx.clock.now()
        insert_job(session, source="greenhouse", posted=now - timedelta(hours=2), now=now)
    page = web.get("/search?sort=newest").text
    assert "data-reload-on-refresh" not in page and "refresh-finished from:body" not in page
    assert "data-refresh-note hidden" in page and "Show the latest results" in page


# ---------------------------------------------------------------- P-051

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
TODAY = date(2026, 12, 21)


def test_P051_the_automatic_follow_up_is_not_an_interview(ctx: AppContext) -> None:
    """Mark applied sets "Follow up" a week out (FR-904); moving on to Screening kept it, and Today
    listed it under "Interviews coming up". A real next step in Screening still counts."""
    config = TrackerConfig(tz=NEW_YORK)
    with ctx.session_factory() as session, session.begin():
        reply = create_application(
            session, ApplicationInput(status="applied", title="Copywriter"), NOW, config
        )
        assert (reply.next_action, reply.next_action_due) == (FOLLOW_UP, TODAY + timedelta(days=7))
        change_status(session, reply, "screening", NOW, config)
        call = create_application(
            session,
            ApplicationInput(
                status="screening",
                title="Content writer",
                next_action="Call with the hiring manager",
                next_action_due=TODAY + timedelta(days=2),
            ),
            NOW,
            config,
        )
        named = create_application(
            session,
            ApplicationInput(
                status="applied",
                title="Editor",
                next_action=" follow up ",
                next_action_due=TODAY + timedelta(days=3),
            ),
            NOW,
            config,
        )
        session.flush()
        views = {v.title: v for v in load_views(session, NOW, config)}
        assert reply.status == "screening" and call.id and named.id
    assert not is_interview(views["Copywriter"])
    assert not is_interview(views["Editor"])  # the same words typed by hand
    assert is_interview(views["Content writer"])
    assert [v.title for v in upcoming_interviews(list(views.values()), TODAY)] == ["Content writer"]


def test_P051_today_page_no_longer_lists_it(ctx: AppContext, web: TestClient) -> None:
    """Through the page: the Screening application's follow-up isn't under interviews."""
    config = TrackerConfig(tz=NEW_YORK)
    now = ctx.clock.now()
    with ctx.session_factory() as session, session.begin():
        app = create_application(session, ApplicationInput(status="applied", title="Copywriter"), now, config)
        change_status(session, app, "screening", now, config)
    with ctx.session_factory() as session:
        today = build_today(session, now=now, config=config, daily_goal=5, profiles=None)
    assert today.upcoming == []
    assert "No interviews in the next 14 days." in web.get("/today").text


# ---------------------------------------------------------------- P-052


def test_P052_idle_progress_texts_are_hidden_from_screen_readers() -> None:
    """`opacity: 0` alone left "Checking…" and "Loading…" in the accessibility tree; idle they are
    `visibility: hidden` too, and visible again while a request runs."""
    css = CSS.read_text(encoding="utf-8")
    idle = re.search(r"\n\.htmx-indicator \{(.*?)\}", css, re.S)
    busy = re.search(r"\.htmx-request\.htmx-indicator \{(.*?)\}", css, re.S)
    assert idle is not None and busy is not None
    assert "opacity: 0;" in idle.group(1) and "visibility: hidden;" in idle.group(1)
    assert "opacity: 1;" in busy.group(1) and "visibility: visible;" in busy.group(1)


# ---------------------------------------------------------------- P-053


def test_P053_sources_say_when_the_next_scheduled_refresh_runs(ctx: AppContext, web: TestClient) -> None:
    """With the scheduler on, a working source's next run is the next refresh, with its time; with
    none it stays "When you refresh"."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    watch(ctx, "greenhouse", "acme", "Acme")
    assert "When you refresh" in _card(web.get("/sources").text, "greenhouse")

    web.app.state.scheduler_enabled = True  # type: ignore[attr-defined]
    never = _card(web.get("/sources").text, "greenhouse")
    assert "With the next refresh, within a minute" in never  # never refreshed: due at once

    with ctx.session_factory() as session, session.begin():
        record_full_refresh(session, ctx.clock.now() - timedelta(hours=1))
    later = _card(web.get("/sources").text, "greenhouse")
    hours = ctx.settings.refresh_interval_hours - 1
    assert "With the next refresh, <time" in later and f">in {hours} hours</time>" in later
    assert "When you refresh" not in later
    listed = _card(web.get("/sources/list", headers=HTMX).text, "greenhouse")  # the polled list too
    assert "With the next refresh" in listed
    off = web.post("/sources/greenhouse/enabled", data={"enabled": "on"}, headers=HTMX).text
    assert "With the next refresh" in html.unescape(off)  # and a card swapped in by its switch


# ---------------------------------------------------------------- P-054


def _ids(ctx: AppContext) -> dict[str, int]:
    with ctx.session_factory() as session:
        return {c.name: c.id for c in session.scalars(select(Company))}


def test_P054_companies_with_matching_jobs_come_first(ctx: AppContext) -> None:
    """Most matching jobs first; the rest, and ties, stay A to Z."""
    for slug, name in [
        ("acme", "Acme"),
        ("globex", "Globex"),
        ("initech", "Initech"),
        ("umbrella", "Umbrella"),
    ]:
        watch(ctx, "greenhouse", slug, name)
    ids = _ids(ctx)
    matching = {ids["Umbrella"]: 3, ids["Globex"]: 1, ids["Initech"]: 3}
    with ctx.session_factory() as session:
        assert [r.company.name for r in list_companies(session, "watched", matching)] == [
            "Initech",
            "Umbrella",
            "Globex",
            "Acme",
        ]
        assert [r.company.name for r in list_companies(session, "watched")] == [
            "Acme",
            "Globex",
            "Initech",
            "Umbrella",
        ]


def test_P054_the_page_says_how_the_list_is_ordered(
    ctx: AppContext, web: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The order is explained above the table only when some company has a match."""
    for slug, name in [("acme", "Acme"), ("globex", "Globex")]:
        watch(ctx, "greenhouse", slug, name)
    page = web.get("/companies").text
    assert "come first" not in page
    globex = _ids(ctx)["Globex"]
    monkeypatch.setattr(
        "employmentmaxxing.web.routes.companies.matching_jobs_by_company", lambda *a, **k: {globex: 2}
    )
    page = web.get("/companies").text
    assert "Companies with jobs matching your role profiles come first" in page
    acme = _ids(ctx)["Acme"]
    assert page.index(f'id="company-{globex}"') < page.index(f'id="company-{acme}"')  # Globex first now
