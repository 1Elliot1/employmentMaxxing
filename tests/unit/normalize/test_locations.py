"""Location parsing and metro matching (AT-NORM-03)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from employmentmaxxing.domain import Location, RemoteType
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.normalize.geo import load_metros, looks_like_location, state_code
from employmentmaxxing.normalize.locations import (
    job_remote_scope,
    job_remote_type,
    location_text,
    metro_of,
    parse_locations,
    primary_location_key,
)
from employmentmaxxing.resources import bundled_config_path

R, H, ON, U = RemoteType.REMOTE, RemoteType.HYBRID, RemoteType.ONSITE, RemoteType.UNKNOWN
Row = tuple[str | None, str | None, str | None, RemoteType, str]

LOCATION_CASES: list[tuple[str, list[Row]]] = [
    ("Remote - US", [(None, None, "US", R, "us")]),
    ("New York, NY or Remote", [("New York", "NY", "US", ON, "unknown"), (None, None, None, R, "unknown")]),
    ("Hybrid - Boston, MA", [("Boston", "MA", "US", H, "unknown")]),
    ("Anywhere", [(None, None, None, R, "worldwide")]),
    ("Remote - Worldwide", [(None, None, None, R, "worldwide")]),
    # Feed regions (M4): "anywhere" names a scope, not a city; several countries are several places.
    ("Remote - Anywhere in the World", [(None, None, None, R, "worldwide")]),
    ("Anywhere in the U.S. (remote job)", [(None, None, "US", R, "us")]),
    ("Remote - USA, Canada", [(None, None, "US", R, "us"), (None, None, "CA", R, "country:CA")]),
    ("Washington, D.C.", [("Washington", "DC", "US", ON, "unknown")]),
    ("Brooklyn, NY", [("Brooklyn", "NY", "US", ON, "unknown")]),
    (
        "San Francisco, CA; New York, NY",
        [("San Francisco", "CA", "US", ON, "unknown"), ("New York", "NY", "US", ON, "unknown")],
    ),
    (
        "New York, NY, San Francisco, CA",
        [("New York", "NY", "US", ON, "unknown"), ("San Francisco", "CA", "US", ON, "unknown")],
    ),
    ("Remote (Canada)", [(None, None, "CA", R, "country:CA")]),
    ("United States", [(None, None, "US", U, "unknown")]),
    ("California", [(None, "CA", "US", U, "unknown")]),
    ("NYC", [("New York", "NY", "US", ON, "unknown")]),
    ("Remote, United States", [(None, None, "US", R, "us")]),
    ("US-Remote", [(None, None, "US", R, "us")]),
    ("US Remote", [(None, None, "US", R, "us")]),
    ("Remote in the US", [(None, None, "US", R, "us")]),
    ("London, United Kingdom", [("London", None, "GB", ON, "unknown")]),
    ("Toronto, ON, Canada", [("Toronto", None, "CA", ON, "unknown")]),
    ("Austin, Texas", [("Austin", "TX", "US", ON, "unknown")]),
    ("Washington, DC", [("Washington", "DC", "US", ON, "unknown")]),
    ("New York, New York, United States", [("New York", "NY", "US", ON, "unknown")]),
    ("Hybrid (New York City)", [("New York", "NY", "US", H, "unknown")]),
    ("Remote - EMEA", [(None, None, None, R, "unknown")]),
    ("On-site - Chicago, IL", [("Chicago", "IL", "US", ON, "unknown")]),
    ("Denver, CO | Remote (US)", [("Denver", "CO", "US", ON, "unknown"), (None, None, "US", R, "us")]),
    ("Multiple Locations", []),
    ("", []),
    ("Remote", [(None, None, None, R, "unknown")]),
    ("seattle, wa", [("Seattle", "WA", "US", ON, "unknown")]),
    # P-146: OR, IN and OK are states after a comma, not words.
    ("Portland, OR", [("Portland", "OR", "US", ON, "unknown")]),
    ("Portland, OR, USA", [("Portland", "OR", "US", ON, "unknown")]),
    ("Portland, OR 97201", [("Portland", "OR", "US", ON, "unknown")]),
    ("Portland, OR (Hybrid)", [("Portland", "OR", "US", H, "unknown")]),
    ("Hybrid - Portland, OR", [("Portland", "OR", "US", H, "unknown")]),
    ("Portland, OR or Remote", [("Portland", "OR", "US", ON, "unknown"), (None, None, None, R, "unknown")]),
    ("portland, or", [("Portland", "OR", "US", ON, "unknown")]),
    ("Indianapolis, IN", [("Indianapolis", "IN", "US", ON, "unknown")]),
    ("Tulsa, OK, United States", [("Tulsa", "OK", "US", ON, "unknown")]),
    ("Remote (OR)", [(None, "OR", "US", R, "us")]),
    ("Remote (WA, OR, CA)", [(None, s, "US", R, "us") for s in ("WA", "OR", "CA")]),
    ("Remote OK", [(None, None, None, R, "unknown")]),
    ("Remote, ok", [(None, None, None, R, "unknown")]),
    ("Remote (OK)", [(None, None, None, R, "unknown")]),
    ("Boston or Remote", [("Boston", None, None, ON, "unknown"), (None, None, None, R, "unknown")]),
    (
        "Austin, TX and Seattle, WA",
        [("Austin", "TX", "US", ON, "unknown"), ("Seattle", "WA", "US", ON, "unknown")],
    ),
    # P-147: a country's code after a city and a region, or one no state has.
    ("Berlin, BE, DE", [("Berlin", None, "DE", ON, "unknown")]),
    ("Toronto, ON, CA", [("Toronto", None, "CA", ON, "unknown")]),
    ("Hamilton, ON, CA", [("Hamilton", None, "CA", ON, "unknown")]),
    ("Kiel, SH, DE", [("Kiel", None, "DE", ON, "unknown")]),
    ("Boston, Chicago, USA", [("Boston", None, None, ON, "unknown"), ("Chicago", None, "US", ON, "unknown")]),
    ("Remote, Toronto, ON, CA", [("Toronto", None, "CA", R, "country:CA")]),
    ("Milan, MI, IT", [("Milan", None, "IT", ON, "unknown")]),
    ("Perth, WA, Australia", [("Perth", None, "AU", ON, "unknown")]),
    ("London, GB", [("London", None, "GB", ON, "unknown")]),
    ("Paris, FR", [("Paris", None, "FR", ON, "unknown")]),
    ("Berlin, DE", [("Berlin", None, "DE", ON, "unknown")]),
    ("Bengaluru, KA, IN", [("Bengaluru", None, "IN", ON, "unknown")]),
    ("Bengaluru, Karnataka, India", [("Bengaluru", None, "IN", ON, "unknown")]),
    ("Budapest, Hungary", [("Budapest", None, "HU", ON, "unknown")]),
    ("Wilmington, DE", [("Wilmington", "DE", "US", ON, "unknown")]),
    ("Santa Clara, CA, US", [("Santa Clara", "CA", "US", ON, "unknown")]),
    # P-154: a state before its country is a state; before a state it is a city.
    ("California, United States", [(None, "CA", "US", U, "unknown")]),
    ("Texas, US", [(None, "TX", "US", U, "unknown")]),
    ("Remote - California, United States", [(None, "CA", "US", R, "us")]),
    ("Delaware, OH", [("Delaware", "OH", "US", ON, "unknown")]),
    ("Lebanon, NH", [("Lebanon", "NH", "US", ON, "unknown")]),
    ("Mexico, MO", [("Mexico", "MO", "US", ON, "unknown")]),
]


def _rows(locations: list[Location]) -> list[Row]:
    return [(loc.city, loc.state, loc.country, loc.remote_type, loc.remote_scope) for loc in locations]


@pytest.mark.parametrize(("raw", "expected"), LOCATION_CASES)
def test_AT_NORM_03_locations(raw: str, expected: list[Row]) -> None:
    """AT-NORM-03: FR-403 location parsing (>= 15 table cases)."""
    assert _rows(parse_locations([raw])) == expected


@pytest.mark.parametrize("run", [" ", "\n", "\t ", ", ", "- ", "OR ", "1"])
def test_a_long_run_in_a_place_is_read_quickly(run: str) -> None:
    """P-152: 20,000 spaces in a place took 15 seconds, while the refresh holds the database."""
    started = time.perf_counter()
    (first, *_) = parse_locations(["Boston, MA; " + run * 20_000 + "x"])
    assert first.city == "Boston"
    assert time.perf_counter() - started < 2


def test_AT_NORM_03_case_count() -> None:
    assert len(LOCATION_CASES) >= 15


def test_AT_NORM_03_brooklyn_matches_metro_nyc() -> None:
    """AT-NORM-03: "Brooklyn, NY" matches the NYC metro alias list."""
    (brooklyn,) = parse_locations(["Brooklyn, NY"])
    assert metro_of(brooklyn) == "New York, NY"
    assert metro_of(Location(city="Jersey City", state="NJ")) == "New York, NY"
    assert metro_of(Location(city="Brooklyn")) == "New York, NY"
    assert metro_of(Location(city="Cambridge", country="US")) == "Boston, MA"
    assert metro_of(Location(city="Cambridge", country="GB")) is None  # P-153
    assert metro_of(Location(city="Portland", state="OR")) is None
    assert metro_of(Location(city="Cambridge", state="NY")) is None  # Cambridge, MA is Boston, not NYC
    assert metro_of(Location(remote_type=R, remote_scope="us")) == "Remote (US)"
    assert metro_of(Location(remote_type=R, remote_scope="worldwide")) is None


def test_remote_hint_applies_when_text_is_silent() -> None:
    (loc,) = parse_locations(["New York, NY"], RemoteType.REMOTE)
    assert (loc.city, loc.remote_type, loc.remote_scope) == ("New York", R, "us")
    assert parse_locations([], RemoteType.REMOTE) == [Location(remote_type=R)]
    assert parse_locations([], None) == []
    (hybrid,) = parse_locations(["Austin, TX"], RemoteType.HYBRID)
    assert hybrid.remote_type is H


def test_multiple_strings_are_merged_without_duplicates() -> None:
    locations = parse_locations(["Remote - US", "Remote (US)", "Boston, MA"])
    assert _rows(locations) == [(None, None, "US", R, "us"), ("Boston", "MA", "US", ON, "unknown")]


def test_job_level_helpers() -> None:
    locations = parse_locations(["Boston, MA", "Hybrid - Austin, TX", "Remote - US"])
    assert job_remote_type(locations) is R
    assert job_remote_scope(locations) == "us"
    assert primary_location_key(locations) == "boston|ma"
    assert location_text(locations) == "Boston, MA; Hybrid: Austin, TX; Remote (US)"
    assert job_remote_type(parse_locations(["Hybrid - Austin, TX", "Boston, MA"])) is H
    assert job_remote_type(parse_locations(["Boston, MA"])) is ON
    assert job_remote_type([]) is U
    assert job_remote_scope(parse_locations(["Boston, MA"])) == "unknown"
    assert primary_location_key([]) == "unknown"
    assert primary_location_key(parse_locations(["Remote - US"])) == "remote:us"


def test_location_display_and_round_trip() -> None:
    cases = {
        Location(city="London", country="GB"): "London, GB",
        Location(remote_type=R, remote_scope="country:CA"): "Remote (CA)",
        Location(remote_type=R, remote_scope="worldwide"): "Remote (Anywhere)",
        Location(remote_type=H): "Hybrid",
        Location(country="US"): "US",
        Location(): "Unknown",
    }
    for location, text in cases.items():
        assert location.display() == text
        assert Location.from_dict(location.as_dict()) == location


def test_geo_helpers() -> None:
    assert state_code("ny") is None  # two-letter codes must be upper case
    assert state_code("NY") == "NY"
    assert state_code("new york") == "NY"
    assert looks_like_location("Remote (US)")
    assert looks_like_location("New York, NY")
    assert not looks_like_location("Detection & Response")
    assert not looks_like_location("PR")
    assert not looks_like_location(" - ")


def test_metros_file_loads(tmp_path: Path) -> None:
    metros = load_metros(bundled_config_path("metros.yaml"))
    assert "Brooklyn" in metros["New York, NY"]["cities"]
    empty = tmp_path / "metros.yaml"
    empty.write_text("", encoding="utf-8")
    assert load_metros(empty) == {}
    with pytest.raises(ConfigError, match="missing"):
        bundled_config_path("nope.yaml")
