"""How long a source is left alone after it asked for a rest, or after it turned the app away (D-121).

Both are kept per source in the settings table: until when, and whether a bot check was the reason.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Setting

COOLDOWN_KEY = "cooldown:{source}"
REFUSED_KEY = "refused:{source}"
DEFAULT_COOLDOWN = timedelta(hours=1)
MAX_COOLDOWN = timedelta(days=31)  # no source means longer than its monthly limit


@dataclass(frozen=True)
class Rest:
    """A source's rest: nothing is asked of it before `until`."""

    until: datetime
    refused: bool = False
    """It turned programs away with a bot check, rather than asking us to slow down."""


def cooldown_for(retry_after_seconds: float | None) -> timedelta:
    """How long to leave a source that asked for a rest alone: what it said, within reason."""
    if not retry_after_seconds or retry_after_seconds <= 0:
        return DEFAULT_COOLDOWN
    return timedelta(seconds=min(retry_after_seconds, MAX_COOLDOWN.total_seconds()))


def start_rest(session: Session, source: str, until: datetime, *, refused: bool = False) -> None:
    """Leave a source alone until then (caller commits)."""
    _put(session, COOLDOWN_KEY.format(source=source), until.isoformat())
    if refused:  # the same moment again, so a later rest for another reason outdates this note by itself
        _put(session, REFUSED_KEY.format(source=source), until.isoformat())


def _put(session: Session, key: str, value: str) -> None:
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value


def cooldown_until(session: Session, source: str) -> datetime | None:
    """When a source may be asked again, if it was ever given a rest (which may be over by now)."""
    row = session.get(Setting, COOLDOWN_KEY.format(source=source))
    if row is None or not row.value:
        return None
    return datetime.fromisoformat(str(row.value))


def resting(session: Session, source: str, now: datetime) -> Rest | None:
    """The rest a source is having right now, or None when it may be asked."""
    until = cooldown_until(session, source)
    if until is None or until <= now:
        return None
    note = session.get(Setting, REFUSED_KEY.format(source=source))
    return Rest(until, refused=note is not None and note.value == until.isoformat())
