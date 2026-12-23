"""What the Sources page shows for each connector (FR-1101): state, last run, budget, cooldown."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, func, or_, select, true
from sqlalchemy.orm import Session

from employmentmaxxing.config import Settings
from employmentmaxxing.connectors.base import BaseConnector
from employmentmaxxing.connectors.plugins import scraper_policy
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import Company, SourceRun
from employmentmaxxing.ingest.budget import load_budget
from employmentmaxxing.ingest.cooldown import Rest, resting
from employmentmaxxing.ingest.orchestrator import source_enabled
from employmentmaxxing.ingest.policy import (
    describe_interval,
    effective_budget,
    missing_requirements,
    next_allowed_run,
)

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

    status: str  # ok | partial | failed | rate_limited | refused | skipped
    started_at: datetime
    finished_at: datetime | None
    targets: int
    fetched: int
    new: int
    updated: int
    problems: tuple[RunProblem, ...] = ()
    limited: int = 0
    """Checks skipped because the source's call limit was used up (P-016)."""
    limit_period: str = "day"
    """Which limit ran out: "day" or "month"."""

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
    rest: Rest | None
    """The rest it's having now, if it asked for one or turned the app away (D-121)."""
    hosts: tuple[str, ...] = field(default_factory=tuple)
    watched: int | None = None
    """Watched companies on this job-board system (None for sources that aren't one)."""
    ready_at: datetime | None = None
    """When the source's own minimum gap between runs ends, if that's still ahead (P-055)."""
    min_interval_text: str | None = None
    """That gap in words ("24 hours"), for the card's "Next run"."""

    @property
    def status(self) -> str:
        """The dot color: off, needs_setup, no_companies, never, or the last run's status."""
        if not self.enabled:
            return "off"
        if self.missing:
            return "needs_setup"
        if self.watched == 0:
            return "no_companies"
        if self.rest is not None and self.rest.refused:
            return "refused"  # also when it was adding a company that met the check, not a refresh
        return self.last_run.status if self.last_run else "never"


def aggregate_status(statuses: list[str]) -> str:
    """One status for a batch of target runs."""
    real = [s for s in statuses if s != "skipped"]
    if not real:
        return "skipped"
    for stopped in ("refused", "rate_limited"):
        if stopped in real:
            return stopped
    worked = [s for s in real if s in ("ok", "partial")]
    if len(worked) == len(real):
        return "partial" if "partial" in worked else "ok"
    return "partial" if worked else "failed"


def last_run(session: Session, source: str) -> LastRun | None:
    """The latest batch of runs for a source: each target's most recent run (a retry replaces a failure).
    A refresh that left the whole source out, because it was resting, only counts if there's no other."""
    asked: ColumnElement[bool] = or_(SourceRun.target.is_not(None), SourceRun.status != "skipped")
    latest = session.scalar(select(func.max(SourceRun.started_at)).where(SourceRun.source == source, asked))
    if latest is None:
        asked = true()
        latest = session.scalar(select(func.max(SourceRun.started_at)).where(SourceRun.source == source))
    if latest is None:
        return None
    by_target: dict[str | None, SourceRun] = {}
    for row in session.scalars(
        select(SourceRun)
        .where(SourceRun.source == source, SourceRun.started_at >= latest - BATCH_WINDOW, asked)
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
    limited = [
        row.error or "" for row in rows if row.status == "skipped" and (row.error or "").startswith("budget:")
    ]
    return LastRun(
        status=aggregate_status([row.status for row in rows]),
        started_at=rows[0].started_at,
        finished_at=max(finished) if finished else None,
        targets=len(rows),
        fetched=sum(row.fetched for row in rows),
        new=sum(row.new for row in rows),
        updated=sum(row.updated for row in rows),
        problems=problems,
        limited=len(limited),
        limit_period="month" if any("monthly" in error for error in limited) else "day",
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
        rest=resting(session, connector.id, now),
        hosts=policy.hosts,
        watched=watched_on(session, connector.id) if connector.kind == "ats" else None,
        ready_at=next_allowed_run(session, connector, now),
        min_interval_text=describe_interval(policy.min_interval) if policy.min_interval else None,
    )


def watched_on(session: Session, ats_type: str) -> int:
    """Watched (and not ignored) companies whose board runs on this system: what a refresh checks."""
    return (
        session.scalar(
            select(func.count(Company.id)).where(
                Company.ats_type == ats_type, Company.watched.is_(True), Company.ignored.is_(False)
            )
        )
        or 0
    )


def any_watched(session: Session) -> bool:
    """Whether any company is watched at all (P-024: if not, Sources says so once, not per card)."""
    found = session.scalar(
        select(Company.id).where(Company.watched.is_(True), Company.ignored.is_(False)).limit(1)
    )
    return found is not None


def source_cards(
    session: Session, settings: Settings, secrets: dict[str, str], contact_email: str | None, now: datetime
) -> list[SourceCard]:
    """Cards for every registered connector, in registry order."""
    return [source_card(session, cls, settings, secrets, contact_email, now) for cls in REGISTRY.values()]


def overall_status(session: Session) -> tuple[str, datetime | None]:
    """The header dot: the status of the most recent refresh across all sources. One that turned the
    app away counts as a source that failed; the Sources page says which, and why."""
    latest = session.scalar(select(func.max(SourceRun.started_at)))
    if latest is None:
        return "never", None
    statuses = list(
        session.scalars(select(SourceRun.status).where(SourceRun.started_at >= latest - BATCH_WINDOW))
    )
    return aggregate_status(["failed" if s == "refused" else s for s in statuses]), latest


@dataclass(frozen=True)
class PluginState:
    """The scraper plugin card (FR-1102): installed?, acknowledged?, and the limits it enforces."""

    installed: bool
    acknowledged_at: datetime | None
    interval_hours: float
    notice: str
    limits: tuple[str, ...]

    @property
    def on(self) -> bool:
        """Installed and acknowledged (each site still has its own switch)."""
        return self.installed and self.acknowledged_at is not None


def plugin_state(session: Session, settings: Settings) -> PluginState:
    """What the Sources page says about the scraper plugin."""
    interval = scraper_policy.min_interval(settings).total_seconds() / 3600
    limits = (
        f"At most {scraper_policy.MAX_RESULTS_PER_QUERY} results per site per search.",
        f"At most {scraper_policy.DAILY_RESULTS_CAP} results per site per day.",
        f"Each site runs at most once every {interval:g} hours.",
        "If a site blocks or rate-limits a request, that site pauses for 24 hours.",
        "Full job descriptions aren't fetched one by one (that would multiply requests).",
        "No accounts, passwords, browser cookies or proxy servers, ever.",
    )
    return PluginState(
        installed=scraper_policy.installed(),
        acknowledged_at=scraper_policy.acknowledged_at(session),
        interval_hours=interval,
        notice=scraper_policy.NOTICE,
        limits=limits,
    )
