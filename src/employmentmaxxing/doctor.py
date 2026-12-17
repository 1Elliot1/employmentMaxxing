"""`employmentmaxxing doctor`: an environment self-check that a non-technical user can read.

It never changes data: it only creates the data dir if it is missing (to test that it is
writable). The same checks feed the app's status page, which skips the network test.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from employmentmaxxing import __version__, reachability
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
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.migrate import migration_status
from employmentmaxxing.db.models import Company
from employmentmaxxing.db.session import create_db_engine, fts5_available
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.ingest.orchestrator import source_enabled
from employmentmaxxing.ingest.policy import missing_requirements
from employmentmaxxing.reachability import company_host, wildcard_domains
from employmentmaxxing.sources_meta import source_name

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
    return Check("python", "Python", Status.FAIL, f"Python {shown}; 3.12 or newer is needed")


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
            f"schema version {state.current} is newer than this version of the app ({state.head}); "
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


def source_switches(db_url: str) -> dict[str, bool]:
    """Each source's on/off switch from the database; policy defaults when there's no database yet."""
    defaults = {cid: cls.policy.default_enabled for cid, cls in REGISTRY.items()}
    db_file = sqlite_file_from_url(db_url)
    if db_file is not None and not db_file.exists():
        return defaults  # doctor never creates the database
    engine = create_db_engine(db_url)
    try:
        with Session(engine) as session:
            return {cid: source_enabled(session, cls) for cid, cls in REGISTRY.items()}
    except SQLAlchemyError:
        return defaults  # not migrated yet: the database check reports that
    finally:
        engine.dispose()


def _names(ids: list[str]) -> str:
    """ "Adzuna", "USAJOBS and Adzuna", "A, B and C"."""
    names = [source_name(cid) for cid in ids]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def sources_check(switches: dict[str, bool], secrets: dict[str, str], email: str | None) -> Check:
    """How many sources are on and ready, and which still need a key or the contact email."""
    on = [cid for cid, enabled in switches.items() if enabled]
    needs_setup = [cid for cid in on if missing_requirements(REGISTRY[cid], secrets, email)]
    ready = len(on) - len(needs_setup)
    parts = [f"{ready} of {len(switches)} ready"]
    if needs_setup:
        parts.append(f"{_names(needs_setup)} need setup (see Sources)")
    off = len(switches) - len(on)
    if off:
        parts.append(f"{off} off")
    status = Status.OK if ready else Status.WARN
    detail = "; ".join(parts) if ready else "no source can run: turn one on in Sources"
    return Check("sources", "Job sources", status, detail)


def check_sources(paths: Paths, db_url: str) -> list[Check]:
    """Report the job sources, which keys are set (never their values) and the contact email."""
    secrets = load_secrets(paths)
    try:
        email = contact_email(load_settings(paths))
    except ConfigError as exc:
        email, email_check = None, Check("contact", "Contact email", Status.FAIL, str(exc))
    else:
        email_check = Check("contact", "Contact email", Status.OK, "set" if email else "not set (optional)")
    present = [key for key in SECRET_KEYS if key in secrets]
    detail = f"set: {', '.join(present)}" if present else "none set (Adzuna and USAJOBS keys are optional)"
    return [
        sources_check(source_switches(db_url), secrets, email),
        Check("keys", "API keys", Status.OK, detail),
        email_check,
    ]


def watched_boards(db_url: str) -> dict[str, tuple[str, str]]:
    """For each system with a host per company, one watched company there: (name, board URL).

    Only boards whose host is the system's own domain count. Empty when there's no database yet.
    """
    db_file = sqlite_file_from_url(db_url)
    if db_file is not None and not db_file.exists():
        return {}  # doctor never creates the database
    engine = create_db_engine(db_url)
    boards: dict[str, tuple[str, str]] = {}
    try:
        with Session(engine) as session:
            companies = session.scalars(
                select(Company)
                .where(Company.watched, Company.ats_type.is_not(None), Company.ats_slug.is_not(None))
                .order_by(Company.name)
            )
            for company in companies:
                connector = REGISTRY.get(company.ats_type or "")
                if connector is None or company.ats_type in boards:
                    continue
                url = connector().board_url(company.ats_slug or "", company.ats_meta or {})
                if company_host(url, wildcard_domains(connector.policy.hosts)) and url:
                    boards[connector.id] = (company.name, url)
    except SQLAlchemyError:
        return {}  # not migrated yet: the database check reports that
    finally:
        engine.dispose()
    return boards


def check_reachability(
    paths: Paths, db_url: str, *, offline: bool, connect: reachability.Connect | None = None
) -> Check:
    """Open a connection to each ready source's host, without sending a request (P-018).

    `--offline` skips it, and so does the Status page: the Sources page shows each source's last run.
    """
    label = "Sources reachable"
    if offline:
        detail = "not tested; the Sources page shows each source's last run"
        return Check("reachable", label, Status.SKIP, detail)
    secrets = load_secrets(paths)
    try:
        email = contact_email(load_settings(paths))
    except ConfigError:
        email = None  # the contact check reports it
    ready = [
        REGISTRY[cid]
        for cid, enabled in source_switches(db_url).items()
        if enabled and not missing_requirements(REGISTRY[cid], secrets, email)
    ]
    targets = reachability.plan_targets(ready, watched_boards(db_url))
    if not targets:
        return Check("reachable", label, Status.SKIP, "no source to test")
    outcomes = reachability.check_targets(targets, connect or reachability.tls_connect)
    answered, detail = reachability.summarize(outcomes)
    return Check("reachable", label, Status.OK if answered else Status.WARN, detail)


def run_doctor(
    data_dir: Path | None = None, *, offline: bool = False, connect: reachability.Connect | None = None
) -> Report:
    """Run every check and return the report. `connect` replaces the network test (tests only)."""
    paths = Paths(resolve_data_dir(data_dir))
    db_url = database_url(paths)
    checks = [
        check_python(),
        check_data_dir(paths),
        check_settings(paths),
        check_database(db_url),
        check_fts5(),
        *check_sources(paths, db_url),
        check_reachability(paths, db_url, offline=offline, connect=connect),
    ]
    return Report(version=__version__, data_dir=str(paths.data_dir), checks=checks)
