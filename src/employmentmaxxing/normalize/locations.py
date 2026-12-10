"""Location parsing (FR-403): free text -> [{city, state, country, remote_type, remote_scope}]."""

from __future__ import annotations

import re
from collections.abc import Iterable

from employmentmaxxing.domain import Location, RemoteType
from employmentmaxxing.normalize.geo import (
    CITY_ALIASES,
    HYBRID_WORDS,
    ONSITE_WORDS,
    REGION_WORDS,
    REMOTE_WORDS,
    WORLDWIDE_WORDS,
    country_code,
    has_any,
    metros,
    state_code,
)

_ALTERNATIVES = re.compile(r"\s*(?:;|\||\n|•|\bor\b|\s/\s)\s*", re.IGNORECASE)
_ALL_MODE_WORDS = sorted(REMOTE_WORDS + HYBRID_WORDS + ONSITE_WORDS, key=len, reverse=True)
_MODE_WORDS = re.compile(r"(?i)(?<![a-z])(" + "|".join(re.escape(w) for w in _ALL_MODE_WORDS) + r")(?![a-z])")
_FILLER = re.compile(
    r"(?i)\b(based|only|within|in the|in|from|the|position|role|job|friendly|first|ok|available)\b"
)
_JUNK = {"multiple locations", "various", "various locations", "tbd", "flexible", "n/a", "na", "location"}
_TRIM = " -\u2013\u2014:()[],."


def _mode(text: str) -> RemoteType | None:
    if has_any(text, REMOTE_WORDS) or has_any(text, WORLDWIDE_WORDS):
        return RemoteType.REMOTE
    if has_any(text, HYBRID_WORDS):
        return RemoteType.HYBRID
    if has_any(text, ONSITE_WORDS):
        return RemoteType.ONSITE
    return None


def _scope(state: str | None, country: str | None, worldwide: bool) -> str:
    """A named place wins over "anywhere": "Anywhere in the U.S." is US-wide."""
    if country == "US" or state:
        return "us"
    if country:
        return f"country:{country}"
    return "worldwide" if worldwide else "unknown"


def _places(text: str) -> list[tuple[str | None, str | None, str | None]]:
    """Split "New York, NY, San Francisco, CA" into (city, state, country) groups."""
    tokens = [t.strip(_TRIM) for t in text.split(",")]
    tokens = [t for t in tokens if t and t.lower() not in _JUNK]
    groups: list[list[str | None]] = []

    def current() -> list[str | None]:
        if not groups:
            groups.append([None, None, None])
        return groups[-1]

    for index, token in enumerate(tokens):
        lowered = token.lower()
        following = tokens[index + 1] if index + 1 < len(tokens) else ""
        next_is_region = bool(following) and (state_code(following) or country_code(following)) is not None
        state = state_code(token)
        if state is None and len(token) == 2 and current()[0] is not None:
            state = state_code(token.upper())  # "seattle, wa": lower case is fine right after a city
        if state is not None and current()[0] is not None and current()[1] in (None, state):
            current()[1], current()[2] = state, current()[2] or "US"  # "Washington, DC", "New York, New York"
            continue
        if lowered in CITY_ALIASES:
            city, alias_state = CITY_ALIASES[lowered]
            if current()[0] is not None:
                groups.append([None, None, None])
            current()[0], current()[1], current()[2] = city, alias_state, "US"
            continue
        code = country_code(token)
        if code is not None:
            if current()[2] not in (None, code):
                groups.append([None, None, None])  # "USA, Canada": two countries, two places
            current()[2] = code
            continue
        is_state_name = state is not None and len(token) > 2
        if state is not None and not (is_state_name and next_is_region and current()[0] is None):
            if current()[1] is not None and current()[1] != state:
                groups.append([None, None, None])
            current()[1] = state
            current()[2] = current()[2] or "US"
            continue
        if has_any(token, REGION_WORDS) or (len(token) <= 3 and token.isupper()):
            continue  # "EMEA", "ON" (a province): a qualifier, not a city
        if current()[0] is not None or current()[1] is not None:
            groups.append([None, None, None])
        current()[0] = token.title() if token.islower() else token
    return [(g[0], g[1], g[2]) for g in groups]


