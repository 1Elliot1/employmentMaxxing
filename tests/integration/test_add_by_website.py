"""Add a company by its website (ROADMAP item 1, D-117): detection follows the site's careers links."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.bulk_add import add_one
from employmentmaxxing.companies import AddResult, check_company
from employmentmaxxing.db.models import Company
from employmentmaxxing.ingest import detect as detect_module
from employmentmaxxing.ingest.detect import MAX_FOLLOWED, Detection, detect
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import Responder, Router, fixture_response, make_http, public_resolver, status_response

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
SITE = "https://globex.com"
GH_API = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"


def html(*parts: str, title: str = "Globex") -> Responder:
    body = f"<html><head><title>{title}</title></head><body>{''.join(parts)}</body></html>"
    return lambda request: httpx.Response(200, text=body, request=request)


def link(address: str, text: str = "Careers") -> str:
    return f'<a href="{address}">{text}</a>'


def board(slug: str = "globex") -> str:
    return f'<iframe src="https://boards.greenhouse.io/embed/job_board?for={slug}"></iframe>'


def posting(title: str = "Editor", **fields: Any) -> str:
    item = {"@type": "JobPosting", "title": title, "hiringOrganization": {"name": "Globex Corp"}, **fields}
    return f'<script type="application/ld+json">{json.dumps(item)}</script>'


def site(**pages: Responder) -> Router:
    """globex.com with these pages: `home` and any others by their path (`_` for `/`, in order)."""
    router = Router()
    for name, responder in pages.items():
        router.add(SITE + ("" if name == "home" else "/" + name.replace("_", "/")), responder)
    return router


def run(
    ctx: AppContext, router: Router, url: str = "globex.com", resolver: Any = public_resolver
) -> Detection:
    async def go() -> Detection:
        async with make_http(router, ctx.clock) as http:
            return await detect(url, http, resolver=resolver)

    return asyncio.run(go())


def check(ctx: AppContext, router: Router, url: str = "globex.com") -> AddResult:
    async def go() -> AddResult:
        async with make_http(router, ctx.clock) as http:
            return await check_company(ctx, url, http, resolver=public_resolver)

    return asyncio.run(go())


def paths(router: Router) -> list[str]:
    return [request.url.path for request in router.requests]


def test_AT_DET_04_a_website_leads_to_its_board(ctx: AppContext) -> None:
    """AT-DET-04: only the site's name is typed; its Careers link has the board."""
    router = site(home=html(link("/about", "About us"), link("/careers")), careers=html(board()))
    found = run(ctx, router)
    assert (found.ats_type, found.slug, found.confidence) == ("greenhouse", "globex", "page")
    assert found.found_on == "https://globex.com/careers"
    assert paths(router) == ["/", "/careers"]
    # On the page that was asked for: nothing is followed, and there's nothing to point at.
    direct = site(careers=html(board(), link("/jobs", "Open roles")))
    assert run(ctx, direct, "https://globex.com/careers").found_on == ""
    assert paths(direct) == ["/careers"]


def test_AT_DET_04_a_page_or_two_deeper(ctx: AppContext) -> None:
    """AT-DET-04: the careers page's own "Open roles" link is tried before the home page's other links."""
    router = site(
        home=html(link("/careers"), link("/join-us", "Join us")),
        careers=html(link("/careers/roles", "See open roles")),
        careers_roles=html(board()),
    )
    found = run(ctx, router)
    assert found.slug == "globex" and found.found_on == "https://globex.com/careers/roles"
    assert paths(router) == ["/", "/careers", "/careers/roles"]


def test_a_careers_address_that_redirects_to_the_board(ctx: AppContext) -> None:
    router = site(
        home=html(link("/careers")),
        careers=status_response(302, {"Location": "https://boards.greenhouse.io/globex"}),
    ).add("https://boards.greenhouse.io/globex", html("Nothing but scripts"))
    found = run(ctx, router)
    assert (found.ats_type, found.slug) == ("greenhouse", "globex")
    assert found.found_on == "https://boards.greenhouse.io/globex"
    # The page asked for can redirect there too.
    asked = Router().add(f"{SITE}/jobs", status_response(301, {"Location": "https://jobs.lever.co/globex"}))
    asked.add("https://jobs.lever.co/globex", html("Nothing but scripts"))
    assert run(ctx, asked, "globex.com/jobs").ats_type == "lever"


