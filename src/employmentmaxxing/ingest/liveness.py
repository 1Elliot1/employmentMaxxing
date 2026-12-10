"""Is a job still open? (FR-501, FR-502, FR-504)

- **Company boards (FR-501).** After a successful fetch that read the *whole* board, every open
  posting of that board that wasn't in it gets a miss; two misses in a row close it. A failed
  fetch counts nothing. Boards read only in part (Workday keyword searches, page caps) can't prove
  absence, so there a posting closes only after `stale_after_days` without being seen.
- **Everything else (FR-502).** A job with no live board posting goes `stale` after
  `stale_after_days` unseen (and back to `open` when seen again). A tier-1 closing date
  (JSON-LD `validThrough`, USAJOBS `ApplicationCloseDate`) in the past closes it.
- **Saved and applied jobs (FR-504).** Once a day, jobs you saved or applied to that no company
  board vouches for get their link checked (SSRF-guarded GET, at most 5 redirects): 404/410, a
  redirect to a home or search page, or a closure phrase closes them. LinkedIn is never fetched.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import tier_of
from employmentmaxxing.db.models import Application, Company, Job, JobEvent, Posting, UserJobState
from employmentmaxxing.errors import BlockedURL, SourceError
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.ssrf import FetchedPage, Resolver, default_resolver, safe_fetch
from employmentmaxxing.ingest.store import ATS_SOURCES
from employmentmaxxing.logging import get_logger
from employmentmaxxing.scoring.service import COMPLETE_FETCH_KEY

log = get_logger(__name__)

MISSES_TO_CLOSE = 2
URL_CHECK_EVERY = timedelta(days=1)
CLOSE_DATE_SOURCES = frozenset({"jsonld", "usajobs"})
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


def refresh_job_status(session: Session, job: Job, now: datetime, stats: LivenessStats) -> None:
    """After postings close: a job whose company-board postings are all closed is closed."""
    postings = list(session.scalars(select(Posting).where(Posting.job_id == job.id)))
    board = [p for p in postings if p.source in ATS_SOURCES]
    job.verified = any(tier_of(p.source) == 1 and p.closed_at is None for p in postings)
    if board and all(p.closed_at is not None for p in board) and job.status != "closed":
        close_job(session, job, now, "no longer on the company's job board")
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
            refresh_job_status(session, job, now, stats)
    if complete:
        company.ats_meta = {**(company.ats_meta or {}), COMPLETE_FETCH_KEY: now.isoformat()}
    return stats


def sweep(session: Session, now: datetime, stale_after: timedelta) -> LivenessStats:
    """FR-502 for jobs no company board vouches for: closing dates, stale, and back to open."""
    stats = LivenessStats()
    cutoff = now - stale_after
    live_board = select(Posting.job_id).where(Posting.source.in_(ATS_SOURCES), Posting.closed_at.is_(None))
    candidates = session.scalars(
        select(Job).where(Job.status.in_(("open", "stale")), Job.id.not_in(live_board)).order_by(Job.id)
    )
    for job in candidates:
        dated: list[datetime] = [
            when
            for when in session.scalars(
                select(Posting.valid_through).where(
                    Posting.job_id == job.id,
                    Posting.source.in_(CLOSE_DATE_SOURCES),
                    Posting.valid_through.is_not(None),
                )
            )
            if when is not None
        ]
        if dated and max(dated) < now:
            close_job(session, job, now, "the closing date has passed")
            stats.closed_jobs += 1
        elif job.status == "open" and job.last_seen_at < cutoff:
            job.status, job.updated_at = "stale", now
            stats.stale_jobs += 1
        elif job.status == "stale" and job.last_seen_at >= cutoff:
            job.status, job.updated_at = "open", now
            stats.reopened_jobs += 1
        else:
            continue
        stats.touched.add(job.id)
    return stats


def closure_reason(original_url: str, page: FetchedPage) -> str | None:
    """Why a fetched job page means the job is gone, or None if it looks alive."""
    if page.status in (404, 410):
        return f"the job page answered HTTP {page.status}"
    start, end = urlsplit(original_url), urlsplit(page.url)
    if end.geturl() != start.geturl() and end.path.rstrip("/").lower() in GENERIC_PATHS:
        return "the job link now redirects to a general page"
    text = re.sub(r"\s+", " ", page.text).lower()
    phrase = next((p for p in CLOSURE_PHRASES if p in text), None)
    return f'the page says "{phrase}"' if phrase else None


def _check_url(job: Job, postings: list[Posting]) -> str | None:
    canonical = next(
        (p for p in postings if p.id == job.canonical_posting_id), postings[0] if postings else None
    )
    if canonical is None:
        return None
    url = canonical.direct_url or canonical.url
    host = (urlsplit(url).hostname or "").lower()
    if not url or any(host == h or host.endswith("." + h) for h in SKIP_URL_HOSTS):
        return None
    return url


def url_check_candidates(session: Session, now: datetime) -> list[tuple[int, str]]:
    """(job id, URL) for saved/applied jobs not backed by a live board posting, due a check today."""
    interested = (
        select(UserJobState.job_id)
        .where(UserJobState.state == "saved")
        .union(select(Application.job_id).where(Application.job_id.is_not(None)))
    )
    live_board = select(Posting.job_id).where(Posting.source.in_(ATS_SOURCES), Posting.closed_at.is_(None))
    jobs = session.scalars(
        select(Job).where(
            Job.id.in_(interested),
            Job.status != "closed",
            Job.id.not_in(live_board),
            (Job.url_checked_at.is_(None)) | (Job.url_checked_at <= now - URL_CHECK_EVERY),
        )
    )
    found = []
    for job in jobs:
        url = _check_url(job, list(session.scalars(select(Posting).where(Posting.job_id == job.id))))
        if url:
            found.append((job.id, url))
    return found


async def probe_urls(
    http: HttpClient, items: list[tuple[int, str]], resolver: Resolver = default_resolver
) -> list[tuple[int, str | None]]:
    """FR-504: fetch each job link once (one at a time, 1 s apart per host); (job id, closure reason)."""
    results: list[tuple[int, str | None]] = []
    for job_id, url in items:
        host = urlsplit(url).hostname or ""
        limiter = http.limiter(host, 1, 1.0)
        await limiter.acquire(http.sleep, http.monotonic)
        try:
            page: FetchedPage | None = await safe_fetch(http, url, resolver=resolver)
        except (BlockedURL, SourceError) as exc:
            log.info("job link check failed; status unchanged", extra={"job_id": job_id, "problem": str(exc)})
            page = None
        finally:
            limiter.release()
        results.append((job_id, closure_reason(url, page) if page is not None else None))
    return results


def apply_url_results(
    session: Session, results: list[tuple[int, str | None]], now: datetime
) -> LivenessStats:
    """Record the checks and close the jobs that are gone. The caller commits."""
    stats = LivenessStats()
    for job_id, reason in results:
        job = session.get(Job, job_id)
        if job is None:  # pragma: no cover - deleted while checking
            continue
        job.url_checked_at = now
        if reason and job.status != "closed":
            close_job(session, job, now, reason)
            stats.closed_jobs += 1
            stats.touched.add(job.id)
    return stats
