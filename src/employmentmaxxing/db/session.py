"""Engine and session factory. SQLite runs in WAL mode with a 30 s busy timeout: a refresh storing a
big board can hold the database for longer than NFR-REL-2's 5 s (P-172, D-120)."""

from __future__ import annotations

import sqlite3
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

BUSY_TIMEOUT_MS = 30_000
CACHE_KIB = 16 * 1024
MMAP_BYTES = 256 * 1024 * 1024


def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA synchronous = NORMAL")
        cursor.execute("PRAGMA foreign_keys = ON")
        # NFR-PRF-1: a 50k-job database is ~200 MB; SQLite's default 2 MB page cache makes every
        # broad search re-read it. Memory-mapped reads (shared by every connection), a 16 MB cache,
        # and temporary sort space in memory.
        cursor.execute(f"PRAGMA cache_size = -{CACHE_KIB}")
        cursor.execute(f"PRAGMA mmap_size = {MMAP_BYTES}")
        cursor.execute("PRAGMA temp_store = MEMORY")
    finally:
        cursor.close()


def create_db_engine(url: str) -> Engine:
    """Create an engine. For SQLite, every new connection gets the WAL/busy-timeout/foreign-key pragmas."""
    is_sqlite = url.startswith("sqlite")
    connect_args: dict[str, Any] = {"timeout": BUSY_TIMEOUT_MS / 1000} if is_sqlite else {}
    engine = create_engine(url, connect_args=connect_args)
    if is_sqlite:
        event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """A session factory bound to `engine`. Objects stay usable after commit."""
    return sessionmaker(bind=engine, expire_on_commit=False)


def fts5_available() -> bool:
    """True if this Python's SQLite was compiled with FTS5 (needed for search)."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE fts_probe USING fts5(body)")
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()
    return True
