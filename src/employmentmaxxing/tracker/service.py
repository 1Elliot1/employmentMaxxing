"""Creating and changing applications (FR-901..904, FR-906).

- Saving a job puts it in the tracker as `saved`. Unsaving or dismissing it takes it out again,
  but only while it is still just saved and nothing was added to it (P-100): what the user typed
  is only ever removed with Delete. "Mark applied" creates or moves its application.
- Every status change writes exactly one `application_event`. Creating an application writes one
  too, with no `from_status`. Any status can move to any other.
- The snapshot (title, company, location, link, pay, description, score, posted date, source) is
  taken when the application is created and once more when it is first sent, so it shows what
  you actually applied to, even after the posting changes or disappears (`snapshots.py`).
- Moving into `applied` with no follow-up set creates "Follow up" due in `followup_days`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, ApplicationEvent, Job, Posting, UserJobState
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.match.ats_urls import parse_ats_job_url
from employmentmaxxing.tracker.snapshots import (
    EDITABLE_SNAPSHOT,
    empty_snapshot,
    has_typed_fields,
    retake_snapshot,
    snapshot_job,
    with_typed,
)
from employmentmaxxing.tracker.statuses import METHODS, SENT_STATUSES, STATUSES

if TYPE_CHECKING:
    from employmentmaxxing.runtime import AppContext

TEXT_LIMITS = {
    "resume_version": 200,
    "cover_letter_version": 200,
    "referral_contact": 200,
    "contact_name": 200,
    "contact_email": 254,
    "salary_expectation": 100,
    "next_action": 2000,
    "title": 300,
    "company": 200,
    "location": 300,
    "url": 2000,
    "salary": 100,
}
FOLLOW_UP = "Follow up"
# Application columns that saving a job leaves empty (P-100).
_USER_FIELDS = (
    "notes",
    "tags",
    "applied_at",
    "method",
    "resume_version",
    "cover_letter",
    "cover_letter_version",
    "referral_contact",
    "contact_name",
    "contact_email",
    "salary_expectation",
    "next_action",
    "next_action_due",
)
_TRACKING_PARAMS = ("utm_", "gh_src", "source", "ref", "lever-source", "src")


@dataclass(frozen=True)
class TrackerConfig:
    """The tracker's settings: follow-up and ghost days, and the user's time zone for "today"."""

    followup_days: int = 7
    ghost_after_days: int = 21
    tz: tzinfo = UTC

    @classmethod
    def from_context(cls, ctx: AppContext) -> TrackerConfig:
        """Build from the app's settings."""
        return cls(ctx.settings.followup_days, ctx.settings.ghost_after_days, ctx.timezone())

    def today(self, now: datetime) -> date:
        """The user's local date at `now`."""
        return now.astimezone(self.tz).date()

    def local_noon(self, day: date) -> datetime:
        """Noon on `day` in the user's zone, as UTC (a date typed by hand becomes this time)."""
        return datetime(day.year, day.month, day.day, 12, tzinfo=self.tz).astimezone(UTC)


@dataclass
class ApplicationInput:
    """Fields for a new or edited application (FR-903). Empty strings mean "not set"."""

    status: str = "applied"
    title: str | None = None
    company: str | None = None
    location: str | None = None
    url: str | None = None
    salary: str | None = None
    description: str | None = None
    applied_on: date | None = None
    method: str | None = None
    resume_version: str | None = None
    cover_letter: bool = False
    cover_letter_version: str | None = None  # naming one means a cover letter was sent
    referral_contact: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    salary_expectation: str | None = None
    next_action: str | None = None
    next_action_due: date | None = None
    notes: str = ""
    tags: list[str] = field(default_factory=list)


