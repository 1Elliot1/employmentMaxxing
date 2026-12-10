"""What the tracker pages show: filters, the kanban board, the table, due follow-ups and ghost
suggestions (FR-904, FR-905, FR-906, FR-907)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, ApplicationEvent, Job
from employmentmaxxing.tracker.service import FOLLOW_UP, TrackerConfig, change_status
from employmentmaxxing.tracker.statuses import (
    CLOSED_STATUSES,
    KANBAN_COLUMNS,
    METHODS,
    STATUSES,
    method_label,
    status_label,
)

VIEWS = ("kanban", "table")
SORTS = {
    "updated": "Last change",
    "applied": "Applied",
    "title": "Job",
    "company": "Company",
    "status": "Status",
    "due": "Next action due",
}


@dataclass(frozen=True)
class TrackerFilters:
    """Tracker filters and sort (FR-907): status, method, tag, applied date range, text search."""

    view: str = "kanban"
    status: tuple[str, ...] = ()
    method: tuple[str, ...] = ()
    tag: str = ""
    applied_from: date | None = None
    applied_to: date | None = None
    q: str = ""
    sort: str = "updated"
    order: str = "desc"

    @property
    def active(self) -> bool:
        """True when anything narrows the list."""
        return bool(self.status or self.method or self.tag or self.applied_from or self.applied_to or self.q)

    def params(self) -> list[tuple[str, str]]:
        """Query parameters for this state (defaults left out)."""
        pairs: list[tuple[str, str]] = []
        if self.view != "kanban":
            pairs.append(("view", self.view))
        pairs += [("status", s) for s in self.status] + [("method", m) for m in self.method]
        for key, value in (
            ("tag", self.tag),
            ("applied_from", self.applied_from.isoformat() if self.applied_from else ""),
            ("applied_to", self.applied_to.isoformat() if self.applied_to else ""),
            ("q", self.q),
        ):
            if value:
                pairs.append((key, value))
        if (self.sort, self.order) != ("updated", "desc"):
            pairs += [("sort", self.sort), ("order", self.order)]
        return pairs

    def url(self, **changes: Any) -> str:
        """The tracker URL with some settings changed (sort links, view toggle)."""
        query = urlencode(replace(self, **changes).params())
        return "/tracker" + (f"?{query}" if query else "")

    def sort_url(self, key: str) -> str:
        """Clicking a column header: sort by it, or flip the order if it is already the sort."""
        if self.sort == key:
            return self.url(order="asc" if self.order == "desc" else "desc")
        return self.url(sort=key, order="asc" if key in ("title", "company", "status", "due") else "desc")


def _one(params: Mapping[str, Sequence[str]], key: str) -> str:
    values = [v for v in params.get(key, []) if v.strip()]
    return values[-1].strip() if values else ""


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def parse_tracker_filters(params: Mapping[str, Sequence[str]]) -> TrackerFilters:
    """Read filters from query parameters; unknown values are ignored, never an error."""
    view = _one(params, "view")
    sort = _one(params, "sort")
    order = _one(params, "order")
    return TrackerFilters(
        view=view if view in VIEWS else "kanban",
        status=tuple(s for s in STATUSES if s in params.get("status", [])),
        method=tuple(m for m in METHODS if m in params.get("method", [])),
        tag=_one(params, "tag")[:100],
        applied_from=_day(_one(params, "applied_from")),
        applied_to=_day(_one(params, "applied_to")),
        q=_one(params, "q")[:200],
        sort=sort if sort in SORTS else "updated",
        order=order if order in ("asc", "desc") else "desc",
    )


@dataclass
class AppView:
    """One application as a card or table row."""

    id: int
    status: str
    title: str
    company: str
    location: str | None
    url: str | None
    job_id: int | None
    applied_at: datetime | None
    method: str | None
    next_action: str | None
    next_action_due: date | None
    created_at: datetime
    updated_at: datetime
    last_activity: datetime
    score_at_apply: int | None
    source: str | None
    notes: str
    contact_name: str | None
    tags: list[str] = field(default_factory=list)
    due: str = ""  # "overdue", "today" or ""
    posting_closed: bool = False
    ghost: bool = False

    @property
    def status_label(self) -> str:
        """'Interviewing'."""
        return status_label(self.status)

    @property
    def method_label(self) -> str:
        """'Company site', or ''."""
        return method_label(self.method)

    @property
    def is_closed(self) -> bool:
        """Accepted, rejected, ghosted or withdrawn."""
        return self.status in CLOSED_STATUSES


def ghost_suggested(
    status: str, last_activity: datetime, next_due: date | None, now: datetime, config: TrackerConfig
) -> bool:
    """FR-905: applied, nothing has happened for `ghost_after_days`, and no follow-up is still ahead."""
    if status != "applied" or now - last_activity < timedelta(days=config.ghost_after_days):
        return False
    return next_due is None or next_due <= config.today(now)


def due_state(status: str, due: date | None, today: date) -> str:
    """'overdue', 'today' or '' for an application's next action (closed ones are never due)."""
    if due is None or status in CLOSED_STATUSES:
        return ""
    if due < today:
        return "overdue"
    return "today" if due == today else ""


