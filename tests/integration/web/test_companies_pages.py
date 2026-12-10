"""Companies page, add-company flow and watchlist actions over HTTP (FR-301..303)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.db.models import Company
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, make_http, public_resolver

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
GH_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


@pytest.fixture
def router() -> Router:
    return (
        Router()
        .add(GH_API, fixture_response("greenhouse", "board_basic"))
        .add(
            "https://boards-api.greenhouse.io/v1/boards/nope/jobs",
            fixture_response("greenhouse", "not_found_404"),
        )
    )


@pytest.fixture
def client(ctx: AppContext, router: Router) -> Iterator[TestClient]:
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as test_client:
        yield test_client


def test_companies_page_tabs_and_empty_states(client: TestClient) -> None:
    html = client.get("/companies").text
    assert "<h1>Companies</h1>" in html and "No watched companies yet" in html
    assert 'aria-current="page">Watched (0)' in html
    assert "Nothing discovered yet" in client.get("/companies?tab=discovered").text
    assert "No ignored companies" in client.get("/companies?tab=ignored").text
    assert "No watched companies yet" in client.get("/companies?tab=bogus").text


def test_add_company_check_then_confirm(client: TestClient, ctx: AppContext, router: Router) -> None:
    """FR-301 in the UI: check shows the board and job count; confirming saves and watches it."""
    check = client.post("/companies/check", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    assert check.status_code == 200
    assert "Found Acme on Greenhouse with 4 open job(s)." in check.text
    assert "Watch Acme" in check.text
    with ctx.session_factory() as session:
        assert session.scalars(select(Company)).all() == []  # checking saves nothing
    added = client.post("/companies/add", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    assert added.status_code == 204 and added.headers["hx-redirect"] == "/companies?tab=watched"
    page = client.get("/companies").text
    assert "Watched (1)" in page and ">Acme<" in page and "(4 on the board)" in page
    assert router.count(GH_API) == 2


def test_add_company_problems_show_plain_messages(client: TestClient) -> None:
    missing = client.post("/companies/check", data={"url": "https://boards.greenhouse.io/nope"}, headers=HTMX)
    assert "no job board at that address" in missing.text
    failed_add = client.post(
        "/companies/add", data={"url": "https://boards.greenhouse.io/nope"}, headers=HTMX
    )
    assert failed_add.status_code == 200 and "no job board" in failed_add.text
    private = client.post("/companies/check", data={"url": "http://169.254.169.254/latest/"}, headers=HTMX)
    assert "private or local" in private.text
    assert (
        client.post(
            "/companies/check", data={"url": "x"}, headers={"Origin": "http://evil.example"}
        ).status_code
        == 403
    )


def test_watchlist_actions(client: TestClient, ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        company = Company(
            name="Globex",
            company_key="globex",
            ats_type="lever",
            ats_slug="globex",
            discovered_via="jobspy",
            created_at=ctx.clock.now(),
        )
        session.add(company)
        session.flush()
        company_id = company.id
    discovered = client.get("/companies?tab=discovered").text
    assert "Found via" in discovered
    response = client.post(f"/companies/{company_id}/approve", headers=HTMX)
    assert response.status_code == 204 and response.headers["hx-refresh"] == "true"
    assert "Watched (1)" in client.get("/companies").text
    plain = client.post(
        f"/companies/{company_id}/ignore",
        headers={"Origin": ORIGIN, "X-CSRF-Token": client.cookies["employmentmaxxing_csrf"]},
        follow_redirects=False,
    )
    assert plain.status_code == 303
    assert "Ignored (1)" in client.get("/companies?tab=ignored").text
    assert client.post(f"/companies/{company_id}/explode", headers=HTMX).status_code == 400
    assert client.post("/companies/9999/watch", headers=HTMX).status_code == 404
    assert client.post(f"/companies/{company_id}/remove", headers=HTMX).status_code == 204


def test_matching_counts_use_enabled_profiles(client: TestClient, ctx: AppContext) -> None:
    from datetime import UTC, datetime

    from emx_testing import insert_seed

    with ctx.session_factory() as session:
        insert_seed(session, datetime(2026, 12, 9, 15, 0, tzinfo=UTC))
    with ctx.session_factory() as session, session.begin():
        for company in session.scalars(select(Company)):
            company.watched = True
    page = client.get("/companies").text
    row = page.split(">Lumen Copy Co<", 1)[1].split("</tr>", 1)[0]
    cells = [cell.split("</td>")[0] for cell in row.split("<td>")[1:]]
    assert int(cells[2]) >= 1  # open jobs
    assert int(cells[3]) >= 1  # matching the copywriting profile
