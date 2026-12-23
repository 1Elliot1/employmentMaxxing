"""Backups of the data folder (FR-1103, D-109). `recovery.py` puts them back.

- A backup is a zip in `<data_dir>/backups/`: a consistent copy of the database (SQLite's own
  backup API, safe while the app runs) plus config.toml, role_profiles.yaml and scoring.yaml.
  `.env` is never included: keys and passwords stay out of backups (AT-SEC-05).
- It's written under a hidden ".partial" name and renamed once complete, so a crash or full disk
  never leaves a broken file that looks like a backup (or counts as the day's).
- Its name says when and why it was made: `employmentmaxxing-<UTC stamp>[-<kind>].zip`. Each kind
  keeps its own newest few, so daily backups never push out the ones made before an update or by
  hand: 7 daily, 5 from before updates, 10 of every other kind.
- The copy is checked before any older backup is deleted, so a damaged database never pushes the
  good ones out (P-084).
- With `backup_copy_dir` set (a OneDrive or USB folder, say), every backup is copied there too
  and pruned the same way, in a subfolder of this data folder's own: two people can share the
  folder (P-085). One that can't be reached is logged, and gets the newest backup once it's back.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import sqlite3
import threading
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from employmentmaxxing import __version__
from employmentmaxxing.config import CONFIG_FILENAME, ROLE_PROFILES_FILENAME, Paths
from employmentmaxxing.db.files import (
    copy_database,
    find_damage,
    remove_database,
    shows_damage,
    staged_file,
)
from employmentmaxxing.errors import BackupError, ConfigError, DatabaseDamaged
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
_LEFTOVER = re.compile(r"^\.(?:snapshot|employmentmaxxing)-(\d{8}-\d{6})")
LEFTOVER_AFTER = timedelta(hours=1)  # no backup takes this long, so nothing is still writing it
_COPY_FOLDER = re.compile(r"^employmentmaxxing-[0-9a-f]{6}$")
_writing = threading.Lock()  # one backup at a time: two in the same second would share names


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
    """Keep each kind's newest few; delete only files named like our backups. One that another
    program has open is left for next time (P-088)."""
    seen: dict[str, int] = {}
    for backup in list_backups(folder):
        seen[backup.kind] = seen.get(backup.kind, 0) + 1
        if seen[backup.kind] > KEEP.get(backup.kind, KEEP_BACKUPS):
            _unlink(backup.path)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("old backup file not deleted", extra={"file": path.name, "error": str(exc)})


def _remove_leftovers(folder: Path, now: datetime) -> None:
    """Delete what a backup that was cut off left behind (P-094)."""
    for path in folder.glob(".*"):
        match = _LEFTOVER.match(path.name)
        if match and match.group(1) < (now - LEFTOVER_AFTER).astimezone(UTC).strftime(_STAMP):
            _unlink(path)


def write_backup(
    paths: Paths,
    db_file: Path,
    now: datetime,
    kind: str = "",
    *,
    copy_dir: str | None = None,
    about: Mapping[str, Any] | None = None,
) -> BackupInfo:
    """Write a backup zip, prune old ones, and copy it to `copy_dir` when one is set. Raises
    DatabaseDamaged, and deletes no older backup, when the database isn't sound."""
    with _writing:
        target = _write_zip(paths, db_file, now, kind, about or {})
    copied = copy_backup(paths, target, copy_dir) if copy_dir else None
    log.info("backup written", extra={"file": target.name, "kind": kind or "manual", "copied": copied})
    return _info(target, copied)


def _write_zip(paths: Paths, db_file: Path, now: datetime, kind: str, about: Mapping[str, Any]) -> Path:
    folder = paths.backups_dir
    folder.mkdir(parents=True, exist_ok=True)
    _remove_leftovers(folder, now)
    stamp = now.astimezone(UTC).strftime(_STAMP)
    suffix = f"-{kind}" if kind else ""
    target = folder / f"{PREFIX}{stamp}{suffix}.zip"
    n = 1
    while target.exists():
        n += 1
        target = folder / f"{PREFIX}{stamp}{suffix}-{n}.zip"
    snapshot = folder / f".snapshot-{stamp}.db"
    partial = folder / f".{target.name}.partial"
    try:
        _snapshot(db_file, snapshot)
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, DB_ENTRY)
            for name in SETTINGS_FILES:
                path = paths.data_dir / name
                if path.is_file():
                    archive.write(path, name)
            details = {"app_version": __version__, "created": stamp, "kind": kind or "manual"}
            archive.writestr("about.json", json.dumps({**details, **about}))
        partial.replace(target)
    finally:
        remove_database(snapshot)
        partial.unlink(missing_ok=True)
    prune(folder)
    return target