def parse_location(text: str, remote_hint: RemoteType | None = None) -> list[Location]:
    """Parse one alternative such as "Hybrid - Boston, MA" or "Remote (US)"."""
    mode = _mode(text)
    worldwide = has_any(text, WORLDWIDE_WORDS)
    place_text = _MODE_WORDS.sub(" ", text)
    for word in WORLDWIDE_WORDS:
        place_text = re.sub(rf"(?i)(?<![a-z]){re.escape(word)}(?![a-z])", " ", place_text)
    place_text = _FILLER.sub(" ", place_text)
    place_text = re.sub(r"(?i)(?<![a-z])d\.\s?c\.?(?![a-z])", "DC", place_text)
    place_text = re.sub(r"[()\[\]]", ",", place_text)
    place_text = re.sub(r"\s+[-\u2013\u2014]\s+|^\s*[-\u2013\u2014]|[-\u2013\u2014]\s*$", ",", place_text)
    place_text = re.sub(r"(?i)^(us|usa)-|-(us|usa)$", r"\1\2,", place_text.strip())
    places = _places(place_text)
    if not places:
        places = [(None, None, None)]
    results: list[Location] = []
    for city, state, country in places:
        remote_type = mode or remote_hint
        if remote_type is None:
            remote_type = RemoteType.ONSITE if city else RemoteType.UNKNOWN
        scope = _scope(state, country, worldwide) if remote_type is RemoteType.REMOTE else "unknown"
        if city is None and state is None and country is None and remote_type is RemoteType.UNKNOWN:
            continue
        location = Location(
            city=city, state=state, country=country, remote_type=remote_type, remote_scope=scope
        )
        results.append(location)
    return results


def parse_locations(raw: Iterable[str], remote_hint: RemoteType | None = None) -> list[Location]:
    """Parse every location string a source gives, splitting "X or Y" / "X; Y" alternatives."""
    results: list[Location] = []
    for item in raw:
        for alternative in _ALTERNATIVES.split(item or ""):
            if alternative.strip(_TRIM):
                for location in parse_location(alternative, remote_hint):
                    if location not in results:
                        results.append(location)
    if not results and remote_hint is RemoteType.REMOTE:
        results.append(Location(remote_type=RemoteType.REMOTE))
    return results


def primary_location_key(locations: list[Location]) -> str:
    """FR-407 key of the first location, or "unknown"."""
    return locations[0].key() if locations else "unknown"


def job_remote_type(locations: list[Location]) -> RemoteType:
    """Job-level work mode: remote if any location is remote, then hybrid, then onsite."""
    kinds = {loc.remote_type for loc in locations}
    for kind in (RemoteType.REMOTE, RemoteType.HYBRID, RemoteType.ONSITE):
        if kind in kinds:
            return kind
    return RemoteType.UNKNOWN


def job_remote_scope(locations: list[Location]) -> str:
    """Scope of the first remote location, or "unknown"."""
    for location in locations:
        if location.remote_type is RemoteType.REMOTE:
            return location.remote_scope
    return "unknown"


def location_text(locations: list[Location]) -> str:
    """Display text used for search and cards."""
    return "; ".join(dict.fromkeys(loc.display() for loc in locations))


def metro_of(location: Location) -> str | None:
    """The metro (from config/metros.yaml) a location belongs to, e.g. Brooklyn, NY -> "New York, NY"."""
    for name, spec in metros().items():
        if spec.get("remote_scope"):
            if location.remote_type is RemoteType.REMOTE and location.remote_scope == spec["remote_scope"]:
                return name
            continue
        cities = {str(c).lower() for c in spec.get("cities", [])}
        states = {str(s).upper() for s in spec.get("state", [])}
        state_ok = not location.state or location.state in states
        if location.city and location.city.lower() in cities and state_ok:
            return name
    return None
