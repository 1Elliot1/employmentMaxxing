"""We Work Remotely RSS connector (docs/SOURCES.md -> "We Work Remotely").

Category feeds from the profiles' `wwr_categories` (the all-jobs feed when none is set). Item
titles read "Company: Job Title" (split on the first ": "); `region` and `type` are extension
fields. `pubDate` is the board's date (`approx`). Terms: attribute and link back to WWR.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

from employmentmaxxing.connectors.api.common import remote_place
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
from employmentmaxxing.connectors.feeds.rss import fetch_feed
from employmentmaxxing.connectors.queries import source_values
from employmentmaxxing.normalize.dates import parse_rfc2822

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

BASE = "https://weworkremotely.com"
UNKNOWN_COMPANY = "Unknown (We Work Remotely)"


def feed_url(slug: str) -> str:
    """The RSS URL for a category slug ("all" is every job)."""
    if slug == "all":
        return f"{BASE}/remote-jobs.rss"
    if slug == "all-other":
        return f"{BASE}/categories/all-other-remote-jobs.rss"
    return f"{BASE}/categories/remote-{slug}-jobs.rss"


def split_title(title: str) -> tuple[str, str]:
    """ "Acme Inc: Senior Copywriter" -> ("Acme Inc", "Senior Copywriter"); no colon -> unknown company."""
    company, sep, rest = title.partition(": ")
    if sep and company.strip() and rest.strip():
        return company.strip(), rest.strip()
    return UNKNOWN_COMPANY, title.strip()


class WeWorkRemotelyConnector(BaseConnector):
    """WWR category RSS feeds."""

    id = "wwr"
    kind = "feed"
    tier = 3
    policy = ConnectorPolicy(
        display_name="We Work Remotely",
        attribution_url=BASE,
        per_host_concurrency=1,
        min_spacing_s=1.0,
        min_interval=timedelta(hours=1),
        good_for="Remote jobs; copywriting shows up under Sales & Marketing and All Other.",
        hosts=("weworkremotely.com",),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """One target per category feed named by the profiles (the all-jobs feed if none is named)."""
        if not profiles:
            return []
        slugs = source_values(profiles, "wwr_categories") or ["all"]
        return [FetchTarget.for_query(f"feed:{slug}", meta={"slug": slug}) for slug in slugs]

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """One feed per target."""
        async for raw in fetch_feed(ctx, feed_url(str(target.meta.get("slug") or "all")), self.id):
            yield raw

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one feed item."""
        item = raw.data
        company, title = split_title(str(item.get("title") or ""))
        published = parse_rfc2822(item.get("published"))
        url = _without_query(str(item.get("guid") or item.get("link")))
        region = str(item.get("region") or "")
        return NormalizedPosting(
            source=self.id,
            source_job_id=url,
            title=title,
            company_name=company,
            url=url,
            apply_url=url,
            locations_raw=(remote_place(region),),
            remote_hint=RemoteType.REMOTE,
            employment_type_raw=item.get("type"),
            posted_claim_at=published,
            posted_confidence=PostedConfidence.APPROX if published else None,
            posted_claim_text=item.get("published") if published else None,
            valid_through=parse_rfc2822(item.get("expires_at")),
            description_html=str(item.get("description") or ""),
            department=(item.get("categories") or [None])[0],
            raw=item,
        )


def _without_query(url: str) -> str:
    """Drop `?utm_...` tracking from item links."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(query="", fragment=""))
