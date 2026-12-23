"""Reference data for location parsing: US states, common countries, city aliases, remote words."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from employmentmaxxing.resources import bundled_config_path

US_STATES: dict[str, str] = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "PR": "Puerto Rico",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}
STATE_BY_NAME: dict[str, str] = {name.lower(): code for code, name in US_STATES.items()}

COUNTRIES: dict[str, str] = {
    "united states": "US",
    "united states of america": "US",
    "usa": "US",
    "us": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "america": "US",
    "canada": "CA",
    "united kingdom": "GB",
    "uk": "GB",
    "u.k.": "GB",
    "england": "GB",
    "great britain": "GB",
    "scotland": "GB",
    "ireland": "IE",
    "germany": "DE",
    "france": "FR",
    "spain": "ES",
    "portugal": "PT",
    "italy": "IT",
    "netherlands": "NL",
    "belgium": "BE",
    "switzerland": "CH",
    "austria": "AT",
    "sweden": "SE",
    "norway": "NO",
    "denmark": "DK",
    "finland": "FI",
    "poland": "PL",
    "czech republic": "CZ",
    "romania": "RO",
    "greece": "GR",
    "israel": "IL",
    "india": "IN",
    "singapore": "SG",
    "japan": "JP",
    "australia": "AU",
    "new zealand": "NZ",
    "philippines": "PH",
    "mexico": "MX",
    "brazil": "BR",
    "argentina": "AR",
    "colombia": "CO",
    "chile": "CL",
    "south africa": "ZA",
}

# Informal names that mean a specific city.
CITY_ALIASES: dict[str, tuple[str, str]] = {
    "nyc": ("New York", "NY"),
    "new york": ("New York", "NY"),
    "new york city": ("New York", "NY"),
    "manhattan": ("Manhattan", "NY"),
    "sf": ("San Francisco", "CA"),
    "la": ("Los Angeles", "CA"),
    "dc": ("Washington", "DC"),
    "washington dc": ("Washington", "DC"),
    "washington d.c.": ("Washington", "DC"),
    "philly": ("Philadelphia", "PA"),
}

WORLDWIDE_WORDS = ("anywhere", "worldwide", "global", "globally", "earth", "world", "any location")
REMOTE_WORDS = ("remote", "work from home", "wfh", "telecommute", "telework", "distributed", "virtual")
HYBRID_WORDS = ("hybrid", "flexible location")
ONSITE_WORDS = ("on-site", "onsite", "on site", "in-office", "in office", "in person", "in-person")
REGION_WORDS = ("emea", "apac", "latam", "americas", "europe", "eu", "north america", "asia")
_WORK_STYLE = re.compile(
    r"(?i)(?<![a-z])(?:"
    + "|".join(map(re.escape, REMOTE_WORDS + HYBRID_WORDS + ONSITE_WORDS))
    + r")(?![a-z])"
)
_STYLE_THEN_PLACE = re.compile(r"(?i)\W*(?:in|from|near|around|within|at)\s+\w")  # "Hybrid in Leeds"
# Words that say nothing about the job beside a work style: "Remote, US only", "Hybrid (3 days/week)".
_FILLER = (
    "a an and at based for from in near of only or the to with within "
    "fully full completely flexible first friendly ok okay eligible possible optional option options "
    "available preferred required work working job role position opportunity candidates residents "
    "day days per week weekly hours office offices hq "
    "area bay city coast greater metro region east west north south northeast northwest southeast southwest "
    "midwest central eastern mountain pacific time zone zones timezone timezones "
    "est edt et cst cdt ct mst mdt mt pst pdt pt utc gmt cet bst"
)
_STYLE_FILLER = frozenset(_FILLER.split())
_PLACE_WORDS = 4  # "United States of America"


@cache
def metros() -> dict[str, dict[str, Any]]:
    """Metro aliases from the bundled `config/metros.yaml` (FR-403)."""
    return load_metros(bundled_config_path("metros.yaml"))


def load_metros(path: Path) -> dict[str, dict[str, Any]]:
    """Parse a metros file: `{metros: {"New York, NY": {state: [...], cities: [...]}}}`."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw = data.get("metros", {})
    return {str(name): dict(spec or {}) for name, spec in raw.items()}


@cache
def known_cities() -> frozenset[str]:
    """Lower-case city names that appear in any metro, plus aliases."""
    cities = {alias for alias in CITY_ALIASES} | {city.lower() for city, _ in CITY_ALIASES.values()}
    for spec in metros().values():
        cities.update(str(city).lower() for city in spec.get("cities", []))
    return frozenset(cities)


def state_code(token: str) -> str | None:
    """'NY' or 'New York' -> 'NY'. Two-letter codes must be upper case in the source text."""
    stripped = token.strip().strip(".")
    if len(stripped) == 2 and stripped.isupper() and stripped in US_STATES:
        return stripped
    return STATE_BY_NAME.get(stripped.lower())


def country_code(token: str) -> str | None:
    """'United States' / 'USA' / 'UK' -> ISO code."""
    return COUNTRIES.get(token.strip().lower().replace(".", "") or "-")


def has_any(text: str, words: tuple[str, ...]) -> bool:
    """Whole-word/phrase match of any of `words` in lower-cased `text`."""
    lowered = text.lower()
    return any(re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", lowered) for word in words)


def is_only_location(fragment: str) -> bool:
    """True when every word of a title fragment is a place, a work style or filler: "Remote (US)",
    "NYC", "Hybrid, 3 days a week". "Hybrid Cloud" and "Global Payments" are specialisms (P-143)."""
    rest, styles = _WORK_STYLE.subn(" ", fragment)
    if styles and _STYLE_THEN_PLACE.match(rest):
        return True
    words = re.findall(r"[^\W_]+(?:\.[^\W_]+)*\.?", rest)
    places = at = 0
    while at < len(words):
        for size in range(min(_PLACE_WORDS, len(words) - at), 0, -1):
            if _names_a_place(" ".join(words[at : at + size])):
                places += 1
                at += size
                break
        else:
            word = words[at].lower()
            filler = word in _STYLE_FILLER or word.isdigit() if styles else word in ("and", "or")
            if not filler:
                return False
            at += 1
    return bool(styles or places)


def _names_a_place(words: str) -> bool:
    # "PR" in a title almost always means public relations, not Puerto Rico.
    return words != "PR" and (_is_place_token(words) or words.lower() in WORLDWIDE_WORDS + REGION_WORDS)


def looks_like_location(fragment: str) -> bool:
    """True when a line such as "Remote (US), 3 days in Leeds" mentions a place or work mode. Titles
    need `is_only_location`: there "Distributed Systems" isn't one."""
    text = fragment.strip(" -\u2013\u2014|,:()[]")
    if not text:
        return False
    if has_any(text, REMOTE_WORDS + HYBRID_WORDS + ONSITE_WORDS + WORLDWIDE_WORDS + REGION_WORDS):
        return True
    parts = [p.strip() for p in re.split(r"[,/;]| or | and ", text) if p.strip()]
    # "PR" in a title almost always means public relations, not Puerto Rico.
    return all(p != "PR" and _is_place_token(p) for p in parts)


def _is_place_token(token: str) -> bool:
    return state_code(token) is not None or country_code(token) is not None or token.lower() in known_cities()
