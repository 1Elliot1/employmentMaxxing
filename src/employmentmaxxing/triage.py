"""Triage mode (FR-605, FR-606): one job at a time from a saved search's unseen jobs.

Starting triage takes a snapshot of the queue (up to 200 unseen matching jobs, in the search's
own order) so that moving back and forth is stable while jobs get marked seen. Showing a job
marks it seen. The keyboard shortcuts live in static/js/app.js.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo

from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Job, SavedSearch, Setting
from employmentmaxxing.jobs import mark_seen
from employmentmaxxing.profiles import ProfilesResult
from employmentmaxxing.saved_searches import filters_of, new_job_ids
from employmentmaxxing.search.service import matching_ids

QUEUE_LIMIT = 200
QUEUE_KEY = "triage_queue:{saved_id}"


@dataclass(frozen=True)
class TriageQueue:
    """The jobs being triaged for one saved search, in order."""

    saved_id: int
    job_ids: tuple[int, ...]
    started_at: str

    def clamp(self, position: int) -> int:
        """A valid position (0 when the queue is empty)."""
        return max(0, min(position, len(self.job_ids) - 1)) if self.job_ids else 0


def unseen_ids(
    session: Session,
    saved: SavedSearch,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None,
    blocklist: tuple[str, ...] = (),
) -> list[int]:
    """The jobs a triage of this saved search would go through: unseen matches, at most 200."""
    return matching_ids(
        session,
        filters_of(saved),
        now=now,
        tz=tz,
        profiles=profiles,
        blocklist=blocklist,
        unseen_only=True,
        limit=QUEUE_LIMIT,
    )


def start_queue(
    session: Session,
    saved: SavedSearch,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None,
    blocklist: tuple[str, ...] = (),
) -> TriageQueue:
    """Snapshot the unseen jobs matching the saved search (caller commits, then marks it viewed).

    Jobs found since the search was last opened come first, so the queue starts with the "new"
    ones that Today and Saved searches count (P-013); the rest keep the search's own order.
    """
    ids = unseen_ids(session, saved, now=now, tz=tz, profiles=profiles, blocklist=blocklist)
    fresh = set(new_job_ids(session, saved, now=now, tz=tz, profiles=profiles, blocklist=blocklist))
    ids = [i for i in ids if i in fresh] + [i for i in ids if i not in fresh]
    queue = TriageQueue(saved.id, tuple(ids), now.isoformat())
    key = QUEUE_KEY.format(saved_id=saved.id)
    value = {"job_ids": list(queue.job_ids), "started_at": queue.started_at}
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value
    return queue


def load_queue(session: Session, saved_id: int) -> TriageQueue | None:
    """The queue started for this saved search, if any."""
    row = session.get(Setting, QUEUE_KEY.format(saved_id=saved_id))
    if row is None or not isinstance(row.value, dict):
        return None
    ids = tuple(int(i) for i in row.value.get("job_ids", []) if isinstance(i, int))
    return TriageQueue(saved_id, ids, str(row.value.get("started_at", "")))


def show(session: Session, queue: TriageQueue, position: int, now: datetime) -> tuple[int, Job | None]:
    """The job at a position, marked seen (FR-606). Jobs deleted since the snapshot show as None."""
    if not queue.job_ids:
        return 0, None
    position = queue.clamp(position)
    job = session.get(Job, queue.job_ids[position])
    if job is not None:
        mark_seen(session, job.id, now)
    return position, job
