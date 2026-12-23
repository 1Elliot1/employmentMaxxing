"""Saved searches (FR-604, FR-606, FR-801): a set of Search filters with a name, a "new since you
last looked" count and an "email me" switch.

The filters are stored as the Search page's own query parameters (only the ones that differ
from the defaults), so opening a saved search is just opening its Search URL. Opening it is
what "viewing" means: the new count resets, and the jobs found since the previous visit get a
New badge on that visit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
from urllib.parse import parse_qs, urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import SavedSearch
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.profiles import ProfilesResult, RoleProfile
from employmentmaxxing.search.filters import POSTED_WITHIN_DAYS, SearchFilters, parse_filters
from employmentmaxxing.search.service import matching_ids
from employmentmaxxing.sources_meta import source_name

NAME_LIMIT = 200
STARTER_MIN_SCORE = 55  # Strong and Good jobs (SCORING.md buckets), as on the Today page


def starter_query(profile: RoleProfile) -> str | None:
    """P-020: a profile's first saved search, its Strong and Good jobs from the last two weeks.

    None for a profile that is off or has nothing to look for yet (no titles or keywords)."""
    if not (profile.enabled and (profile.title_any or profile.keywords_any)):
        return None
    return urlencode({"profile": profile.id, "min_score": STARTER_MIN_SCORE})


_POSTED = {
    "1d": "past day",
    "3d": "past 3 days",
    "7d": "past week",
    "14d": "past 2 weeks",
    "30d": "past month",
}


def filters_of(saved: SavedSearch) -> SearchFilters:
    """The saved filters, on page 1."""
    params = {key: [str(v) for v in values] for key, values in (saved.filters or {}).items()}
    return parse_filters(params).with_page(1)


def query_of(saved: SavedSearch) -> str:
    """The Search URL query for a saved search."""
    return filters_of(saved).query_string()


def _params(query: str) -> dict[str, list[str]]:
    """The non-default filters in a Search query string, normalized through the filter parser."""
    filters = parse_filters(parse_qs(query.lstrip("?"), keep_blank_values=True)).with_page(1)
    params: dict[str, list[str]] = {}
    for key, value in filters.to_params():
        if key != "page":
            params.setdefault(key, []).append(value)
    return params


def _profile_of(params: dict[str, list[str]]) -> str | None:
    values = params.get("profile")
    return values[0] if values else None


def create_saved(session: Session, name: str, query: str, now: datetime, notify: bool = False) -> SavedSearch:
    """Save the Search page's current filters under a name (caller commits)."""
    name = name.strip()
    if not name:
        raise InvalidInput("Give the search a name.", "name")
    if len(name) > NAME_LIMIT:
        raise InvalidInput(f"Keep the name under {NAME_LIMIT} characters.", "name")
    params = _params(query)
    saved = SavedSearch(
        name=name,
        profile_id=_profile_of(params),
        filters=params,
        notify=notify,
        last_viewed_at=now,
        created_at=now,
    )
    session.add(saved)
    session.flush()
    return saved


def get_saved(session: Session, saved_id: int) -> SavedSearch:
    """A saved search, or NotFound."""
    saved = session.get(SavedSearch, saved_id)
    if saved is None:
        raise NotFound(f"no saved search {saved_id}")
    return saved


def update_saved(
    session: Session,
    saved: SavedSearch,
    *,
    name: str | None = None,
    notify: bool | None = None,
    query: str | None = None,
) -> None:
    """Rename, switch the email on or off, or replace the filters (caller commits)."""
    if name is not None:
        name = name.strip()
        if not name or len(name) > NAME_LIMIT:
            raise InvalidInput(f"The name must be 1 to {NAME_LIMIT} characters.", "name")
        saved.name = name
    if notify is not None:
        saved.notify = notify
    if query is not None:
        saved.filters = _params(query)
        saved.profile_id = _profile_of(saved.filters)


