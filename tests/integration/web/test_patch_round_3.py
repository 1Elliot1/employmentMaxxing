"""Patch round 3 (docs/PROBLEMS.md P-019 to P-029): what a new user met after Setup, each checked
over HTTP."""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import SavedSearch, SourceRun
from employmentmaxxing.ingest.orchestrator import source_enabled
from employmentmaxxing.match.ats_urls import parse_ats_board_url
from employmentmaxxing.profiles import save_profiles, starter_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import insert_seed, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
LAST_PROFILE_COOKIE = "em_search_profile"  # web.routes.search.LAST_PROFILE_COOKIE
WEB = Path(__file__).resolve().parents[3] / "src" / "employmentmaxxing" / "web"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def wizard(**overrides: Any) -> dict[str, Any]:
    form: dict[str, Any] = {
        "profiles": ["copywriting-content", "marketing-advertising"],
        "locations": "Remote (US)\nNew York, NY",
        "remote": "remote_or_hybrid",
        "sources": ["greenhouse", "remotive"],
        "ADZUNA_APP_ID": "",
        "ADZUNA_APP_KEY": "",
        "USAJOBS_API_KEY": "",
        "refresh_interval_hours": "12",
        "contact_email": "",
    }
    form.update(overrides)
    return form


def _text(response_text: str) -> str:
    return html.unescape(response_text)


def _section(page: str, start: str, end: str) -> str:
    return page.split(start, 1)[1].split(end, 1)[0]


def _saved(ctx: AppContext) -> list[SavedSearch]:
    with ctx.session_factory() as session:
        return list(session.scalars(select(SavedSearch).order_by(SavedSearch.id)))


# ---------------------------------------------------------------- P-019


def test_P019_setup_opens_search_with_the_first_profile(web: TestClient) -> None:
    """Setup lands on Search with the first picked profile applied, and the welcome note says so."""
    response = web.post("/setup", data=wizard(), headers=HTMX)
    assert response.status_code == 204
    target = response.headers["hx-redirect"]
    assert target == "/search?welcome=1&profile=copywriting-content"
    page = web.get(target)
    assert "Showing jobs for your <strong>Copywriting &amp; Content</strong> profile" in page.text
    assert '<option value="copywriting-content" selected>' in page.text


def test_P019_a_blank_profile_alone_isnt_applied(web: TestClient) -> None:
    """The blank profile has nothing to look for yet, so Search opens on every job."""
    response = web.post("/setup", data=wizard(profiles=["my-profile"]), headers=HTMX)
    assert response.headers["hx-redirect"] == "/search?welcome=1"


def test_P019_search_remembers_the_last_profile(web: TestClient) -> None:
    """A plain visit (the nav link) reopens the profile last picked; "Any (no profile)" forgets it;
    a profile that's gone or off is ignored, and HTMX requests are never redirected."""
    web.post("/setup", data=wizard(), headers=HTMX)
    picked = web.get("/search?profile=marketing-advertising")
    assert f"{LAST_PROFILE_COOKIE}=marketing-advertising" in picked.headers["set-cookie"]
    plain = web.get("/search", follow_redirects=False)
    assert plain.status_code == 303 and plain.headers["location"] == "/search?profile=marketing-advertising"
    assert web.get("/search", headers=HTMX, follow_redirects=False).status_code == 200
    web.get("/search?profile=")
    assert web.get("/search", follow_redirects=False).status_code == 200
    web.cookies.set(LAST_PROFILE_COOKIE, "no-such-profile", domain="127.0.0.1", path="/search")
    assert web.get("/search", follow_redirects=False).status_code == 200


def test_P019_sample_data_shows_every_sample_job(web: TestClient) -> None:
    """Load sample data opens on all of it (E2E-01 wants 20+ results), and leaves the remembered
    profile for the next plain visit."""
    web.post("/setup", data=wizard(), headers=HTMX)
    web.get("/search?welcome=1&profile=copywriting-content")
    loaded = web.post("/demo/load", headers=HTMX)
    assert loaded.headers["hx-redirect"] == "/search?sort=newest"
    shown = web.get("/search?sort=newest")
    assert shown.status_code == 200 and "set-cookie" not in shown.headers
    assert len(re.findall(r'<article class="card', shown.text)) >= 20
    assert (
        web.get("/search", follow_redirects=False).headers["location"]
        == "/search?profile=copywriting-content"
    )


