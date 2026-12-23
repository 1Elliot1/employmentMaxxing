"""Patch round 8 on the pages (docs/PROBLEMS.md): forms that keep what was sent and save all or
nothing, messages that show up, links to the open listing, and changes that are visible."""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.config import load_settings
from employmentmaxxing.data_admin import CONFIRM_WORDS, create_backup
from employmentmaxxing.db.models import Company, Posting, SavedSearch
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved, search_url
from employmentmaxxing.settings_store import apply_to_context, save_settings
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, insert_job, make_http, public_resolver, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
SENT = {
    "profiles": ["copywriting-content"],
    "locations": "Remote (US)",
    "remote": "remote_or_hybrid",
    "sources": ["lever", "remotive"],
    "refresh_interval_hours": "24",
    "contact_email": "me@example.com",
}


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    router = Router().add(GH, fixture_response("greenhouse", "board_basic"))
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


def _config(ctx: AppContext) -> str | None:
    path = ctx.paths.config_path
    return path.read_text(encoding="utf-8") if path.exists() else None


# ---------------------------------------------------------------- Setup and Settings


def test_P109_setup_comes_back_as_it_was_sent(web: TestClient) -> None:
    """One wrong email used to tick every source again and reset the other choices."""
    sent = SENT | {"contact_email": "nope", "ADZUNA_APP_ID": "abc123", "remove_USAJOBS_API_KEY": "1"}
    page = web.post("/setup", data=sent, headers=HTMX).text
    ticked = set(re.findall(r'name="sources" value="([\w-]+)" checked', page))
    assert ticked == {"lever", "remotive"}
    assert re.findall(r'name="profiles" value="([\w-]+)" checked', page) == ["copywriting-content"]
    assert '<option value="remote_or_hybrid" selected>' in page
    assert re.findall(r'<option value="(\d+)" selected>', page) == ["24"]
    assert 'value="nope"' in page and ">Remote (US)</textarea>" in page
    assert "Paste your keys again too" in page and "abc123" not in page
    without_keys = web.post("/setup", data=SENT | {"contact_email": "nope"}, headers=HTMX).text
    assert "Paste your keys again" not in without_keys


def test_P109_a_key_to_remove_and_the_scraper_choice_stay_too(ctx: AppContext, web: TestClient) -> None:
    ctx.secrets["USAJOBS_API_KEY"] = "saved-key"
    sent = SENT | {"contact_email": "nope", "remove_USAJOBS_API_KEY": "1", "refresh_interval_hours": "999"}
    page = web.post("/setup", data=sent, headers=HTMX).text
    assert 'name="remove_USAJOBS_API_KEY" value="1" checked' in page
    assert re.findall(r'<option value="(\d+)" selected>', page) == ["6"]  # 999 isn't one of the choices


@pytest.mark.parametrize(
    "mistake",
    [{"ADZUNA_APP_KEY": "has spaces in it"}, {"contact_email": "nope"}, {"profiles": []}],
)
def test_P110_setup_saves_everything_or_nothing(
    ctx: AppContext, web: TestClient, mistake: dict[str, Any]
) -> None:
    before = _config(ctx)
    answer = web.post("/setup", data=SENT | mistake, headers=HTMX)
    assert answer.status_code == 200
    assert _config(ctx) == before
    assert not ctx.paths.role_profiles_path.exists() and not ctx.paths.secrets_path.exists()


def test_P110_settings_saves_nothing_when_a_password_is_refused(ctx: AppContext, web: TestClient) -> None:
    before = _config(ctx)
    sent = {"daily_goal": "9", "smtp_password": "caf\u00e9'quote"}
    page = web.post("/settings/preferences", data=sent, headers=HTMX).text
    assert "Nothing was saved" in page
    assert _config(ctx) == before and load_settings(ctx.paths).daily_goal != 9
    assert not ctx.paths.secrets_path.exists()


