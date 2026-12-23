"""The in-app scheduler (FR-208, FR-802, D-109): while EmploymentMaxxing is running it refreshes
every `refresh_interval_hours`, sends the daily email digest at `digest_time`, emails Strong matches
once a refresh has finished (D-118), and makes the day's automatic backup (before that tick's
refresh, so it holds the data as it was).

- The next refresh is due `refresh_interval_hours` after the last finished full refresh. That
  moment is stored in the database, so it survives restarts. Never refreshed: due now, but not before
  Setup is saved (P-171): until then nobody has said what to look for.
- After a full refresh that stopped early the next try waits `RETRY_AFTER_FAILURE` (P-057).
- If a refresh is already running (from "Refresh now" or a source's "Run now"), the tick skips.
- A failed backup is logged, shown on Today and Settings, and doesn't stop the refresh; it's tried
  again after `RETRY_AFTER_FAILURE` (P-087).
- Every decision reads the injected clock; the background thread only sleeps between ticks.
- Nightly maintenance (link checks, full rescore) rides along with refreshes (D-049).

OS schedulers can use `employmentmaxxing refresh` and `employmentmaxxing digest --send` instead.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy.orm import Session

from employmentmaxxing.backups import BackupInfo
from employmentmaxxing.db.models import Setting
from employmentmaxxing.logging import get_logger
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.settings_store import setup_pending

log = get_logger(__name__)

LAST_FULL_REFRESH_KEY = "last_full_refresh_at"
DEFAULT_TICK_SECONDS = 60.0
RETRY_AFTER_FAILURE = timedelta(minutes=15)


class RefreshRunner(Protocol):
    """What the scheduler needs from the RefreshManager."""

    def start(self) -> bool:
        """Begin a full refresh; False if one is already running."""

    def is_running(self) -> bool:
        """True while a refresh runs."""

    def failed_at(self) -> datetime | None:
        """When the last full refresh stopped early; None if it finished, or none has run."""


def record_full_refresh(session: Session, at: datetime) -> None:
    """Remember when a full refresh (every enabled source) finished (caller commits)."""
    row = session.get(Setting, LAST_FULL_REFRESH_KEY)
    if row is None:
        session.add(Setting(key=LAST_FULL_REFRESH_KEY, value=at.isoformat()))
    else:
        row.value = at.isoformat()


def last_full_refresh(session: Session) -> datetime | None:
    """When the last full refresh finished, if ever."""
    row = session.get(Setting, LAST_FULL_REFRESH_KEY)
    return datetime.fromisoformat(str(row.value)) if row is not None and row.value else None


def next_refresh_at(
    session: Session, interval: timedelta, now: datetime, failed_at: datetime | None = None
) -> datetime:
    """When the next scheduled refresh is due: interval after the last one, or now; but not within
    `RETRY_AFTER_FAILURE` of one that stopped early."""
    last = last_full_refresh(session)
    due = now if last is None else last + interval
    return due if failed_at is None else max(due, failed_at + RETRY_AFTER_FAILURE)


@dataclass(frozen=True)
class TickResult:
    """What one tick did: refresh is started, busy (skipped), not_due or setup (a new install waits
    for the wizard); digest is the digest's outcome when it was due (sent, empty, failed,
    not_configured) or None; alert is the same for the Strong matches of a refresh that has finished;
    backup is the file name of the day's backup when this tick made it, "failed", or None."""

    refresh: str
    next_refresh_at: datetime
    digest: str | None = None
    backup: str | None = None
    alert: str | None = None


class Scheduler:
    """Ticks once a minute on a daemon thread. `tick()` is public so tests drive it directly."""

    def __init__(
        self,
        ctx: AppContext,
        runner: RefreshRunner,
        *,
        digest: Callable[[datetime], str | None] | None = None,
        alerts: Callable[[datetime], str | None] | None = None,
        backup: Callable[[], BackupInfo | None] | None = None,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
    ) -> None:
        self.ctx = ctx
        self.runner = runner
        self.digest = digest
        self.alerts = alerts
        self.backup = backup
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._next_backup: datetime | None = None  # set after one that failed

    @property
    def interval(self) -> timedelta:
        """Time between scheduled refreshes."""
        return timedelta(hours=self.ctx.settings.refresh_interval_hours)

    def tick(self) -> TickResult:
        """Back up if today's backup isn't made yet, start a refresh if one is due and none is
        running, send the digest if it's due, and email the last refresh's Strong matches."""
        backup = self._backup()
        now = self.ctx.clock.now()
        with self.ctx.session_factory() as session:
            due_at = next_refresh_at(session, self.interval, now, self.runner.failed_at())
            waiting = last_full_refresh(session) is None and setup_pending(session, self.ctx.paths)
        if waiting:
            refresh = "setup"
        elif now < due_at:
            refresh = "not_due"
        elif self.runner.is_running():
            refresh = "busy"
        else:
            refresh = "started" if self.runner.start() else "busy"
        if refresh == "started":
            log.info("scheduled refresh started", extra={"due_at": due_at.isoformat()})
        digest = self.digest(now) if self.digest is not None else None
        alert = None
        if self.alerts is not None and not self.runner.is_running():  # scores come at a refresh's end
            alert = self.alerts(now)
        return TickResult(refresh=refresh, next_refresh_at=due_at, digest=digest, backup=backup, alert=alert)

    def _backup(self) -> str | None:
        now = self.ctx.clock.now()
        if self.backup is None or (self._next_backup is not None and now < self._next_backup):
            return None
        try:
            made = self.backup()
        except Exception as exc:  # a full disk mustn't stop refreshes
            log.exception("daily backup failed")
            self.ctx.backup_problem = str(exc)
            self._next_backup = now + RETRY_AFTER_FAILURE
            return "failed"
        self.ctx.backup_problem = self._next_backup = None
        return made.name if made is not None else None

    def start(self) -> None:
        """Run ticks in the background until `stop()`."""
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="employmentmaxxing-scheduler", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the background loop."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_seconds):
            try:
                self.tick()
            except Exception:  # the loop must survive anything one tick does; it's logged
                log.exception("scheduler tick failed")
