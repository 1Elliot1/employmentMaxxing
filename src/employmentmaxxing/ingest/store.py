"""Write fetched postings into the database: match, create or update jobs (FR-203, FR-407..409).

The caller wraps one batch (one source target) in one transaction (NFR-REL-1). SQLite lets one writer
in at a time, so everything that can be read or worked out beforehand is, and the database is locked
only while the rows go in (P-070).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import tier_of
from employmentmaxxing.db.models import Company, Job, JobEvent, Posting
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence
from employmentmaxxing.ingest.company_jobs import CompanyJobs
from employmentmaxxing.match.ats_urls import AtsBoard, parse_ats_board_url, parse_ats_job_url
from employmentmaxxing.match.dedup import MatchCandidate, choose_match
from employmentmaxxing.normalize.company import company_key, is_placeholder
from employmentmaxxing.normalize.dates import PostedClaim, best_posted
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
SAME_READ = timedelta(hours=1)  # ids first seen this close together came with one refresh
READ_CHUNK = 500  # rows per IN (...) query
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
    """Stable hash of the normalized fields (not `raw`, whose noise fields change on every fetch)."""
    payload = {name: getattr(posting, name) for name in _HASH_FIELDS}
    # Relative dates ("Posted 3 Days Ago") give a different computed date on every fetch; the
    # source's own text is what tells us whether anything changed.
    payload["posted_claim"] = posting.posted_claim_text or posting.posted_claim_at
    text = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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


@dataclass
class _Item:
    """One posting of the batch, with everything worked out before the first write."""

    posting: NormalizedPosting
    row: Posting | None = None  # as stored by an earlier read
    job: Job | None = None  # held here so the session keeps it loaded
    derived: DerivedFields | None = None  # only for a new or changed posting
    columns: dict[str, Any] = field(default_factory=dict)


class Ingestor:
    """Applies batches of postings for one source to the database."""

    def __init__(self, session: Session, now: datetime) -> None:
        self.session = session
        self.now = now
        self.jobs = CompanyJobs(session, now - REPOST_LOOKBACK)
        self._batch: dict[str, _Item] = {}
        self._whole_board = False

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
        self._whole_board = complete and source in ATS_SOURCES
        self._batch = self._prepare(source, postings)
        for item in self._batch.values():
            stats.seen_ids.add(item.posting.source_job_id)
            self._ingest_one(source, company, item, stats)
        self.session.flush()
        return stats

    def _prepare(self, source: str, postings: list[NormalizedPosting]) -> dict[str, _Item]:
        """Everything that needs no write: what is stored already, and what each posting says."""
        batch = {p.source_job_id: _Item(p) for p in map(storable, postings)}
        for ids in _chunks(list(batch)):
            stored = select(Posting).where(Posting.source == source, Posting.source_job_id.in_(ids))
            for row in self.session.scalars(stored):
                batch[row.source_job_id].row = row
        by_job: dict[int, list[_Item]] = {}
        for item in batch.values():
            if item.row is not None:
                by_job.setdefault(item.row.job_id, []).append(item)
            digest = content_hash(item.posting)
            if item.row is None or item.row.content_hash != digest:
                item.derived = derive_fields(item.posting)
                item.columns = _posting_columns(source, item.posting, digest)
        for job_ids in _chunks(list(by_job)):
            for job in self.session.scalars(select(Job).where(Job.id.in_(job_ids))):
                for item in by_job[job.id]:
                    item.job = job
        return batch

    def _ingest_one(self, source: str, company: Company | None, item: _Item, stats: IngestStats) -> None:
        posting, row = item.posting, item.row
        if row is not None:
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
        derived = item.derived or derive_fields(posting)
        # A job board that hides who is hiring tells us nothing two of its jobs share (P-072).
        unnamed = company is None and is_placeholder(derived.company_name)
        company = company or self._company_for(derived)
        job = self._linked_job(source, posting)
        if job is None and not unnamed:
            job = self._matching_job(posting, derived, company)
        board = linked_board(source, posting)
        if board is not None:  # a placeholder name falls back to the board's own (P-044)
            name = "" if is_placeholder(derived.company_name) else derived.company_name
            stats.discovered.append((board, name))
        if job is None:
            job = self._new_job(company, derived)
            stats.new_jobs += 1
        else:
            stats.reposts += self._note_repost(job, source, posting, derived)
            stats.updated_jobs += 1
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

    def _linked_job(self, source: str, posting: NormalizedPosting) -> Job | None:
        """FR-407 rule 1: the job with the same ATS job behind it (either direction)."""
        ref = ats_ref_for(source, posting)
        if ref is None:
            return None
        linked = self.session.scalar(
            select(Posting.job_id).where(Posting.ats_ref == ref).order_by(Posting.id).limit(1)
        )
        return self.session.get(Job, linked) if linked is not None else None

    def _matching_job(
        self, posting: NormalizedPosting, derived: DerivedFields, company: Company
    ) -> Job | None:
        """FR-407 rules 2 and 3: the exact key, then fuzzy, within the company."""
        new = MatchCandidate(
            job_id=0,
            normalized_title=derived.normalized_title,
            primary_location_key=derived.primary_location_key,
            locations=derived.locations,
            best_posted_at=posting.posted_claim_at or self.now,
        )
        job_id = choose_match(new, self.jobs.candidates(company.id, derived.company_key))
        return self.session.get(Job, job_id) if job_id is not None else None

    def _new_job(self, company: Company, derived: DerivedFields) -> Job:
        job = Job(
            company_id=company.id,
            best_posted_at=self.now,
            posted_confidence=PostedConfidence.LOWER_BOUND.value,
            first_seen_at=self.now,
            last_seen_at=self.now,
            updated_at=self.now,
            status="open",
            **_job_columns(derived),
        )
        if not job.company_name:
            job.company_name = company.name
        self.session.add(job)
        self.session.flush()
        self.session.add(JobEvent(job_id=job.id, kind="created", at=self.now, detail={}))
        return job

    def _note_repost(self, job: Job, source: str, posting: NormalizedPosting, derived: DerivedFields) -> int:
        """FR-409: a new posting id for a known job is a repost when the job had closed, or when the
        same source listed it again. A closed job reopens. Returns 1 or 0."""
        was_closed = job.status == "closed"
        if not was_closed and not self._listed_again(job, source, posting, derived):
            if job.status == "stale":
                self._reopen(job)
            return 0  # another source's listing, or another listing of the role: not a repost
        job.repost_count += 1
        job.updated_at = self.now
        self.session.add(JobEvent(job_id=job.id, kind="reposted", at=self.now, detail={"source": source}))
        if was_closed or job.status == "stale":
            self._reopen(job)
        return 1

    def _listed_again(
        self, job: Job, source: str, posting: NormalizedPosting, derived: DerivedFields
    ) -> bool:
        """D-111: this source had the job under another id at an earlier read, and has now taken that
        listing down, or repeats it word for word beside the first. Several ids that turn up
        together, or a second listing that says something else, are a role with several openings."""
        earlier = select(Posting).where(
            Posting.job_id == job.id,
            Posting.source == source,
            Posting.first_seen_at <= self.now - SAME_READ,
        )
        known = self.session.scalars(earlier).all()
        listed = [row for row in known if self._still_listed(row, job)]
        if not listed:
            return bool(known)
        return any(self._same_listing(row, job, posting, derived) for row in listed)

    def _still_listed(self, row: Posting, job: Job) -> bool:
        if row.closed_at is not None:
            return False
        return row.source_job_id in self._batch or (not self._whole_board and job.status != "stale")

    def _same_listing(
        self, row: Posting, job: Job, posting: NormalizedPosting, derived: DerivedFields
    ) -> bool:
        """Same title, places and description. A description we don't have can't be the same."""
        item = self._batch.get(row.source_job_id)
        if item is not None:
            text = (item.derived or derive_fields(item.posting)).description_text
            title, places = item.posting.title, "; ".join(item.posting.locations_raw)
        elif job.canonical_posting_id == row.id:
            title, places, text = row.title, row.location_raw or "", job.description_text
        else:
            return False
        return bool(text) and (title.strip(), places, text) == (
            derived.title,
            "; ".join(posting.locations_raw),
            derived.description_text,
        )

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
        self._update_claims(job, row, posting)
        refreshed_before = job.date_refreshed
        best = best_posted(
            [
                PostedClaim(
                    source=c["source"],
                    at=_iso(c["at"]),
                    confidence=PostedConfidence(c["confidence"]),
                    earliest_at=_iso(c["earliest_at"]),
                )
                for c in job.posted_claims
            ],
            job.first_seen_at,
        )
        job.best_posted_at, job.posted_confidence = best.at, best.confidence.value
        job.date_refreshed = best.date_refreshed
        if best.date_refreshed and not refreshed_before:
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

    def _update_claims(self, job: Job, row: Posting, posting: NormalizedPosting) -> None:
        claims = [c for c in job.posted_claims if c.get("posting_id") != row.id]
        previous = next((c for c in job.posted_claims if c.get("posting_id") == row.id), None)
        if posting.posted_claim_at is not None and posting.posted_confidence is not None:
            at = posting.posted_claim_at
            earliest = min(at, _iso(previous["earliest_at"])) if previous else at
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


def _iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _chunks[T](values: list[T]) -> Iterator[list[T]]:
    for start in range(0, len(values), READ_CHUNK):
        yield values[start : start + READ_CHUNK]
