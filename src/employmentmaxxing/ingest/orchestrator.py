"""Refresh: run every enabled connector against its targets (FR-201, FR-202, FR-204).

Failure isolation: each target runs on its own, and its outcome becomes one `source_run` row
(`ok`, `partial`, `failed`, `rate_limited` or `skipped`). One source failing never stops the rest.
Each target's postings are written in a single transaction (NFR-REL-1).
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.companies import register_discovered
from employmentmaxxing.connectors.base import BaseConnector, FetchContext, FetchTarget
from employmentmaxxing.connectors.plugins.jobspy_adapter import JobSpySiteConnector
from employmentmaxxing.connectors.plugins.scraper_policy import block_reason as scraper_block_reason
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import Company, Setting, SourceRun
from employmentmaxxing.domain import NormalizedPosting
from employmentmaxxing.errors import BlockedURL, BudgetExhausted, NotFound, RateLimited, SourceError
from employmentmaxxing.ingest.budget import Budget, load_budget, save_budget
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.liveness import record_board_fetch
from employmentmaxxing.ingest.policy import (
    effective_budget,
    is_budgeted,
    missing_requirements,
    rotate,
    rotation_start,
    save_rotation,
    source_secrets,
    too_soon,
)
from employmentmaxxing.ingest.ssrf import Resolver, default_resolver
from employmentmaxxing.ingest.store import ATS_SOURCES, Ingestor
from employmentmaxxing.logging import get_logger
from employmentmaxxing.maintenance import MaintenanceReport, after_refresh, nightly_due, run_nightly
from employmentmaxxing.match.ats_urls import AtsBoard
from employmentmaxxing.normalize.titles import normalize_title
from employmentmaxxing.profiles import RoleProfile, load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import record_full_refresh

log = get_logger(__name__)

DEFAULT_WINDOW = timedelta(days=14)
DEFAULT_COOLDOWN = timedelta(hours=1)
NOT_FOUND_RETRY = timedelta(days=7)
MAX_CONCURRENT_TARGETS = 16
MAX_SEARCH_TERMS = 10
COOLDOWN_KEY = "cooldown:{source}"
ENABLED_KEY = "source_enabled:{source}"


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


class ProgressListener(Protocol):
    """Receives refresh progress (the UI polls a listener's state, FR-207)."""

    def planned(self, source: str, targets: int) -> None:
        """A source is about to run this many targets."""

    def finished(self, run: RunResult) -> None:
        """One target finished (or was skipped)."""


def source_enabled(session: Session, connector: type[BaseConnector]) -> bool:
    """A source's on/off switch (Settings), defaulting to its policy."""
    row = session.get(Setting, ENABLED_KEY.format(source=connector.id))
    return bool(row.value) if row is not None else connector.policy.default_enabled


def set_source_enabled(session: Session, source: str, enabled: bool) -> None:
    """Turn a source on or off (caller commits)."""
    key = ENABLED_KEY.format(source=source)
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=enabled))
    else:
        row.value = enabled


def cooldown_until(session: Session, source: str) -> datetime | None:
    """When a rate-limited source may be called again, if it is cooling down."""
    row = session.get(Setting, COOLDOWN_KEY.format(source=source))
    if row is None or not row.value:
        return None
    return datetime.fromisoformat(str(row.value))


def _set_cooldown(session: Session, source: str, until: datetime) -> None:
    key = COOLDOWN_KEY.format(source=source)
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=until.isoformat()))
    else:
        row.value = until.isoformat()


