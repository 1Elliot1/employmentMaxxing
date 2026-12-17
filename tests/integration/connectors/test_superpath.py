"""Superpath Jobs RSS tests (an anonymized fixture built from the live feed). docs/ACCEPTANCE.md §3.2.

The shared AT-SRC-02/03/04 checks for Superpath are in test_remote_boards.py.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.connectors.feeds.rss import parse_feed
from employmentmaxxing.connectors.feeds.superpath import (
    UNKNOWN_COMPANY,
    SuperpathConnector,
    parse_locations,
    parse_salary,
    split_places,
    split_title,
    wants_superpath,
)
from employmentmaxxing.db.models import Company, Job
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.normalize.locations import parse_locations as parse_location_texts
from employmentmaxxing.profiles import load_profiles, parse_profile
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_body, fixture_response, run_refresh

FEED = "https://jobs.superpath.co/api/rss.xml"
LATER = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)  # after every publish time in the fixture
ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
PROFILE = """
profiles:
  - id: writing
    name: Writing
    title_any: [content writer, content lead, storyteller, social media editor]
    locations: ["Remote (US)"]
    remote_scope: us
    sources:
      superpath: true
"""


def postings() -> list[Any]:
    items = parse_feed(str(fixture_body("superpath", "feed_basic")).encode(), "superpath")
    return [SuperpathConnector().normalize(RawPosting(item), LATER) for item in items]


def test_AT_SRC_01_parse_superpath() -> None:
    """AT-SRC-01: role and company from "Role @ Company", the employer's link, places, type, salary, date."""
    found = postings()
    assert len(found) == 6
    first = found[0]
    assert (first.title, first.company_name) == ("Senior Content Writer", "Acme Inc")
    assert first.source_job_id == "recAcmeWriter0001"
    assert (
        first.url
        == first.apply_url
        == first.direct_url
        == "https://job-boards.greenhouse.io/acme/jobs/4000000001"
    )
    assert first.locations_raw == ("Remote - United States",) and first.remote_hint is RemoteType.REMOTE
    assert first.employment_type_raw == "full-time" and first.department == "Writer"
    assert (first.salary_min, first.salary_max, first.salary_currency, first.salary_period) == (
        120000.0,
        150000.0,
        "USD",
        "year",
    )
    assert first.salary_origin is SalaryOrigin.STRUCTURED
    assert first.posted_claim_at == datetime(2026, 12, 9, 15, 0, 14, tzinfo=UTC)
    assert first.posted_confidence is PostedConfidence.APPROX  # when Superpath added it
    assert first.posted_claim_text == "Wed, 09 Dec 2026 15:00:14 GMT"
    assert first.description_html.startswith("<p>Writes long-form guides")
    assert SuperpathConnector.policy.provides_full_description is False  # Superpath's own summary


def test_superpath_edge_items() -> None:
    """A link back to Superpath, an undisclosed company, several places, a bare item, CAD, no place."""
    _first, globex, unknown, initech, umbrella, social = postings()
    assert globex.title == "Content & Media Lead" and globex.direct_url is None  # Superpath's own page
    assert globex.url == "https://jobs.superpath.co/?job=recGlobexLead0002"
    assert globex.locations_raw == (
        "Hybrid - San Francisco, California, United States",
        "Hybrid - New York, New York, United States",
    )
    assert globex.salary_min == globex.salary_max == 60000.0
    assert unknown.company_name == UNKNOWN_COMPANY and unknown.department == "SEO & AEO"
    assert unknown.locations_raw == ("Hybrid - Munich, Germany",) and unknown.salary_min is None
    assert unknown.employment_type_raw == "contract"
    assert initech.department is None and initech.employment_type_raw is None  # only a Location line
    assert initech.locations_raw == ("Indianapolis, Indiana, United States",) and initech.remote_hint is None
    assert (umbrella.salary_currency, umbrella.salary_min, umbrella.locations_raw) == (
        "CAD",
        80000.0,
        ("Onsite - Vancouver, Canada",),
    )
    assert umbrella.employment_type_raw == "freelance"
    assert social.locations_raw == ("Remote",) and social.remote_hint is RemoteType.REMOTE


def test_superpath_places_parse_as_the_app_reads_them() -> None:
    """The strings handed to the location parser come out as the right city, state and country."""
    _first, globex, unknown, initech, umbrella, _social = postings()
    places = [(loc.city, loc.state, loc.country) for loc in parse_location_texts(globex.locations_raw)]
    assert places == [("San Francisco", "CA", "US"), ("New York", "NY", "US")]
    (munich,) = parse_location_texts(unknown.locations_raw)
    assert (munich.city, munich.country, munich.remote_type) == ("Munich", "DE", RemoteType.HYBRID)
    (indianapolis,) = parse_location_texts(initech.locations_raw)
    assert (indianapolis.city, indianapolis.state) == ("Indianapolis", "IN")
    (vancouver,) = parse_location_texts(umbrella.locations_raw)
    assert (vancouver.city, vancouver.country) == ("Vancouver", "CA")