def blank(value: object) -> str | None:
    """Trimmed text, or None for empty values (so the database never holds '' for "not set")."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def clean_tags(value: str | Iterable[str] | None) -> list[str]:
    """Tags from "a, b" or a list: trimmed, no commas inside a tag, no empties, no repeats."""
    if value is None:
        return []
    parts = (
        value.split(",") if isinstance(value, str) else [p for item in value for p in str(item).split(",")]
    )
    return list(dict.fromkeys(p.strip() for p in parts if p.strip()))


def check_text(name: str, value: str | None) -> str | None:
    """Validate a free-text field's length (and an email's shape). Raises InvalidInput."""
    value = blank(value)
    if value is None:
        return None
    limit = TEXT_LIMITS.get(name)
    if limit is not None and len(value) > limit:
        raise InvalidInput(
            f"{name.replace('_', ' ').capitalize()} is too long (at most {limit} characters).", name
        )
    if name == "contact_email" and ("@" not in value or " " in value):
        raise InvalidInput("Contact email doesn't look like an email address.", name)
    if name == "url" and urlsplit(value).scheme not in ("http", "https"):
        raise InvalidInput("The link must start with http:// or https://.", name)
    return value


def check_method(value: str | None) -> str | None:
    """A known apply method or None. Raises InvalidInput."""
    value = blank(value)
    if value is not None and value not in METHODS:
        raise InvalidInput(f"Unknown way of applying: {value!r}.", "method")
    return value


def get_application(session: Session, app_id: int) -> Application:
    """The application, or NotFound."""
    app = session.get(Application, app_id)
    if app is None:
        raise NotFound(f"no application {app_id}")
    return app


def application_for_job(session: Session, job_id: int) -> Application | None:
    """The (first) application linked to a job."""
    return session.scalar(select(Application).where(Application.job_id == job_id).order_by(Application.id))


def events_for(session: Session, app_id: int) -> list[ApplicationEvent]:
    """An application's status history, oldest first."""
    return list(
        session.scalars(
            select(ApplicationEvent)
            .where(ApplicationEvent.application_id == app_id)
            .order_by(ApplicationEvent.at, ApplicationEvent.id)
        )
    )


def _record(
    session: Session, app: Application, old: str | None, new: str, at: datetime, note: str | None
) -> None:
    session.add(
        ApplicationEvent(application_id=app.id, from_status=old, to_status=new, at=at, note=blank(note))
    )


def _enter(session: Session, app: Application, status: str, now: datetime, config: TrackerConfig) -> None:
    """Side effects of arriving in `status`: applied_at, the at-apply snapshot, the follow-up."""
    if status in SENT_STATUSES and app.applied_at is None:
        app.applied_at = now
        job = session.get(Job, app.job_id) if app.job_id is not None else None
        if job is not None:
            retake_snapshot(session, app, job)
    if status == "applied" and app.next_action_due is None:
        app.next_action = app.next_action or FOLLOW_UP
        app.next_action_due = config.today(now) + timedelta(days=config.followup_days)


def change_status(
    session: Session,
    app: Application,
    status: str,
    now: datetime,
    config: TrackerConfig,
    note: str | None = None,
) -> bool:
    """Move an application to `status`, writing one event. Returns False if it was already there."""
    if status not in STATUSES:
        raise InvalidInput(f"Unknown status: {status!r}.", "status")
    if status == app.status:
        return False
    old = app.status
    app.status = status
    app.updated_at = now
    _enter(session, app, status, now, config)
    _record(session, app, old, status, now, note)
    return True


def _new_application(
    session: Session, status: str, snapshot: dict[str, Any], now: datetime, job_id: int | None
) -> Application:
    app = Application(
        job_id=job_id,
        status=status,
        snapshot=snapshot,
        notes="",
        tags=[],
        cover_letter=False,
        created_at=now,
        updated_at=now,
    )
    session.add(app)
    session.flush()
    return app


def _set_job_state(session: Session, job_id: int, state: str, now: datetime) -> None:
    row = session.get(UserJobState, job_id)
    if row is None:
        session.add(UserJobState(job_id=job_id, state=state, updated_at=now))
    elif row.state in ("new", "dismissed") or state == "saved":
        row.state, row.dismissed_reason, row.updated_at = state, None, now


def track_job(
    session: Session, job_id: int, status: str, now: datetime, config: TrackerConfig
) -> Application:
    """Save a job to the tracker or mark it applied (creates the application with a snapshot)."""
    if status not in STATUSES:
        raise InvalidInput(f"Unknown status: {status!r}.", "status")
    job = session.get(Job, job_id)
    if job is None:
        raise NotFound(f"no job {job_id}")
    app = application_for_job(session, job_id)
    if app is None:
        app = _new_application(session, status, snapshot_job(session, job), now, job.id)
        _enter(session, app, status, now, config)
        _record(session, app, None, status, now, None)
    else:
        change_status(session, app, status, now, config)
    _set_job_state(session, job_id, "saved" if status == "saved" else "seen", now)
    return app


