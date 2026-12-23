"""Data kept safe across new versions (D-109): a backup before an upgrade, the data put back if
the upgrade fails, daily backups, how many of each kind are kept, the copy folder, and every
migration keeping every row."""

from __future__ import annotations

import json
import logging
import sqlite3
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from employmentmaxxing.backups import (
    BEFORE_UPGRADE,
    DAILY,
    DB_ENTRY,
    KEEP,
    KEEP_BACKUPS,
    check_copy_dir,
    daily_due,
    list_backups,
    own_copy_folder,
    parse_name,
    prune,
    write_backup,
)
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.config import Paths, database_url, parse_settings, sqlite_file_from_url
from employmentmaxxing.data_admin import create_backup, daily_backup, restore_backup
from employmentmaxxing.db.migrate import alembic_config, head_revision
from employmentmaxxing.db.models import Company
from employmentmaxxing.errors import ConfigError, MigrationError
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.scheduler import Scheduler
from employmentmaxxing.web.app import create_app

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
SKIP_TABLES = ("alembic_version", "sqlite_sequence")
# Table names in the f-string SQL below come from sqlite_master, never from input.


# ------------------------------------------------------------------ helpers


def _revisions() -> list[str]:
    """Every migration, oldest first."""
    script = ScriptDirectory.from_config(alembic_config("sqlite://"))
    return [rev.revision for rev in reversed(list(script.walk_revisions()))]


def _previous() -> str:
    """The revision just before the newest one: "the version before this one"."""
    return _revisions()[-2]


def _tables(con: sqlite3.Connection) -> list[str]:
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "AND name NOT LIKE 'job_fts%'"
    )
    return [name for (name,) in rows if name not in SKIP_TABLES]


def _value(table: str, column: str, type_: str, n: int) -> Any:
    kind = type_.upper()
    if "INT" in kind:
        return n
    if "BOOL" in kind:
        return n % 2
    if any(word in kind for word in ("FLOAT", "REAL", "NUMERIC", "DECIMAL")):
        return n + 0.5
    if "DATE" in kind or "TIME" in kind:
        return f"2026-12-0{n} 15:00:00.000000"
    if "JSON" in kind:
        return json.dumps({"n": n})
    return f"{table}.{column}.{n}"


def _fill(con: sqlite3.Connection, table: str, rows: int = 2) -> None:
    """Rows with a value in every column (foreign keys point at row 1 or 2 of their table)."""
    columns = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    for n in range(1, rows + 1):
        names = [str(col[1]) for col in columns]
        values = [_value(table, str(col[1]), str(col[2]), n) for col in columns]
        marks = ", ".join("?" for _ in names)
        quoted = ", ".join(f'"{name}"' for name in names)
        con.execute(f'INSERT INTO "{table}" ({quoted}) VALUES ({marks})', values)  # noqa: S608


def _snapshot(con: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    con.row_factory = sqlite3.Row
    try:
        return {
            table: [dict(row) for row in con.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]  # noqa: S608
            for table in _tables(con)
        }
    finally:
        con.row_factory = None


def _older_database(data_dir: Path, companies: int = 2) -> Path:
    """A data folder whose database is at the previous version, with `companies` companies."""
    paths = Paths(data_dir)
    paths.ensure()
    url = database_url(paths)
    command.upgrade(alembic_config(url), _previous())
    db_file = sqlite_file_from_url(url)
    assert db_file is not None
    con = sqlite3.connect(db_file)
    try:
        _fill(con, "company", companies)
        con.commit()
    finally:
        con.close()
    return db_file


def _revision(db_file: Path) -> str:
    con = sqlite3.connect(db_file)
    try:
        return str(con.execute("SELECT version_num FROM alembic_version").fetchone()[0])
    finally:
        con.close()


def _count(db_file: Path, table: str) -> int:
    con = sqlite3.connect(db_file)
    try:
        return int(con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])  # noqa: S608
    finally:
        con.close()


# ------------------------------------------------------------------ every migration keeps every row


def test_D109_every_migration_keeps_every_row_and_value(tmp_path: Path) -> None:
    """Fill every table, then apply each migration in turn: no table, row or stored value may go
    missing or change. Tables a migration adds are filled too, so later migrations are checked on
    them. A new migration is covered without changing this test."""
    db_file = tmp_path / "old.db"
    url = f"sqlite:///{db_file.as_posix()}"
    revisions = _revisions()
    cfg = alembic_config(url)
    command.upgrade(cfg, revisions[0])
    before: dict[str, list[dict[str, Any]]] = {}
    for revision in revisions:
        if revision != revisions[0]:
            command.upgrade(cfg, revision)
        con = sqlite3.connect(db_file)
        try:
            after = _snapshot(con)
            for table, rows in before.items():
                assert table in after, f"{revision} dropped the table {table}"
                assert len(after[table]) == len(rows), f"{revision} lost rows in {table}"
                for old, new in zip(rows, after[table], strict=True):
                    kept = {key: new[key] for key in old if key in new}
                    assert kept == {key: old[key] for key in kept}, f"{revision} changed {table}"
                    assert kept, f"{revision} dropped every column of {table}"
            for table in _tables(con):
                if not after.get(table):
                    _fill(con, table)
            con.commit()
            before = _snapshot(con)
        finally:
            con.close()
    assert set(before) >= {"company", "job", "posting", "application"}
    assert _revision(db_file) == head_revision()


