"""Hacker News "Who is hiring?" tests (fixtures in the live API's shapes, with fictional posts).

docs/ACCEPTANCE.md §3.2: AT-SRC-01 to 04 and 07 for `hackernews`; which posts are kept is D-108.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.api.hackernews import (
    UNKNOWN_COMPANY,
    HackerNewsConnector,
    clean_role,
    company_of,
    find_role,
    header_line,
    header_parts,
    header_places,
    latest_thread,
    links,
    other_parts,
    places_of,
    profile_terms,
    role_link,
    work_mode,
)
from employmentmaxxing.connectors.base import FetchContext, FetchTarget, NormalizedPosting
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.domain import PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.ingest.budget import Budget
from employmentmaxxing.ingest.orchestrator import cooldown_until
from employmentmaxxing.jobs import JobDetail
from employmentmaxxing.normalize.titles import normalize_title
from employmentmaxxing.profiles import load_profiles, parse_profile
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import record_full_refresh
from employmentmaxxing.web.app import create_app
from emx_testing import (
    FakeTime,
    Router,
    fixture_body,
    fixture_response,
    make_http,
    run_refresh,
    status_response,
)

SEARCH = "https://hn.algolia.com/api/v1/search_by_date"
THREAD = "https://hn.algolia.com/api/v1/items/90000101"
LATER = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)  # after every post in the fixture
ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
TERMS = ("security engineer", "detection engineer", "cloud security", "security analyst")
PROFILE = """
profiles:
  - id: security
    name: Security
    title_any: [security engineer, detection engineer, cloud security, security analyst]
    locations: ["Remote (US)"]
    remote_scope: any
"""


def ok_router() -> Router:
    return (
        Router()
        .add(SEARCH, fixture_response("hackernews", "search_basic"))
        .add(THREAD, fixture_response("hackernews", "thread_basic"))
    )


def fetch_all(router: Router, terms: tuple[str, ...] = TERMS) -> list[NormalizedPosting]:
    """Run the connector's fetch against the router and normalize what it yields."""
    connector = HackerNewsConnector()
    clock = FrozenClock(LATER)

    async def go() -> list[NormalizedPosting]:
        http = make_http(router, clock, FakeTime())
        budget = Budget(connector.id)
        try:
            ctx = FetchContext(
                http=http.for_source(connector.id, connector.policy, budget),
                budget=budget,
                clock=clock,
                logger=logging.getLogger("test"),
                window_start=LATER - timedelta(days=30),
            )
            target = FetchTarget.for_query("latest thread", meta={"terms": terms})
            return [connector.normalize(raw, LATER) async for raw in connector.fetch(target, ctx)]
        finally:
            await http.aclose()

    return asyncio.run(go())


@pytest.fixture
def setup(ctx: AppContext, frozen_clock: FrozenClock) -> AppContext:
    frozen_clock.set(LATER)
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    ctx.settings = replace(ctx.settings, auto_watch_discovered=False)
    return ctx


# ---------------------------------------------------------------- parsing


def test_AT_SRC_01_parse_hackernews() -> None:
    """AT-SRC-01: the newest thread, the posts naming a profile's role, the header's parts, the dates."""
    router = ok_router()
    found = fetch_all(router)
    assert [p.source_job_id for p in found] == ["90000201", "90000202", "90000205", "90000206"]
    acme = found[0]
    assert (acme.title, acme.company_name) == ("Senior Security Engineer", "Acme")
    assert acme.url == "https://news.ycombinator.com/item?id=90000201"
    assert acme.direct_url == acme.apply_url == "https://job-boards.greenhouse.io/acme/jobs/4000000101"
    assert acme.locations_raw == ("New York, NY",) and acme.remote_hint is RemoteType.ONSITE
    assert acme.employment_type_raw == "Full-time"
    assert (acme.salary_min, acme.salary_max, acme.salary_currency) == (160000.0, 190000.0, "USD")
    assert acme.salary_origin is SalaryOrigin.PARSED
    assert acme.posted_claim_at == datetime(2026, 12, 1, 16, 5, 12, tzinfo=UTC)
    assert acme.posted_confidence is PostedConfidence.APPROX  # companies repost every month
    assert acme.posted_claim_text == "2026-12-01T16:05:12.000Z"
    assert acme.description_html.startswith("Acme | Senior Security Engineer")
    assert "children" not in acme.raw  # replies aren't stored
    assert HackerNewsConnector.policy.provides_full_description is True  # the whole post
    assert router.count(SEARCH) == 1 and router.count(THREAD) == 1


