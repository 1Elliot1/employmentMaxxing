"""Updates that are cut off, damaged databases, and backups that keep the good ones (P-082 to P-085,
P-087, P-088, P-093, P-094)."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing import backups, cli, cli_restore, recovery
from employmentmaxxing.backups import (
    BEFORE_UPGRADE,
    DAILY,
    KEEP,
    copy_newest,
    list_backups,
    own_copy_folder,
    prune,
    write_backup,
)
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.config import ENV_DATA_DIR, Paths, database_url
from employmentmaxxing.data_admin import (
    CONFIRM_WORDS,
    create_backup,
    daily_backup,
    delete_all_data,
    restore_backup,
)
from employmentmaxxing.db import files
from employmentmaxxing.db.files import find_damage, staged_file
from employmentmaxxing.db.migrate import alembic_config, downgrade_to, head_revision
from employmentmaxxing.db.models import Company
from employmentmaxxing.errors import BackupError, DatabaseDamaged, MigrationError
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.scheduler import RETRY_AFTER_FAILURE, Scheduler
from employmentmaxxing.web.app import create_app

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
runner = CliRunner()


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "SWAP_WAIT_SECONDS", 0)
    monkeypatch.setattr(files, "CLAIM_WAIT_SECONDS", 0.1)


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _add(ctx: AppContext, *names: str) -> None:
    with ctx.session_factory() as session, session.begin():
        for name in names:
            session.add(Company(name=name, company_key=company_key(name), created_at=NOW))


def _names(db_file: Path) -> set[str]:
    con = sqlite3.connect(db_file)
    try:
        return {name for (name,) in con.execute("SELECT name FROM company")}
    finally:
        con.close()


def _revision(db_file: Path) -> str:
    con = sqlite3.connect(db_file)
    try:
        return str(con.execute("SELECT version_num FROM alembic_version").fetchone()[0])
    finally:
        con.close()


def _older(data_dir: Path, clock: FrozenClock, *names: str) -> Path:
    """A data folder left by the version before this one, holding `names`."""
    ctx = open_context(data_dir, clock=clock)
    _add(ctx, *names)
    ctx.close()
    downgrade_to(ctx.db_url, "-1")
    return ctx.paths.db_path


def _garble(db_file: Path) -> None:
    """Two pages in the middle overwritten: much of the app still works, some of the data is gone."""
    raw = db_file.read_bytes()
    middle = len(raw) // 4096 // 2 * 4096
    db_file.write_bytes(raw[:middle] + b"\xff" * 8192 + raw[middle + 8192 :])


def _ruin(db_file: Path) -> None:
    db_file.write_bytes(b"not a database at all" * 500)


def _cut(db_file: Path) -> None:
    raw = db_file.read_bytes()
    db_file.write_bytes(raw[: len(raw) // 2])


# ------------------------------------------------------------------ P-082: an update that is cut off


STOP_HALFWAY = """
import os, sqlite3, sys
from alembic import command
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.runtime import open_context
from datetime import UTC, datetime

def upgrade(cfg, revision):
    con = sqlite3.connect(cfg.attributes["db_url"].removeprefix("sqlite:///"))
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("CREATE TABLE half_done (x INTEGER)")
    con.execute("DELETE FROM company")
    con.commit()
    os._exit(9)  # the window is closed, or the power fails: no cleanup of any kind

