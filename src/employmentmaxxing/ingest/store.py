"""Write fetched postings into the database: match, create or update jobs (FR-203, FR-407..409).

The caller wraps one batch (one source target) in one transaction (NFR-REL-1).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import tier_of
from employmentmaxxing.db.models import Company, Job, JobEvent, Posting
from employmentmaxxing.domain import Location, NormalizedPosting, PostedConfidence
from employmentmaxxing.match.ats_urls import AtsBoard, parse_ats_board_url, parse_ats_job_url
from employmentmaxxing.match.dedup import MatchCandidate, choose_match
from employmentmaxxing.normalize.company import company_key, is_placeholder
from employmentmaxxing.normalize.dates import PostedClaim, best_posted
from employmentmaxxing.normalize.posting import DerivedFields, derive_fields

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


def _posting_columns(source: str, posting: NormalizedPosting) -> dict[str, Any]:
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
        "content_hash": content_hash(posting),
    }


class Ingestor:
    """Applies batches of postings for one source to the database."""

    def __init__(self, session: Session, now: datetime) -> None:
        self.session = session
        self.now = now

    def ingest(self, source: str, company: Company | None, postings: list[NormalizedPosting]) -> IngestStats:
        """Insert or update each posting; returns counts. Does not commit."""
        stats = IngestStats(fetched=len(postings))
        unique = {p.source_job_id: p for p in postings}
        for posting in unique.values():
            stats.seen_ids.add(posting.source_job_id)
            self._ingest_one(source, company, posting, stats)
        self.session.flush()
        return stats

    def _ingest_one(
        self, source: str, company: Company | None, posting: NormalizedPosting, stats: IngestStats
    ) -> None:
        row = self.session.scalar(
            select(Posting).where(Posting.source == source, Posting.source_job_id == posting.source_job_id)
        )
        new_hash = content_hash(posting)
        if row is not None:
            row.last_seen_at = self.now
            row.missing_count = 0
            seen_job = self.session.get(Job, row.job_id)
            if seen_job is not None:
                stats.job_ids.add(seen_job.id)
                self._seen_again(seen_job, row)
            if row.content_hash == new_hash:
                if seen_job is not None:
                    seen_job.last_seen_at = self.now  # seen again; not a content change
                stats.unchanged_postings += 1
                return
            for name, value in _posting_columns(source, posting).items():
                setattr(row, name, value)
            job = self.session.get(Job, row.job_id)
            if job is not None:
                self._apply(job, row, posting, derive_fields(posting))
            stats.updated_postings += 1
            stats.updated_jobs += 1
            return
        derived = derive_fields(posting)
        company = company or self._company_for(derived)
        job = self._find_job(source, posting, derived, company)
        board = linked_board(source, posting)
        if board is not None:  # a placeholder name falls back to the board's own (P-044)
            name = "" if is_placeholder(derived.company_name) else derived.company_name
            stats.discovered.append((board, name))
        if job is None:
            job = self._new_job(company, derived)
            stats.new_jobs += 1
        else:
            stats.reposts += self._note_repost(job, source)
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
            **_posting_columns(source, posting),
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

    def _find_job(
        self, source: str, posting: NormalizedPosting, derived: DerivedFields, company: Company
    ) -> Job | None:
        """FR-407: same ATS job (either direction), then exact key, then fuzzy, within the company."""
        ref = ats_ref_for(source, posting)
        if ref is not None:
            match = self.session.scalar(select(Posting).where(Posting.ats_ref == ref).order_by(Posting.id))
            if match is not None:
                return self.session.get(Job, match.job_id)
        same_company = select(Company.id).where(
            or_(Company.id == company.id, Company.company_key == derived.company_key)
        )
        jobs = self.session.scalars(
            select(Job).where(
                Job.company_id.in_(same_company),
                or_(Job.status == "open", Job.last_seen_at >= self.now - REPOST_LOOKBACK),
            )
        ).all()
        new = MatchCandidate(
            job_id=0,
            normalized_title=derived.normalized_title,
            primary_location_key=derived.primary_location_key,
            locations=derived.locations,
            best_posted_at=posting.posted_claim_at or self.now,
        )
        candidates = [
            MatchCandidate(
                job_id=job.id,
                normalized_title=job.normalized_title,
                primary_location_key=job.primary_location_key or "unknown",
                locations=tuple(Location.from_dict(loc) for loc in job.locations),
                best_posted_at=job.best_posted_at,
            )
            for job in jobs
        ]
        job_id = choose_match(new, candidates)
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

    def _note_repost(self, job: Job, source: str) -> int:
        """FR-409: a new posting id for a known job is a repost when the job had closed, or when the
        same source already listed it under another id. A closed job reopens. Returns 1 or 0."""
        same_source = self.session.scalar(
            select(Posting.id).where(Posting.job_id == job.id, Posting.source == source).limit(1)
        )
        was_closed = job.status == "closed"
        if not was_closed and same_source is None:
            if job.status == "stale":
                self._reopen(job)
            return 0  # another source listing the same job: a duplicate, not a repost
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
        was_verified = job.verified
        job.verified = any(
            tier_of(p.source) == 1 and p.closed_at is None
            for p in self.session.scalars(select(Posting).where(Posting.job_id == job.id))
        )
        if job.verified and not was_verified:
            self.session.add(JobEvent(job_id=job.id, kind="verified", at=self.now, detail={}))
        job.last_seen_at = self.now
        job.updated_at = self.now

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