def test_hackernews_roles_from_body_lines() -> None:
    """A role on its own line, with its own (shortened) link; double-dash headers; no company."""
    _acme, globex, umbrella, hooli = fetch_all(ok_router())
    assert (globex.title, globex.company_name) == ("Detection Engineer", "Globex")
    assert globex.direct_url == "https://jobs.lever.co/globex/0b6a2c1e-0000-4000-8000-000000000202"
    assert globex.locations_raw == ("REMOTE (US)",) and globex.remote_hint is RemoteType.REMOTE
    assert globex.salary_min is None and globex.salary_origin is None
    assert (umbrella.title, umbrella.company_name) == ("Cloud Security Engineer (AWS)", "Umbrella Corp")
    assert umbrella.locations_raw == ("Austin, TX", "REMOTE or ONSITE") and umbrella.remote_hint is None
    assert umbrella.direct_url == "https://umbrella.example/careers"  # a careers page, not a board
    assert (hooli.title, hooli.company_name) == ("Security Analyst (part-time to start)", UNKNOWN_COMPANY)
    assert hooli.direct_url is None and hooli.apply_url == hooli.url
    assert hooli.locations_raw == () and hooli.employment_type_raw is None


def test_hackernews_keeps_only_posts_naming_a_role() -> None:
    """D-108: no role from the terms -> skipped (Initech, and Vandelay's mention in a sentence)."""
    assert fetch_all(ok_router(), terms=("frontend engineer",))[0].company_name == "Initech"
    assert [p.company_name for p in fetch_all(ok_router(), terms=("sales manager",))] == [
        "Vandelay Industries"
    ]
    assert fetch_all(ok_router(), terms=("ceramicist",)) == []


def test_hackernews_picks_the_newest_hiring_thread() -> None:
    """Not "Who wants to be hired?" or the freelancer thread, and not last month's."""
    body = fixture_body("hackernews", "search_basic")
    assert latest_thread(body) == "90000101"
    older_first = {"hits": list(reversed(body["hits"]))}
    assert latest_thread(older_first) == "90000101"
    assert latest_thread({"hits": [body["hits"][1], body["hits"][2]]}) is None
    assert latest_thread({"hits": "junk"}) is None and latest_thread([]) is None


def test_hackernews_no_thread_fails_the_run(setup: AppContext) -> None:
    """A search with no "Who is hiring?" story is a SourceError: the run fails, nothing is stored."""
    empty = httpx.Response(200, json={"hits": []})
    router = Router().add(SEARCH, lambda request: empty)
    (run,) = run_refresh(setup, router, sources=["hackernews"]).runs
    assert run.status == "failed" and "Who is hiring" in (run.error or "")
    broken = Router().add(SEARCH, fixture_response("hackernews", "search_basic"))
    broken.add(THREAD, lambda request: httpx.Response(200, json={"id": 1}))
    setup.clock.advance(timedelta(days=1))  # type: ignore[attr-defined]
    (run,) = run_refresh(setup, broken, sources=["hackernews"]).runs
    assert run.status == "failed" and "no list of posts" in (run.error or "")


