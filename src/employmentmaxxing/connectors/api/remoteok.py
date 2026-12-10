"""RemoteOK API connector (docs/SOURCES.md -> "RemoteOK").

`GET https://remoteok.com/api` returns the latest jobs as a list whose element 0 is a legal notice
(skipped, AT-SRC-11). Terms: link back to Remote OK and name it as the source. `date` is the
board's date (`approx`). `apply_url` usually points at the employer, which feeds ATS discovery.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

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
from employmentmaxxing.errors import SourceError
from employmentmaxxing.normalize.dates import from_epoch, parse_iso

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

API = "https://remoteok.com/api"


class RemoteOkConnector(BaseConnector):
    """The latest remote jobs (one call; the feed isn't searchable by keyword)."""

    id = "remoteok"
    kind = "api"
    tier = 2
    policy = ConnectorPolicy(
        display_name="Remote OK",
        attribution_url="https://remoteok.com",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        min_interval=timedelta(hours=1),
        good_for="The newest remote jobs, mostly tech, often with salary ranges.",
        hosts=("remoteok.com",),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """A single "latest jobs" target (none without an enabled profile)."""
        return [FetchTarget.for_query("latest")] if profiles else []

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """One call; the legal notice (no `id`) is skipped."""
        body = await ctx.http.get_json(API)
        if not isinstance(body, list):
            raise SourceError("remoteok: response is not a list")
        for item in body:
            if isinstance(item, dict) and item.get("id") is not None and "legal" not in item:
                yield RawPosting(data=item, url=str(item.get("url") or ""))

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one RemoteOK job."""
        item = raw.data
        posted = parse_iso(item.get("date")) or from_epoch(item.get("epoch"))
        url = str(item.get("url") or f"https://remoteok.com/remote-jobs/{item['id']}")
        apply = str(item.get("apply_url") or "") or None
        employer = apply if apply and "remoteok.com" not in (urlsplit(apply).hostname or "") else None
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=str(item.get("position") or "").strip(),
            company_name=str(item.get("company") or "Unknown (Remote OK)"),
            url=url,
            apply_url=apply or url,
            direct_url=employer,
            locations_raw=(remote_place(item.get("location")),),
            remote_hint=RemoteType.REMOTE,
            posted_claim_at=posted,
            posted_confidence=PostedConfidence.APPROX if posted else None,
            posted_claim_text=str(item.get("date") or item.get("epoch")) if posted else None,
            description_html=str(item.get("description") or ""),
            raw=item,
            **structured_salary(item.get("salary_min"), item.get("salary_max"), "USD", "year"),
        )
