"""Add several companies at once (FR-301 in bulk): parsing, each outcome, the page and the CLI."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing.bulk_add import MAX_LINKS, BulkAddManager, BulkItem, add_one, parse_links
from employmentmaxxing.cli import app as cli_app
from employmentmaxxing.db.models import Company
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, make_http, public_resolver

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
LIST = """
# companies to watch
https://boards.greenhouse.io/acme
Globex careers: https://boards.greenhouse.io/globex (big one)
https://boards.greenhouse.io/acme/
https://careers-acme.icims.com/jobs
boards.greenhouse.io/nope
not a link at all
"""


def _router() -> Router:
    router = Router().add(GH.format("acme"), fixture_response("greenhouse", "board_basic"))
    router.add(GH.format("globex"), fixture_response("greenhouse", "board_basic"))
    router.add(GH.format("nope"), fixture_response("greenhouse", "not_found_404"))
    return router


def _watched(ctx: AppContext) -> list[str]:
    with ctx.session_factory() as session:
        return sorted(
            str(c.ats_slug) for c in session.scalars(select(Company).where(Company.watched.is_(True)))
        )


def test_parse_links_keeps_order_drops_repeats_and_reports_non_links() -> None:
    parsed = parse_links(LIST)
    assert parsed.urls == [
        "https://boards.greenhouse.io/acme",
        "https://boards.greenhouse.io/globex",
        "https://careers-acme.icims.com/jobs",
        "boards.greenhouse.io/nope",
    ]
    assert parsed.problems == ['Line 8: "not a link at all" doesn\'t look like a web address.']
    assert parse_links("").urls == [] and parse_links("\n  \n# only a comment").problems == []
    assert parse_links("write to jobs@acme.com").urls == []  # an email address isn't a link


def test_parse_links_caps_the_list() -> None:
    text = "\n".join(f"https://boards.greenhouse.io/c{i}" for i in range(MAX_LINKS + 5))
    parsed = parse_links(text)
    assert len(parsed.urls) == MAX_LINKS
    assert parsed.problems == [
        f"Only the first {MAX_LINKS} links are checked; line {MAX_LINKS + 1} and later were skipped."
    ]


def _add_all(ctx: AppContext, router: Router, urls: list[str]) -> list[BulkItem]:
    async def go() -> list[BulkItem]:
        http = make_http(router, ctx.clock)
        try:
            return [await add_one(ctx, url, http, resolver=public_resolver) for url in urls]
        finally:
            await http.aclose()

    return asyncio.run(go())


def test_add_one_reports_every_outcome(ctx: AppContext) -> None:
    """Added, already watched (no request at all), not supported yet, and no board there."""
    router = _router()
    items = _add_all(ctx, router, [*parse_links(LIST).urls, "https://job-boards.greenhouse.io/acme"])
    assert [i.status for i in items] == ["added", "added", "unsupported", "failed", "already"]
    added = items[0]
    assert (added.company, added.source, added.jobs) == ("Acme", "Greenhouse", 4)
    assert "iCIMS" in items[2].message
    assert "no job board at that address" in items[3].message
    assert (
        items[4].message == "Acme on Greenhouse is already watched." and items[4].label == "Already watched"
    )
    assert router.count(GH.format("acme")) == 1  # the repeat cost no request
    assert _watched(ctx) == ["acme", "globex"]


def test_add_one_never_raises(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("surprise")

    monkeypatch.setattr("employmentmaxxing.bulk_add.add_company", boom)
    (item,) = _add_all(ctx, Router(), ["https://boards.greenhouse.io/acme"])
    assert item.status == "failed" and "Details are in the log" in item.message


def test_manager_runs_in_the_background_and_one_list_at_a_time(ctx: AppContext) -> None:
    router = _router()
    manager = BulkAddManager(ctx, lambda: make_http(router, ctx.clock), public_resolver)
    assert manager.start(parse_links(LIST))
    assert manager.wait(timeout=30)
    state = manager.snapshot()
    assert not state.running and state.done == 4 and state.finished_at is not None
    assert (state.count("added"), state.count("unsupported"), state.count("failed")) == (2, 1, 1)
    assert state.problems and state.error is None
    assert manager.start(parse_links("")) and manager.snapshot().items == []  # an empty list just clears


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    router = _router()
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client
        assert app.state.refresh_manager.wait(timeout=30)  # a finished list fetches its boards (P-046)


def test_companies_page_bulk_add_with_live_progress(ctx: AppContext, web: TestClient) -> None:
    page = web.get("/companies").text
    assert "Add several companies at once" in page and '<label for="bulk-links">' in page
    started = web.post("/companies/bulk", data={"links": LIST}, headers=HTMX)
    assert started.status_code == 200 and 'id="bulk-status"' in started.text
    manager = web.app.state.bulk_manager  # type: ignore[attr-defined]
    assert manager.wait(timeout=30)
    done = web.get("/companies/bulk/status", headers=HTMX)
    assert done.status_code == 286  # tells HTMX to stop polling
    assert (
        "Done: 2 now watched" in done.text
        and "1 not supported yet" in done.text
        and "1 not added" in done.text
    )
    assert "Acme on Greenhouse, 4 open jobs" in done.text and "hx-trigger" not in done.text
    assert "doesn&#39;t look like a web address" in done.text
    assert _watched(ctx) == ["acme", "globex"]
    reopened = web.get("/companies").text
    assert '<details class="bulk-add" id="bulk-add" open>' in reopened and "Done: 2 now watched" in reopened


def test_bulk_add_empty_and_without_origin(web: TestClient) -> None:
    empty = web.post("/companies/bulk", data={"links": "  "}, headers=HTMX)
    assert "Paste at least one website, careers page" in empty.text
    assert (
        web.post("/companies/bulk", data={"links": "x.com"}, headers={"HX-Request": "true"}).status_code
        == 403
    )


def test_cli_add_company_many_and_from_a_file(
    ctx: AppContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    router = _router()
    monkeypatch.setattr(
        "employmentmaxxing.ingest.http.HttpClient", lambda **kwargs: make_http(router, ctx.clock)
    )
    data_dir = str(ctx.paths.data_dir)
    ctx.close()
    listing = tmp_path / "companies.txt"
    listing.write_text("https://boards.greenhouse.io/globex\n# a comment\n", encoding="utf-8")
    result = CliRunner().invoke(
        cli_app,
        ["add-company", "https://boards.greenhouse.io/acme", "--file", str(listing), "--data-dir", data_dir],
    )
    assert result.exit_code == 0, result.output
    assert "Done: 2 now watched, 0 already watched, 0 not supported yet, 0 not added." in result.output
    again = CliRunner().invoke(
        cli_app,
        [
            "add-company",
            "https://boards.greenhouse.io/acme",
            "careers-acme.icims.com",
            "--data-dir",
            data_dir,
        ],
    )
    assert again.exit_code == 1 and "Already watched" in again.output and "Not supported yet" in again.output
    missing = CliRunner().invoke(
        cli_app, ["add-company", "--file", str(tmp_path / "nope.txt"), "--data-dir", data_dir]
    )
    assert missing.exit_code == 1 and "Could not read" in missing.output
    nothing = CliRunner().invoke(cli_app, ["add-company", "--data-dir", data_dir])
    assert nothing.exit_code == 1 and "at least one" in nothing.output
