"""BambooHR careers-site connector (undocumented endpoints; docs/SOURCES.md -> "BambooHR").

`GET https://{slug}.bamboohr.com/careers/list` returns every open job of a company in one response
(id, title, department, location). `GET .../careers/{id}/detail` adds the description, the pay text
and `datePosted` (a date). Like Workday, details are read only for titles matching the profiles,
up to a cap per refresh; jobs without one have no date or description until they match.
`datePosted` is the opening's own posting date, so it's exact. The application form fields in the
detail response are never stored. Politeness: one request per second, one at a time per company.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import quote

from employmentmaxxing.connectors.api.common import salary_from_text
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
from employmentmaxxing.errors import BudgetExhausted, NotFound, RateLimited, SourceError
from employmentmaxxing.normalize.countries import join_place
from employmentmaxxing.normalize.dates import parse_iso


def careers_url(slug: str) -> str:
    """https://{slug}.bamboohr.com/careers"""
    return f"https://{quote(slug, safe='')}.bamboohr.com/careers"


def job_url(slug: str, job_id: str) -> str:
    """The public page of one job (also where its application form is)."""
    return f"{careers_url(slug)}/{quote(job_id, safe='')}"


class BambooHrConnector(BaseConnector):
    """Company careers sites on BambooHR."""

    id = "bamboohr"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="BambooHR",
        attribution_url="https://www.bamboohr.com",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        good_for="Small and mid-size employers on BambooHR, with exact posting dates for matching jobs.",
        hosts=("*.bamboohr.com",),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public careers page."""
        return careers_url(slug)

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """The whole board in one request, plus details for matching titles."""
        if not target.slug:
            raise SourceError("bamboohr: target has no company name")
        url = f"{careers_url(target.slug)}/list"
        response = await ctx.http.request("GET", url)
        if response.status_code == 404:
            raise NotFound(f"bamboohr: no careers site for {target.slug!r}")
        if response.status_code != 200:
            raise SourceError(f"bamboohr: HTTP {response.status_code} for {target.slug!r}")
        try:
            body = response.json()
        except ValueError as exc:
            raise SourceError(f"bamboohr: {target.slug!r} didn't answer with a job list") from exc
        jobs = body.get("result") if isinstance(body, dict) else None
        if not isinstance(jobs, list):
            raise SourceError("bamboohr: response has no 'result' list")
        ctx.board_total = len(jobs)
        company = target.company_name or target.slug
        details = 0
        for job in jobs:
            if not isinstance(job, dict) or not str(job.get("id") or "").strip():
                continue
            data: dict[str, Any] = {**job, "_slug": target.slug, "_company_hint": company}
            if details < ctx.max_details and ctx.wants_detail(str(job.get("jobOpeningName") or "")):
                data["_detail"] = await _detail(ctx, f"{job_url(target.slug, str(job['id']))}/detail")
                details += 1
            yield RawPosting(data=data, url=url)

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one BambooHR job (with its detail, when read)."""
        job = raw.data
        detail = job.get("_detail") or {}
        slug, job_id = str(job["_slug"]), str(job["id"]).strip()
        url = job_url(slug, job_id)
        posted_text = detail.get("datePosted")
        posted = parse_iso(posted_text) if isinstance(posted_text, str) else None
        remote = job.get("isRemote") is True or detail.get("isRemote") is True
        return NormalizedPosting(
            source=self.id,
            source_job_id=f"{slug}:{job_id}",  # ids count up per company, so the company is part of it
            title=str(job.get("jobOpeningName") or detail.get("jobOpeningName") or "").strip(),
            company_name=str(job.get("_company_hint") or slug),
            url=url,
            apply_url=url,
            direct_url=url,
            locations_raw=_locations(detail, job),
            remote_hint=RemoteType.REMOTE if remote else None,
            employment_type_raw=detail.get("employmentStatusLabel") or job.get("employmentStatusLabel"),
            posted_claim_at=posted,
            posted_confidence=PostedConfidence.EXACT if posted else None,
            posted_claim_text=str(posted_text) if posted else None,
            description_html=str(detail.get("description") or ""),
            department=detail.get("departmentLabel") or job.get("departmentLabel"),
            raw={k: v for k, v in job.items() if not k.startswith("_") or k == "_detail"},
            **salary_from_text(_text(detail.get("compensation"))),
        )


def _text(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def _place(location: Any, country_key: str) -> str:
    if not isinstance(location, dict):
        return ""
    region = _text(location.get("state")) or _text(location.get("province"))
    return join_place(_text(location.get("city")), region, _text(location.get(country_key)))


def _locations(detail: Mapping[str, Any], job: Mapping[str, Any]) -> tuple[str, ...]:
    """The office address (the detail's has the country), then the hiring location if it differs."""
    places = [
        _place(detail.get("location"), "addressCountry") or _place(job.get("location"), "addressCountry"),
        _place(detail.get("atsLocation"), "country") or _place(job.get("atsLocation"), "country"),
    ]
    return tuple(dict.fromkeys(p for p in places if p))


async def _detail(ctx: FetchContext, url: str) -> dict[str, Any]:
    """The job's details, without the application form; {} when they can't be read."""
    try:
        response = await ctx.http.request("GET", url)
    except (RateLimited, BudgetExhausted):
        raise
    except SourceError:
        return {}
    if response.status_code != 200:
        return {}
    try:
        body = response.json()
    except ValueError:
        return {}
    result = body.get("result") if isinstance(body, dict) else None
    opening = result.get("jobOpening") if isinstance(result, dict) else None
    return dict(opening) if isinstance(opening, dict) else {}
