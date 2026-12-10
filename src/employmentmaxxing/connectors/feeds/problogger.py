"""ProBlogger Job Board RSS connector (docs/SOURCES.md -> "ProBlogger").

Writing, editing and content gigs, many freelance. Items have `title`, `link`, `guid`, `pubDate`
(`approx`), a short plain-text description and several `category` elements (the job type plus a
writing category). The company is usually only in the text: "About <Company>", "<Company> is
looking for..." and similar first-line patterns are tried, else "Unknown (ProBlogger)".
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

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
from employmentmaxxing.connectors.queries import any_profile_flag
from employmentmaxxing.normalize.dates import parse_rfc2822
from employmentmaxxing.normalize.text import html_to_text, looks_like_html, text_to_html

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

FEED = "https://problogger.com/jobs/wpjobboard/xml/rss/"
UNKNOWN_COMPANY = "Unknown (ProBlogger)"
JOB_TYPES = (
    "full-time",
    "full time",
    "part-time",
    "part time",
    "contract",
    "freelance",
    "casual",
    "internship",
)
_NAME = r"([A-Z0-9][\w&.'\u2019-]*(?:\s+(?:[A-Z0-9&][\w&.'\u2019-]*|at|of|and|the|for|de))*)"
_ABOUT_US = re.compile(
    r"(?m)^\s*About (?:us|the company)\s*:?\s*\n+\s*" + _NAME + r"(?=\s*\(|\s+(?:is|are)\b)"
)
_ABOUT_NAME = re.compile(r"(?m)^\s*About " + _NAME + r"\s*:?\s*$")
_LEAD = re.compile(r"^\s*" + _NAME + r"\s+(?:is|are)\s+(?:looking|hiring|seeking|searching|recruiting)\b")
_NOT_NAMES = frozenset({"the", "this", "we", "our", "i", "you", "your", "us", "a", "an", "my", "it", "they"})
_REMOTE = re.compile(r"(?i)\b(remote|work from home|anywhere|location independent)\b")


def guess_company(text: str) -> str:
    """The advertiser's name from a description's first lines, or "Unknown (ProBlogger)"."""
    for pattern in (_ABOUT_US, _ABOUT_NAME, _LEAD):
        match = pattern.search(text)
        if match is None:
            continue
        name = match.group(1).strip(" .:")
        first = name.split()[0].lower()
        if first in _NOT_NAMES or name.lower().startswith(("the project", "the role", "the job")):
            continue
        return name
    return UNKNOWN_COMPANY


class ProBloggerConnector(BaseConnector):
    """The ProBlogger job board feed (one feed, all categories)."""

    id = "problogger"
    kind = "feed"
    tier = 3
    policy = ConnectorPolicy(
        display_name="ProBlogger",
        attribution_url="https://problogger.com/jobs",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        min_interval=timedelta(hours=1),
        provides_full_description=False,
        good_for="Writing, editing, copywriting and content gigs, many of them freelance.",
        hosts=("problogger.com",),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """The feed, when any profile sets `sources.problogger: true`."""
        return [FetchTarget.for_query("all jobs")] if any_profile_flag(profiles, "problogger") else []

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """The whole feed."""
        async for raw in fetch_feed(ctx, FEED, self.id):
            yield raw

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one feed item."""
        item = raw.data
        description = str(item.get("description") or "")
        is_html = looks_like_html(description)
        text = html_to_text(description) if is_html else description.replace("\r\n", "\n")
        title = str(item.get("title") or "").strip()
        categories = [str(c) for c in item.get("categories") or []]
        kinds = [c for c in categories if c.lower() in JOB_TYPES]
        others = [c for c in categories if c not in kinds]
        published = parse_rfc2822(item.get("published"))
        url = str(item.get("link") or item.get("guid"))
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item.get("guid") or url),
            title=title,
            company_name=guess_company(text),
            url=url,
            apply_url=url,
            remote_hint=RemoteType.REMOTE if _REMOTE.search(f"{title}\n{text}") else None,
            employment_type_raw=kinds[0] if kinds else None,
            posted_claim_at=published,
            posted_confidence=PostedConfidence.APPROX if published else None,
            posted_claim_text=item.get("published") if published else None,
            description_html=description if is_html else text_to_html(text),
            department=others[0] if others else None,
            raw=item,
        )
