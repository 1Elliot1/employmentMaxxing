"""Updates and restores that can't lose the data (FR-1103, D-109, D-114).

- An update changes a copy of the database, which takes the database's place only once every
  migration worked. Closing the program halfway, a full disk or a broken migration leaves the
  data as it was (P-082).
- A restore gets the backup ready next to the current data: unpacked, checked, and migrated if
  it came from an older version. Only then is the current state backed up and replaced, the
  database last and in one step, so a backup that can't be used changes nothing (P-080).
- A damaged database can't be backed up. It's kept, with the settings files, in a folder named
  `damaged-<UTC stamp>`, and the newest good backup can take its place (P-083).
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.exc import DBAPIError

from employmentmaxxing.backups import (
    BEFORE_RESTORE,
    BEFORE_UPGRADE,
    SETTINGS_FILES,
    BackupInfo,
    list_backups,
    own_copy_folder,
    unpacked,
    write_backup,
)
from employmentmaxxing.config import CONFIG_FILENAME, Paths, parse_settings, sqlite_file_from_url
from employmentmaxxing.db.files import (
    claim,
    copy_database,
    remove_database,
    shows_damage,
    side_files,
    staged_file,
    swap_database,
)
from employmentmaxxing.db.migrate import FTS_PREFIX, MigrationStatus, migration_status, upgrade_to_head
from employmentmaxxing.db.session import create_db_engine
from employmentmaxxing.errors import BackupError, ConfigError, DatabaseDamaged, MigrationError
from employmentmaxxing.logging import get_logger

log = get_logger(__name__)

DAMAGED_PREFIX = "damaged-"
RESTORE_COMMAND = "uv run employmentmaxxing restore"
DAMAGED = (
    "the database is damaged. Nothing was deleted. To put the newest good backup back, run this in "
    f"the EmploymentMaxxing folder: {RESTORE_COMMAND}"
)
_restoring = threading.Lock()


def _url(db_file: Path) -> str:
    return f"sqlite:///{db_file.as_posix()}"


def database_status(db_url: str) -> MigrationStatus:
    """Where the database stands. DatabaseDamaged or MigrationError if it can't be read (P-083)."""
    engine = create_db_engine(db_url)
    try:
        return migration_status(engine)
    except (DBAPIError, sqlite3.DatabaseError) as exc:
        cause = exc.orig if isinstance(exc, DBAPIError) else exc
        if shows_damage(cause):
            raise DatabaseDamaged(DAMAGED) from exc
        raise MigrationError(f"the database can't be opened ({cause})") from exc
    finally:
        engine.dispose()


def upgrade_with_backup(
    paths: Paths, db_url: str, now: datetime, *, copy_dir: str | None = None
) -> BackupInfo | None:
    """Bring the database up to this version, backing it up first when it holds data from an older
    version. The migrations run on a copy; if anything goes wrong the database is as it was.

    Returns the backup made, or None when nothing needed upgrading (or the database was new)."""
    db_file = sqlite_file_from_url(db_url)
    try:
        status = database_status(db_url)
    except DatabaseDamaged as exc:
        log.error("database damaged", extra={"found": str(exc.__cause__)})
        raise
    if not status.pending or status.unknown_revision or db_file is None:
        upgrade_to_head(db_url)  # refuses a newer database
        return None
    backup = None
    try:
        claim(db_file)
        if _holds_data(db_file):
            about = {"schema_from": status.current, "schema_to": status.head}
            backup = write_backup(paths, db_file, now, BEFORE_UPGRADE, copy_dir=copy_dir, about=about)
        _upgrade_copy(db_file, keep=backup is not None)
    except DatabaseDamaged as exc:
        raise DatabaseDamaged(DAMAGED) from exc
    except (BackupError, MigrationError, OSError, sqlite3.Error) as exc:
        log.error("upgrade failed; database not changed", extra={"error": str(exc)})
        raise MigrationError(
            f"{exc}. Your data is as it was before this update, so nothing was lost. Keep using the "
            f"previous version for now, or put an earlier backup back by running "
            f"this in the EmploymentMaxxing folder: {RESTORE_COMMAND}"
        ) from exc
    if backup is not None:
        log.info("database backed up before upgrading", extra={"file": backup.name})
    return backup


def _holds_data(db_file: Path) -> bool:
    """False for a new database, or one whose very first start was cut off: no row in any table
    (the search index has some of its own from the start)."""
    con = sqlite3.connect(db_file)
    try:
        tables = con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        # The names come from the database's own list of tables.
        names = [name for (name,) in tables if not name.startswith(FTS_PREFIX)]
        return any(con.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone() for name in names)  # noqa: S608
    finally:
        con.close()


