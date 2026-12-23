"""P-147: sources that give the country as a code. "Berlin, BE, DE" was stored as Berlin, Delaware."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from employmentmaxxing.connectors.ats.bamboohr import BambooHrConnector
from employmentmaxxing.connectors.ats.jsonld import JsonLdConnector, locations_of
from employmentmaxxing.connectors.ats.smartrecruiters import SmartRecruitersConnector
from employmentmaxxing.connectors.ats.workable import WorkableConnector
from employmentmaxxing.connectors.ats.workday import WorkdayConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.domain import RemoteType
from employmentmaxxing.normalize.posting import derive_fields

FETCHED = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


def _address(city: str, region: str, country: str) -> dict[str, Any]:
    address = {"addressLocality": city, "addressRegion": region, "addressCountry": country}
    return {"@type": "Place", "address": address}


def _jsonld(city: str, region: str, country: str) -> tuple[Any, dict[str, Any]]:
    return JsonLdConnector(), {
        "title": "Editor",
        "hiringOrganization": {"name": "Acme"},
        "jobLocation": _address(city, region, country),
        "_page_url": "https://acme.example.com/jobs/1",
    }


def _smartrecruiters(city: str, region: str, country: str) -> tuple[Any, dict[str, Any]]:
    location = {"city": city, "region": region, "country": country.lower()}
    return SmartRecruitersConnector(), {
        "id": "1",
        "name": "Editor",
        "location": location,
        "_company_slug": "Acme",
    }


def _workable(city: str, region: str, country: str) -> tuple[Any, dict[str, Any]]:
    return WorkableConnector(), {
        "shortcode": "A1",
        "title": "Editor",
        "url": "https://apply.workable.com/j/A1",
        "city": city,
        "state": region,
        "country": country,
        "_slug": "acme",
        "_company_hint": "Acme",
    }


def _bamboohr(city: str, region: str, country: str) -> tuple[Any, dict[str, Any]]:
    return BambooHrConnector(), {
        "id": "1",
        "jobOpeningName": "Editor",
        "_slug": "acme",
        "_company_hint": "Acme",
        "_detail": {"location": {"city": city, "state": region, "addressCountry": country}},
    }


def _workday(city: str, region: str, country: str) -> tuple[Any, dict[str, Any]]:
    return WorkdayConnector(), {
        "title": "Editor",
        "externalPath": "/job/Editor_R-1",
        "_tenant": "acme",
        "_wd_host": "wd1",
        "_site": "Careers",
        "_company_hint": "Acme",
        "_detail": {"location": f"{country}, {region}, {city}"},
    }


@pytest.mark.parametrize("source", [_jsonld, _smartrecruiters, _workable, _bamboohr, _workday])
@pytest.mark.parametrize(
    ("place", "expected"),
    [
        (("Berlin", "BE", "DE"), ("Berlin", None, "DE")),
        (("Toronto", "ON", "CA"), ("Toronto", None, "CA")),
        (("Hyderabad", "TG", "IN"), ("Hyderabad", None, "IN")),
        (("Panaji", "GA", "IN"), ("Panaji", None, "IN")),  # Goa, not Georgia, and not Indiana
        (("Kiel", "Schleswig-Holstein", "DE"), ("Kiel", None, "DE")),
        (("Portland", "OR", "US"), ("Portland", "OR", "US")),
        (("Santa Clara", "CA", "US"), ("Santa Clara", "CA", "US")),
    ],
)
def test_a_country_code_is_read_as_a_country(
    source: Any, place: tuple[str, str, str], expected: tuple[str | None, str | None, str | None]
) -> None:
    connector, data = source(*place)
    (location,) = derive_fields(connector.normalize(RawPosting(data), FETCHED)).locations
    assert (location.city, location.state, location.country) == expected


@pytest.mark.parametrize("source", [_jsonld, _smartrecruiters, _workable, _bamboohr])
def test_a_country_code_alone_after_the_city(source: Any) -> None:
    connector, data = source("Kiel", "", "DE")
    (location,) = derive_fields(connector.normalize(RawPosting(data), FETCHED)).locations
    assert (location.city, location.state, location.country) == ("Kiel", None, "DE")


def test_a_remote_job_abroad_is_not_open_to_the_us() -> None:
    """The scope follows the country: "Berlin, BE, DE" was open to the US when remote."""
    connector, data = _smartrecruiters("Berlin", "BE", "DE")
    data["location"]["remote"] = True
    derived = derive_fields(connector.normalize(RawPosting(data), FETCHED))
    assert (derived.remote_type, derived.remote_scope) == (RemoteType.REMOTE, "country:DE")


def test_jsonld_country_as_an_object() -> None:
    place = _address("Lyon", "ARA", "")
    place["address"]["addressCountry"] = {"@type": "Country", "name": "FR"}
    assert locations_of([place, place]) == ("Lyon, France",)
