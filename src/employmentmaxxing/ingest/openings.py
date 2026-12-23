"""Which of a source's listings are the same opening (FR-407, FR-409, D-111, D-112).

An employer's own board gives every opening an id. Two ids that are up at the same time are one job
only when they say exactly the same; otherwise each is a job of its own (P-142). Postings that older
rules put together are taken apart when their source is next read.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property
from typing import Any, NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import tier_of
from employmentmaxxing.db.models import Job, JobEvent, Posting
from employmentmaxxing.domain import NormalizedPosting
from employmentmaxxing.ingest.claims import set_best_date
from employmentmaxxing.match.dedup import same_role
from employmentmaxxing.normalize.posting import DerivedFields, derive_fields
from employmentmaxxing.normalize.titles import normalize_title

SAME_READ = timedelta(hours=1)  # ids first seen this close together came with one refresh


class Listing(NamedTuple):
    """What a visitor reads in a listing. `text` is empty when the description wasn't read."""

    title: str
    places: str
    text: str

    def same_as(self, other: Listing) -> bool:
        """Word for word the same. A description we don't have can't be."""
        return bool(self.text) and self == other

    def differs_from(self, other: Listing) -> bool:
        """They surely say different things. Without both descriptions only the titles can tell: a
        board's short entry often words the place differently from the job's own page."""
        return self.title != other.title or (bool(self.text and other.text) and self != other)


@dataclass(eq=False)
class Item:
    """One posting of a batch, with everything worked out before the first write."""

    posting: NormalizedPosting
    row: Posting | None = None  # as stored by an earlier read
    job: Job | None = None  # held here so the session keeps it loaded
    derived: DerivedFields | None = None  # only for a new or changed posting
    columns: dict[str, Any] = field(default_factory=dict)
    old_rules: bool = False  # stored by a version that read or matched postings differently
    leaves: bool = False  # it isn't the opening its job shows

    @cached_property
    def fields(self) -> DerivedFields:
        """What the posting says, also when it hasn't changed."""
        return self.derived or derive_fields(self.posting)

    @cached_property
    def listing(self) -> Listing:
        """The posting as a visitor reads it."""
        said = self.fields
        return Listing(said.title, "; ".join(self.posting.locations_raw), said.description_text)

    @property
    def ats_ref(self) -> str | None:
        """The board job this posting is or links to."""
        stored = self.row.ats_ref if self.row is not None else None
        ref: str | None = self.columns.get("ats_ref", stored)
        return ref


