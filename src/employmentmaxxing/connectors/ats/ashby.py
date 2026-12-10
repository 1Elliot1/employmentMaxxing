"""Ashby public job posting API connector (docs/SOURCES.md -> "Ashby").

One GET per board. Only `isListed` jobs are kept. `publishedAt` is exact; compensation is
structured when the employer exposes it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import quote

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
from employmentmaxxing.errors import NotFound, SourceError
from employmentmaxxing.normalize.dates import parse_iso

API = "https://api.ashbyhq.com/posting-api/job-board/{board}"
_WORKPLACE = {"remote": RemoteType.REMOTE, "hybrid": RemoteType.HYBRID, "onsite": RemoteType.ONSITE}


class AshbyConnector(BaseConnector):
    """Company boards on Ashby."""

    id = "ashby"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Ashby",
        attribution_url="https://www.ashbyhq.com",
        per_host_concurrency=2,
        min_spacing_s=0.25,
        provides_full_description=True,
        good_for="Fast-growing startups on Ashby, with exact publish dates and often salary ranges.",
        hosts=("api.ashbyhq.com",),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public board page."""
        return f"https://jobs.ashbyhq.com/{quote(slug)}"

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Whole board in one request, compensation included."""
        if not target.slug:
            raise SourceError("ashby: target has no board name")
        url = API.format(board=quote(target.slug, safe=""))
        response = await ctx.http.request("GET", url, params={"includeCompensation": "true"})
        if response.status_code == 404:
            raise NotFound(f"ashby: no board named {target.slug!r}")
        if response.status_code != 200:
            raise SourceError(f"ashby: HTTP {response.status_code} for board {target.slug!r}")
        try:
            body = response.json()
        except ValueError as exc:
            raise SourceError("ashby: response was not valid JSON") from exc
        jobs = body.get("jobs") if isinstance(body, dict) else None
        if not isinstance(jobs, list):
            raise SourceError("ashby: response has no 'jobs' list")
        for job in jobs:
            if isinstance(job, dict) and job.get("isListed", True):
                yield RawPosting(data={**job, "_company_hint": target.company_name or target.slug}, url=url)

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Ashby job."""
        job = raw.data
        published = parse_iso(job.get("publishedAt"))
        locations = [str(job["location"])] if job.get("location") else []
        for secondary in job.get("secondaryLocations") or []:
            name = secondary.get("location") if isinstance(secondary, dict) else secondary
            if name:
                locations.append(str(name))
        workplace = str(job.get("workplaceType") or "").replace("-", "").replace(" ", "").lower()
        hint = _WORKPLACE.get(workplace) or (RemoteType.REMOTE if job.get("isRemote") is True else None)
        salary = _salary(job.get("compensation"))
        job_url = str(job.get("jobUrl") or "")
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(job["id"]),
            title=str(job.get("title") or "").strip(),
            company_name=str(job.get("_company_hint") or ""),
            url=job_url,
            apply_url=str(job.get("applyUrl") or job_url) or None,
            direct_url=job_url or None,
            locations_raw=tuple(locations),
            remote_hint=hint,
            employment_type_raw=job.get("employmentType"),
            posted_claim_at=published,
            posted_confidence=PostedConfidence.EXACT if published else None,
            posted_claim_text=job.get("publishedAt") if published else None,
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            salary_currency=salary.get("currency"),
            salary_period=salary.get("interval"),
            salary_origin=SalaryOrigin.STRUCTURED if salary else None,
            description_html=str(job.get("descriptionHtml") or job.get("descriptionPlain") or ""),
            department=job.get("department") or job.get("team"),
            raw={k: v for k, v in job.items() if k != "_company_hint"},
        )


def _salary(compensation: Any) -> dict[str, Any]:
    """The first Salary component: summary components first, then the first tier's components."""
    if not isinstance(compensation, dict):
        return {}
    components = list(compensation.get("summaryComponents") or [])
    for tier in compensation.get("compensationTiers") or []:
        if isinstance(tier, dict):
            components.extend(tier.get("components") or [])
    for component in components:
        if not isinstance(component, dict) or str(component.get("compensationType", "")).lower() != "salary":
            continue
        low, high = component.get("minValue"), component.get("maxValue")
        if low is None and high is None:
            continue
        return {
            "min": float(low) if low is not None else None,
            "max": float(high) if high is not None else None,
            "currency": component.get("currencyCode"),
            "interval": component.get("interval"),
        }
    return {}
