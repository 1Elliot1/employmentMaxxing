"""One source x target run: what came of it, and writing that down.

Each run's postings are written in a single transaction (NFR-REL-1), together with the board's
liveness, the company's check status, any cooldown and the `source_run` row.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from employmentmaxxing.connectors.base import FetchTarget
from employmentmaxxing.db.models import Company, Setting, SourceRun
from employmentmaxxing.domain import NormalizedPosting
from employmentmaxxing.ingest.liveness import record_board_fetch
from employmentmaxxing.ingest.store import ATS_SOURCES, Ingestor
from employmentmaxxing.maintenance import MaintenanceReport
from employmentmaxxing.match.ats_urls import AtsBoard
from employmentmaxxing.runtime import AppContext

COOLDOWN_KEY = "cooldown:{source}"
DEFAULT_COOLDOWN = timedelta(hours=1)
MAX_COOLDOWN = timedelta(days=31)  # no source means longer than its monthly limit


@dataclass
class RunResult:
    """The outcome of one source x target."""

    source: str
    target: str
    status: str
    fetched: int = 0
    new: int = 0
    updated: int = 0
    closed: int = 0
    error: str | None = None
    http_calls: int = 0
    not_found: bool = False
    cooldown: timedelta | None = None
    persisted: bool = False
    discovered: list[tuple[AtsBoard, str]] = field(default_factory=list)
    touched: set[int] = field(default_factory=set)
    board_company: int | None = None


@dataclass
class RefreshReport:
    """Everything one refresh did."""

    started_at: datetime
    finished_at: datetime | None = None
    runs: list[RunResult] = field(default_factory=list)
    maintenance: MaintenanceReport | None = None
    nightly: MaintenanceReport | None = None

    def by_status(self) -> dict[str, int]:
        """Count of runs per status."""
        counts: dict[str, int] = {}
        for run in self.runs:
            counts[run.status] = counts.get(run.status, 0) + 1
        return counts


def cooldown_for(retry_after_seconds: float | None) -> timedelta:
    """How long to leave a source that asked for a rest alone: what it said, within reason."""
    if not retry_after_seconds or retry_after_seconds <= 0:
        return DEFAULT_COOLDOWN
    return timedelta(seconds=min(retry_after_seconds, MAX_COOLDOWN.total_seconds()))


def unexpected(exc: Exception) -> str:
    """What a run's row says about an error nobody planned for (P-057)."""
    return f"unexpected problem ({type(exc).__name__}); the details are in the log"


def _set_cooldown(session: Session, source: str, until: datetime) -> None:
    key = COOLDOWN_KEY.format(source=source)
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=until.isoformat()))
    else:
        row.value = until.isoformat()


def store_run(
    ctx: AppContext,
    target: FetchTarget,
    result: RunResult,
    postings: list[NormalizedPosting],
    started: datetime,
    *,
    meta_updates: Mapping[str, Any] | None = None,
    complete: bool = True,
) -> None:
    """One transaction: postings, board liveness, company check status, cooldown, source_run row.
    What a run read before it was cut short is stored too, and closes nothing (`whole` is false)."""
    now = ctx.clock.now()
    stale_after = timedelta(days=ctx.settings.stale_after_days)
    whole = complete and result.status == "ok"
    with ctx.session_factory() as session, session.begin():
        company = session.get(Company, target.company_id) if target.company_id else None
        if result.status in ("ok", "partial") or postings:  # P-174: cut short, but this much was read
            stats = Ingestor(session, now).ingest(result.source, company, postings, complete=whole)
            result.new, result.updated = stats.new_postings, stats.updated_postings
            result.discovered = stats.discovered
            result.touched = set(stats.job_ids)
            if company is not None and result.source in ATS_SOURCES:
                live = record_board_fetch(
                    session,
                    source=result.source,
                    company=company,
                    seen_ids=stats.seen_ids,
                    now=now,
                    complete=whole,
                    stale_after=stale_after,
                )
                result.closed = live.closed_postings
                result.touched |= live.touched
                result.board_company = company.id
        if company is not None:
            company.last_checked_at = now
            company.last_check_status = "not_found" if result.not_found else result.status
            if meta_updates:
                company.ats_meta = {**company.ats_meta, **meta_updates}
        if result.cooldown is not None:
            _set_cooldown(session, result.source, now + result.cooldown)
        session.add(
            SourceRun(
                source=result.source,
                target=target.key,
                started_at=started,
                finished_at=now,
                status=result.status,
                fetched=result.fetched,
                new=result.new,
                updated=result.updated,
                closed=result.closed,
                error=result.error,
                http_calls=result.http_calls,
            )
        )
    result.persisted = True
