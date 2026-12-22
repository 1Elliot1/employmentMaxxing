"""Patch round 2 (docs/PROBLEMS.md P-005 to P-017): the rough edges found by clicking through a fresh
install, each checked over HTTP."""

from __future__ import annotations

import html
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import SourceRun
from employmentmaxxing.ingest.detect import NOT_AN_ADDRESS, looks_like_address
from employmentmaxxing.ingest.refresh_manager import RefreshState
from employmentmaxxing.profiles import REMOTE_LABELS, starter_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.search.filters import parse_filters
from employmentmaxxing.triage import load_queue
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job, insert_seed, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
QUERY = "q=title:writer&posted_within=7d&min_score=0"
STATIC = Path(__file__).resolve().parents[3] / "src" / "employmentmaxxing" / "web" / "static"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


@pytest.fixture
def seeded(ctx: AppContext) -> Iterator[TestClient]:
    with ctx.session_factory() as session:
        insert_seed(session, NOW)
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _text(response_text: str) -> str:
    return html.unescape(response_text)


def _section(page: str, start: str, end: str = "</section>") -> str:
    return page.split(start, 1)[1].split(end, 1)[0]


def test_P005_filter_panel_counts_its_filters_and_closes_on_narrow_screens(seeded: TestClient) -> None:
    """The summary says how many panel filters are on (search words, sort and page don't count), and
    app.js closes the panel below the two-column width so results come first on a phone."""
    assert parse_filters({"q": ["writer"], "sort": ["oldest"], "page": ["2"]}).panel_count() == 0
    assert parse_filters({"remote": ["remote"], "min_score": ["50"]}).panel_count() == 2
    plain = seeded.get("/search").text
    assert "data-close-narrow" in plain and 'class="filter-count"' not in plain
    filtered = seeded.get("/search?remote=remote&min_score=50").text
    assert '<span class="filter-count">(2 on)</span>' in filtered
    script = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "details[data-close-narrow]" in script and "(max-width: 1023.98px)" in script


def test_P006_empty_search_points_at_the_refresh_button(web: TestClient) -> None:
    """No repeated "No jobs yet", no terminal command; the Refresh button and Companies instead."""
    empty = _section(web.get("/search").text, '<div class="empty-state"', "</div>")
    assert empty.count("No jobs yet") == 1
    assert "employmentmaxxing refresh" not in empty and "turn on job sources" not in empty
    assert "press <strong>Refresh now</strong> at the top" in empty and 'href="/companies"' in empty


