"""Core value types shared by connectors, normalizers, matching and ingest.

This module has no dependencies inside the package, so every layer can import it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class PostedConfidence(StrEnum):
    """How sure we are about a "first posted" date (FR-408)."""

    EXACT = "exact"  # a true first-published field from the employer's system
    APPROX = "approx"  # a board/feed/API date, or parsed relative text
    LOWER_BOUND = "lower_bound"  # the job is at least this old (e.g. first seen, "30+ days ago")


class RemoteType(StrEnum):
    """Where the work happens (FR-403)."""

    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class EmploymentType(StrEnum):
    """Employment type (FR-404)."""

    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    TEMPORARY = "temporary"
    INTERNSHIP = "internship"
    FREELANCE = "freelance"
    UNKNOWN = "unknown"


class Seniority(StrEnum):
    """Seniority inferred from the title (FR-402)."""

    INTERN = "intern"
    ENTRY = "entry"
    MID = "mid"
    SENIOR = "senior"
    LEAD_PLUS = "lead_plus"


class SalaryOrigin(StrEnum):
    """Where a salary figure came from (FR-405). Only structured and parsed count as disclosed."""

    STRUCTURED = "structured"
    PARSED = "parsed"
    PREDICTED = "predicted"


class SalaryPeriod(StrEnum):
    """The unit a salary figure is quoted in."""

    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


@dataclass(frozen=True)
class Location:
    """One parsed location (FR-403). `remote_scope` is us, country:<CC>, worldwide or unknown."""

    city: str | None = None
    state: str | None = None
    country: str | None = None
    remote_type: RemoteType = RemoteType.UNKNOWN
    remote_scope: str = "unknown"

    def key(self) -> str:
        """Location key used by dedupe: `remote:<scope>` or `city|state`."""
        if self.remote_type is RemoteType.REMOTE:
            return f"remote:{self.remote_scope}"
        city = (self.city or "").lower()
        region = (self.state or self.country or "").lower()
        return f"{city}|{region}"

    def display(self) -> str:
        """Short human-readable form, e.g. "Brooklyn, NY", "Remote (US)", "Hybrid: Boston, MA"."""
        place = ", ".join(part for part in (self.city, self.state) if part)
        if not place:
            place = self.country or ""
        elif self.country and self.country != "US":
            place = f"{place}, {self.country}"
        if self.remote_type is RemoteType.REMOTE:
            scope = {"us": "US", "worldwide": "Anywhere"}.get(self.remote_scope)
            if scope is None and self.remote_scope.startswith("country:"):
                scope = self.remote_scope.split(":", 1)[1]
            return f"Remote ({scope})" if scope else "Remote"
        if self.remote_type is RemoteType.HYBRID:
            return f"Hybrid: {place}" if place else "Hybrid"
        return place or "Unknown"

    def as_dict(self) -> dict[str, str | None]:
        """JSON form stored in `job.locations`."""
        return {
            "city": self.city,
            "state": self.state,
            "country": self.country,
            "remote_type": self.remote_type.value,
            "remote_scope": self.remote_scope,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Location:
        """Inverse of `as_dict`."""
        return cls(
            city=data.get("city"),
            state=data.get("state"),
            country=data.get("country"),
            remote_type=RemoteType(data.get("remote_type", "unknown")),
            remote_scope=str(data.get("remote_scope", "unknown")),
        )


@dataclass(frozen=True)
class SalaryInfo:
    """A salary range with its annualized equivalent (FR-405)."""

    min: float | None
    max: float | None
    currency: str | None
    period: SalaryPeriod | None
    origin: SalaryOrigin
    annual_min: float | None = None
    annual_max: float | None = None

    @property
    def disclosed(self) -> bool:
        """Only structured and parsed salaries count as "salary disclosed"."""
        return self.origin in (SalaryOrigin.STRUCTURED, SalaryOrigin.PARSED)


@dataclass(frozen=True)
class NormalizedPosting:
    """One posting as a connector reports it: raw display values, before central normalization.

    Connectors fill this honestly; `normalize.posting.derive_fields` turns it into job fields.
    """

    source: str
    source_job_id: str
    title: str
    company_name: str
    url: str
    apply_url: str | None = None
    direct_url: str | None = None
    locations_raw: tuple[str, ...] = ()
    remote_hint: RemoteType | None = None
    employment_type_raw: str | None = None
    posted_claim_at: datetime | None = None
    posted_confidence: PostedConfidence | None = None
    posted_claim_text: str | None = None
    valid_through: datetime | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    salary_origin: SalaryOrigin | None = None
    description_html: str = ""
    department: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)
