"""What the user typed in the Tracker is never lost along the way: marking a job applied (P-098),
marking a step done (P-099), unsaving or dismissing (P-100), and saving an application whose
details were open while its card moved (P-101)."""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.db.models import Application, ApplicationEvent, Job, SavedSearch, UserJobState
from employmentmaxxing.jobs import set_state
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.tracker.service import TrackerConfig, change_status, track_job
from employmentmaxxing.tracker.snapshots import TYPED
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN, "HX-Current-URL": ORIGIN + "/tracker"}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
LINK = "https://boards.greenhouse.io/acme/jobs/4012345"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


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
            description="The job's own description.",
            url=LINK,
        )
        return int(job.id)


def _save_job(ctx: AppContext, job_id: int) -> int:
    with ctx.session_factory() as session, session.begin():
        set_state(session, job_id, "saved", NOW)
    return _app(ctx).id


def _app(ctx: AppContext) -> Application:
    with ctx.session_factory() as session:
        return session.scalars(select(Application)).one()


def _apps(ctx: AppContext) -> list[Application]:
    with ctx.session_factory() as session:
        return list(session.scalars(select(Application)))


def _history(ctx: AppContext) -> list[tuple[str | None, str]]:
    with ctx.session_factory() as session:
        events = session.scalars(select(ApplicationEvent).order_by(ApplicationEvent.id))
        return [(e.from_status, e.to_status) for e in events]