def _snapshot(db_file: Path, snapshot: Path) -> None:
    """A checked copy of the database (P-084). DatabaseDamaged if it isn't sound."""
    try:
        copy_database(db_file, snapshot)
        damage = find_damage(snapshot)
    except sqlite3.DatabaseError as exc:
        if not shows_damage(exc):
            raise
        damage = str(exc)
    if damage is not None:
        log.error("database damaged", extra={"found": damage})
        raise DatabaseDamaged("the database is damaged")


def own_copy_folder(paths: Paths, copy_dir: str) -> Path:
    """This data folder's own subfolder of the copy folder. Its name is made up once and kept with
    the backups, so another install never prunes our copies, nor we theirs (P-085)."""
    note = paths.backups_dir / ".copy-folder"
    name = note.read_text(encoding="utf-8").strip() if note.is_file() else ""
    if not _COPY_FOLDER.match(name):
        name = f"employmentmaxxing-{secrets.token_hex(3)}"
        note.parent.mkdir(parents=True, exist_ok=True)  # `restore` also runs when it was deleted
        note.write_text(name, encoding="utf-8")
    return Path(copy_dir) / name


def _move_older_copies(paths: Paths, folder: Path) -> None:
    """Copies made before each data folder had its own subfolder: ours are those that are also in
    the backups folder. Anything else may be someone else's and stays."""
    ours = {(b.name, b.size) for b in list_backups(paths.backups_dir)}
    for copy in list_backups(folder.parent):
        if (copy.name, copy.size) in ours:
            copy.path.replace(folder / copy.name)


def copy_backup(paths: Paths, path: Path, copy_dir: str) -> bool:
    """Copy one backup into the copy folder and prune it there. False if that failed."""
    try:
        if not Path(copy_dir).is_dir():
            raise OSError(f"{copy_dir} isn't a folder that can be reached")
        folder = own_copy_folder(paths, copy_dir)
        if not folder.is_dir():
            folder.mkdir()
            _move_older_copies(paths, folder)
        for cut_off in folder.glob(".*.partial"):
            _unlink(cut_off)
        partial = folder / f".{path.name}.partial"
        try:
            shutil.copyfile(path, partial)
            partial.replace(folder / path.name)
        finally:
            _unlink(partial)
        prune(folder)
    except OSError as exc:
        log.warning("backup not copied", extra={"file": path.name, "error": str(exc)})
        return False
    return True


def copy_newest(paths: Paths, copy_dir: str) -> bool | None:
    """Copy the newest backup if the copy folder doesn't have it: the drive wasn't connected when it
    was made (P-093). None when there's nothing to do, else whether it worked."""
    newest = next(iter(list_backups(paths.backups_dir)), None)
    if newest is None or not Path(copy_dir).is_dir():
        return None
    if (own_copy_folder(paths, copy_dir) / newest.name).is_file():
        return None
    return copy_backup(paths, newest.path, copy_dir)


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


@contextmanager
def unpacked(backup: Path, db_file: Path) -> Iterator[tuple[Path, dict[str, bytes]]]:
    """A backup's database, unpacked next to `db_file` and checked, and its settings files.
    Nothing else is touched; the unpacked file is removed afterwards. Raises BackupError if the
    backup is damaged or isn't one of ours."""
    staged = staged_file(db_file)
    remove_database(staged)  # an old log next to it would be read into the new one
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
        _check_database(staged)
        yield staged, settings
    finally:
        remove_database(staged)


def _check_database(path: Path) -> None:
    """Raise BackupError unless `path` is a sound EmploymentMaxxing database."""
    if find_damage(path) is not None:
        raise BackupError("the database in that backup is damaged")
    con = sqlite3.connect(path)
    try:
        ours = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'alembic_version'").fetchone()
    finally:
        con.close()
    if ours is None:
        raise BackupError("that file isn't an EmploymentMaxxing backup")
