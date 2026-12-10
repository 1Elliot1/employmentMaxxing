"""`employmentmaxxing doctor`: an environment self-check that a non-technical user can read.

It never changes data: it only creates the data dir if it is missing (to test that it is
writable). The same checks feed the app's status page.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from employmentmaxxing import __version__
from employmentmaxxing.config import (
    SECRET_KEYS,
    Paths,
    contact_email,
    database_url,
    load_secrets,
    load_settings,
    resolve_data_dir,
    sqlite_file_from_url,
)
from employmentmaxxing.db.migrate import migration_status
from employmentmaxxing.db.session import create_db_engine, fts5_available
from employmentmaxxing.errors import ConfigError

MIN_PYTHON = (3, 12)


class Status(StrEnum):
    """Outcome of one check. Only FAIL makes `doctor` exit non-zero."""

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True)
class Check:
    """One line of the doctor report."""

    id: str
    label: str
    status: Status
    detail: str


@dataclass(frozen=True)
class Report:
    """The full doctor report."""

    version: str
    data_dir: str
    checks: list[Check]

    @property
    def ok(self) -> bool:
        """True when no check failed."""
        return all(c.status is not Status.FAIL for c in self.checks)

    def as_dict(self) -> dict[str, object]:
        """JSON-friendly form (for `doctor --json`)."""
        return {
            "version": self.version,
            "data_dir": self.data_dir,
            "ok": self.ok,
            "checks": [{**asdict(c), "status": c.status.value} for c in self.checks],
        }


def check_python(version_info: tuple[int, ...] | None = None) -> Check:
    """Python must be 3.12 or newer."""
    info = tuple(sys.version_info[:3]) if version_info is None else version_info
    shown = ".".join(str(part) for part in info[:3])
    if info[:2] >= MIN_PYTHON:
        return Check("python", "Python", Status.OK, f"Python {shown}")
    return Check("python", "Python", Status.FAIL, f"Python {shown}; EmploymentMaxxing needs 3.12 or newer")


def check_data_dir(paths: Paths) -> Check:
    """The data dir exists (it is created if missing) and is writable."""
    try:
        paths.ensure()
        with tempfile.NamedTemporaryFile(dir=paths.data_dir, prefix=".doctor-", delete=True) as handle:
            handle.write(b"ok")
    except OSError as exc:
        return Check("data_dir", "Data folder", Status.FAIL, f"{paths.data_dir} is not writable: {exc}")
    return Check("data_dir", "Data folder", Status.OK, f"{paths.data_dir} (writable)")


def check_settings(paths: Paths) -> Check:
    """config.toml parses and validates (missing is fine: defaults apply)."""
    if not paths.config_path.exists():
        return Check("settings", "Settings file", Status.OK, "not created yet; using defaults")
    try:
        load_settings(paths)
    except ConfigError as exc:
        return Check("settings", "Settings file", Status.FAIL, str(exc))
    return Check("settings", "Settings file", Status.OK, str(paths.config_path))


def check_database(db_url: str) -> Check:
    """Report the migration state without creating or changing the database."""
    label = "Database"
    db_file = sqlite_file_from_url(db_url)
    if db_file is not None and not db_file.exists():
        return Check(
            "database",
            label,
            Status.WARN,
            "not created yet; it is set up automatically the first time you start the app",
        )
    engine = create_db_engine(db_url)
    try:
        state = migration_status(engine)
    except SQLAlchemyError as exc:
        return Check("database", label, Status.FAIL, f"cannot open the database: {exc}")
    finally:
        engine.dispose()
    if state.unknown_revision:
        return Check(
            "database",
            label,
            Status.FAIL,
            f"schema version {state.current} is newer than this copy of EmploymentMaxxing ({state.head}); "
            "update the app",
        )
    if state.at_head:
        return Check("database", label, Status.OK, f"migrations current (revision {state.head})")
    return Check(
        "database",
        label,
        Status.WARN,
        f"{len(state.pending)} migration(s) pending; they run automatically when you start the app",
    )


def check_fts5() -> Check:
    """SQLite must have FTS5 for search."""
    if fts5_available():
        return Check(
            "fts5", "Full-text search (FTS5)", Status.OK, f"available (SQLite {sqlite3.sqlite_version})"
        )
    return Check(
        "fts5",
        "Full-text search (FTS5)",
        Status.FAIL,
        f"SQLite {sqlite3.sqlite_version} was built without FTS5; install Python from python.org or via uv",
    )


def check_sources(paths: Paths) -> list[Check]:
    """Report which source keys and the contact email are configured (never their values)."""
    checks = [Check("sources", "Job sources", Status.OK, "no job sources installed yet")]
    secrets = load_secrets(paths)
    present = [key for key in SECRET_KEYS if key in secrets]
    detail = f"set: {', '.join(present)}" if present else "none set (Adzuna and USAJOBS keys are optional)"
    checks.append(Check("keys", "API keys", Status.OK, detail))
    try:
        email = contact_email(load_settings(paths))
    except ConfigError as exc:
        checks.append(Check("contact", "Contact email", Status.FAIL, str(exc)))
    else:
        checks.append(Check("contact", "Contact email", Status.OK, "set" if email else "not set (optional)"))
    return checks


def check_reachability(offline: bool) -> Check:
    """Each enabled source answers. Skipped offline, and until connectors exist."""
    if offline:
        return Check("reachable", "Sources reachable", Status.SKIP, "skipped (--offline)")
    return Check("reachable", "Sources reachable", Status.SKIP, "no sources enabled yet")


def run_doctor(data_dir: Path | None = None, *, offline: bool = False) -> Report:
    """Run every check and return the report."""
    paths = Paths(resolve_data_dir(data_dir))
    db_url = database_url(paths)
    checks = [
        check_python(),
        check_data_dir(paths),
        check_settings(paths),
        check_database(db_url),
        check_fts5(),
        *check_sources(paths),
        check_reachability(offline),
    ]
    return Report(version=__version__, data_dir=str(paths.data_dir), checks=checks)
