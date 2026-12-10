"""Shared RSS fetching: one polite GET (with ETag reuse), parsed by feedparser from bytes.

feedparser is only ever given the downloaded bytes, never a URL, so it can't make requests of its
own. Entries are copied into plain JSON-safe dicts before they leave this module.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import feedparser

from employmentmaxxing.connectors.base import FetchContext, RawPosting
from employmentmaxxing.errors import SourceError

# Extension elements some feeds add (WWR: region, country, state, type, expires_at).
_EXTRA = ("region", "country", "state", "type", "expires_at", "skills")


def parse_feed(content: bytes, source: str) -> list[dict[str, Any]]:
    """Feed bytes -> entries as plain dicts. Raises SourceError when nothing feed-like came back."""
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise SourceError(f"{source}: the feed could not be read ({type(parsed.bozo_exception).__name__})")
    entries: list[dict[str, Any]] = []
    for entry in parsed.entries:
        item: dict[str, Any] = {
            "title": str(entry.get("title") or ""),
            "link": str(entry.get("link") or ""),
            "guid": str(entry.get("id") or entry.get("link") or ""),
            "published": str(entry.get("published") or ""),
            "description": str(entry.get("summary") or ""),
            "categories": [str(tag.get("term")) for tag in entry.get("tags") or [] if tag.get("term")],
        }
        for key in _EXTRA:
            if entry.get(key):
                item[key] = str(entry[key])
        entries.append(item)
    return entries


async def fetch_feed(ctx: FetchContext, url: str, source: str) -> AsyncIterator[RawPosting]:
    """GET one feed and yield its entries."""
    response = await ctx.http.request("GET", url)
    if response.status_code == 404:
        raise SourceError(f"{source}: feed not found at {url}")
    if response.status_code != 200:
        raise SourceError(f"{source}: HTTP {response.status_code} for {url}")
    for item in parse_feed(response.content, source):
        if item["guid"] or item["link"]:
            yield RawPosting(data=item, url=url)
