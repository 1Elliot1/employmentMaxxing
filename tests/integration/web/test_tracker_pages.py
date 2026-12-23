"""Tracker pages, job-page actions, the drawer and the applications JSON API (FR-901..908, §6.13)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.service import ApplicationInput, TrackerConfig, create_application, track_job
from employmentmaxxing.web.app import create_app
from employmentmaxxing.web.security import CSP
from emx_testing import insert_job

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
BOARD_URL = ORIGIN + "/tracker"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _add(ctx: AppContext, **fields: object) -> int:
    data = ApplicationInput(**{"status": "applied", "title": "Writer", "company": "Acme"} | fields)  # type: ignore[arg-type]
    with ctx.session_factory() as session, session.begin():
        return create_application(session, data, NOW, TrackerConfig.from_context(ctx)).id


def _job(ctx: AppContext, title: str = "Brand Copywriter") -> int:
    with ctx.session_factory() as session:
        return int(
            insert_job(session, source="lever", posted=NOW - timedelta(days=1), now=NOW, title=title).id
        )


def _card_ids(html: str, status: str) -> list[int]:
    block = re.search(rf'data-kanban-column="{status}"[^>]*>(.*?)</ul>', html, re.S)
    assert block is not None, status
    return [int(i) for i in re.findall(r'<li class="app-card[^"]*" id="app-(\d+)"', block.group(1))]


def test_empty_tracker_and_nav(web: TestClient) -> None:
    page = web.get("/tracker")
    assert page.status_code == 200
    assert page.headers["content-security-policy"] == CSP
    assert "No applications yet" in page.text
    assert '<a href="/tracker" aria-current="page">Tracker</a>' in page.text
    assert '<a href="/insights">Insights</a>' in page.text
    assert "follow-up" not in page.text.split("<main", 1)[0]  # no due badge


def test_board_columns_and_closed_sub_lists(ctx: AppContext, web: TestClient) -> None:
    """FR-907: Saved, Applied, Screening, Interviewing, Offer, Closed (split into four)."""
    ids = {
        status: _add(ctx, status=status, title=f"{status} job")
        for status in (
            "saved",
            "applied",
            "screening",
            "interviewing",
            "offer",
            "accepted",
            "rejected",
            "ghosted",
            "withdrawn",
        )
    }
    html = web.get("/tracker").text
    headings = re.findall(r'<h2 id="col-(\w+)" class="board-col__title">(\w+)', html)
    assert headings == [
        ("saved", "Saved"),
        ("applied", "Applied"),
        ("screening", "Screening"),
        ("interviewing", "Interviewing"),
        ("offer", "Offer"),
        ("closed", "Closed"),
    ]
    assert re.findall(r'<h3 id="sub-(\w+)" class="board-sub">', html) == [
        "accepted",
        "rejected",
        "ghosted",
        "withdrawn",
    ]
    for status, app_id in ids.items():
        assert _card_ids(html, status) == [app_id]
    assert html.count('draggable="true"') == 9
    assert html.count('<label for="move-') == 9  # every card has the keyboard alternative


def test_move_keeps_filters_and_focus(ctx: AppContext, web: TestClient) -> None:
    """A move re-renders the board for the page the user is on, and marks the moved card's menu."""
    first = _add(ctx, title="Alpha", method="referral")
    _add(ctx, title="Beta", method="email")
    response = web.post(
        f"/tracker/{first}/status",
        data={"status": "screening"},
        headers=HTMX | {"HX-Current-URL": BOARD_URL + "?method=referral"},
    )
    assert response.status_code == 200
    assert "Beta" not in response.text and "Alpha" in response.text
    assert _card_ids(response.text, "screening") == [first]
    assert f'id="move-{first}" name="status" data-focus-after-swap' in response.text
    assert 'hx-get="/tracker?method=referral"' in response.text  # refreshes keep the filter
    plain = web.post(
        f"/tracker/{first}/status",
        data={"status": "offer"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": web.cookies.get("employmentmaxxing_csrf", "")},
        follow_redirects=False,
    )
    assert plain.status_code == 303 and plain.headers["location"] == "/tracker"


def test_table_sorting_and_filters(ctx: AppContext, web: TestClient) -> None:
    a = _add(
        ctx,
        title="Copy Lead",
        company="Zeta",
        method="linkedin",
        tags=["remote"],
        applied_on=date(2026, 11, 2),
    )
    b = _add(
        ctx,
        title="Brand Writer",
        company="Acme",
        method="email",
        tags=["onsite"],
        applied_on=date(2026, 12, 1),
    )
    c = _add(
        ctx, status="saved", title="Annual Report Editor", company="Mid", notes="ask about the brand book"
    )

    def rows(url: str) -> list[int]:
        return [int(i) for i in re.findall(r'<tr id="row-(\d+)">', web.get(url).text)]

    assert rows("/tracker?view=table&sort=title&order=asc") == [c, b, a]
    assert rows("/tracker?view=table&sort=company&order=desc") == [a, c, b]
    assert rows("/tracker?view=table&sort=applied&order=asc") == [a, b, c]  # no date goes last
    assert rows("/tracker?view=table&sort=applied&order=desc") == [b, a, c]
    assert rows("/tracker?view=table&sort=status&order=asc") == [c, a, b]
    assert rows("/tracker?view=table&method=linkedin") == [a]
    assert rows("/tracker?view=table&status=saved") == [c]
    assert rows("/tracker?view=table&tag=REMOTE") == [a]
    assert rows("/tracker?view=table&q=brand&sort=title&order=asc") == [c, b]  # title or notes
    assert rows("/tracker?view=table&applied_from=2026-11-15&applied_to=2026-12-31") == [b]
    assert rows("/tracker?view=table&sort=bogus&status=nope&applied_from=x") == rows("/tracker?view=table")
    html = web.get("/tracker?view=table&sort=title&order=asc").text
    assert (
        '<th scope="col" aria-sort="ascending">'
        '<a href="/tracker?view=table&amp;sort=title&amp;order=desc">Job' in html
    )
    assert "Nothing matches these filters" in web.get("/tracker?q=nothing-like-this").text
    partial = web.get("/tracker?view=table", headers={"HX-Request": "true"})
    assert 'id="tracker-body"' in partial.text
    assert "<html" not in partial.text


def test_due_strip_nav_badge_and_search_widget(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    """FR-904: follow-ups due today or overdue show in the tracker header, the nav and on Search."""
    overdue = _add(ctx, title="Old one", next_action="Email Dana", next_action_due=date(2026, 12, 1))
    today = NOW.astimezone(ctx.timezone()).date()
    due_today = _add(ctx, title="Today one", next_action_due=today)
    _add(ctx, title="Later one", next_action_due=today + timedelta(days=3))
    _add(ctx, title="Closed one", status="rejected", next_action_due=date(2026, 12, 1))
    page = web.get("/tracker").text
    strip = page.split('class="attention"', 1)[1].split("</section>", 1)[0]
    assert "1 due today" in strip and "1 overdue" in strip
    assert strip.index("Old one") < strip.index("Today one")
    assert "Later one" not in strip and "Closed one" not in strip
    assert "Email Dana" in strip
    assert '<span class="nav-count">2<span class="visually-hidden"> follow-ups due</span>' in page
    assert "2 follow-ups due</strong> today or overdue" in web.get("/search").text
    done = web.post(f"/tracker/{overdue}/done", data={}, headers=HTMX | {"HX-Current-URL": BOARD_URL})
    assert done.status_code == 200 and "Old one" not in done.text.split('class="tabs"', 1)[0]
    with ctx.session_factory() as session:
        app = session.get(Application, overdue)
        assert app is not None and app.next_action is None and app.next_action_due is None
    assert due_today


def test_drawer_page_edit_and_errors(ctx: AppContext, web: TestClient) -> None:
    """The drawer (HTMX) and the full page show fields, history and the snapshot; edits save."""
    app_id = _add(
        ctx, title="Writer", notes="First **draft**\n\n<script>alert(1)</script> [x](javascript:alert(2))"
    )
    page = web.get(f"/tracker/{app_id}")
    assert page.status_code == 200
    assert '<h1 id="app-title"' in page.text and "data-close-drawer" not in page.text
    assert "<strong>draft</strong>" in page.text
    assert "<script>alert" not in page.text and 'href="javascript:' not in page.text  # AT-SEC-06
    assert "Added as Applied" in page.text
    drawer = web.get(f"/tracker/{app_id}", headers=HTMX | {"HX-Current-URL": BOARD_URL})
    assert '<h2 id="app-title"' in drawer.text and "data-close-drawer" in drawer.text
    assert "<html" not in drawer.text
    form = {
        "status": "screening",
        "title": "Senior Writer",
        "company": "Acme",
        "method": "referral",
        "tags": "x, y",
        "notes": "Updated",
        "next_action": "Prep",
        "next_action_due": "2026-12-20",
        "cover_letter": "1",
        "applied_on": "2026-12-09",
    }
    saved = web.post(f"/tracker/{app_id}", data=form, headers=HTMX | {"HX-Current-URL": BOARD_URL})
    assert saved.status_code == 200
    assert saved.headers["HX-Trigger"] == "tracker-changed"
    assert "Saved." in saved.text and "Applied → Screening" in saved.text
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None
        assert (app.status, app.method, app.tags, app.cover_letter) == (
            "screening",
            "referral",
            ["x", "y"],
            True,
        )
        assert app.snapshot["title"] == "Senior Writer"
        assert app.next_action_due == date(2026, 12, 20)
    bad = web.post(
        f"/tracker/{app_id}", data=form | {"contact_email": "nope", "title": "Typed"}, headers=HTMX
    )
    assert "That wasn't saved" in bad.text and 'value="Typed"' in bad.text
    full_bad = web.post(
        f"/tracker/{app_id}",
        data=form | {"next_action_due": "soon"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": web.cookies.get("employmentmaxxing_csrf", "")},
    )
    assert full_bad.status_code == 400
    assert web.get("/tracker/999").status_code == 404
    assert web.post("/tracker/999", data=form, headers=HTMX).status_code == 404
    assert web.post(f"/tracker/{app_id}/explode", data={}, headers=HTMX).status_code == 400
    done = web.post(f"/tracker/{app_id}/done", data={}, headers=HTMX | {"HX-Target": "application-detail"})
    assert 'id="application-detail"' in done.text and done.headers["HX-Trigger"] == "tracker-changed"
    gone = web.post(f"/tracker/{app_id}/delete", data={}, headers=HTMX)
    assert gone.status_code == 204 and gone.headers["HX-Redirect"] == "/tracker"
    assert web.post(f"/tracker/{app_id}/delete", data={}, headers=HTMX).status_code == 404


def test_new_application_page(web: TestClient) -> None:
    page = web.get("/tracker/new")
    assert page.status_code == 200
    assert '<label for="f-title">Job title</label>' in page.text
    assert '<label for="f-description">Job description (optional)</label>' in page.text
    assert web.get("/tracker/import").status_code == 200


def test_job_actions_mark_applied_from_card_and_page(ctx: AppContext, web: TestClient) -> None:
    """Search cards and the job page offer Save and Mark applied; afterwards they link to the tracker."""
    job_id = _job(ctx)
    search = web.get("/search?posted_within=any").text
    card = search.split(f'id="job-{job_id}"', 1)[1].split("</article>", 1)[0]
    assert "Mark applied" in card and 'name="where" value="card"' in card
    marked = web.post(f"/jobs/{job_id}/track", data={"status": "applied", "where": "card"}, headers=HTMX)
    assert marked.status_code == 200
    assert re.search(r'In your tracker: <a href="/tracker/\d+">Applied</a> · Follow up due', marked.text)
    assert "Open listing" in marked.text  # the card keeps its listing link
    assert "Mark applied" not in marked.text and "Dismiss" not in marked.text
    page = web.get(f"/jobs/{job_id}").text
    assert "In your tracker" in page and 'name="where" value="page"' not in page
    hidden = web.get("/search?posted_within=any").text  # applied jobs are hidden by default
    assert f'id="job-{job_id}"' not in hidden
    other = _job(ctx, "Content Writer")
    web.post(f"/jobs/{other}/state", data={"state": "saved"}, headers=HTMX)
    still_shown = web.get("/search?posted_within=any").text  # merely saved jobs stay visible
    assert f'id="job-{other}"' in still_shown
    assert web.post("/jobs/9999/track", data={"status": "applied"}, headers=HTMX).status_code == 404
    assert web.post(f"/jobs/{other}/track", data={"status": "hired"}, headers=HTMX).status_code == 400
    redirect = web.post(
        f"/jobs/{other}/track",
        data={"status": "applied"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": web.cookies.get("employmentmaxxing_csrf", "")},
        follow_redirects=False,
    )
    assert redirect.status_code == 303


def test_api_applications_crud(ctx: AppContext, web: TestClient) -> None:
    """SPEC §6.13: GET/POST/PATCH/DELETE /api/applications and POST .../status."""
    job_id = _job(ctx)
    created = web.post("/api/applications", json={"job_id": job_id, "status": "saved"}, headers=HTMX)
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "saved" and body["job_id"] == job_id
    assert body["snapshot"]["title"] == "Brand Copywriter"
    app_id = body["id"]
    manual = web.post(
        "/api/applications",
        json={"title": "Editor", "company": "Initech", "status": "applied", "tags": ["a"], "notes": "n"},
        headers=HTMX,
    )
    assert manual.status_code == 201 and manual.json()["next_action"] == "Follow up"
    moved = web.post(
        f"/api/applications/{app_id}/status", json={"status": "applied", "note": "sent"}, headers=HTMX
    )
    assert moved.json()["events"][-1] == {
        "from": "saved",
        "to": "applied",
        "at": NOW.isoformat(),
        "note": "sent",
    }
    patched = web.patch(
        f"/api/applications/{app_id}", json={"method": "email", "notes": None, "status": None}, headers=HTMX
    )
    assert patched.status_code == 200
    assert patched.json()["method"] == "email" and patched.json()["status"] == "applied"
    listing = web.get("/api/applications?method=email").json()
    assert listing["total"] == 1 and listing["applications"][0]["id"] == app_id
    assert web.get("/api/applications").json()["total"] == 2
    assert web.get(f"/api/applications/{app_id}").json()["method"] == "email"
    assert web.get("/api/applications/999").status_code == 404
    assert web.patch("/api/applications/999", json={}, headers=HTMX).status_code == 404
    assert web.post("/api/applications/999/status", json={"status": "offer"}, headers=HTMX).status_code == 404
    assert (
        web.post(f"/api/applications/{app_id}/status", json={"status": "x"}, headers=HTMX).status_code == 400
    )
    assert (
        web.patch(f"/api/applications/{app_id}", json={"contact_email": "x"}, headers=HTMX).status_code == 400
    )
    assert web.post("/api/applications", json={"job_id": 999}, headers=HTMX).status_code == 404
    assert web.post("/api/applications", json={"status": "applied"}, headers=HTMX).status_code == 400
    assert web.post("/api/applications", json={"title": "x"}).status_code == 403  # CSRF applies here too
    assert web.delete(f"/api/applications/{app_id}", headers=HTMX).status_code == 204
    assert web.delete(f"/api/applications/{app_id}", headers=HTMX).status_code == 404
    with ctx.session_factory() as session:
        assert len(list(session.scalars(select(Application)))) == 1


def test_board_marks_posting_closed_and_ghost(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    job_id = _job(ctx)
    with ctx.session_factory() as session, session.begin():
        track_job(session, job_id, "applied", NOW, TrackerConfig.from_context(ctx))
    frozen_clock.set(NOW + timedelta(days=30))
    html = web.get("/tracker").text
    card = html.split('id="app-1"', 1)[1].split('class="move-form"', 1)[0]
    assert "Mark as ghosted?" in card and "Overdue" in card
    assert "Not yet, remind me in 7 days" in html