class Openings:
    """One batch's listings by job, next to what the source had listed before."""

    def __init__(
        self, session: Session, now: datetime, source: str, batch: Mapping[str, Item], *, whole_board: bool
    ) -> None:
        self.session = session
        self.now = now
        self.source = source
        self.batch = batch
        self.whole_board = whole_board  # an id that isn't in the batch has been taken down
        self._by_job: dict[int, list[Item]] = defaultdict(list)
        self._unread: dict[int, list[Listing]] = {}
        for item in batch.values():
            if item.job is not None:
                self._by_job[item.job.id].append(item)

    def add(self, job: Job, item: Item, *, new: bool = False) -> None:
        """The item belongs to this job now (`new`: a job nothing else was listed under)."""
        self._by_job[job.id].append(item)
        item.job = job  # and so the session keeps it: looking a job up again needs no query
        if new:
            self._unread[job.id] = []

    def another(self, job: Job, item: Item) -> bool:
        """True when the employer's own board lists this job under another id at the same time, and
        says something else there: then the item is another opening (P-142)."""
        if tier_of(self.source) != 1:
            return False  # job sites repeat one opening under many ids
        others = [other.listing for other in self._by_job[job.id] if other is not item]
        if not self.whole_board:
            others += self._not_in_batch(job)
        return any(item.listing.differs_from(other) for other in others)

    def listed_again(self, job: Job, item: Item) -> bool:
        """D-111: this source had the job under another id at an earlier read, and has now taken that
        listing down, or repeats it word for word beside the first. Several ids that turn up
        together, or a second listing that says something else, are several openings."""
        earlier = select(Posting).where(
            Posting.job_id == job.id,
            Posting.source == self.source,
            Posting.first_seen_at <= self.now - SAME_READ,
        )
        known = self.session.scalars(earlier).all()
        listed = [row for row in known if self._still_listed(row, job)]
        if not listed:
            return bool(known)
        return any(item.listing.same_as(self._listing(row, job)) for row in listed)

    def _still_listed(self, row: Posting, job: Job) -> bool:
        if row.closed_at is not None:
            return False
        return row.source_job_id in self.batch or (not self.whole_board and job.status != "stale")

    def _listing(self, row: Posting, job: Job) -> Listing:
        """A stored posting's listing: from this batch, or as far as the database knows it."""
        item = self.batch.get(row.source_job_id)
        if item is not None:
            return item.listing
        text = job.description_text if job.canonical_posting_id == row.id else ""
        return Listing(row.title.strip(), row.location_raw or "", text)

    def _not_in_batch(self, job: Job) -> list[Listing]:
        if job.id not in self._unread:
            rows = self.session.scalars(
                select(Posting).where(Posting.job_id == job.id, Posting.source == self.source)
            )
            self._unread[job.id] = [
                self._listing(row, job)
                for row in rows
                if row.source_job_id not in self.batch and self._still_listed(row, job)
            ]
        return self._unread[job.id]

    def mark_leavers(self) -> None:
        """Find the postings that aren't the opening their job shows. Only reads."""
        for items in self._by_job.values():
            job = items[0].job
            if job is None or all(item.derived is None for item in items):
                continue
            if len(items) > 1 and tier_of(self.source) == 1:
                kept = _shown(job, items)
                for item in items:
                    item.leaves = item is not kept and item.listing.differs_from(kept.listing)
            for item in items:
                item.leaves = item.leaves or (item.old_rules and self._wrong_role(job, item))

    def _wrong_role(self, job: Job, item: Item) -> bool:
        """Joined under older title rules, and today's say it's another role (D-112)."""
        row = item.row
        if row is None or row.id == job.canonical_posting_id:
            return False
        if same_role(item.fields.normalized_title, normalize_title(job.title)):
            return False
        rows = self.session.scalars(select(Posting).where(Posting.job_id == job.id, Posting.id != row.id))
        others = list(rows)
        if not any(r.id == job.canonical_posting_id and r.closed_at is None for r in others):
            return False  # the one it was joined to is gone, so the job is this posting's now
        ref = item.ats_ref
        linked = ref is not None and any(r.ats_ref == ref for r in others)
        return tier_of(self.source) == 1 or not linked

    def take_out(self, item: Item) -> list[Posting]:
        """Remove a leaver from its job's list. Returns its row and those that link to it."""
        job, row = item.job, item.row
        if job is None or row is None:
            return []
        self._by_job[job.id].remove(item)
        return [row, *(r for r in self.linked(job, item) if r.id != row.id)]

    def linked(self, job: Job, item: Item) -> list[Posting]:
        """Other sources' postings of this job that link to exactly this listing (FR-407 rule 1)."""
        ref = item.ats_ref
        if ref is None or tier_of(self.source) != 1:
            return []
        rows = select(Posting).where(
            Posting.job_id == job.id, Posting.ats_ref == ref, Posting.source != self.source
        )
        return list(self.session.scalars(rows))


def _shown(job: Job, items: list[Item]) -> Item:
    """The listing the job's page shows. The job, and what the user did with it, stays with that one."""
    for item in items:
        if item.row is not None and item.row.id == job.canonical_posting_id:
            return item
    return next((item for item in items if item.fields.title == job.title.strip()), items[0])


def move_postings(session: Session, rows: Collection[Posting], old: Job, new: Job) -> None:
    """Give these postings to another job, and leave the old one as if they had never joined it."""
    ids = {row.id for row in rows}
    for row in rows:
        row.job_id = new.id
    moved = [c for c in old.posted_claims if c.get("posting_id") in ids]
    old.posted_claims = [c for c in old.posted_claims if c.get("posting_id") not in ids]
    new.posted_claims = [*new.posted_claims, *moved]
    session.flush()
    left = session.scalars(select(Posting).where(Posting.job_id == old.id)).all()
    if left:
        _set_first_seen(session, old, min(row.first_seen_at for row in left))
    _drop_false_reposts(session, old, left)
    set_best_date(old)
    if not old.date_refreshed:  # it only looked so beside the other listing's date
        session.execute(delete(JobEvent).where(JobEvent.job_id == old.id, JobEvent.kind == "date_refreshed"))


def _set_first_seen(session: Session, job: Job, at: datetime) -> None:
    if at <= job.first_seen_at:
        return
    job.first_seen_at = at
    created = select(JobEvent).where(JobEvent.job_id == job.id, JobEvent.kind == "created")
    for event in session.scalars(created):
        event.at = at


def _drop_false_reposts(session: Session, job: Job, rows: Collection[Posting]) -> None:
    """A repost needs the posting that came then, and an earlier one."""
    events = select(JobEvent).where(JobEvent.job_id == job.id, JobEvent.kind == "reposted")
    for event in session.scalars(events).all():
        came = any(r.first_seen_at == event.at and r.source == event.detail.get("source") for r in rows)
        if came and any(r.first_seen_at < event.at for r in rows):
            continue
        session.delete(event)
        job.repost_count = max(0, job.repost_count - 1)
