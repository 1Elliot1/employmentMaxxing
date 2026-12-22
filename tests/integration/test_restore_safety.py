"""Restoring a backup never costs the current data (P-080), and the restored settings take effect
at once (P-081)."""

from __future__ import annotations

import sqlite3
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.util.exc import CommandError
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing import backups, data_admin
from employmentmaxxing.backups import DB_ENTRY, list_backups, put_back_database, staged_file, swap_database
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.config import Paths, database_url, load_settings
from employmentmaxxing.data_admin import CONFIRM_WORDS, create_backup, delete_all_data, restore_backup
from employmentmaxxing.db.migrate import alembic_config, downgrade_to
from employmentmaxxing.db.models import Company
from employmentmaxxing.errors import BackupError, ConfigError, MigrationError
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.web.app import create_app

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backups, "SWAP_WAIT_SECONDS", 0)


def _add_company(ctx: AppContext, name: str) -> None:
    with ctx.session_factory() as session, session.begin():
        session.add(Company(name=name, company_key=company_key(name), created_at=NOW))


def _companies(ctx: AppContext) -> set[str]:
    with ctx.session_factory() as session:
        return set(session.scalars(select(Company.name)))


def _files(folder: Path) -> set[str]:
    """What's in the data folder itself, without the files SQLite keeps next to an open database."""
    return {p.name for p in folder.iterdir() if p.is_file() and not p.name.endswith(("-wal", "-shm"))}


def _db_file(ctx: AppContext) -> Path:
    return ctx.paths.db_path


def _rewrite(backup: Path, change: Callable[[bytes], bytes]) -> None:
    """The same zip, sound as a zip, with its database changed."""
    with zipfile.ZipFile(backup) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    members[DB_ENTRY] = change(members[DB_ENTRY])
    with zipfile.ZipFile(backup, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)


def _damage_zip(backup: Path) -> None:
    content = bytearray(backup.read_bytes())
    middle = len(content) // 2
    content[middle : middle + 40] = bytes(40)
    backup.write_bytes(content)


def _damage_pages(backup: Path) -> None:
    def garble(content: bytes) -> bytes:
        return content[:4096] + b"\xff" * 8192 + content[12288:]

    _rewrite(backup, garble)


def _without_database(backup: Path) -> None:
    with zipfile.ZipFile(backup, "w") as archive:
        archive.writestr("about.json", "{}")


def _another_app(backup: Path) -> None:
    other = backup.with_name("other.db")
    con = sqlite3.connect(other)
    con.execute("CREATE TABLE recipes (name TEXT)")
    con.commit()
    con.close()
    content = other.read_bytes()
    other.unlink()
    _rewrite(backup, lambda _old: content)


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        (_damage_zip, "damaged"),
        (_damage_pages, "damaged"),
        (lambda path: _rewrite(path, lambda _old: b"not a database at all" * 500), "damaged"),
        (lambda path: path.write_bytes(b"not a zip"), "damaged"),
        (_without_database, "an EmploymentMaxxing backup"),
        (_another_app, "an EmploymentMaxxing backup"),
        (lambda path: _rewrite(path, lambda _old: b""), "an EmploymentMaxxing backup"),
    ],
    ids=["zip", "pages", "no-database", "no-zip", "database-missing", "another-app", "empty"],
)
def test_P080_a_backup_that_cant_be_used_changes_nothing(
    ctx: AppContext, web: TestClient, spoil: Callable[[Path], object], why: str
) -> None:
    ctx.paths.role_profiles_path.write_text("version: 1\nprofiles: []\n", encoding="utf-8")
    _add_company(ctx, "Acme")
    backup = create_backup(ctx)
    _add_company(ctx, "Globex")
    ctx.paths.role_profiles_path.write_text("version: 1\nprofiles: [] # today\n", encoding="utf-8")
    spoil(backup.path)
    before = _files(ctx.paths.data_dir)

    page = web.post(f"/settings/restore/{backup.name}", headers=HTMX)

    assert page.status_code == 200
    assert "That backup couldn&#39;t be restored" in page.text and why in page.text
    assert "Your data is as it was before" in page.text
    assert _companies(ctx) == {"Acme", "Globex"}
    assert "# today" in ctx.paths.role_profiles_path.read_text(encoding="utf-8")
    assert _files(ctx.paths.data_dir) == before  # nothing half-unpacked stays behind
    assert [b.name for b in list_backups(ctx.paths.backups_dir)] == [backup.name]
    assert web.get("/search").status_code == 200 and web.get("/settings").status_code == 200


