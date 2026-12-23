"""View models for result cards and the JSON API (FR-603, NFR-POL-4, NFR-UX-1)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, tzinfo
from typing import Any

from employmentmaxxing.connectors.registry import tier_of
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.domain import Location
from employmentmaxxing.scoring.engine import bucket
from employmentmaxxing.sources_meta import source_info
from employmentmaxxing.web import timefmt

CONFIDENCE_MARK = {"exact": "✓", "approx": "~", "lower_bound": "\u2265"}
CONFIDENCE_WORDS = {
    "exact": "exact date from the employer's system",
    "approx": "date reported by a job board, approximate",
    "lower_bound": "at least this old (first seen here)",
}
REMOTE_LABELS = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site", "unknown": ""}
EARLY_WINDOW = timedelta(days=3)


@dataclass(frozen=True)
class SourceLink:
    """A source chip: name plus a link back to the original listing (attribution)."""

    id: str
    name: str
    url: str


@dataclass(frozen=True)
class PostedBadge:
    """'3 days ago' with a confidence mark and a tooltip naming the date source."""

    iso: str
    relative: str
    absolute: str
    mark: str
    confidence: str
    tooltip: str


@dataclass
class JobCard:
    """Everything a result card renders."""

    id: int
    title: str
    company: str
    locations: list[str]
    remote: str
    posted: PostedBadge
    salary: str | None
    salary_estimated: bool
    score: int | None
    verified: bool
    sources: list[SourceLink]
    flags: list[str]
    early: bool
    state: str
    status: str
    best_url: str | None
    age_days: float = 0.0
    refresh_note: str | None = None
    score_bucket: str = ""
    score_label: str = ""
    score_tooltip: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def also_on(self) -> list[SourceLink]:
        """Sources after the first (canonical) one."""
        return self.sources[1:]

    def as_dict(self) -> dict[str, Any]:
        """JSON-friendly form."""
        return asdict(self)


def _money(value: float) -> str:
    if value >= 1000:
        thousands = value / 1000
        return f"${thousands:.0f}k" if thousands >= 10 or thousands.is_integer() else f"${thousands:.1f}k"
    return f"${value:,.0f}" if value.is_integer() else f"${value:,.2f}"


def salary_text(job: Job) -> str | None:
    """'$60k-$75k a year', '$28-$32 an hour', or None."""
    values = [v for v in (job.salary_min, job.salary_max) if v is not None]
    if not values:
        return None
    low, high = min(values), max(values)
    amount = _money(low) if low == high else f"{_money(low)}\u2013{_money(high)}"
    if job.salary_currency and job.salary_currency != "USD":
        amount = amount.replace("$", "") + f" {job.salary_currency}"
    period = {"hour": "an hour", "year": "a year", "month": "a month", "week": "a week", "day": "a day"}
    return f"{amount} {period.get(job.salary_period or '', '')}".strip()


def posted_source(job: Job) -> str | None:
    """Which source the best date came from, for the tooltip (None when it's the first-seen date)."""
    for claim in job.posted_claims:
        if datetime.fromisoformat(claim["earliest_at"]) == job.best_posted_at:
            return source_info(claim["source"]).name
    return None


def posted_badge(job: Job, now: datetime, tz: tzinfo) -> PostedBadge:
    """The posted badge for a job."""
    confidence = job.posted_confidence
    absolute = timefmt.absolute(job.best_posted_at, tz)
    source = posted_source(job)
    via = f", via {source}" if source else ""
    tooltip = f"Posted {absolute}: {CONFIDENCE_WORDS.get(confidence, confidence)}{via}"
    return PostedBadge(
        iso=job.best_posted_at.isoformat(),
        relative=timefmt.relative(job.best_posted_at, now),
        absolute=absolute,
        mark=CONFIDENCE_MARK.get(confidence, ""),
        confidence=confidence,
        tooltip=tooltip,
    )


def source_links(postings: list[Posting]) -> list[SourceLink]:
    """One chip per source, best tier first, each linking to its listing: an open one if there is one,
    since a job that was posted again keeps its closed listing too (P-104)."""
    ordered = sorted(postings, key=lambda p: (tier_of(p.source), p.closed_at is not None, p.first_seen_at))
    seen: dict[str, SourceLink] = {}
    for posting in ordered:
        if posting.source not in seen:
            info = source_info(posting.source)
            seen[posting.source] = SourceLink(posting.source, info.name, posting.url)
    return list(seen.values())


def refresh_note(job: Job, now: datetime) -> str | None:
    """FR-408: "Board shows: 1 day ago · First seen: 23 days ago" when a board refreshed the date."""
    if not job.date_refreshed or not job.posted_claims:
        return None
    board_claims = [c for c in job.posted_claims if c["confidence"] != "exact"] or job.posted_claims
    latest = max(board_claims, key=lambda c: c["at"])
    shown = timefmt.relative(datetime.fromisoformat(latest["at"]), now)
    first = timefmt.relative(job.first_seen_at, now)
    return f"{source_info(latest['source']).name} shows: {shown} · First seen: {first}"


def job_flags(job: Job) -> list[str]:
    """Plain-language flags shown on the card."""
    flags = []
    if job.repost_count:
        flags.append(f"Reposted \u00d7{job.repost_count}")
    if job.date_refreshed:
        flags.append("Date refreshed")
    if job.is_staffing:
        flags.append("Staffing agency")
    if job.disclosure == "not_current_vacancy":
        flags.append("Not a current vacancy")
    if job.contradicted:
        flags.append("Not on the company's job board")
    if job.status != "open":
        flags.append("Closed" if job.status == "closed" else "Possibly stale")
    return flags


def score_summary(job: Job, top: int = 3) -> str:
    """The card tooltip: the biggest signals by size, e.g. "+20 Live on the employer's own site · ..."."""
    lines = sorted(job.score_breakdown or [], key=lambda s: -abs(float(s["points"])))[:top]
    return " · ".join(f"{float(s['points']):+g} {s['label']}" for s in lines if float(s["points"]) != 0)


def _mode_chip(remote_type: str, locations: list[str]) -> str:
    """The work-mode chip, unless a location chip already says it ("Remote (US)")."""
    label = REMOTE_LABELS.get(remote_type, "")
    if label and any(place.startswith(label) for place in locations):
        return ""
    return label


def build_card(job: Job, postings: list[Posting], state: str, now: datetime, tz: tzinfo) -> JobCard:
    """Assemble a card."""
    locations = [Location.from_dict(loc).display() for loc in job.locations]
    links = source_links(postings)
    age = now - job.best_posted_at
    best = links[0].url if links else None
    return JobCard(
        id=job.id,
        title=job.title,
        company=job.company_name,
        locations=list(dict.fromkeys(locations)),
        remote=_mode_chip(job.remote_type, locations),
        posted=posted_badge(job, now, tz),
        salary=salary_text(job),
        salary_estimated=job.salary_origin == "predicted",
        score=job.score,
        verified=job.verified,
        sources=links,
        flags=job_flags(job),
        early=age <= EARLY_WINDOW and job.posted_confidence == "exact",
        state=state,
        status=job.status,
        best_url=best,
        age_days=round(age.total_seconds() / 86400, 2),
        refresh_note=refresh_note(job, now),
        score_bucket=bucket(job.score).key if job.score is not None else "",
        score_label=bucket(job.score).label if job.score is not None else "",
        score_tooltip=score_summary(job),
    )
