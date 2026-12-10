"""The injected clock and relative/absolute time rendering (NFR-UX-1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from employmentmaxxing.clock import FrozenClock, SystemClock, ensure_utc, local_timezone
from employmentmaxxing.web.timefmt import absolute, relative

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


def test_frozen_clock_moves_only_when_told() -> None:
    clock = FrozenClock(NOW)
    assert clock.now() == NOW
    clock.advance(timedelta(days=3))
    assert clock.now() == NOW + timedelta(days=3)
    clock.set(datetime(2027, 1, 1, tzinfo=timezone(timedelta(hours=-5))))
    assert clock.now() == datetime(2027, 1, 1, 5, 0, tzinfo=UTC)


def test_system_clock_is_aware_utc() -> None:
    now = SystemClock().now()
    assert now.tzinfo is UTC


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        ensure_utc(datetime(2026, 1, 1))  # noqa: DTZ001 - deliberately naive
    with pytest.raises(ValueError, match="naive"):
        FrozenClock(datetime(2026, 1, 1))  # noqa: DTZ001 - deliberately naive


def test_local_timezone_is_derived_from_the_clock() -> None:
    assert local_timezone(FrozenClock(NOW)) is not None


@pytest.mark.parametrize(
    ("delta", "text"),
    [
        (timedelta(seconds=5), "just now"),
        (timedelta(minutes=1), "1 minute ago"),
        (timedelta(minutes=45), "45 minutes ago"),
        (timedelta(hours=2), "2 hours ago"),
        (timedelta(days=1), "1 day ago"),
        (timedelta(days=3), "3 days ago"),
        (timedelta(days=14), "2 weeks ago"),
        (timedelta(days=65), "2 months ago"),
        (timedelta(days=800), "2 years ago"),
        (timedelta(hours=-2), "in 2 hours"),
    ],
)
def test_relative_time(delta: timedelta, text: str) -> None:
    assert relative(NOW - delta, NOW) == text


def test_absolute_time_in_user_zone() -> None:
    assert absolute(NOW, ZoneInfo("America/New_York")) == "Dec 9, 2026, 10:00 AM EST"
    assert absolute(NOW.replace(hour=0, minute=5), UTC) == "Dec 9, 2026, 12:05 AM UTC"
