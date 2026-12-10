"""Remotive public API connector (docs/SOURCES.md -> "Remotive").

Terms: the public feed is delayed 24 h, may be called at most 4 times a day in total, and every
posting must name Remotive and link back to it. One call per category (from the profiles'
`remotive_categories`); the 4/day cap is a hard budget. `publication_date` is the board's date.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from employmentmaxxing.connectors.api.common import remote_place, salary_from_text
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
from employmentmaxxing.connectors.queries import keyword_targets, source_values
from employmentmaxxing.errors import SourceError
from employmentmaxxing.normalize.dates import parse_iso

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

API = "https://remotive.com/api/remote-jobs"
CALLS_PER_DAY = 4
LIMIT = 100


class RemotiveConnector(BaseConnector):
    """Remote jobs by Remotive category."""

    id = "remotive"
    kind = "api"
    tier = 2
    policy = ConnectorPolicy(
        display_name="Remotive",
        attribution_url="https://remotive.com",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        max_calls_per_day=CALLS_PER_DAY,
        budget_adjustable=False,
        min_interval=timedelta(hours=6),
        good_for="Remote jobs with writing and marketing categories. Listings appear 24 hours late.",
        hosts=("remotive.com",),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """One target per category (at most 4: the daily cap); keyword search if no category is set."""
        categories = source_values(profiles, "remotive_categories")
        if categories:
            return [
                FetchTarget.for_query(f"category:{slug}", meta={"category": slug})
                for slug in categories[:CALLS_PER_DAY]
            ]
        return keyword_targets(profiles, use_locations=False)[:CALLS_PER_DAY]

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """One call: every job in the category (or matching the search)."""
        params: dict[str, Any] = {"limit": LIMIT}
        if target.meta.get("category"):
            params["category"] = target.meta["category"]
        elif target.query:
            params["search"] = target.query
        body = await ctx.http.get_json(API, params=params)
        jobs = body.get("jobs") if isinstance(body, dict) else None
        if not isinstance(jobs, list):
            raise SourceError("remotive: response has no 'jobs' list")
        for item in jobs:
            if isinstance(item, dict) and item.get("id") is not None:
                yield RawPosting(data=item, url=str(item.get("url") or ""))

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Remotive job."""
        item = raw.data
        published = parse_iso(item.get("publication_date"))
        url = str(item.get("url") or "")
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=str(item.get("title") or "").strip(),
            company_name=str(item.get("company_name") or "Unknown (Remotive)"),
            url=url,
            apply_url=url or None,
            locations_raw=(remote_place(item.get("candidate_required_location")),),
            remote_hint=RemoteType.REMOTE,
            employment_type_raw=str(item.get("job_type") or "") or None,
            posted_claim_at=published,
            posted_confidence=PostedConfidence.APPROX if published else None,
            posted_claim_text=item.get("publication_date") if published else None,
            description_html=str(item.get("description") or ""),
            department=item.get("category"),
            raw=item,
            **salary_from_text(item.get("salary")),
        )
