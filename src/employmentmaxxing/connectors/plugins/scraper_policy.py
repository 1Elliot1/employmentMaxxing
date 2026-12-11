"""The scraper plugin's hard rules (SPEC section 11), enforced here and in the adapter.

1. No login details, browser cookies or session tokens: the adapter passes a fixed allowlist
   of JobSpy arguments, and there is no setting for any of them.
2. No proxy servers.
3. At most 50 results per site per query.
4. Each site runs at most once per `scraper_min_interval_hours` (default 6, never below 1).
5. A 429 or a block page stops that site for 24 hours.
6. At most 200 results per site per day (the site's daily budget).
7. Full descriptions are never fetched separately (that multiplies requests).

The plugin is off until the user has read and acknowledged the notice below; the moment is
stored. Each site also has its own on/off switch (off by default).
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.config import Settings
from employmentmaxxing.db.models import Setting, SourceRun

NOTICE = (
    "This optional plugin reads public, logged-out job listings from LinkedIn, Indeed and similar sites. "
    "Those sites' terms prohibit automated access, and they may block your IP address temporarily. "
    "EmploymentMaxxing never uses your accounts or passwords. Use it sparingly, for personal job "
    "searching only. You can turn it off at any time."
)
MAX_RESULTS_PER_QUERY = 50
DAILY_RESULTS_CAP = 200
MAX_QUERIES_PER_RUN = DAILY_RESULTS_CAP // MAX_RESULTS_PER_QUERY
BLOCK_COOLDOWN = timedelta(hours=24)
MIN_INTERVAL_FLOOR = timedelta(hours=1)
FETCH_DESCRIPTION = False
ACK_KEY = "scraper_ack_at"
PACKAGE = "jobspy"
INSTALL_HINT = "uv sync --extra scrapers"


def installed() -> bool:
    """True when the optional `python-jobspy` package is importable."""
    return importlib.util.find_spec(PACKAGE) is not None


def min_interval(settings: Settings) -> timedelta:
    """Hours between two runs of one site, never below one hour."""
    return max(MIN_INTERVAL_FLOOR, timedelta(hours=settings.scraper_min_interval_hours))


def clamp_results(wanted: int) -> int:
    """Results to ask one site for in one query: 0 to 50."""
    return max(0, min(int(wanted), MAX_RESULTS_PER_QUERY))


def acknowledged_at(session: Session) -> datetime | None:
    """When the user acknowledged the notice, if they have."""
    row = session.get(Setting, ACK_KEY)
    return datetime.fromisoformat(str(row.value)) if row is not None and row.value else None


def acknowledge(session: Session, now: datetime) -> None:
    """Record that the user read the notice and turned the plugin on (caller commits)."""
    row = session.get(Setting, ACK_KEY)
    if row is None:
        session.add(Setting(key=ACK_KEY, value=now.isoformat()))
    elif not row.value:
        row.value = now.isoformat()


def withdraw(session: Session) -> None:
    """Forget the acknowledgment: the plugin is off until it is given again (caller commits)."""
    row = session.get(Setting, ACK_KEY)
    if row is not None:
        row.value = None


def last_site_run(session: Session, source: str) -> datetime | None:
    """When the site last actually ran (any query; skipped runs don't count)."""
    return session.scalar(
        select(SourceRun.started_at)
        .where(SourceRun.source == source, SourceRun.status != "skipped")
        .order_by(SourceRun.started_at.desc())
        .limit(1)
    )


def block_reason(session: Session, source: str, settings: Settings, now: datetime) -> str | None:
    """Why a site can't run right now (not installed, notice not acknowledged, ran too recently)."""
    if not installed():
        return f"the scraper plugin isn't installed ({INSTALL_HINT})"
    if acknowledged_at(session) is None:
        return "turn the scraper plugin on from the Sources page first (it needs your OK)"
    last = last_site_run(session, source)
    interval = min_interval(settings)
    if last is not None and now - last < interval:
        hours = interval.total_seconds() / 3600
        return f"ran less than {hours:g} hour{'s' if hours != 1 else ''} ago; the plugin waits between runs"
    return None
