"""Backups of the data folder, and upgrades that can't lose it (FR-1103, D-109).

- A backup is a zip in `<data_dir>/backups/`: a consistent copy of the database (SQLite's own
  backup API, safe while the app runs) plus config.toml, role_profiles.yaml and scoring.yaml.
  `.env` is never included: keys and passwords stay out of backups (AT-SEC-05).
- It's written under a hidden ".partial" name and renamed once complete, so a crash or full disk
  never leaves a broken file that looks like a backup (or counts as the day's).
- Its name says when and why it was made: `employmentmaxxing-<UTC stamp>[-<kind>].zip`. Each kind
  keeps its own newest few, so daily backups never push out the ones made before an update or by
  hand: 7 daily, 5 from before updates, 10 of every other kind.
- Before a new version changes the database, the database is backed up first; if the change
  fails, that copy is put back, so a broken update leaves the data as it was.
- A backup's database is unpacked next to the current one and checked before it takes its place
  in one step, so a damaged backup or a full disk never costs the current data (P-080).
- With `backup_copy_dir` set (a OneDrive or USB folder, say), every backup is copied there too
  and pruned the same way. A folder that can't be reached is logged and skipped.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import time
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any

from employmentmaxxing import __version__
from employmentmaxxing.config import (
    CONFIG_FILENAME,
    ROLE_PROFILES_FILENAME,
    Paths,
    sqlite_file_from_url,
)
from employmentmaxxing.db.migrate import migration_status, upgrade_to_head
from employmentmaxxing.db.session import create_db_engine
from employmentmaxxing.errors import BackupError, ConfigError, MigrationError
from employmentmaxxing.logging import get_logger

log = get_logger(__name__)

SCORING_FILENAME = "scoring.yaml"
SETTINGS_FILES = (CONFIG_FILENAME, ROLE_PROFILES_FILENAME, SCORING_FILENAME)
DB_ENTRY = "employmentmaxxing.db"
PREFIX = "employmentmaxxing-"

DAILY = "daily"
BEFORE_UPGRADE = "before-upgrade"
BEFORE_RESTORE = "before-restore"
KEEP_BACKUPS = 10  # of each kind without its own number (made by hand, before a restore)
KEEP = {DAILY: 7, BEFORE_UPGRADE: 5}
KIND_LABELS = {
    "": "Made by you",
    DAILY: "Daily",
    BEFORE_UPGRADE: "Before an update",
    BEFORE_RESTORE: "Before a restore",
}

_NAME = re.compile(r"^employmentmaxxing-(\d{8}-\d{6})(?:-([a-z]+(?:-[a-z]+)*))?(?:-\d+)?\.zip$")
_STAMP = "%Y%m%d-%H%M%S"
# What reading a damaged zip can raise (a bad checksum, broken compression, a cut-off file...).
_UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError)
SWAP_TRIES = 10
SWAP_WAIT_SECONDS = 0.2


@dataclass(frozen=True)
class BackupInfo:
    """One backup file. `copied` is None without a copy folder, else whether the copy worked."""

    name: str
    path: Path
    size: int
    created: datetime
    kind: str = ""
    copied: bool | None = None

    @property
    def kind_label(self) -> str:
        """Why it was made, in words."""
        return KIND_LABELS.get(self.kind, self.kind.replace("-", " ").capitalize())


def parse_name(name: str) -> tuple[datetime, str] | None:
    """(when, kind) from a backup's file name, or None if it isn't one of ours."""
    match = _NAME.match(name)
    if match is None:
        return None
    try:
        made = datetime.strptime(match.group(1), _STAMP).replace(tzinfo=UTC)
    except ValueError:
        return None
    return made, match.group(2) or ""


def _info(path: Path, copied: bool | None = None) -> BackupInfo:
    parsed = parse_name(path.name)
    size = path.stat().st_size
    if parsed is None:  # pragma: no cover - listings only include names that parse
        return BackupInfo(path.name, path, size, datetime.fromtimestamp(path.stat().st_mtime, UTC))
    return BackupInfo(path.name, path, size, parsed[0], parsed[1], copied)


def list_backups(folder: Path) -> list[BackupInfo]:
    """Our backups in `folder`, newest first ([] if the folder is missing or unreadable)."""
    try:
        paths = [p for p in folder.glob(f"{PREFIX}*.zip") if parse_name(p.name) is not None]
    except OSError:
        return []
    return [_info(p) for p in sorted(paths, key=lambda p: p.name, reverse=True)]


def prune(folder: Path) -> None:
    """Keep each kind's newest few; delete only files named like our backups."""
    seen: dict[str, int] = {}
    for backup in list_backups(folder):
        seen[backup.kind] = seen.get(backup.kind, 0) + 1
        if seen[backup.kind] > KEEP.get(backup.kind, KEEP_BACKUPS):
            backup.path.unlink(missing_ok=True)