def test_P080_a_restore_that_fails_at_the_last_step_puts_the_settings_back(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch, frozen_clock: FrozenClock
) -> None:
    scoring = ctx.paths.data_dir / "scoring.yaml"
    scoring.write_text("base: 41\n", encoding="utf-8")  # in the backup, not in today's state
    ctx.paths.config_path.write_text("daily_goal = 3\n", encoding="utf-8")
    _add_company(ctx, "Acme")
    backup = create_backup(ctx)
    scoring.unlink()
    ctx.paths.config_path.write_text("daily_goal = 9\n", encoding="utf-8")
    _add_company(ctx, "Globex")
    before = _files(ctx.paths.data_dir)
    frozen_clock.advance(timedelta(minutes=1))

    def full_disk(staged: Path, db_file: Path, release: object = None) -> None:
        assert scoring.exists()  # the settings files are already in place by now
        raise OSError("no space left on device")

    monkeypatch.setattr(data_admin, "swap_database", full_disk)
    with pytest.raises(BackupError, match="no space left"):
        restore_backup(ctx, backup.name)
    assert _companies(ctx) == {"Acme", "Globex"}
    assert ctx.paths.config_path.read_text(encoding="utf-8") == "daily_goal = 9\n"
    assert _files(ctx.paths.data_dir) == before
    monkeypatch.undo()
    restore_backup(ctx, backup.name)  # and the next try isn't blocked by the failed one
    assert _companies(ctx) == {"Acme"} and scoring.exists()


def test_P080_the_backup_made_before_a_restore_can_be_restored(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    _add_company(ctx, "Acme")
    first = create_backup(ctx)
    _add_company(ctx, "Globex")
    frozen_clock.advance(timedelta(minutes=1))
    safety = restore_backup(ctx, first.name)
    assert _companies(ctx) == {"Acme"}
    frozen_clock.advance(timedelta(minutes=1))
    restore_backup(ctx, safety.name)
    assert _companies(ctx) == {"Acme", "Globex"}


def test_P080_an_older_backup_is_upgraded_before_it_takes_over(ctx: AppContext, tmp_path: Path) -> None:
    _add_company(ctx, "Acme")
    backup = create_backup(ctx)
    old = tmp_path / "old.db"
    with zipfile.ZipFile(backup.path) as archive:
        old.write_bytes(archive.read(DB_ENTRY))
    downgrade_to(f"sqlite:///{old.as_posix()}", "-1")
    _rewrite(backup.path, lambda _new: old.read_bytes())
    _add_company(ctx, "Globex")
    restore_backup(ctx, backup.name)
    assert _companies(ctx) == {"Acme"}
    con = sqlite3.connect(_db_file(ctx))
    try:
        assert con.execute("PRAGMA quick_check").fetchone() == ("ok",)
    finally:
        con.close()


def _two_databases(tmp_path: Path) -> tuple[Path, Path]:
    for name in ("live", "staged"):
        con = sqlite3.connect(tmp_path / f"{name}.db")
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("CREATE TABLE t (name TEXT)")
        con.execute("INSERT INTO t VALUES (?)", (name,))
        con.commit()
        con.close()
    return tmp_path / "live.db", tmp_path / "staged.db"


def _name_in(db_file: Path) -> str:
    con = sqlite3.connect(db_file)
    try:
        return str(con.execute("SELECT name FROM t").fetchone()[0])
    finally:
        con.close()


@pytest.mark.parametrize(("busy", "swapped"), [(2, True), (99, False)])
def test_P080_a_database_in_use_is_waited_for_then_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, busy: int, swapped: bool
) -> None:
    """Windows refuses to replace a file another program has open; a page that was just loading is
    done a moment later, a second app window isn't."""
    live, staged = _two_databases(tmp_path)
    released: list[int] = []
    tries: list[int] = []
    replace = Path.replace

    def sometimes(self: Path, target: Path) -> Path:
        tries.append(1)
        if len(tries) <= busy:
            raise PermissionError("the process cannot access the file")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", sometimes)
    if swapped:
        swap_database(staged, live, lambda: released.append(1))
        assert len(released) == len(tries) + 1  # before each try, and once more after
    else:
        with pytest.raises(BackupError, match="in use"):
            swap_database(staged, live, lambda: released.append(1))
        assert len(tries) == backups.SWAP_TRIES
    assert _name_in(live) == ("staged" if swapped else "live")


