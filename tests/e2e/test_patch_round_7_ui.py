"""Patch round 7 in the browser (docs/PROBLEMS.md P-050, P-052): Search shows what a refresh
brought in without a reload, and idle progress texts are hidden from screen readers."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

from playwright.sync_api import Page, expect

from employmentmaxxing.runtime import open_context
from emx_testing import insert_job


def _add_a_job(data_dir: Path) -> None:
    """What a refresh would do behind the open page: store one new job."""
    ctx = open_context(data_dir, log_to_file=False)
    try:
        with ctx.session_factory() as session:
            now = ctx.clock.now()
            insert_job(session, source="greenhouse", posted=now - timedelta(hours=1), now=now)
    finally:
        ctx.close()


def test_P050_search_fills_in_when_the_refresh_ends(
    page_strict: Page, mocked_server_and_data: tuple[str, Path]
) -> None:
    url, data_dir = mocked_server_and_data
    page = page_strict
    page.goto(url + "/search?sort=newest")
    expect(page.get_by_role("heading", name="No jobs yet")).to_be_visible()
    loading = page.locator("#results-loading")
    assert loading.evaluate("e => getComputedStyle(e).visibility") == "hidden"  # P-052

    _add_a_job(data_dir)
    with page.expect_response(re.compile(r"/search(\?|$)")):  # the same search ("newest" is the default)
        page.evaluate("htmx.trigger(document.body, 'refresh-finished', {new: 1})")
    expect(page.locator("#results")).to_contain_text("1 job found")
    expect(page.locator("#results")).to_contain_text("Copywriter")
    note = page.locator("[data-refresh-note]")
    expect(note).to_be_hidden()  # the list itself came in, so no note as well
    assert page.url.endswith("/search?sort=newest")

    page.evaluate("htmx.trigger(document.body, 'refresh-finished', {new: 0})")
    expect(note).to_be_hidden()  # nothing new: nothing to say
    page.evaluate("htmx.trigger(document.body, 'refresh-finished', {new: 1200})")
    expect(note).to_be_visible()
    expect(note).to_have_text("The refresh brought in 1,200 new jobs. Show the latest results")
    assert note.get_by_role("link").get_attribute("href") == "/search?sort=newest"
    expect(page.locator("#results")).to_contain_text("1 job found")  # the list wasn't swapped