@pytest.mark.parametrize(
    ("line", "parts"),
    [
        ("Acme | Engineer | NYC", ["Acme", "Engineer", "NYC"]),
        ("Acme|Engineer||  NYC |", ["Acme", "Engineer", "NYC"]),
        ("Acme -- Engineer -- NYC", ["Acme", "Engineer", "NYC"]),
        ("Acme \u2022 Engineer \u2022 Remote", ["Acme", "Engineer", "Remote"]),
        ("Acme - Engineer - Remote", ["Acme", "Engineer", "Remote"]),
        ("*Acme is hiring engineers*", ["Acme is hiring engineers"]),
        ("", []),
    ],
)
def test_hackernews_header_parts(line: str, parts: list[str]) -> None:
    assert header_parts(line) == parts


@pytest.mark.parametrize(
    ("parts", "company"),
    [
        (["Acme (YC S22)", "Engineer"], "Acme"),
        (["Acme [Series A]", "Engineer"], "Acme"),
        (["Acme (https://acme.example)", "Engineer"], "Acme"),
        (["Acme is hiring: engineers", "Remote"], "Acme"),
        (["Backed by top investors, we are building the future of logistics", "Remote"], UNKNOWN_COMPANY),
        (["Remote (US)", "Engineer"], UNKNOWN_COMPANY),
        (["Global Payments", "Engineer"], "Global Payments"),  # P-143: not a place
        (["Virtual Health", "Remote"], "Virtual Health"),
        (["Acme"], UNKNOWN_COMPANY),
        ([], UNKNOWN_COMPANY),
    ],
)
def test_hackernews_company(parts: list[str], company: str) -> None:
    assert company_of(parts) == company


@pytest.mark.parametrize(
    ("header", "role", "mode", "places"),
    [
        ("Acme | Engineer | Boston, MA | ONSITE", "Engineer", RemoteType.ONSITE, ["Boston, MA"]),
        ("Acme | Engineer | REMOTE", "Engineer", RemoteType.REMOTE, ["REMOTE"]),
        ("Acme | Engineer | NYC - hybrid", "Engineer", RemoteType.HYBRID, ["NYC - hybrid"]),
        ("Acme | Engineer | Boston, MA | REMOTE or ONSITE", "", None, ["Boston, MA", "REMOTE or ONSITE"]),
        ("Acme | Engineer | $150k | Full-time", "Engineer", None, []),
        # A role that sounds like a work mode is neither a place nor remote work.
        (
            "Acme | Distributed Systems Engineer | Boston, MA",
            "Distributed Systems Engineer",
            None,
            ["Boston, MA"],
        ),
        (
            "Acme | Security Engineer, Virtual Reality | ONSITE",
            "Security Engineer",
            RemoteType.ONSITE,
            ["ONSITE"],
        ),
        (
            "Acme | Security Engineer | Virtual Reality lab | ONSITE",
            "",
            RemoteType.ONSITE,
            ["Virtual Reality lab"],
        ),
    ],
)
def test_hackernews_work_mode_and_places(
    header: str, role: str, mode: RemoteType | None, places: list[str]
) -> None:
    parts = header_parts(header)
    found_mode = work_mode(other_parts(parts, role))
    assert found_mode is mode
    assert places_of(header_places(parts, role), found_mode) == places


@pytest.mark.parametrize(
    ("text", "role"),
    [
        ("Acme | Security Engineer, Backend Engineer | Remote", "Security Engineer"),
        ("Acme | Backend Engineer & Senior Security Engineer | Remote", "Senior Security Engineer"),
        ("Acme | Detection and Response Engineer | Remote", "Detection and Response Engineer"),
        ("Acme | Many roles<p>++ Security Engineer [FedRAMP", "Security Engineer"),
        ("Acme | Many roles<p>Security Engineer - own our cloud accounts", "Security Engineer"),
        ("Acme | Many roles<p>Role: Security Engineer", "Security Engineer"),
        ("Acme | Many roles<p>Experience with security engineer tooling", None),
        ("Acme | Many roles<p>We need a security engineer.", None),
        ("We&#x27;re hiring a security engineer in Boston", None),
        ("Security Engineer at a small startup", "Security Engineer at a small startup"),
        ("Acme | Many roles\nSecurity Engineer\nmore text", "Security Engineer"),
    ],
)
def test_hackernews_find_role(text: str, role: str | None) -> None:
    terms = (normalize_title("security engineer"), normalize_title("detection and response"))
    found = find_role(text, terms)
    assert (found[0] if found else None) == role


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("Security Engineer (remote", "Security Engineer"),
        ("Security Engineer [FedRAMP", "Security Engineer"),
        ("Security Engineer (remote) -", "Security Engineer (remote)"),
        ("  * Security Engineer:", "Security Engineer"),
    ],
)
def test_hackernews_clean_role(text: str, cleaned: str) -> None:
    assert clean_role(text) == cleaned


