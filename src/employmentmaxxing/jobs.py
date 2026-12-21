"""Job detail loading and the user's per-job state: new, seen, saved, dismissed (FR-606, FR-701)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import cache
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import REGISTRY, tier_of
from employmentmaxxing.db.models import Company, Job, JobEvent, Posting, UserJobState
from employmentmaxxing.errors import NotFound
from employmentmaxxing.sources_meta import job_board_ids, source_info
from employmentmaxxing.tracker.service import TrackerConfig, application_for_job, on_job_state, track_job

STATES = ("new", "seen", "saved", "dismissed")
DISMISS_REASONS = {
    "not_relevant": "Not relevant",
    "too_senior": "Too senior",
    "location": "Location",
    "pay": "Pay",
    "company": "Company",
    "looks_fake": "Looks fake",
}


@dataclass
class JobDetail:
    """Everything the job page shows."""

    job: Job
    company: Company | None
    postings: list[Posting]
    events: list[JobEvent]
    state: str
    dismissed_reason: str | None
    company_open_jobs: int

    @property
    def board_url(self) -> str | None:
        """The company's public board (from its ATS connector), if known."""
        company = self.company
        if company is None:
            return None
        cls = REGISTRY.get(company.ats_type or "")
        if cls is not None and company.ats_slug:
            return cls().board_url(company.ats_slug, company.ats_meta) or company.board_url
        return company.board_url

    def _apply_link(self) -> tuple[Posting, str] | None:
        ranked = sorted(self.postings, key=lambda p: (tier_of(p.source), p.closed_at is not None))
        for posting in ranked:
            url = posting.apply_url or posting.direct_url or posting.url
            if url:
                return posting, url
        return None

    @property
    def apply_url(self) -> str | None:
        """FR-702: the tier-1 (employer) URL when there is one, else the best available URL."""
        link = self._apply_link()
        return link[1] if link else None

    @property
    def apply_via(self) -> str | None:
        """The job board's name when the apply link opens that board's own page (P-043), so the
        button can say so; None when it goes to the employer (a company board system, or a job
        board's link out to the employer's site)."""
        link = self._apply_link()
        if link is None or tier_of(link[0].source) == 1:
            return None
        posting, url = link
        site = _site(url)
        # Its own source first, then any other job board it links to (P-056: an HN post's Indeed link).
        for source_id in dict.fromkeys((posting.source, *job_board_ids())):
            if site in _board_sites(source_id):
                return source_info(source_id).name
        return None


@cache
def _board_sites(source_id: str) -> frozenset[str]:
    """The sites a source's own pages live on: its attribution link's and its API hosts'."""
    cls = REGISTRY.get(source_id)
    hosts = cls.policy.hosts if cls is not None else ()
    return frozenset(
        {_site(source_info(source_id).url), *(_site(f"https://{host}") for host in hosts)} - {""}
    )


def _site(url: str) -> str:
    """ "https://jobs.superpath.co/x" -> "superpath.co": the last two parts of the host."""
    host = (urlsplit(url).hostname or "").lower()
    return ".".join(host.split(".")[-2:])


def get_state(session: Session, job_id: int) -> UserJobState | None:
    """The stored state row, if any."""
    return session.get(UserJobState, job_id)


def set_state(
    session: Session, job_id: int, state: str, now: datetime, reason: str | None = None
) -> UserJobState:
    """Set a job's state (caller commits). `new` clears it back to unseen."""
    if state not in STATES:
        raise ValueError(f"unknown state {state!r}")
    if session.get(Job, job_id) is None:
        raise NotFound(f"no job {job_id}")
    if reason is not None and reason not in DISMISS_REASONS:
        reason = None
    row = session.get(UserJobState, job_id)
    if row is None:
        row = UserJobState(job_id=job_id, state=state, updated_at=now)
        session.add(row)
    row.state = state
    row.dismissed_reason = reason if state == "dismissed" else None
    row.updated_at = now
    session.flush()
    # The tracker follows: saving adds the job as "saved"; unsaving/dismissing removes it while it
    # is still only saved (FR-901). Applications further along are never touched from here.
    if state == "saved":
        if application_for_job(session, job_id) is None:
            track_job(session, job_id, "saved", now, TrackerConfig())
    else:
        on_job_state(session, job_id, state)
    return row


def mark_seen(session: Session, job_id: int, now: datetime) -> None:
    """FR-606: opening a job marks it seen, without overriding saved or dismissed."""
    row = session.get(UserJobState, job_id)
    if row is None:
        session.add(UserJobState(job_id=job_id, state="seen", updated_at=now))
    elif row.state == "new":
        row.state = "seen"
        row.updated_at = now


def load_detail(session: Session, job_id: int) -> JobDetail:
    """The job with its postings, timeline, company and state. Raises NotFound."""
    job = session.get(Job, job_id)
    if job is None:
        raise NotFound(f"no job {job_id}")
    company = session.get(Company, job.company_id) if job.company_id else None
    postings = list(
        session.scalars(
            select(Posting).where(Posting.job_id == job_id).order_by(Posting.first_seen_at, Posting.id)
        )
    )
    postings.sort(key=lambda p: (tier_of(p.source), p.first_seen_at))
    events = list(
        session.scalars(select(JobEvent).where(JobEvent.job_id == job_id).order_by(JobEvent.at, JobEvent.id))
    )
    state_row = session.get(UserJobState, job_id)
    open_jobs = 0
    if company is not None:
        open_jobs = (
            session.scalar(
                select(func.count())
                .select_from(Job)
                .where(Job.company_id == company.id, Job.status == "open")
            )
            or 0
        )
    return JobDetail(
        job=job,
        company=company,
        postings=postings,
        events=events,
        state=state_row.state if state_row else "new",
        dismissed_reason=state_row.dismissed_reason if state_row else None,
        company_open_jobs=open_jobs,
    )
