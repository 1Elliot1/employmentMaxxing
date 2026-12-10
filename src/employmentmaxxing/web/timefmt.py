"""Human-friendly times: relative text with the absolute local time for hover (NFR-UX-1)."""

from __future__ import annotations

from datetime import datetime, tzinfo

from employmentmaxxing.clock import ensure_utc

_UNITS = (
    (365 * 24 * 3600, "year"),
    (30 * 24 * 3600, "month"),
    (7 * 24 * 3600, "week"),
    (24 * 3600, "day"),
    (3600, "hour"),
    (60, "minute"),
)


def relative(when: datetime, now: datetime) -> str:
    """'just now', '5 minutes ago', '3 days ago', 'in 2 hours'."""
    seconds = int((ensure_utc(now) - ensure_utc(when)).total_seconds())
    future = seconds < 0
    seconds = abs(seconds)
    if seconds < 60:
        return "just now"
    for size, unit in _UNITS:
        if seconds >= size:
            count = seconds // size
            text = f"{count} {unit}{'' if count == 1 else 's'}"
            return f"in {text}" if future else f"{text} ago"
    raise AssertionError("unreachable")  # pragma: no cover


def absolute(when: datetime, tz: tzinfo) -> str:
    """'Dec 9, 2026, 3:05 PM EST' in the user's time zone."""
    local = ensure_utc(when).astimezone(tz)
    hour = local.hour % 12 or 12
    zone = local.tzname() or ""
    if " " in zone:  # Windows gives "Eastern Standard Time"; show "EST"
        zone = "".join(word[0] for word in zone.split() if word[:1].isalpha()).upper()
    return f"{local:%b} {local.day}, {local.year}, {hour}:{local:%M} {local:%p} {zone}".rstrip()
