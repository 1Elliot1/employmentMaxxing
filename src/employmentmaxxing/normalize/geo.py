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


def looks_like_location(fragment: str) -> bool:
    """True when a title fragment such as "Remote (US)" or "NYC" names a place or work mode."""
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
