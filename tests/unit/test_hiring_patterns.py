"""The arithmetic behind "How this company hires" (ROADMAP item 5, D-115)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from employmentmaxxing.hiring_patterns import OpenTime, Watched, open_time, rhythm, span, times_posted

DAY = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)


def _still_open(count: int, until: int, start: int = 0) -> list[Watched]:
    return [Watched(start, until, closed=False)] * count


def _closed(*ages: int, start: int = 0) -> list[Watched]:
    return [Watched(start, age, closed=True) for age in ages]


def test_jobs_still_open_count_too() -> None:
    """Ten jobs, five of them closed: half are gone on day 25. The closed ones alone would say 15."""
    assert open_time([*_closed(5, 10, 15, 20, 25), *_still_open(5, 40)]) == OpenTime(25, False, 10)


def test_a_job_counts_only_for_the_ages_it_was_watched_at() -> None:
    """Twenty old jobs that all stayed open say nothing about how the first month goes."""
    young = [*_closed(5, 10, 15, 20, 25), *_still_open(5, 40)]
    assert open_time([*young, *_still_open(20, 90, start=30)]) == OpenTime(25, False, 30)
    assert open_time([*young, *_still_open(20, 90, start=9)]) == OpenTime(90, True, 30)


def test_most_jobs_are_still_open() -> None:
    assert open_time(_still_open(6, 60)) == OpenTime(60, True, 6)
    assert open_time([*_still_open(6, 60), *_closed(12)]) == OpenTime(60, True, 7)
    assert open_time(_still_open(6, 900)) == OpenTime(365, True, 6)


@pytest.mark.parametrize(
    "jobs",
    [
        [],
        [Watched(age, age, closed=False) for age in range(1, 61) for _ in range(6)],  # one read: not watched
        _still_open(6, 29),  # "longer than 29 days" says nothing yet
        _closed(3, 4, 5, 6),  # too few jobs
        [*_closed(9, 9, 9, 9), *_still_open(4, 40)],  # too few of them closed
        [*_closed(3, 6, 9, 12, 15), *_still_open(1, 40)],  # fewer than five left before half were gone
    ],
)
def test_quiet_when_too_little_is_known(jobs: list[Watched]) -> None:
    assert open_time(jobs) is None


@pytest.mark.parametrize(
    ("days", "words"),
    [
        (0, "1 day"),
        (1, "1 day"),
        (13, "13 days"),
        (14, "2 weeks"),
        (25, "4 weeks"),
        (59, "8 weeks"),
        (60, "2 months"),
        (365, "12 months"),
    ],
)
def test_span(days: float, words: str) -> None:
    assert span(days) == words


@pytest.mark.parametrize(
    ("days", "words"),
    [
        (7, "every week"),
        (10.4, "every week"),
        (11, "every 2 weeks"),
        (21, "every 3 weeks"),
        (28, "monthly"),
        (31, "monthly"),
        (42, "every 6 weeks"),
        (91, "every 3 months"),
    ],
)
def test_rhythm(days: float, words: str) -> None:
    assert rhythm(days) == words


def test_openings_posted_together_are_one_time() -> None:
    dates = [DAY + timedelta(days=d) for d in (30, 0, 0.1, 3, 6.9, 33, 61)]
    assert times_posted(dates) == [DAY, DAY + timedelta(days=30), DAY + timedelta(days=61)]
    assert times_posted([]) == []


def test_the_sentences() -> None:
    assert OpenTime(22, False, 84).text() == (
        "Jobs here usually close after about 3 weeks (based on 84 jobs)."
    )
    assert (
        OpenTime(70, True, 12).text() == "Most jobs here stay open longer than 2 months (based on 12 jobs)."
    )
