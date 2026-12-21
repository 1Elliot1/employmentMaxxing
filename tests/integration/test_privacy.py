"""AT-PRIV-01: a full refresh talks only to the hosts of enabled sources (NFR-PRV-1)."""

from __future__ import annotations

import fnmatch
import json
from datetime import UTC, datetime

import httpx

from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, load_fixture, make_http, watch

PROFILE = """
profiles:
  - id: everything
    name: Everything
    title_any: [copywriter]
    locations: ["Remote (US)"]
    remote_scope: us
    sources:
      api_queries: [copywriter]
      remotive_categories: [writing]
      himalayas_queries: [copywriter]
      jobicy_industries: [copywriting]
      wwr_categories: [sales-and-marketing]
      usajobs_category_codes: ["1082"]
      problogger: true
"""

# host -> recorded response served for any request to it
BY_HOST = {
    "boards-api.greenhouse.io": ("greenhouse", "board_basic"),
    "api.lever.co": ("lever", "board_basic"),
    "api.adzuna.com": ("adzuna", "search_basic"),
    "data.usajobs.gov": ("usajobs", "search_basic"),
    "remotive.com": ("remotive", "search_basic"),
    "himalayas.app": ("himalayas", "search_basic"),
    "jobicy.com": ("jobicy", "search_basic"),
    "remoteok.com": ("remoteok", "feed_basic"),
    "weworkremotely.com": ("wwr", "feed_sales_marketing"),
    "problogger.com": ("problogger", "feed_basic"),
    "jobs.superpath.co": ("superpath", "feed_basic"),
}
# Hacker News asks one host twice: the thread search, then the thread.
BY_PATH = {
    "/api/v1/search_by_date": ("hackernews", "search_basic"),
    "/api/v1/items/90000101": ("hackernews", "thread_basic"),
}
DISABLED = {"remotive", "jobicy", "lever"}


def test_AT_PRIV_01_refresh_contacts_only_enabled_sources(ctx: AppContext) -> None:
    """Every request goes to a host an enabled source declares; disabled sources are never called."""
    import asyncio

    from employmentmaxxing.ingest.orchestrator import Orchestrator

    ctx.clock.set(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))  # type: ignore[attr-defined]
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    ctx.secrets.update(
        {"ADZUNA_APP_ID": "id-123", "ADZUNA_APP_KEY": "key-12345", "USAJOBS_API_KEY": "key-67890"}
    )
    ctx.contact_email = "tester@example.com"
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "lever", "globex", "Globex")
    with ctx.session_factory() as session, session.begin():
        for source in DISABLED:
            set_source_enabled(session, source, False)
    contacted: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        contacted.append(host)
        recorded = BY_PATH.get(request.url.path) if host == "hn.algolia.com" else BY_HOST.get(host)
        if recorded is None:
            return httpx.Response(404, request=request)
        fixture = load_fixture(*recorded)
        body = fixture["body"]
        content = (
            json.dumps(body).encode() if fixture.get("body_format", "json") == "json" else str(body).encode()
        )
        return httpx.Response(200, content=content, headers=fixture.get("headers", {}), request=request)

    async def go() -> object:
        from emx_testing import Router

        router = Router()
        router.handler = respond  # type: ignore[method-assign]
        http = make_http(router, ctx.clock, FakeTime())
        try:
            return await Orchestrator(ctx, http).refresh()
        finally:
            await http.aclose()

    report = asyncio.run(go())
    enabled = [cls for cid, cls in REGISTRY.items() if cid not in DISABLED]
    allowed = [pattern for cls in enabled for pattern in cls.policy.hosts]
    assert contacted, "the refresh made no requests at all"
    strays = {host for host in contacted if not any(fnmatch.fnmatch(host, p) for p in allowed)}
    assert strays == set()
    forbidden = {h for cid in DISABLED for h in REGISTRY[cid].policy.hosts}
    assert forbidden.isdisjoint(contacted)
    expected = {
        "boards-api.greenhouse.io",
        "api.adzuna.com",
        "data.usajobs.gov",
        "himalayas.app",
        "remoteok.com",
    }
    feeds = {"weworkremotely.com", "problogger.com", "jobs.superpath.co", "hn.algolia.com"}
    assert expected | feeds <= set(contacted)
    assert {run.source for run in report.runs if run.status == "ok"} >= {  # type: ignore[attr-defined]
        "greenhouse",
        "adzuna",
        "usajobs",
        "himalayas",
        "remoteok",
        "wwr",
        "problogger",
        "superpath",  # on through ProBlogger: the profile has no `superpath` key (D-099)
        "hackernews",  # on unless a profile turns it off (D-108)
    }
