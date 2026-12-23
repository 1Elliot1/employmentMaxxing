"""The application context: one object carrying paths, settings, secrets, clock and database."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import tzinfo
from pathlib import Path
from typing import TYPE_CHECKING

from employmentmaxxing.clock import Clock, SystemClock, local_timezone
from employmentmaxxing.config import (
    Paths,
    Settings,
    contact_email,
    database_url,
    load_secrets,
    load_settings,
    resolve_data_dir,
    user_agent,
)
from employmentmaxxing.db.session import create_db_engine, make_session_factory
from employmentmaxxing.logging import configure_logging, get_logger
from employmentmaxxing.recovery import upgrade_with_backup

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session, sessionmaker

log = get_logger(__name__)


@dataclass
class AppContext:
    """Everything a command or request needs. Built once per process by `open_context`."""

    paths: Paths
    settings: Settings
    secrets: dict[str, str]
    clock: Clock
    db_url: str
    engine: Engine
    session_factory: sessionmaker[Session]
    contact_email: str | None = None
    user_agent: str = field(default="")
    backup_problem: str | None = None  # why the last automatic backup failed, until one works

    def timezone(self) -> tzinfo:
        """The user's time zone: the configured one, else the computer's."""
        return self.settings.tzinfo() or local_timezone(self.clock)

    def close(self) -> None:
        """Release database connections."""
        self.engine.dispose()


def open_context(
    data_dir: Path | None = None,
    *,
    clock: Clock | None = None,
    migrate: bool = True,
    log_to_console: bool = False,
    log_to_file: bool = True,
) -> AppContext:
    """Resolve the data dir, load settings and secrets, set up logging, and open the database.

    With `migrate=True` (the default) pending migrations are applied, so a fresh data dir is
    ready to use; a database from an older version is backed up first (D-109). Raises ConfigError
    for invalid settings, DatabaseDamaged for a damaged database, and MigrationError if the upgrade
    fails (the data is then as it was).
    """
    paths = Paths(resolve_data_dir(data_dir))
    paths.ensure()
    secrets = load_secrets(paths)
    configure_logging(
        paths.logs_dir if log_to_file else None,
        secrets=secrets.values(),
        console=log_to_console,
    )
    settings = load_settings(paths)
    email = contact_email(settings)
    url = database_url(paths)
    clock = clock or SystemClock()
    if migrate:
        upgrade_with_backup(paths, url, clock.now(), copy_dir=settings.backup_copy_dir)
    log.info("data folder ready", extra={"data_dir": str(paths.data_dir)})
    engine = create_db_engine(url)
    return AppContext(
        paths=paths,
        settings=settings,
        secrets=secrets,
        clock=clock,
        db_url=url,
        engine=engine,
        session_factory=make_session_factory(engine),
        contact_email=email,
        user_agent=user_agent(email),
    )
