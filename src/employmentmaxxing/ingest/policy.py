"""Source policy checks the orchestrator applies before a run (FR-204, NFR-POL, SPEC §4.2).

- `missing_requirements`: an API key or contact email the source can't run without.
- `too_soon`: the source's `min_interval` between two runs of the same target.
- Query rotation: budgeted sources (Adzuna, Remotive) can't run every query every refresh, so
  each refresh starts where the last one ran out of budget and every query gets its turn.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.config import Settings
from employmentmaxxing.connectors.base import BaseConnector
from employmentmaxxing.db.models import Setting, SourceRun

CURSOR_KEY = "query_cursor:{source}"
_DONE = ("ok", "partial")

SECRET_LABELS = {
    "ADZUNA_APP_ID": "Adzuna app id",
    "ADZUNA_APP_KEY": "Adzuna app key",
    "USAJOBS_API_KEY": "USAJOBS API key",
}


def missing_requirements(
    connector: type[BaseConnector], secrets: Mapping[str, str], contact_email: str | None
) -> list[str]:
    """Plain-language names of what the source still needs (empty when it can run)."""
    policy = connector.policy
    missing = [SECRET_LABELS.get(name, name) for name in policy.needs_secrets if not secrets.get(name)]
    if connector.policy.needs_contact_email and not contact_email:
        missing.append("your contact email")
    return missing


def source_secrets(connector: type[BaseConnector], secrets: Mapping[str, str]) -> dict[str, str]:
    """Only the secrets this source declared: a connector never sees another source's keys."""
    return {name: secrets[name] for name in connector.policy.needs_secrets if secrets.get(name)}


def describe_interval(delta: timedelta) -> str:
    """ "6 hours", "45 minutes"."""
    minutes = int(delta.total_seconds() // 60)
    if minutes >= 120 and minutes % 60 == 0:
        return f"{minutes // 60} hours"
    if minutes == 60:
        return "1 hour"
    return f"{minutes} minutes"


def next_allowed_run(session: Session, connector: type[BaseConnector], now: datetime) -> datetime | None:
    """When the source's `min_interval` lets it run again, if that's still ahead (P-055): its last
    successful run plus the interval. Targets that ran earlier may be allowed sooner."""
    interval = connector.policy.min_interval
    if interval is None:
        return None
    last = session.scalar(
        select(func.max(SourceRun.started_at)).where(
            SourceRun.source == connector.id, SourceRun.status.in_(_DONE)
        )
    )
    if last is None or last + interval <= now:
        return None
    ready: datetime = last + interval
    return ready


def too_soon(session: Session, connector: type[BaseConnector], target_key: str, now: datetime) -> str | None:
    """A skip reason when this target ran successfully less than `min_interval` ago."""
    interval = connector.policy.min_interval
    if interval is None:
        return None
    last = session.scalar(
        select(SourceRun.started_at)
        .where(
            SourceRun.source == connector.id,
            SourceRun.target == target_key,
            SourceRun.status.in_(_DONE),
            SourceRun.started_at > now - interval,
        )
        .order_by(SourceRun.started_at.desc())
        .limit(1)
    )
    if last is None:
        return None
    return (
        f"ran {describe_interval(now - last)} ago; {connector.policy.display_name} "
        f"asks for at least {describe_interval(interval)} between runs"
    )


def effective_budget(connector: type[BaseConnector], settings: Settings) -> tuple[int | None, int | None]:
    """(per day, per month) after `[budgets]` overrides; caps set by a source's terms only go down."""
    policy = connector.policy
    limits: list[int | None] = []
    for period, default in (("day", policy.max_calls_per_day), ("month", policy.max_calls_per_month)):
        override = settings.budgets.get(f"{connector.id}_per_{period}")
        if override is None:
            limits.append(default)
        elif policy.budget_adjustable or default is None:
            limits.append(override)
        else:
            limits.append(min(override, default))
    return limits[0], limits[1]


def is_budgeted(connector: type[BaseConnector], settings: Settings) -> bool:
    """Sources with a call cap rotate their queries."""
    return effective_budget(connector, settings) != (None, None)


def rotation_start(session: Session, source: str, count: int) -> int:
    """Where this refresh starts in the source's query list."""
    if count <= 0:
        return 0
    row = session.get(Setting, CURSOR_KEY.format(source=source))
    value = row.value if row is not None else 0
    return value % count if isinstance(value, int) and not isinstance(value, bool) else 0


def rotate[T](items: Sequence[T], start: int) -> list[T]:
    """`items` starting at `start`, wrapping around."""
    return [*items[start:], *items[:start]] if items else []


def save_rotation(session: Session, source: str, start: int, attempted: int, count: int) -> None:
    """Remember where the next refresh should start (caller commits)."""
    key = CURSOR_KEY.format(source=source)
    value = (start + attempted) % count if count else 0
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value
