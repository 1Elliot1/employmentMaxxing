"""The daily email digest (FR-802): new high-scoring jobs from saved searches that have "Email me"
on, plus follow-ups due today or overdue. Nothing is sent when there's nothing to say.

"New" means first seen since the previous digest (or in the last day, before the first one).
The scheduler sends it once a day at `digest_time` (local) while the app runs;
`employmentmaxxing digest --send` does the same for OS schedulers.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing import APP_NAME
from employmentmaxxing.config import DEFAULT_PORT, Settings
from employmentmaxxing.db.models import Application, Job, Posting, SavedSearch, Setting
from employmentmaxxing.logging import get_logger
from employmentmaxxing.notify.mailer import MailError, build_message, missing_mail_settings, send_mail
from employmentmaxxing.profiles import ProfilesResult
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import new_job_ids
from employmentmaxxing.scoring.engine import bucket
from employmentmaxxing.settings_store import company_blocklist
from employmentmaxxing.sources_meta import source_name
from employmentmaxxing.tracker.statuses import CLOSED_STATUSES
from employmentmaxxing.web.cards import source_links

log = get_logger(__name__)

STATE_KEY = "digest_state"
MAX_JOBS_PER_SEARCH = 20


@dataclass(frozen=True)
class DigestJob:
    """One job line in the digest."""

    id: int
    title: str
    company: str
    score: int
    score_label: str
    source: str
    url: str | None


@dataclass(frozen=True)
class DigestSection:
    """New jobs for one saved search."""

    name: str
    jobs: tuple[DigestJob, ...]


@dataclass(frozen=True)
class DigestFollowUp:
    """A follow-up that is due."""

    application_id: int
    title: str
    company: str
    action: str
    due: date
    overdue: bool


@dataclass
class Digest:
    """Everything in one digest."""

    since: datetime
    sections: list[DigestSection] = field(default_factory=list)
    follow_ups: list[DigestFollowUp] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """True when there's nothing to send."""
        return not self.follow_ups and not any(s.jobs for s in self.sections)

    @property
    def job_count(self) -> int:
        """New jobs across sections (a job in two searches counts twice)."""
        return sum(len(s.jobs) for s in self.sections)


def _state(session: Session) -> dict[str, Any]:
    row = session.get(Setting, STATE_KEY)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


def save_state(session: Session, **values: Any) -> None:
    """Record the last digest attempt (caller commits)."""
    state = _state(session) | values
    row = session.get(Setting, STATE_KEY)
    if row is None:
        session.add(Setting(key=STATE_KEY, value=state))
    else:
        row.value = state


def digest_state(session: Session) -> dict[str, Any]:
    """What happened last time: date, status (sent / empty / failed / not_configured), detail, at."""
    return _state(session)


def since_for(session: Session, now: datetime) -> datetime:
    """New jobs are counted from the last sent digest, or from a day ago."""
    last = _state(session).get("sent_at")
    return datetime.fromisoformat(last) if last else now - timedelta(days=1)


def job_line(job: Job, postings: list[Posting]) -> DigestJob:
    """A job as the emails show it, with the best of its listings."""
    links = source_links(postings)
    score = job.score or 0
    return DigestJob(
        id=job.id,
        title=job.title,
        company=job.company_name,
        score=score,
        score_label=bucket(score).label,
        source=links[0].name if links else source_name(""),
        url=links[0].url if links else None,
    )


def build_digest(
    session: Session,
    settings: Settings,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None,
    since: datetime | None = None,
) -> Digest:
    """Collect the digest's contents (reads only)."""
    since = since or since_for(session, now)
    digest = Digest(since=since)
    hidden = company_blocklist(session)
    for saved in session.scalars(
        select(SavedSearch).where(SavedSearch.notify.is_(True)).order_by(SavedSearch.name)
    ):
        ids = new_job_ids(session, saved, now=now, tz=tz, profiles=profiles, blocklist=hidden, since=since)
        jobs = [
            job
            for job in session.scalars(select(Job).where(Job.id.in_(ids)))
            if job.score is not None and job.score >= settings.digest_min_score
        ]
        jobs.sort(key=lambda j: (-(j.score or 0), j.id))
        lines = []
        for job in jobs[:MAX_JOBS_PER_SEARCH]:
            postings = list(session.scalars(select(Posting).where(Posting.job_id == job.id)))
            lines.append(job_line(job, postings))
        digest.sections.append(DigestSection(saved.name, tuple(lines)))
    today = now.astimezone(tz).date()
    due = session.scalars(
        select(Application)
        .where(
            Application.next_action_due.is_not(None),
            Application.next_action_due <= today,
            Application.status.not_in(CLOSED_STATUSES),
        )
        .order_by(Application.next_action_due, Application.id)
    )
    for app in due:
        snap = app.snapshot or {}
        if app.next_action_due is None:  # filtered out above; this keeps the type checker precise
            continue
        digest.follow_ups.append(
            DigestFollowUp(
                application_id=app.id,
                title=str(snap.get("title") or "Untitled job"),
                company=str(snap.get("company") or ""),
                action=app.next_action or "Follow up",
                due=app.next_action_due,
                overdue=app.next_action_due < today,
            )
        )
    return digest


def subject_for(digest: Digest) -> str:
    """'EmploymentMaxxing: 4 new jobs, 1 follow-up due'."""
    parts = []
    if digest.job_count:
        parts.append(f"{digest.job_count} new job{'s' if digest.job_count != 1 else ''}")
    if digest.follow_ups:
        count = len(digest.follow_ups)
        parts.append(f"{count} follow-up{'s' if count != 1 else ''} due")
    return f"{APP_NAME}: " + ", ".join(parts)


