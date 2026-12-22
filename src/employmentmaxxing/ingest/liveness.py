"""Is a job still open? (FR-501, FR-502, FR-504)

- **Company boards (FR-501).** After a successful fetch that read the *whole* board, every open
  posting of that board that wasn't in it gets a miss; two misses in a row close it. A failed
  fetch counts nothing. Boards read only in part (Workday keyword searches, page caps) can't prove
  absence, so there a posting closes only after `stale_after_days` without being seen.
- **Everything else (FR-502).** A job with no live board posting goes `stale` after
  `stale_after_days` unseen (and back to `open` when seen again). A tier-1 closing date
  (JSON-LD `validThrough`, USAJOBS `ApplicationCloseDate`) in the past closes it, and moving that
  date into the future opens it again. A board posting is live while the board is still read: one
  unseen for `stale_after_days` (the board is gone, or no longer watched) vouches for nothing (P-060).
- **Saved and applied jobs (FR-504).** Once a day, jobs you saved or applied to that no company
  board vouches for get their link checked (SSRF-guarded GET, at most 5 redirects): 404/410, a
  redirect to a home or search page, or a closure phrase a visitor can read closes them. If their
  source goes on listing them, the link is checked once more, and a working page opens them again
  (P-059). LinkedIn is never fetched.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import SplitResult, parse_qsl, urlsplit

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import REGISTRY, tier_of
from employmentmaxxing.db.models import Application, Company, Job, JobEvent, Posting, UserJobState
from employmentmaxxing.errors import BlockedURL, SourceError
from employmentmaxxing.ingest.html_scan import visible_text
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.ssrf import FetchedPage, Resolver, default_resolver, safe_fetch
from employmentmaxxing.ingest.store import ATS_SOURCES
from employmentmaxxing.logging import get_logger
from employmentmaxxing.scoring.service import COMPLETE_FETCH_KEY, on_company_site

log = get_logger(__name__)

MISSES_TO_CLOSE = 2
URL_CHECK_EVERY = timedelta(days=1)
CLOSE_DATE_SOURCES = frozenset({"jsonld", "usajobs"})
COMPANY_SITES = frozenset(source_id for source_id in REGISTRY if tier_of(source_id) == 1)
OFF_THE_BOARD = "no longer on the company's job board"
DATE_PASSED = "the closing date has passed"
SKIP_URL_HOSTS = ("linkedin.com",)
CLOSURE_PHRASES = (
    "no longer accepting applications",
    "position has been filled",
    "job not found",
    "this job has expired",
    "job has expired",
    "this position is no longer available",
    "this job is no longer available",
    "posting has been closed",
)
GENERIC_PATHS = frozenset(
    {
        "",
        "/",
        "/jobs",
        "/careers",
        "/career",
        "/search",
        "/jobs/search",
        "/careers/search",
        "/job-search",
        "/en",
        "/en-us",
    }
)


@dataclass(frozen=True)
class LinkCheck:
    """One look at a job's page. `answered` is False when it proves nothing either way."""

    job_id: int
    answered: bool = False
    gone: str | None = None  # why the job is gone, or None


@dataclass
class LivenessStats:
    """What a liveness step changed."""

    missed: int = 0
    closed_postings: int = 0
    closed_jobs: int = 0
    stale_jobs: int = 0
    reopened_jobs: int = 0
    touched: set[int] = field(default_factory=set)


def close_job(session: Session, job: Job, now: datetime, reason: str) -> None:
    """Mark a job closed with a timeline event."""
    if job.status == "closed":
        return
    job.status, job.closed_at, job.updated_at = "closed", now, now
    session.add(JobEvent(job_id=job.id, kind="closed", at=now, detail={"reason": reason}))


def _reopen(session: Session, job: Job, now: datetime, stats: LivenessStats) -> None:
    job.status, job.closed_at, job.updated_at = "open", None, now
    session.add(JobEvent(job_id=job.id, kind="reopened", at=now, detail={}))
    stats.reopened_jobs += 1
    stats.touched.add(job.id)


def _last_closure(session: Session, job: Job) -> JobEvent | None:
    """The event that says why a closed job was closed."""
    return session.scalar(
        select(JobEvent)
        .where(JobEvent.job_id == job.id, JobEvent.kind == "closed")
        .order_by(JobEvent.id.desc())
        .limit(1)
    )


def _link_closure(session: Session, job: Job) -> JobEvent | None:
    """The event, if it was a link check that closed the job."""
    event = _last_closure(session, job)
    reason = event.detail.get("reason") if event is not None else None
    return event if reason and reason not in (OFF_THE_BOARD, DATE_PASSED) else None


