"""A job's posting dates, as each of its postings claims them (FR-408)."""

from __future__ import annotations

from datetime import datetime

from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence
from employmentmaxxing.normalize.dates import PostedClaim, best_posted


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value)


def update_claim(job: Job, row: Posting, posting: NormalizedPosting) -> None:
    """Replace what this posting said about the date before, keeping the earliest it ever said."""
    claims = [c for c in job.posted_claims if c.get("posting_id") != row.id]
    previous = next((c for c in job.posted_claims if c.get("posting_id") == row.id), None)
    if posting.posted_claim_at is not None and posting.posted_confidence is not None:
        at = posting.posted_claim_at
        earliest = min(at, _at(previous["earliest_at"])) if previous else at
        claims.append(
            {
                "posting_id": row.id,
                "source": row.source,
                "at": at.isoformat(),
                "earliest_at": earliest.isoformat(),
                "confidence": posting.posted_confidence.value,
                "text": posting.posted_claim_text,
            }
        )
    job.posted_claims = claims


def set_best_date(job: Job) -> None:
    """Work the job's date out from its claims and when it was first seen."""
    best = best_posted(
        [
            PostedClaim(
                source=c["source"],
                at=_at(c["at"]),
                confidence=PostedConfidence(c["confidence"]),
                earliest_at=_at(c["earliest_at"]),
            )
            for c in job.posted_claims
        ],
        job.first_seen_at,
    )
    job.best_posted_at, job.posted_confidence = best.at, best.confidence.value
    job.date_refreshed = best.date_refreshed