def test_P080_two_restores_dont_run_at_once(ctx: AppContext) -> None:
    _add_company(ctx, "Acme")
    backup = create_backup(ctx)
    with data_admin._restoring, pytest.raises(BackupError, match="another restore"):
        restore_backup(ctx, backup.name)
    assert _companies(ctx) == {"Acme"}


def test_P080_a_failed_upgrade_that_cant_be_undone_says_where_the_data_is(
    data_dir: Path, frozen_clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = Paths(data_dir)
    paths.ensure()
    command.upgrade(alembic_config(database_url(paths)), "head")
    downgrade_to(database_url(paths), "-1")

    def fails(cfg: object, revision: str) -> None:
        raise CommandError("a migration broke halfway")

    def in_use(backup: Path, db_file: Path) -> None:
        raise BackupError("the database is in use")

    monkeypatch.setattr(command, "upgrade", fails)
    monkeypatch.setattr(backups, "put_back_database", in_use)
    with pytest.raises(MigrationError, match="couldn't be put back by itself") as failed:
        open_context(data_dir, clock=frozen_clock)
    assert str(list_backups(paths.backups_dir)[0].path) in str(failed.value)


def test_P080_putting_a_database_back_takes_it_as_it_was(ctx: AppContext) -> None:
    """After a failed upgrade the copy goes back even if the database had a flaw before that."""
    backup = create_backup(ctx)
    _damage_pages(backup.path)
    ctx.engine.dispose()
    put_back_database(backup.path, _db_file(ctx))
    with zipfile.ZipFile(backup.path) as archive:
        assert len(archive.read(DB_ENTRY)) == _db_file(ctx).stat().st_size


def test_P080_delete_all_data_also_removes_an_interrupted_restore(ctx: AppContext) -> None:
    left_over = staged_file(_db_file(ctx))
    left_over.write_bytes(b"half a database")
    delete_all_data(ctx, CONFIRM_WORDS)
    assert not left_over.exists()


def test_P081_restored_settings_take_effect_and_survive_the_next_save(
    ctx: AppContext, web: TestClient
) -> None:
    saved = {"timezone": "America/Chicago", "theme": "dark", "followup_days": "5", "daily_goal": "3"}
    assert "Saved." in web.post("/settings/preferences", data=saved, headers=HTMX).text
    backup = create_backup(ctx)
    changed = {"timezone": "local", "theme": "light", "followup_days": "9", "daily_goal": "8"}
    assert "Saved." in web.post("/settings/preferences", data=changed, headers=HTMX).text

    assert web.post(f"/settings/restore/{backup.name}", headers=HTMX).status_code == 204

    assert (ctx.settings.timezone, ctx.settings.theme) == ("America/Chicago", "dark")
    page = web.get("/settings").text
    assert 'data-theme="dark"' in page and '<option value="America/Chicago" selected>' in page
    assert "Saved." in web.post("/settings/preferences", data={"daily_goal": "4"}, headers=HTMX).text
    on_disk = load_settings(ctx.paths)
    assert (on_disk.timezone, on_disk.theme, on_disk.followup_days, on_disk.daily_goal) == (
        "America/Chicago",
        "dark",
        5,
        4,
    )


@pytest.mark.parametrize("config", ['theme = "vaporwave"\n', "theme = \n"])
def test_P081_settings_the_app_couldnt_start_with_are_refused(ctx: AppContext, config: str) -> None:
    _add_company(ctx, "Acme")
    ctx.paths.config_path.write_text(config, encoding="utf-8")
    backup = create_backup(ctx)
    ctx.paths.config_path.write_text("daily_goal = 9\n", encoding="utf-8")
    _add_company(ctx, "Globex")
    with pytest.raises(ConfigError):
        restore_backup(ctx, backup.name)
    assert _companies(ctx) == {"Acme", "Globex"}
    assert ctx.paths.config_path.read_text(encoding="utf-8") == "daily_goal = 9\n"
