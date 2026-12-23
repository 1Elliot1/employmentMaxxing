"""Claude board finder in the web app (D-094): the Companies button, its routes and Settings.

The model is scripted and every outside request is mocked; no test calls the Anthropic API.
"""

from __future__ import annotations

import html as htmllib
import tomllib
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.agent.manager import API_KEY, BoardFinderManager
from employmentmaxxing.db.models import AgentRun, Company
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_agent import CANARY_KEY, GH_API, GH_BOARD, START, START_PAGE, ScriptedClaude, answer, tool_calls
from emx_testing import Router, fixture_response, make_http, public_resolver

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
STOP_POLLING = 286


class Script:
    """The model the app gets: tests set `claude` before starting a search."""

    def __init__(self) -> None:
        self.claude = ScriptedClaude()
        self.built: list[str] = []

    def __call__(self, key: str) -> ScriptedClaude:
        self.built.append(key)
        return self.claude


@pytest.fixture
def script() -> Script:
    return Script()


@pytest.fixture
def web(ctx: AppContext, script: Script) -> Iterator[TestClient]:
    router = (
        Router()
        .add(START, START_PAGE)
        .add("https://acme.example/careers/openings", START_PAGE)
        .add(GH_API, fixture_response("greenhouse", "board_basic"))
    )
    app = create_app(
        ctx,
        http_factory=lambda: make_http(router, ctx.clock),
        resolver=public_resolver,
        finder_client_factory=script,
    )
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


def turn_on(web: TestClient, **extra: str) -> Any:
    data = {"timezone": "local", "board_finder_enabled": "on", "anthropic_api_key": CANARY_KEY, **extra}
    response = web.post("/settings/preferences", data=data, headers=HTMX)
    assert "Saved." in response.text, response.text
    return response


def finder(web: TestClient) -> BoardFinderManager:
    manager: BoardFinderManager = web.app.state.board_finder  # type: ignore[attr-defined]
    return manager


def test_AT_AGENT_01_the_button_appears_only_when_turned_on_with_a_key(
    web: TestClient, ctx: AppContext, script: Script
) -> None:
    def check(url: str = START) -> str:
        return web.post("/companies/check", data={"url": url}, headers=HTMX).text

    off = check()
    assert "No supported job board was found there" in off and "Ask Claude" not in off
    web.post("/settings/preferences", data={"timezone": "local", "board_finder_enabled": "on"}, headers=HTMX)
    assert "Ask Claude" not in check()  # on, but no key yet
    turn_on(web)
    offered = check()
    assert "Ask Claude to look for the board" in offered and "never more than $0.50" in offered
    assert "Ask Claude" not in check("Acme careers")  # not an address: nothing to search
    assert "Ask Claude" not in check("https://boards.greenhouse.io/acme")  # found without Claude
    assert script.built == []  # showing the button never calls the API


def test_AT_AGENT_01_start_and_status_refuse_while_off(web: TestClient, script: Script) -> None:
    refused = web.post("/companies/find-board", data={"url": START}, headers=HTMX)
    assert refused.status_code == 200 and "Turn on the Claude board finder" in refused.text  # P-106
    status = web.get("/companies/find-board/status", headers={"HX-Request": "true"})
    assert status.status_code == STOP_POLLING
    assert script.built == [] and not finder(web).is_running()


def test_AT_AGENT_10_starting_a_search_needs_the_csrf_checks(web: TestClient, script: Script) -> None:
    turn_on(web)
    for headers in ({"Origin": ORIGIN}, {"Origin": "http://evil.example", "HX-Request": "true"}, {}):
        assert web.post("/companies/find-board", data={"url": START}, headers=headers).status_code == 403
    assert script.built == [] and not finder(web).is_running()


