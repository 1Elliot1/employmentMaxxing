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
        # a discovered company that gets watched is fetched at once (P-046)
        .add("https://api.lever.co/v0/postings/globex", fixture_response("lever", "board_basic"))
    )


@pytest.fixture
def client(ctx: AppContext, router: Router) -> Iterator[TestClient]:
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as test_client:
        yield test_client
        assert app.state.refresh_manager.wait(timeout=30)  # watching fetches the board (P-046)


def test_companies_page_tabs_and_empty_states(client: TestClient) -> None:
    html = client.get("/companies").text
    assert "<h1>Companies</h1>" in html and "No watched companies yet" in html
    # PROBLEMS P-004: the help text lists every board system.
    assert "Oracle, BambooHR, Teamtailor and Jobvite boards" in html
    assert 'aria-current="page">Watched (0)' in html
    assert "Nothing discovered yet" in client.get("/companies?tab=discovered").text
    assert "No ignored companies" in client.get("/companies?tab=ignored").text
    assert "No watched companies yet" in client.get("/companies?tab=bogus").text


def test_add_company_check_then_confirm(client: TestClient, ctx: AppContext, router: Router) -> None:
    """FR-301 in the UI: check shows the board and job count; confirming saves and watches it, and
    its jobs are fetched at once (P-046)."""
    check = client.post("/companies/check", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    assert check.status_code == 200
    assert "Found Acme on Greenhouse with 4 open job(s)." in check.text
    assert "Watch Acme" in check.text
    with ctx.session_factory() as session:
        assert session.scalars(select(Company)).all() == []  # checking saves nothing
    added = client.post("/companies/add", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    assert added.status_code == 204
    assert added.headers["hx-redirect"].startswith("/companies?tab=watched&added=")
    assert client.app.state.refresh_manager.wait(timeout=30)  # type: ignore[attr-defined]
    page = client.get("/companies").text
    assert "Watched (1)" in page and ">Acme<" in page and "on the board" not in page
    assert router.count(GH_API) == 3  # check, confirm, then the jobs themselves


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


def _oracle_company_with_job(ctx: AppContext) -> tuple[int, int]:
    """A watched Oracle board named by its short code, with one job listed under that code."""
    from emx_testing import insert_job

    now = ctx.clock.now()
    with ctx.session_factory() as session:
        job = insert_job(session, source="oracle", posted=now, now=now, company="acme")
        company = session.get(Company, job.company_id)
        assert company is not None
        company.ats_type, company.ats_slug, company.watched = "oracle", "acme/CX_1001", True
        session.commit()
        return company.id, job.id


def test_rename_company_on_the_companies_page(client: TestClient, ctx: AppContext) -> None:
    """ROADMAP C1: every row has a Rename form; saving it with "also use it for jobs" renames the
    company and its jobs (job page and search show it) and says what changed."""
    from employmentmaxxing.db.models import Job

    company_id, job_id = _oracle_company_with_job(ctx)
    page = client.get("/companies").text
    assert f'action="/companies/{company_id}/rename"' in page
    assert 'Rename<span class="visually-hidden"> acme</span>' in page
    assert (
        f'id="rename-name-{company_id}" name="name" type="text" required maxlength="200" value="acme"' in page
    )

    response = client.post(
        f"/companies/{company_id}/rename",
        data={"name": "Acme Inc", "update_jobs": "on", "tab": "watched"},
        headers=HTMX,
    )
    target = f"/companies?tab=watched&renamed={company_id}&jobs=1&apps=0#rename-notice"
    assert response.status_code == 204 and response.headers["hx-redirect"] == target
    page = client.get(target).text
    assert "Renamed to “Acme Inc”. 1 job and 0 Tracker entries updated." in page
    assert ">Acme Inc<" in page and ">acme<" not in page
    assert "Acme Inc" in client.get(f"/jobs/{job_id}").text
    assert "Acme Inc" in client.get("/search?q=company:%22Acme+Inc%22&posted_within=any").text

    alone = client.post(
        f"/companies/{company_id}/rename", data={"name": "Acme Corp", "tab": "ignored"}, headers=HTMX
    )
    assert alone.headers["hx-redirect"] == f"/companies?tab=ignored&renamed={company_id}#rename-notice"
    page = client.get(f"/companies?renamed={company_id}").text
    assert "Renamed to “Acme Corp”. Jobs already found keep their names." in page
    with ctx.session_factory() as session:
        job = session.get(Job, job_id)
        assert job is not None and job.company_name == "Acme Inc"


def test_rename_company_problems(client: TestClient, ctx: AppContext) -> None:
    """A blank name re-shows the form with the message and changes nothing; an unknown company is a
    404; a request from another site is refused; without HTMX the form still works."""
    company_id, _ = _oracle_company_with_job(ctx)
    blank = client.post(
        f"/companies/{company_id}/rename", data={"name": "   ", "update_jobs": "on"}, headers=HTMX
    )
    assert blank.status_code == 200
    assert "Type a name for the company." in blank.text and 'aria-invalid="true"' in blank.text
    assert f'<details id="rename-{company_id}" class="rename-company" open>' in blank.text
    assert 'name="update_jobs" value="on"' in blank.text and " checked>" in blank.text
    too_long = client.post(f"/companies/{company_id}/rename", data={"name": "x" * 201}, headers=HTMX)
    assert "too long (at most 200 characters)" in too_long.text
    assert client.post("/companies/9999/rename", data={"name": "Acme Inc"}, headers=HTMX).status_code == 404
    foreign = client.post(
        f"/companies/{company_id}/rename",
        data={"name": "Evil"},
        headers={"HX-Request": "true", "Origin": "http://evil.example"},
    )
    assert foreign.status_code == 403
    with ctx.session_factory() as session:
        company = session.get(Company, company_id)
        assert company is not None and company.name == "acme"

    plain_headers = {"Origin": ORIGIN, "X-CSRF-Token": client.cookies["employmentmaxxing_csrf"]}
    plain = client.post(
        f"/companies/{company_id}/rename",
        data={"name": "Acme Inc", "tab": "bogus"},
        headers=plain_headers,
        follow_redirects=False,
    )
    assert plain.status_code == 303
    assert plain.headers["location"] == f"/companies?tab=watched&renamed={company_id}#rename-notice"
    plain_blank = client.post(
        f"/companies/{company_id}/rename", data={"name": ""}, headers=plain_headers, follow_redirects=False
    )
    assert plain_blank.status_code == 400 and "Type a name for the company." in plain_blank.text
    for query in ("renamed=abc", "renamed=9999", ""):
        assert "Renamed to" not in client.get(f"/companies?{query}").text


def test_rename_form_on_every_tab(client: TestClient, ctx: AppContext) -> None:
    """Discovered and ignored companies can be renamed too (discovery often names a board by its code)."""
    now = ctx.clock.now()
    with ctx.session_factory() as session, session.begin():
        session.add_all(
            [
                Company(
                    name="globex-labs",
                    company_key="globex labs",
                    ats_type="lever",
                    ats_slug="globex-labs",
                    discovered_via="remotive",
                    created_at=now,
                ),
                Company(
                    name="initech",
                    company_key="initech",
                    ats_type="ashby",
                    ats_slug="initech",
                    ignored=True,
                    created_at=now,
                ),
            ]
        )
    assert (
        'Rename<span class="visually-hidden"> globex-labs</span>'
        in client.get("/companies?tab=discovered").text
    )
    assert 'Rename<span class="visually-hidden"> initech</span>' in client.get("/companies?tab=ignored").text
