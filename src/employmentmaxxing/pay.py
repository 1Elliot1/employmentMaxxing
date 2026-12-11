"""Typical pay by role and place (ROADMAP item 11).

From jobs whose ads state their pay (structured fields or text the parser read; never Adzuna's
estimates), seen in the last six months: for each role profile and metro (config/metros.yaml,
including "Remote (US)"), the middle half (25th to 75th percentile) and median of the yearly pay,
in US dollars only. A range is shown only when at least `MIN_JOBS` jobs are behind it. A job counts
once per place, at the midpoint of its own range. Part-time and temporary jobs are left out, because
their hourly pay times a full year isn't what they pay.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Job
from employmentmaxxing.domain import Location
from employmentmaxxing.normalize.locations import metro_of
from employmentmaxxing.normalize.titles import has_term
from employmentmaxxing.profiles import RoleProfile

MIN_JOBS = 5
WINDOW = timedelta(days=183)
_COUNTED_ORIGINS = ("structured", "parsed")
_LEFT_OUT_TYPES = ("part_time", "temporary", "internship")
DASH = "\u2013"


@dataclass(frozen=True)
class PayRange:
    """Typical yearly pay for one role profile in one place."""

    profile_id: str
    profile_name: str
    place: str
    count: int
    low: float  # 25th percentile
    median: float
    high: float  # 75th percentile

    def text(self) -> str:
        """'$72k to $95k' with an en dash."""
        return f"{money(self.low)}{DASH}{money(self.high)}"


@dataclass(frozen=True)
class PayHint:
    """How one job's pay compares with the usual range for its role and place."""

    verdict: str  # "below", "within", "above" or "unknown" (the job states no pay)
    range: PayRange

    def text(self) -> str:
        """One sentence for the job page."""
        where = f"{self.range.profile_name} jobs in {self.range.place}"
        usual = f"{self.range.text()}, the middle half of {self.range.count} jobs with pay"
        if self.verdict == "unknown":
            return f"Usual pay for {where}: {usual}."
        lead = {"below": "Pays below", "within": "Pays within", "above": "Pays above"}[self.verdict]
        return f"{lead} the usual range for {where} ({usual})."


def money(value: float) -> str:
    """$95,000 -> '$95k'; $1,250 -> '$1,250'."""
    return f"${int(value / 1000 + 0.5)}k" if value >= 10_000 else f"${int(value + 0.5):,}"


def yearly_pay(job: Job) -> float | None:
    """The job's stated yearly pay in US dollars (the midpoint of its range), or None if it doesn't count."""
    if job.salary_origin not in _COUNTED_ORIGINS or job.salary_currency != "USD":
        return None
    if job.employment_type in _LEFT_OUT_TYPES:
        return None
    values = [v for v in (job.salary_annual_min, job.salary_annual_max) if v is not None and v > 0]
    return sum(values) / len(values) if values else None


def places(job: Job) -> list[str]:
    """The metros a job is in (a remote US job is in "Remote (US)"), each once."""
    found = (metro_of(Location.from_dict(loc)) for loc in job.locations)
    return list(dict.fromkeys(place for place in found if place))


def profiles_for(job: Job, profiles: Iterable[RoleProfile]) -> list[RoleProfile]:
    """Enabled profiles whose title terms match the job's title (and whose exclusions don't)."""
    title = job.normalized_title
    return [
        p
        for p in profiles
        if p.enabled
        and p.title_any
        and any(has_term(title, term) for term in p.title_any)
        and not any(has_term(title, term) for term in p.title_exclude)
    ]


def _paid_jobs(session: Session, now: datetime) -> Sequence[Job]:
    return session.scalars(
        select(Job).where(
            Job.salary_origin.in_(_COUNTED_ORIGINS),
            Job.salary_currency == "USD",
            Job.salary_annual_min.is_not(None),
            Job.last_seen_at >= now - WINDOW,
        )
    ).all()


def pay_ranges(
    session: Session,
    profiles: Sequence[RoleProfile],
    now: datetime,
    *,
    only: set[tuple[str, str]] | None = None,
) -> list[PayRange]:
    """Every (profile, place) with at least MIN_JOBS paid jobs, in profile order, busiest place first.

    `only` limits the work to those (profile id, place) pairs (the job page needs a few).
    """
    wanted = [p for p in profiles if only is None or any(p.id == pid for pid, _ in only)]
    groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    for job in _paid_jobs(session, now):
        pay = yearly_pay(job)
        if pay is None:
            continue
        for profile in profiles_for(job, wanted):
            for place in places(job):
                if only is None or (profile.id, place) in only:
                    groups[(profile.id, place)].append(pay)
    order = {p.id: i for i, p in enumerate(profiles)}
    names = {p.id: p.name for p in profiles}
    ranges = [
        _range(profile_id, names[profile_id], place, values)
        for (profile_id, place), values in groups.items()
        if len(values) >= MIN_JOBS
    ]
    return sorted(ranges, key=lambda r: (order[r.profile_id], -r.count, r.place))


def pay_hint(session: Session, job: Job, profiles: Sequence[RoleProfile], now: datetime) -> PayHint | None:
    """The comparison for the job page: its first matching profile and place that has a range."""
    matched, where = profiles_for(job, profiles), places(job)
    if not matched or not where:
        return None
    pairs = {(p.id, place) for p in matched for place in where}
    by_key = {(r.profile_id, r.place): r for r in pay_ranges(session, profiles, now, only=pairs)}
    for profile in matched:
        for place in where:
            found = by_key.get((profile.id, place))
            if found is None:
                continue
            pay = yearly_pay(job)
            if pay is None:
                verdict = "unknown"
            elif pay < found.low:
                verdict = "below"
            elif pay > found.high:
                verdict = "above"
            else:
                verdict = "within"
            return PayHint(verdict, found)
    return None


def _range(profile_id: str, name: str, place: str, values: list[float]) -> PayRange:
    low, median, high = statistics.quantiles(values, n=4, method="inclusive")
    return PayRange(profile_id, name, place, len(values), low, median, high)
