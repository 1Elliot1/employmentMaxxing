"""Settings page data tools (FR-1103, FR-105): backups, restore, setup export/import, job export,
and "Delete all data" (AT-PRIV-02)."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.data_admin import (
    CONFIRM_WORDS,
    KEEP_BACKUPS,
    create_backup,
    delete_all_data,
    export_jobs_csv,
    export_setup,
    import_setup,
    list_backups,
    restore_backup,
)
from employmentmaxxing.db.models import Company, Job, SavedSearch
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.settings_store import company_blocklist, save_company_blocklist, save_secrets
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
CANARY = "canary-key-9f3e1b"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _jobs(ctx: AppContext) -> int:
    with ctx.session_factory() as session:
        return int(session.scalar(select(func.count()).select_from(Job)) or 0)


def test_backup_and_restore_round_trip(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """A backup holds the database and settings files but never .env; restoring brings them back
    and first backs up what was there."""
    save_secrets(ctx.paths, {"USAJOBS_API_KEY": CANARY})
    ctx.paths.role_profiles_path.write_text("version: 1\nprofiles: []\n", encoding="utf-8")
    with ctx.session_factory() as session:
        insert_job(session, source="lever", posted=NOW - timedelta(days=1), now=NOW, title="Kept Writer")
    first = create_backup(ctx)
    with zipfile.ZipFile(first.path) as archive:
        names = set(archive.namelist())
        assert {"employmentmaxxing.db", "role_profiles.yaml", "about.json"} <= names
        assert ".env" not in names
        assert all(CANARY.encode() not in archive.read(n) for n in names)
    with ctx.session_factory() as session:
        insert_job(session, source="lever", posted=NOW, now=NOW, title="Later Writer")
    ctx.paths.role_profiles_path.write_text("version: 1\nprofiles: [] # changed\n", encoding="utf-8")
    assert _jobs(ctx) == 2
    frozen_clock.advance(timedelta(minutes=1))
    safety = restore_backup(ctx, first.name)
    assert "before-restore" in safety.name
    assert _jobs(ctx) == 1
    assert "changed" not in ctx.paths.role_profiles_path.read_text(encoding="utf-8")
    assert ctx.paths.secrets_path.read_text(encoding="utf-8").count(CANARY) == 1  # .env untouched
    with pytest.raises(NotFound):
        restore_backup(ctx, "../employmentmaxxing.db")
    with pytest.raises(NotFound):
        restore_backup(ctx, "employmentmaxxing-nope.zip")


def test_only_the_newest_backups_are_kept(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    for _ in range(KEEP_BACKUPS + 3):
        create_backup(ctx)
        frozen_clock.advance(timedelta(minutes=1))
    backups = list_backups(ctx)
    assert len(backups) == KEEP_BACKUPS
    assert backups[0].name > backups[-1].name  # newest first


def test_AT_PRIV_02_delete_all_data_needs_the_typed_words(ctx: AppContext, web: TestClient) -> None:
    """AT-PRIV-02: "Delete all data" removes the database, logs, backups and .env, but only after
    the confirmation words are typed exactly; the app keeps working with an empty database."""
    save_secrets(ctx.paths, {"ADZUNA_APP_KEY": CANARY})
    ctx.paths.config_path.write_text('timezone = "UTC"\n', encoding="utf-8")
    with ctx.session_factory() as session:
        insert_job(session, source="lever", posted=NOW, now=NOW)
    create_backup(ctx)
    (ctx.paths.logs_dir / "employmentmaxxing.log").write_text("something\n", encoding="utf-8")
    wrong = web.post("/settings/delete-all", data={"confirm": "delete everything"}, headers=HTMX)
    assert "Nothing was deleted" in wrong.text
    assert _jobs(ctx) == 1 and ctx.paths.secrets_path.exists()
    done = web.post("/settings/delete-all", data={"confirm": CONFIRM_WORDS}, headers=HTMX)
    assert done.status_code == 204 and done.headers["HX-Redirect"] == "/setup"
    assert not ctx.paths.secrets_path.exists()
    assert list(ctx.paths.backups_dir.glob("*.zip")) == []
    assert not any(p.read_text(encoding="utf-8").strip() == "something" for p in ctx.paths.logs_dir.glob("*"))
    assert _jobs(ctx) == 0 and ctx.secrets == {}
    assert web.get("/search").status_code == 200  # still working, on a fresh database
    with pytest.raises(InvalidInput):
        delete_all_data(ctx, "yes")


def test_setup_export_and_import(ctx: AppContext, tmp_path: object) -> None:
    """FR-105: profiles, watched companies and saved searches travel; keys never do."""
    save_secrets(ctx.paths, {"ADZUNA_APP_KEY": CANARY})
    ctx.paths.role_profiles_path.write_text(
        "version: 1\nprofiles:\n  - id: mine\n    name: Mine\n    title_any: [writer]\n", encoding="utf-8"
    )
    watch(ctx, "greenhouse", "acme", "Acme")
    with ctx.session_factory() as session, session.begin():
        create_saved(session, "Writers", "q=writer&remote=remote", NOW, notify=True)
        save_company_blocklist(session, ["Globex"])
        data = export_setup(session, ctx)
    assert CANARY not in json.dumps(data)
    assert data["companies"][0]["ats_slug"] == "acme" and data["saved_searches"][0]["name"] == "Writers"
    from employmentmaxxing.runtime import open_context

    other = open_context(ctx.paths.data_dir.parent / "other", clock=FrozenClock(NOW))
    try:
        with other.session_factory() as session, session.begin():
            save_company_blocklist(session, ["Initech"])
            result = import_setup(session, other, data, replace_profiles=True)
        assert (result.companies_added, result.searches_added, result.profiles_replaced) == (1, 1, True)
        with other.session_factory() as session:
            company = session.scalars(select(Company)).one()
            assert company.watched and company.discovered_via == "import"
            assert company_blocklist(session) == ("Globex", "Initech")  # added to, not replaced
            saved = session.scalars(select(SavedSearch)).one()
            assert saved.notify and saved.filters == {"q": ["writer"], "remote": ["remote"]}
        assert "id: mine" in other.paths.role_profiles_path.read_text(encoding="utf-8")
        with other.session_factory() as session, session.begin():
            again = import_setup(session, other, data)
        assert (again.companies_added, again.searches_added) == (0, 0)
        with other.session_factory() as session, pytest.raises(InvalidInput):
            import_setup(session, other, {"format": "something else"})
    finally:
        other.close()


def test_settings_page_and_preferences(ctx: AppContext, web: TestClient) -> None:
    """FR-1103: the page shows the data folder, saves preferences and the app password (never
    shown again), and rejects bad values without changing anything."""
    page = web.get("/settings")
    assert page.status_code == 200 and str(ctx.paths.data_dir) in page.text
    assert 'aria-current="page">Settings' in page.text
    saved = web.post(
        "/settings/preferences",
        data={
            "timezone": "America/Chicago",
            "theme": "dark",
            "followup_days": "5",
            "ghost_after_days": "30",
            "digest_enabled": "on",
            "digest_time": "07:30",
            "smtp_host": "smtp.example.com",
            "smtp_username": "me@example.com",
            "smtp_from": "me@example.com",
            "smtp_password": "abcd efgh ijkl mnop",
        },
        headers=HTMX,
    )
    assert "Saved." in saved.text
    assert ctx.settings.timezone == "America/Chicago" and ctx.settings.followup_days == 5
    assert ctx.settings.digest_enabled and ctx.settings.digest_time == "07:30"
    assert ctx.secrets["SMTP_PASSWORD"] == "abcdefghijklmnop"
    assert "abcdefghijklmnop" not in saved.text and "Saved. Leave empty to keep it." in saved.text
    assert 'data-theme="dark"' in web.get("/settings").text
    bad = web.post("/settings/preferences", data={"followup_days": "0", "timezone": "local"}, headers=HTMX)
    assert "Nothing was saved" in bad.text and ctx.settings.followup_days == 5
    unknown_zone = web.post("/settings/preferences", data={"timezone": "Mars/Base"}, headers=HTMX)
    assert "unknown time zone" in unknown_zone.text
    removed = web.post(
        "/settings/preferences", data={"timezone": "local", "remove_smtp_password": "on"}, headers=HTMX
    )
    assert "Saved." in removed.text and "SMTP_PASSWORD" not in ctx.secrets


def test_backup_restore_and_exports_through_the_page(ctx: AppContext, web: TestClient) -> None:
    with ctx.session_factory() as session:
        insert_job(session, source="lever", posted=NOW, now=NOW, title="=cmd|' /C calc'!A0")
    made = web.post("/settings/backup", headers=HTMX)
    assert "Backup saved" in made.text and "Restore" in made.text
    name = list_backups(ctx)[0].name
    restored = web.post(f"/settings/restore/{name}", headers=HTMX)
    assert restored.status_code == 204 and restored.headers["HX-Redirect"] == "/settings?restored=1"
    assert "Backup restored" in web.get("/settings?restored=1").text
    missing = web.post("/settings/restore/employmentmaxxing-x.zip", headers=HTMX)
    assert "no longer exists" in missing.text
    jobs = web.get("/settings/jobs.csv")
    assert jobs.headers["content-type"].startswith("text/csv")
    assert "'=cmd" in jobs.content.decode("utf-8-sig")  # formula-safe
    with ctx.session_factory() as session:
        assert export_jobs_csv(session).startswith("id,title,company")
    setup = web.get("/settings/setup.json")
    assert setup.json()["format"] == "employmentmaxxing-setup"
    imported = web.post(
        "/settings/setup", files={"file": ("setup.json", setup.content, "application/json")}, headers=HTMX
    )
    assert "Setup imported" in imported.text
    junk = web.post(
        "/settings/setup", files={"file": ("x.json", b"not json", "application/json")}, headers=HTMX
    )
    assert "an EmploymentMaxxing setup export" in junk.text and "Setup imported" not in junk.text
    assert "Choose a setup file first" in web.post("/settings/setup", headers=HTMX).text
    assert io.BytesIO(setup.content).read(1) == b"{"


@pytest.mark.parametrize("theme", ["dark", "neon-noir", "synthwave", "light"])
def test_every_theme_can_be_chosen(ctx: AppContext, web: TestClient, theme: str) -> None:
    """Settings > Appearance offers four looks; the choice lands on the page's theme attribute and
    is the selected option afterwards. An unknown theme is refused."""
    saved = web.post("/settings/preferences", data={"theme": theme, "timezone": "local"}, headers=HTMX)
    assert "Saved." in saved.text and ctx.settings.theme == theme
    page = web.get("/settings").text
    assert f'data-theme="{theme}"' in page
    assert f'<option value="{theme}" selected>' in page
    assert page.count("<option value=") >= 4 and page.count(" selected>") >= 1


def test_unknown_theme_is_refused(ctx: AppContext, web: TestClient) -> None:
    bad = web.post("/settings/preferences", data={"theme": "vaporwave", "timezone": "local"}, headers=HTMX)
    assert "Nothing was saved" in bad.text and ctx.settings.theme != "vaporwave"
