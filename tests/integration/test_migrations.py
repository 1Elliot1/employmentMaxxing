"""Alembic migrations, SQLite pragmas, FTS5 sync triggers and the UTC column type (NFR-REL-2/3)."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import StatementError

from employmentmaxxing.config import ENV_DATA_DIR, ENV_DB_URL
from employmentmaxxing.db.migrate import (
    downgrade_to,
    head_revision,
    include_name,
    migration_status,
    upgrade_to_head,
)
from employmentmaxxing.db.models import Base, Company, Job
from employmentmaxxing.db.session import create_db_engine, fts5_available, make_session_factory
from employmentmaxxing.errors import MigrationError

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'test.db').as_posix()}"


@pytest.fixture
def engine(db_url: str) -> Iterator[Engine]:
    upgrade_to_head(db_url)
    eng = create_db_engine(db_url)
    yield eng
    eng.dispose()


def _job(**overrides: object) -> Job:
    values: dict[str, object] = {
        "title": "Senior Copywriter",
        "company_name": "Acme",
        "description_text": "Write brand voice copy for campaigns.",
        "location_text": "Remote (US)",
        "best_posted_at": NOW,
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return Job(**values)


def test_upgrade_from_empty_creates_every_table(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names())
    assert set(Base.metadata.tables) <= tables
    assert {"job_fts", "alembic_version"} <= tables


def test_no_drift_between_models_and_migrations(engine: Engine) -> None:
    """Same comparison as `alembic check` (gate Q9), FTS tables excluded."""
    with engine.connect() as conn:
        context = MigrationContext.configure(
            conn, opts={"include_name": include_name, "compare_type": True, "render_as_batch": True}
        )
        assert compare_metadata(context, Base.metadata) == []


def test_downgrade_to_base_removes_everything_then_upgrades_again(db_url: str, engine: Engine) -> None:
    downgrade_to(db_url, "base")
    remaining = set(inspect(engine).get_table_names()) - {"alembic_version"}
    assert remaining == set()
    upgrade_to_head(db_url)
    assert "job" in inspect(engine).get_table_names()


def test_migration_status_reports_pending_then_current(db_url: str) -> None:
    eng = create_db_engine(db_url)
    try:
        before = migration_status(eng)
        assert before.current is None
        assert before.pending[0] == "0001" and before.pending[-1] == head_revision()
        assert not before.at_head
        assert upgrade_to_head(db_url) == before.pending
        assert upgrade_to_head(db_url) == []  # idempotent
        after = migration_status(eng)
        assert after.at_head
        assert after.pending == []
    finally:
        eng.dispose()


def test_unknown_newer_revision_is_refused(db_url: str, engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '9999'"))
    status = migration_status(engine)
    assert status.unknown_revision
    assert not status.at_head
    with pytest.raises(MigrationError, match="newer than this version"):
        upgrade_to_head(db_url)


def test_sqlite_pragmas_wal_busy_timeout_foreign_keys(engine: Engine) -> None:
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 30_000  # D-120
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_fts5_is_available() -> None:
    assert fts5_available()


def _fts_ids(engine: Engine, query: str) -> list[int]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT rowid FROM job_fts WHERE job_fts MATCH :q ORDER BY rowid"), {"q": query}
        )
        return [row[0] for row in rows]


def test_fts_triggers_keep_the_index_in_sync(engine: Engine) -> None:
    session_factory = make_session_factory(engine)
    with session_factory() as session:
        session.add_all([_job(), _job(title="Content Writer", company_name="Globex", description_text="SEO")])
        session.commit()
        first, second = session.scalars(select(Job).order_by(Job.id)).all()
    assert _fts_ids(engine, "copywriter") == [first.id]
    assert _fts_ids(engine, "company_name:globex") == [second.id]
    assert _fts_ids(engine, '"brand voice"') == [first.id]

    with session_factory() as session:
        job = session.get(Job, first.id)
        assert job is not None
        job.title = "Copy Editor"
        job.score = 80  # not indexed: must not disturb the index
        session.commit()
    assert _fts_ids(engine, "copywriter") == []
    assert _fts_ids(engine, "editor") == [first.id]

    with session_factory() as session:
        session.delete(session.get(Job, second.id))
        session.commit()
    assert _fts_ids(engine, "globex") == []
    with engine.connect() as conn:  # the external-content index is still consistent
        conn.execute(text("INSERT INTO job_fts(job_fts, rank) VALUES ('integrity-check', 1)"))


def test_fts_tokenizer_removes_diacritics(engine: Engine) -> None:
    with make_session_factory(engine)() as session:
        session.add(_job(title="Rédacteur créatif"))
        session.commit()
    assert len(_fts_ids(engine, "redacteur")) == 1


def test_timestamps_round_trip_as_aware_utc(engine: Engine) -> None:
    eastern = timezone(timedelta(hours=-5))
    with make_session_factory(engine)() as session:
        session.add(
            Company(name="Acme", company_key="acme", created_at=datetime(2026, 12, 9, 10, 0, tzinfo=eastern))
        )
        session.commit()
    with make_session_factory(engine)() as session:
        company = session.scalars(select(Company)).one()
        assert company.created_at == datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
        assert company.created_at.tzinfo is UTC
        assert company.watched is False
        assert company.ats_meta == {}
    with engine.connect() as conn:  # stored as naive UTC text
        assert conn.execute(text("SELECT created_at FROM company")).scalar() == "2026-12-09 15:00:00.000000"


def test_naive_timestamps_are_refused(engine: Engine) -> None:
    with make_session_factory(engine)() as session:
        session.add(Company(name="Acme", company_key="acme", created_at=datetime(2026, 12, 9)))  # noqa: DTZ001
        with pytest.raises(StatementError, match="naive"):
            session.commit()


def test_alembic_cli_honors_env_db_url(tmp_path: Path) -> None:
    """The gate runs `alembic upgrade head` with EMPLOYMENTMAXXING_DB_URL pointing at a temp DB."""
    target = tmp_path / "gate.db"
    env = {
        **os.environ,
        ENV_DB_URL: f"sqlite:///{target.as_posix()}",
        ENV_DATA_DIR: str(tmp_path / "unused-data-dir"),
    }
    for args in (["upgrade", "head"], ["check"]):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (head_revision(),)
    assert not (tmp_path / "unused-data-dir" / "employmentmaxxing.db").exists()