def test_P007_welcome_note_says_the_first_refresh_starts_by_itself(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After Setup: "starts by itself" when the scheduler is on and nothing has refreshed yet,
    "fetching jobs now" while it runs, and the Refresh-now wording when there's no scheduler."""
    app = create_app(ctx)
    with TestClient(app, base_url=ORIGIN) as client:
        manual = _text(client.get("/search?welcome=1").text)
        assert 'Press "Refresh now" at the top' in manual
        app.state.scheduler_enabled = True
        soon = _text(client.get("/search?welcome=1").text)
        assert "Your first refresh starts by itself within a minute" in soon
        monkeypatch.setattr(app.state.refresh_manager, "snapshot", lambda: RefreshState(running=True))
        running = _text(client.get("/search?welcome=1").text)
        assert "Your first refresh is fetching jobs now" in running
        assert "You're set up" not in _text(client.get("/search").text)


def test_P008_saved_searches_send_people_to_settings_for_the_daily_email(web: TestClient) -> None:
    """The Saved searches page links to the Daily email section of Settings, which has that anchor."""
    box = _section(web.get("/saved").text, 'id="digest-heading"')
    assert 'href="/settings#daily-email"' in box and "follow &#34;Daily email&#34; in the README" not in box
    assert 'id="daily-email"' in web.get("/settings").text


def test_P009_search_links_to_role_profiles(web: TestClient) -> None:
    """Profiles drive every search, so the profile filter links to them."""
    assert '<a href="/profiles">Edit role profiles</a>' in web.get("/search").text


def test_P010_profiles_show_setup_wording_for_remote(web: TestClient) -> None:
    """The list and the edit form say "Remote, hybrid or on-site in my locations", not "onsite ok"."""
    listing = _text(web.get("/profiles").text)
    starters = starter_profiles()
    for profile in starters:
        assert f"Work mode: {REMOTE_LABELS[profile.remote]}" in listing
    assert "onsite ok" not in listing.lower() and "Remote: " not in listing
    form = _text(web.get(f"/profiles/{starters[0].id}").text)
    assert ">Remote, hybrid or on-site in my locations</option>" in form and "Onsite ok" not in form


def test_P011_dismiss_reason_has_a_visible_label(seeded: TestClient) -> None:
    """The reason select reads "Reason" on screen, keeps its full name for screen readers and offers
    "None given" instead of a bare "No reason"."""
    page = seeded.get("/search").text
    assert 'Reason<span class="visually-hidden"> for dismissing this job</span></label>' in page
    assert '<option value="">None given</option>' in page and ">No reason<" not in page


def test_P012_every_setup_step_has_the_same_box() -> None:
    """Checkbox steps (1, 3 and 4) get the border the other steps have."""
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    rule = css.split(".setup-form > fieldset.checks {", 1)[1].split("}", 1)[0]
    assert "border: 1px solid var(--border)" in rule


def _jobs(ctx: AppContext, count: int, title: str) -> list[int]:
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


def test_P013_today_and_triage_count_the_same_jobs(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    """Today counts every job Triage will go through (P-035), and Triage starts with the ones found since
    the last visit."""
    frozen_clock.set(NOW - timedelta(hours=1))
    older = _jobs(ctx, 3, "Writer old")
    with ctx.session_factory() as session, session.begin():
        saved_id = create_saved(session, "Writers", QUERY, NOW).id
    frozen_clock.set(NOW + timedelta(hours=3))
    new = _jobs(ctx, 2, "Writer new")
    triage = _text(_section(web.get("/today").text, 'id="triage-heading"'))
    assert "<strong>Writers</strong>: 5 new" in triage and "older" not in triage
    started = web.post(f"/triage/{saved_id}/start", headers=HTMX)
    assert started.status_code == 204
    with ctx.session_factory() as session:
        queue = load_queue(session, saved_id)
    assert queue is not None and set(queue.job_ids[:2]) == set(new) and set(queue.job_ids[2:]) == set(older)
    card = web.get(f"/triage/{saved_id}?pos=0").text
    assert 'Reason<span class="visually-hidden"> for dismissing</span></label>' in card  # P-011 in Triage
    lede = _text(web.get("/triage").text)
    assert "jobs you haven't opened yet, one at a time, starting with the ones found since your last" in lede


@pytest.mark.parametrize(
    ("typed", "ok"),
    [
        ("hello", False),
        ("Acme Inc", False),
        ("", False),
        ("acme .com", False),
        ("http://localhost:8000", False),
        ("acme.com", True),
        ("https://acme.com/careers", True),
        ("boards.greenhouse.io/acme", True),
    ],
)
def test_P014_looks_like_address(typed: str, ok: bool) -> None:
    assert looks_like_address(typed) is ok


def test_P014_typing_a_name_gets_a_plain_hint(web: TestClient) -> None:
    """No DNS lookup and no "couldn't look up hello": a hint with an example link."""
    check = web.post("/companies/check", data={"url": "hello"}, headers=HTMX)
    assert check.status_code == 200
    text = _text(check.text)
    assert NOT_AN_ADDRESS in text and "look up" not in text


def test_P015_P016_source_cards_explain_no_companies_and_spent_limits(ctx: AppContext) -> None:
    """A job-board system no watched company uses says so instead of "Not run yet" with a Run button;
    a source whose daily call limit cut its last run says that nothing is wrong."""
    watch(ctx, "greenhouse", "acme", "Acme")
    with ctx.session_factory() as session, session.begin():
        for target, status, error in [
            ("writing", "ok", None),
            ("marketing", "skipped", "budget: remotive: daily budget of 4 calls is spent"),
        ]:
            session.add(
                SourceRun(
                    source="remotive",
                    target=target,
                    started_at=NOW,
                    finished_at=NOW,
                    status=status,
                    error=error,
                )
            )
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        page = _text(client.get("/sources").text)
    lever = _section(page, 'id="source-lever"', "</article>")
    assert "No companies yet" in lever and "None of your watched companies use Lever yet" in lever
    assert 'action="/sources/lever/run"' not in lever and "Once you watch a company that uses it" in lever
    greenhouse = _section(page, 'id="source-greenhouse"', "</article>")
    assert "No companies yet" not in greenhouse and 'action="/sources/greenhouse/run"' in greenhouse
    remotive = _section(page, 'id="source-remotive"', "</article>")
    assert "The last run skipped 1 of its 2 checks" in remotive
    assert "daily call limit was used up. Nothing is wrong; they run again tomorrow" in remotive
    assert "No companies yet" not in remotive and "skipped" not in greenhouse


def test_P017_bad_link_values_get_plain_notes(web: TestClient) -> None:
    """A hand-edited link names the filter as the page does, not as a URL parameter."""
    notes = parse_filters(
        {"sort": ["match"], "remote": ["moon"], "min_score": ["lots"], "posted_from": ["soon"]}
    ).warnings
    assert notes == (
        'Some "Work mode" values in this link aren\'t ones the app knows, so they were ignored.',
        'This link\'s "Sort by" value "match" isn\'t one the app knows, so it was ignored.',
        'This link\'s "From" value "soon" isn\'t a date like 2026-12-01, so it was ignored.',
        'This link\'s "Minimum Real Job Score" value "lots" isn\'t a whole number, so it was ignored.',
    )
    page = _text(web.get("/search?sort=match").text)
    assert 'This link\'s "Sort by" value "match" isn\'t one the app knows' in page and "Ignored" not in page