def test_P115_setup_keeps_an_interval_set_in_settings(ctx: AppContext, web: TestClient) -> None:
    apply_to_context(ctx, save_settings(ctx.paths, {"refresh_interval_hours": 48}))
    page = web.get("/setup").text
    assert re.findall(r'<option value="(\d+)"(?: selected)?>\d+ hours?</option>', page) == [
        *("3", "6", "12", "24", "48")
    ]
    assert '<option value="48" selected>48 hours</option>' in page
    apply_to_context(ctx, save_settings(ctx.paths, {"refresh_interval_hours": 1}))
    assert '<option value="1" selected>1 hour</option>' in web.get("/setup").text


def test_P089_delete_all_data_names_what_it_couldnt_delete(
    ctx: AppContext, web: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A backup another program has open stays: say so, instead of going on as if all was gone."""
    copies = tmp_path / "copies"
    copies.mkdir()
    apply_to_context(ctx, save_settings(ctx.paths, {"backup_copy_dir": str(copies)}))
    create_backup(ctx)
    page = html.unescape(web.get("/settings").text)
    (folder,) = copies.iterdir()
    assert "The backup copies in your copy folder stay." in page and str(folder) in page
    (backup,) = ctx.paths.backups_dir.glob("*.zip")
    kept = backup.read_bytes()
    from employmentmaxxing import data_admin

    rmtree = data_admin.shutil.rmtree

    def in_use(path: Any, ignore_errors: bool = False) -> None:
        rmtree(path, ignore_errors=ignore_errors)
        if Path(path) == ctx.paths.backups_dir:
            Path(path).mkdir(parents=True)
            backup.write_bytes(kept)

    monkeypatch.setattr(data_admin.shutil, "rmtree", in_use)
    answer = web.post("/settings/delete-all", data={"confirm": CONFIRM_WORDS}, headers=HTMX)
    said = html.unescape(answer.text)
    assert answer.status_code == 200 and "Your data was deleted, except for this" in said
    assert str(backup) in said and "delete it yourself" in said
    monkeypatch.undo()
    done = web.post("/settings/delete-all", data={"confirm": CONFIRM_WORDS}, headers=HTMX)
    assert (done.status_code, done.headers["HX-Redirect"]) == (204, "/setup")
    assert list(ctx.paths.backups_dir.glob("*.zip")) == []


def test_P168_a_setup_file_nested_absurdly_deep_is_refused(web: TestClient) -> None:
    files = {"file": ("setup.json", b"[" * 200_000, "application/json")}
    page = web.post("/settings/setup", files=files, headers=HTMX)
    assert page.status_code == 200 and "isn't an EmploymentMaxxing setup export" in html.unescape(page.text)


# ---------------------------------------------------------------- saved searches and profiles


def test_P103_the_pages_say_a_profile_is_missing(ctx: AppContext, web: TestClient) -> None:
    now = ctx.clock.now()
    ctx.paths.role_profiles_path.write_text(
        "profiles:\n  - id: writer\n    name: Writer\n    title_any: [writer]\n"
        "  - id: editor\n    name: Editor\n    title_any: [editor]\n",
        encoding="utf-8",
    )
    with ctx.session_factory() as session:
        insert_job(session, source="greenhouse", posted=now, now=now, title="Dentist")
        create_saved(session, "Mornings", "profile=writer", now)
        session.commit()
    profiles = html.unescape(web.get("/profiles").text)
    used = "These saved searches use it and will find nothing without it: Mornings."
    assert f'hx-confirm="Delete the profile "Writer"? {used}"' in profiles
    assert 'hx-confirm="Delete the profile "Editor"?"' in profiles
    assert "Its role profile can't be found" not in web.get("/saved").text
    assert web.post("/profiles/writer/delete", headers=HTMX).status_code == 204
    assert "Its role profile can't be found" in web.get("/saved").text
    opened = html.unescape(web.get("/search?profile=writer").text)
    assert "The role profile 'writer' can't be found, so nothing matches." in opened
    assert "Dentist" not in opened and "Dentist" in web.get("/search?profile=").text


def test_P118_page_two_of_a_saved_search_still_knows_what_is_new(ctx: AppContext, web: TestClient) -> None:
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        for n in range(30):
            insert_job(
                session, source="greenhouse", posted=now - timedelta(days=2), now=now, title=f"Writer {n}"
            )
        saved = create_saved(session, "Writers", "q=title:writer", now)
        session.commit()
        first = search_url(saved, new_since=now - timedelta(days=1))
    page = web.get(first).text
    link = re.search(r'<a href="([^"]+)"[^>]*>Next page</a>', page)
    assert link is not None
    second = html.unescape(link.group(1))
    assert "page=2" in second and "&saved=" in second and "&new_since=" in second
    page = web.get(second).text
    assert "Writers" in page and "badge--new" not in page  # all of them were found before the last visit
    plain = web.get("/search?q=title:writer").text
    assert "saved=" not in re.findall(r'<a href="([^"]+)"[^>]*>Next page</a>', plain)[0]


# ---------------------------------------------------------------- companies, people, listings


def test_P078_watching_a_company_whose_source_is_off_says_so(ctx: AppContext, web: TestClient) -> None:
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "greenhouse", False)
    added = web.post("/companies/add", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    assert web.app.state.refresh_manager.wait(30)  # type: ignore[attr-defined]
    page = web.get(added.headers["hx-redirect"]).text
    assert "Watching Acme. Greenhouse is turned off, so its jobs won't be fetched." in page
    assert "Getting its" not in page
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "greenhouse", True)
    assert "Greenhouse is turned off" not in web.get(added.headers["hx-redirect"]).text


def test_P078_adding_several_companies_says_so_too(ctx: AppContext, web: TestClient) -> None:
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "greenhouse", False)
    web.post("/companies/bulk", data={"links": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    assert web.app.state.bulk_manager.wait(30)  # type: ignore[attr-defined]
    done = web.get("/companies/bulk/status", headers=HTMX).text
    assert "Done: 1 now watched" in done
    assert "Greenhouse is turned off, so nothing is fetched from there: turn it on under" in done


@pytest.mark.parametrize(
    ("here", "header"),
    [
        ("/companies?tab=watched&renamed=1#rename-notice", "HX-Refresh"),
        ("/companies?tab=watched", "HX-Redirect"),
        ("/companies?tab=watched&renamed=2#rename-notice", "HX-Redirect"),
    ],
)
def test_P102_a_second_rename_is_shown(ctx: AppContext, web: TestClient, here: str, header: str) -> None:
    """Going to the address that's already open only scrolls, so the page is loaded again instead."""
    watch(ctx, "greenhouse", "acme", "Acme")
    with ctx.session_factory() as session:
        assert session.scalars(select(Company.id)).one() == 1
    answer = web.post(
        "/companies/1/rename", data={"name": "Acme Labs"}, headers=HTMX | {"HX-Current-URL": ORIGIN + here}
    )
    assert answer.status_code == 204 and header in answer.headers
    assert ("HX-Redirect" in answer.headers) != ("HX-Refresh" in answer.headers)


def test_P104_a_job_posted_again_opens_the_new_listing(ctx: AppContext, web: TestClient) -> None:
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        job = insert_job(session, source="greenhouse", posted=now, now=now, url="https://acme.example/old")
        old = session.scalars(select(Posting)).one()
        old.first_seen_at, old.closed_at = now - timedelta(days=40), now - timedelta(days=9)
        session.add(
            Posting(
                job_id=job.id,
                source="greenhouse",
                source_job_id="again",
                company_id=old.company_id,
                url="https://acme.example/new",
                title=job.title,
                content_hash="y",
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        create_saved(session, "All", "q=copywriter", now)
        session.commit()
        saved_id = session.scalars(select(SavedSearch.id)).one()
    page = web.get("/search?posted_within=any").text
    assert "https://acme.example/new" in page and "https://acme.example/old" not in page
    started = web.post(f"/triage/{saved_id}/start", headers=HTMX)
    triage = web.get(started.headers["HX-Redirect"]).text
    assert "https://acme.example/new" in triage and "https://acme.example/old" not in triage
