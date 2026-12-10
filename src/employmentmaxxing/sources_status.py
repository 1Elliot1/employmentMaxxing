"""What the Sources page shows for each connector (FR-1101): state, last run, budget, cooldown."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.config import Settings
from employmentmaxxing.connectors.base import BaseConnector
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import SourceRun
from employmentmaxxing.ingest.budget import load_budget
from employmentmaxxing.ingest.orchestrator import cooldown_until, source_enabled
from employmentmaxxing.ingest.policy import effective_budget, missing_requirements

# Runs of one source that started within this span of its latest run belong to the same refresh.
BATCH_WINDOW = timedelta(minutes=15)
KIND_LABELS = {
    "ats": "Company job boards",
    "api": "Job search APIs",
    "feed": "Job feeds",
    "scraper": "Scraper",
}


@dataclass(frozen=True)
class RunProblem:
    """One target's error, for the expandable details."""

    target: str
    status: str
    error: str


@dataclass(frozen=True)
class LastRun:
    """A source's most recent refresh, summed over its targets."""

    status: str  # ok | partial | failed | rate_limited | skipped
    started_at: datetime
    finished_at: datetime | None
    targets: int
    fetched: int
    new: int
    updated: int
    problems: tuple[RunProblem, ...] = ()

    @property
    def duration_s(self) -> float | None:
        """Wall time of the batch in seconds."""
        if self.finished_at is None:
            return None
        return max((self.finished_at - self.started_at).total_seconds(), 0.0)


@dataclass(frozen=True)
class SourceCard:
    """Everything one Sources-page card needs."""

    id: str
    name: str
    kind: str
    kind_label: str
    tier: int
    attribution_url: str
    good_for: str
    enabled: bool
    missing: tuple[str, ...]
    signup_url: str | None
    last_run: LastRun | None
    budget_day: int | None
    budget_day_left: int | None
    budget_month: int | None
    budget_month_left: int | None
    cooldown_until: datetime | None
    hosts: tuple[str, ...] = field(default_factory=tuple)

    @property
    def status(self) -> str:
        """The dot color: off, needs_setup, never, or the last run's status."""
        if not self.enabled:
            return "off"
        if self.missing:
            return "needs_setup"
        return self.last_run.status if self.last_run else "never"


def aggregate_status(statuses: list[str]) -> str:
    """One status for a batch of target runs."""
    real = [s for s in statuses if s != "skipped"]
    if not real:
        return "skipped"
    if "rate_limited" in real:
        return "rate_limited"
    worked = [s for s in real if s in ("ok", "partial")]
    if len(worked) == len(real):
        return "partial" if "partial" in worked else "ok"
    return "partial" if worked else "failed"


def last_run(session: Session, source: str) -> LastRun | None:
    """The latest batch of runs for a source: each target's most recent run (a retry replaces a failure)."""
    latest = session.scalar(select(func.max(SourceRun.started_at)).where(SourceRun.source == source))
    if latest is None:
        return None
    by_target: dict[str | None, SourceRun] = {}
    for row in session.scalars(
        select(SourceRun)
        .where(SourceRun.source == source, SourceRun.started_at >= latest - BATCH_WINDOW)
        .order_by(SourceRun.started_at, SourceRun.id)
    ):
        by_target[row.target] = row
    rows = sorted(by_target.values(), key=lambda row: (row.started_at, row.id))
    problems = tuple(
        RunProblem(row.target or "all", row.status, row.error)
        for row in rows
        if row.error and row.status != "ok"
    )
    finished = [row.finished_at for row in rows if row.finished_at is not None]
    return LastRun(
        status=aggregate_status([row.status for row in rows]),
        started_at=rows[0].started_at,
        finished_at=max(finished) if finished else None,
        targets=len(rows),
        fetched=sum(row.fetched for row in rows),
        new=sum(row.new for row in rows),
        updated=sum(row.updated for row in rows),
        problems=problems,
    )


def source_card(
    session: Session,
    connector: type[BaseConnector],
    settings: Settings,
    secrets: dict[str, str],
    contact_email: str | None,
    now: datetime,
) -> SourceCard:
    """The card for one connector."""
    per_day, per_month = effective_budget(connector, settings)
    budget = load_budget(session, connector.id, per_day=per_day, per_month=per_month, now=now)
    until = cooldown_until(session, connector.id)
    policy = connector.policy
    return SourceCard(
        id=connector.id,
        name=policy.display_name,
        kind=connector.kind,
        kind_label=KIND_LABELS.get(connector.kind, connector.kind),
        tier=connector.tier,
        attribution_url=policy.attribution_url,
        good_for=policy.good_for,
        enabled=source_enabled(session, connector),
        missing=tuple(missing_requirements(connector, secrets, contact_email)),
        signup_url=policy.signup_url,
        last_run=last_run(session, connector.id),
        budget_day=per_day,
        budget_day_left=budget.remaining_day,
        budget_month=per_month,
        budget_month_left=budget.remaining_month,
        cooldown_until=until if until is not None and until > now else None,
        hosts=policy.hosts,
    )


def source_cards(
    session: Session, settings: Settings, secrets: dict[str, str], contact_email: str | None, now: datetime
) -> list[SourceCard]:
    """Cards for every registered connector, in registry order."""
    return [source_card(session, cls, settings, secrets, contact_email, now) for cls in REGISTRY.values()]


def overall_status(session: Session) -> tuple[str, datetime | None]:
    """The header dot: the status of the most recent refresh across all sources."""
    latest = session.scalar(select(func.max(SourceRun.started_at)))
    if latest is None:
        return "never", None
    statuses = list(
        session.scalars(select(SourceRun.status).where(SourceRun.started_at >= latest - BATCH_WINDOW))
    )
    return aggregate_status(statuses), latest
