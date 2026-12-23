"""The SQLite database as a file: is it sound, is another program using it, copy it, and put another
one in its place in one step. Used for backups, restores and updates, so none of them can leave half
a database behind (P-080, P-082)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from employmentmaxxing.errors import BackupError

IN_USE = "the database is in use; close other EmploymentMaxxing windows"
SWAP_TRIES = 10
SWAP_WAIT_SECONDS = 0.2
CLAIM_WAIT_SECONDS = 5.0


def side_files(db_file: Path) -> tuple[Path, ...]:
    """The files SQLite keeps next to an open database."""
    return tuple(db_file.with_name(db_file.name + end) for end in ("-wal", "-shm", "-journal"))


def staged_file(db_file: Path) -> Path:
    """Where a database is got ready: next to the current one, so it can take its place."""
    return db_file.with_name(f".{db_file.name}.restoring")


def remove_database(db_file: Path) -> None:
    """Delete a database and the files next to it."""
    for path in (db_file, *side_files(db_file)):
        path.unlink(missing_ok=True)


def shows_damage(error: BaseException | None) -> bool:
    """True if SQLite says that the file is damaged, or isn't a database at all."""
    code = getattr(error, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def find_damage(db_file: Path) -> str | None:
    """What's wrong with a database file, in SQLite's words; None if it's sound."""
    con = sqlite3.connect(db_file)
    try:
        row = con.execute("PRAGMA quick_check(1)").fetchone()
    except sqlite3.DatabaseError as exc:
        if not shows_damage(exc):
            raise
        return str(exc)
    finally:
        con.close()
    return None if row == ("ok",) else " ".join(str(row and row[0]).split())


def claim(db_file: Path) -> None:
    """Fold the write-ahead log into the database file, which only works while nothing else has it
    open. BackupError if another program does. A damaged database is left as it is."""
    con = sqlite3.connect(db_file, timeout=CLAIM_WAIT_SECONDS)
    try:
        con.execute("PRAGMA journal_mode = DELETE").fetchone()
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise BackupError(IN_USE) from exc
        if not shows_damage(exc):
            raise
    finally:
        con.close()


def copy_database(source: Path, target: Path) -> None:
    """A consistent copy (SQLite's own backup API, safe while the app runs)."""
    con = sqlite3.connect(source)
    try:
        copy = sqlite3.connect(target)
        try:
            con.backup(copy)
        finally:
            copy.close()
    finally:
        con.close()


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
            for extra in side_files(db_file):
                extra.unlink(missing_ok=True)
            staged.replace(db_file)
        except PermissionError as exc:
            if attempt == SWAP_TRIES - 1:
                raise BackupError(IN_USE) from exc
            time.sleep(SWAP_WAIT_SECONDS)
        else:
            release()
            return
