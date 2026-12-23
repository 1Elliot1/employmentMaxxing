"""How a company hires, from the history the app keeps (ROADMAP item 5, D-115).

- **How long its jobs stay open:** the age by which half of them are gone. For each day of age, the
  share of the jobs watched on that day that closed gives the share still open (the Kaplan-Meier
  estimate; a job that was 10 days old when first seen joins at that age). Jobs still open count
  too: the closed ones alone gave a quarter to three quarters of the true time on simulated boards
  without dates, on new boards, and where some jobs stay up for good. Only the company's own board
  counts: elsewhere a job can vanish because the list is short. A job of unknown age is left out.
- **How often it posts one title:** times at least `ROUND_APART` apart, so ten places on one day are
  one time. Only what the employer posts itself counts, on its board or in the monthly "Who is
  hiring?" thread: other sites repeat one opening under many ids. The two aren't added up.
- **How often it lists a job again**, and in how many "Who is hiring?" threads it posted.

Each pattern stays quiet until enough is behind it, and says how much that is.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import PostedConfidence
from employmentmaxxing.ingest.store import ATS_SOURCES
from employmentmaxxing.normalize.company import is_placeholder

HACKER_NEWS = "hackernews"
MIN_JOBS = 5
MIN_TIMES = 3  # posted three times: two gaps to take a rhythm from
MIN_THREADS = 3
OFTEN_AGAIN = 0.2  # one job in five
ROUND_APART = timedelta(days=7)
FIRST_READ = timedelta(days=1)  # jobs first seen this soon after the board's first ones were there before
LONGEST = 365
WORTH_SAYING = 30  # "longer than" fewer days than this says nothing


@dataclass(frozen=True)
class OpenTime:
    """How long a company's jobs stay open."""

    days: int
    longer: bool  # more than half are still open after `days`, as far as the history goes
    jobs: int

    def text(self) -> str:
        """One sentence for the job page."""
        basis = f"(based on {self.jobs} jobs)"
        if self.longer:
            return f"Most jobs here stay open longer than {span(self.days)} {basis}."
        return f"Jobs here usually close after about {span(self.days)} {basis}."


@dataclass(frozen=True)
class Rhythm:
    """How often a company posts one title."""

    times: int
    first: datetime
    every_days: float

    def text(self, tz: tzinfo) -> str:
        """One sentence for the job page."""
        since = f"{self.first.astimezone(tz):%B %Y}"
        return f"Posts this role about {rhythm(self.every_days)} ({self.times} times since {since})."


@dataclass(frozen=True)
class CompanyPatterns:
    """What the history says about one company. Empty until enough is behind it."""

    open_time: OpenTime | None = None
    listed_again: tuple[int, int] | None = None  # jobs listed again, of all its jobs
    threads: int = 0  # "Who is hiring?" threads it posted in

    def lines(self) -> list[str]:
        """Short sentences for the company's row and its jobs' pages."""
        found = [self.open_time.text()] if self.open_time else []
        if self.listed_again:
            found.append("Often lists the same job again ({} of {} jobs).".format(*self.listed_again))
        if self.threads:
            found.append(f"Posted in {self.threads} monthly “Who is hiring?” threads on Hacker News.")
        return found


def span(days: float) -> str:
    """A length of time in words: '9 days', '3 weeks', '4 months'."""
    if days < 13.5:
        return _count(max(1, _round(days)), "day")
    if days < 59.5:
        return _count(_round(days / 7), "week")
    return _count(_round(days / 30.4), "month")


def rhythm(days: float) -> str:
    """How often, in words: 'every week', 'every 3 weeks', 'monthly', 'every 2 months'."""
    if days < 10.5:
        return "every week"
    if 26 <= days < 35:
        return "monthly"
    return f"every {span(max(days, 14))}"


def _round(value: float) -> int:
    return int(value + 0.5)


def _count(number: int, unit: str) -> str:
    return f"{number} {unit}" if number == 1 else f"{number} {unit}s"


@dataclass(frozen=True)
class Watched:
    """The ages, in days, between which a job was watched, and whether it closed at the end."""

    start: int
    end: int
    closed: bool


def open_time(jobs: Sequence[Watched]) -> OpenTime | None:
    """The age by which half the jobs are gone, or how far the history shows most of them open.

    None when fewer than MIN_JOBS were watched at some age before that, or fewer than MIN_JOBS
    closed: a handful of jobs doesn't show a habit."""
    joining = Counter(job.start + 1 for job in jobs)  # watched from the day after it was first seen
    leaving = Counter(job.end + 1 for job in jobs)
    closing = Counter(job.end for job in jobs if job.closed)
    watched, still_open, day = 0, 1.0, 0
    while day < LONGEST:
        today = watched + joining[day + 1] - leaving[day + 1]
        if today < MIN_JOBS:
            break
        day, watched = day + 1, today
        still_open *= 1 - closing[day] / watched
        if still_open <= 0.5:
            return OpenTime(day, False, len(jobs)) if sum(closing.values()) >= MIN_JOBS else None
    return OpenTime(day, True, len(jobs)) if day >= WORTH_SAYING else None


