"""The Today page (ROADMAP item 6): what to do next, on one page.

Everything here is read from data the app already keeps: applications (the daily goal and its
streak, follow-ups due, upcoming interviews), saved searches (new jobs to triage) and job scores.
The only new input is the `daily_goal` setting.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, Job, SavedSearch
from employmentmaxxing.profiles import ProfilesResult
from employmentmaxxing.scoring.engine import bucket
from employmentmaxxing.search.filters import parse_filters
from employmentmaxxing.search.service import matching_ids
from employmentmaxxing.tracker.service import FOLLOW_UP, TrackerConfig
from employmentmaxxing.tracker.statuses import CLOSED_STATUSES
from employmentmaxxing.tracker.views import AppView, attention, load_views
from employmentmaxxing.triage import QUEUE_LIMIT, unseen_ids

WEEK = 7
STREAK_LOOKBACK_DAYS = 366  # a streak longer than this shows as "a year or more"
UPCOMING_DAYS = 14
INTERVIEW_STATUSES = ("screening", "interviewing")
_INTERVIEW_WORDS = re.compile(r"\b(interview|phone screen|screening call|onsite|on-site)\b", re.IGNORECASE)
GOOD_SCORE = 55  # the floor of the Good band; Strong starts at 75 (SCORING.md §3)


@dataclass(frozen=True)
class GoalDay:
    """Applications sent on one day, and whether that met the goal."""

    day: date
    count: int
    met: bool


@dataclass
class Goal:
    """The daily goal: applications sent today, the streak, and the last seven days."""

    target: int
    today: int
    streak: int
    week: list[GoalDay] = field(default_factory=list)

    @property
    def met_today(self) -> bool:
        """Today's count has reached a non-zero goal."""
        return self.target > 0 and self.today >= self.target

    @property
    def remaining(self) -> int:
        """Applications still to send today to meet the goal."""
        return max(0, self.target - self.today)

    @property
    def streak_capped(self) -> bool:
        """The streak reaches back as far as the page looks."""
        return self.streak >= STREAK_LOOKBACK_DAYS


@dataclass(frozen=True)
class TriagePick:
    """A saved search with new jobs: matches not opened or triaged yet, the jobs its Triage goes
    through (P-035). The Saved searches page and the email count jobs found since the last visit."""

    saved_id: int
    name: str
    new: int
    strong: int
    good: int
    capped: bool = False
    """`new` reached Triage's limit, so there may be more."""


@dataclass
class TodayView:
    """Everything the Today page shows."""

    day: date
    goal: Goal
    picks: list[TriagePick]
    saved_searches: int
    unsaved_matches: int  # Strong or Good jobs not seen yet, when there is no saved search
    due: list[AppView]
    upcoming: list[AppView]


def _day_start(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, time.min, tz).astimezone(UTC)


def sent_per_day(session: Session, tz: tzinfo, first: date, last: date) -> Counter[date]:
    """Applications sent (`applied_at` set) on each local day from `first` to `last`."""
    query = select(Application.applied_at).where(
        Application.applied_at.is_not(None),
        Application.applied_at >= _day_start(first, tz),
        Application.applied_at < _day_start(last + timedelta(days=1), tz),
    )
    return Counter(at.astimezone(tz).date() for at in session.scalars(query) if at is not None)


def build_goal(session: Session, target: int, today: date, tz: tzinfo) -> Goal:
    """Today's count against the goal, the last seven days and the streak.

    The streak counts days in a row on which the goal was met, ending today when today's goal is
    already met, otherwise ending yesterday (today isn't over yet). A goal of 0 has no streak.
    """
    counts = sent_per_day(session, tz, today - timedelta(days=STREAK_LOOKBACK_DAYS), today)
    week = [
        GoalDay(day, counts[day], target > 0 and counts[day] >= target)
        for day in (today - timedelta(days=offset) for offset in range(WEEK - 1, -1, -1))
    ]
    streak = 0
    if target > 0:
        day = today if counts[today] >= target else today - timedelta(days=1)
        while streak < STREAK_LOOKBACK_DAYS and counts[day] >= target:
            streak += 1
            day -= timedelta(days=1)
    return Goal(target, counts[today], streak, week)


def triage_picks(
    session: Session,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None,
    blocklist: tuple[str, ...] = (),
) -> list[TriagePick]:
    """Saved searches with jobs not opened yet, with how many are Strong or Good.

    "New" here is what Triage goes through, so starting Triage doesn't empty Today (P-035).
    Most Strong, then most Good, then most new first.
    """
    picks = []
    for saved in session.scalars(select(SavedSearch).order_by(SavedSearch.name, SavedSearch.id)):
        ids = unseen_ids(session, saved, now=now, tz=tz, profiles=profiles, blocklist=blocklist)
        if not ids:
            continue
        bands = Counter(
            bucket(score).key
            for score in session.scalars(select(Job.score).where(Job.id.in_(ids)))
            if score is not None
        )
        picks.append(
            TriagePick(
                saved.id, saved.name, len(ids), bands["strong"], bands["good"], len(ids) >= QUEUE_LIMIT
            )
        )
    return sorted(picks, key=lambda p: (-p.strong, -p.good, -p.new, p.name.lower()))


def unseen_good_matches(
    session: Session, *, now: datetime, tz: tzinfo, blocklist: tuple[str, ...] = ()
) -> int:
    """Strong or Good jobs not seen yet, under the Search page's default filters."""
    filters = parse_filters({"min_score": [str(GOOD_SCORE)]})
    return len(matching_ids(session, filters, now=now, tz=tz, blocklist=blocklist, unseen_only=True))


def is_interview(view: AppView) -> bool:
    """An interview stage, or a next step that names an interview.

    The automatic "Follow up" set a week after applying (FR-904) is never an interview, even once
    the application has moved on to Screening (P-051)."""
    if view.status in CLOSED_STATUSES:
        return False
    step = (view.next_action or "").strip()
    if step.casefold() == FOLLOW_UP.casefold():
        return False
    return view.status in INTERVIEW_STATUSES or bool(_INTERVIEW_WORDS.search(step))


def upcoming_interviews(views: list[AppView], today: date, days: int = UPCOMING_DAYS) -> list[AppView]:
    """Interviews with a next step due after today and within `days`, soonest first.

    Steps due today or earlier are already in the follow-ups list."""
    last = today + timedelta(days=days)
    chosen = [
        v
        for v in views
        if is_interview(v) and v.next_action_due is not None and today < v.next_action_due <= last
    ]
    return sorted(chosen, key=lambda v: (v.next_action_due or today, v.id))


def build_today(
    session: Session,
    *,
    now: datetime,
    config: TrackerConfig,
    daily_goal: int,
    profiles: ProfilesResult | None,
    blocklist: tuple[str, ...] = (),
) -> TodayView:
    """Collect the Today page (reads only)."""
    today = config.today(now)
    views = load_views(session, now, config)
    saved_count = len(list(session.scalars(select(SavedSearch.id))))
    picks = triage_picks(session, now=now, tz=config.tz, profiles=profiles, blocklist=blocklist)
    unsaved = 0 if saved_count else unseen_good_matches(session, now=now, tz=config.tz, blocklist=blocklist)
    return TodayView(
        day=today,
        goal=build_goal(session, daily_goal, today, config.tz),
        picks=picks,
        saved_searches=saved_count,
        unsaved_matches=unsaved,
        due=attention(views).due,
        upcoming=upcoming_interviews(views, today),
    )
