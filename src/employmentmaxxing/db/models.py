"""SQLAlchemy models for SPEC §7.

Conventions: integer primary keys, UTC timestamps (`UTCDateTime`), JSON stored as TEXT.
Timestamps have no defaults here on purpose: services set them from the injected clock.
The FTS5 table `job_fts` and its sync triggers live in the migrations, not in this metadata.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from employmentmaxxing.db.types import UTCDateTime

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base with a stable constraint naming convention (needed for SQLite batch migrations)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy reads this class attribute
        datetime: UTCDateTime(),
        date: Date(),
        dict[str, Any]: JSON(),
        list[Any]: JSON(),
    }


class Company(Base):
    """An employer, usually identified by its ATS board."""

    __tablename__ = "company"
    __table_args__ = (UniqueConstraint("ats_type", "ats_slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    company_key: Mapped[str] = mapped_column(String(300), index=True)
    domain: Mapped[str | None] = mapped_column(String(253))
    ats_type: Mapped[str | None] = mapped_column(String(32))
    ats_slug: Mapped[str | None] = mapped_column(String(200))
    ats_meta: Mapped[dict[str, Any]] = mapped_column(default=dict)
    board_url: Mapped[str | None] = mapped_column(Text)
    watched: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    discovered_via: Mapped[str | None] = mapped_column(String(32))
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    is_staffing: Mapped[bool] = mapped_column(Boolean, default=False)
    last_checked_at: Mapped[datetime | None]
    last_check_status: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime]


class Job(Base):
    """The canonical, deduplicated opening. One job has one or more postings."""

    __tablename__ = "job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("company.id"), index=True)
    # Denormalized for the FTS5 external-content table (see docs/DECISIONS.md D-002).
    company_name: Mapped[str] = mapped_column(String(300), default="")
    title: Mapped[str] = mapped_column(Text)
    normalized_title: Mapped[str] = mapped_column(Text, default="")
    seniority: Mapped[str | None] = mapped_column(String(16))
    min_years_required: Mapped[int | None]
    employment_type: Mapped[str] = mapped_column(String(16), default="unknown")
    locations: Mapped[list[Any]] = mapped_column(default=list)
    location_text: Mapped[str] = mapped_column(Text, default="")
    primary_location_key: Mapped[str | None] = mapped_column(String(200))
    remote_type: Mapped[str] = mapped_column(String(16), default="unknown", index=True)
    remote_scope: Mapped[str] = mapped_column(String(32), default="unknown")
    salary_min: Mapped[float | None] = mapped_column(Float)
    salary_max: Mapped[float | None] = mapped_column(Float)
    salary_currency: Mapped[str | None] = mapped_column(String(3))
    salary_period: Mapped[str | None] = mapped_column(String(8))
    salary_annual_min: Mapped[float | None] = mapped_column(Float, index=True)
    salary_annual_max: Mapped[float | None] = mapped_column(Float)
    salary_origin: Mapped[str | None] = mapped_column(String(16))
    best_posted_at: Mapped[datetime] = mapped_column(index=True)
    posted_confidence: Mapped[str] = mapped_column(String(16), default="lower_bound")
    posted_claims: Mapped[list[Any]] = mapped_column(default=list)
    date_refreshed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(8), default="open", index=True)
    closed_at: Mapped[datetime | None]
    url_checked_at: Mapped[datetime | None]  # FR-504: last link check of a saved/applied job
    verified: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    contradicted: Mapped[bool] = mapped_column(Boolean, default=False)
    repost_count: Mapped[int] = mapped_column(Integer, default=0)
    is_staffing: Mapped[bool] = mapped_column(Boolean, default=False)
    disclosure: Mapped[str] = mapped_column(String(24), default="none")
    fill_by_date: Mapped[date | None]
    score: Mapped[int | None] = mapped_column(Integer, index=True)
    score_breakdown: Mapped[list[Any]] = mapped_column(default=list)
    description_html: Mapped[str] = mapped_column(Text, default="")
    description_text: Mapped[str] = mapped_column(Text, default="")
    # Not a foreign key: posting.job_id already points here, and a cycle would complicate deletes.
    canonical_posting_id: Mapped[int | None] = mapped_column(Integer)
    first_seen_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class Posting(Base):
    """One listing as one source reports it."""

    __tablename__ = "posting"
    __table_args__ = (UniqueConstraint("source", "source_job_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(32), index=True)
    source_job_id: Mapped[str] = mapped_column(String(255))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("company.id"))
    url: Mapped[str] = mapped_column(Text)
    apply_url: Mapped[str | None] = mapped_column(Text)
    direct_url: Mapped[str | None] = mapped_column(Text)
    # "greenhouse:42": the ATS job this posting is (ATS sources) or links to (others). FR-407 rule 1.
    ats_ref: Mapped[str | None] = mapped_column(String(300), index=True)
    title: Mapped[str] = mapped_column(Text)
    location_raw: Mapped[str | None] = mapped_column(Text)
    posted_claim_at: Mapped[datetime | None]
    posted_claim_text: Mapped[str | None] = mapped_column(String(200))
    valid_through: Mapped[datetime | None]
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)
    content_hash: Mapped[str] = mapped_column(String(64))
    first_seen_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    missing_count: Mapped[int] = mapped_column(Integer, default=0)
    closed_at: Mapped[datetime | None]


class JobEvent(Base):
    """Timeline entry: created, reposted, date_refreshed, closed, reopened, verified, ..."""

    __tablename__ = "job_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    at: Mapped[datetime]
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


class UserJobState(Base):
    """What the user did with a job: new, seen, saved, dismissed."""

    __tablename__ = "user_job_state"

    job_id: Mapped[int] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), primary_key=True)
    state: Mapped[str] = mapped_column(String(16), default="new")
    dismissed_reason: Mapped[str | None] = mapped_column(String(32))
    report: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime]


class RoleProfile(Base):
    """A loaded copy of one profile from role_profiles.yaml (the YAML is the source of truth)."""

    __tablename__ = "role_profile"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_at: Mapped[datetime]


class SavedSearch(Base):
    """A role profile plus filters, with "new since last viewed" tracking."""

    __tablename__ = "saved_search"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    profile_id: Mapped[str | None] = mapped_column(String(64))
    filters: Mapped[dict[str, Any]] = mapped_column(default=dict)
    notify: Mapped[bool] = mapped_column(Boolean, default=False)
    last_viewed_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class Application(Base):
    """A tracked application, with a snapshot of the posting at the time it was created."""

    __tablename__ = "application"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("job.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    applied_at: Mapped[datetime | None]
    method: Mapped[str | None] = mapped_column(String(16))
    resume_version: Mapped[str | None] = mapped_column(String(200))
    cover_letter: Mapped[bool] = mapped_column(Boolean, default=False)
    cover_letter_version: Mapped[str | None] = mapped_column(String(200))
    referral_contact: Mapped[str | None] = mapped_column(String(200))
    contact_name: Mapped[str | None] = mapped_column(String(200))
    contact_email: Mapped[str | None] = mapped_column(String(254))
    salary_expectation: Mapped[str | None] = mapped_column(String(100))
    next_action: Mapped[str | None] = mapped_column(Text)
    next_action_due: Mapped[date | None] = mapped_column(index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[Any]] = mapped_column(default=list)
    snapshot: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class ApplicationEvent(Base):
    """One status transition of an application."""

    __tablename__ = "application_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("application.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    at: Mapped[datetime]
    note: Mapped[str | None] = mapped_column(Text)


class Document(Base):
    """A resume or cover-letter version: a file with a name (ROADMAP item 8, D-116). Applications
    refer to it by name. `content` is only read when asked for, so lists stay quick."""

    __tablename__ = "document"
    __table_args__ = (UniqueConstraint("kind", "name_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(200))
    name_key: Mapped[str] = mapped_column(String(300))
    filename: Mapped[str] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime]


class Contact(Base):
    """Someone at a company: a person you know, a recruiter or a hiring manager (ROADMAP item 9).

    Kept on this computer only, like everything else; never exported to the job sources.
    """

    __tablename__ = "contact"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(200), default="")
    relationship: Mapped[str] = mapped_column(String(16), default="know")
    reach: Mapped[str] = mapped_column(String(300), default="")
    referral: Mapped[str] = mapped_column(String(16), default="not_asked")
    asked_on: Mapped[date | None]
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class AgentRun(Base):
    """One run of the Claude board finder and what it cost (D-094).

    Spend is written after every model call, so a run that stops midway still counts toward the
    monthly cap. Money is in millionths of a dollar.
    """

    __tablename__ = "agent_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(index=True)
    finished_at: Mapped[datetime | None]
    start_url: Mapped[str] = mapped_column(String(500))
    model: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16), default="running")
    calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    board_url: Mapped[str | None] = mapped_column(String(500))


class SourceRun(Base):
    """One connector run against one target (FR-202)."""

    __tablename__ = "source_run"
    __table_args__ = (Index("ix_source_run_source_started_at", "source", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    target: Mapped[str | None] = mapped_column(String(300))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(16))
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    closed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    http_calls: Mapped[int] = mapped_column(Integer, default=0)


class SourceBudget(Base):
    """Calls used by a source in the current day or month (FR-204)."""

    __tablename__ = "source_budget"

    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    period: Mapped[str] = mapped_column(String(8), primary_key=True)
    period_start: Mapped[datetime]
    calls_used: Mapped[int] = mapped_column(Integer, default=0)


class Setting(Base):
    """Small key/value store for app state that isn't user-edited config."""

    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