@dataclass(frozen=True)
class _Row:
    """The columns of a job that the patterns need."""

    company_id: int | None
    on_board: bool
    closed_at: datetime | None
    best_posted_at: datetime
    posted_confidence: str
    first_seen_at: datetime
    last_seen_at: datetime
    repost_count: int


def _rows(session: Session, company_ids: Collection[int]) -> dict[int, list[_Row]]:
    on_board = select(Posting.id).where(Posting.job_id == Job.id, Posting.source.in_(ATS_SOURCES)).exists()
    found = session.execute(
        select(
            Job.company_id,
            on_board,
            Job.closed_at,
            Job.best_posted_at,
            Job.posted_confidence,
            Job.first_seen_at,
            Job.last_seen_at,
            Job.repost_count,
        ).where(Job.company_id.in_(company_ids))
    )
    rows: dict[int, list[_Row]] = defaultdict(list)
    for values in found:
        row = _Row(*values)
        if row.company_id is not None:
            rows[row.company_id].append(row)
    return rows


def _watched(rows: Sequence[_Row]) -> list[Watched]:
    """The jobs of one company's board whose age is known."""
    if not rows:
        return []
    first_read = min(row.first_seen_at for row in rows)
    found = []
    for row in rows:
        posted = min(row.best_posted_at, row.first_seen_at)
        if row.posted_confidence == PostedConfidence.LOWER_BOUND and (
            posted < row.first_seen_at or row.first_seen_at - first_read <= FIRST_READ
        ):
            continue  # "30+ days ago", or no date and already there at the first read
        start = (row.first_seen_at - posted).days
        gone = row.last_seen_at
        if row.closed_at is not None and row.closed_at > gone:
            gone += (row.closed_at - gone) / 2  # it closed at some time between two reads
        end = (gone - posted).days
        if row.closed_at is not None:
            end = max(end, start + 1)
        found.append(Watched(start, end, row.closed_at is not None))
    return found


def _threads(session: Session, company_ids: Collection[int]) -> dict[int, int]:
    months: dict[int, set[tuple[int, int]]] = defaultdict(set)
    posted = select(Job.company_id, Posting.posted_claim_at, Posting.first_seen_at).join(
        Posting, Posting.job_id == Job.id
    )
    for company_id, claimed, seen in session.execute(
        posted.where(Posting.source == HACKER_NEWS, Job.company_id.in_(company_ids))
    ):
        when = claimed or seen
        if company_id is not None:
            months[company_id].add((when.year, when.month))
    return {company_id: len(found) for company_id, found in months.items()}


def company_patterns(session: Session, company_ids: Collection[int]) -> dict[int, CompanyPatterns]:
    """The patterns of these companies, for those that have any."""
    threads = _threads(session, company_ids)
    found = {}
    for company_id, rows in _rows(session, company_ids).items():
        on_board = [row for row in rows if row.on_board]
        again = sum(1 for row in on_board if row.repost_count)
        often = len(on_board) >= MIN_JOBS and again / len(on_board) >= OFTEN_AGAIN
        in_threads = threads.get(company_id, 0)
        patterns = CompanyPatterns(
            open_time=open_time(_watched(on_board)),
            listed_again=(again, len(on_board)) if often else None,
            threads=in_threads if in_threads >= MIN_THREADS else 0,
        )
        if patterns != CompanyPatterns():
            found[company_id] = patterns
    return found


def times_posted(dates: Iterable[datetime]) -> list[datetime]:
    """The dates that count as a time of their own: at least ROUND_APART after the one before."""
    times: list[datetime] = []
    for date in sorted(dates):
        if not times or date - times[-1] >= ROUND_APART:
            times.append(date)
    return times


def title_rhythm(session: Session, job: Job) -> Rhythm | None:
    """How often this job's company posts its title. None below MIN_TIMES."""
    if job.company_id is None or not job.normalized_title:
        return None
    listings = (
        select(Posting.source, Posting.posted_claim_at, Posting.first_seen_at)
        .join(Job, Job.id == Posting.job_id)
        .where(Job.company_id == job.company_id, Job.normalized_title == job.normalized_title)
        .where(Posting.source.in_([*ATS_SOURCES, HACKER_NEWS]))
    )
    dates: dict[str, list[datetime]] = defaultdict(list)
    for source, claimed, seen in session.execute(listings):
        dates[source].append(min(claimed or seen, seen))
    times = max(map(times_posted, dates.values()), key=len, default=[])
    if len(times) < MIN_TIMES:
        return None
    return Rhythm(len(times), times[0], (times[-1] - times[0]) / timedelta(days=1) / (len(times) - 1))


def job_lines(session: Session, job: Job, tz: tzinfo) -> list[str]:
    """What the job page says about how this company hires."""
    if job.company_id is None or is_placeholder(job.company_name):
        return []  # "Confidential" is many employers
    found = title_rhythm(session, job)
    patterns = company_patterns(session, [job.company_id]).get(job.company_id, CompanyPatterns())
    return ([found.text(tz)] if found else []) + patterns.lines()