def mark_viewed(saved: SavedSearch, now: datetime) -> datetime | None:
    """Opening a saved search: resets its new count. Returns when it was last viewed before."""
    previous = saved.last_viewed_at
    saved.last_viewed_at = now
    return previous


def new_job_ids(
    session: Session,
    saved: SavedSearch,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None,
    blocklist: tuple[str, ...] = (),
    since: datetime | None = None,
    unseen_only: bool = False,
) -> list[int]:
    """Jobs matching the search that were first seen after `since` (default: the last visit), and with
    `unseen_only` not opened, saved or dismissed since."""
    baseline = since if since is not None else saved.last_viewed_at or saved.created_at
    return matching_ids(
        session,
        filters_of(saved),
        now=now,
        tz=tz,
        profiles=profiles,
        blocklist=blocklist,
        first_seen_after=baseline,
        unseen_only=unseen_only,
    )


def summary(filters: SearchFilters, profiles: ProfilesResult | None = None) -> str:
    """A short plain-language description of the filters, e.g. "Copywriting & Content, past week, Remote"."""
    parts: list[str] = []
    if filters.profile:
        profile = profiles.get(filters.profile) if profiles else None
        parts.append(profile.name if profile else filters.profile)
    if filters.q:
        parts.append(f"\u201c{filters.q}\u201d")
    if filters.posted_from or filters.posted_to:
        parts.append(f"posted {filters.posted_from or '...'} to {filters.posted_to or '...'}")
    elif POSTED_WITHIN_DAYS.get(filters.posted_within) is not None:
        parts.append(_POSTED.get(filters.posted_within, filters.posted_within))
    if filters.remote:
        parts.append(", ".join(r.title() for r in filters.remote))
    if filters.location:
        parts.append("; ".join(filters.location))
    if filters.min_score:
        parts.append(f"score {filters.min_score}+")
    if filters.salary_min:
        parts.append(f"pay ${filters.salary_min:,}+")
    if filters.verified_only:
        parts.append("on company sites only")
    if filters.sources:
        parts.append("from " + ", ".join(source_name(s) for s in filters.sources))
    if filters.title_exclude:
        parts.append("not " + ", ".join(filters.title_exclude))
    return " \u00b7 ".join(parts) if parts else "All jobs (default filters)"


@dataclass
class SavedSearchRow:
    """One row of the Saved searches page."""

    saved: SavedSearch
    summary: str
    query: str
    new_count: int
    profile_missing: bool = False
    """Its role profile was deleted (or can't be read), so it matches nothing (P-103)."""


def list_saved(
    session: Session,
    *,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult | None,
    blocklist: tuple[str, ...] = (),
) -> list[SavedSearchRow]:
    """Every saved search with its new count (FR-801)."""
    rows = []
    for saved in session.scalars(select(SavedSearch).order_by(SavedSearch.name, SavedSearch.id)):
        filters = filters_of(saved)
        count = len(new_job_ids(session, saved, now=now, tz=tz, profiles=profiles, blocklist=blocklist))
        wanted = filters.profile
        missing = wanted is not None and (profiles is None or profiles.get(wanted) is None)
        rows.append(SavedSearchRow(saved, summary(filters, profiles), filters.query_string(), count, missing))
    return rows


def searches_by_profile(session: Session) -> dict[str, list[str]]:
    """The names of the saved searches that use each role profile."""
    found: dict[str, list[str]] = {}
    for saved in session.scalars(select(SavedSearch).order_by(SavedSearch.name, SavedSearch.id)):
        if profile_id := filters_of(saved).profile:
            found.setdefault(profile_id, []).append(saved.name)
    return found


def search_url(saved: SavedSearch, *, new_since: datetime | None = None) -> str:
    """The Search page for a saved search, marking jobs found after `new_since` as New."""
    pairs = [*parse_qs(query_of(saved)).items()]
    query = urlencode([(k, v) for k, values in pairs for v in values] + [("saved", str(saved.id))])
    if new_since is not None:
        query += "&" + urlencode({"new_since": new_since.isoformat()})
    return f"/search?{query}"