# ---------------------------------------------------------------- P-020


def test_P020_setup_saves_a_search_per_profile(web: TestClient, ctx: AppContext) -> None:
    """One saved search per picked profile (Strong and Good jobs), never twice, none for the blank
    profile; Triage and Saved searches list them straight away."""
    web.post(
        "/setup",
        data=wizard(profiles=["copywriting-content", "marketing-advertising", "my-profile"]),
        headers=HTMX,
    )
    web.post("/setup", data=wizard(), headers=HTMX)  # running Setup again adds nothing
    saved = _saved(ctx)
    assert [(s.name, s.profile_id) for s in saved] == [
        ("Copywriting & Content", "copywriting-content"),
        ("Marketing & Advertising", "marketing-advertising"),
    ]
    assert all(s.filters == {"profile": [s.profile_id], "min_score": ["55"]} and not s.notify for s in saved)
    triage = _text(web.get("/triage").text)
    assert "Triage “Copywriting & Content”" in triage and "Save a search first" not in triage
    assert "Copywriting & Content" in _text(web.get("/saved").text)


def test_P020_triage_offers_a_one_click_search(web: TestClient, ctx: AppContext) -> None:
    """With profiles but no saved search, Triage's empty state saves one per profile in one click."""
    save_profiles(ctx.paths, list(starter_profiles())[:1])
    page = _text(web.get("/triage").text)
    assert "Save a search first" in page and "Save a search for Copywriting & Content" in page
    form = _section(page, 'hx-post="/saved"', "</form>")
    query = re.search(r'name="query" value="([^"]+)"', form)
    assert query is not None and 'name="then" value="triage"' in form
    response = web.post(
        "/saved",
        data={"name": "Copywriting & Content", "query": query.group(1), "then": "triage"},
        headers=HTMX,
    )
    assert response.status_code == 204 and response.headers["hx-redirect"] == "/triage"
    assert [s.profile_id for s in _saved(ctx)] == ["copywriting-content"]


def test_P020_today_hides_an_empty_week(web: TestClient) -> None:
    """Seven zero bars on a fresh install read as a week already missed: a line instead."""
    page = web.get("/today").text
    assert 'class="goal-week"' not in page
    assert "Your last seven days show here once you've sent an application this week." in _text(page)


# ---------------------------------------------------------------- P-022


def test_P022_back_to_search_returns_to_the_search(ctx: AppContext, web: TestClient) -> None:
    """The job page's back link keeps the search it was opened from; any other referrer, or one
    from another site, gives plain /search."""
    with ctx.session_factory() as session:
        insert_seed(session, NOW)
    came_from = f"{ORIGIN}/search?q=writer&remote=remote"
    page = web.get("/jobs/1", headers={"Referer": came_from}).text
    assert '<a href="/search?q=writer&amp;remote=remote">← Back to search</a>' in page
    for referrer in (f"{ORIGIN}/today", "https://example.com/search?q=evil", f"{ORIGIN}/search"):
        assert (
            '<a href="/search">← Back to search</a>' in web.get("/jobs/1", headers={"Referer": referrer}).text
        )
    assert '<a href="/search">← Back to search</a>' in web.get("/jobs/1").text


# ---------------------------------------------------------------- P-023


