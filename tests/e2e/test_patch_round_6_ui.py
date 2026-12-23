"""Patch round 6 in the browser (docs/PROBLEMS.md P-049): the Companies list reloads itself when
companies change, but never while a Rename is open, so nothing typed is lost."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect


def test_P049_the_list_reloads_itself_but_not_over_an_open_rename(
    page_strict: Page, mocked_server: str
) -> None:
    page = page_strict
    page.goto(mocked_server + "/companies")
    page.get_by_label("Company website, careers page or job board address").fill(
        "https://boards.greenhouse.io/acme"
    )
    page.get_by_role("button", name="Find job board").click()
    page.get_by_role("button", name="Watch Acme").click()
    page.wait_for_url(re.compile(r"/companies\?tab=watched&added=\d+$"))
    row = page.locator("tr", has_text="Acme")
    expect(row.locator("td").nth(2)).to_have_text("4")  # the jobs came in and the list caught up

    reloads: list[str] = []
    page.on(
        "request", lambda request: reloads.append(request.url) if "/companies/list" in request.url else None
    )
    page.locator("summary", has_text="Rename").click()
    name = page.get_by_label("New name for Acme")
    name.fill("Acme Security")
    page.evaluate("htmx.trigger(document.body, 'companies-changed')")
    page.wait_for_timeout(500)
    assert reloads == [] and name.input_value() == "Acme Security"  # left alone while renaming

    page.locator("summary", has_text="Rename").click()  # close it
    page.locator("h1").click()  # and move focus out of the list
    with page.expect_response(re.compile(r"/companies/list\?tab=watched")):
        page.evaluate("htmx.trigger(document.body, 'companies-changed')")
    expect(page.locator("#company-list")).to_contain_text("Watched (1)")
