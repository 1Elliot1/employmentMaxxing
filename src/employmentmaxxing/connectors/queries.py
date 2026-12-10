"""Query generation for keyword sources (FR-205).

For each enabled role profile: its `sources.api_queries` (or else the first 5 `title_any` terms)
x its locations (remote-only locations become one nationwide query), deduplicated. `sources.*`
values only shape what gets fetched; they never filter results (SPEC §10).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

from employmentmaxxing.connectors.base import FetchTarget

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

DEFAULT_TERMS = 5
_REMOTE_ONLY = re.compile(r"(?i)^\s*(remote|anywhere|worldwide)\b[^,]*$")


def search_location(location: str) -> str | None:
    """The place to send to a keyword API: None for "Remote (US)"-style entries (search nationwide)."""
    text = location.strip()
    if not text or _REMOTE_ONLY.match(text):
        return None
    return re.sub(r"(?i)\s*[(\[]?\s*(remote|hybrid|on-?site)\s*[)\]]?\s*", " ", text).strip(" -,") or None


def profile_terms(profile: RoleProfile, key: str = "api_queries", limit: int = DEFAULT_TERMS) -> list[str]:
    """A profile's search terms for one source: `sources.<key>`, else `api_queries`, else title terms."""
    for name in (key, "api_queries"):
        values = _texts(profile.sources.get(name))
        if values:
            return values
    return list(profile.title_any[:limit])


def keyword_targets(
    profiles: Sequence[RoleProfile],
    *,
    key: str = "api_queries",
    use_locations: bool = True,
    meta: dict[str, Any] | None = None,
) -> list[FetchTarget]:
    """FR-205: terms x locations per profile, deduplicated case-insensitively, in profile order."""
    seen: set[tuple[str, str]] = set()
    targets: list[FetchTarget] = []
    for profile in profiles:
        places: list[str | None] = [None]
        if use_locations:
            places = list(dict.fromkeys(search_location(loc) for loc in profile.locations)) or [None]
        for term in profile_terms(profile, key):
            for place in places:
                marker = (term.casefold(), (place or "").casefold())
                if marker in seen:
                    continue
                seen.add(marker)
                targets.append(FetchTarget.for_query(term, location=place, profile_id=profile.id, meta=meta))
    return targets


def source_values(profiles: Iterable[RoleProfile], key: str) -> list[str]:
    """The union of one `sources.<key>` list across profiles (e.g. every WWR category), in order."""
    values: dict[str, None] = {}
    for profile in profiles:
        for value in _texts(profile.sources.get(key)):
            values[value] = None
    return list(values)


def any_profile_flag(profiles: Iterable[RoleProfile], key: str) -> bool:
    """True when any profile turns a boolean `sources.<key>` on (e.g. `problogger: true`)."""
    return any(profile.sources.get(key) is True for profile in profiles)


def wants_us(profiles: Iterable[RoleProfile]) -> bool:
    """True when every profile limits remote work to the US (then sources may filter by country)."""
    scopes = [profile.remote_scope for profile in profiles]
    return bool(scopes) and all(scope == "us" for scope in scopes)


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list | tuple):
        return []
    return list(dict.fromkeys(str(v).strip() for v in value if v is not None and str(v).strip()))
