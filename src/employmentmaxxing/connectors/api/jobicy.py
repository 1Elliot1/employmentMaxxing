"""Jobicy remote jobs API connector (docs/SOURCES.md -> "Jobicy").

`/api/v2/remote-jobs?count=50&geo=usa&industry=<slug>` (or `tag=<q>`), one call per industry.
Jobicy asks for about one call an hour at most; each target waits 6 h between runs. `pubDate`
is the board's date (`approx`). v2.4 names salary fields `salaryMin`/`salaryMax`; older
responses used `annualSalaryMin`/`annualSalaryMax`, and both are read.
"""

from __future__ import annotations

import html
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from employmentmaxxing.connectors.api.common import remote_place, structured_salary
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
from employmentmaxxing.connectors.queries import keyword_targets, source_values, wants_us
from employmentmaxxing.errors import SourceError
from employmentmaxxing.normalize.dates import parse_iso

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

API = "https://jobicy.com/api/v2/remote-jobs"
COUNT = 50
MAX_TAGS = 3


class JobicyConnector(BaseConnector):
    """Remote jobs by Jobicy industry (or tag when a profile names no industry)."""

    id = "jobicy"
    kind = "api"
    tier = 2
    policy = ConnectorPolicy(
        display_name="Jobicy",
        attribution_url="https://jobicy.com",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        min_interval=timedelta(hours=6),
        good_for="Remote jobs by industry, including Content & Editorial and Marketing.",
        hosts=("jobicy.com",),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """Industries from every profile; tag searches for profiles without one."""
        geo = {"geo": "usa"} if wants_us(profiles) else {}
        targets = [
            FetchTarget.for_query(f"industry:{slug}", meta={**geo, "industry": slug})
            for slug in source_values(profiles, "jobicy_industries")
        ]
        for profile in profiles:
            if not profile.sources.get("jobicy_industries"):
                for target in keyword_targets([profile], use_locations=False, meta=geo)[:MAX_TAGS]:
                    if all(t.key != target.key for t in targets):
                        targets.append(target)
        return targets

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """One call per industry or tag."""
        params: dict[str, Any] = {"count": COUNT}
        if target.meta.get("geo"):
            params["geo"] = target.meta["geo"]
        if target.meta.get("industry"):
            params["industry"] = target.meta["industry"]
        elif target.query:
            params["tag"] = target.query
        body = await ctx.http.get_json(API, params=params)
        jobs = body.get("jobs") if isinstance(body, dict) else None
        if jobs is None and isinstance(body, dict) and body.get("success") is False:
            return  # "no jobs found" comes back as success=false without a list
        if not isinstance(jobs, list):
            raise SourceError("jobicy: response has no 'jobs' list")
        for item in jobs:
            if isinstance(item, dict) and item.get("id") is not None:
                yield RawPosting(data=item, url=str(item.get("url") or ""))

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Jobicy job."""
        item = raw.data
        published = parse_iso(item.get("pubDate"))
        types = item.get("jobType") or []
        industries = item.get("jobIndustry") or []
        url = str(item.get("url") or "")
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=html.unescape(str(item.get("jobTitle") or "")).strip(),
            company_name=html.unescape(str(item.get("companyName") or "Unknown (Jobicy)")),
            url=url,
            apply_url=url or None,
            locations_raw=tuple(remote_place(g) for g in _regions(item.get("jobGeo"))),
            remote_hint=RemoteType.REMOTE,
            employment_type_raw=", ".join(str(t) for t in types) if isinstance(types, list) else str(types),
            posted_claim_at=published,
            posted_confidence=PostedConfidence.APPROX if published else None,
            posted_claim_text=item.get("pubDate") if published else None,
            valid_through=parse_iso(item.get("expiryDate")),
            description_html=str(item.get("jobDescription") or item.get("jobExcerpt") or ""),
            department=_first(industries),
            raw=item,
            **structured_salary(
                item.get("salaryMin", item.get("annualSalaryMin")),
                item.get("salaryMax", item.get("annualSalaryMax")),
                item.get("salaryCurrency"),
                item.get("salaryPeriod") or ("year" if item.get("annualSalaryMin") else None),
            ),
        )


def _first(values: Any) -> str | None:
    return html.unescape(str(values[0])) if isinstance(values, list) and values else None


def _regions(value: Any) -> list[str]:
    """ "USA", "Canada, USA", "Anywhere" -> one region each."""
    text = str(value or "").strip()
    return [part.strip() for part in text.split(",") if part.strip()] or [""]
