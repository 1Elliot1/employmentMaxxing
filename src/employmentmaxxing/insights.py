"""Insights (FR-1001..1004): the funnel, applications per week, response rates, time to first
response and source yield.

Definitions (docs/DECISIONS.md D-055):
- An application is **sent** once it has an `applied_at`. Only sent applications count in rates.
- It **got a response** when it reached screening, interviewing, offer, accepted or rejected, by a
  status change or because it was added (or imported) already there (FR-1002).
- Breakdowns use what was true **when you applied**: the snapshot's discovery source, the Real
  Job Score bucket, and the posting's age in whole days between its posted date and `applied_at`.
- Time to first response only uses real status changes, never the entry written on creation.
- Every rate shows its `n`; rates with n < 5 are greyed out as too few to mean much.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, ApplicationEvent, Job, Posting
from employmentmaxxing.scoring.engine import BUCKETS, bucket
from employmentmaxxing.sources_meta import source_name
from employmentmaxxing.tracker.documents import COVER_LETTER, RESUME, name_key, shelf, version_name
from employmentmaxxing.tracker.statuses import (
    CLOSED_STATUSES,
    METHODS,
    RESPONSE_STATUSES,
    status_label,
)

LOW_N = 5
WEEKS = 12
YIELD_DAYS = 28
FUNNEL = ("saved", "applied", "screening", "interviewing", "offer", "accepted")
AGE_BUCKETS = (
    ("0-3", "3 days or less", 3),
    ("4-7", "4\u20137 days", 7),
    ("8-14", "8\u201314 days", 14),
    ("15-30", "15\u201330 days", 30),
    ("31+", "More than 30 days", None),
)
UNKNOWN = "_unknown"
UNNAMED = "_unnamed"


@dataclass(frozen=True)
class RateRow:
    """A response rate for one group, with its sample size."""

    key: str
    label: str
    n: int
    responses: int

    @property
    def rate(self) -> float | None:
        """Responses / n, or None with no applications."""
        return self.responses / self.n if self.n else None

    @property
    def percent(self) -> str:
        """'40%', or '-' with no applications."""
        return f"{round(self.rate * 100)}%" if self.rate is not None else "\u2013"

    @property
    def low(self) -> bool:
        """Fewer than 5 applications: greyed out (FR-1002)."""
        return self.n < LOW_N


@dataclass(frozen=True)
class FunnelRow:
    """How many applications are in a status now, and how many ever got this far."""

    status: str
    label: str
    now: int
    reached: int | None


@dataclass(frozen=True)
class WeekRow:
    """Applications sent in one week (weeks start on Monday, in your time zone)."""

    start: date
    count: int

    @property
    def label(self) -> str:
        """'Dec 7'."""
        return f"{self.start:%b} {self.start.day}"


@dataclass(frozen=True)
class MedianRow:
    """Median days from applying to the first response, for one source."""

    key: str
    label: str
    n: int
    median_days: float

    @property
    def low(self) -> bool:
        """Fewer than 5 responses."""
        return self.n < LOW_N


@dataclass(frozen=True)
class YieldRow:
    """New jobs from one source over the last four weeks."""

    source: str
    label: str
    total: int
    verified: int
    exact: int

    @property
    def per_week(self) -> float:
        """Average new jobs a week."""
        return self.total / (YIELD_DAYS / 7)

    @property
    def verified_share(self) -> str:
        """Share confirmed on the employer's own site."""
        return f"{round(100 * self.verified / self.total)}%" if self.total else "\u2013"

    @property
    def exact_share(self) -> str:
        """Share with an exact posted date."""
        return f"{round(100 * self.exact / self.total)}%" if self.total else "\u2013"