command.upgrade = upgrade
open_context(clock=FrozenClock(datetime(2026, 12, 9, 15, 0, tzinfo=UTC)))
"""


def test_P082_an_update_cut_off_halfway_changes_nothing_and_the_next_start_finishes_it(
    data_dir: Path, frozen_clock: FrozenClock
) -> None:
    db_file = _older(data_dir, frozen_clock, "Acme", "Globex")
    before = _revision(db_file)
    env = {**os.environ, ENV_DATA_DIR: str(data_dir)}
    done = subprocess.run([sys.executable, "-c", STOP_HALFWAY], env=env, capture_output=True, text=True)
    assert done.returncode == 9, done.stderr
    assert _names(db_file) == {"Acme", "Globex"} and _revision(db_file) == before
    assert staged_file(db_file).exists()  # what the cut-off update was working on

    open_context(data_dir, clock=frozen_clock).close()
    assert _names(db_file) == {"Acme", "Globex"} and _revision(db_file) == head_revision()
    assert not list(data_dir.glob(".employmentmaxxing.db.*"))
    con = sqlite3.connect(db_file)
    assert con.execute("SELECT 1 FROM sqlite_master WHERE name = 'half_done'").fetchone() is None
    con.close()


@pytest.mark.parametrize("error", [KeyError("x"), ValueError("bad value"), OSError("no space left")])
def test_P082_any_error_in_a_migration_leaves_the_data_as_it_was(
    data_dir: Path, frozen_clock: FrozenClock, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    db_file = _older(data_dir, frozen_clock, "Acme")

    def fails(cfg: object, revision: str) -> None:
        raise error

    monkeypatch.setattr(command, "upgrade", fails)
    with pytest.raises(MigrationError, match="nothing was lost") as failed:
        open_context(data_dir, clock=frozen_clock)
    assert "employmentmaxxing restore" in str(failed.value)
    assert _names(db_file) == {"Acme"} and _revision(db_file) != head_revision()
    assert not staged_file(db_file).exists()


def test_P082_a_very_first_start_cut_off_halfway_starts_over(
    data_dir: Path, frozen_clock: FrozenClock
) -> None:
    """Tables without a single row of the user's: there's nothing to keep, so it's made again."""
    paths = Paths(data_dir)
    paths.ensure()
    command.upgrade(alembic_config(database_url(paths)), "head")
    con = sqlite3.connect(paths.db_path)
    con.execute("DELETE FROM alembic_version")
    con.execute("DROP TABLE company")
    con.commit()
    con.close()
    shutil.copyfile(paths.db_path, staged_file(paths.db_path))  # and another, cut off since then
    ctx = open_context(data_dir, clock=frozen_clock)
    _add(ctx, "Acme")
    ctx.close()
    assert _names(paths.db_path) == {"Acme"}
    assert list_backups(paths.backups_dir) == []


def test_P082_a_database_open_elsewhere_is_not_updated_under_its_feet(
    data_dir: Path, frozen_clock: FrozenClock
) -> None:
    """The old version is still running: what it saves after the copy was made would be lost."""
    db_file = _older(data_dir, frozen_clock, "Acme")
    other = sqlite3.connect(db_file)
    try:
        other.execute("PRAGMA journal_mode = WAL")
        other.execute("SELECT * FROM company").fetchall()
        with pytest.raises(MigrationError, match="close other EmploymentMaxxing windows"):
            open_context(data_dir, clock=frozen_clock)
    finally:
        other.close()
    assert list_backups(Paths(data_dir).backups_dir) == []  # refused before anything was done
    assert _revision(db_file) != head_revision()
    open_context(data_dir, clock=frozen_clock).close()
    assert _revision(db_file) == head_revision()


# ------------------------------------------------------------------ P-083: a damaged database


@pytest.fixture
def damaged(data_dir: Path, frozen_clock: FrozenClock) -> Path:
    """A good backup with Acme, then Globex was added, then the database broke."""
    ctx = open_context(data_dir, clock=frozen_clock)
    create_backup(ctx, "daily")  # an older one, still empty
    frozen_clock.advance(timedelta(minutes=1))
    _add(ctx, "Acme")
    create_backup(ctx)
    _add(ctx, "Globex")
    ctx.close()
    ctx.paths.config_path.write_text("daily_goal = 9\n", encoding="utf-8")
    _ruin(ctx.paths.db_path)
    return ctx.paths.db_path


@pytest.mark.parametrize("spoil", [_ruin, _cut], ids=["not-a-database", "cut-off"])
def test_P083_a_damaged_database_is_named_as_such(
    damaged: Path, data_dir: Path, frozen_clock: FrozenClock, spoil: Callable[[Path], None]
) -> None:
    spoil(damaged)
    content = damaged.read_bytes()
    with pytest.raises(DatabaseDamaged, match="employmentmaxxing restore"):
        open_context(data_dir, clock=frozen_clock)
    assert damaged.read_bytes() == content
    assert "damaged" in runner.invoke(cli.app, ["doctor", "--offline"]).output
    shown = runner.invoke(cli.app, ["backup"])
    assert shown.exit_code == 1 and "the database is damaged" in shown.output


