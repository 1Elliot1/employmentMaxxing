"""Jobvite careers-site connector (public pages; docs/SOURCES.md -> "Jobvite").

Every Jobvite company has a careers site at `https://jobs.jobvite.com/{slug}/jobs`: one HTML page
listing every open job (title, link `/{slug}/job/{id}`, a location line and the department heading
above it). Each job page carries a schema.org `JobPosting` (exact `datePosted`, places, pay when the
company fills it in, the full description). Jobvite's own XML feed is opt-in for job-board partners,
so it isn't used. Like BambooHR, the list is one request and job pages are read only for titles that
match the profiles. Some companies made `/jobs` a welcome page: theirs are read from `/{slug}/search`
(P-175). An unknown company redirects to Jobvite's search page.
Politeness: one request per second, one at a time per company.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any

from employmentmaxxing.connectors.ats.jsonld import locations_of, salary_of
from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    PostedConfidence,
    RawPosting,
    RemoteType,
    SalaryOrigin,
)
from employmentmaxxing.errors import BudgetExhausted, NotFound, RateLimited, SourceError
from employmentmaxxing.ingest.html_parser import Attributes, HtmlReader
from employmentmaxxing.ingest.html_scan import job_postings, scan_page
from employmentmaxxing.normalize.dates import parse_iso

HOST = "https://jobs.jobvite.com"
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_JOB_PATH = re.compile(r"^/(?P<slug>[^/]+)/job/(?P<id>[A-Za-z0-9]+)/?$")
_SHOWN = re.compile(r"^1\s*-\s*(\d+) of (\d+)$")  # "1-18 of 18" under a search page's list
_MANY_PLACES = re.compile(r"^\d+ locations?$", re.IGNORECASE)


def careers_url(slug: str) -> str:
    """https://jobs.jobvite.com/{slug}/jobs (raises SourceError for anything that isn't a plain slug)."""
    if not SLUG.match(slug):
        raise SourceError(f"jobvite: {slug!r} isn't a Jobvite company name")
    return f"{HOST}/{slug}/jobs"


def search_url(slug: str) -> str:
    """The same careers site's search, which lists every job when nothing is typed in it."""
    return f"{HOST}/{slug}/search"


def job_url(slug: str, job_id: str) -> str:
    """One job's page."""
    return f"{HOST}/{slug}/job/{job_id}"


class JobviteConnector(BaseConnector):
    """Company careers sites on Jobvite."""

    id = "jobvite"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Jobvite",
        attribution_url="https://www.jobvite.com",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        good_for="Careers sites on Jobvite (many mid-size US companies), with exact dates for matching jobs.",
        hosts=("jobs.jobvite.com",),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public careers page."""
        return careers_url(slug)

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """The whole list in one request, plus job pages for titles matching the profiles."""
        if not target.slug:
            raise SourceError("jobvite: target has no company name")
        url = careers_url(target.slug)
        response = await ctx.http.request("GET", url)
        if response.status_code in (301, 302, 303, 307, 308, 404):
            raise NotFound(f"jobvite: no careers site for {target.slug!r}")
        if response.status_code != 200:
            raise SourceError(f"jobvite: HTTP {response.status_code} for {target.slug!r}")
        listing = parse_list(response.text, target.slug)
        if not listing.jobs:
            url = search_url(target.slug)
            listing = await _searched(ctx, url, target.slug) or listing
        if listing.paged:
            ctx.complete = False  # the list has more pages than this one, so a missing job proves nothing
        ctx.board_total = len(listing.jobs)
        company = target.company_name or listing.company or target.slug
        details = 0
        for job in listing.jobs:
            data: dict[str, Any] = {**job, "_slug": target.slug, "_company_hint": company}
            if details < ctx.max_details and ctx.wants_detail(job["title"]):
                data["_detail"] = await _detail(ctx, job_url(target.slug, job["id"]))
                details += 1
            yield RawPosting(data=data, url=url)

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one listed job (with its JobPosting, when read)."""
        job = raw.data
        detail: dict[str, Any] = job.get("_detail") or {}
        slug, job_id = str(job["_slug"]), str(job["id"])
        url = job_url(slug, job_id)
        posted_text = detail.get("datePosted")
        posted = _date(posted_text)
        style, place = _work_style(str(job.get("location") or ""))
        if "TELECOMMUTE" in str(detail.get("jobLocationType") or "").upper():
            style = RemoteType.REMOTE
        places = locations_of(detail.get("jobLocation")) if detail else ()
        if not places and place:
            places = (place,)
        if style is RemoteType.REMOTE and not any("remote" in p.lower() for p in places):
            places = tuple(f"Remote, {p}" for p in places) or ("Remote",)
        salary = salary_of(detail.get("baseSalary"))
        employment = detail.get("employmentType")
        organization = detail.get("hiringOrganization")
        org_name = organization.get("name") if isinstance(organization, dict) else organization
        return NormalizedPosting(
            source=self.id,
            source_job_id=f"{slug}:{job_id}",
            title=str(job.get("title") or "").strip(),
            company_name=str(job.get("_company_hint") or org_name or slug),
            url=url,
            apply_url=url,
            direct_url=url,
            locations_raw=places,
            remote_hint=style,
            employment_type_raw=", ".join(employment) if isinstance(employment, list) else employment,
            posted_claim_at=posted,
            posted_confidence=PostedConfidence.EXACT if posted else None,
            posted_claim_text=posted_text if posted else None,
            valid_through=_date(detail.get("validThrough")),
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            salary_currency=salary.get("currency") or None,
            salary_period=salary.get("unit") or None,
            salary_origin=SalaryOrigin.STRUCTURED if salary else None,
            description_html=str(detail.get("description") or ""),
            department=job.get("department") or None,
            raw={k: v for k, v in job.items() if k not in ("_slug", "_company_hint")},
        )


