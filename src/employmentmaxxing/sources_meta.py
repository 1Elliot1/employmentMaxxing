"""Display names and attribution links for every source id (NFR-POL-4).

Registered connectors provide their own policy; this table also covers sources whose
connectors arrive in later milestones, and the sites the scraper plugin reads.
"""

from __future__ import annotations

from dataclasses import dataclass

from employmentmaxxing.connectors.registry import REGISTRY, tier_of


@dataclass(frozen=True)
class SourceInfo:
    """How a source is named and credited in the UI."""

    id: str
    name: str
    url: str
    tier: int


_KNOWN: dict[str, tuple[str, str]] = {
    "greenhouse": ("Greenhouse", "https://www.greenhouse.com"),
    "lever": ("Lever", "https://www.lever.co"),
    "ashby": ("Ashby", "https://www.ashbyhq.com"),
    "smartrecruiters": ("SmartRecruiters", "https://www.smartrecruiters.com"),
    "workable": ("Workable", "https://www.workable.com"),
    "workday": ("Workday", "https://www.workday.com"),
    "jsonld": ("Company careers page", "https://schema.org/JobPosting"),
    "usajobs": ("USAJOBS", "https://www.usajobs.gov"),
    "adzuna": ("Adzuna", "https://www.adzuna.com"),
    "remotive": ("Remotive", "https://remotive.com"),
    "himalayas": ("Himalayas", "https://himalayas.app"),
    "jobicy": ("Jobicy", "https://jobicy.com"),
    "remoteok": ("RemoteOK", "https://remoteok.com"),
    "hackernews": ("Hacker News", "https://news.ycombinator.com/submitted?id=whoishiring"),
    "wwr": ("We Work Remotely", "https://weworkremotely.com"),
    "problogger": ("ProBlogger", "https://problogger.com/jobs/"),
    "superpath": ("Superpath", "https://jobs.superpath.co"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/jobs/"),
    "indeed": ("Indeed", "https://www.indeed.com"),
    "ziprecruiter": ("ZipRecruiter", "https://www.ziprecruiter.com"),
    "glassdoor": ("Glassdoor", "https://www.glassdoor.com"),
    "google": ("Google Jobs", "https://www.google.com/search?q=jobs"),
}


def source_info(source_id: str) -> SourceInfo:
    """Name, attribution URL and tier for a source id (unknown ids get a readable fallback)."""
    cls = REGISTRY.get(source_id)
    if cls is not None:
        return SourceInfo(source_id, cls.policy.display_name, cls.policy.attribution_url, cls.tier)
    name, url = _KNOWN.get(source_id, (source_id.replace("_", " ").title(), ""))
    return SourceInfo(source_id, name, url, tier_of(source_id))


def source_id_for(text: str) -> str:
    """A source id for a name someone typed ("We Work Remotely" → wwr); unknown text is kept as is."""
    wanted = "".join(ch for ch in text.lower() if ch.isalnum())
    for source_id in (*_KNOWN, *REGISTRY):
        info = source_info(source_id)
        if wanted in (source_id.replace("_", ""), "".join(ch for ch in info.name.lower() if ch.isalnum())):
            return source_id
    return text


def job_board_ids() -> list[str]:
    """Every job board and aggregator EmploymentMaxxing knows: all sources but the employers' own
    systems (tier 1), registered or not (the scraper's sites)."""
    return [source_id for source_id in dict.fromkeys((*REGISTRY, *_KNOWN)) if tier_of(source_id) > 1]


def source_name(source_id: str) -> str:
    """Just the display name."""
    return source_info(source_id).name