def test_P083_restore_puts_the_newest_good_backup_back_and_keeps_the_damaged_files(
    damaged: Path, data_dir: Path
) -> None:
    folder = Paths(data_dir).backups_dir
    good = list_backups(folder)[0]
    newer = folder / "employmentmaxxing-20261209-160000-daily.zip"
    newer.write_bytes(good.path.read_bytes()[:-400])  # cut off: not a usable backup
    broken = damaged.read_bytes()

    listed = runner.invoke(cli.app, ["restore", "--list"])
    assert listed.exit_code == 0 and good.name in listed.output and newer.name in listed.output

    asked = runner.invoke(cli.app, ["restore"], input="n\n")
    assert asked.exit_code == 1 and "made by you" in asked.output
    assert damaged.read_bytes() == broken

    done = runner.invoke(cli.app, ["restore", "--yes"])
    assert done.exit_code == 0, done.output
    assert _names(damaged) == {"Acme"} and find_damage(damaged) is None
    (kept,) = data_dir.glob("damaged-*")
    assert (kept / damaged.name).read_bytes() == broken
    assert (kept / "config.toml").read_text(encoding="utf-8") == "daily_goal = 9\n"
    assert str(kept) in done.output.replace("\n", "")

    unknown = runner.invoke(cli.app, ["restore", "employmentmaxxing-20200101-000000.zip"])
    assert unknown.exit_code == 1 and "no backup named" in unknown.output


def test_P083_restore_by_name_keeps_a_sound_database_as_a_backup(
    data_dir: Path, frozen_clock: FrozenClock
) -> None:
    ctx = open_context(data_dir, clock=frozen_clock)
    _add(ctx, "Acme")
    first = create_backup(ctx)
    _add(ctx, "Globex")
    ctx.close()
    ctx.paths.config_path.write_text("theme = \n", encoding="utf-8")  # broken settings don't stop it
    done = runner.invoke(cli.app, ["restore", first.name, "--yes"])
    assert done.exit_code == 0, done.output
    assert _names(ctx.paths.db_path) == {"Acme"}
    assert [b.kind for b in list_backups(ctx.paths.backups_dir)].count("before-restore") == 1
    assert not list(data_dir.glob("damaged-*"))


def test_P083_restore_waits_for_the_app_to_be_closed(ctx: AppContext) -> None:
    _add(ctx, "Acme")
    backup = create_backup(ctx)
    _add(ctx, "Globex")
    with ctx.session_factory() as session:
        session.scalars(select(Company.name)).all()  # the app is running
        refused = runner.invoke(cli.app, ["restore", backup.name, "--yes"])
    assert refused.exit_code == 1 and "close other EmploymentMaxxing windows" in refused.output
    assert [b.name for b in list_backups(ctx.paths.backups_dir)] == [backup.name]  # before anything was done
    ctx.engine.dispose()
    assert _names(ctx.paths.db_path) == {"Acme", "Globex"}


class _Server:
    """Stands in for uvicorn: `serve` gets as far as running it."""

    ran = 0

    def __init__(self, config: object) -> None:
        self.started = True

    def run(self) -> None:
        _Server.ran += 1


