"""Workday often lets only web browsers in (P-177, D-121). The app stops at the first refusal, keeps what
it was given, asks again a day later, and says so on its pages and in the terminal."""

from __future__ import annotations

import asyncio
import html
import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing.cli import app as cli_app
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.companies import add_company, check_company
from employmentmaxxing.db.models import Company, Posting, SourceRun
from employmentmaxxing.ingest.cooldown import Rest, resting, start_rest
from employmentmaxxing.ingest.refresh_manager import RefreshManager
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.sources_status import overall_status
from employmentmaxxing.web.app import create_app
from emx_testing import (
    GH,
    FakeTime,
    Router,
    fixture_body,
    fixture_response,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
REFUSED = fixture_response("workday", "rate_limited_429")
EMPTY = status_response(200, body={"total": 0, "jobPostings": []})
DAY = timedelta(hours=24)


def api(tenant: str) -> str:
    return f"https://{tenant}.wd5.myworkdayjobs.com/wday/cxs/{tenant}/Careers"


def page(tenant: str) -> str:
    return f"https://{tenant}.wd5.myworkdayjobs.com/Careers"


def watch_workday(ctx: AppContext, *tenants: str) -> None:
    for tenant in tenants:
        meta = {"tenant": tenant, "wd_host": "wd5", "site": "Careers"}
        watch(ctx, "workday", f"{tenant}/Careers", tenant.title(), meta=meta)


def boards(**answers: Any) -> Router:
    router = Router()
    for tenant, answer in answers.items():
        router.add(f"{api(tenant)}/jobs", answer, method="POST")
    return router


def asked(router: Router) -> list[str]:
    """The tenants in the order they were asked."""
    return [str(request.url.host).split(".")[0] for request in router.requests]


def outcomes(report: Any) -> dict[str, str]:
    return {run.target.split("/")[0]: run.status for run in report.runs}


def rest_of(ctx: AppContext, source: str = "workday") -> Rest | None:
    with ctx.session_factory() as session:
        return resting(session, source, ctx.clock.now())


@pytest.fixture(autouse=True)
def no_search_terms(ctx: AppContext) -> None:
    """One search per board instead of one per role profile."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")


# ------------------------------------------------------------------------------- the refresh


def test_P177_the_first_refusal_stops_the_boards_still_waiting(ctx: AppContext) -> None:
    """One request in all: the other companies' boards sit behind the same check."""
    watch_workday(ctx, "acme", "globex", "initech")
    watch(ctx, "greenhouse", "acme", "Acme GH")
    router = boards(acme=REFUSED, globex=EMPTY, initech=EMPTY)
    router.add(GH, fixture_response("greenhouse", "board_basic"))
    report = run_refresh(ctx, router)
    assert [t for t in asked(router) if t != "boards-api"] == ["acme"]
    by_source = {(run.source, run.target): run for run in report.runs}
    assert by_source["workday", "acme/Careers"].status == "refused"
    assert by_source["workday", "globex/Careers"].status == "skipped"
    assert "turned the app away earlier in this refresh" in (
        by_source["workday", "globex/Careers"].error or ""
    )
    assert by_source["greenhouse", "acme"].status == "ok"  # the other sources carry on
    assert rest_of(ctx) == Rest(ctx.clock.now() + DAY, refused=True)


def test_P177_boards_are_read_one_after_another(ctx: AppContext) -> None:
    """Side by side, every one of them would already have been refused by the time the first was."""
    watch_workday(ctx, "acme", "globex", "initech")
    listing = fixture_response("workday", "paged_p1")
    router = Router()
    for tenant in ("acme", "globex", "initech"):
        router.add(f"{api(tenant)}/jobs", listing, fixture_response("workday", "paged_p2"), method="POST")
        for case in ("paged_p1", "paged_p2"):
            for item in fixture_body("workday", case)["jobPostings"]:
                router.add(f"{api(tenant)}{item['externalPath']}", fixture_response("workday", "job_detail"))
    report = run_refresh(ctx, router)
    assert set(outcomes(report).values()) == {"ok"}
    assert list(dict.fromkeys(asked(router))) == ["acme", "globex", "initech"]
    assert asked(router) == sorted(asked(router))  # one whole company, then the next


def test_P177_what_was_read_before_the_refusal_is_kept_and_nothing_closes(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    watch_workday(ctx, "acme")
    router = Router().add(
        f"{api('acme')}/jobs",
        fixture_response("workday", "paged_p1"),
        fixture_response("workday", "paged_p2"),
        method="POST",
    )
    for case in ("paged_p1", "paged_p2"):
        for item in fixture_body("workday", case)["jobPostings"]:
            router.add(f"{api('acme')}{item['externalPath']}", fixture_response("workday", "job_detail"))
    assert outcomes(run_refresh(ctx, router)) == {"acme": "ok"}
    frozen_clock.advance(timedelta(hours=6))
    cut = Router().add(f"{api('acme')}/jobs", fixture_response("workday", "paged_p1"), REFUSED, method="POST")
    for item in fixture_body("workday", "paged_p1")["jobPostings"]:
        cut.add(f"{api('acme')}{item['externalPath']}", fixture_response("workday", "job_detail"))
    (run,) = run_refresh(ctx, cut).runs
    assert (run.status, run.fetched, run.closed) == ("refused", 3, 0)
    with ctx.session_factory() as session:
        postings = {p.source_job_id: p for p in session.scalars(select(Posting))}
        company = session.scalars(select(Company)).one()
    assert len(postings) == 5 and {(p.closed_at, p.missing_count) for p in postings.values()} == {(None, 0)}
    seen_now = [p for p in postings.values() if p.last_seen_at == ctx.clock.now()]
    assert len(seen_now) == 3
    assert company.last_check_status == "refused"


def test_P177_a_refusal_in_a_jobs_own_page_counts_too(ctx: AppContext) -> None:
    watch_workday(ctx, "acme", "globex")
    first = fixture_body("workday", "paged_p1")["jobPostings"][0]
    router = boards(acme=fixture_response("workday", "paged_p1"), globex=EMPTY)
    router.add(f"{api('acme')}{first['externalPath']}", REFUSED)
    assert outcomes(run_refresh(ctx, router)) == {"acme": "refused", "globex": "skipped"}
    assert asked(router) == ["acme", "acme"]


def test_P177_a_day_of_rest_then_the_company_waiting_longest_goes_first(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """With one try a day, the first company in the list would otherwise get every one of them."""
    watch_workday(ctx, "acme", "globex", "initech")
    refusing = boards(acme=REFUSED, globex=REFUSED, initech=REFUSED)
    turns = []
    for _day in range(4):
        before = len(refusing.requests)
        run_refresh(ctx, refusing)
        frozen_clock.advance(timedelta(hours=23, minutes=59))
        (skipped,) = run_refresh(ctx, refusing).runs
        assert skipped.status == "skipped" and "turned the app away" in (skipped.error or "")
        turns += asked(refusing)[before:]
        frozen_clock.advance(timedelta(minutes=1))
    assert turns == ["acme", "globex", "initech", "acme"]


def test_P177_a_speed_limit_after_a_refusal_is_told_apart(ctx: AppContext) -> None:
    now = ctx.clock.now()
    with ctx.session_factory() as session, session.begin():
        start_rest(session, "workday", now + DAY, refused=True)
    assert rest_of(ctx) == Rest(now + DAY, refused=True)
    with ctx.session_factory() as session, session.begin():
        start_rest(session, "workday", now + timedelta(hours=1))
    assert rest_of(ctx) == Rest(now + timedelta(hours=1), refused=False)
    with ctx.session_factory() as session:
        assert resting(session, "workday", now + timedelta(hours=1)) is None


def test_P177_the_progress_counts_the_boards_that_werent_read(ctx: AppContext) -> None:
    """They were planned, so the status must not stay at "1 of 3 checks done"."""
    watch_workday(ctx, "acme", "globex", "initech")
    manager = RefreshManager(ctx, lambda: make_http(boards(acme=REFUSED), ctx.clock))
    assert manager.start(["workday"]) and manager.wait(30)
    progress = manager.snapshot().sources["workday"]
    assert (progress.planned, progress.done, progress.failed, progress.skipped) == (3, 3, 1, 2)


# ------------------------------------------------------------------------------- adding a company


def check(ctx: AppContext, router: Router, url: str, *, add: bool = False) -> Any:
    async def go() -> Any:
        async with make_http(router, ctx.clock) as http:
            return await (add_company if add else check_company)(ctx, url, http, resolver=public_resolver)

    return asyncio.run(go())


def companies(ctx: AppContext) -> dict[str, Company]:
    with ctx.session_factory() as session:
        return {company.name: company for company in session.scalars(select(Company))}


def test_P177_a_company_can_be_watched_while_workday_refuses(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """It used to say "Couldn't reach the job board" after four tries, and nothing was saved."""
    router = boards(acme=REFUSED, globex=EMPTY)
    checked = check(ctx, router, page("acme"))
    assert checked.ok and checked.refused and checked.job_count is None
    assert "Found Acme on Workday" in checked.message and "turning the app away" in checked.message
    assert companies(ctx) == {}  # checking saves nothing
    assert check(ctx, router, page("acme"), add=True).company_id is not None
    assert check(ctx, router, page("globex"), add=True).refused  # Workday isn't asked again that day
    assert asked(router) == ["acme"]
    saved = companies(ctx)
    assert set(saved) == {"Acme", "Globex"}
    assert saved["Acme"].watched and saved["Acme"].last_check_status == "refused"
    assert "confirmed_job_count" not in saved["Acme"].ats_meta
    frozen_clock.advance(DAY)
    later = check(ctx, router, page("globex"), add=True)
    assert later.ok and not later.refused and later.job_count == 0
    assert companies(ctx)["Globex"].last_check_status == "ok"


def test_P177_watching_a_company_again_keeps_the_count_it_had(ctx: AppContext) -> None:
    listing = fixture_response("workday", "paged_p1")
    assert check(ctx, boards(acme=listing), page("acme"), add=True).job_count == 5
    assert check(ctx, boards(acme=REFUSED), page("acme"), add=True).refused
    (company,) = companies(ctx).values()
    assert company.ats_meta["confirmed_job_count"] == 5 and company.last_check_status == "refused"


def test_P177_only_a_refusal_lets_a_board_in_unconfirmed(ctx: AppContext) -> None:
    """A board that doesn't exist, or a speed limit, still saves nothing."""
    missing = check(ctx, boards(acme=status_response(404)), page("acme"), add=True)
    assert not missing.ok and "no job board at that address" in missing.message
    busy = check(ctx, boards(acme=status_response(429, {"Retry-After": "7200"})), page("acme"), add=True)
    assert not busy.ok and "Couldn't reach the job board right now" in busy.message
    with ctx.session_factory() as session, session.begin():
        start_rest(session, "workday", ctx.clock.now() + DAY)  # a speed limit's rest: asked all the same
    router = boards(acme=EMPTY)
    assert check(ctx, router, page("acme"), add=True).job_count == 0 and asked(router) == ["acme"]


def test_P177_a_newly_watched_company_leaves_no_run_of_a_resting_source(ctx: AppContext) -> None:
    """Each company added elsewhere used to note down a skipped run for every source that was resting."""
    watch(ctx, "greenhouse", "acme", "Acme")
    with ctx.session_factory() as session, session.begin():
        start_rest(session, "workday", ctx.clock.now() + DAY, refused=True)
    router = Router().add(GH, fixture_response("greenhouse", "board_basic"))
    report = run_refresh(ctx, router, company_ids=[1])
    assert [(run.source, run.status) for run in report.runs] == [("greenhouse", "ok")]


def test_P177_the_terminal_says_where_the_jobs_are(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    router = boards(acme=REFUSED)
    monkeypatch.setattr("employmentmaxxing.ingest.http.HttpClient", lambda **_: make_http(router, ctx.clock))
    done = CliRunner().invoke(cli_app, ["add-company", page("acme"), "--data-dir", str(ctx.paths.data_dir)])
    assert done.exit_code == 0, done.output
    assert "turning the app away" in done.output and f"Its jobs are on {page('acme')}" in done.output


# ------------------------------------------------------------------------------- the pages


@pytest.fixture
def router() -> Router:
    both = boards(acme=REFUSED, globex=REFUSED)
    return both.add(GH, fixture_response("greenhouse", "board_basic"))


@pytest.fixture
def web(ctx: AppContext, router: Router) -> Iterator[TestClient]:
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


def text_of(markup: str) -> str:
    """What a reader sees, on one line."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def workday_card(client: TestClient) -> str:
    markup = client.get("/sources").text
    found = re.search(r'<article id="source-workday".*?</article>', markup, re.S)
    assert found is not None
    return found.group(0)


def status_of(card: str) -> str:
    """The card's name and status, without its details."""
    return text_of(card.split("</header>")[0])


def test_P177_the_sources_page_says_who_was_turned_away_and_where_the_jobs_are(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    watch_workday(ctx, "acme")
    run_refresh(ctx, boards(acme=REFUSED))
    card = workday_card(web)
    shown = text_of(card)
    assert "Turned the app away" in shown and "Rate limited" not in shown
    assert "it checks that a visitor is a web browser, and the app doesn't try to get round that" in shown
    assert 'href="/companies"' in card
    assert "Paused; it can run again in 1 day (it turned the app away)" in shown
    assert "slow down" not in shown and "Run now" not in shown  # it wouldn't run
    frozen_clock.advance(timedelta(hours=6))
    run_refresh(ctx, Router())  # resting: nothing is asked, and the card still tells what happened
    later = text_of(workday_card(web))
    assert "Turned the app away" in later and "Skipped" not in later and "until 20" not in later
    assert "acme/Careers (Turned the app away)" in later


def test_P177_the_card_says_so_when_only_adding_a_company_was_refused(
    ctx: AppContext, web: TestClient
) -> None:
    check(ctx, boards(acme=REFUSED), page("acme"), add=True)
    shown = text_of(workday_card(web))
    assert "Turned the app away" in shown and "Not run yet" not in shown and "Never" in shown


def test_P177_the_card_says_so_until_the_next_try(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    """The day of rest is over, but nothing has been read since."""
    watch_workday(ctx, "acme", "globex")
    run_refresh(ctx, boards(acme=REFUSED))
    frozen_clock.advance(DAY)
    assert rest_of(ctx) is None
    card = workday_card(web)
    assert status_of(card) == "Workday Turned the app away"
    assert "Paused" not in text_of(card) and "Run now" in text_of(card)
    run_refresh(ctx, boards(acme=EMPTY, globex=EMPTY))
    assert status_of(workday_card(web)) == "Workday Working"


def test_P177_a_source_that_only_asked_us_to_slow_down_keeps_its_words(
    ctx: AppContext, web: TestClient
) -> None:
    watch_workday(ctx, "acme")
    run_refresh(ctx, boards(acme=status_response(429)), FakeTime())
    shown = text_of(workday_card(web))
    assert "Rate limited" in shown and "(the site asked us to slow down)" in shown
    assert "Turned the app away" not in shown and "web browser" not in shown


def test_P177_the_header_counts_it_as_one_source_that_failed(ctx: AppContext) -> None:
    watch_workday(ctx, "acme")
    watch(ctx, "greenhouse", "acme", "Acme GH")
    router = boards(acme=REFUSED).add(GH, fixture_response("greenhouse", "board_basic"))
    run_refresh(ctx, router)
    with ctx.session_factory() as session:
        assert overall_status(session)[0] == "partial"
        assert {run.status for run in session.scalars(select(SourceRun))} == {"refused", "ok"}


def test_P177_adding_a_refused_company_on_the_page(web: TestClient, router: Router) -> None:
    checked = web.post("/companies/check", data={"url": page("acme")}, headers=HTMX)
    assert "Watch Acme" in checked.text and "Not known: open the job board above" in text_of(checked.text)
    assert f'href="{page("acme")}"' in checked.text and "None" not in text_of(checked.text)
    added = web.post("/companies/add", data={"url": page("acme")}, headers=HTMX)
    where = added.headers["HX-Redirect"]
    assert web.app.state.refresh_manager.snapshot().started_at is None  # type: ignore[attr-defined]
    companies_page = web.get(where).text
    notice = re.search(r'<p id="added-notice".*?</p>', companies_page, re.S)
    assert notice is not None
    said = text_of(notice.group(0))
    assert "Workday is turning the app away right now" in said and "Getting" not in said
    assert f'href="{page("acme")}"' in notice.group(0)
    row = text_of(companies_page.split('<tr id="company-1"')[1].split("</tr>")[0])
    assert "Turned away" in row and "lets only web browsers in" in row and "open board" in row
    assert "getting" not in row and "not fetched yet" not in row
    assert asked(router) == ["acme"]


def test_P177_a_list_of_links_with_refused_ones(web: TestClient, router: Router) -> None:
    links = f"{page('acme')}\n{page('globex')}\nhttps://boards.greenhouse.io/acme"
    web.post("/companies/bulk", data={"links": links}, headers=HTMX)
    assert web.app.state.bulk_manager.wait(30)  # type: ignore[attr-defined]
    assert web.app.state.refresh_manager.wait(30)  # type: ignore[attr-defined]
    shown = text_of(web.get("/companies/bulk/status", headers=HTMX).text)
    assert "Done: 3 now watched" in shown and "open jobs right now" not in shown
    assert shown.count("turning the app away right now") == 2 and "None" not in shown
    assert [t for t in asked(router) if t != "boards-api"] == ["acme"]


def test_P177_a_list_of_only_refused_links_promises_no_jobs(web: TestClient) -> None:
    web.post("/companies/bulk", data={"links": f"{page('acme')}\n{page('globex')}"}, headers=HTMX)
    assert web.app.state.bulk_manager.wait(30)  # type: ignore[attr-defined]
    shown = text_of(web.get("/companies/bulk/status", headers=HTMX).text)
    assert "Done: 2 now watched" in shown and "Getting their jobs" not in shown


def test_P177_when_it_rests_the_card_keeps_the_last_real_run(
    ctx: AppContext, web: TestClient, frozen_clock: FrozenClock
) -> None:
    """A skipped refresh used to replace it with "0 jobs read"."""
    watch_workday(ctx, "acme")
    listing = fixture_response("workday", "paged_p1")
    router = Router().add(f"{api('acme')}/jobs", listing, REFUSED, method="POST")
    for item in fixture_body("workday", "paged_p1")["jobPostings"]:
        router.add(f"{api('acme')}{item['externalPath']}", fixture_response("workday", "job_detail"))
    read_at: datetime = frozen_clock.now()
    run_refresh(ctx, router)
    frozen_clock.advance(timedelta(hours=3))
    run_refresh(ctx, Router())
    card = workday_card(web)
    assert "3 jobs read, 3 new" in text_of(card)
    assert f'datetime="{read_at.isoformat()}"' in card
