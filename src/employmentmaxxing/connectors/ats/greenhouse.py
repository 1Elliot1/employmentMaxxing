"""Greenhouse Job Board API connector (docs/SOURCES.md -> "Greenhouse").

One GET per board returns every open job with its content. `first_published` is the true
first-published date (exact); `updated_at` changes on edits, so it is only approx.
"""

from __future__ import annotations

import html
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
)
from employmentmaxxing.errors import NotFound, SourceError
from employmentmaxxing.normalize.dates import parse_iso

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
_EMPLOYMENT_KEYS = ("employment type", "job type", "type", "employment status", "time type")
_WORKPLACE_KEYS = ("workplace type", "work location type", "remote status", "location type")
_WORKPLACE = {
    "remote": RemoteType.REMOTE,
    "hybrid": RemoteType.HYBRID,
    "onsite": RemoteType.ONSITE,
    "on-site": RemoteType.ONSITE,
    "in office": RemoteType.ONSITE,
    "in-office": RemoteType.ONSITE,
}


class GreenhouseConnector(BaseConnector):
    """Company boards on Greenhouse."""

    id = "greenhouse"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Greenhouse",
        attribution_url="https://www.greenhouse.com",
        per_host_concurrency=2,
        min_spacing_s=0.25,
        provides_full_description=True,
        good_for="Career boards of many tech, media and agency employers, with true first-published dates.",
        hosts=("boards-api.greenhouse.io",),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public board page."""
        return f"https://boards.greenhouse.io/{quote(slug)}"

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """The whole board in one request (no pagination)."""
        if not target.slug:
            raise SourceError("greenhouse: target has no board token")
        url = API.format(token=quote(target.slug, safe=""))
        response = await ctx.http.request("GET", url, params={"content": "true"})
        if response.status_code == 404:
            raise NotFound(f"greenhouse: no board named {target.slug!r}")
        if response.status_code != 200:
            raise SourceError(f"greenhouse: HTTP {response.status_code} for board {target.slug!r}")
        try:
            body = response.json()
        except ValueError as exc:
            raise SourceError("greenhouse: response was not valid JSON") from exc
        jobs = body.get("jobs") if isinstance(body, dict) else None
        if not isinstance(jobs, list):
            raise SourceError("greenhouse: response has no 'jobs' list")
        for job in jobs:
            if isinstance(job, dict):
                yield RawPosting(data={**job, "_company_hint": target.company_name or target.slug}, url=url)

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Greenhouse job."""
        job = raw.data
        first_published = job.get("first_published")
        updated_at = job.get("updated_at")
        claim_at, confidence, claim_text = parse_iso(first_published), PostedConfidence.EXACT, first_published
        if claim_at is None:
            claim_at, confidence, claim_text = parse_iso(updated_at), PostedConfidence.APPROX, updated_at
        locations = []
        location = job.get("location")
        if isinstance(location, dict) and location.get("name"):
            locations.append(str(location["name"]))
        url = str(job.get("absolute_url") or "")
        departments = job.get("departments") or []
        department = departments[0].get("name") if departments and isinstance(departments[0], dict) else None
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(job["id"]),
            title=str(job.get("title") or "").strip(),
            company_name=str(job.get("company_name") or job.get("_company_hint") or ""),
            url=url,
            apply_url=url or None,
            direct_url=url or None,
            locations_raw=tuple(locations),
            remote_hint=_WORKPLACE.get(
                (_metadata_value(job.get("metadata"), _WORKPLACE_KEYS) or "").strip().lower()
            ),
            employment_type_raw=_metadata_value(job.get("metadata"), _EMPLOYMENT_KEYS),
            valid_through=parse_iso(job.get("application_deadline")),
            posted_claim_at=claim_at,
            posted_confidence=confidence if claim_at else None,
            posted_claim_text=str(claim_text) if claim_at else None,
            description_html=html.unescape(str(job.get("content") or "")),
            department=department,
            raw={k: v for k, v in job.items() if k != "_company_hint"},
        )


def _metadata_value(metadata: Any, names: tuple[str, ...]) -> str | None:
    """Greenhouse custom fields: `[{"name": "Employment Type", "value": "Full-time"}]`."""
    if not isinstance(metadata, list):
        return None
    for item in metadata:
        if not isinstance(item, dict) or str(item.get("name", "")).strip().lower() not in names:
            continue
        value = item.get("value")
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        if value:
            return str(value)
    return None
