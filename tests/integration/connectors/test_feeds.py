"""We Work Remotely and ProBlogger RSS tests (recorded, anonymized feeds). docs/ACCEPTANCE.md §3.2."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.connectors.feeds.problogger import ProBloggerConnector, guess_company
from employmentmaxxing.connectors.feeds.rss import parse_feed
from employmentmaxxing.connectors.feeds.wwr import WeWorkRemotelyConnector, feed_url, split_title
from employmentmaxxing.domain import PostedConfidence, RemoteType
from employmentmaxxing.errors import SourceError
from employmentmaxxing.normalize.posting import derive_fields
from employmentmaxxing.profiles import parse_profile
from employmentmaxxing.runtime import AppContext
from emx_testing import Router, fixture_body, fixture_response, make_http, run_refresh, status_response

LATER = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
WWR = "https://weworkremotely.com/categories/remote-sales-and-marketing-jobs.rss"
PROBLOGGER = "https://problogger.com/jobs/wpjobboard/xml/rss/"
PROFILE = """
profiles:
  - id: writing
    name: Writing
    title_any: [copywriter]
    sources:
      wwr_categories: [sales-and-marketing]
      problogger: true
"""


def wwr_items(case: str = "feed_sales_marketing") -> list[dict[str, object]]:
    return parse_feed(str(fixture_body("wwr", case)).encode(), "wwr")


# ---------------------------------------------------------------- We Work Remotely


def test_AT_SRC_01_parse_wwr() -> None:
    """AT-SRC-01: 4 items; company from the title; region -> remote place; approx pubDate; expiry."""
    postings = [WeWorkRemotelyConnector().normalize(RawPosting(item), LATER) for item in wwr_items()]
    assert len(postings) == 4
    first = postings[0]
    assert first.company_name == "Acme Inc"
    assert first.title == "Senior Manager, Growth Marketing Strategy & Analytics"
    assert (
        first.url
        == first.source_job_id
        == (
            "https://weworkremotely.com/remote-jobs/acme-inc-senior-manager-growth-marketing-strategy-analytics"
        )
    )
    assert first.locations_raw == ("Remote - Anywhere in the World",)
    assert first.remote_hint is RemoteType.REMOTE and first.employment_type_raw == "Full-Time"
    assert first.posted_claim_at == datetime(2026, 12, 9, 18, 34, 22, tzinfo=UTC)
    assert first.posted_confidence is PostedConfidence.APPROX
    assert first.valid_through == datetime(2027, 1, 8, 18, 34, 22, tzinfo=UTC)
    assert "To apply" in first.description_html and first.department == "Sales and Marketing"
    derived = derive_fields(first)
    assert derived.remote_scope == "worldwide" and derived.employment_type.value == "full_time"


@pytest.mark.parametrize(
    ("title", "company", "role"),
    [
        ("Acme Inc: Senior Copywriter", "Acme Inc", "Senior Copywriter"),
        ("Globex: Editor: Newsletters", "Globex", "Editor: Newsletters"),
        ("Senior Copywriter", "Unknown (We Work Remotely)", "Senior Copywriter"),
        ("Initech:Content Writer", "Unknown (We Work Remotely)", "Initech:Content Writer"),
        ("Umbrella: ", "Unknown (We Work Remotely)", "Umbrella:"),
    ],
)
def test_AT_SRC_10_wwr_title_split(title: str, company: str, role: str) -> None:
    """AT-SRC-10: split on the first ": "; no colon -> company "Unknown (We Work Remotely)"."""
    assert split_title(title) == (company, role)


def test_AT_SRC_10_wwr_title_without_company_fixture() -> None:
    """AT-SRC-10: the recorded feed with a colon-less title."""
    posting = WeWorkRemotelyConnector().normalize(RawPosting(wwr_items("title_without_company")[0]), LATER)
    assert (posting.company_name, posting.title) == ("Unknown (We Work Remotely)", "Senior Copywriter")


def test_wwr_feed_urls_and_targets() -> None:
    assert feed_url("all") == "https://weworkremotely.com/remote-jobs.rss"
    assert feed_url("all-other") == "https://weworkremotely.com/categories/all-other-remote-jobs.rss"
    assert feed_url("sales-and-marketing") == WWR
    connector = WeWorkRemotelyConnector()
    assert connector.query_targets([]) == []
    plain = parse_profile({"id": "p", "name": "P"})
    assert [t.meta["slug"] for t in connector.query_targets([plain])] == ["all"]
    both = parse_profile({"id": "q", "name": "Q", "sources": {"wwr_categories": ["design", "all-other"]}})
    assert [t.key for t in connector.query_targets([plain, both])] == ["feed:design", "feed:all-other"]


def test_wwr_reuses_etag_and_replays_304(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """FR-206: the second fetch sends If-None-Match; a 304 replays the cached feed."""
    from employmentmaxxing.ingest.orchestrator import Orchestrator

    frozen_clock.set(LATER)
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")

    def not_modified(request: httpx.Request) -> httpx.Response:
        return httpx.Response(304, request=request)

    router = Router().add(WWR, fixture_response("wwr", "feed_sales_marketing"), not_modified)

    async def go() -> list[str]:
        http = make_http(router, ctx.clock)
        try:
            orchestrator = Orchestrator(ctx, http)
            first = await orchestrator.refresh(sources=["wwr"])
            frozen_clock.advance(timedelta(hours=2))
            second = await orchestrator.refresh(sources=["wwr"])
            return [f"{r.status}:{r.fetched}" for r in first.runs + second.runs]
        finally:
            await http.aclose()

    assert asyncio.run(go()) == ["ok:4", "ok:4"]
    assert "If-None-Match" not in router.requests[0].headers
    assert router.requests[1].headers["If-None-Match"] == 'W/"5a140a36d1775497308c5eeb8f77a22b"'


def test_feed_errors_fail_cleanly(ctx: AppContext) -> None:
    """Garbage and 404s become failed runs with a clear message."""
    with pytest.raises(SourceError, match="could not be read"):
        parse_feed(b"\x00\x01 this is not a feed <<<", "wwr")
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    (run,) = run_refresh(ctx, Router().add(WWR, status_response(404)), sources=["wwr"]).runs
    assert run.status == "failed" and "feed not found" in (run.error or "")
    (run,) = run_refresh(ctx, Router().add(PROBLOGGER, status_response(403)), sources=["problogger"]).runs
    assert run.status == "failed" and "HTTP 403" in (run.error or "")


def test_AT_SRC_07_feed_html_is_sanitized() -> None:
    """AT-SRC-07 (feeds): script tags, handlers and javascript: links never survive."""
    item = {
        **wwr_items()[0],
        "description": '<p onclick="x()">Hi</p><script>alert(1)</script><a href="javascript:alert(2)">go</a>',
    }
    html = derive_fields(WeWorkRemotelyConnector().normalize(RawPosting(item), LATER)).description_html
    assert "<script" not in html and "onclick" not in html and "javascript:" not in html and "Hi" in html


# ---------------------------------------------------------------- ProBlogger


def test_AT_SRC_01_parse_problogger() -> None:
    """AT-SRC-01: 4 items; company from the text; job type and writing category; approx pubDate."""
    items = parse_feed(str(fixture_body("problogger", "feed_basic")).encode(), "problogger")
    postings = [ProBloggerConnector().normalize(RawPosting(item), LATER) for item in items]
    assert [p.company_name for p in postings] == ["Unknown (ProBlogger)", "Acme Inc", "Globex", "Initech"]
    assert [p.employment_type_raw for p in postings] == ["Freelance", "Freelance", "Contract", "Freelance"]
    assert [p.department for p in postings] == [
        "Ghostwriting",
        "Copywriting",
        "Ghostwriting",
        "Blog / Article Writing",
    ]
    first = postings[0]
    assert first.url == first.source_job_id == "https://problogger.com/jobs/job/action-mystery-series/"
    assert first.posted_claim_at == datetime(2026, 11, 23, tzinfo=UTC)
    assert first.posted_confidence is PostedConfidence.APPROX and first.description_html.startswith("<p>")
    assert postings[1].remote_hint is RemoteType.REMOTE and first.remote_hint is None
    assert ProBloggerConnector.policy.provides_full_description is False


@pytest.mark.parametrize(
    ("text", "company"),
    [
        ("About us\nAcme Inc (www.acme.example) is a prompt library.", "Acme Inc"),
        ("About us:\n\nGlobex is a newsletter studio.", "Globex"),
        ("About Initech\nInitech is building tools.", "Initech"),
        ("Umbrella Labs is looking for a copywriter.", "Umbrella Labs"),
        ("Puppy at Heart is hiring writers.", "Puppy at Heart"),
        ("We are looking for a ghostwriter.", "Unknown (ProBlogger)"),
        ("About the project\nWe need a writer.", "Unknown (ProBlogger)"),
        ("Our client is seeking an editor.", "Unknown (ProBlogger)"),
        ("No AI-generated text. This is non-negotiable.", "Unknown (ProBlogger)"),
    ],
)
def test_problogger_company_guess(text: str, company: str) -> None:
    assert guess_company(text) == company


def test_problogger_runs_only_when_a_profile_asks(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    off = parse_profile({"id": "a", "name": "A", "sources": {"problogger": False}})
    assert ProBloggerConnector().query_targets([off]) == []
    frozen_clock.set(LATER)
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    router = Router().add(PROBLOGGER, fixture_response("problogger", "feed_basic"))
    (run,) = run_refresh(ctx, router, sources=["problogger"]).runs
    assert (run.status, run.new) == ("ok", 4)