@pytest.mark.parametrize(
    ("text", "places"),
    [
        ("United States", ["United States"]),
        ("Canada, United States", ["Canada", "United States"]),
        ("Berlin, Germany", ["Berlin, Germany"]),
        ("London, England, United Kingdom", ["London, United Kingdom"]),
        ("United States, California, United States", ["United States", "California, United States"]),
        (
            "Austin, Texas, United States, Toronto, Ontario, Canada",
            ["Austin, Texas, United States", "Toronto, Canada"],
        ),
        ("Somewhere", ["Somewhere"]),
        ("", []),
    ],
)
def test_superpath_split_places(text: str, places: list[str]) -> None:
    assert split_places(text) == places


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Remote \u2014 Poland", (["Remote - Poland"], RemoteType.REMOTE)),
        ("Onsite", (["Onsite"], RemoteType.ONSITE)),
        ("Toronto, Ontario, Canada", (["Toronto, Canada"], None)),
        ("", ([], None)),
    ],
)
def test_superpath_locations(value: str, expected: tuple[list[str], RemoteType | None]) -> None:
    assert parse_locations(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("135000\u2013185000 USD / Annual", (135000.0, 185000.0, "USD", "year")),
        ("45\u201360 USD / Hourly", (45.0, 60.0, "USD", "hour")),
        ("90000 GBP / Annual", (90000.0, 90000.0, "GBP", "year")),
        ("120,000\u2013100,000 EUR", (100000.0, 120000.0, "EUR", None)),
        ("Competitive", None),
        ("", None),
    ],
)
def test_superpath_salary(value: str, expected: tuple[float, float, str, str | None] | None) -> None:
    assert parse_salary(value) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Writer @ Acme", ("Writer", "Acme")),
        ("Writer @ Unknown", ("Writer", UNKNOWN_COMPANY)),
        ("Writer @ ", ("Writer", UNKNOWN_COMPANY)),
        ("Writer, no company", ("Writer, no company", UNKNOWN_COMPANY)),
        ("Email @ scale writer @ Globex", ("Email @ scale writer", "Globex")),
    ],
)
def test_superpath_split_title(title: str, expected: tuple[str, str]) -> None:
    assert split_title(title) == expected


def test_superpath_runs_only_when_a_profile_asks() -> None:
    """`superpath: true`, or no key on a profile that reads ProBlogger (saved before Superpath existed)."""

    def profile(**sources: Any) -> Any:
        return parse_profile({"id": "a", "name": "A", "sources": sources})

    assert wants_superpath([profile(superpath=True)])
    assert wants_superpath([profile(problogger=True)])
    assert not wants_superpath([profile(problogger=True, superpath=False)])
    assert not wants_superpath([profile(), profile(problogger=False)])
    assert SuperpathConnector().query_targets([profile()]) == []
    assert len(SuperpathConnector().query_targets([profile(superpath=False), profile(superpath=True)])) == 1


def test_superpath_refresh_stores_jobs_and_discovers_boards(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """A refresh stores the feed's jobs and records the employer boards it links (FR-303) without
    fetching them when auto-watch is off."""
    frozen_clock.set(LATER)
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    ctx.settings = replace(ctx.settings, auto_watch_discovered=False)
    router = Router().add(FEED, fixture_response("superpath", "feed_basic"))
    (run,) = run_refresh(ctx, router, sources=["superpath"]).runs
    assert (run.status, run.fetched, run.new) == ("ok", 6, 6)
    with ctx.session_factory() as session:
        companies = {(c.ats_type, c.ats_slug): c for c in session.scalars(select(Company))}
        assert {key for key, c in companies.items() if c.discovered_via == "superpath"} >= {
            ("greenhouse", "acme"),
            ("ashby", "umbrella"),
        }
        assert not any(c.watched for c in companies.values())
        titles = set(session.scalars(select(Job.title)))
    assert {"Senior Content Writer", "Brand Storyteller"} <= titles
    assert router.count(FEED) == 1 and len(router.requests) == 1


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def test_superpath_box_in_the_profile_editor(ctx: AppContext, web: TestClient) -> None:
    """The box follows ProBlogger for a profile without the key, and saving stores the choice."""
    ctx.paths.role_profiles_path.write_text(
        "profiles:\n  - id: writing\n    name: Writing\n    title_any: [writer]\n    sources:\n"
        "      problogger: true\n",
        encoding="utf-8",
    )
    page = web.get("/profiles/writing").text
    assert 'name="sources.superpath" value="on" checked' in page
    form = {"name": "Writing", "enabled": "on", "title_any": "writer", "remote": "any", "remote_scope": "any"}
    form |= {"sources.shown": "1", "sources.problogger": "on"}
    assert web.post("/profiles/writing", data=form, headers=HTMX).status_code == 204
    stored = load_profiles(ctx.paths).get("writing")
    assert (
        stored is not None and stored.sources["superpath"] is False and stored.sources["problogger"] is True
    )
    assert 'name="sources.superpath" value="on">' in web.get("/profiles/writing").text