@dataclass
class Insights:
    """Everything on the Insights page."""

    total: int
    sent: int
    responses: int
    funnel: list[FunnelRow]
    weekly: list[WeekRow]
    by_source: list[RateRow]
    by_method: list[RateRow]
    by_resume: list[RateRow]
    by_cover: list[RateRow]
    by_bucket: list[RateRow]
    by_age: list[RateRow]
    time_to_response: list[MedianRow]
    source_yield: list[YieldRow]

    @property
    def max_week(self) -> int:
        """The busiest week's count (for scaling the bar chart)."""
        return max((w.count for w in self.weekly), default=0)

    @property
    def overall(self) -> RateRow:
        """The response rate over every sent application."""
        return RateRow("all", "All applications", self.sent, self.responses)


def age_bucket(days: int | None) -> str:
    """The FR-1002 posting-age bucket for an age in whole days."""
    if days is None:
        return UNKNOWN
    for key, _label, ceiling in AGE_BUCKETS:
        if ceiling is None or days <= ceiling:
            return key
    return UNKNOWN  # pragma: no cover - the last bucket has no ceiling


def age_at_apply(app: Application) -> int | None:
    """Whole days between the posting's best date (as captured) and applying."""
    posted = (app.snapshot or {}).get("best_posted_at_at_apply")
    if not posted or app.applied_at is None:
        return None
    delta = app.applied_at - datetime.fromisoformat(str(posted))
    return max(0, int(delta.total_seconds() // 86400))


def _rates(groups: dict[str, list[bool]], labels: dict[str, str], order: list[str] | None) -> list[RateRow]:
    rows = [RateRow(key, labels.get(key, key), len(v), sum(v)) for key, v in groups.items()]
    if order is not None:
        rank = {key: i for i, key in enumerate(order)}
        return sorted(rows, key=lambda r: rank.get(r.key, len(rank)))
    return sorted(rows, key=lambda r: (-r.n, r.label.lower()))


def _weekly(apps: list[Application], now: datetime, tz: tzinfo) -> list[WeekRow]:
    today = now.astimezone(tz).date()
    first = today - timedelta(days=today.weekday()) - timedelta(weeks=WEEKS - 1)
    counts = [0] * WEEKS
    for app in apps:
        if app.applied_at is None:
            continue
        index = (app.applied_at.astimezone(tz).date() - first).days // 7
        if 0 <= index < WEEKS:
            counts[index] += 1
    return [WeekRow(first + timedelta(weeks=i), counts[i]) for i in range(WEEKS)]


def _funnel(apps: list[Application], events: dict[int, list[ApplicationEvent]]) -> list[FunnelRow]:
    furthest: list[int] = []
    for app in apps:
        seen = {e.to_status for e in events.get(app.id, [])} | {app.status}
        stage = max((FUNNEL.index(s) for s in seen if s in FUNNEL), default=0)
        if app.applied_at is not None:
            stage = max(stage, FUNNEL.index("applied"))
        furthest.append(stage)
    now_counts = {s: sum(1 for a in apps if a.status == s) for s in (*FUNNEL, *CLOSED_STATUSES)}
    rows = [
        FunnelRow(s, status_label(s), now_counts[s], sum(1 for f in furthest if f >= i))
        for i, s in enumerate(FUNNEL)
    ]
    rows += [FunnelRow(s, status_label(s), now_counts[s], None) for s in CLOSED_STATUSES if s != "accepted"]
    return rows


def _source_yield(session: Session, now: datetime) -> list[YieldRow]:
    since = now - timedelta(days=YIELD_DAYS)
    rows = session.execute(
        select(Posting.source, Posting.job_id, Job.verified, Job.posted_confidence)
        .join(Job, Job.id == Posting.job_id)
        .where(Posting.first_seen_at >= since)
    )
    per_source: dict[str, dict[int, tuple[bool, str]]] = {}
    for source, job_id, verified, confidence in rows:
        per_source.setdefault(source, {})[job_id] = (bool(verified), confidence)
    result = [
        YieldRow(
            source,
            source_name(source),
            len(jobs),
            sum(1 for v, _c in jobs.values() if v),
            sum(1 for _v, c in jobs.values() if c == "exact"),
        )
        for source, jobs in per_source.items()
    ]
    return sorted(result, key=lambda r: (-r.total, r.label.lower()))


def _by_version(
    session: Session, sent: list[tuple[Application, bool]], kind: str, labels: dict[str, str]
) -> list[RateRow]:
    """Response rates by resume or cover-letter version. Names are matched whatever their capitals,
    and shown as they are in the library (or as last typed)."""
    groups: dict[str, list[bool]] = {}
    names = dict(labels)
    for app, responded in sent:
        name = version_name(app, kind)
        key = f"name:{name_key(name)}" if name else UNKNOWN
        if name:
            names[key] = name
        elif kind == COVER_LETTER and app.cover_letter:
            key = UNNAMED
        groups.setdefault(key, []).append(responded)
    for version in shelf(session, kind).versions:
        names[f"name:{name_key(version.name)}"] = version.name
    return _rates(groups, names, None)


def compute_insights(session: Session, now: datetime, tz: tzinfo) -> Insights:
    """Work out every Insights table from the tracker (and, for yield, the job list)."""
    apps = list(session.scalars(select(Application).order_by(Application.id)))
    events: dict[int, list[ApplicationEvent]] = {}
    for event in session.scalars(select(ApplicationEvent).order_by(ApplicationEvent.at, ApplicationEvent.id)):
        events.setdefault(event.application_id, []).append(event)
    by_source: dict[str, list[bool]] = {}
    by_method: dict[str, list[bool]] = {}
    by_bucket: dict[str, list[bool]] = {}
    by_age: dict[str, list[bool]] = {}
    waits: dict[str, list[float]] = {}
    source_labels: dict[str, str] = {UNKNOWN: "Added by hand"}
    sent: list[tuple[Application, bool]] = []
    for app in apps:
        if app.applied_at is None:
            continue
        history = events.get(app.id, [])
        responded = any(e.to_status in RESPONSE_STATUSES for e in history) or app.status in RESPONSE_STATUSES
        sent.append((app, responded))
        snap = app.snapshot or {}
        source = snap.get("discovery_source") or UNKNOWN
        if source != UNKNOWN:
            source_labels[source] = source_name(source)
        score = snap.get("score_at_apply")
        by_source.setdefault(source, []).append(responded)
        by_method.setdefault(app.method or UNKNOWN, []).append(responded)
        by_bucket.setdefault(bucket(int(score)).key if score is not None else UNKNOWN, []).append(responded)
        by_age.setdefault(age_bucket(age_at_apply(app)), []).append(responded)
        first = next(
            (
                e
                for e in history
                if e.from_status is not None and e.to_status in RESPONSE_STATUSES and e.at >= app.applied_at
            ),
            None,
        )
        if first is not None:
            waits.setdefault(source, []).append((first.at - app.applied_at).total_seconds() / 86400)
    bucket_labels = {b.key: b.label for _floor, b in BUCKETS} | {UNKNOWN: "No score"}
    age_labels = {key: label for key, label, _c in AGE_BUCKETS} | {UNKNOWN: "Unknown"}
    return Insights(
        total=len(apps),
        sent=len(sent),
        responses=sum(responded for _app, responded in sent),
        funnel=_funnel(apps, events),
        weekly=_weekly(apps, now, tz),
        by_source=_rates(by_source, source_labels, None),
        by_method=_rates(by_method, {**METHODS, UNKNOWN: "Not recorded"}, None),
        by_resume=_by_version(session, sent, RESUME, {UNKNOWN: "Not recorded"}),
        by_cover=_by_version(
            session, sent, COVER_LETTER, {UNKNOWN: "No cover letter", UNNAMED: "Sent, version not recorded"}
        ),
        by_bucket=_rates(by_bucket, bucket_labels, [*(b.key for _f, b in BUCKETS), UNKNOWN]),
        by_age=_rates(by_age, age_labels, [*(k for k, _l, _c in AGE_BUCKETS), UNKNOWN]),
        time_to_response=sorted(
            (
                MedianRow(key, source_labels.get(key, key), len(days), round(statistics.median(days), 1))
                for key, days in waits.items()
            ),
            key=lambda r: (-r.n, r.label.lower()),
        ),
        source_yield=_source_yield(session, now),
    )
