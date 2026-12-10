"""Alembic environment.

Database URL precedence: the URL the app passes in (`config.attributes["db_url"]`), then
`EMPLOYMENTMAXXING_DB_URL`, then `<data_dir>/employmentmaxxing.db` where the data dir comes from
`EMPLOYMENTMAXXING_DATA_DIR` or the platform default. The milestone gate sets both variables to
point at a temporary database, so real data is never touched.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from employmentmaxxing.config import Paths, database_url, resolve_data_dir
from employmentmaxxing.db.migrate import include_name
from employmentmaxxing.db.models import Base
from employmentmaxxing.db.session import create_db_engine

config = context.config
if config.config_file_name is not None and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _db_url() -> str:
    passed = config.attributes.get("db_url")
    if isinstance(passed, str) and passed:
        return passed
    return database_url(Paths(resolve_data_dir()))


def run_migrations_offline() -> None:
    """Emit SQL without a live connection."""
    context.configure(
        url=_db_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Migrate a live database."""
    engine = create_db_engine(_db_url())
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,
                include_name=include_name,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