def load_views(session: Session, now: datetime, config: TrackerConfig) -> list[AppView]:
    """Every application as a view, with due, ghost and posting-closed flags worked out."""
    apps = list(session.scalars(select(Application).order_by(Application.id)))
    last_event: dict[int, datetime] = {
        app_id: at
        for app_id, at in session.execute(
            select(ApplicationEvent.application_id, func.max(ApplicationEvent.at)).group_by(
                ApplicationEvent.application_id
            )
        )
    }
    job_ids = [a.job_id for a in apps if a.job_id is not None]
    job_status: dict[int, str] = {}
    if job_ids:
        query = select(Job.id, Job.status).where(Job.id.in_(job_ids))
        job_status = {job_id: status for job_id, status in session.execute(query)}
    today = config.today(now)
    views = []
    for app in apps:
        snap = app.snapshot or {}
        last = last_event.get(app.id) or app.applied_at or app.created_at
        views.append(
            AppView(
                id=app.id,
                status=app.status,
                title=snap.get("title") or "Untitled job",
                company=snap.get("company") or "",
                location=snap.get("location"),
                url=snap.get("url"),
                job_id=app.job_id,
                applied_at=app.applied_at,
                method=app.method,
                next_action=app.next_action,
                next_action_due=app.next_action_due,
                created_at=app.created_at,
                updated_at=app.updated_at,
                last_activity=last,
                score_at_apply=snap.get("score_at_apply"),
                source=snap.get("discovery_source"),
                notes=app.notes or "",
                contact_name=app.contact_name,
                tags=list(app.tags or []),
                due=due_state(app.status, app.next_action_due, today),
                posting_closed=job_status.get(app.job_id or -1) == "closed",
                ghost=ghost_suggested(app.status, last, app.next_action_due, now, config),
            )
        )
    return views


def _matches(view: AppView, filters: TrackerFilters, config: TrackerConfig) -> bool:
    if filters.status and view.status not in filters.status:
        return False
    if filters.method and view.method not in filters.method:
        return False
    if filters.tag and filters.tag.lower() not in (t.lower() for t in view.tags):
        return False
    if filters.applied_from or filters.applied_to:
        if view.applied_at is None:
            return False
        day = view.applied_at.astimezone(config.tz).date()
        if (filters.applied_from and day < filters.applied_from) or (
            filters.applied_to and day > filters.applied_to
        ):
            return False
    if filters.q:
        haystack = " ".join(
            [view.title, view.company, view.notes, view.contact_name or "", view.location or "", *view.tags]
        ).lower()
        return all(word in haystack for word in filters.q.lower().split())
    return True


