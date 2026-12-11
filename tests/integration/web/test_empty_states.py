"""AT-UX-01: every empty screen says what to do next."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url="http://127.0.0.1:8765") as client:
        yield client


def test_AT_UX_01_no_sources_enabled(ctx: AppContext, web: TestClient) -> None:
    """With every source off, Search and Sources both say so and link to where to fix it."""
    with ctx.session_factory() as session, session.begin():
        for source_id in REGISTRY:
            set_source_enabled(session, source_id, False)
    search = web.get("/search").text
    assert (
        "No jobs yet" in search and "No job sources are turned on" in search and 'href="/sources"' in search
    )
    sources = web.get("/sources").text
    assert "No sources are turned on" in sources and 'href="/setup"' in sources
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "greenhouse", True)
    assert "No sources are turned on" not in web.get("/sources").text
    assert "No job sources are turned on" not in web.get("/search").text


def test_AT_UX_01_no_results_no_applications_no_companies(ctx: AppContext, web: TestClient) -> None:
    with ctx.session_factory() as session:
        insert_job(session, source="lever", posted=NOW - timedelta(days=1), now=NOW, title="Copywriter")
    no_results = web.get("/search?q=astronaut").text
    assert "No jobs match" in no_results and "Clear all filters" in no_results
    tracker = web.get("/tracker").text
    assert "No applications yet" in tracker and 'href="/tracker/new"' in tracker
    companies = web.get("/companies").text
    assert "No watched companies yet" in companies
    saved = web.get("/saved").text
    assert "No saved searches yet" in saved
    triage = web.get("/triage").text
    assert "Save a search first" in triage
    insights = web.get("/insights").text
    assert "No applications yet" in insights