# ------------------------------------------------------------------ before an upgrade


def test_D109_an_older_database_is_backed_up_before_the_upgrade(
    data_dir: Path, frozen_clock: FrozenClock
) -> None:
    db_file = _older_database(data_dir)
    ctx = open_context(data_dir, clock=frozen_clock)
    try:
        backups = list_backups(ctx.paths.backups_dir)
        assert [b.kind for b in backups] == [BEFORE_UPGRADE]
        assert backups[0].kind_label == "Before an update"
        with zipfile.ZipFile(backups[0].path) as archive:
            about = json.loads(archive.read("about.json"))
            saved = ctx.paths.data_dir / "saved.db"
            saved.write_bytes(archive.read(DB_ENTRY))
        assert about["schema_from"] == _previous()
        assert about["schema_to"] == head_revision()
        assert about["kind"] == BEFORE_UPGRADE
        assert _revision(saved) == _previous()  # the copy is the data as the old version left it
        assert _count(saved, "company") == 2
        assert _revision(db_file) == head_revision()
        with ctx.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Company)) == 2
    finally:
        ctx.close()


def test_D109_new_and_current_databases_make_no_backup(data_dir: Path, frozen_clock: FrozenClock) -> None:
    for _ in range(2):  # a brand-new data folder, then the same folder again
        ctx = open_context(data_dir, clock=frozen_clock)
        ctx.close()
    assert list_backups(Paths(data_dir).backups_dir) == []