class Listing:
    """What the careers page lists: the company's name, its jobs, and whether it has more pages."""

    def __init__(self, company: str | None, jobs: list[dict[str, str]], paged: bool) -> None:
        self.company, self.jobs, self.paged = company, jobs, paged


class _ListParser(HtmlReader):
    """Reads `.jv-job-list-name` links and `.jv-job-list-location` cells, under their `<h3>` heading."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, str]] = []
        self.logo: list[str] = []
        self.heading: list[str] = []
        self.department = ""
        self.paged = False
        self.saw_list = False
        self._in: str | None = None  # "logo", "heading", "name", "location", "shown"
        self._depth = 0
        self._href = ""
        self._around = ""  # the job link that wraps a whole row, on search pages
        self._text: list[str] = []
        self._tag = ""

    def handle_starttag(self, tag: str, attrs: Attributes) -> None:
        classes = set(str(dict(attrs).get("class") or "").split())
        if "jv-pagination" in classes:
            self.paged = True  # unless its text says this page has them all
        if "jv-job-list" in classes:
            self.saw_list = True
        self._tag = tag
        if self._in is not None:
            self._depth += 1
            if self._in == "name" and tag == "a":
                self._href = str(dict(attrs).get("href") or "")
            return
        state = None
        if "jv-logo" in classes:
            state = "logo"
        elif tag == "h3":
            state = "heading"
        elif "jv-job-list-name" in classes:
            state = "name"
        elif "jv-job-list-location" in classes:
            state = "location"
        elif "jv-pagination-text" in classes:
            state = "shown"
        link = str(dict(attrs).get("href") or "") if tag == "a" else ""
        if state is not None:
            self._in, self._depth, self._text = state, 0, []
            self._href = link or self._around
        elif tag == "a":
            self._around = link

    def handle_endtag(self, tag: str) -> None:
        self._tag = ""
        if self._in is None:
            if tag == "a":
                self._around = ""
            return
        if self._depth > 0:
            self._depth -= 1
            return
        text = " ".join(" ".join(self._text).split())
        if self._in == "logo":
            self.logo.append(text)
        elif self._in == "heading":
            self.department = text
        elif self._in == "name":
            found = _JOB_PATH.match(self._href)
            if found and text:
                self.jobs.append({"id": found.group("id"), "title": text, "department": self.department})
        elif self._in == "location" and self.jobs and "location" not in self.jobs[-1]:
            self.jobs[-1]["location"] = re.sub(r"\s+,", ",", text)
        elif self._in == "shown":
            shown = _SHOWN.match(text)
            self.paged = shown is None or shown.group(1) != shown.group(2)
        self._in = None

    def handle_data(self, data: str) -> None:
        if self._in is not None and self._tag != "title":  # a drawn logo's caption isn't the name
            self._text.append(data)


def parse_list(html: str, slug: str) -> Listing:
    """The careers page -> its listing. Raises SourceError when the page isn't a Jobvite job list."""
    parser = _ListParser()
    parser.read(html)
    if not parser.saw_list and not parser.jobs and "jv-page" not in html:
        raise SourceError(f"jobvite: {slug!r} didn't answer with a job list")
    jobs = list({job["id"]: job for job in parser.jobs}.values())
    company = re.sub(r"\s+careers$", "", parser.logo[0], flags=re.IGNORECASE) if parser.logo else ""
    return Listing(company or None, jobs, parser.paged)


async def _searched(ctx: FetchContext, url: str, slug: str) -> Listing | None:
    """The jobs on the site's search page. When it can't be read, None, and the empty list proves
    nothing: no job is closed or doubted because of it."""
    response = await ctx.http.request("GET", url)
    if response.status_code == 200:
        try:
            return parse_list(response.text, slug)
        except SourceError:
            pass
    ctx.complete = False
    return None


def _date(value: Any) -> datetime | None:
    return parse_iso(value) if isinstance(value, str) else None


def _work_style(location: str) -> tuple[RemoteType | None, str]:
    """ "Hybrid Remote, El Segundo, California" -> (HYBRID, "El Segundo, California").

    "2 Locations" names no place: the job page lists them.
    """
    text = location.strip().strip(",").strip()
    style = None
    for prefix, kind in (("hybrid remote", RemoteType.HYBRID), ("remote", RemoteType.REMOTE)):
        if text.lower().startswith(prefix):
            style, text = kind, text[len(prefix) :].strip(" ,")
            break
    if _MANY_PLACES.match(text):
        text = ""
    return style, text


async def _detail(ctx: FetchContext, url: str) -> dict[str, Any]:
    """The job page's JobPosting; {} when it can't be read."""
    try:
        response = await ctx.http.request("GET", url)
    except (RateLimited, BudgetExhausted):
        raise
    except SourceError:
        return {}
    if response.status_code != 200:
        return {}
    postings = job_postings(scan_page(response.text, url))
    return dict(postings[0]) if postings else {}