def _live_board(cutoff: datetime) -> Select[int]:
    """Jobs a company board vouches for: listed when it was last read, and read since `cutoff`."""
    return select(Posting.job_id).where(
        Posting.source.in_(ATS_SOURCES), Posting.closed_at.is_(None), Posting.last_seen_at >= cutoff
    )


def refresh_job_status(
    session: Session, job: Job, now: datetime, stats: LivenessStats, stale_after: timedelta
) -> None:
    """After postings close: a job whose company-board postings are all closed is closed."""
    postings = list(session.scalars(select(Posting).where(Posting.job_id == job.id)))
    board = [p for p in postings if p.source in ATS_SOURCES]
    job.verified = any(on_company_site(p, now - stale_after) for p in postings)
    if board and all(p.closed_at is not None for p in board) and job.status != "closed":
        close_job(session, job, now, OFF_THE_BOARD)
        stats.closed_jobs += 1
    stats.touched.add(job.id)


def record_board_fetch(
    session: Session,
    *,
    source: str,
    company: Company,
    seen_ids: Collection[str],
    now: datetime,
    complete: bool,
    stale_after: timedelta,
) -> LivenessStats:
    """FR-501 after one successful board fetch. The caller commits."""
    stats = LivenessStats()
    if source not in ATS_SOURCES:
        return stats
    open_postings = session.scalars(
        select(Posting).where(
            Posting.source == source, Posting.company_id == company.id, Posting.closed_at.is_(None)
        )
    )
    jobs: set[int] = set()
    for posting in open_postings:
        if posting.source_job_id in seen_ids:
            continue
        if complete:
            posting.missing_count += 1
            stats.missed += 1
            if posting.missing_count >= MISSES_TO_CLOSE:
                posting.closed_at = now
        elif posting.last_seen_at < now - stale_after:
            posting.missing_count = max(posting.missing_count, MISSES_TO_CLOSE)
            posting.closed_at = now
        if posting.closed_at is not None:
            stats.closed_postings += 1
        jobs.add(posting.job_id)
    for job_id in jobs:
        job = session.get(Job, job_id)
        if job is not None:
            refresh_job_status(session, job, now, stats, stale_after)
    if complete:
        company.ats_meta = {**(company.ats_meta or {}), COMPLETE_FETCH_KEY: now.isoformat()}
    return stats


def sweep(session: Session, now: datetime, stale_after: timedelta) -> LivenessStats:
    """FR-502 for jobs no company board vouches for: closing dates, stale, and back to open. Also
    takes back "on the company's site" from jobs nobody has seen there for `stale_after`."""
    stats = LivenessStats()
    cutoff = now - stale_after
    over = _closing_date_over(now)
    no_board = Job.id.not_in(_live_board(cutoff))
    for job in session.scalars(
        select(Job).where(Job.status.in_(("open", "stale")), no_board, Job.id.in_(over)).order_by(Job.id)
    ):
        close_job(session, job, now, DATE_PASSED)
        stats.closed_jobs += 1
        stats.touched.add(job.id)
    unseen = (Job.status == "open") & (Job.last_seen_at < cutoff)
    seen_again = (Job.status == "stale") & (Job.last_seen_at >= cutoff)
    for job in session.scalars(select(Job).where(unseen | seen_again, no_board).order_by(Job.id)):
        if job.status == "open":
            job.status = "stale"
            stats.stale_jobs += 1
        else:
            job.status = "open"
            stats.reopened_jobs += 1
        job.updated_at = now
        stats.touched.add(job.id)
    still_listed = session.scalars(
        select(Job).where(
            Job.status == "closed",
            Job.last_seen_at > Job.closed_at,
            Job.last_seen_at >= cutoff,
            Job.id.not_in(over),
        )
    )
    for job in still_listed:  # P-059: the employer moved the closing date, or took it away
        event = _last_closure(session, job)
        if event is not None and event.detail.get("reason") == DATE_PASSED:
            _reopen(session, job, now, stats)
    on_site = select(Posting.job_id).where(
        Posting.source.in_(COMPANY_SITES), Posting.closed_at.is_(None), Posting.last_seen_at >= cutoff
    )
    for job in session.scalars(
        select(Job).where(Job.verified.is_(True), Job.status != "closed", Job.id.not_in(on_site))
    ):
        job.verified = False
        stats.touched.add(job.id)
    return stats


def _closing_date_over(now: datetime) -> Select[int]:
    """Jobs whose employer gave a closing date (the latest, if several), and it's past."""
    return (
        select(Posting.job_id)
        .where(Posting.source.in_(CLOSE_DATE_SOURCES), Posting.valid_through.is_not(None))
        .group_by(Posting.job_id)
        .having(func.max(Posting.valid_through) < now)
    )