def test_D109_a_failed_upgrade_puts_the_data_back(
    data_dir: Path, frozen_clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = _older_database(data_dir)

    def half_done(cfg: Config, revision: str) -> None:
        con = sqlite3.connect(str(cfg.attributes["db_url"]).removeprefix("sqlite:///"))
        con.execute("DELETE FROM company")
        con.execute("CREATE TABLE half_done (x INTEGER)")
        con.commit()
        con.close()
        raise CommandError("a migration broke halfway")

    monkeypatch.setattr(command, "upgrade", half_done)
    with pytest.raises(MigrationError) as failed:
        open_context(data_dir, clock=frozen_clock)
    message = str(failed.value)
    assert "a migration broke halfway" in message
    assert "Your data is as it was before this update" in message
    assert "nothing was lost" in message
    assert _count(db_file, "company") == 2
    assert _revision(db_file) == _previous()
    con = sqlite3.connect(db_file)
    try:
        assert "half_done" not in _tables(con)
    finally:
        con.close()
    assert [b.kind for b in list_backups(Paths(data_dir).backups_dir)] == [BEFORE_UPGRADE]
    monkeypatch.undo()
    ctx = open_context(data_dir, clock=frozen_clock)  # the next version (or a retry) upgrades it
    try:
        assert _revision(db_file) == head_revision()
        assert _count(db_file, "company") == 2
    finally:
        ctx.close()


def test_D109_a_newer_database_is_refused_and_left_alone(data_dir: Path, frozen_clock: FrozenClock) -> None:
    ctx = open_context(data_dir, clock=frozen_clock)
    db_file = sqlite_file_from_url(ctx.db_url)
    ctx.close()
    assert db_file is not None
    con = sqlite3.connect(db_file)
    con.execute("UPDATE alembic_version SET version_num = '9999_from_the_future'")
    con.commit()
    con.close()
    with pytest.raises(MigrationError, match="newer than this version"):
        open_context(data_dir, clock=frozen_clock)
    assert _revision(db_file) == "9999_from_the_future"
    assert list_backups(Paths(data_dir).backups_dir) == []


def test_D109_a_restore_whose_upgrade_fails_changes_nothing(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    with ctx.session_factory() as session, session.begin():
        session.add(Company(name="Acme", company_key=company_key("Acme"), created_at=NOW))
    scoring = ctx.paths.data_dir / "scoring.yaml"
    scoring.write_text("weights: {}\n", encoding="utf-8")  # in the backup, not in today's state
    older = create_backup(ctx)
    scoring.unlink()
    with ctx.session_factory() as session, session.begin():
        session.add(Company(name="Globex", company_key=company_key("Globex"), created_at=NOW))

    def fails(url: str) -> list[str]:
        raise MigrationError("database upgrade failed: boom")

    monkeypatch.setattr("employmentmaxxing.recovery.upgrade_to_head", fails)
    with pytest.raises(MigrationError, match="boom"):
        restore_backup(ctx, older.name)
    with ctx.session_factory() as session:
        names = set(session.scalars(select(Company.name)))
    assert names == {"Acme", "Globex"}
    assert not scoring.exists()  # the backup's settings file didn't stay behind either


def test_D109_the_settings_page_reports_a_restore_that_failed(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = create_backup(ctx)
    monkeypatch.setattr(
        "employmentmaxxing.recovery.upgrade_to_head",
        lambda url: (_ for _ in ()).throw(MigrationError("database upgrade failed: boom")),
    )
    with TestClient(create_app(ctx), base_url=ORIGIN) as web:
        page = web.post(f"/settings/restore/{older.name}", headers=HTMX)
    assert page.status_code == 200
    assert "That backup couldn&#39;t be restored" in page.text
    assert "Your data is as it was before" in page.text


# ------------------------------------------------------------------ daily backups


def test_D109_one_daily_backup_per_day_in_the_users_time_zone(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    ctx.settings = replace(ctx.settings, timezone="America/New_York")  # 15:00 UTC is 10:00 there
    first = daily_backup(ctx)
    assert first is not None and first.kind == DAILY and first.kind_label == "Daily"
    assert daily_backup(ctx) is None
    frozen_clock.advance(timedelta(hours=13))  # 23:00 the same day in New York
    assert daily_backup(ctx) is None
    frozen_clock.advance(timedelta(hours=2))  # 01:00 the next day
    second = daily_backup(ctx)
    assert second is not None and second.name != first.name
    create_backup(ctx)  # one made by hand doesn't count as the day's
    frozen_clock.advance(timedelta(days=1))
    assert daily_backup(ctx) is not None


def test_D109_scheduler_backs_up_before_refreshing_and_a_failure_doesnt_stop_it(
    ctx: AppContext, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []

    class Runner:
        def start(self) -> bool:
            calls.append("refresh")
            return True

        def is_running(self) -> bool:
            return False

        def failed_at(self) -> None:
            return None

    def backup() -> Any:
        calls.append("backup")
        return daily_backup(ctx)

    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")  # Setup is done (P-171)
    made = Scheduler(ctx, Runner(), backup=backup).tick()
    assert calls == ["backup", "refresh"]
    assert made.refresh == "started"
    assert made.backup is not None and parse_name(made.backup) is not None

    def full_disk() -> Any:
        raise OSError("no space left on device")

    with caplog.at_level(logging.ERROR):
        failed = Scheduler(ctx, Runner(), backup=full_disk).tick()
    assert failed.backup == "failed"
    assert failed.refresh == "started"
    assert "daily backup failed" in caplog.text
    assert Scheduler(ctx, Runner()).tick().backup is None  # no backup job: nothing to report


def test_D109_each_kind_keeps_its_own_newest(tmp_path: Path) -> None:
    paths = Paths(tmp_path / "data")
    paths.ensure()
    db_file = tmp_path / "data" / "employmentmaxxing.db"
    sqlite3.connect(db_file).close()
    made = NOW
    for kind, count in ((DAILY, 9), (BEFORE_UPGRADE, 6), ("", 12), ("before-restore", 11)):
        for _ in range(count):
            write_backup(paths, db_file, made, kind)
            made += timedelta(minutes=1)
    other = paths.backups_dir / "employmentmaxxing-notes.zip"  # not one of ours: never deleted
    other.write_bytes(b"x")
    prune(paths.backups_dir)
    kinds = [b.kind for b in list_backups(paths.backups_dir)]
    assert kinds.count(DAILY) == KEEP[DAILY] == 7
    assert kinds.count(BEFORE_UPGRADE) == KEEP[BEFORE_UPGRADE] == 5
    assert kinds.count("") == KEEP_BACKUPS == 10
    assert kinds.count("before-restore") == KEEP_BACKUPS
    assert other.exists()
    newest_daily = next(b for b in list_backups(paths.backups_dir) if b.kind == DAILY)
    assert newest_daily.created == NOW + timedelta(minutes=8)  # the newest ones stay


def test_D109_a_backup_that_fails_halfway_leaves_nothing_that_looks_like_one(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(self: zipfile.ZipFile, *args: object, **kwargs: object) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(zipfile.ZipFile, "writestr", full_disk)
    with pytest.raises(OSError, match="no space"):
        create_backup(ctx)
    assert list(ctx.paths.backups_dir.iterdir()) == []  # no half-written zip, partial or snapshot
    monkeypatch.undo()
    assert daily_backup(ctx) is not None  # the day's backup is still due, and works


def test_D109_backup_names_and_daily_due() -> None:
    assert parse_name("employmentmaxxing-20261209-150000.zip") == (NOW, "")
    assert parse_name("employmentmaxxing-20261209-150000-daily-2.zip") == (NOW, DAILY)
    assert parse_name("employmentmaxxing-20261209-150000-before-upgrade.zip") == (NOW, BEFORE_UPGRADE)
    for wrong in ("employmentmaxxing-notes.zip", "employmentmaxxing-20261399-150000.zip", "other.zip"):
        assert parse_name(wrong) is None
    assert daily_due(Path("no-such-folder"), NOW, UTC)


# ------------------------------------------------------------------ the copy folder


@pytest.fixture
def copy_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "OneDrive" / "EmploymentMaxxing backups"
    folder.mkdir(parents=True)
    return folder


def test_D109_backups_are_copied_to_the_copy_folder(
    ctx: AppContext, copy_dir: Path, frozen_clock: FrozenClock, caplog: pytest.LogCaptureFixture
) -> None:
    ctx.settings = replace(ctx.settings, backup_copy_dir=str(copy_dir))
    info = create_backup(ctx)
    assert info.copied is True
    own = own_copy_folder(ctx.paths, str(copy_dir))
    assert (own / info.name).read_bytes() == info.path.read_bytes()
    assert not list(own.glob(".*"))  # no partial file left behind
    for _ in range(KEEP[DAILY] + 2):
        frozen_clock.advance(timedelta(days=1))
        assert daily_backup(ctx) is not None
    assert [b.kind for b in list_backups(own)].count(DAILY) == KEEP[DAILY]  # pruned there too
    ctx.settings = replace(ctx.settings, backup_copy_dir=str(copy_dir.parent / "unplugged"))
    with caplog.at_level(logging.WARNING):
        lost = create_backup(ctx)
    assert lost.copied is False
    assert lost.path.exists()  # still saved in the data folder
    assert "backup not copied" in caplog.text


def test_D109_check_copy_dir(ctx: AppContext, copy_dir: Path) -> None:
    assert check_copy_dir("  ", ctx.paths) is None
    assert check_copy_dir(f'"{copy_dir}"', ctx.paths) == str(copy_dir.resolve())
    with pytest.raises(ConfigError, match="full path"):
        check_copy_dir("Backups", ctx.paths)
    with pytest.raises(ConfigError, match="no folder at"):
        check_copy_dir(str(copy_dir / "missing"), ctx.paths)
    with pytest.raises(ConfigError, match="outside the data folder"):
        check_copy_dir(str(ctx.paths.backups_dir), ctx.paths)
    with pytest.raises(ConfigError, match="outside the data folder"):
        check_copy_dir(str(ctx.paths.data_dir), ctx.paths)
    assert parse_settings({"backup_copy_dir": ""}).backup_copy_dir is None
    with pytest.raises(ConfigError, match="backup_copy_dir"):
        parse_settings({"backup_copy_dir": 3})


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def test_D109_settings_page_sets_the_copy_folder_and_shows_why_each_backup_was_made(
    ctx: AppContext, web: TestClient, copy_dir: Path
) -> None:
    create_backup(ctx)
    daily_backup(ctx)
    page = web.get("/settings")
    assert "<td>Made by you</td>" in page.text
    assert "<td>Daily</td>" in page.text
    assert "keeps the newest 7 daily backups, 5 from before updates and 10 of the others" in page.text

    bad = web.post("/settings/backup-copy", data={"backup_copy_dir": "Backups"}, headers=HTMX)
    assert "Nothing was saved: the copy folder must be a full path" in bad.text
    assert ctx.settings.backup_copy_dir is None

    saved = web.post("/settings/backup-copy", data={"backup_copy_dir": str(copy_dir)}, headers=HTMX)
    assert "Every backup will also be copied to" in saved.text
    assert "Your newest backup was copied there now." in saved.text
    assert ctx.settings.backup_copy_dir == str(copy_dir.resolve())
    assert 'backup_copy_dir = "' in ctx.paths.config_path.read_text(encoding="utf-8")
    assert len(list_backups(own_copy_folder(ctx.paths, str(copy_dir)))) == 1
    assert "Newest copy in" in saved.text

    made = web.post("/settings/backup", headers=HTMX)
    assert "A copy is in your copy folder too." in made.text

    copy_dir.rename(copy_dir.with_name("unplugged"))
    offline = web.get("/settings")
    assert "can't be reached right now" in offline.text
    made = web.post("/settings/backup", headers=HTMX)
    assert "couldn&#39;t be copied to your copy folder" in made.text

    cleared = web.post("/settings/backup-copy", data={"backup_copy_dir": ""}, headers=HTMX)
    assert "Backups are now kept in the data folder only." in cleared.text
    assert ctx.settings.backup_copy_dir is None
    assert "Newest copy in" not in cleared.text
