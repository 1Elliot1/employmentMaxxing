"""Teamtailor career-site connector (public RSS feed; docs/SOURCES.md -> "Teamtailor").

Every Teamtailor company has a career site at `{slug}.teamtailor.com` (North American companies:
`{slug}.na.teamtailor.com`, so their slug here is "name.na"). `/jobs.rss` on it lists every published
job, 100 per page (`offset`, `per_page`): title, full description, `pubDate`, a link (on the company's
own domain when it has one), `remoteStatus` and `tt:locations`. `pubDate` is the job's publish date:
it equals `datePosted` on the job page and isn't bumped for old jobs, so it's exact. The feed is
parsed with the standard library after refusing any entity declarations (a job feed has none).
Politeness: one request per second, one at a time per company.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any
from xml.etree import ElementTree

from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    PostedConfidence,
    RawPosting,
    RemoteType,
)
from employmentmaxxing.errors import NotFound, SourceError
from employmentmaxxing.normalize.dates import parse_rfc2822

PER_PAGE = 100
# "acme" or "acme.na": the part of the host before ".teamtailor.com".
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*(?:\.[a-z]{2})?$")
_JOB_ID = re.compile(r"/jobs/(\d+)")
_REMOTE = {"fully": RemoteType.REMOTE, "hybrid": RemoteType.HYBRID, "none": RemoteType.ONSITE}


def site_url(slug: str) -> str:
    """https://{slug}.teamtailor.com (raises SourceError for anything that isn't a plain slug)."""
    if not SLUG.match(slug):
        raise SourceError(f"teamtailor: {slug!r} isn't a Teamtailor company name")
    return f"https://{slug}.teamtailor.com"


def feed_url(slug: str, offset: int = 0) -> str:
    """One page of a company's job feed."""
    return f"{site_url(slug)}/jobs.rss?offset={offset}&per_page={PER_PAGE}"


class TeamtailorConnector(BaseConnector):
    """Company career sites on Teamtailor."""

    id = "teamtailor"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Teamtailor",
        attribution_url="https://www.teamtailor.com",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        good_for="Career sites on Teamtailor (many in Europe, more each year in the US), with exact dates.",
        hosts=("*.teamtailor.com",),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public jobs page."""
        return f"{site_url(slug)}/jobs"

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Every page of the company's feed, up to the page cap."""
        if not target.slug:
            raise SourceError("teamtailor: target has no company name")
        total = 0
        for page in range(ctx.max_pages):
            url = feed_url(target.slug, page * PER_PAGE)
            response = await ctx.http.request("GET", url)
            if response.status_code == 404 and page == 0:
                raise NotFound(f"teamtailor: no career site for {target.slug!r}")
            if response.status_code != 200:
                raise SourceError(f"teamtailor: HTTP {response.status_code} for {target.slug!r}")
            title, jobs = parse_feed(response.content)
            company = target.company_name or title or target.slug  # the feed's title is the company
            for job in jobs:
                yield RawPosting(data={**job, "_slug": target.slug, "_company_hint": company}, url=url)
            total += len(jobs)
            if len(jobs) < PER_PAGE:
                break
        else:
            ctx.complete = False  # stopped at the page cap before the end of the board
        ctx.board_total = total

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one feed item."""
        job = raw.data
        slug = str(job["_slug"])
        link = str(job.get("link") or "")
        found = _JOB_ID.search(link)
        job_id = found.group(1) if found else str(job.get("guid") or link)
        posted_text = job.get("pubDate") or None
        posted = parse_rfc2822(posted_text)
        remote = _REMOTE.get(str(job.get("remoteStatus") or "").lower())
        url = link or f"{site_url(slug)}/jobs"
        return NormalizedPosting(
            source=self.id,
            source_job_id=f"{slug}:{job_id}",  # ids are numbered per region, so the company is part of it
            title=str(job.get("title") or "").strip(),
            company_name=str(job.get("_company_hint") or slug),
            url=url,
            apply_url=url,
            direct_url=url,
            locations_raw=tuple(_locations(job.get("locations") or [], remote)),
            remote_hint=remote,
            posted_claim_at=posted,
            posted_confidence=PostedConfidence.EXACT if posted else None,
            posted_claim_text=posted_text if posted else None,
            description_html=str(job.get("description") or ""),
            department=job.get("department") or None,
            raw={k: v for k, v in job.items() if not k.startswith("_")},
        )


def _local(tag: str) -> str:
    """An element's name without its namespace ("{uri}city" -> "city")."""
    return tag.rsplit("}", 1)[-1]


def _child_text(element: ElementTree.Element, name: str) -> str:
    for child in element:
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def parse_feed(content: bytes) -> tuple[str, list[dict[str, Any]]]:
    """Feed bytes -> (its title, which is the company's name; the jobs as plain dicts).

    Raises SourceError for anything that isn't a job feed.
    """
    if b"<!entity" in content.lower():
        raise SourceError("teamtailor: the feed declares entities, so it wasn't read")
    try:
        # Entity declarations are refused above, Python's bundled Expat (>= 2.4.1) isn't open to entity
        # expansion, and ElementTree never fetches external entities or DTDs.
        root = ElementTree.fromstring(content)  # noqa: S314 - see the comment above
    except ElementTree.ParseError as exc:
        raise SourceError("teamtailor: didn't answer with a job feed") from exc
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise SourceError("teamtailor: didn't answer with a job feed")
    jobs: list[dict[str, Any]] = []
    for item in channel.findall("item"):
        locations = [
            {key: _child_text(place, key) for key in ("name", "city", "country")}
            for place in item.iter()
            if _local(place.tag) == "location"
        ]
        job = {
            key: _child_text(item, key)
            for key in ("title", "description", "pubDate", "link", "remoteStatus", "guid", "department")
        }
        if job["link"] or job["guid"]:
            jobs.append({**job, "locations": locations})
    return _child_text(channel, "title"), jobs


def _locations(places: list[dict[str, str]], remote: RemoteType | None) -> list[str]:
    """ "Copenhagen, Denmark" per place; remote places keep their wording ("Remote within United States")."""
    result: list[str] = []
    for place in places:
        name, city, country = place.get("name", ""), place.get("city", ""), place.get("country", "")
        if "remote" in name.lower():
            text = name
        elif remote is RemoteType.REMOTE:
            text = f"Remote, {country}" if country else "Remote"
        else:
            # The place's name is usually the English city name ("Copenhagen"); the city field is the
            # office address ("København N"). A name that only repeats the country falls back to the city.
            label = name if name and name.lower() != country.lower() else city
            text = ", ".join(part for part in (label, country) if part)
        if text and text not in result:
            result.append(text)
    if not result and remote is RemoteType.REMOTE:
        result.append("Remote")
    return result
