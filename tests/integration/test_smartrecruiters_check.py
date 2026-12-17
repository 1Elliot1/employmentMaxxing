"""P-041: SmartRecruiters' job list answers "0 jobs" for any name, so an empty board must prove itself.

Checking an empty SmartRecruiters board asks its public careers page: a name no company has
redirects to SmartRecruiters' own job search (no such board), a real company shows "Careers at
<Name>" (a board with no open jobs, now named), and a redirect to the company's own site means the
company exists. Nothing here touches the network.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any

import httpx
import pytest

from employmentmaxxing.agent.board_finder import FinderResult
from employmentmaxxing.agent.manager import API_KEY, run_once
from employmentmaxxing.companies import DEAD_BOARD, AddResult, check_company
from employmentmaxxing.connectors.ats.smartrecruiters import (
    NAME_CHARS,
    SmartRecruitersConnector,
    careers_page_name,
)
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.settings_store import apply_to_context, save_secrets
from emx_agent import CANARY_KEY, START, ScriptedClaude, answer, html_page, tool_calls
from emx_testing import Router, fixture_response, make_http, public_resolver, raising, status_response

API = "https://api.smartrecruiters.com/v1/companies/Acme/postings"
CAREERS = "https://careers.smartrecruiters.com/Acme"
BOARD = "https://jobs.smartrecruiters.com/Acme"


def check(ctx: AppContext, router: Router, url: str = BOARD) -> AddResult:
    async def go() -> AddResult:
        http = make_http(router, ctx.clock)
        try:
            return await check_company(ctx, url, http, resolver=public_resolver)
        finally:
            await http.aclose()

    return asyncio.run(go())


def empty_board(careers: Any) -> Router:
    return Router().add(API, fixture_response("smartrecruiters", "unknown_company")).add(CAREERS, careers)


def test_P041_an_empty_list_for_a_name_no_company_has_is_no_board(ctx: AppContext) -> None:
    router = empty_board(fixture_response("smartrecruiters", "careers_page_unknown"))
    result = check(ctx, router)
    assert not result.ok
    assert result.message == "SmartRecruiters has no job board at that address. Check the link and try again."
    assert result.finder_reason is None  # a link pasted on purpose: nothing for Claude to look for
    assert router.count(CAREERS) == 1


def test_P041_a_real_company_with_no_open_jobs_is_kept_and_named(ctx: AppContext) -> None:
    recorded = check(ctx, empty_board(fixture_response("smartrecruiters", "careers_page")))
    assert recorded.ok and (recorded.job_count, recorded.company_name) == (0, "Acme")
    renamed = check(ctx, empty_board(html_page("", title="Careers at Acme Rockets &amp; Co")))
    assert renamed.ok and renamed.company_name == "Acme Rockets & Co"


def test_P041_a_redirect_to_the_companys_own_site_means_it_exists(ctx: AppContext) -> None:
    own_site = status_response(302, headers={"location": "https://jobs.acme.example/en"})
    result = check(ctx, empty_board(own_site))
    assert result.ok and (result.job_count, result.company_name) == (0, "Acme")  # the tidied slug


@pytest.mark.parametrize(
    "careers",
    [
        status_response(500),
        status_response(429),
        raising(httpx.ConnectError("refused")),
        status_response(404),
    ],
)
def test_P041_when_the_page_cant_tell_the_board_is_kept(ctx: AppContext, careers: Any) -> None:
    result = check(ctx, empty_board(careers))
    assert result.ok and result.job_count == 0  # as before P-041: no proof either way


def test_P041_a_board_with_jobs_costs_no_extra_request(ctx: AppContext) -> None:
    router = Router().add(API, fixture_response("smartrecruiters", "board_page1"))
    result = check(ctx, router)
    assert result.ok and result.job_count and result.job_count > 0
    assert len(router.requests) == 1  # its jobs name the company; the careers page isn't asked


def test_P041_a_page_that_links_a_missing_board_offers_claude(ctx: AppContext) -> None:
    router = empty_board(fixture_response("smartrecruiters", "careers_page_unknown")).add(
        START, html_page(f'<a href="{BOARD}">Open roles</a>')
    )
    result = check(ctx, router, START)
    assert not result.ok and result.finder_reason == DEAD_BOARD


def test_P041_claude_cant_confirm_a_name_no_company_has(ctx: AppContext) -> None:
    ctx.settings = replace(ctx.settings, board_finder_enabled=True)
    apply_to_context(ctx, None, save_secrets(ctx.paths, {API_KEY: CANARY_KEY}))
    router = empty_board(fixture_response("smartrecruiters", "careers_page_unknown"))
    claude = ScriptedClaude(tool_calls(("check_board_link", BOARD)), answer(True, BOARD, "It exists."))

    async def go() -> FinderResult:
        http = make_http(router, ctx.clock)
        try:
            return await run_once(
                ctx, START, http=http, client_factory=lambda key: claude, resolver=public_resolver
            )
        finally:
            await http.aclose()

    result = asyncio.run(go())
    [tool_result] = claude.tool_results(1)
    assert json.loads(tool_result["content"]) == {"result": "no_board", "system": "SmartRecruiters"}
    assert result.outcome == "unverified" and result.board is None


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("<title>Careers at Visa</title>", "Visa"),
        ("<html><head><title>\n  Careers at\n Hims &amp; Hers </title></head></html>", "Hims & Hers"),
        ("<title>Jobs</title>", None),
        ("<title>Careers at </title>", None),
        ("<p>no title</p>", None),
        (f"<title>Careers at {'A' * 500}</title>", "A" * NAME_CHARS),
    ],
)
def test_P041_careers_page_name(page: str, expected: str | None) -> None:
    assert careers_page_name(page) == expected


def test_P041_the_careers_host_is_listed() -> None:
    hosts = SmartRecruitersConnector.policy.hosts
    assert hosts[0] == "api.smartrecruiters.com" and "careers.smartrecruiters.com" in hosts