def write_backup(
    paths: Paths,
    db_file: Path,
    now: datetime,
    kind: str = "",
    *,
    copy_dir: str | None = None,
    about: Mapping[str, Any] | None = None,
) -> BackupInfo:
    """Write a backup zip, prune old ones, and copy it to `copy_dir` when one is set."""
    folder = paths.backups_dir
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now.astimezone(UTC).strftime(_STAMP)
    suffix = f"-{kind}" if kind else ""
    target = folder / f"{PREFIX}{stamp}{suffix}.zip"
    n = 1
    while target.exists():
        n += 1
        target = folder / f"{PREFIX}{stamp}{suffix}-{n}.zip"
    snapshot = folder / f".snapshot-{stamp}.db"
    partial = folder / f".{target.name}.partial"
    source = sqlite3.connect(db_file)
    try:
        dest = sqlite3.connect(snapshot)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    try:
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, DB_ENTRY)
            for name in SETTINGS_FILES:
                path = paths.data_dir / name
                if path.is_file():
                    archive.write(path, name)
            details = {"app_version": __version__, "created": stamp, "kind": kind or "manual"}
            archive.writestr("about.json", json.dumps({**details, **(about or {})}))
        partial.replace(target)
    finally:
        snapshot.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
    prune(folder)
    copied = copy_backup(target, copy_dir) if copy_dir else None
    log.info("backup written", extra={"file": target.name, "kind": kind or "manual", "copied": copied})
    return _info(target, copied)


def copy_backup(path: Path, copy_dir: str) -> bool:
    """Copy one backup into the copy folder and prune it there. False if that failed."""
    folder = Path(copy_dir)
    try:
        if not folder.is_dir():
            raise OSError(f"{folder} isn't a folder that can be reached")
        partial = folder / f".{path.name}.partial"
        shutil.copyfile(path, partial)
        partial.replace(folder / path.name)
        prune(folder)
    except OSError as exc:
        log.warning("backup not copied", extra={"file": path.name, "error": str(exc)})
        return False
    return True


def check_copy_dir(raw: str, paths: Paths) -> str | None:
    """A copy folder typed on the Settings page: None to turn copies off, else the folder's full
    path. It must already exist and can't be inside the data folder."""
    text = raw.strip().strip('"')
    if not text:
        return None
    folder = Path(text).expanduser()
    if not folder.is_absolute():
        raise ConfigError("the copy folder must be a full path, like C:\\Users\\you\\OneDrive\\Backups")
    if not folder.is_dir():
        raise ConfigError(f"there's no folder at {folder}; make it first, then save it here")
    resolved, data = folder.resolve(), paths.data_dir.resolve()
    if resolved == data or data in resolved.parents:
        raise ConfigError("the copy folder must be outside the data folder, or it's lost along with it")
    return str(resolved)


def daily_due(folder: Path, now: datetime, zone: tzinfo) -> bool:
    """True when no daily backup was made yet on today's date (in the user's time zone)."""
    today = now.astimezone(zone).date()
    made = (b.created.astimezone(zone).date() for b in list_backups(folder) if b.kind == DAILY)
    return today not in made


def _side_files(db_file: Path) -> tuple[Path, Path]:
    """The files SQLite keeps next to an open database."""
    return db_file.with_name(db_file.name + "-wal"), db_file.with_name(db_file.name + "-shm")


def staged_file(db_file: Path) -> Path:
    """Where a backup's database is unpacked: next to the current one, so it can take its place."""
    return db_file.with_name(f".{db_file.name}.restoring")


