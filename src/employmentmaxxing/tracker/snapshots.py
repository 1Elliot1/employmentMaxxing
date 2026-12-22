"""The copy of the job kept with an application (FR-902, D-053).

It's taken when the application is created and once more when it is first sent, so it shows what
you actually applied to. The fields the user typed are listed in it under "typed", so taking it
again brings the rest up to date and never replaces what they wrote (P-098). A copy from before
that list existed doesn't say, so there every field the user could have typed counts as theirs.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import tier_of
from employmentmaxxing.db.models import Application, Job, Posting
from employmentmaxxing.domain import Location
from employmentmaxxing.web.cards import salary_text

SNAPSHOT_KEYS = (
    "title",
    "company",
    "location",
    "url",
    "salary",
    "description_text",
    "description_html",
    "score_at_apply",
    "best_posted_at_at_apply",
    "discovery_source",
)
# Snapshot fields the user may correct by hand (the description stays as captured).
EDITABLE_SNAPSHOT = ("title", "company", "location", "url", "salary")
TYPED = "typed"  # which of its fields the user typed (only on a copy of a known job)


def _text(value: str | None) -> str | None:
    return (value or "").strip() or None


def _best_url(postings: Iterable[Posting]) -> str | None:
    ranked = sorted(postings, key=lambda p: (tier_of(p.source), p.closed_at is not None, p.first_seen_at))
    for posting in ranked:
        url = posting.apply_url or posting.direct_url or posting.url
        if url:
            return url
    return None


def discovery_source(postings: Iterable[Posting]) -> str | None:
    """Where the job was first found: the source of its earliest posting."""
    earliest = min(postings, key=lambda p: (p.first_seen_at, p.id), default=None)
    return earliest.source if earliest is not None else None


def empty_snapshot() -> dict[str, Any]:
    """A snapshot with every key present and nothing filled in."""
    return dict.fromkeys(SNAPSHOT_KEYS)


def snapshot_job(session: Session, job: Job) -> dict[str, Any]:
    """What the job looks like right now, kept with the application (FR-902)."""
    postings = list(session.scalars(select(Posting).where(Posting.job_id == job.id)))
    places = dict.fromkeys(Location.from_dict(loc).display() for loc in job.locations)
    return {
        "title": _text(job.title),
        "company": _text(job.company_name),
        "location": _text("; ".join(places)),
        "url": _best_url(postings),
        "salary": salary_text(job),
        "description_text": _text(job.description_text),
        "description_html": _text(job.description_html),
        "score_at_apply": job.score,
        "best_posted_at_at_apply": job.best_posted_at.isoformat(),
        "discovery_source": discovery_source(postings),
        TYPED: [],
    }


def with_typed(snapshot: Mapping[str, Any], values: Mapping[str, Any]) -> dict[str, Any]:
    """The snapshot with these values from the user, remembering which ones they changed."""
    changed = [key for key, value in values.items() if value != snapshot.get(key)]
    result = {**snapshot, **values}
    if TYPED in snapshot:
        result[TYPED] = list(dict.fromkeys([*snapshot[TYPED], *changed]))
    return result


def _theirs(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """The fields that are (or may be) the user's own."""
    if TYPED in snapshot:
        return {key: snapshot.get(key) for key in snapshot[TYPED]}
    return {key: snapshot[key] for key in EDITABLE_SNAPSHOT if snapshot.get(key) is not None}


def retake_snapshot(session: Session, app: Application, job: Job) -> None:
    """D-053: the job as it is now, with what the user typed kept (P-098)."""
    old = app.snapshot or {}
    fresh = {**snapshot_job(session, job), **_theirs(old)}
    if TYPED in old:
        fresh[TYPED] = old[TYPED]
    else:
        del fresh[TYPED]
    app.snapshot = fresh


def has_typed_fields(session: Session, app: Application, job: Job) -> bool:
    """True if the user changed anything in the copy of the job (or may have, on an old one)."""
    old = app.snapshot or {}
    if TYPED in old:
        return bool(old[TYPED])
    fresh = snapshot_job(session, job)
    return any(value != fresh[key] for key, value in _theirs(old).items())