def test_hackernews_links_and_role_link() -> None:
    """Links unescaped, emails and HN left out; a role line's shortened link text finds its link."""
    text = (
        '<a href="https:&#x2F;&#x2F;acme.example&#x2F;jobs&#x2F;1">x</a> '
        '<a href="mailto:jobs@acme.example.com">mail</a> '
        '<a href="https:&#x2F;&#x2F;news.ycombinator.com&#x2F;item?id=1">hn</a> '
        '<a href="https:&#x2F;&#x2F;acme.example&#x2F;jobs&#x2F;1">again</a>'
    )
    assert links(text) == ["https://acme.example/jobs/1"]
    assert role_link("Engineer: https://acme.example/jo...", ["https://acme.example/jobs/1"]) == (
        "https://acme.example/jobs/1"
    )
    assert role_link("Engineer: https://other.example/x", ["https://acme.example/jobs/1"]) is None
    assert role_link("Engineer", ["https://acme.example/jobs/1"]) is None
    assert role_link("Engineer: https://...", ["https://acme.example/jobs/1"]) is None  # no host shown


# ---------------------------------------------------------------- when it runs


def test_hackernews_runs_unless_every_profile_turns_it_off() -> None:
    """On by default; `hackernews: false` leaves a profile's titles out; no titles at all, no target."""

    def profile(titles: list[str], **sources: Any) -> Any:
        return parse_profile({"id": "p", "name": "P", "title_any": titles, "sources": sources})

    connector = HackerNewsConnector()
    (target,) = connector.query_targets(
        [profile(["Security Engineer"]), profile(["writer"], hackernews=False)]
    )
    assert target.key == "latest thread" and target.meta["terms"] == ("security engineer",)
    assert connector.query_targets([profile(["writer"], hackernews=False)]) == []
    assert connector.query_targets([profile([])]) == []
    assert profile_terms([profile(["Sr. Copywriter", "copywriter"], hackernews=None)]) == [
        "senior copywriter",
        "copywriter",
    ]


# ---------------------------------------------------------------- the shared contract