@pytest.mark.parametrize(
    ("somebody", "answer", "starts"),
    [(True, "y\n", True), (True, "\n", False), (False, "", False)],
    ids=["yes", "just-enter", "nobody-there"],
)
def test_P083_the_launcher_offers_the_newest_good_backup(
    damaged: Path, monkeypatch: pytest.MonkeyPatch, somebody: bool, answer: str, starts: bool
) -> None:
    monkeypatch.setattr(cli, "_something_listening", lambda url, port: False)
    monkeypatch.setattr(cli.uvicorn, "Server", _Server)
    monkeypatch.setattr(cli_restore, "can_ask", lambda: somebody)
    monkeypatch.setattr(_Server, "ran", 0)
    shown = runner.invoke(cli.app, ["serve", "--no-scheduler"], input=answer)
    assert "Could not start: the database is damaged" in shown.output
    assert "The newest good backup is from Dec 9, 2026" in shown.output
    assert ("Put this backup back now?" in shown.output) is somebody
    assert (_Server.ran, shown.exit_code) == ((1, 0) if starts else (0, 1))
    if starts:
        assert _names(damaged) == {"Acme"}


def test_P083_without_a_usable_backup_the_launcher_says_so(
    damaged: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_something_listening", lambda url, port: False)
    for backup in list_backups(Paths(data_dir).backups_dir):
        backup.path.write_bytes(b"not a zip")
    shown = runner.invoke(cli.app, ["serve"])
    assert shown.exit_code == 1 and "no backup that can be put back" in shown.output
    assert "no backup that can be put back" in runner.invoke(cli.app, ["restore"]).output


def test_P083_a_backup_in_the_copy_folder_counts_too(
    data_dir: Path, tmp_path: Path, frozen_clock: FrozenClock
) -> None:
    shared = tmp_path / "OneDrive"
    shared.mkdir()
    ctx = open_context(data_dir, clock=frozen_clock)
    ctx.settings = replace(ctx.settings, backup_copy_dir=str(shared))
    _add(ctx, "Acme")
    made = create_backup(ctx)
    ctx.close()
    made.path.unlink()
    found = recovery.newest_good_backup(ctx.paths, ctx.paths.db_path, str(shared))
    assert found is not None and found.path.parent == own_copy_folder(ctx.paths, str(shared))
    shutil.rmtree(ctx.paths.backups_dir)
    assert recovery.newest_good_backup(ctx.paths, ctx.paths.db_path, str(shared)) is None


# ------------------------------------------------------------------ P-084: backups of a damaged database


def test_P084_a_damaged_database_never_pushes_out_good_backups(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    _add(ctx, *(f"Company {n}" for n in range(300)))
    for _ in range(KEEP[DAILY]):
        frozen_clock.advance(timedelta(days=1))
        daily_backup(ctx)
    good = [b.name for b in list_backups(ctx.paths.backups_dir)]
    ctx.engine.dispose()
    _garble(ctx.paths.db_path)
    for _ in range(3):
        frozen_clock.advance(timedelta(days=1))
        with pytest.raises(DatabaseDamaged):
            daily_backup(ctx)
    page = web.post("/settings/backup", headers=HTMX).text
    assert "No backup was made: the database is damaged" in page
    assert [b.name for b in list_backups(ctx.paths.backups_dir)] == good
    assert not list(ctx.paths.backups_dir.glob(".snapshot*"))

    answer = web.post(f"/settings/restore/{good[0]}", headers=HTMX)  # and one goes back in the app
    assert answer.headers["HX-Redirect"] == "/settings?restored=damaged"
    assert "couldn't be backed up" in web.get("/settings?restored=damaged").text
    assert "backed up first" in web.get("/settings?restored=1").text
    ctx.engine.dispose()
    assert find_damage(ctx.paths.db_path) is None
    assert len(recovery.damaged_folders(ctx.paths.data_dir)) == 1
    delete_all_data(ctx, CONFIRM_WORDS)
    assert recovery.damaged_folders(ctx.paths.data_dir) == []


@pytest.mark.parametrize("spoil", [_ruin, _cut, _garble])
def test_P084_no_backup_is_made_of_a_damaged_database(ctx: AppContext, spoil: Callable[[Path], None]) -> None:
    _add(ctx, *(f"Company {n}" for n in range(300)))
    ctx.engine.dispose()
    spoil(ctx.paths.db_path)
    with pytest.raises(DatabaseDamaged):
        create_backup(ctx)
    assert list(ctx.paths.backups_dir.iterdir()) == []


def test_P084_an_older_damaged_database_isnt_updated(data_dir: Path, frozen_clock: FrozenClock) -> None:
    db_file = _older(data_dir, frozen_clock, *(f"Company {n}" for n in range(300)))
    con = sqlite3.connect(db_file)
    page = con.execute("SELECT rootpage FROM sqlite_master WHERE name = 'job'").fetchone()[0]
    con.close()
    raw = bytearray(db_file.read_bytes())
    raw[(page - 1) * 4096 : page * 4096] = b"\xff" * 4096
    db_file.write_bytes(raw)
    with pytest.raises(DatabaseDamaged, match="employmentmaxxing restore"):
        open_context(data_dir, clock=frozen_clock)
    assert db_file.read_bytes()[-4096:] == bytes(raw[-4096:])
    assert list_backups(Paths(data_dir).backups_dir) == []


# ------------------------------------------------------------------ P-085, P-093: the copy folder


def _install(folder: Path, clock: FrozenClock, shared: Path) -> AppContext:
    ctx = open_context(folder, clock=clock)
    ctx.settings = replace(ctx.settings, backup_copy_dir=str(shared))
    return ctx


def test_P085_two_installs_can_share_a_copy_folder(tmp_path: Path, frozen_clock: FrozenClock) -> None:
    shared = tmp_path / "OneDrive"
    shared.mkdir()
    old, new = (_install(tmp_path / name, frozen_clock, shared) for name in ("old", "new"))
    for _ in range(KEEP[DAILY]):
        frozen_clock.advance(timedelta(days=1))
        daily_backup(old)
    mine = {b.name for b in list_backups(own_copy_folder(old.paths, str(shared)))}
    assert len(mine) == KEEP[DAILY]
    for _ in range(KEEP[DAILY] + 1):
        frozen_clock.advance(timedelta(days=1))
        daily_backup(new)
    assert {b.name for b in list_backups(own_copy_folder(old.paths, str(shared)))} == mine
    assert own_copy_folder(old.paths, str(shared)) == own_copy_folder(old.paths, str(shared))
    for ctx in (old, new):
        ctx.close()


def test_P085_copies_from_before_move_into_the_subfolder_and_others_stay(
    ctx: AppContext, tmp_path: Path, frozen_clock: FrozenClock
) -> None:
    shared = tmp_path / "OneDrive"
    shared.mkdir()
    mine = create_backup(ctx)
    shutil.copy2(mine.path, shared / mine.name)
    theirs = shared / "employmentmaxxing-20261201-150000-daily.zip"
    theirs.write_bytes(b"somebody else's")
    frozen_clock.advance(timedelta(minutes=1))
    ctx.settings = replace(ctx.settings, backup_copy_dir=str(shared))
    made = create_backup(ctx)
    own = own_copy_folder(ctx.paths, str(shared))
    assert {b.name for b in list_backups(own)} == {mine.name, made.name}
    assert [b.name for b in list_backups(shared)] == [theirs.name]


def test_P093_a_missed_copy_is_made_once_the_drive_is_back(
    ctx: AppContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drive = tmp_path / "USB"
    ctx.settings = replace(ctx.settings, backup_copy_dir=str(drive))
    made = daily_backup(ctx)
    assert made is not None and made.copied is False
    assert daily_backup(ctx) is None  # still not connected: nothing to do
    drive.mkdir()

    def full(source: object, target: object) -> None:
        raise OSError("no space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(backups.shutil, "copyfile", full)
        with pytest.raises(BackupError, match="couldn't be copied"):  # the scheduler shows it
            daily_backup(ctx)
    assert daily_backup(ctx) is None
    copied = own_copy_folder(ctx.paths, str(drive)) / made.name
    assert copied.read_bytes() == made.path.read_bytes()
    assert copy_newest(ctx.paths, str(drive)) is None  # once is enough


# ------------------------------------------------------------------ P-087: failures are shown


class _Idle:
    def start(self) -> bool:
        return False

    def is_running(self) -> bool:
        return False

    def failed_at(self) -> None:
        return None


def test_P087_a_failing_daily_backup_is_shown_and_tried_again_later(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    tries: list[datetime] = []
    working = False

    def backup() -> backups.BackupInfo | None:
        tries.append(frozen_clock.now())
        if not working:
            raise OSError("no space left on device")
        return daily_backup(ctx)

    scheduler = Scheduler(ctx, _Idle(), backup=backup)
    assert "automatic backup" not in web.get("/today").text
    assert scheduler.tick().backup == "failed"
    for page in ("/today", "/settings"):
        text = web.get(page).text
        assert "The last automatic backup didn't work: no space left on device" in text, page
    frozen_clock.advance(RETRY_AFTER_FAILURE - timedelta(minutes=1))
    assert scheduler.tick().backup is None and len(tries) == 1  # not every minute
    frozen_clock.advance(timedelta(minutes=1))
    working = True
    assert str(scheduler.tick().backup).endswith("-daily.zip")
    for page in ("/today", "/settings"):
        assert "The last automatic backup" not in web.get(page).text
    ctx.backup_problem = "no space left on device"
    create_backup(ctx)  # one by hand that works clears it too
    assert ctx.backup_problem is None


# ------------------------------------------------------------------ P-088, P-094: files in the way


def test_P088_an_old_backup_in_use_doesnt_stop_anything(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch, frozen_clock: FrozenClock
) -> None:
    made = []
    for _ in range(KEEP[DAILY] + 2):
        frozen_clock.advance(timedelta(days=1))
        made.append(write_backup(ctx.paths, ctx.paths.db_path, frozen_clock.now(), BEFORE_UPGRADE))
    oldest = ctx.paths.backups_dir / "employmentmaxxing-20250101-000000-before-upgrade.zip"
    second = ctx.paths.backups_dir / "employmentmaxxing-20250102-000000-before-upgrade.zip"
    for path in (oldest, second):
        path.write_bytes(b"old")
    unlink = Path.unlink

    def in_use(self: Path, missing_ok: bool = False) -> None:
        if self.name == second.name:
            raise PermissionError("another program has it open")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", in_use)
    frozen_clock.advance(timedelta(days=1))
    assert create_backup(ctx).path.exists()
    assert second.exists() and not oldest.exists()  # the others are still tidied up
    monkeypatch.undo()
    prune(ctx.paths.backups_dir)
    assert not second.exists()


def test_P094_leftovers_of_a_backup_that_was_cut_off_are_removed(
    ctx: AppContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = ctx.paths.backups_dir
    old = [
        ".snapshot-20261208-150000.db",
        ".snapshot-20261208-150000.db-journal",
        ".employmentmaxxing-20261208-150000-daily.zip.partial",
    ]
    being_written = ".snapshot-20261209-145500.db"  # by another window, five minutes ago
    for name in (*old, being_written, ".notes"):
        (folder / name).write_bytes(b"x")
    create_backup(ctx)
    assert {p.name for p in folder.glob(".*")} == {being_written, ".notes"}

    def full(source: Path, target: Path) -> None:
        target.write_bytes(b"half")
        raise OSError("no space left on device")

    (folder / being_written).unlink()
    monkeypatch.setattr(backups, "copy_database", full)
    with pytest.raises(OSError, match="no space"):
        create_backup(ctx)
    assert {p.name for p in folder.glob(".*")} == {".notes"}


def test_P082_a_restore_ignores_what_a_cut_off_one_left(ctx: AppContext) -> None:
    """An old log next to the unpacked database would be read into it."""
    _add(ctx, "Acme")
    backup = create_backup(ctx)
    staged = staged_file(ctx.paths.db_path)
    con = sqlite3.connect(staged)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("CREATE TABLE left_over (x TEXT)")
    con.commit()
    log = staged.with_name(staged.name + "-wal").read_bytes()
    con.close()
    staged.with_name(staged.name + "-wal").write_bytes(log)
    restore_backup(ctx, backup.name)
    ctx.engine.dispose()
    con = sqlite3.connect(ctx.paths.db_path)
    try:
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name = 'left_over'").fetchone() is None
    finally:
        con.close()
    assert _names(ctx.paths.db_path) == {"Acme"}