def render_text(digest: Digest, app_url: str) -> str:
    """The plain-text body."""
    lines = []
    for section in digest.sections:
        if not section.jobs:
            continue
        lines.append(f"{section.name}: {len(section.jobs)} new")
        for job in section.jobs:
            lines.append(
                f"  - {job.title} at {job.company} (score {job.score}, {job.score_label}; {job.source})"
            )
            lines.append(f"    {app_url}/jobs/{job.id}" + (f"  |  listing: {job.url}" if job.url else ""))
        lines.append("")
    if digest.follow_ups:
        lines.append("Follow-ups due")
        for item in digest.follow_ups:
            when = "overdue since" if item.overdue else "due"
            company = f" at {item.company}" if item.company else ""
            lines.append(f"  - {item.action}: {item.title}{company} ({when} {item.due.isoformat()})")
            lines.append(f"    {app_url}/tracker/{item.application_id}")
        lines.append("")
    lines.append(f"Links to {app_url} open only on the computer running {APP_NAME}.")
    return "\n".join(lines)


def render_html(digest: Digest, app_url: str) -> str:
    """The HTML body (everything escaped; links only to the app and to the listings)."""
    e = html.escape
    parts = ["<html><body>"]
    for section in digest.sections:
        if not section.jobs:
            continue
        parts.append(f"<h2>{e(section.name)}: {len(section.jobs)} new</h2><ul>")
        for job in section.jobs:
            listing = f' &middot; <a href="{e(job.url)}">listing on {e(job.source)}</a>' if job.url else ""
            parts.append(
                f'<li><a href="{e(app_url)}/jobs/{job.id}">{e(job.title)}</a> at {e(job.company)}'
                f" (score {job.score}, {e(job.score_label)}){listing}</li>"
            )
        parts.append("</ul>")
    if digest.follow_ups:
        parts.append("<h2>Follow-ups due</h2><ul>")
        for item in digest.follow_ups:
            when = "overdue since" if item.overdue else "due"
            company = f" at {e(item.company)}" if item.company else ""
            link = f'<a href="{e(app_url)}/tracker/{item.application_id}">{e(item.title)}</a>'
            parts.append(f"<li>{e(item.action)}: {link}{company} ({when} {item.due.isoformat()})</li>")
        parts.append("</ul>")
    parts.append(f"<p>Links open only on the computer running {e(APP_NAME)}.</p></body></html>")
    return "".join(parts)


def due_today(session: Session, settings: Settings, now: datetime, tz: tzinfo) -> bool:
    """True once the local time passes `digest_time` on a day with no digest attempt yet."""
    if not settings.digest_enabled:
        return False
    local = now.astimezone(tz)
    hour, minute = (int(part) for part in settings.digest_time.split(":"))
    if local.time() < time(hour, minute):
        return False
    return _state(session).get("date") != local.date().isoformat()


@dataclass(frozen=True)
class DigestOutcome:
    """What `run_digest` did."""

    status: str  # sent, empty, failed, not_configured, preview
    detail: str
    digest: Digest | None = None


def run_digest(
    ctx: AppContext,
    now: datetime,
    *,
    send: bool = True,
    profiles: ProfilesResult | None = None,
    app_url: str | None = None,
    sender: Callable[..., None] | None = None,
) -> DigestOutcome:
    """Build the digest and send it (or just build it, with `send=False`), recording the attempt."""
    from employmentmaxxing.profiles import load_profiles  # local: keeps imports light for the CLI

    tz = ctx.timezone()
    url = app_url or f"http://127.0.0.1:{DEFAULT_PORT}"
    with ctx.session_factory() as session:
        digest = build_digest(
            session, ctx.settings, now=now, tz=tz, profiles=profiles or load_profiles(ctx.paths)
        )
    if not send:
        return DigestOutcome("preview", subject_for(digest) if not digest.empty else "nothing new", digest)
    missing = missing_mail_settings(ctx.settings, ctx.secrets)
    if digest.empty:
        outcome = DigestOutcome("empty", "nothing new, so nothing was sent", digest)
    elif missing:
        outcome = DigestOutcome(
            "not_configured", "email isn't set up yet: missing " + ", ".join(missing), digest
        )
    else:
        message = build_message(
            ctx.settings, subject_for(digest), render_text(digest, url), render_html(digest, url)
        )
        try:
            (sender or send_mail)(ctx.settings, ctx.secrets, message)
            outcome = DigestOutcome("sent", subject_for(digest), digest)
        except MailError as exc:
            outcome = DigestOutcome("failed", str(exc), digest)
    with ctx.session_factory() as session, session.begin():
        values: dict[str, Any] = {
            "date": now.astimezone(tz).date().isoformat(),
            "status": outcome.status,
            "detail": outcome.detail,
            "at": now.isoformat(),
        }
        if outcome.status == "sent":
            values["sent_at"] = now.isoformat()
        save_state(session, **values)
    log.info(
        "digest",
        extra={"status": outcome.status, "jobs": digest.job_count, "follow_ups": len(digest.follow_ups)},
    )
    return outcome


def scheduled_digest(ctx: AppContext, app_url: str) -> Callable[[datetime], str | None]:
    """The scheduler's digest hook: sends once a day after `digest_time`."""

    def maybe_send(now: datetime) -> str | None:
        with ctx.session_factory() as session:
            if not due_today(session, ctx.settings, now, ctx.timezone()):
                return None
        return run_digest(ctx, now, app_url=app_url).status

    return maybe_send