def _open_details(web: TestClient, app_id: int) -> dict[str, str]:
    """The edit form as a browser would send it back untouched, hidden fields included."""
    page = web.get(f"/tracker/{app_id}", headers=HTMX).text
    form = page.split('class="application-form"', 1)[1].split("</form>", 1)[0]
    values: dict[str, str] = {}
    for tag in re.findall(r"<input [^>]*>", form):
        name = re.search(r'name="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name and ('type="checkbox"' not in tag or " checked" in tag):
            values[name.group(1)] = html.unescape(value.group(1)) if value else ""
    for name_, options in re.findall(r'<select[^>]* name="([^"]+)">(.*?)</select>', form, re.S):
        chosen = re.search(r'value="([^"]*)" selected', options)
        values[name_] = chosen.group(1) if chosen else ""
    for name_, text in re.findall(r'<textarea[^>]* name="([^"]+)"[^>]*>(.*?)</textarea>', form, re.S):
        values[name_] = html.unescape(text)
    return values


def _post(web: TestClient, url: str, data: dict[str, Any]) -> str:
    answer = web.post(url, data=data, headers=HTMX)
    assert answer.status_code in (200, 204), answer.text
    return answer.text


# ------------------------------------------------------------------ P-098: marking applied


def test_P098_adding_an_application_keeps_what_was_typed(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    """A link the app knows fills in the rest of the job; it doesn't replace what was typed."""
    typed = {"title": "Copywriter, Brand Team", "salary": "$95k", "description": "What the recruiter sent."}
    _post(web, "/tracker/new", {"status": "applied", "url": LINK} | typed)
    app = _app(ctx)
    assert app.job_id == job_id and app.status == "applied"
    snap = app.snapshot
    assert (snap["title"], snap["salary"]) == ("Copywriter, Brand Team", "$95k")
    assert snap["description_text"] == "What the recruiter sent."
    assert snap["company"] == "Acme"  # not typed, so the job's own
    page = web.get(f"/tracker/{app.id}").text
    assert "What the recruiter sent." in page and "The job's own" not in html.unescape(page)


@pytest.mark.parametrize("in_one_save", [True, False])
def test_P098_a_corrected_job_keeps_the_correction_when_applied(
    ctx: AppContext, web: TestClient, job_id: int, in_one_save: bool
) -> None:
    app_id = _save_job(ctx, job_id)
    with ctx.session_factory() as session, session.begin():
        job = session.get_one(Job, job_id)  # the employer edits the posting after it was saved
        job.company_name, job.description_text, job.score = "Acme Studios", "Rewritten.", 64
    form = _open_details(web, app_id) | {"title": "Copywriter II", "salary": ""}
    if in_one_save:
        _post(web, f"/tracker/{app_id}", form | {"status": "applied"})
    else:
        _post(web, f"/tracker/{app_id}", form)
        _post(web, f"/jobs/{job_id}/track", {"status": "applied"})
    snap = _app(ctx).snapshot
    assert snap["title"] == "Copywriter II"
    # D-053: everything the user didn't type shows the job as it was when they applied.
    assert (snap["company"], snap["description_text"], snap["score_at_apply"]) == (
        "Acme Studios",
        "Rewritten.",
        64,
    )


def test_P098_a_field_the_user_emptied_stays_empty(ctx: AppContext, web: TestClient, job_id: int) -> None:
    app_id = _save_job(ctx, job_id)
    assert _app(ctx).snapshot["company"] == "Acme"
    _post(web, f"/tracker/{app_id}", _open_details(web, app_id) | {"company": "", "status": "applied"})
    assert _app(ctx).snapshot["company"] is None


def test_P098_an_application_from_before_this_fix_keeps_its_fields(ctx: AppContext, job_id: int) -> None:
    """Its copy of the job doesn't say which fields were typed, so none of them is replaced."""
    app_id = _save_job(ctx, job_id)
    with ctx.session_factory() as session, session.begin():
        app = session.get_one(Application, app_id)
        old = {k: v for k, v in app.snapshot.items() if k != TYPED}
        app.snapshot = old | {"title": "Copywriter II", "salary": None}
        session.get_one(Job, job_id).score = 64
    with ctx.session_factory() as session, session.begin():
        change_status(session, session.get_one(Application, app_id), "applied", NOW, TrackerConfig())
    snap = _app(ctx).snapshot
    assert (snap["title"], snap["score_at_apply"]) == ("Copywriter II", 64)
    assert TYPED not in snap


# ------------------------------------------------------------------ P-099: marking a step done


def _applied(ctx: AppContext, job_id: int) -> int:
    with ctx.session_factory() as session, session.begin():
        return track_job(session, job_id, "applied", NOW, TrackerConfig()).id


def test_P099_marking_the_step_done_saves_the_typed_note_too(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    app_id = _applied(ctx, job_id)
    page = web.get(f"/tracker/{app_id}", headers=HTMX).text
    form = page.split('class="application-form"', 1)[1].split("</form>", 1)[0]
    assert "Save and mark “Follow up” done" in form
    assert form.index("Save changes") < form.index('name="done"')  # so Enter just saves
    assert f'action="/tracker/{app_id}/done"' not in page  # no button that leaves the note behind
    answer = _post(
        web, f"/tracker/{app_id}", _open_details(web, app_id) | {"notes": "Spoke to Dana", "done": "1"}
    )
    app = _app(ctx)
    assert (app.notes, app.next_action, app.next_action_due) == ("Spoke to Dana", None, None)
    assert "Spoke to Dana" in answer and 'name="done"' not in answer


def test_P099_a_new_step_typed_before_done_becomes_the_next_one(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    app_id = _applied(ctx, job_id)
    typed = {"next_action": "Send portfolio", "next_action_due": "2026-12-20", "done": "1"}
    _post(web, f"/tracker/{app_id}", _open_details(web, app_id) | typed)
    app = _app(ctx)
    assert (app.next_action, app.next_action_due) == ("Send portfolio", date(2026, 12, 20))


# ------------------------------------------------------------------ P-100: unsaving, dismissing

ADDED: list[dict[str, str]] = [
    {"notes": "Dana knows the team"},
    {"contact_name": "Dana"},
    {"next_action": "Ask Dana"},
    {"next_action_due": "2026-12-20"},
    {"tags": "dream job"},
    {"cover_letter": "1"},
    {"title": "Copywriter II"},
]


@pytest.mark.parametrize("state", ["seen", "dismissed"])
@pytest.mark.parametrize("added", ADDED, ids=lambda added: next(iter(added)))
def test_P100_unsaving_keeps_an_entry_with_anything_added(
    ctx: AppContext, web: TestClient, job_id: int, state: str, added: dict[str, str]
) -> None:
    app_id = _save_job(ctx, job_id)
    _post(web, f"/tracker/{app_id}", _open_details(web, app_id) | added)
    answer = _post(web, f"/jobs/{job_id}/state", {"state": state})
    assert [a.id for a in _apps(ctx)] == [app_id]
    assert "Still in your tracker" in answer and f'href="/tracker/{app_id}"' in answer
    assert "Still in your tracker" in web.get(f"/jobs/{job_id}").text
    with ctx.session_factory() as session:
        assert session.get_one(UserJobState, job_id).state == state  # the job itself did change
    _post(web, f"/jobs/{job_id}/state", {"state": "saved"})  # saving again picks the entry up
    assert [a.id for a in _apps(ctx)] == [app_id]


@pytest.mark.parametrize("state", ["seen", "dismissed"])
def test_P100_an_untouched_entry_still_goes(
    ctx: AppContext, web: TestClient, job_id: int, state: str
) -> None:
    app_id = _save_job(ctx, job_id)
    _post(web, f"/tracker/{app_id}", _open_details(web, app_id))  # opened and saved, nothing typed
    answer = _post(web, f"/jobs/{job_id}/state", {"state": state})
    assert _apps(ctx) == [] and _history(ctx) == []
    assert "Still in your tracker" not in answer


def test_P100_an_entry_moved_and_moved_back_keeps_its_history(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    app_id = _save_job(ctx, job_id)
    for status in ("withdrawn", "saved"):
        _post(web, f"/tracker/{app_id}/status", {"status": status})
    _post(web, f"/jobs/{job_id}/state", {"state": "seen"})
    assert _history(ctx) == [(None, "saved"), ("saved", "withdrawn"), ("withdrawn", "saved")]


@pytest.mark.parametrize("corrected", [True, False])
def test_P100_an_entry_from_before_this_fix_goes_only_if_it_matches_the_job(
    ctx: AppContext, job_id: int, corrected: bool
) -> None:
    app_id = _save_job(ctx, job_id)
    with ctx.session_factory() as session, session.begin():
        app = session.get_one(Application, app_id)
        old = {k: v for k, v in app.snapshot.items() if k != TYPED}
        app.snapshot = old | ({"company": "Acme (New York)"} if corrected else {})
    with ctx.session_factory() as session, session.begin():
        set_state(session, job_id, "seen", NOW)
    assert len(_apps(ctx)) == int(corrected)


def test_P100_triage_says_when_the_entry_stays(ctx: AppContext, web: TestClient, job_id: int) -> None:
    with ctx.session_factory() as session, session.begin():
        create_saved(session, "All", "posted_within=any", NOW)
        saved_id = session.scalars(select(SavedSearch.id)).one()
    web.post(f"/triage/{saved_id}/start", headers=HTMX)
    app_id = _save_job(ctx, job_id)
    _post(web, f"/tracker/{app_id}", _open_details(web, app_id) | {"notes": "Dana knows the team"})
    act = {"job_id": str(job_id), "action": "dismiss", "pos": "0"}
    answer = _post(web, f"/triage/{saved_id}/act", act)
    assert "It&#39;s still in your tracker" in answer
    assert [a.id for a in _apps(ctx)] == [app_id]


# ------------------------------------------------------------------ P-101: details open during a move


def test_P101_saving_open_details_leaves_the_moved_card_where_it_is(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    app_id = _applied(ctx, job_id)
    form = _open_details(web, app_id)
    _post(web, f"/tracker/{app_id}/status", {"status": "interviewing"})
    _post(web, f"/tracker/{app_id}", form | {"notes": "Call went well"})
    app = _app(ctx)
    assert (app.status, app.notes) == ("interviewing", "Call went well")
    assert _history(ctx) == [(None, "applied"), ("applied", "interviewing")]


def test_P101_what_a_move_or_done_set_on_the_board_survives_too(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    app_id = _save_job(ctx, job_id)
    form = _open_details(web, app_id)
    _post(web, f"/tracker/{app_id}/status", {"status": "applied"})
    _post(web, f"/tracker/{app_id}", form | {"notes": "Sent it"})
    app = _app(ctx)
    assert app.applied_at == NOW and app.next_action == "Follow up" and app.next_action_due is not None
    form = _open_details(web, app_id)
    _post(web, f"/tracker/{app_id}/done", {})  # "Done" in the strip above the board
    _post(web, f"/tracker/{app_id}", form | {"notes": "Sent it, and followed up"})
    app = _app(ctx)
    assert (app.next_action, app.next_action_due) == (None, None)
    assert app.notes == "Sent it, and followed up"


def test_P101_a_status_the_user_picks_still_counts(ctx: AppContext, web: TestClient, job_id: int) -> None:
    app_id = _applied(ctx, job_id)
    form = _open_details(web, app_id)
    _post(web, f"/tracker/{app_id}/status", {"status": "interviewing"})
    _post(web, f"/tracker/{app_id}", form | {"status": "offer"})
    assert _app(ctx).status == "offer"


def test_P101_an_error_in_the_form_doesnt_bring_the_old_status_back(
    ctx: AppContext, web: TestClient, job_id: int
) -> None:
    app_id = _applied(ctx, job_id)
    form = _open_details(web, app_id)
    _post(web, f"/tracker/{app_id}/status", {"status": "interviewing"})
    answer = _post(web, f"/tracker/{app_id}", form | {"contact_email": "nope", "notes": "Kept"})
    assert "That wasn't saved" in html.unescape(answer) and ">Kept</textarea>" in answer
    assert '<option value="interviewing" selected>' in answer
    assert 'name="was_status" value="interviewing"' in answer
    assert _app(ctx).status == "interviewing"
