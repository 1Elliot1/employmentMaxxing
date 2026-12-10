"""The injected clock: the only module allowed to read the wall clock.

Everything else asks a `Clock` for the time, so tests can freeze and advance it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, tzinfo
from typing import Protocol


class Clock(Protocol):
    """Source of the current time (always timezone-aware UTC)."""

    def now(self) -> datetime:
        """Return the current time as an aware UTC datetime."""
        ...


class SystemClock:
    """The real wall clock."""

    def now(self) -> datetime:
        """Return the current UTC time."""
        return datetime.now(UTC)


class FrozenClock:
    """A clock that only moves when told to. Used by tests and by deterministic tools."""

    def __init__(self, at: datetime) -> None:
        self._at = ensure_utc(at)

    def now(self) -> datetime:
        """Return the frozen time."""
        return self._at

    def set(self, at: datetime) -> None:
        """Jump to a new instant."""
        self._at = ensure_utc(at)

    def advance(self, delta: timedelta) -> None:
        """Move forward (or backward, with a negative delta)."""
        self._at = self._at + delta


def ensure_utc(value: datetime) -> datetime:
    """Return `value` converted to aware UTC. Naive datetimes are rejected, never guessed."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"naive datetime not allowed: {value!r}")
    return value.astimezone(UTC)


def local_timezone(clock: Clock) -> tzinfo:
    """The operating system's local time zone, derived without calling `datetime.now()`."""
    tz = clock.now().astimezone().tzinfo
    return tz if tz is not None else UTC