@contextmanager
def unpacked(backup: Path, db_file: Path, *, check: bool = True) -> Iterator[tuple[Path, dict[str, bytes]]]:
    """A backup's database, unpacked next to `db_file` and checked, and its settings files.
    Nothing else is touched; the unpacked file is removed afterwards. Raises BackupError if the
    backup is damaged or isn't one of ours."""
    staged = staged_file(db_file)
    try:
        try:
            with zipfile.ZipFile(backup) as archive:
                with archive.open(DB_ENTRY) as stored, staged.open("wb") as out:
                    shutil.copyfileobj(stored, out)
                members = set(archive.namelist())
                settings = {name: archive.read(name) for name in SETTINGS_FILES if name in members}
        except KeyError:
            raise BackupError("that file isn't an EmploymentMaxxing backup") from None
        except _UNREADABLE as exc:
            raise BackupError("that backup is damaged and can't be read") from exc
        if check:
            _check_database(staged)
        yield staged, settings
    finally:
        for path in (staged, *_side_files(staged)):
            path.unlink(missing_ok=True)


def _check_database(path: Path) -> None:
    """Raise BackupError unless `path` is a sound EmploymentMaxxing database."""
    con = sqlite3.connect(path)
    try:
        sound = con.execute("PRAGMA quick_check(1)").fetchone() == ("ok",)
        ours = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'alembic_version'").fetchone()
    except sqlite3.DatabaseError as exc:
        raise BackupError("the database in that backup is damaged") from exc
    finally:
        con.close()
    if not sound:
        raise BackupError("the database in that backup is damaged")
    if ours is None:
        raise BackupError("that file isn't an EmploymentMaxxing backup")


def swap_database(staged: Path, db_file: Path, release: Callable[[], None] = lambda: None) -> None:
    """Put a checked database in the place of `db_file` in one step: afterwards it's either the old
    one or the new one, never half of each. `release` closes the app's own connections; it's called
    before each try and once after, so none is left on the old file. BackupError if the old file
    stays in use (Windows can't replace an open file)."""
    con = sqlite3.connect(staged)
    try:
        con.execute("PRAGMA journal_mode = DELETE")  # fold everything into the one file that's moved
    finally:
        con.close()
    for attempt in range(SWAP_TRIES):
        release()
        try:
            for extra in _side_files(db_file):
                extra.unlink(missing_ok=True)
            staged.replace(db_file)
        except PermissionError as exc:
            if attempt == SWAP_TRIES - 1:
                raise BackupError("the database is in use; close other EmploymentMaxxing windows") from exc
            time.sleep(SWAP_WAIT_SECONDS)
        else:
            release()
            return


def put_back_database(backup: Path, db_file: Path) -> None:
    """Replace the database file with the one in a backup (every connection must be closed). The
    backup was made from this very database, so it goes back as it was, unchecked."""
    with unpacked(backup, db_file, check=False) as (staged, _settings):
        swap_database(staged, db_file)


def upgrade_with_backup(
    paths: Paths, db_url: str, now: datetime, *, copy_dir: str | None = None
) -> BackupInfo | None:
    """Bring the database up to this version, backing it up first when it holds data from an older
    version. If the upgrade fails, the backup is put back and MigrationError says so.

    Returns the backup made, or None when nothing needed upgrading (or the database was new)."""
    db_file = sqlite_file_from_url(db_url)
    engine = create_db_engine(db_url)
    try:
        status = migration_status(engine)
    finally:
        engine.dispose()
    if not status.pending or status.unknown_revision or status.current is None or db_file is None:
        upgrade_to_head(db_url)  # refuses a newer database; creates a new one
        return None
    backup = write_backup(
        paths,
        db_file,
        now,
        BEFORE_UPGRADE,
        copy_dir=copy_dir,
        about={"schema_from": status.current, "schema_to": status.head},
    )
    try:
        upgrade_to_head(db_url)
    except MigrationError as exc:
        try:
            put_back_database(backup.path, db_file)
        except (BackupError, OSError) as failed:
            log.error("upgrade failed; database not put back", extra={"file": backup.name})
            raise MigrationError(
                f"{exc}. Your data couldn't be put back by itself ({failed}); it's safe in the backup "
                f"{backup.path}"
            ) from exc
        log.error("upgrade failed; database put back", extra={"file": backup.name})
        raise MigrationError(
            f"{exc}. Your data was put back the way it was before this update, from the backup "
            f"{backup.name}, so nothing was lost. Keep using the previous version for now"
        ) from exc
    log.info("database backed up before upgrading", extra={"file": backup.name})
    return backup