def test_the_number_of_pages_is_limited(ctx: AppContext) -> None:
    """Each page leads to a new one: the start, four careers pages and one job's page, then it stops."""
    router = site(home=html(link("/1/jobs", "Jobs")))
    for n in range(1, 9):
        router.add(
            f"{SITE}/{n}/jobs", html(link(f"/{n + 1}/jobs", "Jobs"), link(f"/{n}/jobs/editor", "Editor"))
        )
        router.add(f"{SITE}/{n}/jobs/editor", html("An editor"))
    found = run(ctx, router)
    assert MAX_FOLLOWED == 4
    assert paths(router) == ["/", "/1/jobs", "/2/jobs", "/3/jobs", "/4/jobs", "/4/jobs/editor"]
    assert (found.ats_type, found.reason) == ("unknown", "no_board")
    assert "or on the careers pages it links to" in found.message and "View all jobs" in found.message


def test_no_page_is_opened_twice(ctx: AppContext) -> None:
    router = site(
        home=html(link("/careers"), link("/jobs", "Jobs")),
        careers=html(link("/"), link("/jobs", "Jobs"), link("https://www.globex.com/careers/")),
        jobs=status_response(302, {"Location": "/careers"}),
    )
    run(ctx, router)
    assert paths(router) == ["/", "/jobs", "/careers"]


