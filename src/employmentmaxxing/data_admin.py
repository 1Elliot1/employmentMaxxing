"""Looking after the data folder (FR-1103, FR-105, AT-PRIV-02): backups, restore, setup
export/import, job export, and "delete all data".

- A backup is a zip in `<data_dir>/backups/`: a consistent copy of the database (SQLite's own
  backup API, safe while the app runs) plus config.toml, role_profiles.yaml and scoring.yaml.
  `.env` is never included: keys and passwords stay out of backups and exports (AT-SEC-05).
  The newest 10 backups are kept.
- Restoring first backs up the current state, then swaps the database and settings files in and
  migrates the database if the backup came from an older version.
- Setup export is a JSON file with role profiles, watched companies and saved searches, so two
  people can share watchlists; never secrets.
- "Delete all data" removes the database, logs, backups, imports and every settings file,
  including `.env`, then starts an empty database so the app keeps working.
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import sqlite3
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing import __version__
from employmentmaxxing.config import CONFIG_FILENAME, ROLE_PROFILES_FILENAME, sqlite_file_from_url
from employmentmaxxing.db.migrate import upgrade_to_head
from employmentmaxxing.db.models import Company, Job, Posting, SavedSearch
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.logging import configure_logging, get_logger
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.profiles import save_profiles_text
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.sources_meta import source_name

log = get_logger(__name__)

KEEP_BACKUPS = 10
SCORING_FILENAME = "scoring.yaml"
SETTINGS_FILES = (CONFIG_FILENAME, ROLE_PROFILES_FILENAME, SCORING_FILENAME)
DB_ENTRY = "employmentmaxxing.db"
CONFIRM_WORDS = "DELETE EVERYTHING"
SETUP_FORMAT = "employmentmaxxing-setup"


@dataclass(frozen=True)
class BackupInfo:
    """One backup file."""

    name: str
    path: Path
    size: int
    created: datetime


def _db_file(ctx: AppContext) -> Path:
    path = sqlite_file_from_url(ctx.db_url)
    if path is None:
        raise InvalidInput("backups need the database to be a file", "database")
    return path


def create_backup(ctx: AppContext, label: str = "") -> BackupInfo:
    """Write a backup zip and prune old ones. Safe while the app is running."""
    folder = ctx.paths.backups_dir
    folder.mkdir(parents=True, exist_ok=True)
    stamp = ctx.clock.now().strftime("%Y%m%d-%H%M%S")
    suffix = f"-{label}" if label else ""
    target = folder / f"employmentmaxxing-{stamp}{suffix}.zip"
    n = 1
    while target.exists():
        n += 1
        target = folder / f"employmentmaxxing-{stamp}{suffix}-{n}.zip"
    snapshot = folder / f".snapshot-{stamp}.db"
    source = sqlite3.connect(_db_file(ctx))
    try:
        dest = sqlite3.connect(snapshot)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    try:
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, DB_ENTRY)
            for name in SETTINGS_FILES:
                path = ctx.paths.data_dir / name
                if path.is_file():
                    archive.write(path, name)
            archive.writestr("about.json", json.dumps({"app_version": __version__, "created": stamp}))
    finally:
        snapshot.unlink(missing_ok=True)
    _prune(folder)
    log.info("backup written", extra={"file": target.name})
    return _info(target)


def _info(path: Path) -> BackupInfo:
    stat = path.stat()
    return BackupInfo(path.name, path, stat.st_size, datetime.fromtimestamp(stat.st_mtime).astimezone())


def _prune(folder: Path) -> None:
    backups = sorted(folder.glob("employmentmaxxing-*.zip"), key=lambda p: p.name, reverse=True)
    for old in backups[KEEP_BACKUPS:]:
        old.unlink(missing_ok=True)


def list_backups(ctx: AppContext) -> list[BackupInfo]:
    """Backups, newest first."""
    folder = ctx.paths.backups_dir
    if not folder.is_dir():
        return []
    return [
        _info(p) for p in sorted(folder.glob("employmentmaxxing-*.zip"), key=lambda p: p.name, reverse=True)
    ]


def _backup_path(ctx: AppContext, name: str) -> Path:
    if "/" in name or "\\" in name or not name.startswith("employmentmaxxing-") or not name.endswith(".zip"):
        raise NotFound(f"no backup named {name!r}")
    path = ctx.paths.backups_dir / name
    if not path.is_file():
        raise NotFound(f"no backup named {name!r}")
    return path


def restore_backup(ctx: AppContext, name: str) -> BackupInfo:
    """Replace the database and settings with a backup's (after backing up the current state).

    Returns the safety backup taken first. The caller must make sure no refresh is running."""
    path = _backup_path(ctx, name)
    with zipfile.ZipFile(path) as archive:
        members = set(archive.namelist())
        if DB_ENTRY not in members:
            raise InvalidInput("that file isn't an EmploymentMaxxing backup", "backup")
        safety = create_backup(ctx, "before-restore")
        db_file = _db_file(ctx)
        ctx.engine.dispose()
        for extra in (db_file.with_name(db_file.name + "-wal"), db_file.with_name(db_file.name + "-shm")):
            extra.unlink(missing_ok=True)
        with archive.open(DB_ENTRY) as stored, db_file.open("wb") as out:
            shutil.copyfileobj(stored, out)
        for settings_name in SETTINGS_FILES:
            target = ctx.paths.data_dir / settings_name
            if settings_name in members:
                with archive.open(settings_name) as stored, target.open("wb") as out:
                    shutil.copyfileobj(stored, out)
    upgrade_to_head(ctx.db_url)
    log.info("backup restored", extra={"file": name})
    return safety


def delete_all_data(ctx: AppContext, typed: str) -> None:
    """AT-PRIV-02: remove the database, logs, backups, imports, settings and `.env`, after the
    user typed the confirmation words. An empty database is created so the app keeps working."""
    if typed.strip() != CONFIRM_WORDS:
        raise InvalidInput(f"Type {CONFIRM_WORDS} (in capitals) to confirm.", "confirm")
    data = ctx.paths.data_dir
    db_file = sqlite_file_from_url(ctx.db_url)
    ctx.engine.dispose()
    configure_logging(None)  # close the log file so it can be deleted (Windows keeps open files)
    if db_file is not None:
        for path in (
            db_file,
            db_file.with_name(db_file.name + "-wal"),
            db_file.with_name(db_file.name + "-shm"),
        ):
            path.unlink(missing_ok=True)
    for folder in (ctx.paths.logs_dir, ctx.paths.backups_dir, data / "imports"):
        shutil.rmtree(folder, ignore_errors=True)
    for path in (ctx.paths.secrets_path, *(data / name for name in SETTINGS_FILES)):
        path.unlink(missing_ok=True)
    ctx.secrets.clear()
    ctx.paths.ensure()
    upgrade_to_head(ctx.db_url)
    configure_logging(ctx.paths.logs_dir)
    log.info("all data deleted")


# ---------------------------------------------------------------- setup export / import (FR-105)


def export_setup(session: Session, ctx: AppContext) -> dict[str, Any]:
    """Role profiles, watched and ignored companies, and saved searches. Never secrets."""
    profiles_path = ctx.paths.role_profiles_path
    companies = [
        {
            "name": c.name,
            "ats_type": c.ats_type,
            "ats_slug": c.ats_slug,
            "ats_meta": c.ats_meta or {},
            "board_url": c.board_url,
            "watched": c.watched,
            "ignored": c.ignored,
        }
        for c in session.scalars(select(Company).order_by(Company.name))
        if c.ats_type and c.ats_slug and (c.watched or c.ignored)
    ]
    searches = [
        {"name": s.name, "filters": s.filters, "notify": s.notify}
        for s in session.scalars(select(SavedSearch).order_by(SavedSearch.name))
    ]
    return {
        "format": SETUP_FORMAT,
        "version": 1,
        "app_version": __version__,
        "exported_at": ctx.clock.now().isoformat(),
        "role_profiles_yaml": profiles_path.read_text(encoding="utf-8") if profiles_path.is_file() else None,
        "companies": companies,
        "saved_searches": searches,
    }


@dataclass
class SetupImport:
    """What importing a setup file changed."""

    companies_added: int = 0
    companies_updated: int = 0
    searches_added: int = 0
    profiles_replaced: bool = False


def import_setup(
    session: Session, ctx: AppContext, data: Any, *, replace_profiles: bool = False
) -> SetupImport:
    """Merge a setup file: add companies and saved searches that aren't there yet (by board and
    by name); profiles are only replaced when asked, after validation (caller commits)."""
    if not isinstance(data, dict) or data.get("format") != SETUP_FORMAT:
        raise InvalidInput("that file isn't an EmploymentMaxxing setup export", "file")
    result = SetupImport()
    now = ctx.clock.now()
    for item in data.get("companies") or []:
        if not isinstance(item, dict) or not item.get("ats_type") or not item.get("ats_slug"):
            continue
        existing = session.scalar(
            select(Company).where(
                Company.ats_type == str(item["ats_type"]), Company.ats_slug == str(item["ats_slug"])
            )
        )
        if existing is None:
            name = str(item.get("name") or item["ats_slug"])[:300]
            session.add(
                Company(
                    name=name,
                    company_key=company_key(name),
                    ats_type=str(item["ats_type"]),
                    ats_slug=str(item["ats_slug"]),
                    ats_meta=item.get("ats_meta") if isinstance(item.get("ats_meta"), dict) else {},
                    board_url=item.get("board_url") if isinstance(item.get("board_url"), str) else None,
                    watched=bool(item.get("watched")),
                    ignored=bool(item.get("ignored")),
                    discovered_via="import",
                    created_at=now,
                )
            )
            result.companies_added += 1
        elif bool(item.get("watched")) and not existing.watched and not existing.ignored:
            existing.watched = True
            result.companies_updated += 1
    names = set(session.scalars(select(SavedSearch.name)))
    for item in data.get("saved_searches") or []:
        if not isinstance(item, dict) or not item.get("name") or str(item["name"]) in names:
            continue
        raw_filters = item.get("filters")
        filters: dict[str, Any] = raw_filters if isinstance(raw_filters, dict) else {}
        query = "&".join(
            f"{quote_plus(str(k))}={quote_plus(str(v))}"
            for k, values in filters.items()
            for v in (values if isinstance(values, list) else [values])
        )
        create_saved(session, str(item["name"]), query, now, notify=bool(item.get("notify")))
        names.add(str(item["name"]))
        result.searches_added += 1
    text = data.get("role_profiles_yaml")
    if replace_profiles and isinstance(text, str) and text.strip():
        save_profiles_text(ctx.paths, text)
        result.profiles_replaced = True
    return result


# ---------------------------------------------------------------- job export


JOB_COLUMNS = (
    "id",
    "title",
    "company",
    "status",
    "posted",
    "posted_confidence",
    "score",
    "verified",
    "locations",
    "remote_type",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_period",
    "sources",
    "links",
    "first_seen",
)


def export_jobs_csv(session: Session) -> str:
    """Every job as CSV, for your own records (links point back to each source)."""
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(JOB_COLUMNS)
    postings: dict[int, list[Posting]] = {}
    for posting in session.scalars(select(Posting).order_by(Posting.id)):
        postings.setdefault(posting.job_id, []).append(posting)
    for job in session.scalars(select(Job).order_by(Job.id)):
        mine = postings.get(job.id, [])
        values = [
            job.id,
            job.title,
            job.company_name,
            job.status,
            job.best_posted_at.isoformat(),
            job.posted_confidence,
            job.score if job.score is not None else "",
            "yes" if job.verified else "no",
            job.location_text,
            job.remote_type,
            job.salary_min if job.salary_min is not None else "",
            job.salary_max if job.salary_max is not None else "",
            job.salary_currency or "",
            job.salary_period or "",
            "; ".join(dict.fromkeys(source_name(p.source) for p in mine)),
            " ".join(p.url for p in mine),
            job.first_seen_at.isoformat(),
        ]
        writer.writerow([_cell(v) for v in values])
    return out.getvalue()


def _cell(value: object) -> str:
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text
