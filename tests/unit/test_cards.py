"""Card helpers in web/cards.py: the posted-date badge's tooltip."""

from __future__ import annotations

from datetime import UTC, datetime

from employmentmaxxing.db.models import Job
from employmentmaxxing.web.cards import posted_badge

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=UTC)
POSTED = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def test_tooltip_names_the_source_that_gave_the_date() -> None:
    job = Job(
        best_posted_at=POSTED,
        posted_confidence="exact",
        posted_claims=[{"source": "greenhouse", "earliest_at": POSTED.isoformat()}],
    )
    tooltip = posted_badge(job, NOW, UTC).tooltip
    assert tooltip.endswith("exact date from the employer's system, via Greenhouse")


def test_first_seen_date_has_no_via_part() -> None:
    """PROBLEMS P-003: no "(first seen here), via First seen here"."""
    job = Job(best_posted_at=POSTED, posted_confidence="lower_bound", posted_claims=[])
    tooltip = posted_badge(job, NOW, UTC).tooltip
    assert tooltip.endswith("at least this old (first seen here)")
    assert "via" not in tooltip