def on_job_state(session: Session, job_id: int, state: str) -> None:
    """Keep the tracker in step with Save/Unsave/Dismiss on a job (called by `jobs.set_state`).

    Saving is handled by `track_job`; here, leaving "saved" removes an application that was
    still only saved. Anything further along stays, because it records real history, and so does
    one with anything the user added to it (P-100)."""
    if state == "saved":
        return
    app = application_for_job(session, job_id)
    if app is not None and app.status == "saved" and not has_details(session, app):
        session.execute(delete(ApplicationEvent).where(ApplicationEvent.application_id == app.id))
        session.delete(app)


def has_details(session: Session, app: Application) -> bool:
    """True if an application holds more than Save put there: a note, a contact, a next step, a
    corrected title, a move to another status and back..."""
    if any(getattr(app, name) for name in _USER_FIELDS):
        return True
    events = events_for(session, app.id)
    if len(events) > 1 or any(e.note for e in events):
        return True
    job = session.get(Job, app.job_id) if app.job_id is not None else None
    return job is not None and has_typed_fields(session, app, job)


def _url_variants(url: str) -> set[str]:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return set()
    query = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.startswith(_TRACKING_PARAMS)
        ]
    )
    variants: set[str] = set()
    for scheme in ("https", "http"):
        for q in {parts.query, query}:
            for path in {parts.path, parts.path.rstrip("/"), parts.path.rstrip("/") + "/"}:
                variants.add(urlunsplit((scheme, parts.netloc.lower(), path, q, "")))
    return variants


def find_job_by_url(session: Session, url: str | None) -> int | None:
    """The job a pasted link points at (FR-902): by ATS job id first, then by the listing URL."""
    url = blank(url)
    if url is None:
        return None
    ref = parse_ats_job_url(url)
    if ref is not None:
        job_id = session.scalar(
            select(Posting.job_id).where(Posting.ats_ref == ref.key).order_by(Posting.id).limit(1)
        )
        if job_id is not None:
            return int(job_id)
    variants = _url_variants(url)
    if not variants:
        return None
    match = session.scalar(
        select(Posting.job_id)
        .where(
            or_(Posting.url.in_(variants), Posting.apply_url.in_(variants), Posting.direct_url.in_(variants))
        )
        .order_by(Posting.id)
        .limit(1)
    )
    return int(match) if match is not None else None


def _apply_fields(app: Application, data: ApplicationInput, config: TrackerConfig) -> None:
    app.method = check_method(data.method)
    app.resume_version = check_text("resume_version", data.resume_version)
    app.cover_letter_version = check_text("cover_letter_version", data.cover_letter_version)
    app.cover_letter = bool(data.cover_letter or app.cover_letter_version)
    app.referral_contact = check_text("referral_contact", data.referral_contact)
    app.contact_name = check_text("contact_name", data.contact_name)
    app.contact_email = check_text("contact_email", data.contact_email)
    app.salary_expectation = check_text("salary_expectation", data.salary_expectation)
    app.next_action = check_text("next_action", data.next_action)
    app.next_action_due = data.next_action_due
    app.notes = (data.notes or "").strip()
    app.tags = clean_tags(data.tags)
    current = app.applied_at.astimezone(config.tz).date() if app.applied_at else None
    if data.applied_on is None and current and {app.status, data.status} <= set(SENT_STATUSES):
        raise InvalidInput(
            "An application you sent needs its date. If you haven't applied, set the status back to Saved.",
            "applied_on",
        )
    if current != data.applied_on:  # an emptied date is removed too (P-107)
        app.applied_at = config.local_noon(data.applied_on) if data.applied_on is not None else None


def create_application(
    session: Session, data: ApplicationInput, now: datetime, config: TrackerConfig
) -> Application:
    """A hand-entered application (FR-902). A link that matches a known job links to it."""
    if data.status not in STATUSES:
        raise InvalidInput(f"Unknown status: {data.status!r}.", "status")
    typed = {key: check_text(key, getattr(data, key)) for key in EDITABLE_SNAPSHOT}
    if not any(typed[key] for key in ("title", "company", "url")):
        raise InvalidInput("Give at least a job title, a company or a link.", "title")
    job_id = find_job_by_url(session, typed["url"])
    job = session.get(Job, job_id) if job_id is not None else None
    filled: dict[str, Any] = {key: value for key, value in typed.items() if value is not None}
    description = blank(data.description)
    if description is not None:  # shown in place of the job's own, which would hide it
        filled |= {"description_text": description, "description_html": None}
    snapshot = with_typed(snapshot_job(session, job) if job is not None else empty_snapshot(), filled)
    app = _new_application(session, data.status, snapshot, now, job_id)
    _apply_fields(app, data, config)
    _enter(session, app, data.status, now, config)
    _record(session, app, None, data.status, now, None)
    if job_id is not None:
        _set_job_state(session, job_id, "saved" if data.status == "saved" else "seen", now)
    return app


