"""Dates: parsing source formats and choosing a job's best "first posted" date (FR-408)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from email.utils import parsedate_to_datetime

from employmentmaxxing.domain import PostedConfidence

CREDIBILITY_SLACK = timedelta(days=1)  # date-only claims can sit up to a day after first sight
REFRESH_THRESHOLD = timedelta(days=3)  # FR-408: a newer board date by more than 3 days = refreshed
FIRST_SEEN = "first_seen"

_RANK = {PostedConfidence.EXACT: 0, PostedConfidence.APPROX: 1, PostedConfidence.LOWER_BOUND: 2}
_WORKDAY = re.compile(r"(?i)posted\s+(today|yesterday|(\d+)\+?\s+days?\s+ago)")


def parse_iso(value: str | None) -> datetime | None:
    """ISO 8601 date or datetime -> aware UTC. Naive values are taken as UTC; garbage -> None."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.combine(date.fromisoformat(text[:10]), time.min)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def from_epoch(value: float | int | str | None, *, milliseconds: bool = False) -> datetime | None:
    """Unix epoch (seconds, or milliseconds for Lever) -> aware UTC."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if milliseconds:
        number /= 1000
    try:
        return datetime.fromtimestamp(number, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def parse_rfc2822(value: str | None) -> datetime | None:
    """RSS `pubDate` -> aware UTC."""
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_workday_posted(text: str | None, fetched_at: datetime) -> tuple[datetime, PostedConfidence] | None:
    """Workday relative text (FR-408 rule 5). "Posted 30+ Days Ago" is a lower bound of 31 days."""
    if not text:
        return None
    match = _WORKDAY.search(text)
    if match is None:
        return None
    word = match.group(1).lower()
    if word == "today":
        return fetched_at, PostedConfidence.APPROX
    if word == "yesterday":
        return fetched_at - timedelta(days=1), PostedConfidence.APPROX
    days = int(match.group(2))
    if "+" in match.group(1):
        return fetched_at - timedelta(days=days + 1), PostedConfidence.LOWER_BOUND
    return fetched_at - timedelta(days=days), PostedConfidence.APPROX


@dataclass(frozen=True)
class PostedClaim:
    """What one posting says about when the job was posted.

    `at` is its latest claim; `earliest_at` the earliest it ever made (boards that refresh
    dates move `at` forward, but the earliest claim stays credible).
    """

    source: str
    at: datetime
    confidence: PostedConfidence
    earliest_at: datetime | None = None
    text: str | None = None

    @property
    def first(self) -> datetime:
        """The earliest date this posting has claimed."""
        return min(self.at, self.earliest_at) if self.earliest_at else self.at


@dataclass(frozen=True)
class BestPosted:
    """The chosen `best_posted_at` with its confidence, where it came from, and the refresh flag."""

    at: datetime
    confidence: PostedConfidence
    source: str
    date_refreshed: bool


def best_posted(claims: Iterable[PostedClaim], first_seen_at: datetime) -> BestPosted:
    """FR-408: prefer a true first-published date, else the earliest credible date.

    - An `exact` claim is credible unless it is newer than when we first saw the job.
    - Otherwise take the earliest of the remaining claims and `first_seen_at` (a lower bound).
    - `date_refreshed` is set when any non-lower-bound claim is newer than the earliest known
      date (claims or first sight) by more than 3 days.
    """
    claim_list = list(claims)
    latest_credible = first_seen_at + CREDIBILITY_SLACK
    exact = [c for c in claim_list if c.confidence is PostedConfidence.EXACT and c.first <= latest_credible]
    if exact:
        chosen = min(exact, key=lambda c: c.first)
        result = (chosen.first, PostedConfidence.EXACT, chosen.source)
    else:
        options = [
            (c.first, _RANK[c.confidence], c.confidence, c.source)
            for c in claim_list
            if c.confidence is not PostedConfidence.EXACT
        ]
        options.append(
            (first_seen_at, _RANK[PostedConfidence.LOWER_BOUND], PostedConfidence.LOWER_BOUND, FIRST_SEEN)
        )
        at, _, confidence, source = min(options, key=lambda o: (o[0], o[1]))
        result = (at, confidence, source)
    earliest_known = min([first_seen_at, *(c.first for c in claim_list)])
    refreshed = any(
        c.confidence is not PostedConfidence.LOWER_BOUND and c.at > earliest_known + REFRESH_THRESHOLD
        for c in claim_list
    )
    return BestPosted(at=result[0], confidence=result[1], source=result[2], date_refreshed=refreshed)