def test_find_board_then_watch_it(web: TestClient, ctx: AppContext, script: Script) -> None:
    turn_on(web)
    script.claude = ScriptedClaude(
        tool_calls(("open_page", START)),
        tool_calls(("check_board_link", GH_BOARD)),
        answer(True, GH_BOARD, "Found by its name."),
    )
    started = web.post("/companies/find-board", data={"url": START}, headers=HTMX)
    assert started.status_code == 200 and 'id="board-finder"' in started.text
    assert finder(web).wait(10)
    status = web.get("/companies/find-board/status", headers={"HX-Request": "true"})
    assert status.status_code == STOP_POLLING  # done: the page stops polling
    html = status.text
    assert "Claude found Acme on Greenhouse with 4 open jobs" in html
    assert "Claude guessed this link from the company" in html  # never linked from the start page
    assert 'name="url" value="https://boards.greenhouse.io/acme"' in html
    assert "What Claude did (2 steps)" in html and "This search cost about $0.03" in html
    assert script.built == [CANARY_KEY]
    # Nothing is saved until Watch, which confirms the board again on its own.
    with ctx.session_factory() as session:
        assert session.scalars(select(Company)).all() == []
    added = web.post("/companies/add", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    assert str(added.headers.get("HX-Redirect")).startswith("/companies?tab=watched&added=")
    assert web.app.state.refresh_manager.wait(timeout=30)  # type: ignore[attr-defined]
    with ctx.session_factory() as session:
        [company] = session.scalars(select(Company)).all()
        assert (company.ats_type, company.ats_slug, company.watched) == ("greenhouse", "acme", True)


def test_AT_AGENT_09_model_text_is_shown_escaped(web: TestClient, script: Script) -> None:
    turn_on(web)
    script.claude = ScriptedClaude(
        answer(False, "", '<script>alert(1)</script><img src=x onerror="alert(2)">')
    )
    web.post("/companies/find-board", data={"url": START}, headers=HTMX)
    assert finder(web).wait(10)
    html = web.get("/companies/find-board/status", headers={"HX-Request": "true"}).text
    assert "Claude didn't find a supported job board." in htmllib.unescape(html)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert" not in html and "<img" not in html


def test_settings_save_the_finder_preferences_and_key(web: TestClient, ctx: AppContext) -> None:
    page = web.get("/settings").text
    assert "Claude board finder (optional, paid)" in page and "Spent this month: $0.00 of $2.00" in page
    saved = turn_on(
        web,
        board_finder_model="claude-haiku-5-5",
        board_finder_monthly_dollars="3.5",
        board_finder_run_dollars="$0.25",
    )
    assert CANARY_KEY not in saved.text and "Saved. Leave empty to keep it." in saved.text
    config = tomllib.loads(ctx.paths.config_path.read_text(encoding="utf-8"))
    assert config["board_finder_enabled"] is True and config["board_finder_model"] == "claude-haiku-5-5"
    assert (config["board_finder_monthly_cents"], config["board_finder_run_cents"]) == (350, 25)
    assert CANARY_KEY not in ctx.paths.config_path.read_text(encoding="utf-8")
    assert ctx.secrets[API_KEY] == CANARY_KEY and CANARY_KEY in ctx.paths.secrets_path.read_text(
        encoding="utf-8"
    )
    for bad, problem in (
        ({"anthropic_api_key": "hunter2"}, "doesn't look like an Anthropic API key"),
        ({"board_finder_monthly_dollars": "lots"}, "the monthly limit must be an amount"),
        ({"board_finder_monthly_dollars": "100"}, "from $0.10 to $50.00"),
        ({"board_finder_run_dollars": "0.01"}, "the limit per company must be an amount"),
        ({"board_finder_model": "claude-unknown"}, "board_finder_model must be one of"),
    ):
        response = web.post("/settings/preferences", data={"timezone": "local", **bad}, headers=HTMX)
        text = htmllib.unescape(response.text)
        assert "Nothing was saved" in text and problem in text, problem
    assert ctx.settings.board_finder_enabled is True  # the failed saves changed nothing
    with ctx.session_factory() as session, session.begin():
        session.add(
            AgentRun(
                started_at=ctx.clock.now(),
                start_url=START,
                model="claude-haiku-5-5",
                outcome="found",
                calls=2,
                input_tokens=0,
                output_tokens=0,
                cache_write_tokens=0,
                cache_read_tokens=0,
                cost_micro_usd=123_456,
            )
        )
    assert "Spent this month: $0.13 of $3.50" in web.get("/settings").text
    removed = web.post(
        "/settings/preferences", data={"timezone": "local", "remove_anthropic_api_key": "on"}, headers=HTMX
    )
    assert "Saved." in removed.text and API_KEY not in ctx.secrets
    assert ctx.settings.board_finder_enabled is False  # an unticked box turns it off


def test_AT_AGENT_08_the_key_never_reaches_a_page_the_log_or_the_database(
    web: TestClient, ctx: AppContext, script: Script
) -> None:
    turn_on(web)
    script.claude = ScriptedClaude(tool_calls(("open_page", START)), answer(False, "", "Nothing."))
    pages = [web.post("/companies/find-board", data={"url": START}, headers=HTMX).text]
    assert finder(web).wait(10)
    for path in ("/companies/find-board/status", "/settings", "/companies", "/settings/setup.json"):
        pages.append(web.get(path, headers={"HX-Request": "true"}).text)
    assert all(CANARY_KEY not in page for page in pages)
    ctx.engine.dispose()
    db_bytes = (ctx.paths.data_dir / "employmentmaxxing.db").read_bytes()
    logs = "".join(p.read_text(encoding="utf-8") for p in ctx.paths.logs_dir.glob("*.log*"))
    assert CANARY_KEY.encode() not in db_bytes and CANARY_KEY not in logs