def test_P023_header_says_ok_and_keeps_its_time_current(ctx: AppContext, web: TestClient) -> None:
    """After a good refresh the header badge says OK (not "Working", which read as busy), and its
    relative time is marked for app.js to keep current, silently for screen readers."""
    with ctx.session_factory() as session, session.begin():
        session.add(
            SourceRun(source="remotive", target="writing", started_at=NOW, finished_at=NOW, status="ok")
        )
    widget = _section(web.get("/today").text, 'id="refresh-status"', "</form>")
    assert "OK</span>" in widget and "Working" not in widget
    assert re.search(
        r'<time datetime="[^"]+" title="[^"]+" data-live aria-live="off" '
        r'data-when-ms="\d+" data-now-ms="\d+">',
        widget,
    )
    sources = _text(web.get("/sources").text)
    assert "Working" in _section(sources, 'id="source-remotive"', "</article>")  # cards keep their label
    script = (WEB / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'querySelectorAll("time[data-live]")' in script and "window.setInterval(updateLiveTimes" in script


# ---------------------------------------------------------------- P-024


def test_P024_one_notice_when_no_company_is_watched(ctx: AppContext, web: TestClient) -> None:
    """A fresh install: one notice above the company boards, none on each card (also when one card
    is switched back on by itself)."""
    page = _text(web.get("/sources").text)
    assert page.count("You aren't watching any companies yet") == 1
    assert "None of your watched companies use" not in page
    fold = _section(page, '<details class="source-group__fold">', "</details>")
    assert "Show the 11 job-board systems it can check" in fold and 'id="source-lever"' in fold
    card = web.post("/sources/lever/enabled", data={"enabled": "on"}, headers=HTMX).text
    assert "None of your watched companies use" not in card and "No companies yet" in card
    watch(ctx, "greenhouse", "acme", "Acme")
    watched = _text(web.get("/sources").text)
    assert "You aren't watching any companies yet" not in watched and "source-group__fold" not in watched
    lever = _section(watched, 'id="source-lever"', "</article>")
    assert '<p class="muted">None of your watched companies use Lever yet' in lever


# ---------------------------------------------------------------- P-025


def test_P025_keyed_sources_start_off_until_their_key_is_pasted(web: TestClient, ctx: AppContext) -> None:
    """On the first run Adzuna and USAJOBS start unticked; pasting a key turns its source on (once
    it has every key it needs); USAJOBS's key says where its email goes."""
    page = web.get("/setup").text
    for source in ("adzuna", "usajobs"):
        assert f'name="sources" value="{source}">' in page, source
    assert 'name="sources" value="greenhouse" checked' in page
    usajobs_help = _section(page, 'id="key-USAJOBS_API_KEY-help"', "</p>")
    assert 'USAJOBS also needs your email: <a href="#setup-email">add it in step 6</a>' in usajobs_help
    web.post(
        "/setup", data=wizard(USAJOBS_API_KEY="usajobs-key-1", ADZUNA_APP_ID="only-the-id"), headers=HTMX
    )
    with ctx.session_factory() as session:
        enabled = {cid for cid, cls in REGISTRY.items() if source_enabled(session, cls)}
    assert "usajobs" in enabled and "adzuna" not in enabled  # Adzuna still lacks its app key


# ---------------------------------------------------------------- P-027


def test_P027_placeholders_are_examples() -> None:
    """Every placeholder starts with "e.g.", and the dark themes show them in grey italics."""
    found = []
    for template in (WEB / "templates").rglob("*.html"):
        found += re.findall(r"""placeholder=(["'])(.*?)\1""", template.read_text(encoding="utf-8"))
    assert found and all(text.startswith("e.g. ") for _, text in found), found
    css = (WEB / "static" / "css" / "theme-terminal.css").read_text(encoding="utf-8")
    rule = _section(css, ':root:not([data-theme="light"]) ::placeholder {', "}")
    assert "color: #9a9a9a;" in rule and "font-style: italic;" in rule and "opacity: 1;" in rule


# ---------------------------------------------------------------- P-028


def test_P028_bamboohr_file_hosts_arent_boards() -> None:
    """Careers pages load scripts and logos from BambooHR's own hosts; only company hosts count."""
    for url in (
        "https://staticfe.bamboohr.com/assets/embed.js",
        "https://static.bamboohr.com/logo.png",
        "https://cdn.bamboohr.com/x.js",
        "https://images.bamboohr.com/acme.png",
    ):
        assert parse_ats_board_url(url) is None, url
    board = parse_ats_board_url("https://acme.bamboohr.com/careers")
    assert board is not None and (board.ats, board.slug) == ("bamboohr", "acme")


# ---------------------------------------------------------------- P-029


def test_P029_no_run_now_until_a_source_is_set_up(web: TestClient) -> None:
    """USAJOBS with its key but no contact email says what it needs, without a Run now button."""
    web.post("/setup", data=wizard(USAJOBS_API_KEY="usajobs-key-1", sources=["usajobs"]), headers=HTMX)
    card = _text(_section(web.get("/sources").text, 'id="source-usajobs"', "</article>"))
    assert "Needs your contact email" in card and 'action="/sources/usajobs/run"' not in card
    web.post(
        "/setup",
        data=wizard(sources=["usajobs"], contact_email="me@example.com"),
        headers=HTMX,
    )
    ready = _section(web.get("/sources").text, 'id="source-usajobs"', "</article>")
    assert 'action="/sources/usajobs/run"' in ready


# ---------------------------------------------------------------- P-032


def test_P032_idle_header_looks_for_scheduled_refreshes(web: TestClient) -> None:
    """Found in the third click-through: the scheduler's first refresh ran while Search was open,
    and the header kept saying "Not refreshed yet". Idle, it now asks once a minute (answered 200
    so it keeps asking); the poll during a refresh still stops with 286 when it ends."""
    page = web.get("/today").text
    widget = _section(page, 'id="refresh-status"', ">")
    assert 'hx-get="/refresh/status?idle=1"' in widget
    assert 'hx-trigger="refresh-started from:body, every 60s"' in widget
    idle = web.get("/refresh/status?idle=1", headers=HTMX)
    assert idle.status_code == 200 and 'hx-get="/refresh/status?idle=1"' in idle.text
    assert web.get("/refresh/status", headers=HTMX).status_code == 286
    assert "hx-trigger" not in idle.headers
    manager = web.app.state.refresh_manager  # type: ignore[attr-defined]
    with manager._lock:  # a refresh the scheduler started
        manager._state.running = True
    try:
        found = web.get("/refresh/status?idle=1", headers=HTMX)
    finally:
        with manager._lock:
            manager._state.running = False
    assert found.status_code == 200 and found.headers["hx-trigger"] == "refresh-started"  # wakes Sources
    # Nothing planned yet in this stand-in, so it says it's starting (P-049), not "0 of 0 checks".
    assert 'hx-trigger="every 2s"' in found.text and "Starting the refresh" in found.text


# ---------------------------------------------------------------- P-033, P-036, P-037


def test_P033_job_page_shows_the_score_at_the_top(ctx: AppContext, web: TestClient) -> None:
    """On narrow screens the score section comes after the whole description; a chip at the top
    gives the score and links down to the reasons."""
    with ctx.session_factory() as session:
        insert_seed(session, NOW)
    page = web.get("/jobs/1").text
    chips = _section(page, '<ul class="chips" aria-label="About this job">', "</ul>")
    found = re.search(
        r'<a href="#score-heading">Score (\d+) · (\w+)<span class="visually-hidden">: see why', chips
    )
    assert found is not None and f"Score {found.group(1)} · {found.group(2)}</p>" in page


def test_P036_empty_search_agrees_with_the_welcome_note(ctx: AppContext) -> None:
    """While the first refresh is about to start by itself, the empty results say so instead of
    asking for Refresh now."""
    app = create_app(ctx)
    app.state.scheduler_enabled = True
    with TestClient(app, base_url=ORIGIN) as client:
        page = _text(client.get("/search?welcome=1").text)
    empty = _section(page, '<div class="empty-state"', "</div>")  # P-050 added attributes to it
    assert "Your first refresh is about to start" in empty and "press Refresh now" not in empty


def test_P037_one_signup_link_per_source(web: TestClient) -> None:
    """Adzuna has two key fields but one "Get a free key" link."""
    page = web.get("/setup").text
    assert page.count("https://developer.adzuna.com/signup") == 1
    assert page.count("https://developer.usajobs.gov/apirequest/") == 1