def test_AT_SRC_02_idempotent_hackernews(setup: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-02: the kept posts are stored once; a day later the same thread changes nothing."""
    (run,) = run_refresh(setup, ok_router(), sources=["hackernews"]).runs
    assert (run.status, run.fetched, run.new) == ("ok", 4, 4)
    with setup.session_factory() as session:
        hashes = {p.source_job_id: p.content_hash for p in session.scalars(select(Posting))}
        updated = {j.id: j.updated_at for j in session.scalars(select(Job))}
    frozen_clock.advance(timedelta(hours=12))
    (early,) = run_refresh(setup, ok_router(), sources=["hackernews"]).runs
    assert early.status == "skipped"  # the minimum interval is a day
    frozen_clock.advance(timedelta(hours=12))
    (again,) = run_refresh(setup, ok_router(), sources=["hackernews"]).runs
    assert (again.status, again.new, again.updated) == ("ok", 0, 0)
    with setup.session_factory() as session:
        assert {p.source_job_id: p.content_hash for p in session.scalars(select(Posting))} == hashes
        assert {j.id: j.updated_at for j in session.scalars(select(Job))} == updated


@pytest.mark.parametrize("url", [SEARCH, THREAD])
def test_AT_SRC_03_retries_then_fails_hackernews(setup: AppContext, url: str) -> None:
    """AT-SRC-03: HTTP 500 on either request is retried 3 times with backoff, then the run fails."""
    router = ok_router()
    router.routes[f"GET {url}"] = [status_response(500)]
    fake = FakeTime()
    (run,) = run_refresh(setup, router, fake, sources=["hackernews"]).runs
    assert run.status == "failed" and router.count(url) == 4
    # The thread request first waits out the 1 s spacing after the search; then the backoffs.
    assert [s for s in fake.sleeps if s >= 1][-3:] == [1.0, 2.0, 4.0]


def test_AT_SRC_04_rate_limited_hackernews(setup: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SRC-04: Retry-After 30 is waited; Retry-After 3600 -> rate_limited, cooldown, skipped next time."""
    fake = FakeTime()
    router = ok_router()
    router.routes[f"GET {THREAD}"].insert(0, status_response(429, {"Retry-After": "30"}))
    (run,) = run_refresh(setup, router, fake, sources=["hackernews"]).runs
    assert run.status == "ok" and 30.0 in fake.sleeps and run.new == 4
    frozen_clock.advance(timedelta(days=2))
    limited = Router().add(SEARCH, status_response(429, {"Retry-After": "3600"}))
    (run,) = run_refresh(setup, limited, sources=["hackernews"]).runs
    assert run.status == "rate_limited"
    with setup.session_factory() as session:
        assert cooldown_until(session, "hackernews") == frozen_clock.now() + timedelta(hours=1)
    (skipped,) = run_refresh(setup, Router(), sources=["hackernews"]).runs
    assert skipped.status == "skipped"


def test_AT_SRC_07_sanitize_hackernews(setup: AppContext) -> None:
    """AT-SRC-07: a post's HTML is sanitized before it's stored (no script/on*/javascript:)."""
    thread = fixture_body("hackernews", "thread_basic")
    risky = dict(thread["children"][0])
    risky["text"] += (
        '<p><script>alert(1)</script><img src=x onerror="alert(2)">'
        '<a href="javascript:alert(3)" onclick="x()">apply</a><iframe src="https://example.com"></iframe>'
    )
    body = json.dumps({**thread, "children": [risky]}).encode()
    router = Router().add(SEARCH, fixture_response("hackernews", "search_basic"))
    router.add(THREAD, lambda request: httpx.Response(200, content=body, request=request))
    (run,) = run_refresh(setup, router, sources=["hackernews"]).runs
    assert run.status == "ok" and run.new == 1
    with setup.session_factory() as session:
        job = session.scalars(select(Job)).one()
    html = job.description_html.lower()
    assert "senior security engineer" in html and "detection" in html
    for bad in ("<script", "onerror", "onclick", "javascript:", "<iframe"):
        assert bad not in html


def test_hackernews_refresh_stores_jobs_and_discovers_only_kept_posts(setup: AppContext) -> None:
    """The kept posts' board links are recorded (FR-303); a skipped post's board (Initech) is not."""
    (run,) = run_refresh(setup, ok_router(), sources=["hackernews"]).runs
    assert run.status == "ok"
    with setup.session_factory() as session:
        found = {(c.ats_type, c.ats_slug) for c in session.scalars(select(Company)) if c.discovered_via}
        jobs = {j.title: j for j in session.scalars(select(Job))}
    assert ("greenhouse", "acme") in found and ("lever", "globex") in found
    assert ("ashby", "initech") not in found
    assert set(jobs) == {
        "Senior Security Engineer",
        "Detection Engineer",
        "Cloud Security Engineer (AWS)",
        "Security Analyst (part-time to start)",
    }
    assert jobs["Senior Security Engineer"].posted_confidence == "approx"


# ---------------------------------------------------------------- the profile editor


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def test_hackernews_box_in_the_profile_editor(ctx: AppContext, web: TestClient) -> None:
    """Ticked for a profile without the key; unticking stores `hackernews: false`."""
    ctx.paths.role_profiles_path.write_text(
        "profiles:\n  - id: sec\n    name: Sec\n    title_any: [security engineer]\n", encoding="utf-8"
    )
    assert 'name="sources.hackernews" value="on" checked' in web.get("/profiles/sec").text
    form = {"name": "Sec", "enabled": "on", "title_any": "security engineer", "remote": "any"}
    form |= {"remote_scope": "any", "sources.shown": "1"}
    assert web.post("/profiles/sec", data=form, headers=HTMX).status_code == 204
    stored = load_profiles(ctx.paths).get("sec")
    assert stored is not None and stored.sources["hackernews"] is False
    assert 'name="sources.hackernews" value="on">' in web.get("/profiles/sec").text
    assert HackerNewsConnector().query_targets([stored]) == []


# ---------------------------------------------------------------- found while checking it live


def _card(page: str, source: str) -> str:
    start = page.index(f'id="source-{source}"')
    return page[start : page.index("</article>", start)]


def test_P055_next_run_waits_for_the_sources_own_interval(
    setup: AppContext, frozen_clock: FrozenClock, web: TestClient
) -> None:
    """A source that ran less than its minimum gap before the next refresh says when it can run again."""
    web.app.state.scheduler_enabled = True  # type: ignore[attr-defined]
    with setup.session_factory() as session, session.begin():
        record_full_refresh(session, frozen_clock.now())  # the next refresh is 6 hours away
    assert "With the next refresh" in _card(web.get("/sources").text, "hackernews")  # never run
    (run,) = run_refresh(setup, ok_router(), sources=["hackernews"]).runs
    assert run.status == "ok"
    card = html.unescape(_card(web.get("/sources").text, "hackernews"))
    assert "With the first refresh <time" in card and ">in 1 day</time> or later" in card
    assert "(Hacker News asks for 24 hours between runs)" in card
    assert "With the next refresh" in _card(web.get("/sources").text, "himalayas")  # no gap to wait
    frozen_clock.advance(timedelta(hours=20))  # the gap now ends before the next refresh would
    with setup.session_factory() as session, session.begin():
        record_full_refresh(session, frozen_clock.now())
    assert "With the next refresh" in _card(web.get("/sources").text, "hackernews")


def test_P056_apply_button_names_any_job_board_it_opens() -> None:
    """A link out to another job board (an HN post's Indeed link) names that board; an employer's own
    board system and an unknown site are the company site; HN's own page is "Hacker News"."""
    post = "https://news.ycombinator.com/item?id=1"
    indeed = "https://sg.indeed.com/job/growth-marketing-manager-1"
    assert _via(Posting(source="hackernews", url=post, apply_url=indeed)) == "Indeed"
    assert _via(Posting(source="hackernews", url=post, apply_url=post)) == "Hacker News"
    lever = "https://jobs.lever.co/globex/1"
    assert _via(Posting(source="hackernews", url=post, apply_url=lever)) is None
    assert _via(Posting(source="hackernews", url=post, apply_url="https://acme.example/careers")) is None
    himalayas = "https://himalayas.app/companies/acme/jobs/1"
    assert _via(Posting(source="superpath", url=himalayas, apply_url=himalayas)) == "Himalayas"


def _via(*postings: Posting) -> str | None:
    return JobDetail(Job(), None, list(postings), [], "new", None, 0).apply_via


@pytest.mark.parametrize("filler", [" " * 100_000, "<" * 100_000, "Acme | " * 20_000, "(" * 100_000])
def test_P169_a_huge_post_is_quick_to_read(filler: str) -> None:
    started = time.perf_counter()
    line = header_line(f"Acme {filler} | Writer | Remote")
    parts = header_parts(line)
    header_places(parts, parts[0] if parts else "")
    assert len(line) <= 500 and time.perf_counter() - started < 5