def _sort_key(view: AppView, sort: str) -> tuple[Any, ...]:
    if sort == "title":
        return (view.title.lower(), view.id)
    if sort == "company":
        return (view.company.lower(), view.title.lower(), view.id)
    if sort == "status":
        return (STATUSES.index(view.status), view.id)
    if sort == "applied":
        return (view.applied_at is not None, view.applied_at or view.updated_at, view.id)
    if sort == "due":
        return (view.next_action_due is not None, view.next_action_due or date.min, view.id)
    return (view.updated_at, view.id)


def select_views(views: list[AppView], filters: TrackerFilters, config: TrackerConfig) -> list[AppView]:
    """Filter and sort. Rows without a value for the sort column go last in either order."""
    chosen = [v for v in views if _matches(v, filters, config)]
    reverse = filters.order == "desc"
    chosen.sort(key=lambda v: _sort_key(v, filters.sort), reverse=reverse)
    if filters.sort in ("applied", "due"):
        has_value = [v for v in chosen if _sort_key(v, filters.sort)[0]]
        chosen = has_value + [v for v in chosen if not _sort_key(v, filters.sort)[0]]
    return chosen


@dataclass
class BoardGroup:
    """One status inside a column (Closed has four)."""

    status: str
    label: str
    cards: list[AppView]


@dataclass
class BoardColumn:
    """One kanban column."""

    key: str
    label: str
    groups: list[BoardGroup]

    @property
    def count(self) -> int:
        """Cards in the column."""
        return sum(len(g.cards) for g in self.groups)


def build_board(views: list[AppView]) -> list[BoardColumn]:
    """The FR-907 columns; Closed is split into Accepted / Rejected / Ghosted / Withdrawn."""
    by_status: dict[str, list[AppView]] = {s: [] for s in STATUSES}
    for view in views:
        by_status[view.status].append(view)
    return [
        BoardColumn(
            column.key,
            column.label,
            [BoardGroup(s, status_label(s), by_status[s]) for s in column.statuses],
        )
        for column in KANBAN_COLUMNS
    ]


@dataclass
class Attention:
    """The tracker header strip: follow-ups due today or overdue, and ghost suggestions."""

    due: list[AppView]
    ghosts: list[AppView]

    @property
    def overdue(self) -> int:
        """How many are past due."""
        return sum(1 for v in self.due if v.due == "overdue")

    @property
    def due_today(self) -> int:
        """How many are due today."""
        return sum(1 for v in self.due if v.due == "today")


def attention(views: list[AppView]) -> Attention:
    """Due items (oldest due first) and ghost suggestions (quietest first)."""
    due = sorted((v for v in views if v.due), key=lambda v: (v.next_action_due or date.min, v.id))
    ghosts = sorted((v for v in views if v.ghost), key=lambda v: (v.last_activity, v.id))
    return Attention(due=due, ghosts=ghosts)


def due_count(session: Session, now: datetime, config: TrackerConfig) -> int:
    """Follow-ups due today or overdue, for the navigation badge (one cheap query)."""
    return int(
        session.scalar(
            select(func.count())
            .select_from(Application)
            .where(
                Application.next_action_due.is_not(None),
                Application.next_action_due <= config.today(now),
                Application.status.not_in(CLOSED_STATUSES),
            )
        )
        or 0
    )


def accept_ghost(session: Session, app: Application, now: datetime, config: TrackerConfig) -> bool:
    """ "Mark as ghosted?" → yes. The only way the tracker ever sets `ghosted` (FR-905)."""
    days = config.ghost_after_days
    return change_status(session, app, "ghosted", now, config, note=f"No reply for {days}+ days")


def snooze_ghost(app: Application, now: datetime, config: TrackerConfig) -> None:
    """ "Not yet": set a fresh follow-up, which hides the suggestion until it comes due."""
    app.next_action = app.next_action or FOLLOW_UP
    app.next_action_due = config.today(now) + timedelta(days=config.followup_days)
    app.updated_at = now
