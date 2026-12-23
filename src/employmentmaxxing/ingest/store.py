"""Write fetched postings into the database: match, create or update jobs (FR-203, FR-407..409).

The caller wraps one batch (one source target) in one transaction (NFR-REL-1). SQLite lets one writer
in at a time, so everything that can be read or worked out beforehand is, and the database is locked
only while the rows go in (P-070).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import tier_of
from employmentmaxxing.db.models import Company, Job, JobEvent, Posting
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence
from employmentmaxxing.ingest.claims import set_best_date, update_claim
from employmentmaxxing.ingest.company_jobs import CompanyJobs
from employmentmaxxing.ingest.openings import Item, Openings, move_postings
from employmentmaxxing.match.ats_urls import AtsBoard, parse_ats_board_url, parse_ats_job_url
from employmentmaxxing.match.dedup import MatchCandidate, matches
from employmentmaxxing.normalize.company import company_key, is_placeholder
from employmentmaxxing.normalize.posting import DerivedFields, derive_fields, storable

# Sources whose own ids are ATS job ids (`ats_ref` = "<source>:<source_job_id>").
ATS_SOURCES = frozenset(
    {
        "greenhouse",
        "lever",
        "ashby",
        "smartrecruiters",
        "workable",
        "workday",
        "bamboohr",
        "teamtailor",
        "jobvite",
    }
)
RAW_LIMIT_BYTES = 256 * 1024
REPOST_LOOKBACK = timedelta(days=120)
READ_CHUNK = 500  # rows per IN (...) query
# Raise this when titles, places, pay, type or years are read differently, or postings are matched
# differently: every posting is then worked out again when its source is next read (D-112).
RULES = "2:"
_HASH_FIELDS = (
    "title",
    "company_name",
    "url",
    "apply_url",
    "direct_url",
    "locations_raw",
    "remote_hint",
    "employment_type_raw",
    "posted_confidence",
    "posted_claim_text",
    "valid_through",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_period",
    "salary_origin",
    "description_html",
    "department",
)


@dataclass
class IngestStats:
    """What one batch changed."""

    fetched: int = 0
    new_postings: int = 0
    updated_postings: int = 0
    unchanged_postings: int = 0
    new_jobs: int = 0
    updated_jobs: int = 0
    seen_ids: set[str] = field(default_factory=set)
    discovered: list[tuple[AtsBoard, str]] = field(default_factory=list)
    job_ids: set[int] = field(default_factory=set)  # every job this batch touched (for rescoring)
    reposts: int = 0


def ats_ref_for(source: str, posting: NormalizedPosting) -> str | None:
    """The ATS job a posting is (ATS sources) or links to (everyone else)."""
    if source in ATS_SOURCES:
        return f"{source}:{posting.source_job_id}"
    for url in (posting.direct_url, posting.apply_url, posting.url):
        ref = parse_ats_job_url(url)
        if ref is not None:
            return ref.key
    return None


def linked_board(source: str, posting: NormalizedPosting) -> AtsBoard | None:
    """FR-303: the ATS board a non-ATS posting links to, if any."""
    if source in ATS_SOURCES or source == "jsonld":
        return None
    for url in (posting.direct_url, posting.apply_url):
        board = parse_ats_board_url(url)
        if board is not None:
            return board
    return None


def content_hash(posting: NormalizedPosting) -> str:
    """Stable hash of the normalized fields (not `raw`, whose noise fields change on every fetch),
    marked with the rules it was read by."""
    payload = {name: getattr(posting, name) for name in _HASH_FIELDS}
    # Relative dates ("Posted 3 Days Ago") give a different computed date on every fetch; the
    # source's own text is what tells us whether anything changed.
    payload["posted_claim"] = posting.posted_claim_text or posting.posted_claim_at
    text = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return RULES + hashlib.sha256(text.encode("utf-8")).hexdigest()[: 64 - len(RULES)]


def truncate_raw(raw: Any, limit: int = RAW_LIMIT_BYTES) -> dict[str, Any]:
    """Keep `raw` under `limit` bytes of JSON: shorten long strings, then give up on the body."""
    data = dict(raw) if isinstance(raw, dict) else {"value": raw}
    if len(json.dumps(data, default=str).encode("utf-8")) <= limit:
        return data

    def shorten(value: Any) -> Any:
        if isinstance(value, str) and len(value) > 2000:
            return value[:2000] + "…"
        if isinstance(value, dict):
            return {k: shorten(v) for k, v in value.items()}
        if isinstance(value, list):
            return [shorten(v) for v in value]
        return value

    shortened = shorten(data)
    shortened["_truncated"] = True
    if len(json.dumps(shortened, default=str).encode("utf-8")) <= limit:
        return dict(shortened)
    return {"_truncated": True, "_note": "raw item too large to keep"}


def _salary_columns(derived: DerivedFields) -> dict[str, Any]:
    salary = derived.salary
    return {
        "salary_min": salary.min if salary else None,
        "salary_max": salary.max if salary else None,
        "salary_currency": salary.currency if salary else None,
        "salary_period": salary.period.value if salary and salary.period else None,
        "salary_annual_min": salary.annual_min if salary else None,
        "salary_annual_max": salary.annual_max if salary else None,
        "salary_origin": salary.origin.value if salary else None,
    }


def _job_columns(derived: DerivedFields) -> dict[str, Any]:
    """Job fields that come from the canonical posting."""
    return {
        "title": derived.title,
        "normalized_title": derived.normalized_title,
        "company_name": derived.company_name,
        "seniority": derived.seniority.value,
        "min_years_required": derived.min_years_required,
        "employment_type": derived.employment_type.value,
        "locations": [loc.as_dict() for loc in derived.locations],
        "location_text": derived.location_text,
        "primary_location_key": derived.primary_location_key,
        "remote_type": derived.remote_type.value,
        "remote_scope": derived.remote_scope,
        "description_html": str(derived.description_html),
        "description_text": derived.description_text,
        "is_staffing": derived.is_staffing,
        **_salary_columns(derived),
    }


def _posting_columns(source: str, posting: NormalizedPosting, digest: str) -> dict[str, Any]:
    return {
        "ats_ref": ats_ref_for(source, posting),
        "url": posting.url,
        "apply_url": posting.apply_url,
        "direct_url": posting.direct_url,
        "title": posting.title,
        "location_raw": "; ".join(posting.locations_raw) or None,
        "posted_claim_at": posting.posted_claim_at,
        "posted_claim_text": posting.posted_claim_text,
        "valid_through": posting.valid_through,
        "raw": truncate_raw(posting.raw),
        "content_hash": digest,
    }


class Ingestor:
    """Applies batches of postings for one source to the database."""

    def __init__(self, session: Session, now: datetime) -> None:
        self.session = session
        self.now = now
        self.jobs = CompanyJobs(session, now - REPOST_LOOKBACK)
        self.openings = Openings(session, now, "", {}, whole_board=False)

    def ingest(
        self,
        source: str,
        company: Company | None,
        postings: list[NormalizedPosting],
        *,
        complete: bool = True,
    ) -> IngestStats:
        """Insert or update each posting; returns counts. Does not commit. `complete` is False when
        the source was read only in part, so an id that isn't in the batch may still be listed."""
        stats = IngestStats(fetched=len(postings))
        batch = self._prepare(source, postings)
        whole = complete and source in ATS_SOURCES
        self.openings = Openings(self.session, self.now, source, batch, whole_board=whole)
        self.openings.mark_leavers()
        for item in batch.values():
            stats.seen_ids.add(item.posting.source_job_id)
            self._ingest_one(source, company, item, stats)
        self.session.flush()
        return stats

    def _prepare(self, source: str, postings: list[NormalizedPosting]) -> Mapping[str, Item]:
        """Everything that needs no write: what is stored already, and what each posting says."""
        batch = {p.source_job_id: Item(p) for p in map(storable, postings)}
        for ids in _chunks(list(batch)):
            stored = select(Posting).where(Posting.source == source, Posting.source_job_id.in_(ids))
            for row in self.session.scalars(stored):
                batch[row.source_job_id].row = row
        by_job: dict[int, list[Item]] = {}
        for item in batch.values():
            if item.row is not None:
                by_job.setdefault(item.row.job_id, []).append(item)
                item.old_rules = not item.row.content_hash.startswith(RULES)
            digest = content_hash(item.posting)
            if item.row is None or item.row.content_hash != digest:
                item.derived = derive_fields(item.posting)
                item.columns = _posting_columns(source, item.posting, digest)
        for job_ids in _chunks(list(by_job)):
            for job in self.session.scalars(select(Job).where(Job.id.in_(job_ids))):
                for item in by_job[job.id]:
                    item.job = job
        return batch

    def _ingest_one(self, source: str, company: Company | None, item: Item, stats: IngestStats) -> None:
        posting, row = item.posting, item.row
        if row is not None:
            if item.leaves:
                self._rehome(source, company, item, stats)
            row.last_seen_at = self.now
            row.missing_count = 0
            if item.job is not None:
                stats.job_ids.add(item.job.id)
                self._seen_again(item.job, row)
            if item.derived is None:
                if item.job is not None:
                    item.job.last_seen_at = self.now  # seen again; not a content change
                    self._confirm(item.job, row)
                    self.jobs.put(item.job)
                stats.unchanged_postings += 1
                return
            for name, value in item.columns.items():
                setattr(row, name, value)
            if item.job is not None:
                self._apply(item.job, row, posting, item.derived)
            stats.updated_postings += 1
            stats.updated_jobs += 1
            return
        derived = item.fields
        # A job board that hides who is hiring tells us nothing two of its jobs share (P-072).
        unnamed = company is None and is_placeholder(derived.company_name)
        company = company or self._company_for(derived)
        job = shared = self._linked_job(source, posting)
        if job is not None and self.openings.another(job, item):
            job = None  # that job is another opening on this board; the link belongs to this one
        if job is None and not unnamed:
            job = self._matching_job(item, company)
        board = linked_board(source, posting)
        if board is not None:  # a placeholder name falls back to the board's own (P-044)
            name = "" if is_placeholder(derived.company_name) else derived.company_name
            stats.discovered.append((board, name))
        if job is None:
            job = self._new_job(company, item)
            stats.new_jobs += 1
        else:
            stats.reposts += self._note_repost(job, source, item)
            self.openings.add(job, item)
            stats.updated_jobs += 1
        if shared is not None and shared.id != job.id:
            self._move(self.openings.linked(shared, item), shared, job)
            stats.job_ids.add(shared.id)
        stats.job_ids.add(job.id)
        row = Posting(
            job_id=job.id,
            source=source,
            source_job_id=posting.source_job_id,
            company_id=company.id,
            first_seen_at=self.now,
            last_seen_at=self.now,
            missing_count=0,
            **item.columns,
        )
        self.session.add(row)
        self.session.flush()
        self._apply(job, row, posting, derived)
        stats.new_postings += 1

    def _company_for(self, derived: DerivedFields) -> Company:
        """Non-ATS sources: reuse the company with this key, or create an unwatched one."""
        key = derived.company_key or company_key(derived.company_name)
        company = self.session.scalar(select(Company).where(Company.company_key == key).order_by(Company.id))
        if company is None:
            company = Company(name=derived.company_name or "Unknown", company_key=key, created_at=self.now)
            self.session.add(company)
            self.session.flush()
        return company

    def _rehome(self, source: str, company: Company | None, item: Item, stats: IngestStats) -> None:
        """Move a posting out of a job that shows another opening: to the job it does belong to, or to
        one of its own (P-142). What the user did with the old job stays there."""
        old, row = item.job, item.row
        if old is None or row is None:
            return
        rows = self.openings.take_out(item)
        company = company or self._company_for(item.fields)
        job = self._matching_job(item, company)
        if job is None:
            job = self._new_job(company, item, row.first_seen_at)
            stats.new_jobs += 1
        else:
            self.openings.add(job, item)
            if job.status != "open":
                self._reopen(job)
        self._move(rows, old, job)
        item.derived = item.fields  # fill the new job in, also when the posting hasn't changed
        stats.job_ids.add(old.id)

    def _move(self, rows: list[Posting], old: Job, new: Job) -> None:
        if rows:
            move_postings(self.session, rows, old, new)
            old.updated_at = self.now
            self.jobs.put(old)

    def _linked_job(self, source: str, posting: NormalizedPosting) -> Job | None:
        """FR-407 rule 1: the job with the same ATS job behind it (either direction)."""
        ref = ats_ref_for(source, posting)
        if ref is None:
            return None
        linked = self.session.scalar(
            select(Posting.job_id).where(Posting.ats_ref == ref).order_by(Posting.id).limit(1)
        )
        return self.session.get(Job, linked) if linked is not None else None

    def _matching_job(self, item: Item, company: Company) -> Job | None:
        """FR-407 rules 2 and 3: the exact key, then fuzzy, within the company. A job that is another
        opening on the same board is passed over."""
        derived = item.fields
        new = MatchCandidate(
            job_id=0,
            normalized_title=derived.normalized_title,
            primary_location_key=derived.primary_location_key,
            locations=derived.locations,
            best_posted_at=item.posting.posted_claim_at or self.now,
        )
        for job_id in matches(new, self.jobs.candidates(company.id, derived.company_key)):
            job = self.session.get(Job, job_id)
            if job is not None and not self.openings.another(job, item):
                return job
        return None

    def _new_job(self, company: Company, item: Item, first_seen: datetime | None = None) -> Job:
        derived, first_seen = item.fields, first_seen or self.now
        job = Job(
            company_id=company.id,
            best_posted_at=first_seen,
            posted_confidence=PostedConfidence.LOWER_BOUND.value,
            first_seen_at=first_seen,
            last_seen_at=self.now,
            updated_at=self.now,
            status="open",
            **_job_columns(derived),
        )
        if not job.company_name:
            job.company_name = company.name
        self.session.add(job)
        self.session.flush()
        self.session.add(JobEvent(job_id=job.id, kind="created", at=first_seen, detail={}))
        self.openings.add(job, item, new=True)
        return job

    def _note_repost(self, job: Job, source: str, item: Item) -> int:
        """FR-409: a new posting id for a known job is a repost when the job had closed, or when the
        same source listed it again. A closed job reopens. Returns 1 or 0."""
        was_closed = job.status == "closed"
        if not was_closed and not self.openings.listed_again(job, item):
            if job.status == "stale":
                self._reopen(job)
            return 0  # another source's listing, or the same one twice in one read: not a repost
        job.repost_count += 1
        job.updated_at = self.now
        self.session.add(JobEvent(job_id=job.id, kind="reposted", at=self.now, detail={"source": source}))
        if was_closed or job.status == "stale":
            self._reopen(job)
        return 1

    def _reopen(self, job: Job) -> None:
        was_closed = job.status == "closed"
        job.status, job.closed_at, job.updated_at = "open", None, self.now
        if was_closed:
            self.session.add(JobEvent(job_id=job.id, kind="reopened", at=self.now, detail={}))

    def _seen_again(self, job: Job, row: Posting) -> None:
        """A posting that had closed (or a stale job) is back: reopen without counting a repost."""
        if row.closed_at is not None:
            row.closed_at = None
            if job.status == "closed":
                self._reopen(job)
        if job.status == "stale":
            self._reopen(job)

    def _apply(self, job: Job, row: Posting, posting: NormalizedPosting, derived: DerivedFields) -> None:
        """Refresh canonical fields, posted claims, best date and verification for `job`."""
        tier = tier_of(row.source)
        canonical = self.session.get(Posting, job.canonical_posting_id) if job.canonical_posting_id else None
        if canonical is None or canonical.id == row.id or tier <= tier_of(canonical.source):
            for name, value in _job_columns(derived).items():
                setattr(job, name, value)
            if not job.company_name and canonical is None:
                job.company_name = derived.company_name
            job.canonical_posting_id = row.id
        update_claim(job, row, posting)
        refreshed_before = job.date_refreshed
        set_best_date(job)
        if job.date_refreshed and not refreshed_before:
            self.session.add(JobEvent(job_id=job.id, kind="date_refreshed", at=self.now, detail={}))
        job.last_seen_at = self.now
        job.updated_at = self.now
        self._confirm(job, row)
        self.jobs.put(job)

    def _confirm(self, job: Job, row: Posting) -> None:
        """FR-503: this read found the job on the employer's own site. Other sources say nothing about
        that, and the sweep takes the mark away when the site stops listing it."""
        if tier_of(row.source) == 1 and not job.verified:
            job.verified = True
            self.session.add(JobEvent(job_id=job.id, kind="verified", at=self.now, detail={}))


def _chunks[T](values: list[T]) -> Iterator[list[T]]:
    for start in range(0, len(values), READ_CHUNK):
        yield values[start : start + READ_CHUNK]
