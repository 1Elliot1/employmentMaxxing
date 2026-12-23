"""`employmentmaxxing find-board` (D-094): detection first, Claude only where it fails, nothing saved.

The model is scripted, pages and board APIs are mocked, and DNS answers with a public address.
"""

from __future__ import annotations

import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing.agent.manager import API_KEY
from employmentmaxxing.cli import app as cli_app
from employmentmaxxing.db.models import AgentRun, Company
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.settings_store import save_secrets, save_settings
from emx_agent import (
    CANARY_KEY,
    GH_API,
    GH_BOARD,
    OPENINGS,
    SCRIPTED_PAGE,
    START,
    START_PAGE,
    ScriptedClaude,
    answer,
    tool_calls,
)
from emx_testing import Router, fixture_response, make_http


@pytest.fixture
def router(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> Router:
    routes = Router().add(START, START_PAGE).add(OPENINGS, SCRIPTED_PAGE)
    routes.add(GH_API, fixture_response("greenhouse", "board_basic"))
    monkeypatch.setattr(
        "employmentmaxxing.ingest.http.HttpClient", lambda **kwargs: make_http(routes, ctx.clock)
    )

    def public(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", public)
    return routes


def script(monkeypatch: pytest.MonkeyPatch, claude: ScriptedClaude) -> list[str]:
    keys: list[str] = []

    def factory(key: str) -> ScriptedClaude:
        keys.append(key)
        return claude

    monkeypatch.setattr("employmentmaxxing.agent.manager.make_client", factory)
    return keys


def turn_on(ctx: AppContext) -> str:
    save_settings(ctx.paths, {"board_finder_enabled": True})
    save_secrets(ctx.paths, {API_KEY: CANARY_KEY})
    data_dir = str(ctx.paths.data_dir)
    ctx.close()
    return data_dir


def test_AT_AGENT_01_cli_refuses_while_off(
    ctx: AppContext, router: Router, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = script(monkeypatch, ScriptedClaude())
    data_dir = str(ctx.paths.data_dir)
    ctx.close()
    result = CliRunner().invoke(cli_app, ["find-board", START, "--yes", "--data-dir", data_dir])
    assert result.exit_code == 1 and "off or has no API key" in result.output
    assert keys == [] and router.requests == []


def test_cli_asks_before_spending(ctx: AppContext, router: Router, monkeypatch: pytest.MonkeyPatch) -> None:
    keys = script(monkeypatch, ScriptedClaude())
    data_dir = turn_on(ctx)
    result = CliRunner().invoke(cli_app, ["find-board", START, "--data-dir", data_dir], input="n\n")
    assert result.exit_code == 1 and "This can spend money" in result.output
    assert "Limits: $0.50 per company, $2.00 a month ($0.00 spent so far)" in result.output
    assert keys == [] and router.requests == []


def test_cli_detects_first_asks_claude_where_needed_and_saves_nothing(
    ctx: AppContext, router: Router, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    claude = ScriptedClaude(
        tool_calls(("open_page", START)),
        tool_calls(("check_board_link", GH_BOARD)),
        answer(True, GH_BOARD, "Built from the company name."),
    )
    keys = script(monkeypatch, claude)
    data_dir = turn_on(ctx)
    listing = tmp_path / "pages.txt"
    listing.write_text(f"{START}\n# a comment\ncareers-acme.icims.com/jobs\n", encoding="utf-8")
    result = CliRunner().invoke(
        cli_app,
        [
            "find-board",
            "https://boards.greenhouse.io/acme",
            "--file",
            str(listing),
            "--yes",
            "--steps",
            "--data-dir",
            data_dir,
        ],
    )
    assert result.exit_code == 0, result.output
    out = result.output
    assert "detected without Claude: Found Acme on Greenhouse" in out
    assert "found: Greenhouse https://boards.greenhouse.io/acme (Acme, 4 jobs; GUESSED: check it)" in out
    assert "Claude's note: Built from the company name." in out and "- Opened acme.example/careers" in out
    assert "skipped: " in out  # iCIMS: detection names it, Claude can't add it
    assert (
        "Done: 1 detected without Claude, 1 of 1 found by Claude, 1 skipped. Claude cost $0.03 in all." in out
    )
    assert keys == [CANARY_KEY] and CANARY_KEY not in out
    reopened = open_context(Path(data_dir))
    try:
        with reopened.session_factory() as session:
            assert session.scalars(select(Company)).all() == []
            [run] = session.scalars(select(AgentRun)).all()
            assert run.outcome == "found" and run.calls == 3
    finally:
        reopened.close()


def test_cli_stops_at_the_monthly_limit(
    ctx: AppContext, router: Router, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude = ScriptedClaude()
    script(monkeypatch, claude)
    with ctx.session_factory() as session, session.begin():
        session.add(
            AgentRun(
                started_at=datetime(2026, 12, 2, tzinfo=UTC),
                start_url=START,
                model="claude-opus-5-5",
                outcome="found",
                calls=5,
                input_tokens=0,
                output_tokens=0,
                cache_write_tokens=0,
                cache_read_tokens=0,
                cost_micro_usd=1_990_000,
            )
        )
    data_dir = turn_on(ctx)
    result = CliRunner().invoke(
        cli_app, ["find-board", START, "https://globex.example/jobs", "--yes", "--data-dir", data_dir]
    )
    assert (
        "this month's spending limit" in result.output
        and "Stopping: this month's limit is reached." in result.output
    )
    assert claude.requests == [] and "globex.example" not in {r.url.host for r in router.requests}


def test_cli_input_problems(ctx: AppContext, tmp_path: Path) -> None:
    data_dir = str(ctx.paths.data_dir)
    ctx.close()
    missing = CliRunner().invoke(
        cli_app, ["find-board", "--file", str(tmp_path / "nope.txt"), "--data-dir", data_dir]
    )
    assert missing.exit_code == 1 and "Could not read" in missing.output
    nothing = CliRunner().invoke(cli_app, ["find-board", "--data-dir", data_dir])
    assert nothing.exit_code == 1 and "at least one careers page" in nothing.output