def _edited(name: str, value: str | None, old: str | None) -> str | None:
    """A field of the job's copy after an edit. What the user left alone stays as it is, even when it's
    longer than they could type: a job in many cities has a long list of places (P-108)."""
    if old is not None and " ".join((value or "").split()) == " ".join(old.split()):
        return old
    return check_text(name, value)


def update_application(
    session: Session, app: Application, data: ApplicationInput, now: datetime, config: TrackerConfig
) -> None:
    """Save edits from the application drawer. A status change writes its event."""
    old = app.snapshot or empty_snapshot()
    typed = {key: _edited(key, getattr(data, key), old.get(key)) for key in EDITABLE_SNAPSHOT}
    snapshot = with_typed(old, typed)
    _apply_fields(app, data, config)
    app.snapshot = snapshot
    app.updated_at = now
    change_status(session, app, data.status, now, config)


def complete_next_action(app: Application, now: datetime) -> None:
    """Mark the reminder done: clears the next action and its due date."""
    app.next_action = None
    app.next_action_due = None
    app.updated_at = now


def delete_application(session: Session, app_id: int) -> None:
    """Remove an application and its history. A linked job goes back to plain "seen"."""
    app = get_application(session, app_id)
    if app.job_id is not None:
        row = session.get(UserJobState, app.job_id)
        if row is not None and row.state == "saved":
            row.state = "seen"
    session.execute(delete(ApplicationEvent).where(ApplicationEvent.application_id == app_id))
    session.delete(app)


def tracked_jobs(session: Session, job_ids: Iterable[int]) -> dict[int, Application]:
    """Applications for these jobs, by job id (for result cards and the job page)."""
    ids = list(job_ids)
    if not ids:
        return {}
    found: dict[int, Application] = {}
    for app in session.scalars(
        select(Application).where(Application.job_id.in_(ids)).order_by(Application.id)
    ):
        if app.job_id is not None:
            found.setdefault(app.job_id, app)
    return found


def parse_day(value: str | None, field_name: str) -> date | None:
    """A yyyy-mm-dd date from a form field, or None. Raises InvalidInput."""
    value = blank(value)
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise InvalidInput("Use a date like 2026-12-31.", field_name) from None


def input_from_form(form: Mapping[str, Any]) -> ApplicationInput:
    """Read the application form (manual entry and the drawer use the same field names)."""
    return ApplicationInput(
        status=str(form.get("status") or "applied"),
        title=blank(form.get("title")),
        company=blank(form.get("company")),
        location=blank(form.get("location")),
        url=blank(form.get("url")),
        salary=blank(form.get("salary")),
        description=blank(form.get("description")),
        applied_on=parse_day(form.get("applied_on"), "applied_on"),
        method=blank(form.get("method")),
        resume_version=blank(form.get("resume_version")),
        cover_letter=str(form.get("cover_letter") or "") in ("1", "on", "true", "yes"),
        cover_letter_version=blank(form.get("cover_letter_version")),
        referral_contact=blank(form.get("referral_contact")),
        contact_name=blank(form.get("contact_name")),
        contact_email=blank(form.get("contact_email")),
        salary_expectation=blank(form.get("salary_expectation")),
        next_action=blank(form.get("next_action")),
        next_action_due=parse_day(form.get("next_action_due"), "next_action_due"),
        notes=str(form.get("notes") or ""),
        tags=clean_tags(str(form.get("tags") or "")),
    )


def input_from_application(app: Application, config: TrackerConfig) -> ApplicationInput:
    """The current values, to fill the edit form (and as the base for partial API updates)."""
    snap = app.snapshot or {}
    return ApplicationInput(
        status=app.status,
        title=snap.get("title"),
        company=snap.get("company"),
        location=snap.get("location"),
        url=snap.get("url"),
        salary=snap.get("salary"),
        applied_on=app.applied_at.astimezone(config.tz).date() if app.applied_at else None,
        method=app.method,
        resume_version=app.resume_version,
        cover_letter=app.cover_letter,
        cover_letter_version=app.cover_letter_version,
        referral_contact=app.referral_contact,
        contact_name=app.contact_name,
        contact_email=app.contact_email,
        salary_expectation=app.salary_expectation,
        next_action=app.next_action,
        next_action_due=app.next_action_due,
        notes=app.notes or "",
        tags=list(app.tags or []),
    )