def _same_place(start: SplitResult, end: SplitResult) -> bool:
    """The same path, with every part of the query still there: only the host or scheme moved, as
    in acme.com/careers?gh_jid=4567 to www.acme.com/careers?gh_jid=4567 (P-058)."""
    if start.path.rstrip("/").lower() != end.path.rstrip("/").lower():
        return False
    asked = {
        pair for pair in parse_qsl(start.query, keep_blank_values=True) if not pair[0].startswith("utm_")
    }
    return asked <= set(parse_qsl(end.query, keep_blank_values=True))


def closure_reason(original_url: str, page: FetchedPage) -> str | None:
    """Why a fetched job page means the job is gone, or None if it looks alive."""
    if page.status in (404, 410):
        return f"the job page answered HTTP {page.status}"
    start, end = urlsplit(original_url), urlsplit(page.url)
    if not _same_place(start, end) and end.path.rstrip("/").lower() in GENERIC_PATHS:
        return "the job link now redirects to a general page"
    text = visible_text(page.text).lower()
    phrase = next((p for p in CLOSURE_PHRASES if p in text), None)
    return f'the page says "{phrase}"' if phrase else None


def _check_url(job: Job, postings: list[Posting]) -> str | None:
    canonical = next(
        (p for p in postings if p.id == job.canonical_posting_id), postings[0] if postings else None
    )
    if canonical is None:
        return None
    url = canonical.direct_url or canonical.url
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:  # "http://[oops": nothing to fetch
        return None
    if not url or any(host == h or host.endswith("." + h) for h in SKIP_URL_HOSTS):
        return None
    return url


def url_check_candidates(session: Session, now: datetime, stale_after: timedelta) -> list[tuple[int, str]]:
    """(job id, URL) for saved/applied jobs not backed by a live board posting, due a check today.
    A job an earlier check closed is due one more if its source has listed it since."""
    interested = (
        select(UserJobState.job_id)
        .where(UserJobState.state == "saved")
        .union(select(Application.job_id).where(Application.job_id.is_not(None)))
    )
    jobs = session.scalars(
        select(Job).where(
            Job.id.in_(interested),
            (Job.status != "closed") | (Job.last_seen_at > Job.closed_at),
            Job.id.not_in(_live_board(now - stale_after)),
            (Job.url_checked_at.is_(None)) | (Job.url_checked_at <= now - URL_CHECK_EVERY),
        )
    )
    found = []
    for job in jobs:
        if job.status == "closed":
            event = _link_closure(session, job)
            if event is None or event.detail.get("checked_again"):
                continue
        url = _check_url(job, list(session.scalars(select(Posting).where(Posting.job_id == job.id))))
        if url:
            found.append((job.id, url))
    return found


async def probe_urls(
    http: HttpClient, items: list[tuple[int, str]], resolver: Resolver = default_resolver
) -> list[LinkCheck]:
    """FR-504: look at each job link once (one at a time, 1 s apart per host)."""
    checks: list[LinkCheck] = []
    for job_id, url in items:
        try:
            checks.append(await _probe(http, job_id, url, resolver))
        except (BlockedURL, SourceError) as exc:
            log.info("job link check failed; status unchanged", extra={"job_id": job_id, "problem": str(exc)})
            checks.append(LinkCheck(job_id))
        except Exception:  # P-057: one odd page mustn't end the nightly pass
            log.exception("job link check failed; status unchanged", extra={"job_id": job_id})
            checks.append(LinkCheck(job_id))
    return checks


async def _probe(http: HttpClient, job_id: int, url: str, resolver: Resolver) -> LinkCheck:
    limiter = http.limiter(urlsplit(url).hostname or "", 1, 1.0)
    await limiter.acquire(http.sleep, http.monotonic)
    try:
        page = await safe_fetch(http, url, resolver=resolver)
    finally:
        limiter.release()
    gone = closure_reason(url, page)
    return LinkCheck(job_id, answered=gone is not None or page.status == 200, gone=gone)


def apply_url_results(session: Session, checks: list[LinkCheck], now: datetime) -> LivenessStats:
    """Record the checks, close the jobs that are gone, and open again those a second look found
    working. The caller commits."""
    stats = LivenessStats()
    for check in checks:
        job = session.get(Job, check.job_id)
        if job is None:  # pragma: no cover - deleted while checking
            continue
        job.url_checked_at = now
        if not check.answered:
            continue
        if job.status != "closed":
            if check.gone:
                close_job(session, job, now, check.gone)
                stats.closed_jobs += 1
                stats.touched.add(job.id)
            continue
        event = _link_closure(session, job)
        if event is None:  # closed for another reason since the link was picked
            continue
        if check.gone:
            event.detail = {**event.detail, "checked_again": now.isoformat()}
        else:
            _reopen(session, job, now, stats)
    return stats
