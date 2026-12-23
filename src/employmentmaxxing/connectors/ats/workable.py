"""Workable public widget API connector (docs/SOURCES.md -> "Workable").

`www.workable.com/api/accounts/{slug}` may redirect to `apply.workable.com`; that redirect (and
only that one) is followed. `published_on` is exact; `created_at` alone is approx.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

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
from employmentmaxxing.normalize.countries import join_place
from employmentmaxxing.normalize.dates import parse_iso

API = "https://www.workable.com/api/accounts/{slug}"
REDIRECT_HOSTS = frozenset({"apply.workable.com"})
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


class WorkableConnector(BaseConnector):
    """Company boards on Workable."""

    id = "workable"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Workable",
        attribution_url="https://www.workable.com",
        per_host_concurrency=2,
        min_spacing_s=0.25,
        good_for="Small and mid-size companies on Workable, with exact publish dates.",
        hosts=("www.workable.com", "apply.workable.com"),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public board page."""
        return f"https://apply.workable.com/{quote(slug)}/"

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """The whole account in one request (after at most one redirect to apply.workable.com)."""
        if not target.slug:
            raise SourceError("workable: target has no account name")
        url = API.format(slug=quote(target.slug, safe=""))
        response = await ctx.http.request("GET", url, params={"details": "true"})
        if response.status_code in _REDIRECTS:
            location = urljoin(str(response.url), response.headers.get("location", ""))
            if (urlsplit(location).hostname or "").lower() not in REDIRECT_HOSTS:
                raise SourceError("workable: redirected somewhere unexpected")
            response = await ctx.http.request("GET", location)
        if response.status_code == 404:
            raise NotFound(f"workable: no account named {target.slug!r}")
        if response.status_code != 200:
            raise SourceError(f"workable: HTTP {response.status_code} for {target.slug!r}")
        try:
            body = response.json()
        except ValueError as exc:
            raise SourceError("workable: response was not valid JSON") from exc
        jobs = body.get("jobs") if isinstance(body, dict) else None
        if not isinstance(jobs, list):
            raise SourceError("workable: response has no 'jobs' list")
        company = str(body.get("name") or target.company_name or target.slug)
        for job in jobs:
            if isinstance(job, dict) and job.get("shortcode"):
                yield RawPosting(data={**job, "_slug": target.slug, "_company_hint": company}, url=url)

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Workable job."""
        job = raw.data
        slug, shortcode = str(job["_slug"]), str(job["shortcode"])
        published = parse_iso(job.get("published_on"))
        claim_at, confidence, text = published, PostedConfidence.EXACT, job.get("published_on")
        if claim_at is None:
            claim_at, confidence, text = (
                parse_iso(job.get("created_at")),
                PostedConfidence.APPROX,
                job.get("created_at"),
            )
        url = str(job.get("url") or f"https://apply.workable.com/{slug}/j/{shortcode}/")
        return NormalizedPosting(
            source=self.id,
            source_job_id=shortcode,  # shortcodes are global: job URLs are apply.workable.com/j/{shortcode}
            title=str(job.get("title") or "").strip(),
            company_name=str(job.get("_company_hint") or slug),
            url=url,
            apply_url=job.get("application_url") or url,
            direct_url=url,
            locations_raw=_locations(job),
            remote_hint=RemoteType.REMOTE if job.get("telecommuting") is True else None,
            employment_type_raw=job.get("employment_type"),
            posted_claim_at=claim_at,
            posted_confidence=confidence if claim_at else None,
            posted_claim_text=str(text) if claim_at else None,
            description_html=str(job.get("description") or ""),
            department=job.get("department"),
            raw={k: v for k, v in job.items() if not k.startswith("_")},
        )


def _locations(job: Mapping[str, Any]) -> tuple[str, ...]:
    places = []
    for location in job.get("locations") or []:
        if isinstance(location, dict) and not location.get("hidden"):
            text = join_place(location.get("city"), location.get("region"), location.get("country"))
            if text:
                places.append(text)
    if not places:
        text = join_place(job.get("city"), job.get("state"), job.get("country"))
        if text:
            places.append(text)
    return tuple(dict.fromkeys(places))
