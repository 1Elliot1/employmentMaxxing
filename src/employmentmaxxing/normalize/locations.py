"""Location parsing (FR-403): free text -> [{city, state, country, remote_type, remote_scope}]."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from employmentmaxxing.domain import Location, RemoteType
from employmentmaxxing.normalize.countries import ABROAD, country_code, is_iso_code
from employmentmaxxing.normalize.geo import (
    CITY_ALIASES,
    HYBRID_WORDS,
    ONSITE_WORDS,
    REGION_WORDS,
    REMOTE_WORDS,
    WORLDWIDE_WORDS,
    foreign_code,
    has_any,
    metros,
    state_code,
)

_ALTERNATIVES = re.compile(r"\s*(?:;|\||\n|•|\bor\b|\s/\s|(?<=,\s[A-Z]{2})\s(?:and|&)\s)\s*", re.IGNORECASE)
_ALL_MODE_WORDS = sorted(REMOTE_WORDS + HYBRID_WORDS + ONSITE_WORDS, key=len, reverse=True)
_MODE_WORDS = re.compile(r"(?i)(?<![a-z])(" + "|".join(re.escape(w) for w in _ALL_MODE_WORDS) + r")(?![a-z])")
_FILLER = re.compile(
    r"(?i)\b(based|only|within|in the|in|from|the|position|role|job|friendly|first|ok|available)\b"
)
# Three states' codes are also words: "Portland, OR" was split at "or" (P-146). Where the code clearly
# is a state, an invisible mark inside it keeps the patterns above from seeing the word.
_MARK = "\u2060"
_US = r"(?:USA?|U\.S\.|United States)(?!\w)"
_END_OF_STATE = rf"(?=\s*(?:$|[,;|\n\u2022()\[\]/]|[-\u2013\u2014]\s|{_US}|(?:or|and|&)\s))"
_STATE_WORD = re.compile(
    rf"(?:(?:(?<=,)|^)\s*(?:OR|IN|OK)"  # "Portland, OR", "Remote, OR", "OR, US"
    rf"|(?:[(\[]|\s[-\u2013\u2014]\s)\s*(?:OR|IN)"  # "Remote (OR)", but "Remote (OK)" says yes
    rf"|(?<=\w,)(?<![Rr]emote,)\s*(?i:or|in|ok)(?=\s*$)){_END_OF_STATE}"  # "portland, or"
)
_ZIP = re.compile(r"(?<=\b[A-Z]{2})\s+\d{5}(?:-\d{4})?\b")  # "Portland, OR 97201"
_SPACES = re.compile(r"[^\S\n]+")
MAX_TEXT = 5_000  # characters; one posting can list many places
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


@dataclass
class _Place:
    city: str | None = None
    state: str | None = None
    country: str | None = None
    region_abroad: bool = False  # "ON" or "BE" came after the city, so "CA" or "DE" next is a country


def _gives_country(token: str) -> str | None:
    """The country a token names, unless it may just as well be a US state."""
    return country_code(token) or foreign_code(token)


def _in_metro(city: str | None, state: str) -> bool:
    return any(
        state in spec.get("state", []) and city in spec.get("cities", []) for spec in metros().values()
    )


def _places(text: str) -> list[_Place]:
    """Split "New York, NY, San Francisco, CA" into places."""
    tokens = [t.strip(_TRIM) for t in text.replace(_MARK, "").split(",")]
    tokens = [t for t in tokens if t and t.lower() not in _JUNK]
    if len(tokens) == 3 and _is_region_abroad(*tokens):
        del tokens[1]  # "Bengaluru, Karnataka, India"
    places: list[_Place] = []
    for index, token in enumerate(tokens):
        if not places:
            places.append(_Place())
        _read_token(places, token, tokens[index + 1] if index + 1 < len(tokens) else "")
    return places


def _is_region_abroad(city: str, region: str, country: str) -> bool:
    """True for a middle part that is a region of a country other than the US."""
    known = [state_code(city), country_code(city), state_code(region), country_code(region)]
    return country_code(country) not in (None, "US") and not any(known) and region.lower() not in CITY_ALIASES


def _read_token(places: list[_Place], token: str, following: str) -> None:
    """Add one comma-separated part to the last place, or start another."""
    here = places[-1]

    def another() -> _Place:
        places.append(_Place())
        return places[-1]

    if here.region_abroad and is_iso_code(token):
        here.country, here.region_abroad = token, False  # "Toronto, ON, CA", "Berlin, BE, DE"
        return
    if here.state is None and here.country is None and ABROAD.get((here.city or "").lower()) == token:
        here.country = token  # "Berlin, DE" isn't in Delaware
        return
    state = state_code(token)
    if state is None and len(token) == 2 and here.city is not None:
        state = state_code(token.upper())  # "seattle, wa": lower case is fine right after a city
    if state is not None and len(token) == 2 and here.city is not None and here.state is None:
        abroad = _gives_country(following) not in (None, "US")
        if abroad and not _in_metro(here.city, state):
            here.region_abroad = True  # "Perth, WA, Australia", "Milan, MI, IT"
            return
    if state is not None and here.city is not None and here.state in (None, state):
        here.state, here.country = state, here.country or "US"  # "Washington, DC", "New York, New York"
        return
    if token.lower() in CITY_ALIASES:
        here = another() if here.city is not None else here
        here.city, here.state = CITY_ALIASES[token.lower()]
        here.country = "US"
        return
    code = country_code(token)
    us_city = here.city is None and len(following) == 2 and state_code(following) not in (None, code)
    if code is not None and (code == "US" or not us_city):  # but "Lebanon, NH" is a city
        if here.country not in (None, code):
            here = another()  # "USA, Canada": two countries, two places
        here.country = code
        return
    city_named_like_state = len(token) > 2 and here.city is None and state_code(following) is not None
    if state is not None and not city_named_like_state:  # "Delaware, OH", but "California, United States"
        if here.state is not None and here.state != state:
            here = another()
        here.state, here.country = state, here.country or "US"
        return
    if here.city is not None and here.country is None and (abroad_code := foreign_code(token)):
        if is_iso_code(following) or _gives_country(following):
            here.region_abroad = True  # "Berlin, BE, DE": the state of Berlin, not Belgium
        else:
            here.country = abroad_code  # "London, GB"
        return
    if has_any(token, REGION_WORDS) or (len(token) <= 3 and token.isupper()):
        here.region_abroad = here.city is not None and here.country is None and len(token) <= 3
        return  # "EMEA", "ON" (a province): a qualifier, not a city
    if here.city is not None or here.state is not None:
        here = another()
    here.city = token.title() if token.islower() else token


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
    results: list[Location] = []
    for place in places or [_Place()]:
        city, state, country = place.city, place.state, place.country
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


def _readable(text: str) -> str:
    """The text without ZIP codes, and with the mark in state codes that are also words. Runs of
    spaces are one space: 20,000 of them took 15 seconds to split (P-152)."""
    text = _SPACES.sub(" ", text)[:MAX_TEXT]
    return _STATE_WORD.sub(lambda m: m.group(0)[:-1] + _MARK + m.group(0)[-1], _ZIP.sub("", text))


def parse_locations(raw: Iterable[str], remote_hint: RemoteType | None = None) -> list[Location]:
    """Parse every location string a source gives, splitting "X or Y" / "X; Y" alternatives."""
    results: list[Location] = []
    for item in raw:
        for alternative in _ALTERNATIVES.split(_readable(item or "")):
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
        state_ok = location.state in states if location.state else location.country in (None, "US")
        if location.city and location.city.lower() in cities and state_ok:
            return name
    return None
