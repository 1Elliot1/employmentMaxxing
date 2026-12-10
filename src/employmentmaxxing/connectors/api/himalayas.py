"""Himalayas jobs API connector (docs/SOURCES.md -> "Himalayas").

Search: `/jobs/api/search?q=..&sort=recent&country=US&page=N`, 20 jobs a page, `totalCount` tells
when to stop (the browse feed's cursor isn't offered on search). Results are newest first, so a
page entirely older than the window ends the run (FR-206). `pubDate` is epoch seconds (`approx`).
Terms: link back to himalayas.app and never resubmit its jobs to third-party sites.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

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
from employmentmaxxing.connectors.queries import keyword_targets
from employmentmaxxing.errors import SourceError
from employmentmaxxing.normalize.dates import from_epoch

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

API = "https://himalayas.app/jobs/api/search"
MAX_PAGES = 5


class HimalayasConnector(BaseConnector):
    """Remote jobs from Himalayas' search, newest first."""

    id = "himalayas"
    kind = "api"
    tier = 2
    policy = ConnectorPolicy(
        display_name="Himalayas",
        attribution_url="https://himalayas.app",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        min_interval=timedelta(hours=6),
        good_for="Remote jobs with salary ranges and clear country limits. Refreshed about daily.",
        hosts=("himalayas.app",),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """`sources.himalayas_queries` per profile (else its API queries); US-only when the profile is."""
        targets: list[FetchTarget] = []
        for profile in profiles:
            meta = {"country": "US"} if profile.remote_scope == "us" else None
            for target in keyword_targets([profile], key="himalayas_queries", use_locations=False, meta=meta):
                if all(t.key != target.key for t in targets):
                    targets.append(target)
        return targets

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Page until the results run out or a whole page is older than the window."""
        params = {"q": target.query or "", "sort": "recent"}
        if target.meta.get("country"):
            params["country"] = str(target.meta["country"])
        seen = 0
        for page in range(1, min(ctx.max_pages, MAX_PAGES) + 1):
            body = await ctx.http.get_json(API, params={**params, "page": page})
            jobs = body.get("jobs") if isinstance(body, dict) else None
            if not isinstance(jobs, list):
                raise SourceError("himalayas: response has no 'jobs' list")
            fresh = [j for j in jobs if isinstance(j, dict) and not ctx.is_old(from_epoch(j.get("pubDate")))]
            for item in fresh:
                if item.get("guid"):
                    yield RawPosting(data=item, url=str(item["guid"]))
            seen += len(jobs)
            total = int(body.get("totalCount") or 0)
            if not jobs or not fresh or seen >= total:
                return

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Himalayas job."""
        item = raw.data
        published = from_epoch(item.get("pubDate"))
        places = [str(p) for p in item.get("locationRestrictions") or [] if p]
        url = str(item["guid"])
        return NormalizedPosting(
            source=self.id,
            source_job_id=url,
            title=str(item.get("title") or "").strip(),
            company_name=str(item.get("companyName") or "Unknown (Himalayas)"),
            url=url,
            apply_url=str(item.get("applicationLink") or url),
            locations_raw=tuple(remote_place(p) for p in places) or (remote_place("Worldwide"),),
            remote_hint=RemoteType.REMOTE,
            employment_type_raw=str(item.get("employmentType") or "") or None,
            posted_claim_at=published,
            posted_confidence=PostedConfidence.APPROX if published else None,
            posted_claim_text=str(item["pubDate"]) if published else None,
            valid_through=from_epoch(item.get("expiryDate")),
            description_html=str(item.get("description") or item.get("excerpt") or ""),
            raw=item,
            **structured_salary(
                item.get("minSalary"), item.get("maxSalary"), item.get("currency"), item.get("salaryPeriod")
            ),
        )
