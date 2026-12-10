"""Lever Postings API connector (docs/SOURCES.md -> "Lever").

The global host is tried first; a 404 there means the site may live on the EU host, which is
then remembered in `company.ats_meta.region` (AT-SRC-06). `createdAt` (epoch ms) is exact.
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
from employmentmaxxing.normalize.dates import from_epoch

HOSTS = {"global": "https://api.lever.co", "eu": "https://api.eu.lever.co"}
_WORKPLACE = {
    "remote": RemoteType.REMOTE,
    "hybrid": RemoteType.HYBRID,
    "on-site": RemoteType.ONSITE,
    "onsite": RemoteType.ONSITE,
}


class LeverConnector(BaseConnector):
    """Company boards on Lever (global and EU hosts)."""

    id = "lever"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Lever",
        attribution_url="https://www.lever.co",
        per_host_concurrency=2,
        min_spacing_s=0.25,
        provides_full_description=True,
        good_for="Startup and mid-size company boards on Lever, with exact creation dates and pay ranges.",
        hosts=("api.lever.co", "api.eu.lever.co"),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public board page on the right regional host."""
        host = "jobs.eu.lever.co" if meta.get("region") == "eu" else "jobs.lever.co"
        return f"https://{host}/{quote(slug)}"

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Whole board in one request; falls back to the EU host on a global 404."""
        if not target.slug:
            raise SourceError("lever: target has no site name")
        regions = ["eu"] if target.meta.get("region") == "eu" else ["global", "eu"]
        for region in regions:
            url = f"{HOSTS[region]}/v0/postings/{quote(target.slug, safe='')}"
            response = await ctx.http.request("GET", url, params={"mode": "json"})
            if response.status_code == 404:
                continue
            if response.status_code != 200:
                raise SourceError(f"lever: HTTP {response.status_code} for site {target.slug!r}")
            try:
                postings = response.json()
            except ValueError as exc:
                raise SourceError("lever: response was not valid JSON") from exc
            if not isinstance(postings, list):
                raise SourceError("lever: expected a JSON list of postings")
            if region != target.meta.get("region", "global"):
                ctx.meta_updates["region"] = region
            for posting in postings:
                if isinstance(posting, dict):
                    yield RawPosting(
                        data={**posting, "_company_hint": target.company_name or target.slug}, url=url
                    )
            return
        raise NotFound(f"lever: no site named {target.slug!r} on the global or EU host")

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Lever posting."""
        item = raw.data
        categories = item.get("categories") or {}
        locations = [str(x) for x in categories.get("allLocations") or [] if x]
        if not locations and categories.get("location"):
            locations = [str(categories["location"])]
        created = from_epoch(item.get("createdAt"), milliseconds=True)
        salary_range = item.get("salaryRange")
        salary: Mapping[str, Any] = salary_range if isinstance(salary_range, dict) else {}
        hosted = str(item.get("hostedUrl") or "")
        workplace = str(item.get("workplaceType") or "").lower()
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=str(item.get("text") or "").strip(),
            company_name=str(item.get("_company_hint") or ""),
            url=hosted,
            apply_url=str(item.get("applyUrl") or hosted) or None,
            direct_url=hosted or None,
            locations_raw=tuple(locations),
            remote_hint=_WORKPLACE.get(workplace),
            employment_type_raw=categories.get("commitment"),
            posted_claim_at=created,
            posted_confidence=PostedConfidence.EXACT if created else None,
            posted_claim_text=str(item.get("createdAt")) if created else None,
            salary_min=_number(salary.get("min")),
            salary_max=_number(salary.get("max")),
            salary_currency=salary.get("currency"),
            salary_period=salary.get("interval"),
            salary_origin=SalaryOrigin.STRUCTURED if salary.get("min") or salary.get("max") else None,
            description_html=_description(item),
            department=categories.get("department") or categories.get("team"),
            raw={k: v for k, v in item.items() if k != "_company_hint"},
        )


def _number(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _description(item: Mapping[str, Any]) -> str:
    """Lever splits the description: intro, titled lists, then closing text."""
    parts = [str(item.get("description") or item.get("opening") or "")]
    for section in item.get("lists") or []:
        if isinstance(section, dict):
            parts.append(f"<h3>{section.get('text', '')}</h3><ul>{section.get('content', '')}</ul>")
    parts.append(str(item.get("additional") or ""))
    return "".join(parts)