class Orchestrator:
    """Runs refreshes for one AppContext. Pass `http` (with a mock transport) in tests."""

    def __init__(
        self,
        ctx: AppContext,
        http: HttpClient | None = None,
        *,
        connectors: Mapping[str, type[BaseConnector]] | None = None,
        max_concurrent_targets: int = MAX_CONCURRENT_TARGETS,
        resolver: Resolver | None = None,
        listener: ProgressListener | None = None,
    ) -> None:
        self.ctx = ctx
        self.listener = listener
        self._own_http = http is None
        self.http = http or HttpClient(user_agent=ctx.user_agent, clock=ctx.clock)
        self.connectors = dict(connectors or REGISTRY)
        self._targets = asyncio.Semaphore(max_concurrent_targets)
        self._db_lock = asyncio.Lock()
        self._stopped: set[str] = set()
        self.resolver = resolver
        self.profiles: tuple[RoleProfile, ...] = ()
        self._detail_terms: tuple[str, ...] = ()
        self._search_terms: tuple[str, ...] = ()
        self._rotation: dict[str, tuple[int, int]] = {}
        # Scraper sites run one query at a time, so a block stops the queries still waiting (SPEC 11).
        self._serial: dict[str, asyncio.Lock] = {}

    async def aclose(self) -> None:
        """Close the HTTP client if this orchestrator created it."""
        if self._own_http:
            await self.http.aclose()

    async def refresh(
        self,
        *,
        sources: Collection[str] | None = None,
        company: str | None = None,
        company_ids: Collection[int] | None = None,
        profile: str | None = None,
        maintenance: bool = True,
    ) -> RefreshReport:
        """Run every enabled (or the named) sources.

        `company` limits the run to ATS boards of one company (slug or name), and `company_ids` to
        the boards of these watched companies (P-046: fetched as soon as they're watched); `profile`
        limits keyword sources to one role profile's queries.
        """
        boards_only = bool(company) or company_ids is not None
        now = self.ctx.clock.now()
        report = RefreshReport(started_at=now)
        jobs: list[asyncio.Task[RunResult]] = []
        budgets: dict[str, Budget] = {}
        self._load_profiles(profile)
        with self.ctx.session_factory() as session:
            for source_id, cls in self.connectors.items():
                if sources is not None and source_id not in sources:
                    continue
                if sources is None and not source_enabled(session, cls):
                    continue
                if (boards_only and cls.kind != "ats") or (profile and cls.kind == "ats"):
                    continue
                missing = missing_requirements(cls, self.ctx.secrets, self.ctx.contact_email)
                if missing:
                    if sources is not None:  # asked for by name: say why nothing happened
                        self._skip(report, source_id, "*", f"needs {' and '.join(missing)} (see Setup)")
                    continue
                until = cooldown_until(session, source_id)
                if until is not None and until > now:
                    self._skip(report, source_id, "*", f"rate limited until {until.isoformat()}")
                    continue
                if issubclass(cls, JobSpySiteConnector):  # the opt-in plugin's own rules (SPEC section 11)
                    blocked = scraper_block_reason(session, source_id, self.ctx.settings, now)
                    if blocked:
                        self._skip(report, source_id, "*", blocked)
                        continue
                per_day, per_month = effective_budget(cls, self.ctx.settings)
                budgets[source_id] = load_budget(
                    session, source_id, per_day=per_day, per_month=per_month, now=now
                )
                targets = self._targets_for(session, cls, company, now, company_ids)
                if company_ids is not None and not targets:
                    continue  # none of these companies use this system: don't list it in the progress
                if is_budgeted(cls, self.ctx.settings) and cls.kind != "ats":
                    start = rotation_start(session, source_id, len(targets))
                    self._rotation[source_id] = (start, len(targets))
                    targets = rotate(targets, start)
                if self.listener is not None:
                    self.listener.planned(source_id, len(targets))
                for target, skip_reason in targets:
                    reason = skip_reason or too_soon(session, cls, target.key, now)
                    if reason:
                        self._skip(report, source_id, target.key, reason)
                        continue
                    jobs.append(asyncio.create_task(self._run_target(cls(), target, budgets[source_id])))
        report.runs.extend(await asyncio.gather(*jobs))
        report.runs.extend(await self._discover(report.runs, budgets, sources))
        await self._persist(report, budgets)
        if maintenance:
            await self._maintain(report)
        report.finished_at = self.ctx.clock.now()
        if sources is None and company is None and company_ids is None and profile is None:
            await self._record_full_refresh(report.finished_at)
        log.info("refresh finished", extra={"runs": len(report.runs), "by_status": report.by_status()})
        return report

    def _skip(self, report: RefreshReport, source: str, target: str, reason: str) -> None:
        run = RunResult(source, target, "skipped", error=reason)
        report.runs.append(run)
        if self.listener is not None:
            self.listener.finished(run)

    def _targets_for(
        self,
        session: Session,
        cls: type[BaseConnector],
        company: str | None,
        now: datetime,
        company_ids: Collection[int] | None = None,
    ) -> list[tuple[FetchTarget, str | None]]:
        """Watched company boards for ATS connectors; profile-derived queries for the rest."""
        if cls.kind != "ats":
            return [(target, None) for target in cls().query_targets(self.profiles)]
        query = select(Company).where(
            Company.ats_type == cls.id, Company.watched.is_(True), Company.ignored.is_(False)
        )
        if company_ids is not None:
            query = query.where(Company.id.in_(list(company_ids)))
        targets: list[tuple[FetchTarget, str | None]] = []
        for row in session.scalars(query.order_by(Company.id)):
            if not row.ats_slug:
                continue
            if company and company.lower() not in {row.ats_slug.lower(), row.name.lower()}:
                continue
            target = FetchTarget.board(
                row.ats_slug, company_id=row.id, company_name=row.name, meta=row.ats_meta
            )
            recently_missing = (
                row.last_check_status == "not_found"
                and row.last_checked_at is not None
                and now - row.last_checked_at < NOT_FOUND_RETRY
            )
            targets.append(
                (target, "board not found recently; retrying after 7 days" if recently_missing else None)
            )
        return targets

    async def _run_target(self, connector: BaseConnector, target: FetchTarget, budget: Budget) -> RunResult:
        if connector.kind != "scraper":
            return await self._run_target_now(connector, target, budget)
        lock = self._serial.setdefault(connector.id, asyncio.Lock())
        async with lock:
            return await self._run_target_now(connector, target, budget)

    async def _run_target_now(
        self, connector: BaseConnector, target: FetchTarget, budget: Budget
    ) -> RunResult:
        async with self._targets:
            started = self.ctx.clock.now()
            if connector.id in self._stopped:
                return RunResult(
                    connector.id, target.key, "skipped", error="source rate limited earlier in this refresh"
                )
            http = self.http.for_source(connector.id, connector.policy, budget)
            fetch_ctx = FetchContext(
                http=http,
                budget=budget,
                clock=self.ctx.clock,
                logger=log,
                window_start=started - DEFAULT_WINDOW,
                detail_terms=self._detail_terms,
                search_terms=self._search_terms,
                resolver=self.resolver,
                secrets=source_secrets(type(connector), self.ctx.secrets),
                contact_email=self.ctx.contact_email,
            )
            result = RunResult(connector.id, target.key, "ok")
            postings: list[NormalizedPosting] = []
            failures = 0
            try:
                async for raw in connector.fetch(target, fetch_ctx):
                    result.fetched += 1
                    try:
                        postings.append(connector.normalize(raw, started))
                    except (KeyError, TypeError, ValueError) as exc:
                        failures += 1
                        log.warning(
                            "could not read an item", extra={"source": connector.id, "error": str(exc)}
                        )
            except NotFound as exc:
                result.status, result.error, result.not_found = "failed", str(exc), True
            except RateLimited as exc:
                result.status, result.error = "rate_limited", str(exc)
                wait = exc.retry_after_seconds
                result.cooldown = timedelta(seconds=wait) if wait and wait > 0 else DEFAULT_COOLDOWN
                self._stopped.add(connector.id)
            except BudgetExhausted as exc:
                result.status, result.error = "skipped", f"budget: {exc}"
            except (SourceError, BlockedURL) as exc:
                result.status, result.error = "failed", str(exc)
            result.http_calls = http.calls
            if result.status == "ok" and failures:
                result.status = "partial"
                result.error = f"{failures} item(s) could not be read"
            async with self._db_lock:
                await asyncio.to_thread(
                    self._write,
                    connector,
                    target,
                    result,
                    postings,
                    fetch_ctx.meta_updates,
                    started,
                    fetch_ctx.complete,
                )
            if self.listener is not None:
                self.listener.finished(result)
            return result

    def _write(
        self,
        connector: BaseConnector,
        target: FetchTarget,
        result: RunResult,
        postings: list[NormalizedPosting],
        meta_updates: dict[str, Any],
        started: datetime,
        complete: bool = True,
    ) -> None:
        """One transaction: postings, board liveness, company check status, source_run row."""
        now = self.ctx.clock.now()
        with self.ctx.session_factory() as session, session.begin():
            company = session.get(Company, target.company_id) if target.company_id else None
            if result.status in ("ok", "partial"):
                stats = Ingestor(session, now).ingest(connector.id, company, postings)
                result.new, result.updated = stats.new_postings, stats.updated_postings
                result.discovered = stats.discovered
                result.touched = set(stats.job_ids)
                if company is not None and connector.id in ATS_SOURCES:
                    live = record_board_fetch(
                        session,
                        source=connector.id,
                        company=company,
                        seen_ids=stats.seen_ids,
                        now=now,
                        complete=complete and result.status == "ok",
                        stale_after=timedelta(days=self.ctx.settings.stale_after_days),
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
                _set_cooldown(session, connector.id, now + result.cooldown)
            session.add(
                SourceRun(
                    source=connector.id,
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

    def _load_profiles(self, only: str | None = None) -> None:
        """Enabled profiles shape what gets fetched (FR-205) and which details are worth a request."""
        result = load_profiles(self.ctx.paths)
        self.profiles = tuple(p for p in result.profiles if p.enabled and (only is None or p.id == only))
        detail: dict[str, None] = {}
        search: dict[str, None] = {}
        for profile in self.profiles:
            for term in profile.title_any:
                detail[normalize_title(term)] = None
            terms = profile.sources.get("workday_search_terms") or list(profile.title_any[:5])
            for term in terms:
                search[str(term)] = None
        self._detail_terms = tuple(t for t in detail if t)
        self._search_terms = tuple(list(search)[:MAX_SEARCH_TERMS])

    async def _discover(
        self, runs: list[RunResult], budgets: dict[str, Budget], sources: Collection[str] | None
    ) -> list[RunResult]:
        """FR-303/304: record boards linked from other sources; fetch new watched ones right away."""
        found = [(board, name, run.source) for run in runs for board, name in run.discovered]
        if not found:
            return []
        settings = self.ctx.settings
        now = self.ctx.clock.now()
        to_fetch: dict[int, tuple[str, FetchTarget]] = {}
        with self.ctx.session_factory() as session, session.begin():
            for board, name, source in found:
                company, fetch_now = register_discovered(session, board, name, source, settings, now)
                if fetch_now and company.ats_slug and company.ats_type:
                    target = FetchTarget.board(
                        company.ats_slug,
                        company_id=company.id,
                        company_name=company.name,
                        meta=company.ats_meta,
                    )
                    to_fetch[company.id] = (company.ats_type, target)
        tasks = []
        planned: dict[str, int] = {}
        for ats, target in to_fetch.values():
            cls = self.connectors.get(ats)
            if cls is None or ats in self._stopped:
                continue
            per_day, per_month = effective_budget(cls, self.ctx.settings)
            budget = budgets.setdefault(cls.id, Budget(cls.id, per_day=per_day, per_month=per_month))
            planned[cls.id] = planned.get(cls.id, 0) + 1
            tasks.append(asyncio.create_task(self._run_target(cls(), target, budget)))
        if self.listener is not None:  # P-042: the status counts these boards before they finish
            for source_id, count in planned.items():
                self.listener.planned(source_id, count)
        log.info("discovered companies", extra={"boards": len(found), "fetching": len(tasks)})
        return list(await asyncio.gather(*tasks))

    async def _maintain(self, report: RefreshReport) -> None:
        """Sweep and rescore what this refresh touched; run the nightly pass when it's due."""
        touched = {job_id for run in report.runs for job_id in run.touched}
        boards = {run.board_company for run in report.runs if run.board_company is not None}
        async with self._db_lock:
            report.maintenance = await asyncio.to_thread(after_refresh, self.ctx, touched, boards)
            with self.ctx.session_factory() as session:
                due = nightly_due(session, self.ctx.clock.now())
        if due:
            report.nightly = await run_nightly(self.ctx, self.http, self.resolver or default_resolver)

    async def _record_full_refresh(self, finished_at: datetime) -> None:
        """The scheduler counts the next refresh from here (FR-208)."""

        def write() -> None:
            with self.ctx.session_factory() as session, session.begin():
                record_full_refresh(session, finished_at)

        async with self._db_lock:
            await asyncio.to_thread(write)

    async def _persist(self, report: RefreshReport, budgets: Mapping[str, Budget]) -> None:
        now = self.ctx.clock.now()

        def write() -> None:
            with self.ctx.session_factory() as session, session.begin():
                for budget in budgets.values():
                    save_budget(session, budget, now)
                for source, (start, count) in self._rotation.items():
                    attempted = sum(
                        1
                        for run in report.runs
                        if run.source == source and not (run.error or "").startswith("budget")
                    )
                    save_rotation(session, source, start, attempted, count)
                for run in report.runs:
                    if not run.persisted:
                        session.add(
                            SourceRun(
                                source=run.source,
                                target=None if run.target == "*" else run.target,
                                started_at=now,
                                finished_at=now,
                                status=run.status,
                                error=run.error,
                            )
                        )
                        run.persisted = True

        async with self._db_lock:
            await asyncio.to_thread(write)