def _upgrade_copy(db_file: Path, *, keep: bool) -> None:
    """Migrate a copy (an empty file if there's nothing to keep) and put it in the place of `db_file`."""
    staged = staged_file(db_file)
    remove_database(staged)  # left behind by an update or a restore that was cut off
    try:
        if keep:
            copy_database(db_file, staged)
        upgrade_to_head(_url(staged))
        swap_database(staged, db_file)
    finally:
        remove_database(staged)


@dataclass(frozen=True)
class Kept:
    """What a restore kept of the state before it: a backup, or a folder if the database was damaged."""

    name: str
    path: Path
    damaged: bool = False


def restore_files(
    paths: Paths,
    db_file: Path,
    backup: Path,
    now: datetime,
    *,
    copy_dir: str | None = None,
    release: Callable[[], None] | None = None,
) -> Kept | None:
    """Replace the database and settings files with a backup's, after keeping the current state.

    `release` closes the app's own connections; without it, no other program may have the database
    open. Returns what was kept (None if there was no database). Raises BackupError, ConfigError or
    MigrationError when the backup can't be used; the data is then as it was before."""
    if not _restoring.acquire(blocking=False):
        raise BackupError("another restore is still running")
    try:
        if release is None and db_file.is_file():
            claim(db_file)
        with unpacked(backup, db_file) as (staged, settings_files):
            _check_config(settings_files.get(CONFIG_FILENAME))
            upgrade_to_head(_url(staged))
            kept = _keep_current(paths, db_file, now, copy_dir)
            _put_in_place(paths.data_dir, staged, db_file, settings_files, release or (lambda: None))
    except OSError as exc:
        raise BackupError(f"a file couldn't be read or written ({exc})") from exc
    finally:
        _restoring.release()
    log.info("backup restored", extra={"file": backup.name})
    return kept


def _keep_current(paths: Paths, db_file: Path, now: datetime, copy_dir: str | None) -> Kept | None:
    """A backup of the current state, or its files as they are when the database is damaged."""
    if not db_file.is_file():
        return None
    try:
        made = write_backup(paths, db_file, now, BEFORE_RESTORE, copy_dir=copy_dir)
        return Kept(made.name, made.path)
    except DatabaseDamaged:
        stamp = now.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
        folder = paths.data_dir / f"{DAMAGED_PREFIX}{stamp}"
        folder.mkdir(exist_ok=True)
        for path in (db_file, *side_files(db_file), *(paths.data_dir / n for n in SETTINGS_FILES)):
            if path.is_file():
                shutil.copy2(path, folder / path.name)
        return Kept(folder.name, folder, damaged=True)


def damaged_folders(data_dir: Path) -> list[Path]:
    """The folders that restores made to keep a damaged database."""
    return [p for p in data_dir.glob(f"{DAMAGED_PREFIX}*") if p.is_dir()]


def newest_good_backup(paths: Paths, db_file: Path, copy_dir: str | None = None) -> BackupInfo | None:
    """The newest backup that can be read and holds a sound database, also from the copy folder."""
    found = {b.name: b for b in list_backups(own_copy_folder(paths, copy_dir))} if copy_dir else {}
    found |= {b.name: b for b in list_backups(paths.backups_dir)}
    for backup in sorted(found.values(), key=lambda b: b.created, reverse=True):
        try:
            with unpacked(backup.path, db_file):
                return backup
        except (BackupError, OSError) as exc:
            log.warning("backup can't be used", extra={"file": backup.name, "error": str(exc)})
    return None


def _put_in_place(
    folder: Path,
    staged: Path,
    db_file: Path,
    settings_files: Mapping[str, bytes],
    release: Callable[[], None],
) -> None:
    """Replace the settings files, then the database (one step). If either fails, the settings
    files go back to what they were."""
    before = {n: (folder / n).read_bytes() for n in SETTINGS_FILES if (folder / n).is_file()}
    try:
        _write_files(folder, settings_files)
        swap_database(staged, db_file, release)
    except (BackupError, OSError):
        _write_files(folder, before)
        for added in settings_files.keys() - before.keys():
            (folder / added).unlink(missing_ok=True)
        raise


def _check_config(raw: bytes | None) -> None:
    """Raise ConfigError if a backup's config.toml is one this version couldn't start with."""
    if raw is None:
        return
    try:
        parse_settings(tomllib.loads(raw.decode("utf-8")))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"its {CONFIG_FILENAME} can't be read: {exc}") from exc


def _write_files(folder: Path, files: Mapping[str, bytes]) -> None:
    """Write settings files: all of them under other names first, so a full disk changes none."""
    partials = {name: folder / f".{name}.partial" for name in files}
    try:
        for name, partial in partials.items():
            partial.write_bytes(files[name])
        for name, partial in partials.items():
            partial.replace(folder / name)
    finally:
        for partial in partials.values():
            partial.unlink(missing_ok=True)
