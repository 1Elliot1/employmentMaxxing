"""The jobs a batch of postings is matched against (FR-407), read once per employer.

Reading every job of a company again for each new posting made the first read of a big board hold the
database for many seconds (P-070). This reads only the columns matching needs, once, and the ingestor
keeps the list current as it adds and changes jobs.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Company, Job
from employmentmaxxing.domain import Location
from employmentmaxxing.match.dedup import MatchCandidate
from employmentmaxxing.normalize.titles import normalize_title


@dataclass
class _Employer:
    """One employer's jobs by id. Several company rows can share its name."""

    jobs: dict[int, MatchCandidate] = field(default_factory=dict)


class CompanyJobs:
    """Match candidates per employer: open jobs, and any other seen since `seen_since`."""

    def __init__(self, session: Session, seen_since: datetime) -> None:
        self.session = session
        self.seen_since = seen_since
        self._employers: dict[tuple[int, str], _Employer] = {}
        self._by_company: dict[int, list[_Employer]] = defaultdict(list)

    def candidates(self, company_id: int, company_key: str) -> list[MatchCandidate]:
        """The jobs of this company and of any company row with this key."""
        key = (company_id, company_key)
        if key not in self._employers:
            self._employers[key] = self._load(company_id, company_key)
        return list(self._employers[key].jobs.values())

    def put(self, job: Job) -> None:
        """A job was added, changed or reopened: later postings of this batch match it as it is now."""
        for employer in self._by_company.get(job.company_id or 0, ()):
            employer.jobs[job.id] = MatchCandidate(
                job_id=job.id,
                normalized_title=job.normalized_title,
                primary_location_key=job.primary_location_key or "unknown",
                locations=tuple(Location.from_dict(loc) for loc in job.locations),
                best_posted_at=job.best_posted_at,
            )

    def _load(self, company_id: int, company_key: str) -> _Employer:
        employer = _Employer()
        rows = list(
            self.session.scalars(
                select(Company.id).where(or_(Company.id == company_id, Company.company_key == company_key))
            )
        )
        for row in rows:
            self._by_company[row].append(employer)
        jobs = self.session.execute(
            select(Job.id, Job.title, Job.primary_location_key, Job.locations, Job.best_posted_at)
            .where(Job.company_id.in_(rows), or_(Job.status == "open", Job.last_seen_at >= self.seen_since))
            .order_by(Job.id)
        )
        for job_id, title, place, locations, posted in jobs:
            employer.jobs[job_id] = MatchCandidate(
                job_id=job_id,
                normalized_title=normalize_title(title),  # the stored one may be from older rules
                primary_location_key=place or "unknown",
                locations=tuple(Location.from_dict(loc) for loc in locations),
                best_posted_at=posted,
            )
        return employer
