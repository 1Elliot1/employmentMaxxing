"""Keeping job status and scores current (FR-502, FR-504, FR-505).

- `after_refresh`: stale/closing-date sweep, then rescore every job the refresh touched (and every
  job of a company whose board was just read, since that can confirm or contradict them).
- `run_nightly`: the sweep, the daily link check of saved/applied jobs, and a full rescore (ages
  move jobs between score buckets). A refresh runs it when it's due; the M7 scheduler will too.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Company, Job, Setting
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.liveness import apply_url_results, probe_urls, sweep, url_check_candidates
from employmentmaxxing.ingest.ssrf import Resolver, default_resolver
from employmentmaxxing.logging import get_logger
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scoring.service import rescore_jobs
from employmentmaxxing.scoring.weights import load_weights

log = get_logger(__name__)

NIGHTLY_KEY = "maintenance:nightly_at"
NIGHTLY_EVERY = timedelta(hours=20)


@dataclass
class MaintenanceReport:
    """What a maintenance pass changed."""

    stale: int = 0
    closed: int = 0
    reopened: int = 0
    links_checked: int = 0
    rescored: int = 0
    score_events: int = 0
    weights_error: str | None = None
    touched: set[int] = field(default_factory=set)


def jobs_of_companies(session: Session, company_ids: Collection[int]) -> set[int]:
    """Open jobs of these companies, matched by company key (other sources' rows included)."""
    if not company_ids:
        return set()
    keys = select(Company.company_key).where(Company.id.in_(list(company_ids)))
    owners = select(Company.id).where(Company.company_key.in_(keys))
    return set(session.scalars(select(Job.id).where(Job.company_id.in_(owners), Job.status != "closed")))


def after_refresh(
    ctx: AppContext, touched_jobs: Collection[int], board_companies: Collection[int] = ()
) -> MaintenanceReport:
    """Sweep, then rescore in steps, after a refresh (P-172: other writers get their turn)."""
    now = ctx.clock.now()
    stale_after = timedelta(days=ctx.settings.stale_after_days)
    weights = load_weights(ctx.paths)
    report = MaintenanceReport(weights_error=weights.error)
    with ctx.session_factory() as session:
        swept = sweep(session, now, stale_after)
        session.commit()
        report.stale, report.closed, report.reopened = (
            swept.stale_jobs,
            swept.closed_jobs,
            swept.reopened_jobs,
        )
        ids = set(touched_jobs) | swept.touched | jobs_of_companies(session, board_companies)
        stats = rescore_jobs(
            session, now, weights, ids, tz=ctx.timezone(), stale_after=stale_after, in_steps=True
        )
        report.rescored, report.score_events, report.touched = stats.scored, stats.events, ids
    return report


def nightly_due(session: Session, now: datetime) -> bool:
    """True when the nightly pass hasn't run for about a day."""
    row = session.get(Setting, NIGHTLY_KEY)
    if row is None or not row.value:
        return True
    return now - datetime.fromisoformat(str(row.value)) >= NIGHTLY_EVERY


async def run_nightly(
    ctx: AppContext, http: HttpClient, resolver: Resolver = default_resolver
) -> MaintenanceReport:
    """Sweep, check saved/applied links, rescore everything, and remember when."""
    now = ctx.clock.now()
    stale_after = timedelta(days=ctx.settings.stale_after_days)
    weights = load_weights(ctx.paths)
    report = MaintenanceReport(weights_error=weights.error)
    with ctx.session_factory() as session:
        due = url_check_candidates(session, now, stale_after)
    results = await probe_urls(http, due, resolver)
    with ctx.session_factory() as session:
        swept = sweep(session, now, stale_after)
        checked = apply_url_results(session, results, now)
        session.commit()
        stats = rescore_jobs(session, now, weights, tz=ctx.timezone(), stale_after=stale_after, in_steps=True)
        row = session.get(Setting, NIGHTLY_KEY)
        if row is None:
            session.add(Setting(key=NIGHTLY_KEY, value=now.isoformat()))
        else:
            row.value = now.isoformat()
        session.commit()
    with ctx.engine.connect() as connection:  # refresh the query planner's statistics (NFR-PRF-1)
        connection.exec_driver_sql("PRAGMA optimize")
    report.stale, report.reopened = swept.stale_jobs, swept.reopened_jobs + checked.reopened_jobs
    report.closed = swept.closed_jobs + checked.closed_jobs
    report.links_checked = len(results)
    report.rescored, report.score_events = stats.scored, stats.events
    log.info(
        "nightly maintenance",
        extra={"rescored": report.rescored, "closed": report.closed, "links_checked": report.links_checked},
    )
    return report
