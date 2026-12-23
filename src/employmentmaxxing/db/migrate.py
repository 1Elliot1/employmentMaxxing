"""Run and inspect Alembic migrations from code (the app migrates itself on start)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from employmentmaxxing.db.session import create_db_engine
from employmentmaxxing.errors import MigrationError
from employmentmaxxing.logging import get_logger

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

log = get_logger(__name__)

# FTS5 virtual tables (and their shadow tables) are created by hand in the migrations.
FTS_PREFIX = "job_fts"


def include_name(name: str | None, type_: str, parent_names: object) -> bool:
    """Alembic filter: keep FTS5 tables out of autogenerate comparisons (`alembic check`)."""
    return not (type_ == "table" and name is not None and name.startswith(FTS_PREFIX))


def alembic_config(db_url: str) -> Config:
    """An Alembic config pointing at the packaged migrations and the given database."""
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR).replace("%", "%%"))
    cfg.attributes["db_url"] = db_url
    return cfg


def upgrade_to_head(db_url: str) -> list[str]:
    """Apply every pending migration. Returns the revisions that were applied (oldest first)."""
    engine = create_db_engine(db_url)
    try:
        before = migration_status(engine)
    finally:
        engine.dispose()
    if before.unknown_revision:
        raise MigrationError(
            f"the database is at schema version {before.current}, which is newer than this version "
            f"of the app ({before.head}); update the app"
        )
    if not before.pending:
        return []
    try:
        command.upgrade(alembic_config(db_url), "head")
    except Exception as exc:  # whatever a migration raises; the app upgrades a copy (P-082)
        raise MigrationError(f"database upgrade failed: {exc}") from exc
    log.info(
        "database upgraded",
        extra={"from_revision": before.current, "to_revision": before.head, "applied": before.pending},
    )
    return before.pending


def downgrade_to(db_url: str, revision: str) -> None:
    """Revert to `revision` ("base" for an empty schema). Used by migration tests."""
    try:
        command.downgrade(alembic_config(db_url), revision)
    except (CommandError, SQLAlchemyError) as exc:
        raise MigrationError(f"database downgrade failed: {exc}") from exc


@dataclass(frozen=True)
class MigrationStatus:
    """Where a database stands relative to this version's migrations."""

    current: str | None
    head: str
    pending: list[str] = field(default_factory=list)
    unknown_revision: bool = False

    @property
    def at_head(self) -> bool:
        """True when nothing is pending and the revision is one this version knows."""
        return self.current == self.head and not self.unknown_revision


def head_revision() -> str:
    """The newest migration shipped with this version."""
    head = ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head()
    if head is None:  # pragma: no cover - the package always ships migrations
        raise MigrationError("no migrations found")
    return head


def migration_status(engine: Engine) -> MigrationStatus:
    """Compare the database's revision with the packaged head."""
    script = ScriptDirectory.from_config(alembic_config(str(engine.url)))
    head = head_revision()
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    known = {rev.revision for rev in script.walk_revisions()}
    if current is not None and current not in known:
        return MigrationStatus(current=current, head=head, unknown_revision=True)
    pending: list[str] = []
    for rev in script.walk_revisions(base="base", head="heads"):
        if rev.revision == current:
            break
        pending.append(rev.revision)
    return MigrationStatus(current=current, head=head, pending=list(reversed(pending)))