def test_links_that_fail_do_not_end_the_search(ctx: AppContext) -> None:
    """An error page, a refused address and a dead connection: the next link is tried."""

    def dead(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no")

    router = site(
        home=html(link("/a/jobs", "Jobs"), link("https://jobs.globex.com/"), link("/careers")),
        a_jobs=lambda request: httpx.Response(404, text=board("globexinc"), request=request),
        careers=html(board()),
    ).add("https://jobs.globex.com/", dead)
    assert run(ctx, router).slug == "globex"
    assert len(router.requests) == 4


def test_AT_SEC_04_a_careers_link_to_a_private_address_is_never_opened(ctx: AppContext) -> None:
    """AT-SEC-04: every followed link goes through the address guard, redirects included."""

    def resolver(host: str, port: int) -> list[str]:
        return ["10.0.0.7"] if host == "careers.globex.com" else public_resolver(host, port)

    router = site(
        home=html(link("https://careers.globex.com/"), link("/careers")),
        careers=status_response(302, {"Location": "https://careers.globex.com/open"}),
    )
    assert run(ctx, router, resolver=resolver).reason == "no_board"
    assert router.hosts() == {"globex.com"}


def test_a_board_that_looks_like_another_companys_is_the_last_choice(ctx: AppContext) -> None:
    """P-038: a home page can carry someone else's board; the company's own is looked for first."""
    router = site(home=html(board("initech"), link("/careers")), careers=html(board("umbrella"), board()))
    found = run(ctx, router)
    assert (found.slug, found.found_on) == ("globex", "https://globex.com/careers")
    # Nothing better: the first one found, and the check says the names differ.
    router = site(home=html(board("initech"), link("/careers")), careers=html(board("umbrella")))
    router.add(GH_API.format("initech"), status_response(200, body={"jobs": [], "meta": {"total": 0}}))
    router.add(
        "https://boards-api.greenhouse.io/v1/boards/initech", status_response(200, body={"name": "Initech"})
    )
    result = check(ctx, router)
    assert result.ok and result.detection.slug == "initech" and result.detection.found_on == ""
    assert result.name_warning is not None and "globex.com" in result.name_warning
    # Only on a followed page: still found, and says where.
    router = site(home=html(link("/careers")), careers=html(board("umbrella")))
    found = run(ctx, router)
    assert (found.slug, found.found_on) == ("umbrella", "https://globex.com/careers")


def test_an_empty_workday_board_is_the_companys_own(ctx: AppContext) -> None:
    """P-165: its slug is "globex/External" and an empty one names nobody: no warning, no more pages."""
    router = site(home=html(link("https://globex.wd5.myworkdayjobs.com/External"), link("/careers")))
    router.add(
        "https://globex.wd5.myworkdayjobs.com/wday/cxs/globex/External/jobs",
        status_response(200, body={"total": 0, "jobPostings": []}),
        method="POST",
    )
    result = check(ctx, router)
    assert result.ok and result.detection.slug == "globex/External" and result.name_warning is None
    assert paths(router)[0] == "/" and "/careers" not in paths(router)


def test_one_jobs_page_can_name_the_board(ctx: AppContext) -> None:
    """The list of jobs shows no board, but a job's own page does (Island, Profound, the NYT)."""
    jobs = "".join(link(f"/careers/{name}", name) for name in ("editor", "writer", "designer"))
    router = site(
        home=html(link("/careers")),
        careers=html(jobs),
        careers_writer=html(link("https://boards.greenhouse.io/globex/jobs/1", "Apply")),
    )
    found = run(ctx, router)
    assert (found.ats_type, found.slug) == ("greenhouse", "globex")
    assert found.found_on == "https://globex.com/careers/writer"
    assert paths(router) == ["/", "/careers", "/careers/writer"]


def test_job_data_on_the_jobs_own_pages(ctx: AppContext) -> None:
    """The page that lists the jobs is watched, not the one job that was opened."""
    jobs = "".join(link(f"/careers/{name}", name) for name in ("editor", "writer", "designer"))
    router = site(home=html(link("/careers")), careers=html(jobs), careers_writer=html(posting("Writer")))
    result = check(ctx, router)
    found = result.detection
    assert (found.ats_type, found.slug, found.board_url) == ("jsonld", f"{SITE}/careers", f"{SITE}/careers")
    assert found.meta == {"careers_url": f"{SITE}/careers"} and found.sample_job_count == 3
    assert (result.job_count, result.company_name) == (3, "Globex Corp")
    assert result.message == "Found Globex Corp on its own careers page with 3 open job(s)."
    assert paths(router) == ["/", "/careers", "/careers/writer", "/careers"]  # P-077: no job page again


def test_a_job_page_only_counts_for_boards_the_app_can_read(ctx: AppContext) -> None:
    """A "job" link can lead anywhere (Oscar Health's led to a page about AI): "not supported" there
    isn't an answer, and the board finder can still be offered."""

    def one_job(page: str) -> Router:
        careers = html(link("/careers/ai", "AI guidelines"))
        return site(home=html(link("/careers")), careers=careers, careers_ai=html(page))

    found = run(ctx, one_job(link("https://globex.eightfold.ai/careers", "Apply")))
    assert (found.ats_type, found.reason) == ("unknown", "no_board")
    # On a careers page it is one.
    router = site(
        home=html(link("/careers")),
        careers=html(link("https://globex.eightfold.ai/careers"), link("/careers/jobs", "Open roles")),
    )
    assert run(ctx, router).ats_type == "unsupported:eightfold"
    assert paths(router) == ["/", "/careers"]
    # But a board that was found already isn't given up for it.
    router = site(
        home=html(board("umbrella"), link("/careers")),
        careers=html(link("https://globex.eightfold.ai/careers")),
    )
    assert run(ctx, router).slug == "umbrella"
    # Another company's board on a job's page is a last choice too.
    assert run(ctx, one_job(board("umbrella"))).slug == "umbrella"
    router = site(
        home=html(board("initech"), link("/careers")),
        careers=html(link("/careers/ai", "AI guidelines")),
        careers_ai=html(board("umbrella")),
    )
    assert run(ctx, router).slug == "initech"


def test_a_site_without_a_careers_link(ctx: AppContext) -> None:
    router = site(home=html(link("/pricing", "Pricing")))
    found = run(ctx, router)
    assert (found.ats_type, found.reason) == ("unknown", "no_board")
    assert "Try pasting the address of its careers page" in found.message
    assert paths(router) == ["/"]


def test_following_stops_after_a_while(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow site can't hold the check: what was found so far is the answer."""
    monkeypatch.setattr(detect_module, "FOLLOW_SECONDS", 0.05)

    def resolver(host: str, port: int) -> list[str]:
        if host == "careers.globex.com":
            time.sleep(0.4)
        return public_resolver(host, port)

    router = site(home=html(board("initech"), link("https://careers.globex.com/")))
    assert run(ctx, router, resolver=resolver).slug == "initech"
    router = site(home=html(link("https://careers.globex.com/")))
    assert run(ctx, router, resolver=resolver).reason == "no_board"
    assert router.hosts() == {"globex.com"}


@pytest.mark.parametrize(
    ("body", "name"),
    [
        (posting(), "Globex Corp"),
        (posting("Editor", hiringOrganization=None), "Globex"),
        (posting() + posting("Writer", hiringOrganization="Initech"), "Globex"),
    ],
)
def test_the_name_of_a_company_read_from_its_own_page(ctx: AppContext, body: str, name: str) -> None:
    """P-164: it was "Https:". Now it's the employer the jobs name, or else the site's name."""
    router = Router().add("https://careers.globex.co.uk/", html(body))
    result = check(ctx, router, "https://careers.globex.co.uk/")
    assert result.ok and result.company_name == name


def test_a_long_careers_page_says_how_many_jobs_are_followed(ctx: AppContext) -> None:
    def careers(count: int) -> Router:
        links = "".join(link(f"/careers/{n}", f"Job {n}") for n in range(count))
        return Router().add(f"{SITE}/careers", html(posting(), links))

    over = check(ctx, careers(51), "globex.com/careers")
    assert over.job_count == 51 and "only the first 50 are followed" in over.message
    assert "only the first" not in check(ctx, careers(50), "globex.com/careers").message


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    router = site(home=html(link("/careers")), careers=html(board()))
    router.add(GH_API.format("globex"), fixture_response("greenhouse", "board_basic"))
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client
        assert app.state.refresh_manager.wait(timeout=30)


def test_the_page_says_where_the_board_was_found(ctx: AppContext, web: TestClient) -> None:
    page = web.get("/companies").text
    assert "Company website, careers page or job board address" in page and "A website is enough" in page
    checked = web.post("/companies/check", data={"url": "globex.com"}, headers=HTMX).text
    assert '<dt>Found on</dt><dd><a href="https://globex.com/careers"' in checked
    assert "with 4 open job(s)" in checked and 'name="url" value="globex.com"' in checked
    direct = web.post("/companies/check", data={"url": "globex.com/careers"}, headers=HTMX).text
    assert "with 4 open job(s)" in direct and "Found on" not in direct
    added = web.post("/companies/add", data={"url": "globex.com"}, headers=HTMX)
    assert added.status_code == 204 and "added=" in added.headers["HX-Redirect"]
    with ctx.session_factory() as session:
        company = session.scalars(select(Company)).one()
        assert (company.ats_type, company.ats_slug, company.watched) == ("greenhouse", "globex", True)


def test_the_notice_for_a_companys_own_page_says_what_is_fetched(ctx: AppContext) -> None:
    """At most 50 of its jobs, a second apart: not "its 60 jobs" and not "in a few seconds"."""
    links = "".join(link(f"/careers/{n}", f"Job {n}") for n in range(60))
    router = Router().add(f"{SITE}/careers", html(posting(), links))
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as client:
        added = client.post("/companies/add", data={"url": "globex.com/careers"}, headers=HTMX)
        page = client.get(added.headers["HX-Redirect"]).text
        assert (
            "Getting its 50 jobs now; this list updates when that's done, about a second for each job."
            in page
        )
        assert "60 from the board" not in page
        assert app.state.refresh_manager.wait(timeout=30)


def test_a_list_of_websites(ctx: AppContext) -> None:
    """It works in bulk add too (and so in the add-company command)."""
    router = site(home=html(link("/careers")), careers=html(board()))
    router.add(GH_API.format("globex"), fixture_response("greenhouse", "board_basic"))

    async def go() -> Any:
        async with make_http(router, ctx.clock) as http:
            return await add_one(ctx, "globex.com", http, resolver=public_resolver)

    item = asyncio.run(go())
    assert (item.status, item.source, item.jobs) == ("added", "Greenhouse", 4)
