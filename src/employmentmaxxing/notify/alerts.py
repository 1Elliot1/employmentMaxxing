"""Alerts about Strong matches (D-118): an email right after a refresh finds one, instead of with
the next daily email. Off by default; it uses the daily email's mail settings.

- **Which jobs:** first seen in the last day, scoring Strong, not opened, saved or dismissed yet, in
  a saved search with "Email me" on, and not in an earlier alert.
- **When:** at the scheduler's next tick after a full refresh has finished (jobs get their scores at
  its end), so within a minute or two. One attempt per refresh, whatever comes of it: a mail server
  that says no isn't asked again every minute.
- **How many:** at most `alerts_per_day` emails per local day. What misses out goes with the next
  alert while it's still new, and is in the daily email if that's on.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing import APP_NAME
from employmentmaxxing.config import DEFAULT_PORT
from employmentmaxxing.db.models import Job, Posting, SavedSearch, Setting
from employmentmaxxing.logging import get_logger
from employmentmaxxing.notify.digest import (
    Digest,
    DigestJob,
    DigestSection,
    job_line,
    render_html,
    render_text,
)
from employmentmaxxing.notify.mailer import MailError, build_message, missing_mail_settings, send_mail
from employmentmaxxing.profiles import ProfilesResult, load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import new_job_ids
from employmentmaxxing.scheduler import last_full_refresh
from employmentmaxxing.scoring.engine import BUCKETS
from employmentmaxxing.settings_store import company_blocklist

log = get_logger(__name__)

STATE_KEY = "alert_state"
STRONG = BUCKETS[0][0]
NEW_FOR = timedelta(days=1)
MAX_JOBS = 20  # in one email; the rest go with the next one
REMEMBERED = 1000  # ids of jobs already sent; only a day's worth matters


@dataclass(frozen=True)
class AlertOutcome:
    """What `run_alerts` did: sent, empty, limit (today's emails are used up), failed or
    not_configured."""

    status: str
    detail: str


def alert_state(session: Session) -> dict[str, Any]:
    """What happened last time: status, detail, at, and what keeps an alert from repeating."""
    row = session.get(Setting, STATE_KEY)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


def _save_state(ctx: AppContext, **values: Any) -> None:
    with ctx.session_factory() as session, session.begin():
        state = alert_state(session) | values
        row = session.get(Setting, STATE_KEY)
        if row is None:
            session.add(Setting(key=STATE_KEY, value=state))
        else:
            row.value = state


def strong_matches(
    session: Session, *, now: datetime, tz: tzinfo, profiles: ProfilesResult | None
) -> list[DigestJob]:
    """The jobs worth an alert, best first (reads only)."""
    hidden = company_blocklist(session)
    ids: set[int] = set()
    for saved in session.scalars(select(SavedSearch).where(SavedSearch.notify.is_(True))):
        ids.update(
            new_job_ids(
                session,
                saved,
                now=now,
                tz=tz,
                profiles=profiles,
                blocklist=hidden,
                since=now - NEW_FOR,
                unseen_only=True,
            )
        )
    ids.difference_update(alert_state(session).get("job_ids", []))
    jobs = session.scalars(
        select(Job).where(Job.id.in_(ids), Job.score >= STRONG).order_by(Job.score.desc(), Job.id)
    )
    return [
        job_line(job, list(session.scalars(select(Posting).where(Posting.job_id == job.id)))) for job in jobs
    ]


def subject_for(jobs: list[DigestJob]) -> str:
    """'EmploymentMaxxing: Strong match: Editor at Acme', or how many there are."""
    if len(jobs) > 1:
        return f"{APP_NAME}: {len(jobs)} strong matches"
    # A title comes from the listing: a line break in it can't go in an email's subject.
    return " ".join(f"{APP_NAME}: Strong match: {jobs[0].title} at {jobs[0].company}".split())[:200]


def run_alerts(
    ctx: AppContext,
    now: datetime,
    *,
    app_url: str | None = None,
    sender: Callable[..., None] | None = None,
) -> AlertOutcome:
    """Email the Strong matches that haven't been sent yet, and record the attempt."""
    tz = ctx.timezone()
    today = now.astimezone(tz).date().isoformat()
    with ctx.session_factory() as session:
        jobs = strong_matches(session, now=now, tz=tz, profiles=load_profiles(ctx.paths))[:MAX_JOBS]
        state = alert_state(session)
    sent_today = int(state.get("sent_today", 0)) if state.get("day") == today else 0
    missing = missing_mail_settings(ctx.settings, ctx.secrets)
    values: dict[str, Any] = {}
    if not jobs:
        outcome = AlertOutcome("empty", "no new strong matches")
    elif missing:
        outcome = AlertOutcome("not_configured", "missing " + ", ".join(missing))
    elif sent_today >= ctx.settings.alerts_per_day:
        outcome = AlertOutcome("limit", f"{sent_today} sent today already")
    else:
        url = app_url or f"http://127.0.0.1:{DEFAULT_PORT}"
        body = Digest(since=now - NEW_FOR, sections=[DigestSection("Strong matches", tuple(jobs))])
        message = build_message(
            ctx.settings, subject_for(jobs), render_text(body, url), render_html(body, url)
        )
        try:
            (sender or send_mail)(ctx.settings, ctx.secrets, message)
            outcome = AlertOutcome("sent", f"{len(jobs)} job{'s' if len(jobs) != 1 else ''}")
            sent_ids = [*state.get("job_ids", []), *(job.id for job in jobs)]
            values = {"day": today, "sent_today": sent_today + 1, "job_ids": sent_ids[-REMEMBERED:]}
        except MailError as exc:
            outcome = AlertOutcome("failed", str(exc))
    _save_state(ctx, status=outcome.status, detail=outcome.detail, at=now.isoformat(), **values)
    log.info("alerts", extra={"status": outcome.status, "jobs": len(jobs)})
    return outcome


def scheduled_alerts(ctx: AppContext, app_url: str) -> Callable[[datetime], str | None]:
    """The scheduler's hook: looks once after each full refresh."""

    def maybe_send(now: datetime) -> str | None:
        if not ctx.settings.alerts_enabled:
            return None
        with ctx.session_factory() as session:
            finished = last_full_refresh(session)
            if finished is None or alert_state(session).get("refresh") == finished.isoformat():
                return None
        _save_state(ctx, refresh=finished.isoformat())  # before sending: never twice for one refresh
        return run_alerts(ctx, now, app_url=app_url).status

    return maybe_send
